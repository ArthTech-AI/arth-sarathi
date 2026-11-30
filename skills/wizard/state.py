#!/usr/bin/env python3
"""Safely read and update the wizard's Claude-compatible project checkpoint."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile

ROLES = ('pm', 'founder', 'designer', 'marketer')
WORKFLOWS = {
    'pm': 'plan-and-ship',
    'founder': 'build-and-ship',
    'designer': 'design-validate-ship',
    'marketer': 'research-position-launch',
}
STATE_NAME = '.wizard-state.json'
MAX_STATE_BYTES = 256 * 1024


class StateError(Exception):
    pass


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def project_root(value):
    try:
        root = Path(value).resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise StateError(f'Project root is unavailable: {exc}') from exc
    if not root.is_dir():
        raise StateError('Project root must be a directory')
    return root


def state_path(root, create=False):
    directory = root / '.claude'
    if directory.is_symlink():
        raise StateError('Refusing a symlinked .claude directory')
    if not directory.exists():
        if not create:
            return directory / STATE_NAME
        directory.mkdir(mode=0o700)
    if not directory.is_dir():
        raise StateError('.claude is not a directory')
    path = directory / STATE_NAME
    if path.is_symlink():
        raise StateError('Refusing a symlinked wizard state file')
    return path


def load(root):
    path = state_path(root)
    if not path.exists():
        return None, 'missing'
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_STATE_BYTES:
            raise StateError('Wizard state is not a bounded regular file')
        raw = path.read_bytes()
        data = json.loads(raw)
    except StateError:
        raise
    except (OSError, ValueError) as exc:
        raise StateError(f'Wizard state is unreadable or invalid: {exc}') from exc
    if not isinstance(data, dict):
        raise StateError('Wizard state must be a JSON object')
    role = data.get('role')
    step = data.get('current_step')
    done = data.get('steps_completed', [])
    outputs = data.get('step_outputs', {})
    if role not in ROLES or not isinstance(data.get('active_workflow'), str):
        raise StateError('Wizard state has an unknown role or workflow')
    if isinstance(step, bool) or not isinstance(step, int) or not 1 <= step <= 5:
        raise StateError('Wizard state has an invalid current_step')
    if not isinstance(done, list) or any(isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= 5 for n in done):
        raise StateError('Wizard state has invalid steps_completed')
    if not isinstance(outputs, dict):
        raise StateError('Wizard state has invalid step_outputs')
    return data, hashlib.sha256(raw).hexdigest()


def emit(value):
    print(json.dumps(value, ensure_ascii=False, sort_keys=True))


def require_revision(actual, expected):
    if expected is None:
        raise StateError('Updates require the revision returned by status')
    if actual != expected:
        raise StateError('Wizard progress changed since it was read; refresh status before updating')


def atomic_save(root, path, data):
    payload = (json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode()
    if len(payload) > MAX_STATE_BYTES:
        raise StateError('Wizard state exceeds the size limit')
    fd, temp_name = tempfile.mkstemp(prefix='.wizard-state-', suffix='.tmp', dir=path.parent)
    temp = Path(temp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        if path.is_symlink():
            raise StateError('Refusing a state-file symlink created during update')
        os.replace(temp, path)
        try:
            dir_fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass
    _, revision = load(root)
    return revision


def role_from_config(root):
    shared = root / '.claude'
    if shared.is_symlink():
        raise StateError('Refusing a symlinked .claude directory')
    config = shared / '.claude-agents.conf'
    if config.is_symlink():
        raise StateError('Refusing a symlinked shared role configuration')
    if not config.exists():
        emit({'user_role': None})
        return
    try:
        if not config.is_file() or config.stat().st_size > 64 * 1024:
            raise StateError('Shared role configuration is not a bounded regular file')
        content = config.read_text(encoding='utf-8')
    except OSError as exc:
        raise StateError(f'Shared role configuration is unreadable: {exc}') from exc
    found = None
    for line in content.splitlines():
        match = re.fullmatch(r'\s*USER_ROLE\s*=\s*["\']?([A-Za-z_-]+)["\']?\s*(?:#.*)?', line)
        if match:
            found = match.group(1).lower()
            break
    emit({'user_role': found if found in ROLES else None})


def command(args):
    root = project_root(args.root)
    if args.operation == 'role':
        role_from_config(root)
        return

    current, revision = load(root)
    if args.operation == 'status':
        emit({'state': current, 'revision': revision})
        return

    require_revision(revision, args.expect_revision)
    if args.operation == 'reset':
        if current is None:
            emit({'state': None, 'revision': 'missing'})
            return
        state_path(root).unlink()
        emit({'state': None, 'revision': 'missing'})
        return

    if args.operation == 'start':
        if args.role not in ROLES:
            raise StateError(f'Role must be one of: {", ".join(ROLES)}')
        step = args.step
        if isinstance(step, bool) or not 1 <= step <= 5:
            raise StateError('Starting step must be 1–5')
        data = {
            'role': args.role,
            'active_workflow': WORKFLOWS[args.role],
            'current_step': step,
            'steps_completed': [],
            'step_outputs': {},
            'started_at': now(),
            'last_active': now(),
        }
        new_revision = atomic_save(root, state_path(root, create=True), data)
        emit({'state': data, 'revision': new_revision})
        return

    if current is None:
        raise StateError('No wizard state exists; start a workflow first')
    step = args.step
    summary = ' '.join(args.summary.split())
    if not 1 <= step <= 5 or not summary or len(summary) > 300:
        raise StateError('Step must be 1–5 and summary must contain 1–300 characters')
    outputs = current.setdefault('step_outputs', {})
    record = outputs.get(str(step), {})
    if not isinstance(record, dict):
        record = {}
    record['summary'] = summary
    if args.file:
        relative = Path(args.file)
        if relative.is_absolute() or '..' in relative.parts:
            raise StateError('Output reference must be a project-relative path')
        record['file'] = relative.as_posix()
    outputs[str(step)] = record
    completed = current.setdefault('steps_completed', [])
    if step not in completed:
        completed.append(step)
    completed.sort()
    current['current_step'] = min(step + 1, 5)
    current['last_active'] = now()
    new_revision = atomic_save(root, state_path(root), current)
    emit({'state': current, 'revision': new_revision})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('role', 'status', 'start', 'complete', 'reset'))
    parser.add_argument('--root', default='.')
    parser.add_argument('--expect-revision')
    parser.add_argument('--role', choices=ROLES)
    parser.add_argument('--step', type=int, default=1)
    parser.add_argument('--summary', default='')
    parser.add_argument('--file')
    args = parser.parse_args()
    try:
        command(args)
    except StateError as exc:
        parser.exit(2, f'error: {exc}\n')


if __name__ == '__main__':
    main()
