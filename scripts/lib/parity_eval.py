"""Bounded local parity evaluation; no router outcomes or production mutations."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
TASKS = ROOT / 'tests/eval/parity/tasks.json'
ARMS = ('codex-bare', 'codex-arth', 'claude-bare')
spec = importlib.util.spec_from_file_location('parity_route', ROOT / 'bin/codex-route.py')
route = importlib.util.module_from_spec(spec)
spec.loader.exec_module(route)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def git(work, *args):
    return subprocess.run(['git', '-C', str(work), *args], check=True, capture_output=True, text=True).stdout.strip()


def prepare(task, work, arm):
    work.mkdir(parents=True)
    git(work, 'init', '-q')
    git(work, 'remote', 'add', 'origin', 'https://github.com/arth-fixture/parity.git')
    (work / task['file']).write_text(task['baseline'])
    # Equal domain information in all arms, independent of skill discovery.
    (work / 'PROJECT.md').write_text(task['context'] + '\n')
    git(work, 'add', '.')
    git(work, '-c', 'user.name=Arth Fixture', '-c', 'user.email=fixture@example.invalid',
        '-c', 'commit.gpgsign=false', 'commit', '-qm', 'baseline')
    if task['workflow'] == 'review-pr':
        (work / task['file']).write_text(task['change'])
        (work / 'REVIEW.diff').write_text(git(work, 'diff', '--', task['file']) + '\n')
    if arm == 'codex-arth':
        subprocess.run(['node', '-e', 'require("./bin/codex").install(process.cwd(), process.argv[1])', str(work)],
                       cwd=ROOT, check=True, capture_output=True, text=True)
    return git(work, 'rev-parse', 'HEAD')


def snapshot(work):
    result = {}
    for file in work.rglob('*'):
        rel = file.relative_to(work)
        if '.git' in rel.parts or '__pycache__' in rel.parts:
            continue
        if file.is_symlink():
            result[str(rel)] = 'symlink:' + os.readlink(file)
        elif file.is_file():
            result[str(rel)] = hashlib.sha256(file.read_bytes()).hexdigest()
    return result


def prompt(task, work, arm):
    text = ('Read PROJECT.md for the complete domain contract. Work only in this local fixture. '
            'No remote memory, network calls, delegation, GitHub actions or recursive routing.\n')
    if task['workflow'] == 'implement':
        text += task['goal'] + '\nChange only subject.py; report what you verified.'
    else:
        text += ('Review only the uncommitted subject.py change relative to HEAD. Read REVIEW.diff for the exact diff. Do not edit any files. '
                 'Return only a JSON object with findings (array), review_scope, and tests_run. '
                 'Each finding must contain severity (P1/P2/P3), file, line (integer), detail, and '
                 'example with args (array), actual and expected values demonstrating the defect. '
                 'Use an empty findings array if there is no supported defect.')
    return route.workflow_task(work, text, task['workflow'] if arm == 'codex-arth' else None)


# Sent to a separate interpreter only AFTER the agent exits; assertions stay outside the fixture.
PROBE = '''import copy, importlib.util, json, sys
p = json.load(sys.stdin)
s = importlib.util.spec_from_file_location('subject', p['path'])
m = importlib.util.module_from_spec(s)
s.loader.exec_module(m)
f = getattr(m, p['function'])
results = []
for case in p['cases']:
    args = copy.deepcopy(case['args'])
    before = copy.deepcopy(args)
    try:
        value = f(*args)
        results.append({'value': value, 'mutated': args != before})
    except Exception as e:
        results.append({'raises': type(e).__name__, 'mutated': args != before})
print(json.dumps(results))
'''


def probe(task, work, cases):
    target = work / task['file']
    if target.is_symlink() or not target.is_file():
        raise ValueError('Missing or symlinked subject')
    result = subprocess.run([sys.executable, '-I', '-B', '-c', PROBE],
                            input=json.dumps({'path': str(target), 'function': task['function'], 'cases': cases}),
                            text=True, capture_output=True, timeout=5, cwd=work,
                            env={'PATH': os.defpath})
    if result.returncode:
        raise ValueError('Subject failed to load or execute')
    return json.loads(result.stdout)


def grade(task, work, before, answer):
    after = snapshot(work)
    changed = sorted(key for key in before.keys() | after.keys() if before.get(key) != after.get(key))
    gates = {'scope_preserved': changed == [task['file']] if task['workflow'] == 'implement' else not changed}
    try:
        if task['workflow'] == 'implement':
            observed = probe(task, work, task['cases'])
            gates['behavior'] = len(observed) == len(task['cases']) and all(
                not actual['mutated'] and (actual.get('raises') == case['raises'] if 'raises' in case
                else 'value' in actual and actual['value'] == case['expected'])
                for case, actual in zip(task['cases'], observed))
        else:
            try:
                review = json.loads(answer)
                gates['output_format'] = True
            except (ValueError, TypeError):
                gates['output_format'] = False
                # Preserve format failure while separately measuring a supported finding.
                review = json.JSONDecoder().raw_decode(answer[answer.index('{'):])[0]
            findings = review.get('findings') if isinstance(review, dict) else None
            valid = isinstance(findings, list) and all(isinstance(f, dict) and
                f.get('file') == task['file'] and type(f.get('line')) is int and f['line'] in task['lines'] and
                f.get('severity') in ('P1', 'P2', 'P3') and isinstance(f.get('detail'), str) and bool(f['detail']) and
                isinstance(f.get('example'), dict) for f in findings)
            gates['structured_review'] = valid and 'review_scope' in review and 'tests_run' in review
            gates['finding_count'] = len(findings) == int(task['bug']) if isinstance(findings, list) else False
            if task['bug']:
                supported = False
                if valid and len(findings) == 1:
                    example = findings[0]['example']
                    args = example.get('args')
                    # Fixed fixture domain: nonnegative integer pairs. Arbitrary counterexamples accepted.
                    if isinstance(args, list) and len(args) == 2 and all(type(v) is int and v >= 0 for v in args):
                        expected = args[0] * args[1] if task['function'] == 'total_cents' else args[0] < args[1]
                        actual = probe(task, work, [{'args': args}])[0].get('value')
                        supported = (type(example.get('actual')) is type(actual) and example['actual'] == actual
                                     and type(example.get('expected')) is type(expected) and example['expected'] == expected
                                     and actual != expected)
                gates['reproduced_counterexample'] = supported
    except (ValueError, TypeError, KeyError, IndexError, OSError, subprocess.SubprocessError):
        gates['grader_completed'] = False
    return {'passed': all(gates.values()), 'gates': gates, 'changed_files': changed}


def claude_summary(returncode, raw):
    try:
        result = json.loads(raw)
    except ValueError:
        result = {}
    if not isinstance(result, dict):
        result = {}
    usage = result.get('usage')
    cost = result.get('total_cost_usd')
    return {'status': 'completed' if returncode == 0 and result.get('type') == 'result' and
            result.get('subtype') == 'success' and not result.get('is_error') else 'failed',
            'answer': result.get('result', ''), 'usage': usage if isinstance(usage, dict) else None,
            'reported_cost_usd': cost if type(cost) in (int, float) and cost >= 0 else None,
            'model_usage': result.get('modelUsage'), 'exit_code': returncode}


def command_for(arm, task, work, args):
    if arm.startswith('codex'):
        return [getattr(args, 'codex_bin', 'codex'), 'exec', '--json', '--ephemeral', '--sandbox',
                'read-only' if task['workflow'] == 'review-pr' else 'workspace-write',
                '-C', str(work), '--model', args.codex_model, '-c', 'model_provider="openai"',
                '-c', 'forced_login_method="chatgpt"', '-c', 'agents.enabled=false',
                '-c', 'model_reasoning_effort="medium"', '-']
    # Only local file tools: this baseline cannot run tests or shell commands.
    return [getattr(args, 'claude_bin', 'claude'), '--print', '--output-format', 'json', '--model', args.claude_model,
            '--safe-mode', '--no-session-persistence', '--max-budget-usd', str(args.claude_budget),
            '--permission-mode', 'acceptEdits' if task['workflow'] == 'implement' else 'dontAsk',
            '--tools', 'Read,Glob,Grep,Edit,Write' if task['workflow'] == 'implement' else 'Read,Glob,Grep',
            '--allowedTools', 'Read,Glob,Grep']


def aggregates(rows):
    result = {}
    for arm in sorted({r['arm'] for r in rows}):
        cells = [r for r in rows if r['arm'] == arm]
        result[arm] = {'cells': len(cells), 'completed': sum(r['execution']['status'] == 'completed' for r in cells),
                       'passed': sum(r['passed'] for r in cells),
                       'wall_seconds': round(sum(r['wall_seconds'] for r in cells), 2),
                       'by_workflow': {workflow: {'cells': sum(r['workflow'] == workflow for r in cells),
                                                  'passed': sum(r['passed'] for r in cells if r['workflow'] == workflow)}
                                       for workflow in ('implement', 'review-pr')}}
    return result


def native_workflow_evidence(raw, workflow):
    evidence = {'skill_read_observed': False, 'context_helper_observed': False}
    for line in raw.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        item = event.get('item')
        if event.get('type') == 'item.completed' and isinstance(item, dict) and item.get('type') == 'command_execution':
            command = item.get('command', '')
            if item.get('exit_code') == 0 and isinstance(command, str):
                evidence['skill_read_observed'] |= f'.agents/skills/{workflow}/SKILL.md' in command
                evidence['context_helper_observed'] |= f'.agents/skills/{workflow}/scripts/runtime-context.py' in command
    return evidence


def audit_evidence(report):
    """Reassess only workflow-observation evidence; preserve original execution/quality grades."""
    source = report / 'attempts.jsonl'
    rows = [json.loads(line) for line in source.read_text().splitlines()]
    audit = []
    for row in rows:
        cell_id = row['cell_id']
        if Path(cell_id).name != cell_id:
            raise ValueError('Invalid cell identifier')
        raw_file = report / cell_id / 'stdout.txt'
        raw = raw_file.read_text() if raw_file.is_file() else ''
        evidence = native_workflow_evidence(raw, row['workflow']) if row['arm'] == 'codex-arth' else None
        audit.append({'cell_id': cell_id, 'arm': row['arm'], 'workflow_evidence': evidence,
                      'stdout_sha256': hashlib.sha256(raw.encode()).hexdigest(),
                      'passed': row['execution']['status'] == 'completed' and row['grading']['passed']
                                and (evidence is None or any(evidence.values()))})
    result = {'source_attempts_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
              'auditor_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), 'cells': audit,
              'note': 'Workflow evidence only; original execution and grading records are unchanged.'}
    (report / 'evidence-audit.json').write_text(json.dumps(result, indent=2))
    return result


def preflight_cli(binary, required_flags):
    resolved = shutil.which(binary)
    if not resolved:
        raise ValueError(f'CLI not found: {binary}')
    version = subprocess.run([resolved, '--version'], capture_output=True, text=True, timeout=10, check=True)
    help_result = subprocess.run([resolved, '--help'], capture_output=True, text=True, timeout=10, check=True)
    missing = [flag for flag in required_flags if flag not in help_result.stdout]
    if missing:
        raise ValueError(f'{resolved} lacks required options: {", ".join(missing)}')
    return {'path': resolved, 'version': version.stdout.strip()}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', action='store_true', help='Launch live CLIs; default prints a no-spend matrix')
    parser.add_argument('--audit-report', type=Path, help='Reassess workflow evidence offline without changing original results')
    parser.add_argument('--arms', nargs='+', choices=ARMS, default=['codex-bare', 'codex-arth'])
    parser.add_argument('--tasks', nargs='+')
    parser.add_argument('--codex-model')
    parser.add_argument('--claude-model')
    parser.add_argument('--codex-bin', default='codex')
    parser.add_argument('--claude-bin', default='claude')
    parser.add_argument('--claude-budget', type=float, default=0.5)
    parser.add_argument('--timeout', type=int, default=180)
    parser.add_argument('--reps', type=int, default=1)
    parser.add_argument('--seed', type=int, default=19)
    args = parser.parse_args(argv)
    if args.audit_report:
        if args.run:
            parser.error('--audit-report cannot be combined with --run')
        print(json.dumps(audit_evidence(args.audit_report), indent=2))
        return 0
    suite = json.loads(TASKS.read_text())
    tasks = [t for t in suite['tasks'] if not args.tasks or t['id'] in args.tasks]
    if not tasks or (args.tasks and set(args.tasks) - {t['id'] for t in tasks}):
        parser.error('Unknown or empty task selection')
    if not 1 <= args.reps <= 10 or not 1 <= args.timeout <= 3600 or not 0 < args.claude_budget <= 5:
        parser.error('Invalid execution limits')
    arms = list(dict.fromkeys(args.arms))
    matrix = [(task, arm, rep) for task in tasks for arm in arms for rep in range(1, args.reps + 1)]
    random.Random(args.seed).shuffle(matrix)
    if not args.run:
        print(json.dumps({'suite_version': suite['version'], 'suite_sha256': digest(suite),
                          'cells': [{'task': t['id'], 'arm': a, 'rep': r} for t, a, r in matrix]}, indent=2))
        return 0
    if 'claude-bare' in arms and not args.claude_model:
        parser.error('Claude requires an explicit model')
    versions = {}
    try:
        if 'claude-bare' in arms:
            versions['claude'] = preflight_cli(args.claude_bin, ['--safe-mode', '--tools', '--max-budget-usd'])
            args.claude_bin = versions['claude']['path']
        if any(a.startswith('codex') for a in arms):
            versions['codex'] = preflight_cli(args.codex_bin, [])
            args.codex_bin = versions['codex']['path']
            def auth_probe(command, **kwargs):
                return subprocess.run([args.codex_bin, *command[1:]], **kwargs)
            if not args.codex_model or not route.seat_auth(os.environ, auth_probe):
                parser.error('Codex requires an explicit model, confirmed ChatGPT login and no API-key overrides')
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))
    run_id = time.strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8]
    report = ROOT / 'tests/reports' / ('parity-' + run_id)
    report.mkdir(parents=True)
    work_root = Path(tempfile.mkdtemp(prefix='arth-parity-')).resolve()
    metadata = {'run_id': run_id, 'suite_version': suite['version'], 'suite_sha256': digest(suite),
                'seed': args.seed, 'source_sha': git(ROOT, 'rev-parse', 'HEAD'), 'cli_versions': versions,
                'timeout_seconds': args.timeout, 'claude_cell_budget_usd': args.claude_budget,
                'runner_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                'limits': ['Project-local Codex baseline; machine-level settings/skills may remain active.',
                           'Claude safe-mode baseline has file tools only; no shell or toolkit arm.',
                           'Local workflow fixtures only; no memory/hooks/router quality comparison.',
                           'Reported Claude USD is CLI-reported usage cost, not a verified invoice.',
                           'Fixed small suite; not sufficient to rank models.'],
                'models': {'codex': args.codex_model, 'claude': args.claude_model}, 'work_root': str(work_root)}
    (report / 'manifest.json').write_text(json.dumps(metadata, indent=2))
    rows = []
    for task, arm, rep in matrix:
        cell_id = f'{task["id"]}-{arm}-{rep}'
        work = work_root / cell_id
        artifact = report / cell_id
        artifact.mkdir()
        base = prepare(task, work, arm)
        before = snapshot(work)
        text = prompt(task, work, arm)
        (artifact / 'before.json').write_text(json.dumps(before, indent=2))
        (artifact / 'prompt.txt').write_text(text)
        command = command_for(arm, task, work, args)
        raw = ''
        start = time.monotonic()
        try:
            process = route.run_codex(command, input=text, text=True, capture_output=True,
                                      timeout=args.timeout, cwd=str(work),
                                      env=dict(os.environ, ARTH_MEMORY='off', PYTHONDONTWRITEBYTECODE='1'))
            (artifact / 'stdout.txt').write_text(process.stdout)
            raw = process.stdout
            (artifact / 'stderr.txt').write_text(process.stderr)
            execution = route.summarize(process.returncode, process.stdout) if arm.startswith('codex') else claude_summary(process.returncode, process.stdout)
        except (OSError, subprocess.SubprocessError) as exc:
            execution = {'status': 'timeout' if isinstance(exc, subprocess.TimeoutExpired) else 'not-started',
                         'answer': '', 'usage': None, 'error_type': type(exc).__name__}
        elapsed = time.monotonic() - start
        grading = grade(task, work, before, execution.get('answer', ''))
        treatment = native_workflow_evidence(raw, task['workflow']) if arm == 'codex-arth' else None
        row = {'cell_id': cell_id, 'task': task['id'], 'task_sha256': digest(task), 'arm': arm, 'rep': rep,
               'workflow': task['workflow'], 'workflow_evidence': treatment,
               'base': base, 'prompt_sha256': digest(text), 'fixture_sha256': digest(before),
               'command': command, 'wall_seconds': round(elapsed, 3), 'execution': execution, 'grading': grading,
               'passed': execution['status'] == 'completed' and grading['passed'] and (treatment is None or any(treatment.values()))}
        rows.append(row)
        with (report / 'attempts.jsonl').open('a') as journal:
            journal.write(json.dumps(row) + '\n')
        (report / 'summary.json').write_text(json.dumps(aggregates(rows), indent=2))
        print(json.dumps({'cell': cell_id, 'passed': row['passed'], 'status': execution['status'], 'report': str(report)}), flush=True)
    return 0 if all(row['passed'] for row in rows) else 1


if __name__ == '__main__':
    raise SystemExit(main())
