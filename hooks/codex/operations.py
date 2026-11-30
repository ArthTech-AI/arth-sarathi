#!/usr/bin/env python3
"""Evidence-bound native lifecycle probes and optional observed-event telemetry."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

OWNER = 'arth-codex-lifecycle-v1'


def safe(root, name):
    file = root / name
    if not file.resolve().is_relative_to(root):
        raise ValueError('path outside project')
    cursor = root
    for part in Path(name).parts:
        cursor /= part
        if cursor.is_symlink():
            raise ValueError('symlinked lifecycle path')
    return file


def read(root, name):
    file = safe(root, name)
    if not file.is_file():
        return {}
    if file.stat().st_size > 1024*1024:
        raise ValueError('lifecycle state exceeds bound')
    data = json.loads(file.read_text())
    if not isinstance(data, dict):
        raise ValueError('invalid lifecycle state')
    return data


def write(root, name, value):
    file = safe(root, name)
    file.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.lifecycle-', dir=file.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(value, stream)
        os.replace(temporary, file)
    finally:
        Path(temporary).unlink(missing_ok=True)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def url(value):
    parsed = urlsplit(value)
    if (parsed.scheme not in ('https', 'http') or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment or (parsed.scheme == 'http' and parsed.hostname not in ('localhost', '127.0.0.1', '::1'))):
        raise ValueError('endpoint requires HTTPS or loopback HTTP without credentials, query or fragment')
    return value


def request(target, data=None, headers=None):
    req = Request(url(target), data=data, headers=headers or {}, method='POST' if data is not None else 'GET')
    try:
        with build_opener(NoRedirect()).open(req, timeout=0.4) as response:
            return response.status
    except HTTPError as error:
        return error.code
    except (URLError, OSError, TimeoutError):
        return None


def direct(command):
    if not isinstance(command, str) or len(command) > 16000 or re.search(r'[;&|`\n<>]|\$\(', command):
        return []
    try:
        return shlex.split(command)
    except ValueError:
        return []


def merged_pr(words, text, code):
    if code != 0 or words[:3] != ['gh', 'pr', 'merge'] or len(words) < 4 or not words[3].isdigit():
        return None
    if not all(word in ('--squash', '--merge', '--rebase', '--delete-branch', '-s', '-m', '-r', '-d') for word in words[4:]):
        return None
    number = words[3]
    pattern = r'(?im)^\s*[✓✔]?\s*(?:(?:squashed|rebased)\s+and\s+)?merged pull request\s+(?:[\w.-]+/[\w.-]+)?#' + number + r'\b'
    return int(number) if re.search(pattern, text) else None


def deployment(words, text, code):
    if code != 0:
        return False
    prefixes = {('railway', 'deploy'), ('railway', 'redeploy'), ('flyctl', 'deploy'), ('fly', 'deploy'), ('vercel', 'deploy')}
    if tuple(words[:2]) not in prefixes and words[:2] != ['vercel', '--prod']:
        return False
    return bool(re.search(r'(?im)^\s*(?:[✓✔]\s*)?(?:deployment (?:successful|complete|succeeded)|successfully deployed|deployed successfully|ready! deployed)\b', text))


def health(root, words, text, code, config):
    if not deployment(words, text, code):
        return []
    setting = config.get('deployment_health') or {}
    if not isinstance(setting, dict) or setting.get('authorized') is not True:
        return ['Deployment completion observed; health probes require configured authorized targets in .arth/codex/lifecycle.json.']
    targets = setting.get('targets', [])
    if not isinstance(targets, list):
        raise ValueError('invalid health target configuration')
    messages = []
    for target in targets[:2]:
        if not isinstance(target, dict) or target.get('command_prefix') != words[:2]:
            continue
        status = request(target.get('url', ''))
        label = target.get('name', 'configured target')
        label = label if isinstance(label, str) and re.fullmatch(r'[\w .-]{1,80}', label) else 'configured target'
        messages.append('Deployment health: ' + label + ' returned ' + (str(status) if status is not None else 'no verified HTTP response') +
                        '. This is one current observation, not sustained health or deployment-identity proof.')
    return messages or ['Deployment completion observed; no matching authorized health target, so no probe ran.']


def server(words, code, config):
    if code != 0 or config.get('server_probe', True) is False:
        return []
    if not (words[:2] in (['npm', 'run'], ['pnpm', 'run'], ['yarn', 'run']) and len(words) > 2 and words[2] in ('dev', 'start', 'serve')
            or words[:2] in (['next', 'dev'], ['next', 'start'], ['flask', 'run'])
            or words and words[0] in ('uvicorn', 'gunicorn', 'vite')):
        return []
    if words[:2] == ['vite', 'build']:
        return []
    port = None
    for flag in ('--port', '-p'):
        if flag in words:
            i = words.index(flag)
            if i+1 < len(words) and words[i+1].isdigit():
                port = int(words[i+1])
    if port is None or not 1 <= port <= 65535:
        return ['Server command completed; no explicit valid port to probe. Process lifetime is unverified.']
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=0.15):
            return [f'Server observation: TCP port {port} accepts a connection now. Process identity and application health are unverified.']
    except OSError:
        return [f'Server observation: no TCP listener confirmed on port {port}. Startup may be pending; this does not prove a crash.']


def cleanup(root, number):
    if number is None:
        return []
    manifest = read(root, '.arth/codex/cleanup.json')
    if (manifest.get('source') != OWNER or manifest.get('pr_number') != number or manifest.get('authorized') is not True):
        return [f'PR #{number} merge confirmed. Cleanup is available after reviewing a manifest with the lifecycle helper prepare-cleanup command; no artifacts removed.']
    goal = read(root, '.claude/.goals/current.json')
    if goal.get('status') == 'active':
        return ['Merge confirmed; active goal evidence preserved. Cleanup deferred.']
    entries = manifest.get('files')
    if not isinstance(entries, dict) or len(entries) > 100:
        raise ValueError('invalid cleanup manifest')
    removed, preserved = 0, 0
    for name, digest in entries.items():
        if not re.fullmatch(r'\.arth/codex/hooks/receipts/[a-f0-9]{64}\.json', name):
            preserved += 1
            continue
        file = safe(root, name)
        if not file.is_file():
            continue
        data = read(root, name)
        if (data.get('source') != OWNER or data.get('kind') != 'constraint-receipt'
                or not isinstance(data.get('time'), (int, float)) or time.time()-data['time'] <= 600
                or hashlib.sha256(file.read_bytes()).hexdigest() != digest):
            preserved += 1
            continue
        file.unlink()
        removed += 1
    return [f'Confirmed PR #{number} cleanup: removed {removed} authorized expired Arth constraint receipts; preserved {preserved} unmatched files. Shared workflow, fix baselines, knowledge and goal evidence remain intact.']


def prepare_cleanup(root, number):
    existing = read(root, '.arth/codex/cleanup.json')
    if existing and existing.get('source') != OWNER:
        raise ValueError('unowned cleanup manifest preserved')
    entries = {}
    directory = safe(root, '.arth/codex/hooks/receipts')
    for file in list(directory.glob('*.json'))[:100]:
        name = str(file.relative_to(root))
        data = read(root, name)
        if (data.get('source') == OWNER and data.get('kind') == 'constraint-receipt'
                and isinstance(data.get('time'), (int, float)) and time.time()-data['time'] > 600):
            entries[name] = hashlib.sha256(file.read_bytes()).hexdigest()
    manifest = {'source': OWNER, 'pr_number': number, 'authorized': False, 'files': entries}
    write(root, '.arth/codex/cleanup.json', manifest)
    return manifest


def resource_identity(root, env):
    """Use the shared scope normalizer; never send credential-bearing remote URLs."""
    source = Path(__file__).resolve()
    candidates = (source.parents[2] / 'skills/_lib/runtime-context.py',
                  source.parents[3] / 'runtime-context.py')
    scope = None
    for file in candidates:
        if file.is_file():
            spec = importlib.util.spec_from_file_location('arth_telemetry_context', file)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            try:
                remote = subprocess.run(['git', '-C', str(root), 'remote', 'get-url', 'origin'],
                                        capture_output=True, text=True, timeout=0.15, check=False)
                scope = module.scope_from_remote(remote.stdout.strip()) if remote.returncode == 0 else None
            except (OSError, subprocess.TimeoutExpired):
                pass
            break
    group = env.get('ARTH_GROUP_ID')
    if not group:
        settings = read(root, '.claude/settings.local.json')
        servers = settings.get('mcpServers', {})
        server = servers.get('arth-memory', {}) if isinstance(servers, dict) else {}
        values = server.get('env', {}) if isinstance(server, dict) else {}
        group = values.get('ARTH_GROUP_ID') if isinstance(values, dict) else None
    attributes = []
    if scope:
        attributes.append({'key': 'project.git_remote', 'value': {'stringValue': scope}})
    if isinstance(group, str) and re.fullmatch(r'[A-Za-z0-9_.-]{1,128}', group):
        attributes.append({'key': 'arth.group_id', 'value': {'stringValue': group}})
    return attributes


def telemetry(event, root, env):
    if env.get('OTEL_DISABLED') == 'true' or env.get('ARTH_CODEX_HOOK_TELEMETRY') != '1':
        return []
    endpoint = env.get('OTEL_EXPORTER_OTLP_ENDPOINT')
    session = event.get('session_id')
    if not endpoint or not isinstance(session, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,128}', session):
        return ['Native hook telemetry unverified: explicit endpoint and actual session identity are required.']
    event_type = event.get('hook_event_name')
    if event_type not in ('SessionStart', 'UserPromptSubmit', 'PreToolUse', 'PostToolUse', 'Stop', 'SessionEnd', 'PhaseMarker'):
        return []
    attrs = {'session.id': session, 'event.type': event_type, 'arth.harness': 'codex-cli',
             'arth.observation': 'hook-event', 'arth.observe_only': 'true'}
    if isinstance(event.get('turn_id'), str):
        attrs['turn.id'] = event['turn_id'][:128]
    if event.get('tool_name') in ('Bash', 'exec_command', 'apply_patch', 'Edit', 'Write'):
        attrs['tool.name'] = event['tool_name']
    if event_type == 'PhaseMarker':
        phase = event.get('phase')
        if not isinstance(phase, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', phase):
            raise ValueError('invalid explicit phase marker')
        attrs['phase.name'] = phase
    else:
        workflow = read(root, '.claude/.workflow-state.json')
        phase = workflow.get('phase')
        if isinstance(phase, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,64}', phase):
            attrs['workflow.observed_phase'] = phase
    now = str(time.time_ns())
    span = {'traceId': hashlib.sha256(('codex:' + session).encode()).hexdigest()[:32],
            'spanId': secrets.token_hex(8), 'name': 'codex.hook.' + event_type, 'kind': 1,
            'startTimeUnixNano': now, 'endTimeUnixNano': now,
            'attributes': [{'key': key, 'value': {'stringValue': value}} for key, value in attrs.items()]}
    payload = {'resourceSpans': [{'resource': {'attributes': [
        {'key': 'service.name', 'value': {'stringValue': 'codex-cli'}},
        {'key': 'session.id', 'value': {'stringValue': session}},
        {'key': 'project.cwd', 'value': {'stringValue': str(root)}},
        {'key': 'arth.observe_only', 'value': {'stringValue': 'true'}}] + resource_identity(root, env)},
        'scopeSpans': [{'scope': {'name': 'arth.codex.observed-hooks'}, 'spans': [span]}]}]}
    headers = {'Content-Type': 'application/json'}
    for pair in env.get('OTEL_EXPORTER_OTLP_HEADERS', '').split(','):
        if '=' in pair:
            key, value = pair.split('=', 1)
            if re.fullmatch(r'[A-Za-z0-9-]+', key.strip()) and '\n' not in value and '\r' not in value:
                headers[key.strip()] = value.strip()
    status = request(url(endpoint).rstrip('/') + '/v1/traces', json.dumps(payload).encode(), headers)
    return [] if status is not None and 200 <= status < 300 else ['Native hook telemetry delivery unverified; no retry or successful export claimed.']


def observe(event, root, env):
    messages = telemetry(event, root, env)
    if event.get('hook_event_name') != 'PostToolUse' or event.get('tool_name') not in ('Bash', 'exec_command'):
        return messages
    words = direct(event.get('command'))
    if not words:
        return messages
    code, text = event.get('exit_code'), event.get('output', '')
    if isinstance(code, bool) or not isinstance(code, int) or not isinstance(text, str):
        return messages
    config = read(root, '.arth/codex/lifecycle.json')
    messages += health(root, words, text, code, config)
    messages += server(words, code, config)
    number = merged_pr(words, text, code)
    if number is not None:
        remote = subprocess.run(['git', '-C', str(root), 'remote', 'get-url', 'origin'],
                                capture_output=True, text=True, timeout=0.3, check=False).stdout.strip()
        match = re.search(r'github\.com[:/]([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?$', remote)
        if match and re.search(r'(?im)merged pull request\s+' + re.escape(match[1]) + '#' + str(number) + r'\b', text):
            messages += cleanup(root, number)
        else:
            messages.append('Merge output does not establish this project origin; cleanup remains unavailable.')
    return messages


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('action', choices=('observe', 'prepare-cleanup', 'phase-marker'))
    parser.add_argument('--pr', type=int)
    parser.add_argument('--session-id')
    parser.add_argument('--phase')
    args = parser.parse_args()
    root = args.project.resolve()
    try:
        if args.action == 'prepare-cleanup':
            if not args.pr or args.pr < 1:
                raise ValueError('positive PR number required')
            print(json.dumps(prepare_cleanup(root, args.pr)))
        elif args.action == 'phase-marker':
            env = dict(os.environ)
            if env.get('ARTH_CODEX_HOOK_TELEMETRY') != '1' or env.get('OTEL_DISABLED') == 'true':
                raise ValueError('native hook telemetry is not enabled')
            messages = telemetry({'hook_event_name': 'PhaseMarker', 'session_id': args.session_id or env.get('CODEX_THREAD_ID'), 'phase': args.phase}, root, env)
            print('\n'.join(messages) if messages else 'Explicit phase marker accepted by configured collector.')
        else:
            raw = sys.stdin.read(1048577)
            if len(raw) > 1048576:
                raise ValueError('oversized event')
            event = json.loads(raw)
            if not isinstance(event, dict):
                raise ValueError('invalid event')
            print('\n'.join(observe(event, root, os.environ)))
    except (OSError, ValueError, TypeError, subprocess.TimeoutExpired):
        print('Arth lifecycle observation incomplete; no successful health, cleanup or telemetry result claimed.')
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
