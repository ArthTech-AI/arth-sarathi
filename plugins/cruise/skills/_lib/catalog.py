#!/usr/bin/env python3
"""Read the actual project-installed Codex skill catalog, without a toolkit checkout."""
import argparse
import hashlib
import json
from pathlib import Path
import re


def read_catalog(project, query=''):
    project = Path(project).resolve()
    state_path = project / '.agents/arth-codex-install.json'
    if (project / '.agents').is_symlink() or state_path.is_symlink():
        raise ValueError('Refusing symlinked installation metadata')
    provider = 'arth'
    if not state_path.exists():
        state_path = project / '.clade/codex-skills.json'
        provider = 'clade'
        if (project / '.clade').is_symlink() or state_path.is_symlink():
            raise ValueError('Refusing symlinked installation metadata')
    if not state_path.exists():
        return {'installed': False, 'skills': [], 'categories': [], 'filter': query}
    if state_path.stat().st_size > 4 * 1024 * 1024:
        raise ValueError('Installation metadata exceeds catalog limit')
    state = json.loads(state_path.read_text())
    if not isinstance(state, dict) or state.get('schema_version') != 1 or not isinstance(state.get('skills'), list) or not isinstance(state.get('files'), dict):
        raise ValueError('Invalid Arth installation metadata')
    if provider == 'clade' and state.get('provider') != 'clade':
        raise ValueError('Invalid Clade catalog provider')
    entries = []
    for skill in state['skills']:
        if not isinstance(skill, dict):
            raise ValueError('Invalid installed skill record')
        name = skill.get('name')
        if not isinstance(name, str) or not re.fullmatch(r'[a-z0-9-]+', name):
            raise ValueError('Invalid installed skill name')
        relative = '.agents/skills/' + name + '/SKILL.md'
        path = project / relative
        current = project
        for part in Path(relative).parts:
            current /= part
            if current.is_symlink():
                raise ValueError('Refusing symlinked installed skill')
        info = {'name': name, 'description': skill.get('description', ''), 'category': skill.get('category', 'other'),
                'status': skill.get('status', 'unknown'), 'verification': skill.get('verification', 'Not recorded')}
        if not path.is_file():
            info['integrity'] = 'missing'
        else:
            if path.stat().st_size > 1024 * 1024:
                raise ValueError('Skill entrypoint exceeds catalog limit')
            data = path.read_bytes()
            expected = state['files'].get(relative, {})
            info['integrity'] = 'ok' if hashlib.sha256(data).hexdigest() == expected.get('sha256') and path.stat().st_mode & 0o777 == expected.get('mode') else 'modified'
            # Read the generated scalar only for intact entrypoints; edited/malformed
            # files retain cached descriptive metadata and are reported as modified.
            if info['integrity'] == 'ok':
                frontmatter = data.decode().split('---', 2)[1]
                match = re.search(r'^description: (.+)$', frontmatter, re.M)
                if match:
                    info['description'] = json.loads(match[1])
        entries.append(info)
    categories = sorted({entry['category'] for entry in entries})
    matched = [entry for entry in entries if query.lower() in ' '.join(str(entry[key]) for key in ('name', 'description', 'category')).lower()]
    return {'installed': True, 'provider': provider, 'skills': sorted(matched, key=lambda x: (x['category'], x['name'])), 'categories': categories, 'filter': query}


def render_catalog(catalog):
    """Render complete matches as copyable Markdown without model-side reconstruction."""
    if not catalog['installed']:
        return 'Arth is not installed in this project. No skills were listed.'
    query = catalog.get('filter', '')
    if not catalog['skills']:
        categories = ', '.join(f'`{category}`' for category in catalog['categories']) or 'none'
        return f'No installed skills match `{query}`. Available categories: {categories}.'
    groups = {}
    for skill in catalog['skills']:
        groups.setdefault(skill['category'], []).append(skill)
    lines = [f'Installed skills matching `{query}`:', '']
    for category, entries in groups.items():
        lines.append(f'### {category}')
        lines.append('')
        for skill in entries:
            description = ' '.join(str(skill['description']).split())
            lines.append(f"- `${skill['name']}` — {description}")
            lines.append(f"  Adapter status: `{skill['status']}` · Entrypoint integrity: `{skill['integrity']}`")
        lines.append('')
    return '\n'.join(lines).rstrip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', nargs='?', default='.')
    parser.add_argument('--filter', default='')
    parser.add_argument('--json', action='store_true', help='Emit the structured catalog as JSON.')
    args = parser.parse_args()
    try:
        catalog = read_catalog(args.project, args.filter)
        print(json.dumps(catalog, indent=2) if args.json else render_catalog(catalog))
    except (ValueError, OSError, IndexError, TypeError) as error:
        parser.exit(1, str(error) + '\n')


if __name__ == '__main__':
    main()
