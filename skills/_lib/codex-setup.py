#!/usr/bin/env python3
"""Owned native Codex setup registration. Never modifies host trust or credentials."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.parse import urlsplit

ROUTER = '.arth/setup/router.json'


def safe(root, relative):
    root = Path(root).resolve()
    path = Path(relative)
    if path.is_absolute() or '..' in path.parts:
        raise ValueError('Expected a relative setup path')
    current = root
    for part in path.parts:
        current /= part
        if current.is_symlink():
            raise ValueError('Setup paths must not contain symlinks')
    return current


def endpoint(value):
    if not isinstance(value, str) or not value or any(c.isspace() for c in value):
        raise ValueError('Supply a valid endpoint URL')
    parsed = urlsplit(value)
    if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment or (parsed.scheme == 'http' and parsed.hostname not in ('localhost', '127.0.0.1', '::1'))):
        raise ValueError('Endpoint requires HTTPS or loopback HTTP without credentials/query/fragment')
    return value.rstrip('/')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.arth-setup-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def owned(root, relative):
    path = safe(root, relative)
    state_path = safe(root, relative + '.arth-owned.json')
    for file in (path, state_path):
        if file.exists() and file.stat().st_size > 1024 * 1024:
            raise ValueError('Setup file exceeds size limit; preserved')
    raw = path.read_bytes() if path.exists() else None
    state = json.loads(state_path.read_text()) if state_path.exists() else None
    if state is not None and (not isinstance(state, dict) or state.get('schema_version') != 1 or not isinstance(state.get('sha256'), str) or not isinstance(state.get('mode'), int)):
        raise ValueError('Invalid setup ownership record')
    if raw is not None and (state is None or digest(raw) != state['sha256'] or path.stat().st_mode & 0o777 != state['mode']):
        raise ValueError('Authored or modified setup file preserved; reconcile before replacement')
    return path, state_path, raw, state


def save_owned(root, relative, data):
    path, state_path, before, old_state = owned(root, relative)
    lock = safe(root, relative + '.lock')
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        with lock.open('x') as stream:
            stream.write(str(os.getpid()))
    except FileExistsError:
        raise ValueError('Another setup operation holds this registration lock') from None
    try:
        # Recheck after taking the lock; another process may have updated first.
        path, state_path, before, old_state = owned(root, relative)
        state_before = state_path.read_bytes() if state_path.exists() else None
        try:
            atomic(path, data)
            atomic(state_path, (json.dumps({'schema_version': 1, 'sha256': digest(data), 'mode': path.stat().st_mode & 0o777}) + '\n').encode())
        except OSError:
            if before is None:
                path.unlink(missing_ok=True)
            else:
                atomic(path, before)
            if state_before is None:
                state_path.unlink(missing_ok=True)
            else:
                atomic(state_path, state_before)
            raise
    finally:
        lock.unlink()
    return {'status': 'configured', 'path': str(path), 'sha256': digest(data)}


def remove_owned(root, relative):
    lock = safe(root, relative + '.lock')
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        with lock.open('x') as stream:
            stream.write(str(os.getpid()))
    except FileExistsError:
        raise ValueError('Another setup operation holds this registration lock') from None
    try:
        path, state_path, raw, state = owned(root, relative)
        if raw is not None:
            path.unlink()
        if state is not None:
            state_path.unlink()
        return {'status': 'removed' if raw is not None else 'not-configured'}
    finally:
        lock.unlink()


def register_router(project, url, org, user=None):
    if not re.fullmatch(r'[A-Za-z0-9._@-]{1,128}', org):
        raise ValueError('Supply a stable organization identifier')
    if user is not None and not re.fullmatch(r'[A-Za-z0-9._@-]{1,128}', user):
        raise ValueError('Supply a stable router user identifier')
    config = {'schema_version': 1, 'url': endpoint(url), 'org': org, 'user': user}
    result = save_owned(project, ROUTER, (json.dumps(config, indent=2) + '\n').encode())
    return {**result, 'scope': 'explicit Codex routing only; no automatic hook activation',
            'models': 'must be explicitly selected from verified availability', 'subscription_capacity': 'unknown'}


def router_env(project, env):
    _, _, raw, _ = owned(project, ROUTER)
    result = dict(env)
    if raw is None:
        return result
    config = json.loads(raw)
    if config.get('schema_version') != 1:
        raise ValueError('Invalid router registration')
    values = {'ARTH_ROUTER_URL': endpoint(config['url']), 'ARTH_ORG': config['org']}
    if config.get('user'):
        values['ARTH_USER'] = config['user']
    for key, value in values.items():
        if not result.get(key):
            result[key] = value
    return result


def profile_name(profile):
    if not re.fullmatch(r'arth-[a-z0-9-]{1,48}', profile):
        raise ValueError('Use an arth- prefixed profile name')
    return profile + '.config.toml'


def configure_otel(codex_home, url, signal='traces', collector='arth', profile='arth-otel', token_env=None, probe=None):
    try:
        runtime = (probe or subprocess.run)(['codex', '--help'], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError('Codex CLI with named profile support is required') from None
    if runtime.returncode != 0 or '<name>.config.toml' not in runtime.stdout:
        raise ValueError('Installed Codex CLI does not advertise named profile files; configuration unchanged')
    url = endpoint(url)
    if signal not in ('traces', 'logs') or collector not in ('arth', 'custom'):
        raise ValueError('Invalid telemetry signal or collector')
    if signal == 'logs' and collector == 'arth':
        raise ValueError('Arth /v1/logs currently acknowledges but does not persist logs; use real session ingestion or a supported trace collector')
    if not url.endswith('/v1/' + signal):
        raise ValueError('Supply the exact /v1/' + signal + ' endpoint')
    if token_env is not None:
        raise ValueError('Codex OTEL headers are static; environment interpolation is unsupported. Configure authentication through an independently validated collector or runtime mechanism; no profile written.')
    exporter = 'trace_exporter' if signal == 'traces' else 'exporter'
    content = ('# Managed Arth telemetry profile; select explicitly with codex --profile ' + profile + '\n'
               '[otel]\nlog_user_prompt = false\n' +
               exporter + ' = { otlp-http = { endpoint = ' + json.dumps(url) + ', protocol = "binary" } }\n')
    result = save_owned(codex_home, profile_name(profile), content.encode())
    return {**result, 'activation': ['codex', '--profile', profile], 'scope': 'user-level named profile',
            'delivery': 'unverified until actual runtime data is observed', 'raw_prompts': False}


def setup_status(project, env=None, codex_home=None):
    env = os.environ if env is None else env
    root = Path(project).resolve()
    home = Path(codex_home or env.get('CODEX_HOME', str(Path.home() / '.codex')))
    files = {name: (root / name).exists() for name in ('AGENTS.md', 'CLAUDE.md', '.claude/project-profile.md',
                                                     '.agents/arth-codex-install.json', '.codex/config.toml',
                                                     'package.json', 'pyproject.toml', 'requirements.txt', 'Cargo.toml', 'go.mod', 'docker-compose.yml')}
    tools = {name: bool(shutil.which(name)) for name in ('codex', 'git', 'python3', 'node', 'docker', 'gh', 'arth', 'arthai')}
    try:
        routing = router_env(root, env)
        router = {'registered': bool(routing.get('ARTH_ROUTER_URL')), 'url': endpoint(routing['ARTH_ROUTER_URL']) if routing.get('ARTH_ROUTER_URL') else None,
                  'principal_present': bool(routing.get('ARTH_USER')), 'authentication': 'not-checked', 'models': 'not-discovered'}
    except (ValueError, OSError, KeyError) as error:
        router = {'registered': False, 'error': str(error)}
    auth = {'chatgpt_login': False, 'api_key_present': bool(env.get('CODEX_API_KEY')), 'available_models': 'unknown', 'subscription_capacity': 'unknown'}
    if tools['codex']:
        try:
            check = subprocess.run(['codex', 'login', 'status'], capture_output=True, text=True, timeout=10, env=dict(env))
            auth['chatgpt_login'] = check.returncode == 0 and 'Logged in using ChatGPT' in (check.stdout + check.stderr)
        except (OSError, subprocess.TimeoutExpired):
            pass
    auth['seat_execution_eligible'] = auth['chatgpt_login'] and not any(env.get(key) for key in ('CODEX_API_KEY', 'OPENAI_API_KEY', 'CODEX_ACCESS_TOKEN'))
    return {'project': str(root), 'files': files, 'tools': tools, 'router': router, 'codex_auth': auth,
            'intelligence': {'sessions_directory': str(home / 'sessions'), 'sessions_readable': os.access(home / 'sessions', os.R_OK),
                             'ingestion': 'requires registered project and Intelligence process access to this CODEX_HOME',
                             'dashboard_delivery': 'not-verified'}, 'native_hooks': 'trust and validation are separate; not changed'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    status = sub.add_parser('status')
    status.add_argument('project', nargs='?', default='.')
    router = sub.add_parser('router-connect')
    router.add_argument('project')
    router.add_argument('--url', required=True)
    router.add_argument('--org', required=True)
    router.add_argument('--user')
    remove = sub.add_parser('router-remove')
    remove.add_argument('project')
    default_home = os.environ.get('CODEX_HOME', str(Path.home() / '.codex'))
    otel = sub.add_parser('otel-profile')
    otel.add_argument('--codex-home', default=default_home)
    otel.add_argument('--endpoint', required=True)
    otel.add_argument('--signal', choices=('logs', 'traces'), default='traces')
    otel.add_argument('--collector', choices=('arth', 'custom'), default='arth')
    otel.add_argument('--profile', default='arth-otel')
    otel.add_argument('--token-env')
    remove_otel = sub.add_parser('otel-remove')
    remove_otel.add_argument('--codex-home', default=default_home)
    remove_otel.add_argument('--profile', default='arth-otel')
    args = parser.parse_args()
    try:
        if args.action == 'status':
            result = setup_status(args.project)
        elif args.action == 'router-connect':
            result = register_router(args.project, args.url, args.org, args.user)
        elif args.action == 'router-remove':
            result = remove_owned(args.project, ROUTER)
        elif args.action == 'otel-profile':
            result = configure_otel(args.codex_home, args.endpoint, args.signal,
                                    args.collector, args.profile, args.token_env)
        else:
            result = remove_owned(args.codex_home, profile_name(args.profile))
        print(json.dumps(result, indent=2))
    except (ValueError, OSError, KeyError) as error:
        parser.exit(1, str(error) + '\n')


if __name__ == '__main__':
    main()
