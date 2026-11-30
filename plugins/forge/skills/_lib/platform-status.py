#!/usr/bin/env python3
"""Read-only, secret-free shared platform inventory with optional bounded health probe."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import urllib.error
import urllib.request
from urllib.parse import urlsplit


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request_json(url):
    parsed = urlsplit(url)
    if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username
            or parsed.password or parsed.query or parsed.fragment
            or (parsed.scheme == 'http' and parsed.hostname not in ('localhost', '127.0.0.1', '::1'))):
        raise ValueError('Health endpoint requires HTTPS or loopback HTTP without credentials/query/fragment')
    try:
        with urllib.request.build_opener(NoRedirect).open(url, timeout=3) as response:
            data = response.read(65537)
            if len(data) > 65536:
                raise ValueError('response-size-limit')
            value = json.loads(data)
            return value, response.status
    except (OSError, ValueError, urllib.error.HTTPError):
        return None, None


def health(url):
    value, status = request_json(url)
    if status is None:
        return {'status': 'unverified', 'reason': 'request-failed-or-invalid-response'}
    return {'status': 'healthy' if isinstance(value, dict) and value.get('ok') is True else 'unhealthy',
            'http_status': status}


def capabilities(url):
    value, status = request_json(url)
    missing = {'status': 'unverified', 'reason': 'missing-or-invalid-explicit-capability-contract'}
    if status != 200 or not isinstance(value, dict) or type(value.get('schemaVersion')) is not int or value['schemaVersion'] != 1:
        return missing
    harnesses = value.get('harnesses')
    native = harnesses.get('codex-cli') if isinstance(harnesses, dict) else None
    if (not isinstance(native, dict) or type(native.get('implemented')) is not bool
            or type(native.get('configured')) is not bool
            or native.get('executor') not in ('container', 'agentcore', 'local')
            or not isinstance(native.get('requirements'), list)
            or not all(isinstance(item, str) for item in native['requirements'])):
        return missing
    ready = (native['implemented'] and native['configured'] and native['executor'] == 'container'
             and native.get('interactiveQuestions') is True and native.get('nativeSkills') is True
             and not native['requirements'])
    return {'status': 'configured' if ready else 'unavailable', 'implemented': native['implemented'],
            'executor': native['executor'], 'missing_requirement_count': len(native['requirements']),
            'interactive_questions': native.get('interactiveQuestions') is True,
            'native_skills': native.get('nativeSkills') is True,
            'live_execution': 'unverified; deployed image, credentials and real run must be validated'}


def inventory(user_dir, health_url=None, capabilities_url=None):
    root = Path(user_dir).expanduser().resolve()
    env_path = root / '.env'
    raw = env_path.read_bytes() if env_path.is_file() else b''
    if len(raw) > 1024 * 1024:
        raise ValueError('Shared environment exceeds inspection size limit')
    # Never source/execute an env file, interpolate it, or return credential values.
    configured = set()
    for line in raw.decode('utf-8').splitlines():
        match = re.fullmatch(r'\s*(?:export\s+)?([A-Z][A-Z0-9_]*)\s*=\s*(.*?)\s*', line)
        if match and match[2] not in ('', '""', "''"):
            configured.add(match[1])
    providers = {'anthropic': ('ANTHROPIC_API_KEY',), 'openai': ('OPENAI_API_KEY', 'OPENAI_BASE_URL'),
                 'gemini': ('GEMINI_API_KEY', 'GOOGLE_API_KEY'), 'bedrock': ('AWS_BEARER_TOKEN_BEDROCK',),
                 'ollama': ('OLLAMA_HOST',), 'lmstudio': ('LMSTUDIO_HOST',)}
    return {'shared_directory': str(root), 'compose_present': (root / 'docker-compose.yml').is_file(),
            'environment_sha256': hashlib.sha256(raw).hexdigest(),
            'explain': {'provider_inputs_present': [name for name, keys in providers.items() if configured.intersection(keys)],
                        'explicit_provider': 'ARTH_EXPLAIN_PROVIDER' in configured,
                        'explicit_model': 'ARTH_EXPLAIN_MODEL' in configured,
                        'delivery': 'unverified; actual dashboard Explain request required'},
            'engine_health': health(health_url) if health_url else {'status': 'not-probed'},
            'cloud_runs': {'codex': capabilities(capabilities_url) if capabilities_url else {'status': 'not-probed'},
                           'chatgpt_subscription_forwarding': 'not-established'},
            'writes': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--user-dir', default=str(Path.home() / '.arthai'))
    parser.add_argument('--health-url')
    parser.add_argument('--capabilities-url')
    args = parser.parse_args()
    try:
        print(json.dumps(inventory(args.user_dir, args.health_url, args.capabilities_url), indent=2))
    except (OSError, ValueError) as error:
        parser.exit(1, str(error) + '\n')


if __name__ == '__main__':
    main()
