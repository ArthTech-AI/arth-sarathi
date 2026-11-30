#!/usr/bin/env python3
"""Native routing hints from shared Arth rules; never executes routed tasks."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import time
import tomllib

ROUTES = {'incident-prod': 'incident', 'incident-perf': 'incident', 'bug-fix-issue': 'bug-fix'}
SKILLS = {'incident': 'incident', 'ci-fix': 'ci-fix', 'bug-fix': 'fix', 'pr-creation': 'pr',
          'implementation': 'implement', 'feature-planning': 'planning', 'qa-testing': 'qa',
          'code-review': 'review-pr', 'research': 'wiki-knowledge-base', 'sre-ops': 'sre',
          'restart': 'restart', 'goal': 'goal', 'autopilot': 'autopilot', 'calibrate': 'calibrate'}
AGENTS = {'codebase-search': 'explore-light', 'git-ops': 'ops', 'ops': 'ops',
          'frontend': 'frontend', 'backend': 'backend', 'architecture': 'architect', 'advisor': 'architect'}


def read(path, limit=1024*1024):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        return ''
    return path.read_text()


def scoped(root, name):
    file = root / name
    if not file.resolve().is_relative_to(root):
        raise ValueError('routing path leaves project')
    current = root
    for part in Path(name).parts:
        current /= part
        if current.is_symlink():
            raise ValueError('routing path is symlinked')
    return file


def state(root, name):
    try:
        data = json.loads(read(scoped(root, name)))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def shared_rules(asset):
    # Parse data from the owned source; never source its host-specific setup/dispatch.
    source = read(asset('hooks/triage-router.sh'))
    body = source.split('regex_route() {', 1)[1].split('\n}\n', 1)[0]
    rules = re.findall(r'''grep -qiE '([^']+)'; then\s+REGEX_ROUTE="([^"]+)"''', body)
    if len(rules) != 24:
        raise ValueError('shared route rule shape changed; adapter requires review')
    return rules


def classify(prompt, asset):
    for pattern, route in shared_rules(asset):
        if re.search(pattern, prompt, re.I):
            return ROUTES.get(route, route)
    # Shared intent-classifier fills objective/short feature phrases not in the ladder.
    source = read(asset('hooks/intent-classifier.sh'))
    for pattern, skill in re.findall(r'grep -qE "([^"\n]+)"; then\s+suggestion="/([^"\n]+)"', source):
        if re.search(pattern, prompt.lower()):
            name = skill.split()[0]
            return next((route for route, target in SKILLS.items() if target == name), '')
    return ''


def call(argv, root, env, timeout=3):
    proc = subprocess.Popen(argv, cwd=root, env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate()
        raise ValueError('routing deadline exceeded')
    if proc.returncode:
        raise ValueError('routing client unavailable')
    return out


def semantic(prompt, baseline, root, env, asset):
    result = {'mode': 'off', 'route': baseline, 'decision_id': None}
    # New names first, then the legacy aliases (removed in 1.2.0).
    # Fail-secure: an explicit off under either name wins (kill switch 0/off/false/no).
    kills = (env.get('ARTH_DECISIONS_ROUTE'), env.get('TRIAGE_USE_TYPESAFE'))  # legacy alias
    modes = (env.get('ARTH_DECISIONS_MODE'), env.get('JEV_MODE'))  # legacy alias
    if any((k or '').strip().lower() in ('0', 'off', 'false', 'no') for k in kills) \
            or any((m or '').strip().lower() == 'off' for m in modes):
        return result
    # Shared mode ladder uses explicit env/project/user opt-in; it is independent of memory mode.
    child_env = dict(env, CLAUDE_PROJECT_DIR=str(root), ARTH_DECISIONS_CONTEXT='hook',
                     ARTH_DECISIONS_TIMEOUT_MS='1500')
    child_env.update(JEV_CONTEXT='hook', JEV_TIMEOUT_MS='1500')  # legacy alias (same values)
    wrapper = str(asset('skills/_lib/decisions.sh'))
    mode = call(['bash', wrapper, 'mode', '--gate', 'route'], root, child_env, 1.0).strip()
    result['mode'] = mode if mode in ('shadow', 'enforce') else 'off'
    if result['mode'] == 'off':
        return result
    helper_spec = importlib.util.spec_from_file_location('shared_decisions_route', asset('hooks/lib/decisions-routing.py'))
    helper = importlib.util.module_from_spec(helper_spec)
    helper_spec.loader.exec_module(helper)
    if len(prompt) > 8000 or helper._looks_like_credential(prompt):
        return dict(result, status='prompt withheld')
    question_path = asset('hooks/decisions/route.json')
    question = json.loads(read(question_path))
    # Do not put the raw prompt in native state; the shared Arth Decisions client owns redaction/log policy.
    fd, name = tempfile.mkstemp(prefix='arth-codex-triage-')
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump({'user_message': prompt, 'has_active_goal': False, 'has_active_autopilot': False,
                       'project': root.name, 'org': env.get('ARTH_ORG', 'default')}, stream)
        raw = call(['bash', wrapper, 'ask', name, str(question_path), '--gate', 'route',
                    '--skill', 'triage-router', '--step', 'codex-prompt', '--old-decision', baseline],
                   root, child_env, 1.8)
        answer = helper._extract_answer(raw, question['criteria'])
        if answer is None:
            raise ValueError('routing response invalid')
        choice, confidence, decision_id = answer
        result.update(decision_id=decision_id or None, proposed_route=choice, confidence=confidence)
        if mode == 'enforce' and confidence >= question['thresholds']['act']:
            result['route'] = choice
        return result
    finally:
        Path(name).unlink(missing_ok=True)


def target(root, route):
    skill = SKILLS.get(route)
    if skill and read(scoped(root, '.agents/skills/' + skill + '/SKILL.md')):
        return {'skill': skill, 'invocation': '$' + skill}
    agent = AGENTS.get(route)
    if agent:
        raw = read(scoped(root, '.codex/agents/' + agent + '.toml'))
        if raw:
            data = tomllib.loads(raw)
            return {'agent': agent, 'configured_model': data.get('model'),
                    'configured_effort': data.get('model_reasoning_effort')}
    return {'unavailable_route': route}


def persist(root, event, result):
    session, turn = event.get('session_id'), event.get('turn_id')
    if not isinstance(session, str) or not session or not isinstance(turn, str) or not turn:
        return  # No fabricated correlation when host identity is absent.
    key = hashlib.sha256((session + '\0' + turn).encode()).hexdigest()
    file = scoped(root, '.arth/codex/triage/' + key + '.json')
    if file.exists():
        existing = state(root, str(file.relative_to(root)))
        if existing.get('source') != 'arth-codex-triage-v1':
            raise ValueError('existing routing state preserved')
    file.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.triage-', dir=file.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(dict(result, source='arth-codex-triage-v1', timestamp=time.time(),
                           session_id=session, turn_id=turn, harness='codex-cli',
                           execution_identity=None, outcome=None, outcome_status='pending: native skill-start evidence unavailable'), stream)
        os.replace(temporary, file)
    finally:
        Path(temporary).unlink(missing_ok=True)


def hint(event, root, env, asset):
    prompt = event.get('prompt')
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 8000:
        return ''
    if re.match(r'^\s*[/\$]', prompt) or len(prompt.split()) < 3:
        return ''
    goal = state(root, '.claude/.goals/current.json')
    workflow = state(root, '.claude/.workflow-state.json')
    if goal.get('status') == 'active' or workflow.get('mode') == 'autopilot':
        return ''  # Existing workflow owns continuation and pause handling.
    try:
        baseline = classify(prompt, asset)
        try:
            result = semantic(prompt, baseline, root, env, asset)
        except (OSError, ValueError, ImportError):
            result = {'mode': 'unavailable', 'route': baseline, 'decision_id': None}
        if result['route'] in ('', 'none', 'uncertain'):
            if result.get('decision_id'):
                persist(root, event, result)
            return ''
        result.update(target(root, result['route']), cost=None, dispatch='not-executed')
        persist(root, event, result)
        return ('Arth native routing hint (advisory; respect current task and available tools): ' +
                json.dumps(result, ensure_ascii=False) +
                '\nUse the installed skill or configured native agent when applicable. Missing routes require normal '
                'task handling; no model switch, delegation, execution, cost saving or successful outcome is claimed.')
    except (OSError, ValueError, IndexError):
        return 'Arth routing unavailable; continue the current task using available native capabilities.'
