#!/usr/bin/env python3
"""Emit Arth timeline markers from a known Claude or Codex session identity."""
import argparse
import json
import os
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def session_identity(explicit, env):
    value = explicit or next((env[key] for key in ('ARTH_SESSION_ID', 'CODEX_THREAD_ID',
                                                  'CLAUDE_SESSION_ID', 'OTEL_SESSION_ID') if env.get(key)), '')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', value) or value in ('.', '..'):
        raise ValueError('No valid active session identity; provide the observed session/thread ID with --session-id.')
    return value


def endpoint(value):
    parsed = urlsplit(value)
    if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment or (parsed.scheme == 'http' and parsed.hostname not in ('localhost', '127.0.0.1', '::1'))):
        raise ValueError('ARTH_BASE_URL requires HTTPS or loopback HTTP, without credentials/query/fragment.')
    return value.rstrip('/')


def record(label, explicit=None, *, env=None, queue_root=None, opener=None):
    env = os.environ if env is None else env
    sid = session_identity(explicit, env)
    if not label.strip() or len(label) > 200:
        raise ValueError('Marker label must contain 1–200 characters.')
    base = endpoint(env.get('ARTH_BASE_URL', 'http://localhost:3333'))
    payload = {'label': label, 'timestamp_ns': str(time.time_ns()), 'session_id': sid}
    body = json.dumps(payload, ensure_ascii=False).encode()
    try:
        request = Request(base + '/api/markers/' + sid, data=body, headers={'Content-Type': 'application/json'}, method='POST')
        with (opener or build_opener(NoRedirect())).open(request, timeout=2) as response:
            if not 200 <= response.status < 300:
                raise OSError('Marker was not accepted')
        return {'status': 'recorded', **payload}
    except (HTTPError, URLError, OSError, TimeoutError):
        # Preserve the shared Claude queue location. A queued marker is not yet
        # visible in the dashboard; do not report an unavailable service as success.
        root = Path(queue_root or env.get('OTEL_DIR', '/tmp/claude-agents-otel'))
        if root.is_symlink():
            raise ValueError('Refusing symlinked marker queue')
        root = root.parent.resolve() / root.name
        root.mkdir(parents=True, exist_ok=True)
        directory = root / sid
        if directory.is_symlink():
            raise ValueError('Refusing symlinked session queue')
        directory.mkdir(exist_ok=True)
        path = directory / 'markers.jsonl'
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, 'O_NOFOLLOW', 0)
        if path.is_symlink():
            raise ValueError('Refusing symlinked marker file')
        fd = os.open(path, flags, 0o600)
        try:
            # Single append write preserves each JSONL record across concurrent calls.
            data = body + b'\n'
            if os.write(fd, data) != len(data):
                raise OSError('Incomplete marker queue write')
        finally:
            os.close(fd)
        return {'status': 'queued', 'queue': str(path), **payload}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('label')
    parser.add_argument('--session-id')
    args = parser.parse_args()
    try:
        print(json.dumps(record(args.label, args.session_id)))
    except (ValueError, OSError) as error:
        parser.exit(1, str(error) + '\n')


if __name__ == '__main__':
    main()
