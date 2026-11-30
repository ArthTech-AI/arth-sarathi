#!/usr/bin/env python3
"""Shared Arth material access. Both harnesses use the existing Claude data paths."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('arth_context', HERE / 'runtime-context.py')
context = importlib.util.module_from_spec(spec)
spec.loader.exec_module(context)
MATERIALS = {'profile': 'project-profile.md', **{
    name.removesuffix('.md'): 'knowledge/shared/' + name for name in context.KNOWLEDGE_FILES},
    'completion-failures': 'knowledge/shared/completion-failures.jsonl'}


def material_relative(name):
    """Resolve a safe shared material name beneath the canonical project KB."""
    if name in MATERIALS:
        return MATERIALS[name]
    if re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}', name):
        return 'knowledge/shared/' + name + '.md'
    raise ValueError('Material must be profile, a shared KB slug, or completion-failures')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else 'missing'


def material_path(project, name):
    """Refuse ambiguous duplicate stores or pointers outside the selected scope."""
    relative = material_relative(name)
    state = context.resolve_context(project)
    root = Path(state['project_root'])
    local = root / '.claude' / relative
    scope = state['memory']['scope_dir']
    shared = Path(scope) / relative if scope else None
    if shared is not None and Path(scope).is_symlink():
        raise ValueError('Memory scope must not be a symlink')
    if shared is not None and shared.exists():
        if not context.inside(shared, Path(scope)):
            raise ValueError('Shared material leaves its scope')
        if local.exists() and local.resolve() != shared.resolve():
            raise ValueError('Conflicting local and shared materials; reconcile before writing')
        # Claude consumes the local pointer. Refuse a write hidden from Claude.
        if not local.exists():
            raise ValueError('Shared material has no Claude pointer; establish memory store first')
    allowed = context.inside(local, root) or (scope and context.inside(local, Path(scope)))
    if not allowed:
        raise ValueError('Material pointer leaves the active project/memory scope')
    return local.resolve(), state


def write_material(project, name, content, expected):
    if name == 'completion-failures':
        raise ValueError('completion-failures is append-only; use its established append workflow')
    path, _ = material_path(project, name)
    if len(content.encode()) > 1024 * 1024 or not content.strip():
        raise ValueError('Material must be nonempty and at most 1 MiB')
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_name(path.name + '.arth-write.lock')
    # Locks serialize helper writers; expected hashes also detect intervening edits.
    fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    temporary = None
    try:
        if digest(path) != expected:
            raise ValueError('Material changed since read; reread and reconcile')
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                         prefix='.arth-material-', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
        if path.exists():
            temporary.chmod(path.stat().st_mode & 0o777)
        if digest(path) != expected:
            raise ValueError('Material changed during preparation; reread and reconcile')
        os.replace(temporary, path)
        return {'path': str(path), 'sha256': digest(path), 'written': True}
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
        lock.unlink()


def graph_command(project, operation, query=''):
    state = context.resolve_context(project)
    root = Path(state['project_root'])
    local = root / '.claude/knowledge'
    scope = state['memory']['scope_dir']
    if not context.inside(local, root) and not (scope and not Path(scope).is_symlink()
                                               and context.inside(local, Path(scope))):
        raise ValueError('Knowledge pointer leaves the active scope')
    for directory in (local / 'shared', local / 'graph'):
        if not context.inside(directory, local):
            raise ValueError('Knowledge subdirectory leaves its store')
    for file in list((local / 'shared').glob('*.md')) + [local / 'graph/graph.jsonl']:
        if not context.inside(file, local):
            raise ValueError('Graph source or output leaves its store')
    shell = shutil.which('bash')
    if shell is None:
        raise ValueError('Knowledge graph scripts require bash')
    if not shutil.which('jq'):
        raise ValueError('Knowledge graph scripts require jq')
    script = HERE / ('kg-ingest.sh' if operation == 'graph-build' else 'kg-query.sh')
    if not script.exists():
        script = HERE.parent / 'knowledge-graph' / script.name
    args = ['--rebuild'] if operation == 'graph-build' else [query, '--threshold', '0.3']
    environment = dict(os.environ, ARTH_MEMORY_LIB=str(HERE / 'arth-memory.sh'))
    if operation == 'graph-query' and state['memory']['mode'] != 'off':
        project_scope = state['scope_key']
        if not project_scope:
            raise ValueError('Semantic graph queries require a project scope')
        override = environment.get('ARTH_MEMORY_SCOPE_KEY')
        if override and override != project_scope:
            raise ValueError('Semantic graph query scope differs from the active project')
        environment['ARTH_MEMORY_SCOPE_KEY'] = project_scope
    return subprocess.run([shell, str(script), *args], cwd=root, check=False, env=environment,
                          timeout=120).returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=['status', 'read', 'write', 'graph-build', 'graph-query'])
    parser.add_argument('project', nargs='?', default='.')
    parser.add_argument('--material', default='profile',
                        help='profile, a shared knowledge filename slug, or completion-failures')
    parser.add_argument('--content-file', type=Path)
    parser.add_argument('--expected-sha256')
    parser.add_argument('--query', default='')
    args = parser.parse_args()
    try:
        if args.operation == 'status':
            result = context.resolve_context(args.project, include_content=True)
        elif args.operation.startswith('graph-'):
            if args.operation == 'graph-query' and not args.query.strip():
                raise ValueError('graph-query requires --query')
            return graph_command(args.project, args.operation, args.query)
        elif args.operation == 'read':
            path, _ = material_path(args.project, args.material)
            if path.exists() and path.stat().st_size > 1024 * 1024:
                raise ValueError('Material exceeds 1 MiB')
            result = {'path': str(path), 'sha256': digest(path),
                      'content': path.read_text() if path.exists() else ''}
        else:
            if args.content_file is None or args.expected_sha256 is None:
                raise ValueError('write requires --content-file and --expected-sha256 from read')
            if args.content_file.stat().st_size > 1024 * 1024:
                raise ValueError('Content exceeds 1 MiB')
            result = write_material(args.project, args.material, args.content_file.read_text(),
                                    args.expected_sha256)
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        parser.exit(1, f'Arth shared knowledge: {error}\n')


if __name__ == '__main__':
    raise SystemExit(main())
