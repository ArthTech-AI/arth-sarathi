"""Run local checks; store a Git-state-bound receipt in .arth/codex/verification/result.json."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

STATE = '.arth/codex/verification/result.json'
CONFIG = '.agents/arth-checks.json'
LOCK = '.arth/codex/verification/run.lock'


def git(project, *args):
    return subprocess.run(['git', '-C', str(project), *args], check=True, capture_output=True, timeout=15).stdout


def safe(project, relative):
    rel = Path(relative)
    if rel.is_absolute() or '..' in rel.parts:
        raise ValueError('Expected a project-relative path')
    current = project
    for part in rel.parts:
        current /= part
        if current.is_symlink():
            raise ValueError('Managed/check paths must not be symlinks')
    return current


def fingerprint(project):
    paths = git(project, 'ls-files', '-z', '--cached', '--others', '--exclude-standard').split(b'\0')
    if len(paths) > 50000:
        raise ValueError('Too many files to verify')
    result = {'HEAD': git(project, 'rev-parse', 'HEAD').decode().strip(),
              'index': hashlib.sha256(git(project, 'diff', '--cached', '--binary')).hexdigest()}
    for raw in sorted(set(paths) | {CONFIG.encode()}):
        if not raw:
            continue
        relative = os.fsdecode(raw)
        if (relative.startswith(('.arth/codex/verification/', '.arth/workflows/'))
                or relative in ('.claude/.goals/current.json', '.claude/.workflow-state.json')
                or '__pycache__' in Path(relative).parts):
            continue
        file = project / relative
        if file.is_symlink():
            result[relative] = ['symlink', os.readlink(file)]
        elif file.is_file():
            # Do not follow a replaced parent directory into another project.
            safe(project, relative)
            if file.stat().st_size > 32 * 1024 * 1024:
                raise ValueError('File too large for local verification receipt')
            result[relative] = [file.stat().st_mode & 0o777, hashlib.sha256(file.read_bytes()).hexdigest()]
        elif not file.exists():
            result[relative] = None
        else:
            raise ValueError('Unsupported tracked path (including submodules)')
    return hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()


def save(project, value):
    file = safe(project, STATE)
    file.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=file.parent, prefix='.result-')
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(value, stream, indent=2)
        os.replace(temp, file)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def checks_for(project, explicit):
    if explicit:
        checks = [{'name': f'check-{i + 1}', 'argv': json.loads(value), 'cwd': '.'} for i, value in enumerate(explicit)]
    else:
        file = safe(project, CONFIG)
        if not file.is_file():
            raise ValueError('No checks configured; provide --check JSON_ARGV or .agents/arth-checks.json')
        config = json.loads(file.read_text())
        if not isinstance(config, dict):
            raise ValueError('Checks configuration must be an object')
        checks = config.get('checks')
    if not isinstance(checks, list) or not 1 <= len(checks) <= 30:
        raise ValueError('Expected 1–30 checks')
    for check in checks:
        if not isinstance(check, dict):
            raise ValueError('Invalid check')
        argv = check.get('argv')
        if not isinstance(argv, list) or not argv or not all(isinstance(v, str) and v and '\0' not in v for v in argv):
            raise ValueError('Each check needs a nonempty argv array')
        if not isinstance(check.get('name'), str) or not check['name'].strip():
            raise ValueError('Each check needs a name')
        if not safe(project, check.get('cwd', '.')).is_dir():
            raise ValueError('Check cwd must be a directory inside the project')
    return checks


def run_check(project, check, timeout):
    start = time.monotonic()
    result = {'name': check['name'], 'argv': check['argv'], 'cwd': check.get('cwd', '.')}
    with tempfile.TemporaryFile() as output:
        try:
            with subprocess.Popen(check['argv'], cwd=safe(project, check.get('cwd', '.')),
                                  stdout=output, stderr=subprocess.STDOUT, start_new_session=os.name == 'posix') as process:
                try:
                    process.wait(timeout=timeout)
                    result.update(status='passed' if process.returncode == 0 else 'failed', exit_code=process.returncode)
                except subprocess.TimeoutExpired:
                    if os.name == 'posix':
                        os.killpg(process.pid, signal.SIGKILL)
                    else:
                        process.kill()
                    process.wait()
                    result.update(status='timeout', exit_code=None)
        except OSError as exc:
            result.update(status='not-started', exit_code=None, error_type=type(exc).__name__)
        output.seek(0, os.SEEK_END)
        length = output.tell()
        output.seek(max(0, length - 8000))
        result['output_tail'] = output.read().decode(errors='replace')
    result['seconds'] = round(time.monotonic() - start, 3)
    return result


def _run(project, explicit=(), timeout=120):
    safe(project, STATE)
    # Invalidate a previous passing receipt even if configuration/inspection now fails.
    save(project, {'schema_version': 1, 'status': 'running', 'started_at': time.time()})
    try:
        checks = checks_for(project, explicit)
        before = fingerprint(project)
        results = [run_check(project, check, timeout) for check in checks]
        after = fingerprint(project)
        status = 'passed' if before == after and all(r['status'] == 'passed' for r in results) else 'failed'
        receipt = {'schema_version': 1, 'status': status, 'state': after, 'source_unchanged': before == after,
                   'finished_at': time.time(), 'checks': results,
                   'scope': 'Git-tracked and nonignored source excluding verification/workflow state; configured checks only, not a release authorization'}
    except (ValueError, TypeError, OSError, subprocess.SubprocessError) as exc:
        receipt = {'schema_version': 1, 'status': 'failed', 'reason': str(exc), 'checks': []}
    save(project, receipt)
    return receipt


def run(project, explicit=(), timeout=120):
    lock = safe(project, LOCK)
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        with lock.open('x') as stream:
            stream.write(str(os.getpid()))
    except FileExistsError:
        return {'status': 'running', 'reason': 'Another check run owns the lock; no checks started'}
    try:
        return _run(project, explicit, timeout)
    finally:
        lock.unlink()


def status(project):
    if safe(project, LOCK).exists():
        return {'status': 'running'}
    file = safe(project, STATE)
    if not file.is_file():
        return {'status': 'unverified'}
    receipt = json.loads(file.read_text())
    if not isinstance(receipt, dict) or receipt.get('schema_version') != 1:
        raise ValueError('Invalid verification receipt')
    if receipt.get('status') == 'passed' and (receipt.get('source_unchanged') is not True
        or not isinstance(receipt.get('checks'), list) or not receipt['checks']
        or not all(isinstance(check, dict) and check.get('status') == 'passed' and check.get('exit_code') == 0
                   for check in receipt['checks'])):
        raise ValueError('Passing receipt has no valid check evidence')
    if receipt.get('status') == 'passed' and receipt.get('state') != fingerprint(project):
        return dict(receipt, status='stale')
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('run', 'status'))
    parser.add_argument('project', nargs='?', default='.')
    parser.add_argument('--check', action='append', default=[], help='JSON argv array; repeat for multiple checks')
    parser.add_argument('--timeout', type=int, default=120, help='Per-check timeout in seconds')
    args = parser.parse_args()
    try:
        if not 1 <= args.timeout <= 3600:
            raise ValueError('Timeout must be 1–3600 seconds')
        project = Path(git(Path(args.project).resolve(), 'rev-parse', '--show-toplevel').decode().strip()).resolve()
        result = run(project, args.check, args.timeout) if args.action == 'run' else status(project)
        print(json.dumps(result, indent=2))
        return 0 if result['status'] == 'passed' else 1
    except (ValueError, TypeError, OSError, subprocess.SubprocessError) as exc:
        print(json.dumps({'status': 'unverified', 'reason': str(exc)}))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
