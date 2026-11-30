#!/usr/bin/env python3
"""Read-only project context for Claude and Codex. No shell evaluation or network."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit

KNOWLEDGE_FILES = ('conventions.md', 'domain.md', 'patterns.md', 'decisions.md', 'vocabulary.md')
KNOWLEDGE_LOGS = ('completion-failures.jsonl',)


def git(project, *args):
    try:
        result = subprocess.run(['git', '-C', str(project), *args], capture_output=True,
                                text=True, timeout=3, check=False)
        return result.stdout.strip() if result.returncode == 0 else ''
    except (OSError, subprocess.TimeoutExpired):
        return ''


def read_json(file):
    try:
        if file.stat().st_size > 1024 * 1024:
            return {}
        data = json.loads(file.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def scope_from_remote(remote):
    if remote.startswith(('https://', 'http://', 'ssh://')):
        try:
            parsed = urlsplit(remote)
            if not parsed.hostname or parsed.query or parsed.fragment:
                return None
            scope = parsed.path.removeprefix('/')
        except ValueError:
            return None
    elif re.match(r'^git@[^:]+:', remote):
        scope = remote.split(':', 1)[1]
    else:
        return None
    scope = scope.removesuffix('.git')
    parts = scope.split('/')
    if len(parts) < 2 or any(p in ('', '.', '..') or not re.fullmatch(r'[A-Za-z0-9._-]+', p) for p in parts):
        return None
    return scope


def inside(file, directory):
    try:
        file.resolve().relative_to(directory.resolve())
        return True
    except (ValueError, OSError, RuntimeError):
        return False


def remote_registration(root, scope):
    """Recognize intact project registration without loading credentials or code."""
    relatives = ('.agents/arth-memory/state.json', '.codex/config.toml',
                 '.agents/arth-memory/launcher.py', '.agents/arth-memory/runtime-context.py')
    for relative in relatives:
        current = root
        for part in Path(relative).parts:
            current = current / part
            if current.is_symlink():
                return False
    state = read_json(root / relatives[0])
    if not scope or state.get('version') != 1 or state.get('scope') != scope:
        return False
    block = state.get('block')
    if not isinstance(block, str) or not block.startswith('\n# BEGIN ARTH MEMORY (managed)\n'):
        return False
    try:
        if not block.endswith('# END ARTH MEMORY (managed)\n'):
            return False
        config = root / relatives[1]
        if config.stat().st_size > 1024 * 1024 or config.read_text().count(block) != 1:
            return False
        for relative in relatives[2:]:
            file = root / relative
            if file.stat().st_size > 1024 * 1024:
                return False
            if hashlib.sha256(file.read_bytes()).hexdigest() != state.get('hashes', {}).get(relative):
                return False
    except (OSError, ValueError, AttributeError):
        return False
    return True



def memory_mode(environ=None, user_dir=None, config=None):
    """Shared tier: explicit env > shared marker > shared config > off.

    Harness registration never changes the shared data tier. Keep this precedence
    aligned with arth-memory.sh cmd_mode; registration is transport configuration.
    """
    env = os.environ if environ is None else environ
    home = Path.home() if user_dir is None else Path(user_dir)
    config = read_json(home / '.arthai/config.json') if config is None else config
    mode = env.get('ARTH_MEMORY', '')
    if not mode:
        try:
            mode = ''.join((home / '.arthai/memory-configured').read_text().split())
        except OSError:
            pass
    mode = str(mode or config.get('mode') or 'off').lower()
    return 'local' if mode == 'local' else 'cloud' if mode in ('cloud', 'remote', 'on', 'true') else 'off'


def resolve_context(project, harness='codex-cli', *, environ=None, user_dir=None, include_content=False):
    env = os.environ if environ is None else environ
    home = Path.home() if user_dir is None else Path(user_dir)
    requested = Path(project).resolve(strict=True)
    if not requested.is_dir():
        raise ValueError('Project must be a directory')
    root = Path(git(requested, 'rev-parse', '--show-toplevel') or requested).resolve()
    config = read_json(home / '.arthai/config.json')
    mode = memory_mode(env, home, config)
    scope = scope_from_remote(git(root, 'remote', 'get-url', 'origin'))
    remote_configured = harness == 'codex-cli' and remote_registration(root, scope)
    store_value = ((env.get('ARTH_MEMORY_DIR') or config.get('memory_dir')) if mode != 'off' else None) or str(home / '.arthai/memory')
    if not isinstance(store_value, str) or not Path(store_value).expanduser().is_absolute():
        raise ValueError('Arth memory_dir must be an absolute path')
    store = Path(store_value).expanduser().resolve()
    scoped = store / scope.replace('/', '_').replace(':', '_') if scope and mode != 'off' else None
    warnings = []
    # Calibrate historically lowercased scope names; use that existing store only
    # when the exact spelling has no store, keeping the remote transport scope intact.
    if scoped is not None and not scoped.exists():
        calibrated = store / scope.lower().replace('/', '_').replace(':', '_')
        if calibrated.exists() and not calibrated.is_symlink():
            scoped = calibrated
    candidates = []

    def add(file, kind, source, boundary):
        if not inside(file, boundary):
            warnings.append(f'Excluded {kind}: path leaves its project or memory scope')
            return
        if file.is_file():
            candidates.append((file.resolve(), kind, source))

    # Instructions remain project-authored. The host retains its own hierarchy.
    for name in (('AGENTS.md', 'CLAUDE.md') if harness == 'codex-cli' else ('CLAUDE.md', 'AGENTS.md')):
        add(root / name, 'instructions', 'project', root)
    # Load the complete top-level shared KB, not just its original five files.
    # New durable materials (for example deployment.md, critical-rules.md and
    # best-practices.md) are project knowledge too. Keep machine-local metadata
    # out by enumerating only files directly under knowledge/shared.
    knowledge_names = set(KNOWLEDGE_FILES)
    shared_roots = [(scoped / 'knowledge/shared', scoped)] if scoped else []
    legacy_knowledge = root / '.claude/knowledge/shared'
    shared_roots.append((legacy_knowledge, root))
    if scoped:
        shared_roots.append((legacy_knowledge, scoped))
    for directory, boundary in shared_roots:
        if not inside(directory, boundary) or not directory.is_dir():
            continue
        try:
            for entry in directory.iterdir():
                if (entry.name.endswith('.md') or entry.name in KNOWLEDGE_LOGS) and inside(entry, boundary):
                    knowledge_names.add(entry.name)
        except OSError:
            warnings.append('Unable to list shared knowledge')
    ordered_knowledge = list(KNOWLEDGE_FILES) + sorted(knowledge_names - set(KNOWLEDGE_FILES))

    # Use the shared scope when it exists; do not mix in a stale local copy.
    for name, kind in [('project-profile.md', 'profile')] + [('knowledge/shared/' + n, 'knowledge') for n in ordered_knowledge]:
        shared = scoped / name if scoped else None
        if shared is not None and shared.exists():
            # A symlinked scope directory must not silently redirect to another scope.
            if scoped.is_symlink():
                warnings.append('Excluded shared context: scope directory is a symlink')
            else:
                add(shared, kind, 'shared-store', scoped)
            continue
        legacy = root / '.claude' / name
        if inside(legacy, root):
            add(legacy, kind, 'legacy-project', root)
        elif scoped is not None and inside(legacy, scoped) and not scoped.is_symlink():
            add(legacy, kind, 'shared-store', scoped)
        elif legacy.exists():
            warnings.append(f'Excluded legacy {kind}: outside the active project scope')

    add(root / '.arth/sessions/latest.json', 'session-checkpoint', 'project', root)

    # File exports produced by memory-setup are shared by both harnesses. Scope
    # repository material explicitly; do not load neighboring repositories.
    kb_value = config.get('kb_dir') if mode != 'off' else None
    if isinstance(kb_value, str) and Path(kb_value).expanduser().is_absolute() and scope:
        kb = Path(kb_value).expanduser()
        if kb.is_symlink():
            warnings.append('Excluded org knowledge: KB root is a symlink')
        else:
            repo_kb = kb / 'repos' / scope
            if not repo_kb.exists():
                repo_kb = kb / 'repos' / scope.lower()
            for directory, source in ((repo_kb, 'org-export-repository'),
                                      (kb / 'org', 'org-export-shared')):
                if not inside(directory, kb):
                    warnings.append('Excluded org knowledge: directory leaves KB root')
                    continue
                add(directory / 'architecture.md', 'architecture', source, directory)
                for category in ('constraints', 'decisions', 'facts'):
                    category_dir = directory / category
                    if inside(directory, kb) and inside(category_dir, directory) and category_dir.is_dir():
                        for file in sorted(category_dir.glob('*.md'))[:100]:
                            add(file, category[:-1], source, directory)
            if inside(kb / 'org', kb):
                add(kb / 'org/graph.json', 'relationships', 'org-export-shared', kb / 'org')

    files, seen, remaining = [], set(), 24000
    for file, kind, source in candidates:
        if file in seen:
            continue
        seen.add(file)
        try:
            info = file.stat()
            entry = {'path': str(file), 'kind': kind, 'source': source,
                     'bytes': info.st_size, 'modified_at': info.st_mtime}
            if include_content:
                limit = min(6000, remaining)
                with file.open(encoding='utf-8', errors='replace') as stream:
                    text = stream.read(limit + 1)
                entry.update(content=text[:limit], truncated=len(text) > limit)
                remaining -= len(text[:limit])
            files.append(entry)
        except OSError:
            warnings.append(f'Unable to read {kind} file')
    return {'schema_version': 1, 'harness': harness, 'project_root': str(root),
            'scope_key': scope, 'memory': {'mode': mode,
                'scope_dir': str(scoped) if scoped else None,
                'remote': {'configured': remote_configured,
                           'enabled': remote_configured and mode == 'cloud',
                           'health': 'not-checked'},
                'transport': 'local-files', 'remote_sync': 'not-checked'},
            'files': files, 'warnings': warnings}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', nargs='?', default='.')
    parser.add_argument('--harness', choices=['codex-cli', 'claude-code'], default='codex-cli')
    parser.add_argument('--read', action='store_true', help='Include bounded file contents (24K characters total)')
    args = parser.parse_args()
    try:
        print(json.dumps(resolve_context(args.project, args.harness, include_content=args.read), indent=2))
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f'Arth context: {error}\n')


if __name__ == '__main__':
    main()
