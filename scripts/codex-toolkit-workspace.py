#!/usr/bin/env python3
"""Locate actual Arth maintainer/evaluation sources without copying them into a target repo."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess

COMMON = ('package.json', 'portable.manifest', 'VERSION')
REQUIRED = {
    'docs': ('generate-docs.sh', 'generate-site.sh', 'customer-docs/skills-page-required-sections.txt',
             'customer-docs/docs/skills/_TEMPLATE.md', 'skills/docs/SKILL.md', 'model-policy.yml',
             'README.md', 'GETTING-STARTED.md', 'customer-docs/docs/workflow-comparison.md'),
    'eval': ('scripts/eval-runner.sh', 'scripts/lib/eval_runner.py', 'scripts/lib/eval_grading.py',
             'scripts/provider-registry.sh', 'scripts/lib/provider_registry.py', 'model-policy.yml',
             'tests/benchmark/pricing.yml', 'skills/eval/SKILL.md'),
}
OPTIONAL = {
    'docs': (),
    'eval': ('scripts/eval-evidence-import.sh', 'scripts/lib/eval_evidence_import.py',
             'scripts/eval-annotate.sh', 'scripts/lib/eval_annotate.py',
             'scripts/judge-lane.sh', 'scripts/lib/judge_lane.py',
             'scripts/kpi-composite.sh', 'scripts/lib/kpi_composite.py',
             'skills/_lib/decisions.sh', 'skills/_lib/decisions.py'),
}


def contained_file(root, name):
    file = root / name
    return file.is_file() and file.resolve().is_relative_to(root)


def identify(path):
    path = path.expanduser().resolve()
    package = path / 'package.json'
    if not contained_file(path, 'package.json') or package.stat().st_size > 65536:
        return None
    try:
        data = json.loads(package.read_text())
    except (OSError, ValueError):
        return None
    return path if isinstance(data, dict) and data.get('name') == '@arthai/agents' else None


def git(root, *args):
    try:
        result = subprocess.run(['git', '-C', str(root), *args], capture_output=True, text=True, timeout=2)
        return result.stdout.strip() if result.returncode == 0 else ''
    except (OSError, subprocess.TimeoutExpired):
        return ''


def inspect(root, workflow, project, source):
    missing = [name for name in COMMON + REQUIRED[workflow] if not contained_file(root, name)]
    if workflow == 'eval':
        for directory in ('tests/eval/tasks/sets', 'tests/eval/fixtures', 'providers'):
            file = root / directory
            if not file.is_dir() or not file.resolve().is_relative_to(root) or (directory != 'tests/eval/fixtures' and not any(file.glob('*.y*ml'))):
                missing.append(directory + '/')
    actual = git(root, 'rev-parse', '--show-toplevel')
    checkout = bool(actual and Path(actual).resolve() == root)
    revision = git(root, 'rev-parse', '--verify', 'HEAD') if checkout else ''
    if not checkout or not revision:
        missing.append('Arth toolkit Git checkout with committed HEAD (not a surrounding application repository)')
    return {'status': 'ready' if not missing else 'missing-prerequisites', 'workflow': workflow,
            'invocation_project': str(project), 'toolkit_root': str(root), 'resolution_source': source,
            'same_project': root == project, 'toolkit_revision': revision or None,
            'missing': missing, 'optional_missing': [name for name in OPTIONAL[workflow] if not contained_file(root, name)],
            'python_yaml_available': importlib.util.find_spec('yaml') is not None,
            'engine': str(root / 'scripts/eval-runner.sh') if workflow == 'eval' else None,
            'execution': 'not-started'}


def locate(workflow, project, explicit=None, *, env=None, helper=None):
    env = os.environ if env is None else env
    project = Path(project).expanduser().resolve(strict=True)
    if not project.is_dir():
        raise ValueError('Invocation project must be a directory')
    selected = explicit or env.get('ARTH_TOOLKIT_ROOT')
    if selected:
        root = identify(Path(selected))
        if root is None:
            raise ValueError('Explicit toolkit root is not an @arthai/agents source/package root; target project was not substituted')
        return inspect(root, workflow, project, 'explicit' if explicit else 'ARTH_TOOLKIT_ROOT')
    candidates = [(project, 'invocation-project')]
    executable = shutil.which('arthai', path=env.get('PATH', ''))
    if executable:
        actual = Path(executable).resolve()
        candidates.extend((parent, 'arthai-cli-origin') for parent in list(actual.parents)[:4])
    origin = Path(helper or __file__).resolve()
    candidates.extend((parent, 'resolver-source') for parent in list(origin.parents)[:3])
    checked, seen = [], set()
    for candidate, source in candidates:
        root = identify(candidate)
        if root is None or root in seen:
            continue
        seen.add(root)
        report = inspect(root, workflow, project, source)
        if report['status'] == 'ready':
            return report
        checked.append(report)
    if checked:
        return checked[0]
    raise ValueError('No actual Arth toolkit source found. Supply --toolkit-root CHECKOUT or ARTH_TOOLKIT_ROOT; an arbitrary application is not the toolkit workspace')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('workflow', choices=('docs', 'eval'))
    parser.add_argument('--project', type=Path, default=Path.cwd())
    parser.add_argument('--toolkit-root', type=Path)
    args = parser.parse_args()
    try:
        result = locate(args.workflow, args.project, args.toolkit_root)
        print(json.dumps(result, indent=2))
        return 0 if result['status'] == 'ready' else 2
    except (OSError, ValueError) as error:
        print(json.dumps({'status': 'unavailable', 'execution': 'not-started', 'reason': str(error)}))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
