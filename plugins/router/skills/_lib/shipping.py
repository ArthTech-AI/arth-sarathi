#!/usr/bin/env python3
"""Read-only native shipping gate and shared CI retry accounting."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
from datetime import datetime, timezone


def module(name, filename):
    path = Path(__file__).with_name(filename)
    if not path.exists():
        path = Path(__file__).resolve().parents[2] / 'bin' / ('codex-' + filename)
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def git(root, *args):
    return subprocess.run(['git','-C',str(root),*args],capture_output=True,text=True,check=True,timeout=10).stdout.strip()


def preflight(root):
    root = Path(git(root,'rev-parse','--show-toplevel')).resolve()
    branch = git(root,'branch','--show-current')
    if not branch or branch in ('main','master'):
        return {'eligible':False,'reason':'Use an authorized feature branch','branch':branch}
    verification = module('shipping_verify','verify.py').status(root)
    toolkit = (root/'tests/run.sh').is_file()
    finished = verification.get('finished_at')
    if verification.get('status') == 'passed' and (type(finished) not in (int,float) or not 0 <= time.time()-finished < 1800):
        verification = dict(verification, status='expired')
    if toolkit and verification.get('status') != 'passed':
        return {'eligible':False,'reason':'Toolkit shipping requires a fresh source-bound native precheck receipt',
                'branch':branch,'verification':verification.get('status')}
    return {'eligible':True,'branch':branch,'head':git(root,'rev-parse','HEAD'),
            'working_tree':git(root,'status','--porcelain'),'verification':verification.get('status'),
            'toolkit_precheck_required':toolkit,'publication_performed':False}


def safe(root, relative):
    current=root
    for part in Path(relative).parts:
        current/=part
        if current.is_symlink():
            raise ValueError('Symlinked CI state refused')
    return current


def attempts(root, action, branch, error='', run_id=None, head=None):
    root=Path(git(root,'rev-parse','--show-toplevel')).resolve()
    git(root,'check-ref-format','--branch',branch)
    path=safe(root,'.claude/monitors/.ci-fix-state.json')
    lock=safe(root,'.claude/monitors/.ci-fix-state.lock')
    if action in ('begin','green') and branch != git(root,'branch','--show-current'):
        raise ValueError('CI attempt updates require the current checked-out branch')
    if action=='green' and (not run_id or not isinstance(head,str) or head!=git(root,'rev-parse','HEAD')):
        raise ValueError('Reset requires observed successful CI run ID and current exact HEAD')
    if action!='status':
        path.parent.mkdir(parents=True,exist_ok=True)
        try:
            lock.mkdir()
        except FileExistsError:
            raise ValueError('Another CI state writer holds the lock') from None
    try:
        state=json.loads(path.read_text()) if path.exists() else {}
        if not isinstance(state,dict):raise ValueError('Malformed shared CI state')
        entry=state.get(branch,{})
        if not isinstance(entry,dict) or type(entry.get('attempts',0)) is not int or entry.get('attempts',0)<0:
            raise ValueError('Malformed branch retry count')
        count=entry.get('attempts',0)
        if action=='status':return {'branch':branch,'attempts':count,'exhausted':count>=3}
        if action=='begin':
            if count>=3:raise ValueError('Three attempts exhausted; no retry started')
            entry.update(attempts=count+1,last_attempt=datetime.now(timezone.utc).isoformat(),last_error=error[:4000])
        elif action=='green':
            entry.update(attempts=0,last_success={'run_id':run_id,'head':head,'observed_at':datetime.now(timezone.utc).isoformat()})
        else:raise ValueError('Unknown retry action')
        state[branch]=entry
        fd,temp=tempfile.mkstemp(dir=path.parent,prefix='.ci-state-')
        try:
            with os.fdopen(fd,'w') as stream:
                json.dump(state,stream,indent=2);stream.write('\n');stream.flush();os.fsync(stream.fileno())
            os.replace(temp,path)
        finally:
            Path(temp).unlink(missing_ok=True)
        return {'branch':branch,'attempts':entry['attempts'],'exhausted':entry['attempts']>=3}
    finally:
        if action!='status':lock.rmdir()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project',default='.')
    parser.add_argument('action',choices=['preflight','status','begin','green'])
    parser.add_argument('--branch')
    parser.add_argument('--error',default='')
    parser.add_argument('--run-id')
    parser.add_argument('--head')
    args=parser.parse_args()
    try:
        if args.action=='preflight':result=preflight(args.project)
        else:
            if not args.branch:raise ValueError('Explicit branch required')
            result=attempts(args.project,args.action,args.branch,args.error,args.run_id,args.head)
        print(json.dumps(result,indent=2))
        return 1 if result.get('eligible') is False else 0
    except (ValueError,OSError,subprocess.SubprocessError) as error:
        parser.exit(1,'shipping: '+str(error)+'\n')


if __name__=='__main__':raise SystemExit(main())
