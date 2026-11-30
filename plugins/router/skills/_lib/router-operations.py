#!/usr/bin/env python3
"""Observed router administration; never executes a model or guesses capacity."""
import argparse
import importlib.util
import json
import math
import os
from pathlib import Path
import sys
import urllib.error
import urllib.request


def load(name, installed, source):
    path=Path(__file__).with_name(installed)
    if not path.exists():path=Path(__file__).resolve().parents[2]/source
    spec=importlib.util.spec_from_file_location(name,path)
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
    return mod


def request(path,payload,env):
    route=load('router_native','codex-route.py','bin/codex-route.py')
    url=route.shared.endpoint(env.get('ARTH_ROUTER_URL',''))
    token=env.get('ARTH_ROUTER_TOKEN') or env.get('ARTH_PLATFORM_TOKEN')
    if not token:
        try:token=route.shared.credentials(Path('/nonexistent-arth-router-project'),environ={})
        except ValueError:token=None
    headers={'Content-Type':'application/json'}
    if token:headers['Authorization']='Bearer '+token
    req=urllib.request.Request(url+path, data=json.dumps(payload).encode() if payload is not None else None,
                               headers=headers,method='POST' if payload is not None else 'GET')
    try:
        with urllib.request.build_opener(route.NoRedirect).open(req,timeout=3) as response:
            raw=response.read(1024*1024+1)
    except urllib.error.HTTPError as error:
        code=error.code;error.close();raise ValueError('Router HTTP '+str(code)) from None
    except OSError:
        raise ValueError('Router transport unavailable; no operation confirmed') from None
    if len(raw)>1024*1024:raise ValueError('Oversized router response')
    result=json.loads(raw)
    if not isinstance(result,(dict,list)):raise ValueError('Malformed router response')
    return result


def operate(project,action,payload=None,env=None,transport=None):
    setup=load('router_setup','setup.py','skills/_lib/codex-setup.py')
    env=setup.router_env(project,dict(os.environ if env is None else env))
    if not env.get('ARTH_ROUTER_URL'):raise ValueError('Router endpoint unavailable; run router-setup')
    # Validate even when a fixture transport is injected.
    setup.endpoint(env['ARTH_ROUTER_URL'])
    paths={'status':'/health','summary':'/usage/summary','pools':'/policy/pools','catalog':'/catalog/models','outcome':'/outcome'}
    if action not in paths:raise ValueError('Unsupported router operation')
    if action=='outcome':
        if not isinstance(payload,dict) or not isinstance(payload.get('decision_id'),str) or not payload['decision_id'].strip() or type(payload.get('success')) is not bool:
            raise ValueError('Observed decision ID and success boolean required')
        tokens=payload.get('tokens')
        if not isinstance(tokens,dict) or not all(type(tokens.get(k)) is int and tokens[k]>=0 for k in ('input','output')):
            raise ValueError('Observed nonnegative input/output token counts required; unknown is not zero')
        cost=payload.get('actual_cost_usd')
        if cost is not None and (type(cost) not in (int,float) or not math.isfinite(cost) or cost<0):
            raise ValueError('Invalid observed cost')
        if 'overridden' in payload and type(payload['overridden']) is not bool:raise ValueError('overridden must be boolean')
        if set(payload)-{'decision_id','success','tokens','actual_cost_usd','overridden'}:raise ValueError('Unexpected outcome fields')
    elif payload is not None:raise ValueError('Read operation does not accept outcome data')
    result=(transport or request)(paths[action],payload,env)
    if not isinstance(result,(dict,list)):raise ValueError('Malformed router response')
    return {'operation':action,'observed':result,'model_execution':False,'capacity_inferred':False}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project',default='.')
    parser.add_argument('action',choices=['status','summary','pools','catalog','outcome'])
    args=parser.parse_args()
    try:
        payload=json.loads(sys.stdin.read(1024*1024)) if args.action=='outcome' else None
        print(json.dumps(operate(args.project,args.action,payload),indent=2));return 0
    except (ValueError,OSError) as error:parser.exit(1,'router: '+str(error)+'\n')


if __name__=='__main__':raise SystemExit(main())
