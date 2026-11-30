#!/usr/bin/env python3
"""Project MCP registration; credentials are resolved only by the runtime launcher."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
from urllib.parse import urlsplit

BEGIN = '\n# BEGIN ARTH MEMORY (managed)\n'
END = '# END ARTH MEMORY (managed)\n'
CONFIG = '.codex/config.toml'
STATE = '.agents/arth-memory/state.json'
LAUNCHER = '.agents/arth-memory/launcher.py'
CONTEXT = '.agents/arth-memory/runtime-context.py'


def safe(root, relative):
    current = root
    for part in Path(relative).parts:
        current = current / part
        if current.is_symlink():
            raise ValueError('Refusing symlink in managed path')
    return current


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(file):
    return file.read_bytes() if file.exists() else None


def object_file(file):
    return json.loads(file.read_text()) if file.exists() else {}


def context_module(root=None):
    file = Path(__file__).with_name('runtime-context.py') if root else Path(__file__).parent.parent / 'skills/_lib/runtime-context.py'
    spec = importlib.util.spec_from_file_location('arth_context', file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def project_scope(root, module):
    git_root = module.git(root, 'rev-parse', '--show-toplevel')
    if not git_root or Path(git_root).resolve() != root:
        raise ValueError('Use the Git project root')
    scope = module.scope_from_remote(module.git(root, 'remote', 'get-url', 'origin'))
    if not scope:
        raise ValueError('A valid Git origin is required to bind memory to a project')
    return scope


def endpoint(value):
    parsed = urlsplit(value)
    if (not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment
            or any(c.isspace() for c in value)
            or not (parsed.scheme == 'https' or (parsed.scheme == 'http' and parsed.hostname in ('localhost', '127.0.0.1', '::1')))):
        raise ValueError('API URL must use HTTPS (HTTP allowed only on loopback), without credentials or query')
    return value.rstrip('/')


def claude_env(root):
    settings = object_file(root / '.claude/settings.local.json')
    return settings.get('mcpServers', {}).get('arth-memory', {}).get('env', {})


def credentials(root, user_dir=None, environ=None):
    env = os.environ if environ is None else environ
    user = Path.home() if user_dir is None else user_dir
    token = env.get('ARTH_API_TOKEN') or env.get('ARTH_PLATFORM_TOKEN')
    if not token:
        token = claude_env(root).get('ARTH_API_TOKEN')
    if not token:
        file = user / '.arthai/.env'
        for line in file.read_text().splitlines() if file.exists() else []:
            line = line.strip().removeprefix('export ')
            key, sep, value = line.partition('=')
            if sep and key.strip() == 'ARTH_PLATFORM_TOKEN':
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                    value = value[1:-1]
                token = value  # Literal only: no shell, interpolation or command execution.
    if not isinstance(token, str) or not token or '\n' in token or '\r' in token:
        raise ValueError('No usable Arth token found in environment, Claude settings or ~/.arthai/.env')
    return token


def atomic(file, data):
    file.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.arth-', dir=file.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
        if file.exists():
            os.chmod(name, file.stat().st_mode & 0o777)
        os.replace(name, file)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def managed(root):
    paths = {name: safe(root, name) for name in (CONFIG, STATE, LAUNCHER, CONTEXT)}
    data = read(paths[CONFIG]) or b''
    text = data.decode()
    parsed = tomllib.loads(text)
    state = object_file(paths[STATE])
    if state:
        block = state.get('block', '')
        if not block.startswith(BEGIN) or not block.endswith(END) or text.count(block) != 1:
            raise ValueError('Managed MCP configuration was changed; preserving it')
        if text.count(BEGIN) != 1 or text.count(END) != 1:
            raise ValueError('Ambiguous managed MCP configuration')
        for name in (LAUNCHER, CONTEXT):
            if digest(read(paths[name]) or b'') != state.get('hashes', {}).get(name):
                raise ValueError('Managed launcher was changed or removed; preserving it')
        # Parsing both versions ensures other tables cannot silently absorb settings.
        base = text.replace(block, '', 1)
        tomllib.loads(base)
    else:
        if BEGIN in text or END in text or 'arth-memory' in parsed.get('mcp_servers', {}):
            raise ValueError('Existing Arth MCP configuration is not owned by this installer')
        if paths[LAUNCHER].exists() or paths[CONTEXT].exists():
            raise ValueError('Existing Arth launcher is not owned by this installer')
        base = text
    return paths, state, base


def configure(root, action, api_url=None, python=None):
    paths, previous, base = managed(root)
    if action == 'status':
        return {'configured': bool(previous), 'scope': previous.get('scope'), 'authentication': 'not-checked',
                'shared_mode': context_module().memory_mode()}
    if action == 'remove':
        if not previous:
            return {'removed': False}
        changes = {CONFIG: base.encode(), LAUNCHER: None, CONTEXT: None, STATE: None}
    else:
        module = context_module()
        scope = project_scope(root, module)
        url = endpoint(api_url or previous.get('url') or os.environ.get('ARTH_API_URL') or claude_env(root).get('ARTH_API_URL') or '')
        executable = str(Path(python or previous.get('python') or sys.executable).absolute())
        check = subprocess.run([executable, '-c', 'from arth_memory.mcp.remote import write'], capture_output=True, timeout=15)
        if check.returncode:
            raise ValueError('Bridge unavailable: supply --python pointing to an Arth Memory environment with remote write support')
        launcher = Path(__file__).read_bytes()
        context = (Path(__file__).parent.parent / 'skills/_lib/runtime-context.py').read_bytes()
        block = BEGIN + '[mcp_servers.arth-memory]\ncommand = ' + json.dumps(sys.executable) + '\nargs = ' + json.dumps([str(paths[LAUNCHER]), 'serve', str(root)]) + '\nenv_vars = ["ARTH_API_TOKEN", "ARTH_PLATFORM_TOKEN", "ARTH_MEMORY"]\n' + END
        final = base + block
        tomllib.loads(final)
        state = {'version': 1, 'scope': scope, 'url': url, 'python': executable, 'block': block,
                 'hashes': {LAUNCHER: digest(launcher), CONTEXT: digest(context)}}
        changes = {LAUNCHER: launcher, CONTEXT: context, STATE: (json.dumps(state, indent=2)+'\n').encode(), CONFIG: final.encode()}
    backups = {name: read(paths[name]) for name in changes}
    completed = []
    try:
        for name, data in changes.items():
            if data is None:
                paths[name].unlink(missing_ok=True)
            else:
                atomic(paths[name], data)
            completed.append(name)
    except Exception:
        for name in reversed(completed):
            if backups[name] is None:
                paths[name].unlink(missing_ok=True)
            else:
                atomic(paths[name], backups[name])
        raise
    return {'removed': True} if action == 'remove' else {'configured': True, 'scope': scope, 'authentication': 'not-checked', 'shared_mode': context_module().memory_mode(),
        'next': 'Registration does not enable the shared tier. Explicitly configure cloud through memory-setup or ARTH_MEMORY=cloud, then restart Codex in this trusted project'}


def serve(root):
    _, state, _ = managed(root)
    if not state or project_scope(root, context_module(root)) != state['scope']:
        raise ValueError('Project scope changed; rerun memory setup')
    mode = context_module(root).memory_mode()
    if mode != 'cloud':
        raise ValueError('Shared memory tier ' + mode + ' disables the remote bridge; enable cloud explicitly through memory setup')
    env = dict(os.environ, ARTH_API_URL=endpoint(state['url']), ARTH_SCOPE_KEY=state['scope'], ARTH_API_TOKEN=credentials(root))
    os.execve(state['python'], [state['python'], '-m', 'arth_memory.mcp.remote'], env)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['setup', 'status', 'remove', 'serve'])
    parser.add_argument('project', nargs='?', default='.')
    parser.add_argument('--url')
    parser.add_argument('--python')
    args = parser.parse_args()
    try:
        root = Path(args.project).resolve(strict=True)
        if args.action == 'serve':
            serve(root)
        else:
            print(json.dumps(configure(root, args.action, args.url, args.python), indent=2))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        # Avoid leaking tokens or credential-file contents in parse/child errors.
        print('Arth memory operation failed. Check configuration ownership, Git origin, API URL and Python bridge installation.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
