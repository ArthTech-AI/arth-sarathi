#!/usr/bin/env python3
"""Shared Claude/Codex goal and autopilot checkpoints. No model or network calls."""
import argparse
from contextlib import contextmanager
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
import uuid

FILES = {'goal': '.claude/.goals/current.json', 'autopilot': '.claude/.workflow-state.json'}
LOCK = '.arth/workflows/control.lock'
MAX_BYTES = 2 * 1024 * 1024


def now():
    return datetime.now(timezone.utc).isoformat()


def safe(root, relative):
    path = Path(relative)
    if path.is_absolute() or '..' in path.parts:
        raise ValueError('Expected project-relative path')
    current = root
    for part in path.parts:
        current /= part
        if current.is_symlink():
            raise ValueError('Workflow paths must not contain symlinks')
    return current


def read(root, kind):
    file = safe(root, FILES[kind])
    if not file.exists():
        return None, None
    if file.stat().st_size > MAX_BYTES:
        raise ValueError('Workflow state exceeds size limit')
    raw = file.read_bytes()
    state = json.loads(raw)
    if not isinstance(state, dict):
        raise ValueError('Workflow state must be an object; existing data preserved')
    return state, hashlib.sha256(raw).hexdigest()


def write(root, kind, state):
    file = safe(root, FILES[kind])
    raw = (json.dumps(state, indent=2) + '\n').encode()
    if len(raw) > MAX_BYTES:
        raise ValueError('Workflow state exceeds size limit')
    file.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.checkpoint-', dir=file.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw)
        os.replace(temporary, file)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def archive(root, state):
    """Archive one explicitly cleared/replaced goal without overwriting history."""
    if not isinstance(state.get('id'), str) or not isinstance(state.get('slug'), str):
        raise ValueError('Goal archive requires its existing id and slug')
    if not all(c.isalnum() or c in '-_' for c in state['id'] + state['slug']):
        raise ValueError('Goal id and slug contain unsafe archive characters')
    destination = safe(root, f".claude/.goals/archive/{state['id']}-{state['slug']}.json")
    if destination.exists():
        raise ValueError(f'Goal archive already exists; preserved: {destination.relative_to(root)}')
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Link then unlink the canonical checkpoint. Creating the archive link is
    # atomic and fails rather than overwriting a colliding historical record.
    current = safe(root, FILES['goal'])
    try:
        os.link(current, destination)
    except FileExistsError:
        raise ValueError(f'Goal archive already exists; preserved: {destination.relative_to(root)}') from None
    current.unlink()
    return str(destination.relative_to(root))


@contextmanager
def lock(root):
    file = safe(root, LOCK)
    file.parent.mkdir(parents=True, exist_ok=True)
    try:
        with file.open('x') as stream:
            stream.write(str(os.getpid()))
    except FileExistsError:
        raise ValueError('Another workflow update holds the lock; inspect its PID before recovery') from None
    try:
        yield
    finally:
        file.unlink()


def verification(root):
    sibling = Path(__file__).with_name('verify.py')
    file = sibling if sibling.is_file() else Path(__file__).with_name('codex-verify.py')
    spec = importlib.util.spec_from_file_location('workflow_verify', file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.status(root)


def validate(state, kind):
    collection = 'requirements' if kind == 'goal' else 'completion_criteria'
    for field in (collection, 'evidence', *(['subtasks'] if kind == 'goal' else ['priority_queue'])):
        items = state.get(field, [])
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            raise ValueError(f'{field} must be an array of objects')
    for field in (collection, 'evidence', *(['subtasks'] if kind == 'goal' else [])):
        ids = [entry.get('id') for entry in state.get(field, [])]
        if any(not isinstance(key, str) or not key for key in ids) or len(ids) != len(set(ids)):
            raise ValueError(f'{field} needs unique nonempty IDs')
    if kind == 'goal':
        if state.get('status') not in ('clarifying', 'proposed', 'active', 'paused', 'awaiting_pr', 'done', 'cleared'):
            raise ValueError('Invalid goal status')
        if not isinstance(state.get('stops', {}), dict) or not isinstance(state.get('cost', {}), dict):
            raise ValueError('Invalid goal controls')
    else:
        if state.get('mode') not in ('autopilot', 'paused', 'idle', 'stopped'):
            raise ValueError('Invalid autopilot mode')
        if state.get('phase') not in ('assess', 'classify', 'verify', 'plan', 'implement', 'qa',
                                    'self-review', 'pr', 'awaiting_merge', 'post-merge', 'blocked', 'paused', 'done', 'stopped'):
            raise ValueError('Invalid autopilot phase')


def status(root, kind):
    state, revision = read(root, kind)
    return {'kind': kind, 'path': FILES[kind], 'revision': revision, 'state': state,
            'verification': verification(root).get('status', 'unverified') if state else 'unverified'}


def completed(state, kind):
    return state.get('status') == 'done' if kind == 'goal' else state.get('phase') == 'done'


def ensure_completion(root, state, kind):
    if not completed(state, kind):
        return
    criteria = state.get('requirements' if kind == 'goal' else 'completion_criteria', [])
    if not criteria or not all(c.get('satisfied') is True for c in criteria):
        raise ValueError('Completion requires satisfied acceptance criteria')
    evidence = {e.get('id'): e for e in state.get('evidence', [])}
    if not all(c.get('evidence_id') in evidence for c in criteria):
        raise ValueError('Every criterion must reference evidence')
    if kind == 'goal' and (not state.get('subtasks') or any(s.get('status') != 'done' for s in state['subtasks'])):
        raise ValueError('Completion requires all subtasks done')
    if any(e.get('verified') is False for e in state.get('evidence', []) if e.get('kind') in ('git-diff', 'file', 'test-result')):
        raise ValueError('Unverified work remains')
    receipt = verification(root)
    if receipt.get('status') != 'passed':
        raise ValueError('Completion requires fresh passing verification; run the configured checks')
    for criterion in criteria:
        proof = evidence[criterion['evidence_id']]
        if proof.get('kind') != 'test-result':
            raise ValueError('Completion requires recorded checks for every criterion; external or file claims need an executable acceptance check')
        expected_checks = [{key: check[key] for key in ('name', 'argv', 'exit_code')} for check in receipt['checks']]
        if (proof.get('verified') is not True
                or proof.get('checks') != expected_checks
                or proof.get('source_state') != receipt.get('state')
                or criterion['id'] not in proof.get('satisfies', [])):
            raise ValueError('Acceptance evidence is stale or does not cover this criterion; rerun and record its checks')


def merge_fields(state, payload):
    for key, value in payload.items():
        if isinstance(value, dict) and isinstance(state.get(key), dict):
            merge_fields(state[key], value)
        else:
            state[key] = value


def update(root, kind, action, payload=None, revision=None, satisfies=()):
    with lock(root):
        state, current = read(root, kind)
        if action == 'init':
            if state is not None:
                raise ValueError('An existing checkpoint must be resumed or explicitly archived, not overwritten')
            if not isinstance(payload, dict):
                raise ValueError('Supply a JSON object on stdin')
            state = {'id': 'g_' + uuid.uuid4().hex, 'started_at': now(), 'evidence': [],
                    **({'status': 'clarifying', 'mode': 'full', 'requirements': [], 'subtasks': [],
                        'stops': {'auto_continue': False, 'blocked_reason': None}, 'cost': {'turns_taken': 0}}
                        if kind == 'goal' else {'mode': 'autopilot', 'phase': 'assess', 'priority_queue': [],
                                               'completion_criteria': [], 'attempts': {'qa_fixes': 0}}), **payload}
        else:
            if state is None:
                raise ValueError('No saved workflow')
            if not revision or revision != current:
                raise ValueError('Checkpoint changed; reread status and reconcile before updating')
            if action == 'archive':
                if kind != 'goal':
                    raise ValueError('Only goals can be archived')
                if not isinstance(state.get('id'), str) or not isinstance(state.get('slug'), str):
                    raise ValueError('Goal archive requires its existing id and slug')
                destination = safe(root, f".claude/.goals/archive/{state['id']}-{state['slug']}.json")
                if destination.exists():
                    raise ValueError(f'Goal archive already exists; preserved: {destination.relative_to(root)}')
                if state.get('status') not in ('done', 'cleared'):
                    state['status'] = 'cleared'
                state['updated_at'] = now()
                validate(state, kind)
                ensure_completion(root, state, kind)
                if read(root, kind)[1] != current:
                    raise ValueError('Checkpoint changed during validation; reread and reconcile')
                write(root, kind, state)
                archived = archive(root, state)
                return {'kind': kind, 'path': FILES[kind], 'archive': archived, 'revision': None,
                        'state': state, 'verification': verification(root).get('status', 'unverified')}
            elif action == 'checkpoint':
                if not isinstance(payload, dict):
                    raise ValueError('Supply a JSON object on stdin')
                merge_fields(state, payload)  # Preserve unmentioned nested Claude fields too.
            elif action == 'pause':
                if completed(state, kind) or state.get('status') == 'cleared':
                    raise ValueError('Cannot pause a completed or cleared workflow')
                if kind == 'goal':
                    if state.get('status') != 'active':
                        raise ValueError('Resolve the existing goal gate before pausing')
                    state['status'] = 'paused'
                    state['paused_from'] = 'active'
                    state.setdefault('stops', {})['auto_continue'] = False
                else:
                    state['mode'] = 'paused'
            elif action == 'resume':
                if completed(state, kind) or state.get('status') == 'cleared' or state.get('mode') == 'stopped':
                    raise ValueError('Cannot resume a completed or cleared workflow')
                if kind == 'goal':
                    if state.get('status') not in ('paused', 'active'):
                        raise ValueError('Resolve the existing goal gate before resuming')
                    if state.get('blocked_reason'):
                        raise ValueError('Resolve the saved blocked reason before resuming')
                    if state.get('paused_from', 'active') != 'active':
                        raise ValueError('Resolve the saved goal gate before resuming')
                    state['status'] = 'active'
                    state.pop('paused_from', None)
                    # Codex has no verified auto-continuation lifecycle here; explicit
                    # resume advances work only in the current session.
                    state.setdefault('stops', {})['auto_continue'] = False
                else:
                    if state.get('phase') in ('blocked', 'awaiting_merge', 'paused'):
                        raise ValueError('Resolve the saved autopilot gate before resuming')
                    state['mode'] = 'autopilot'
            elif action == 'record-checks':
                receipt = verification(root)
                if receipt.get('status') != 'passed':
                    raise ValueError('No fresh passing verification receipt')
                criteria = state.get('requirements' if kind == 'goal' else 'completion_criteria', [])
                if set(satisfies) - {c.get('id') for c in criteria}:
                    raise ValueError('Unknown acceptance criterion')
                entry = {'id': 'e_' + uuid.uuid4().hex, 'kind': 'test-result', 'verified': True,
                         'ref': '.arth/codex/verification/result.json', 'source_state': receipt['state'],
                         'checks': [{k: check[k] for k in ('name', 'argv', 'exit_code')} for check in receipt['checks']],
                         'satisfies': list(satisfies), 'captured_at': now()}
                state.setdefault('evidence', []).append(entry)
                for criterion in criteria:
                    if criterion['id'] in satisfies:
                        criterion.update(satisfied=True, evidence_id=entry['id'])
            else:
                raise ValueError('Unsupported workflow action')
        state['updated_at'] = now()
        validate(state, kind)
        ensure_completion(root, state, kind)
        if read(root, kind)[1] != current:
            raise ValueError('Checkpoint changed during validation; reread and reconcile')
        write(root, kind, state)
    return status(root, kind)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kind', choices=tuple(FILES))
    parser.add_argument('action', choices=('status', 'init', 'checkpoint', 'pause', 'resume', 'archive', 'record-checks'))
    parser.add_argument('project', nargs='?', default='.')
    parser.add_argument('--revision', help='Revision from the last status; required for every mutation after init')
    parser.add_argument('--satisfies', action='append', default=[], help='Criterion ID covered by configured checks')
    args = parser.parse_args()
    try:
        root = Path(subprocess.run(['git', '-C', args.project, 'rev-parse', '--show-toplevel'],
                                  capture_output=True, text=True, check=True, timeout=10).stdout.strip()).resolve()
        payload = None
        if args.action in ('init', 'checkpoint'):
            raw = sys.stdin.read(MAX_BYTES + 1)
            if len(raw.encode()) > MAX_BYTES:
                raise ValueError('Checkpoint input exceeds size limit')
            payload = json.loads(raw)
        result = status(root, args.kind) if args.action == 'status' else update(
            root, args.kind, args.action, payload, args.revision, args.satisfies)
        print(json.dumps(result, indent=2))
        return 0
    except (ValueError, TypeError, OSError, KeyError, subprocess.SubprocessError) as exc:
        print(json.dumps({'status': 'error', 'reason': str(exc)}))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
