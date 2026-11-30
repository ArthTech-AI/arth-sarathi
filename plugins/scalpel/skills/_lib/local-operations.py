#!/usr/bin/env python3
"""Bounded local service lifecycle with process identity receipts and real HTTP checks."""
import argparse
import datetime
import json
import os
from pathlib import Path
import re
import signal
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request


def stamp():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def safe(path):
    for part in [path, *path.parents]:
        if part.is_symlink():
            raise ValueError('Symlink refused: ' + str(part))
    return path


def write(path, data):
    safe(path)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix='.service-')
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(data, stream, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def identity(pid):
    if type(pid) is not int or pid <= 1 or pid == os.getpid():
        raise ValueError('Invalid service PID')
    result = subprocess.run(['ps', '-p', str(pid), '-o', 'lstart=', '-o', 'command='], capture_output=True, text=True, timeout=5)
    if result.returncode or not result.stdout.strip():
        return None
    proc = Path('/proc') / str(pid) / 'cwd'
    if proc.exists():
        cwd = str(proc.resolve())
    else:
        result_cwd = subprocess.run(['lsof', '-a', '-p', str(pid), '-d', 'cwd', '-Fn'], capture_output=True, text=True, timeout=5)
        cwd = next((line[1:] for line in result_cwd.stdout.splitlines() if line.startswith('n')), None)
    if not cwd:
        remaining = subprocess.run(['ps', '-p', str(pid), '-o', 'stat='], capture_output=True, text=True, timeout=5)
        if remaining.returncode or not remaining.stdout.strip() or remaining.stdout.strip().startswith('Z'):
            return None
        raise ValueError('Cannot verify process working directory')
    return {'pid': pid, 'cwd': cwd, 'start_and_command': result.stdout.strip()}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def health(url):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ('http', 'https') or parsed.hostname not in ('localhost', '127.0.0.1', '::1') or parsed.username or parsed.password or parsed.fragment:
        raise ValueError('Local health URL must use HTTP(S) loopback without credentials or fragments')
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        with opener.open(url, timeout=2) as response:
            return {'at': stamp(), 'healthy': 200 <= response.status < 300, 'status_code': response.status}
    except urllib.error.HTTPError as error:
        status = error.code
        error.close()
        return {'at': stamp(), 'healthy': False, 'status_code': status}
    except (OSError, urllib.error.URLError) as error:
        return {'at': stamp(), 'healthy': False, 'error': str(error)}


def listener_owned(url, pid):
    parsed = urllib.parse.urlsplit(url)
    port = parsed.port or (443 if parsed.scheme == 'https' else 80)
    result = subprocess.run(['lsof', '-nP', '-iTCP:' + str(port), '-sTCP:LISTEN', '-t'], capture_output=True, text=True, timeout=5)
    listeners = {int(line) for line in result.stdout.splitlines() if line.isdigit()}
    return listeners == {pid}


def load(path, project):
    if not path.exists():
        return None
    data = json.loads(path.read_text())
    if not isinstance(data, dict) or data.get('version') != 1 or data.get('project') != str(project) or not isinstance(data.get('identity'), dict):
        raise ValueError('Invalid service ownership receipt')
    return data


def owned(data, project):
    expected = data['identity']
    working = Path(data.get('working_directory', str(project))).resolve()
    if not working.is_relative_to(project) or expected.get('cwd') != str(working):
        raise ValueError('Service receipt does not belong to project')
    actual = identity(expected.get('pid'))
    if actual is not None and actual != expected:
        raise ValueError('Process identity changed; refusing to signal or trust PID')
    return actual


def stop(data, project, timeout):
    actual = owned(data, project)
    if actual is None:
        return {'stopped': True, 'already_exited': True}
    os.kill(actual['pid'], signal.SIGTERM)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        # Reap only our own child; previous invocations are reaped by their parent.
        try:
            os.waitpid(actual['pid'], os.WNOHANG)
        except ChildProcessError:
            pass
        current = identity(actual['pid'])
        if current is None or current != actual:
            return {'stopped': True, 'signal': 'SIGTERM'}
        time.sleep(.1)
    return {'stopped': False, 'signal': 'SIGTERM', 'error': 'Graceful stop timed out; no force kill attempted'}


def run(project, service, action, command=None, url=None, startup=10, stability=8, stop_timeout=5, cwd=None):
    project = Path(project).resolve()
    if not project.is_dir() or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]*', service):
        raise ValueError('Project directory and safe service name required')
    if not 0 < startup <= 60 or not 0 < stability <= 60 or not 0 < stop_timeout <= 30:
        raise ValueError('Timeouts must be positive and bounded (startup/stability<=60, stop<=30)')
    working = Path(cwd).resolve() if cwd else project
    if not working.is_relative_to(project) or not working.is_dir():
        raise ValueError('Service working directory must be inside project')
    folder = safe(project / '.arth/local-services')
    receipt = safe(folder / (service + '.json'))
    if action == 'status':
        data = load(receipt, project)
        if not data:
            return {'service': service, 'status': 'UNKNOWN', 'reason': 'No ownership receipt; untracked processes are never signalled'}
        actual = owned(data, project)
        listener = bool(actual and listener_owned(data['health_url'], actual['pid']))
        measured = health(data['health_url']) if listener else None
        return {'service': service, 'status': 'RUNNING' if actual else 'EXITED', 'identity': actual,
                'listener_owned': listener, 'health': measured,
                'application_health': ('healthy' if measured['healthy'] else 'unhealthy') if measured else 'unverified',
                'last_receipt': data}
    folder.mkdir(parents=True, exist_ok=True)
    lock = safe(folder / (service + '.lock'))
    try:
        lock.mkdir()
    except FileExistsError:
        raise ValueError('Service operation already locked')
    child = None
    try:
        data = load(receipt, project)
        if action != 'stop':
            command = command or (data or {}).get('command')
            url = url or (data or {}).get('health_url')
            if cwd is None and data:
                working = Path(data.get('working_directory', str(project))).resolve()
            if not working.is_relative_to(project) or not working.is_dir():
                raise ValueError('Invalid service working directory')
            if not isinstance(command, list) or not command or not all(isinstance(x, str) and x for x in command):
                raise ValueError('Explicit service argv required')
            executable = (working / command[0]).resolve() if '/' in command[0] else shutil.which(command[0])
            if not executable or not Path(executable).is_file() or not os.access(executable, os.X_OK):
                raise ValueError('Service executable is missing or not executable; current service preserved')
            if not url:
                raise ValueError('Explicit loopback health URL required')
            health(url)  # validate URL before stopping any tracked service
        if action in ('stop', 'restart') and data:
            result = stop(data, project, stop_timeout)
            if not result['stopped']:
                return dict(result, service=service, status='STOP_FAILED')
            data.update(status='STOPPED', stopped_at=stamp())
            write(receipt, data)
        if action == 'stop':
            return {'service': service, 'status': 'STOPPED' if data else 'UNKNOWN', 'signalled': bool(data and result.get('signal') == 'SIGTERM')}
        if data and action == 'start' and owned(data, project):
            raise ValueError('Tracked service already running; use restart')
        command = command or (data or {}).get('command')
        url = url or (data or {}).get('health_url')
        if not isinstance(command, list) or not command or not all(isinstance(x, str) and x for x in command):
            raise ValueError('Explicit service argv required')
        if not url:
            raise ValueError('Explicit loopback health URL required')
        before = health(url)
        if before['healthy']:
            raise ValueError('Health endpoint already responds; refusing to start over an untracked/remaining service')
        log = safe(folder / (service + '.log'))
        with log.open('ab') as output:
            child = subprocess.Popen(command, cwd=working, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
        time.sleep(.1)
        if child.poll() is not None:
            return {'service': service, 'status': 'CRASHED', 'exit_code': child.returncode, 'log': str(log)}
        process = identity(child.pid)
        if process is None or process['cwd'] != str(working):
            raise ValueError('Spawned process identity is not project-owned')
        data = {'version': 1, 'project': str(project), 'service': service, 'identity': process, 'command': command, 'working_directory': str(working),
                'health_url': url, 'started_at': stamp(), 'status': 'STARTING', 'log': str(log), 'health_before': before}
        write(receipt, data)
        deadline = time.monotonic() + startup
        first = health(url)
        while not first['healthy'] and child.poll() is None and time.monotonic() < deadline:
            time.sleep(.2)
            first = health(url)
        data['health_initial'] = first
        if first['healthy'] and child.poll() is None:
            time.sleep(stability)
            after = health(url)
            process_alive = child.poll() is None
            process_matches = process_alive and identity(child.pid) == process
            listener = process_matches and listener_owned(url, child.pid)
            status = ('CRASHED' if not process_alive else 'UNVERIFIED' if not process_matches or not listener
                      else 'UNHEALTHY' if not after['healthy'] else 'STABLE')
            data.update(health_after=after, stability_seconds=stability, listener_owned=bool(listener),
                        process_identity_verified=bool(process_matches), status=status)
        else:
            data['status'] = 'CRASHED' if child.poll() is not None else 'UNHEALTHY'
        data['checked_at'] = stamp()
        if data['status'] != 'STABLE':
            data['cleanup'] = stop(data, project, stop_timeout)
        write(receipt, data)
        return data
    except Exception:
        if child is not None and child.poll() is None:
            child.terminate()  # exact child created by this invocation, never a discovered PID
            try:
                child.wait(timeout=stop_timeout)
            except subprocess.TimeoutExpired:
                pass
        raise
    finally:
        lock.rmdir()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', default=os.getcwd())
    parser.add_argument('--service', required=True)
    parser.add_argument('--cwd', help='Calibrated service working directory within project')
    parser.add_argument('--health-url')
    parser.add_argument('--startup-seconds', type=float, default=10)
    parser.add_argument('--stability-seconds', type=float, default=8)
    parser.add_argument('--stop-seconds', type=float, default=5)
    parser.add_argument('action', choices=['start', 'restart', 'stop', 'status'])
    parser.add_argument('command', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ['--'] else args.command
    try:
        data = run(args.project, args.service, args.action, command, args.health_url, args.startup_seconds, args.stability_seconds, args.stop_seconds, args.cwd)
        print(json.dumps(data, indent=2))
        return 0 if data['status'] in ('STABLE', 'STOPPED', 'RUNNING', 'EXITED') else 1
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        parser.exit(1, 'local-operations: ' + str(error) + '\n')


if __name__ == '__main__':
    raise SystemExit(main())
