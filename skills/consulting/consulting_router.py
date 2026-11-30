#!/usr/bin/env python3
"""Read-only consulting phase planner and explicitly authorized state initializer."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys


PHASES = ('discovery', 'assess', 'propose', 'design', 'deliver', 'track')
ROUTES = {
    'discovery': ('client-discovery',),
    'assess': ('opportunity-map',),
    'propose': ('pitch-generator', 'roi-calculator'),
    'design': ('solution-architect',),
    'deliver': ('deliverable-builder',),
    'track': ('engagement-tracker',),
}
PREREQUISITES = {
    'discovery': (),
    'assess': ('profile.md', 'discovery/intake.md', 'discovery/current-state.md',
               'discovery/maturity-assessment.md'),
    'propose': ('profile.md', 'discovery/intake.md', 'discovery/current-state.md',
                'discovery/maturity-assessment.md', 'assessment/opportunity-matrix.md',
                'assessment/roadmap.md'),
    'design': ('profile.json', 'assessment/opportunity-matrix.md'),
    'deliver': ('profile.json',),
    'track': ('profile.json', 'engagement.json', 'tracking'),
}


class ConsultingError(ValueError):
    pass


def _slug(client):
    if not isinstance(client, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}', client):
        raise ConsultingError('client must be a simple directory name (letters, digits, _ or -)')
    return client


def _root(project_root):
    root = Path(project_root).resolve(strict=True)
    if not root.is_dir():
        raise ConsultingError('project root must be an existing directory')
    return root


def _client_dir(root, client):
    target = root / 'clients' / _slug(client)
    if (root / 'clients').is_symlink() or target.is_symlink():
        raise ConsultingError('refusing symlinked shared client workspace')
    if target.exists() and not target.is_dir():
        raise ConsultingError('client workspace path is not a directory')
    if target.exists() and not target.resolve().is_relative_to((root / 'clients').resolve()):
        raise ConsultingError('client workspace escapes the shared clients directory')
    return target


def _read_engagement(directory):
    path = directory / 'engagement.json'
    if path.is_symlink():
        raise ConsultingError('refusing symlinked engagement state')
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
        raise ConsultingError('engagement.json is not a regular small file')
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise ConsultingError(f'engagement.json cannot be read: {exc}') from exc
    if not isinstance(data, dict):
        raise ConsultingError('engagement.json must contain an object')
    return data


def phase_plan(project_root, client, phase=None, available=()):
    root = _root(project_root)
    directory = _client_dir(root, client)
    state = _read_engagement(directory) if directory.exists() else None
    if phase is None:
        phase = state.get('current_phase', 'discovery') if state else 'discovery'
    if phase not in PHASES:
        actual = state.get('current_phase') if state else phase
        return {'client': client, 'phase': actual, 'status': 'invalid_state',
                'error': f'Unknown consulting phase {actual!r}; preserve engagement.json and reconcile schemas manually.',
                'route': [], 'missing_prerequisites': [], 'available_workflows': [],
                'missing_workflows': []}
    if not isinstance(available, (list, tuple, set)) or any(not isinstance(item, str) for item in available):
        raise ConsultingError('available workflows must be a list of names')
    unsafe, missing = [], []
    for relative in PREREQUISITES[phase]:
        path = directory / relative
        current = directory
        if directory.exists():
            for part in Path(relative).parts:
                current = current / part
                if current.is_symlink():
                    unsafe.append(relative)
                    break
        if relative in unsafe:
            continue
        if relative == 'tracking':
            exists = path.is_dir()
        else:
            exists = path.is_file()
        if not exists:
            missing.append(relative)
    route = list(ROUTES[phase])
    available_routes = [name for name in route if name in available]
    missing_routes = [name for name in route if name not in available]
    if unsafe:
        status = 'unsafe_path'
    elif missing:
        status = 'blocked_prerequisites'
    elif not available_routes:
        status = 'unavailable_workflows'
    elif missing_routes:
        status = 'partial'
    else:
        status = 'ready'
    return {'client': client, 'client_root': str(directory), 'phase': phase,
            'status': status, 'route': route, 'available_workflows': available_routes,
            'missing_workflows': missing_routes, 'missing_prerequisites': missing,
            'unsafe_paths': unsafe, 'requires_initialization': state is None,
            'current_phase': state.get('current_phase') if state else None}


def active_engagements(project_root):
    root = _root(project_root)
    clients = root / 'clients'
    if clients.is_symlink():
        raise ConsultingError('refusing symlinked shared client workspace')
    if not clients.exists():
        return []
    if not clients.is_dir():
        raise ConsultingError('clients workspace path is not a directory')
    result = []
    for directory in sorted(clients.iterdir(), key=lambda item: item.name.lower()):
        if directory.is_symlink():
            continue
        if not directory.is_dir() or not (directory / 'engagement.json').is_file():
            continue
        data = _read_engagement(directory)
        if data.get('status') != 'active':
            continue
        result.append({'client': directory.name,
                       'phase': data.get('current_phase', 'unknown'),
                       'status': data.get('status', 'unknown'),
                       'updated': data.get('updated', data.get('created', 'unknown')),
                       'value_projected': data.get('value_captured', {}).get('total_projected', 'Unknown')
                           if isinstance(data.get('value_captured', {}), dict) else 'Unknown'})
    return result


def initialize_engagement(project_root, client, brief=None, *, authorized=False, now=None):
    if not authorized:
        raise ConsultingError('initialization writes shared client files; explicit user authorization is required')
    root = _root(project_root)
    directory = _client_dir(root, client)
    state_path = directory / 'engagement.json'
    profile_path = directory / 'profile.md'
    if state_path.exists() or state_path.is_symlink():
        raise ConsultingError('engagement.json already exists; refusing to overwrite')
    if profile_path.is_symlink():
        raise ConsultingError('refusing symlinked client profile')
    timestamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
    date = timestamp[:10]
    state = {
        'client': client, 'engagement_id': f'{client}-{date.replace("-", "")}',
        'created': timestamp, 'updated': timestamp, 'status': 'active',
        'current_phase': 'discovery',
        'phases': {name: {'status': 'not_started', 'started': None,
                          'completed': None, 'deliverables': []} for name in PHASES},
        'brief': brief, 'contacts': [], 'decisions': [], 'risks': [],
        'value_captured': {'total_projected': 0, 'total_actual': 0, 'by_initiative': []},
    }
    profile = (f'# Client Profile: {client}\n\n'
               f'> Generated by AI Consulting Toolkit | v1.0 | {date}\n\n'
               '## Company Overview\n'
               f'- **Company:** {client}\n- **Industry:** [TBD]\n'
               '- **Size:** [employees]\n- **Revenue:** [annual revenue range]\n'
               '- **Location:** [HQ location]\n\n'
               '## Key Contacts\n\n| Name | Role | Email | Decision Authority |\n'
               '|---|---|---|---|\n| | | | |\n\n'
               '## Business Context\n\n[To be completed during discovery]\n\n'
               '## AI Maturity Score\n\n[To be completed during assessment]\n'
               '- Strategy: _/5\n- Data: _/5\n- Technology: _/5\n- People: _/5\n'
               '- Process: _/5\n- **Total: _/25**\n\n'
               '## Current Technology Stack\n\n[To be completed during discovery]\n\n'
               '## Pain Points & Priorities\n\n[To be completed during discovery]\n\n'
               '## Engagement History\n\n| Date | Phase | Activity | Outcome |\n'
               '|---|---|---|---|\n| | | | |\n')
    directory.mkdir(parents=True, exist_ok=True)
    created = []
    try:
        if not profile_path.exists():
            with profile_path.open('x', encoding='utf-8') as stream:
                stream.write(profile)
            created.append(profile_path)
        with state_path.open('x', encoding='utf-8') as stream:
            json.dump(state, stream, indent=2)
            stream.write('\n')
        created.append(state_path)
    except OSError:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    return {'client_root': str(directory), 'created': [str(path) for path in created],
            'current_phase': 'discovery'}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    plan = sub.add_parser('plan', help='Read-only phase route and prerequisite check')
    plan.add_argument('--project-root', default='.')
    plan.add_argument('--client', required=True)
    plan.add_argument('--phase', choices=PHASES)
    plan.add_argument('--available', default='', help='comma-separated names from the installed skills catalog')
    listing = sub.add_parser('list', help='Read-only list of engagement states')
    listing.add_argument('--project-root', default='.')
    init = sub.add_parser('init', help='Create shared engagement/profile state; requires explicit authorization')
    init.add_argument('--project-root', default='.')
    init.add_argument('--client', required=True)
    init.add_argument('--brief')
    init.add_argument('--authorize-write', action='store_true')
    args = parser.parse_args(argv)
    try:
        if args.command == 'plan':
            result = phase_plan(args.project_root, args.client, args.phase,
                                [part for part in args.available.split(',') if part])
        elif args.command == 'list':
            result = {'engagements': active_engagements(args.project_root)}
        else:
            result = initialize_engagement(args.project_root, args.client, args.brief,
                                           authorized=args.authorize_write)
        print(json.dumps(result, indent=2))
    except (ConsultingError, OSError, ValueError) as exc:
        print(f'consulting: {exc}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
