#!/usr/bin/env python3
"""Install native project hooks without changing Codex hook trust or permissions."""
import argparse
import importlib.util
import json
from pathlib import Path
import shlex
import sys
import tomllib

spec = importlib.util.spec_from_file_location('memory_setup', Path(__file__).with_name('codex-memory.py'))
shared = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shared)

BEGIN = '\n# BEGIN ARTH HOOKS (managed)\n'
END = '# END ARTH HOOKS (managed)\n'
CONFIG = '.codex/config.toml'
STATE = '.agents/arth-hooks/state.json'
RUNTIME = '.agents/arth-hooks/lifecycle.py'
CONTEXT = '.agents/arth-hooks/runtime-context.py'
GUARD = '.agents/arth-hooks/pre-bash-guard.sh'
SCRIPTS = {name: '.agents/arth-hooks/' + name for name in (
    'pre-bash-guard.sh', 'post-edit-lint.sh', 'post-test-summary.sh',
    'post-diff-test-compare.sh', 'post-git-state.sh', 'pre-pr-docs-check.sh',
    'session-summary.sh', 'spec-drift-check.sh', 'post-config-change-restart-reminder.sh',
    'pre-server-port-guard.sh', 'ensure-client-dir.sh', 'check-deliverable.sh', 'escalation-guard.sh')}
ASSETS = {source: '.agents/arth-hooks/assets/' + source for source in (
    'scripts/render-html.py', 'scripts/render-html-index.py',
    'skills/kb-architecture-diagram/render.py', 'skills/knowledge-graph/kg-ingest.sh',
    'hooks/codex/operations.py', 'hooks/codex/triage.py', 'hooks/triage-router.sh', 'hooks/intent-classifier.sh',
    'hooks/lib/decisions-routing.py', 'hooks/decisions/route.json',
    'skills/_lib/decisions.sh', 'skills/_lib/decisions.py')}
OWNED = (RUNTIME, CONTEXT, *SCRIPTS.values(), *ASSETS.values())


def configure(root, action, constraints=None, capture=None):
    paths = {name: shared.safe(root, name) for name in (CONFIG, STATE, *OWNED)}
    raw = shared.read(paths[CONFIG]) or b''
    text = raw.decode()
    parsed = tomllib.loads(text)
    previous = shared.object_file(paths[STATE])
    if previous:
        block = previous.get('block', '')
        if (previous.get('version') != 1 or not block.startswith(BEGIN) or not block.endswith(END)
                or text.count(block) != 1 or text.count(BEGIN) != 1 or text.count(END) != 1):
            raise ValueError('Managed hook configuration changed; preserving it')
        for name in OWNED:
            if name in (*SCRIPTS.values(), *ASSETS.values()) and name not in previous.get('hashes', {}):
                if paths[name].exists():
                    raise ValueError('Unowned shell guard found; preserving it')
                continue
            if shared.digest(shared.read(paths[name]) or b'') != previous.get('hashes', {}).get(name):
                raise ValueError('Managed hook runtime changed or removed; preserving it')
        base = text.replace(block, '', 1)
        tomllib.loads(base)
    else:
        if BEGIN in text or END in text or any(paths[name].exists() for name in OWNED):
            raise ValueError('Unowned Arth hooks found; preserving them')
        base = text
    if action == 'status':
        return {'configured': bool(previous), 'constraints': previous.get('constraints'),
                'capture': previous.get('capture', 'off'),
                'trust': 'not-checked', 'enabled_in_project_config': parsed.get('features', {}).get('hooks', 'default')}
    if action == 'remove':
        if not previous:
            return {'removed': False}
        changes = {CONFIG: base.encode(), STATE: None, **{name: None for name in OWNED}}
    else:
        if (root / '.codex/hooks.json').exists():
            raise ValueError('Project uses hooks.json; keep one hook representation per config layer')
        if parsed.get('features', {}).get('hooks') is False:
            raise ValueError('Project explicitly disables hooks; preserving that setting')
        shared.project_scope(root, shared.context_module())
        constraints = constraints or previous.get('constraints', 'advisory')
        if constraints not in ('advisory', 'blocking'):
            raise ValueError('Unknown constraint policy')
        capture = capture or previous.get('capture', 'off')
        if capture not in ('off', 'authorized'):
            raise ValueError('Unknown capture policy')
        command = shlex.join([sys.executable, str(paths[RUNTIME]), '--project', str(root), '--constraints', constraints,
                              '--capture', capture])
        block = BEGIN
        for event, matcher in (
            ('SessionStart', '^(startup|resume|clear|compact)$'),
            ('UserPromptSubmit', None),
            ('PreToolUse', '^(Bash|exec_command|apply_patch|Edit|Write)$'),
            ('PostToolUse', '^(Bash|exec_command|apply_patch|Edit|Write|mcp__arth-memory__(constraint_check|write))$'),
            ('Stop', None),
            ('SessionEnd', None),
        ):
            block += '\n[[hooks.' + event + ']]\n'
            if matcher:
                block += 'matcher = ' + json.dumps(matcher) + '\n'
            block += ('[[hooks.' + event + '.hooks]]\ntype = "command"\ncommand = ' + json.dumps(command)
                      + ('\ntimeout = 3\n' if event == 'SessionEnd' else '\ntimeout = 10\n'))
            if event not in ('Stop', 'SessionEnd'):
                block += 'additionalContextLimit = 4000\n'
        block += END
        final = base + block
        tomllib.loads(final)
        toolkit = Path(__file__).parent.parent
        runtime = (toolkit / 'hooks/codex/lifecycle.py').read_bytes()
        context = (toolkit / 'skills/_lib/runtime-context.py').read_bytes()
        scripts = {target: (toolkit / 'hooks' / name).read_bytes() for name, target in SCRIPTS.items()}
        scripts.update({target: (toolkit / source).read_bytes() for source, target in ASSETS.items()})
        state = {'version': 1, 'block': block, 'constraints': constraints, 'capture': capture,
                 'hashes': {RUNTIME: shared.digest(runtime), CONTEXT: shared.digest(context), **{name: shared.digest(data) for name, data in scripts.items()}}}
        changes = {RUNTIME: runtime, CONTEXT: context, **scripts, STATE: (json.dumps(state, indent=2)+'\n').encode(), CONFIG: final.encode()}
    backups = {name: shared.read(paths[name]) for name in changes}
    completed = []
    try:
        for name, data in changes.items():
            if data is None:
                paths[name].unlink(missing_ok=True)
            else:
                shared.atomic(paths[name], data)
            completed.append(name)
    except Exception:
        for name in reversed(completed):
            if backups[name] is None:
                paths[name].unlink(missing_ok=True)
            else:
                shared.atomic(paths[name], backups[name])
        raise
    if action == 'remove':
        return {'removed': True, 'receipts': 'retained; contain hashes and outcome counts only'}
    return {'configured': True, 'constraints': constraints, 'capture': capture, 'trust': 'review-required',
            'next': 'Restart Codex in this project and use /hooks to review and trust the exact definitions.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('setup', 'status', 'remove'))
    parser.add_argument('project', nargs='?', default='.')
    parser.add_argument('--constraints', choices=('advisory', 'blocking'))
    parser.add_argument('--capture', choices=('off', 'authorized'))
    args = parser.parse_args()
    try:
        result = configure(Path(args.project).resolve(strict=True), args.action, args.constraints, args.capture)
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        print('Arth hooks operation failed. Check config ownership, hook representation, project settings and Git origin.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
