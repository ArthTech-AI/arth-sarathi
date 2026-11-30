#!/usr/bin/env python3
"""Codex-scoped routing and explicit execution. Stdlib only; no implicit fallback."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid

spec = importlib.util.spec_from_file_location('memory_setup', Path(__file__).with_name('codex-memory.py'))
shared = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shared)
MODEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}')
EFFORTS = {'none', 'minimal', 'low', 'medium', 'high', 'xhigh'}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def post(path, body, env):
    url = shared.endpoint(env.get('ARTH_ROUTER_URL', ''))
    token = env.get('ARTH_ROUTER_TOKEN') or env.get('ARTH_PLATFORM_TOKEN')
    if not token:
        try:
            # Resolve shared identity literally, without sourcing shell files.
            token = shared.credentials(Path('/nonexistent-arth-router-project'), environ={})
        except ValueError:
            token = None
    headers = {'content-type': 'application/json'}
    if token:
        headers['authorization'] = 'Bearer ' + token
    req = urllib.request.Request(url + path, data=json.dumps(body).encode(), headers=headers, method='POST')
    with urllib.request.build_opener(NoRedirect).open(req, timeout=2) as response:
        raw = response.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError('Oversized router response')
    result = json.loads(raw)
    if not isinstance(result, dict):
        raise ValueError('Invalid router response')
    return result


def route(task, project, models, *, type_hint='general', platform='openai-api', user=None, env=None, transport=None):
    env = os.environ if env is None else env
    if not isinstance(task, str) or not task.strip() or len(task) > 100000:
        raise ValueError('Task must contain 1–100000 characters')
    if not models or not all(MODEL.fullmatch(model) for model in models):
        raise ValueError('Supply explicit Codex model IDs with --model')
    if platform not in ('openai-api', 'chatgpt-seat'):
        raise ValueError('Unsupported Codex platform')
    user = user or env.get('ARTH_USER')
    if platform == 'chatgpt-seat' and (not isinstance(user, str) or not re.fullmatch(r'[A-Za-z0-9._@-]{1,128}', user)):
        raise ValueError('Seat routing requires --user or ARTH_USER for per-user capacity')
    scope = shared.project_scope(project, shared.context_module())
    if not env.get('ARTH_ROUTER_URL'):
        return {'status': 'unavailable', 'reason': 'ARTH_ROUTER_URL is not configured'}
    body = {'task': {'description': task, 'type_hint': type_hint, 'context': {'repo': scope}},
            'options': {'harnesses': ['codex-cli'], 'llms': list(dict.fromkeys(models)), 'platforms': [platform]},
            'principal': {'org': env.get('ARTH_ORG', 'default'), 'project': scope}}
    if user:
        body['principal']['user'] = user
    call = transport or (lambda path, payload: post(path, payload, env))
    try:
        data = call('/route', body)
    except urllib.error.HTTPError as error:
        return {'status': 'rejected', 'reason': f'Router HTTP {error.code}; no execution'}
    except (OSError, ValueError, TypeError):
        return {'status': 'unavailable', 'reason': 'Router unavailable or invalid response; no execution'}
    if not isinstance(data, dict):
        return {'status': 'invalid', 'reason': 'Invalid router response'}
    if data.get('denied'):
        return {'status': 'denied', 'reason': 'Router denied this task; no execution'}
    decision, policy = data.get('decision'), data.get('policy')
    if not isinstance(decision, dict) or not isinstance(policy, dict):
        return {'status': 'invalid', 'reason': 'Missing decision or policy'}
    if (decision.get('harness') != 'codex-cli' or decision.get('platform') != platform
            or decision.get('llm') not in models or decision.get('effort') not in EFFORTS | {None}
            or not isinstance(policy.get('decision_id'), str) or not policy['decision_id']):
        return {'status': 'invalid', 'reason': 'Decision does not match the permitted Codex candidates/platform'}
    if platform == 'chatgpt-seat':
        estimate = data.get('estimate', {})
        cost = estimate.get('cost_usd', {}) if isinstance(estimate, dict) else {}
        if (not isinstance(policy.get('pool_used'), str) or not policy['pool_used'].endswith(':' + user)
                or policy.get('pace_state') in (None, 'exhausted')
                or not isinstance(cost, dict) or cost.get('min') != 0 or cost.get('max') != 0):
            return {'status': 'invalid', 'reason': 'Seat route requires available prepaid capacity and zero configured marginal cost'}
    return {'status': 'routed', 'harness': 'codex-cli', 'platform': platform,
            'model': decision['llm'], 'effort': decision.get('effort'),
            'decision_id': policy['decision_id'], 'project': str(project), 'scope': scope,
            'pool': policy.get('pool_used'), 'user': user,
            'accounting': 'subscription-capacity-proxy' if platform == 'chatgpt-seat' else 'api-metered',
            'authentication': 'not-checked'}


def summarize(returncode, stdout):
    completed, failed = 0, False
    usage = {}
    answer = ''
    usage_complete = True
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        failed = failed or event.get('type') in ('turn.failed', 'error')
        item = event.get('item')
        if event.get('type') == 'item.completed' and isinstance(item, dict) and item.get('type') == 'agent_message':
            if isinstance(item.get('text'), str):
                answer = item['text'][:16000]
        if event.get('type') == 'turn.completed':
            completed += 1
            values = event.get('usage', {})
            keys = ('input_tokens', 'output_tokens', 'cached_input_tokens')
            if (not isinstance(values, dict) or not all(type(values.get(k)) is int and values[k] >= 0 for k in keys)
                    or values['cached_input_tokens'] > values['input_tokens']):
                usage_complete = False
            if isinstance(values, dict):
                for key in ('input_tokens', 'output_tokens', 'cached_input_tokens'):
                    value = values.get(key)
                    if type(value) is int and value >= 0:
                        usage[key] = usage.get(key, 0) + value
    status = 'completed' if returncode == 0 and completed and not failed else 'failed'
    return {'status': status, 'exit_code': returncode, 'usage': usage, 'task_success': None,
            'usage_complete': bool(completed) and usage_complete, 'answer': answer}


def run_codex(command, *, input, text, capture_output, timeout, env, cwd):
    """Stop the CLI's process group on timeout, including running shell children."""
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=text, env=env, cwd=cwd,
                          start_new_session=os.name == 'posix') as process:
        try:
            stdout, stderr = process.communicate(input, timeout=timeout)
        except subprocess.TimeoutExpired:
            if os.name == 'posix':
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
            process.communicate()
            raise
        return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)


def seat_auth(env, probe=None):
    if any(env.get(key) for key in ('CODEX_API_KEY', 'OPENAI_API_KEY', 'CODEX_ACCESS_TOKEN')):
        return False
    result = (probe or subprocess.run)(['codex', 'login', 'status'], text=True,
                                       capture_output=True, timeout=10, env=dict(env))
    return result.returncode == 0 and 'Logged in using ChatGPT' in (result.stdout + result.stderr)


def execute(plan, task, *, env=None, runner=None, transport=None, timeout=300, sandbox='read-only', auth_probe=None):
    env = os.environ if env is None else env
    if plan.get('status') != 'routed':
        return {'status': 'not-started', 'reason': 'No valid routing decision'}
    seat = plan.get('platform') == 'chatgpt-seat'
    if not seat and not env.get('CODEX_API_KEY'):
        return {'status': 'not-started', 'reason': 'openai-api execution requires CODEX_API_KEY; ChatGPT seat fallback is not used'}
    if seat:
        try:
            authenticated = seat_auth(env, auth_probe)
        except (OSError, subprocess.SubprocessError):
            authenticated = False
        if not authenticated:
            return {'status': 'not-started', 'reason': 'Seat execution requires a confirmed ChatGPT login and no API/access-token environment overrides'}
    if sandbox not in ('read-only', 'workspace-write') or not 1 <= timeout <= 3600:
        raise ValueError('Invalid execution limits')
    command = ['codex', 'exec', '--json', '--ephemeral', '--sandbox', sandbox,
               '-C', plan['project'], '--model', plan['model'],
               '-c', 'model_provider="openai"',
               '-c', 'agents.enabled=false']
    if seat:
        command += ['-c', 'forced_login_method="chatgpt"']
    else:
        command += ['-c', 'openai_base_url="https://api.openai.com/v1"']
    if plan.get('effort'):
        command += ['-c', 'model_reasoning_effort=' + json.dumps(plan['effort'])]
    command += ['-']
    start = time.monotonic()
    try:
        result = (runner or run_codex)(command, input=task, text=True, capture_output=True,
                                            timeout=timeout, env=dict(env), cwd=plan['project'])
        summary = summarize(result.returncode, result.stdout)
    except subprocess.TimeoutExpired:
        summary = {'status': 'timeout', 'task_success': None, 'usage': {}, 'reason': 'Execution stopped; workspace may contain partial changes. No retry was attempted.'}
    except OSError:
        return {'status': 'not-started', 'reason': 'Codex could not be started'}
    # CLI completion alone is not proof of task quality. Never invent cost/gate results.
    body = {'decision_id': plan['decision_id'], 'success': None if summary['status'] == 'completed' else False,
            'duration_secs': int(time.monotonic() - start), 'overridden': False,
            'idempotency_key': 'codex-' + uuid.uuid4().hex}
    usage = summary['usage']
    # Codex's input total includes cached input; router prices these separately.
    if summary.get('usage_complete'):
        body['tokens'] = {'input': usage['input_tokens'] - usage['cached_input_tokens'],
                          'output': usage['output_tokens'], 'cache_read': usage['cached_input_tokens']}
    try:
        recorded = (transport or (lambda path, payload: post(path, payload, env)))('/outcome', body)
        summary['outcome_reporting'] = ('reported' if isinstance(recorded, dict) and recorded.get('recorded') is True
                                        else 'unconfirmed; no retry attempted')
    except (OSError, ValueError, TypeError):
        summary['outcome_reporting'] = 'unknown; no retry attempted'
    return summary


WORKFLOW_TYPES = {'implement': 'implementation', 'review-pr': 'code_review', 'planning': 'planning',
                  'fix': 'bug_fix', 'qa': 'testing', 'precheck': 'testing', 'pr': 'general'}


def workflow_task(project, task, workflow=None):
    if workflow is None:
        return task
    if workflow not in WORKFLOW_TYPES:
        raise ValueError('Unsupported routed workflow')
    file = shared.safe(project, f'.agents/skills/{workflow}/SKILL.md')
    if not file.is_file():
        raise ValueError('Install the requested native skill before routing this workflow')
    return f'Use ${workflow} from .agents/skills/{workflow}/SKILL.md for this task. Do not route recursively.\n\n' + task


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', nargs='?', default='.')
    parser.add_argument('--task', required=True, help='Task text, or - to read stdin')
    parser.add_argument('--model', action='append', required=True, help='Explicit permitted model ID; repeat for candidates')
    parser.add_argument('--type', default='general')
    parser.add_argument('--platform', choices=('openai-api', 'chatgpt-seat'), default='openai-api')
    parser.add_argument('--user', help='Stable router principal ID for per-user seat capacity')
    parser.add_argument('--workflow', choices=tuple(WORKFLOW_TYPES))
    parser.add_argument('--execute', action='store_true', help='Execute using the selected API or ChatGPT authentication path')
    parser.add_argument('--sandbox', choices=('read-only', 'workspace-write'), default='read-only')
    parser.add_argument('--timeout', type=int, default=300)
    args = parser.parse_args()
    try:
        if args.execute and args.platform == 'openai-api' and not os.environ.get('CODEX_API_KEY'):
            print(json.dumps({'status': 'not-started', 'reason': 'CODEX_API_KEY is required for openai-api execution'}))
            return 1
        task = sys.stdin.read(100001) if args.task == '-' else args.task
        project = Path(args.project).resolve(strict=True)
        setup_spec = importlib.util.spec_from_file_location('codex_setup', Path(__file__).resolve().parents[1] / 'skills/_lib/codex-setup.py')
        setup_module = importlib.util.module_from_spec(setup_spec)
        setup_spec.loader.exec_module(setup_module)
        project_env = setup_module.router_env(project, os.environ)
        prompt = workflow_task(project, task, args.workflow)
        plan = route(task, project, args.model, type_hint=WORKFLOW_TYPES.get(args.workflow, args.type),
                     platform=args.platform, user=args.user, env=project_env)
        if args.workflow:
            plan['workflow'] = args.workflow
        if args.execute:
            plan['execution'] = execute(plan, prompt, timeout=args.timeout, sandbox=args.sandbox, env=project_env)
        print(json.dumps(plan, indent=2))
        return 0 if plan['status'] == 'routed' and (not args.execute or plan['execution']['status'] == 'completed') else 1
    except (OSError, ValueError, TypeError, KeyError):
        print('Arth Codex route failed. Check project origin, model IDs, URL and execution limits.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
