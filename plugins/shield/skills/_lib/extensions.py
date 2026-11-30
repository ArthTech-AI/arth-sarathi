#!/usr/bin/env python3
"""Host-neutral extension administration; shares Claude's state and mkdir lock."""
import argparse
import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

PACK = re.compile(r'[a-z0-9][a-z0-9_-]*/[a-z0-9][a-z0-9_-]*\Z')
RULE = re.compile(r'[A-Z]+-[0-9A-Za-z.]+\Z')


def safe(path):
    path = Path(path).absolute()
    for part in [path, *path.parents]:
        if part.is_symlink():
            raise ValueError('Symlink path refused: ' + str(part))
    return path


def active(row):
    return row.get('disabled_at') is None and row.get('enabled', True) is True


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def git(project, *args):
    result = subprocess.run(['git', '-C', str(project), *args], capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else ''


def read_state(path):
    state = json.loads(path.read_text()) if path.exists() else {'version': 1, 'enabled': [], 'waivers': []}
    if not isinstance(state, dict) or state.get('version') != 1:
        raise ValueError('Unsupported extension state schema')
    for key in ('enabled', 'waivers'):
        if not isinstance(state.get(key), list):
            raise ValueError('Malformed extension state: ' + key)
        for row in state[key]:
            if not isinstance(row, dict) or not PACK.fullmatch(str(row.get('pack_id', ''))):
                raise ValueError('Malformed extension pack entry')
            if key == 'waivers' and not RULE.fullmatch(str(row.get('rule_id', ''))):
                raise ValueError('Malformed waiver rule')
    return state


def atomic(path, content):
    safe(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix='.extension-')
    try:
        with os.fdopen(fd, 'w') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def roots(project):
    candidates = [project / 'extensions']
    if os.environ.get('CLAUDE_PLUGIN_ROOT'):
        candidates.append(Path(os.environ['CLAUDE_PLUGIN_ROOT']) / 'extensions')
    candidates += [project / '.claude/extensions-installed', project / '.agents/skills/_lib/extensions']
    return [safe(p) for p in candidates if p.exists()]


def pack(project, name):
    if not PACK.fullmatch(name):
        raise ValueError('Pack ID must be domain/name using lowercase letters, numbers, hyphens or underscores')
    for root in roots(project):
        folder = safe(root / name)
        metadata = safe(folder / (name.split('/')[1] + '.opt-in.md'))
        if not metadata.exists():
            continue
        text = metadata.read_text()
        if not text.startswith('---\n') or '\n---' not in text[4:]:
            raise ValueError('Missing pack frontmatter: ' + name)
        fields = dict(re.findall(r'^([a-z_]+):\s*([^\n]+)$', text.split('---', 2)[1], re.M))
        fields = {k: v.strip().strip('"\'') for k, v in fields.items()}
        if fields.get('pack_id') != name or not all(fields.get(k) for k in ('version', 'source', 'restrictiveness')):
            raise ValueError('Invalid pack metadata: ' + name)
        if not re.fullmatch(r'[1-5]', fields['restrictiveness']):
            raise ValueError('Restrictiveness must be 1 through 5')
        rules_path = safe(folder / (name.split('/')[1] + '.md'))
        rules_text = rules_path.read_text()
        rules = re.findall(r'^## Rule ([A-Z]+-[0-9A-Za-z.]+):', rules_text, re.M)
        if not rules or len(set(rules)) != len(rules):
            raise ValueError('Missing or duplicate rule headers: ' + name)
        return dict(pack_id=name, version=fields['version'], source=fields['source'],
                    restrictiveness=int(fields['restrictiveness']), rules=rules, rules_path=str(rules_path))
    raise ValueError('Pack not installed: ' + name)


def run(project, action, target=None, reason=None):
    project = Path(project).resolve()
    state_dir = safe(project / '.claude/extensions')
    path = safe(state_dir / '.enabled.json')
    if action in ('list', 'status'):
        state = read_state(path)
        enabled = {r['pack_id']: r for r in state['enabled'] if active(r)}
        if action == 'list':
            names = set()
            for root in roots(project):
                names.update(str(p.parent.relative_to(root)) for p in root.glob('*/*/*.opt-in.md'))
            rows = []
            for name in sorted(names):
                try:
                    item = pack(project, name)
                    item['enabled'] = name in enabled
                    item['enabled_at'] = enabled.get(name, {}).get('enabled_at')
                except (ValueError, OSError) as error:
                    item = {'pack_id': name, 'error': str(error)}
                rows.append(item)
            return {'packs': rows, 'active_waivers': sum(r['pack_id'] in enabled for r in state['waivers'])}
        commit = git(project, 'log', '-1', '--format=%ct', 'HEAD')
        rows = []
        for name, row in sorted(enabled.items()):
            report = safe(state_dir / name.replace('/', '-') / 'evidence-report.md')
            log = safe(report.parent / 'conflict-log.md')
            mtime = report.stat().st_mtime if report.exists() else None
            rows.append(dict(row, evidence_mtime=mtime, evidence_stale=mtime is None or bool(commit and mtime < int(commit)),
                             waivers=sum(r['pack_id'] == name for r in state['waivers']),
                             conflict_entries=len(log.read_text().splitlines()) if log.exists() else 0))
        return {'enabled': rows, 'freshness_comparison': 'HEAD' if commit else 'unavailable: no git commit'}
    rule = None
    if action == 'waive':
        target, sep, rule = (target or '').rpartition('/')
        if not sep or not RULE.fullmatch(rule):
            raise ValueError('Waiver must specify domain/name/EXACT-RULE-ID')
    if not target or not PACK.fullmatch(target):
        raise ValueError('Invalid pack ID')
    if action in ('disable', 'waive') and (not reason or not reason.strip()):
        raise ValueError('A nonempty written reason is required')
    state_dir.mkdir(parents=True, exist_ok=True)
    lock = safe(state_dir / '.lock')
    for attempt in range(50):
        try:
            lock.mkdir()
            break
        except FileExistsError:
            if attempt == 49:
                raise ValueError('Extension state is locked; no changes made')
            time.sleep(.1)
    changes = []
    try:
        state = read_state(path)
        live = [r for r in state['enabled'] if active(r) and r['pack_id'] == target]
        if action == 'enable' and live or action == 'disable' and not live:
            return {'changed': False, 'pack_id': target, 'action': action}
        stamp = now()
        email = git(project, 'config', 'user.email') or 'unknown@local'
        if action == 'enable':
            item = pack(project, target)
            row = dict(pack_id=target, version=item['version'], enabled_at=stamp, enabled_by_email=email, source='manual')
            if any(r['pack_id'] == target for r in state['enabled']):
                row['re_enabled_at'] = stamp
            for other in state['enabled']:
                if not active(other):
                    continue
                rival = pack(project, other['pack_id'])
                winner, loser = sorted([item, rival], key=lambda p: (-p['restrictiveness'], p['pack_id']))
                for rule_id in sorted(set(item['rules']) & set(rival['rules'])):
                    log = safe(state_dir / target.replace('/', '-') / 'conflict-log.md')
                    previous = next((value for dest, value in reversed(changes) if dest == log), log.read_text() if log.exists() else '')
                    changes.append((log, previous + f"{stamp} CONFLICT {rule_id} winner={winner['pack_id']} (restrict={winner['restrictiveness']}) loser={loser['pack_id']} (restrict={loser['restrictiveness']})\n"))
            state['enabled'].append(row)
        elif action == 'waive':
            if not live:
                raise ValueError('Pack must be enabled before waiving a rule')
            if rule not in pack(project, target)['rules']:
                raise ValueError('Exact rule not found in pack')
            if any(r['pack_id'] == target and r['rule_id'] == rule for r in state['waivers']):
                return {'changed': False, 'pack_id': target, 'action': action}
            state['waivers'].append(dict(pack_id=target, rule_id=rule, reason=reason, waived_at=stamp, waived_by_email=email))
        else:
            for row in live:
                row.update(disabled_at=stamp, disabled_reason=reason, enabled=False)
            report = safe(state_dir / target.replace('/', '-') / 'evidence-report.md')
            if report.exists():
                archive = safe(report.parent / 'archive' / stamp.replace(':', '-') / 'evidence-report.md')
                changes.append((archive, report.read_text()))
        # Stage ancillary writes first; roll back if any write/state commit fails.
        originals = {}
        try:
            for dest, content in changes:
                if dest not in originals:
                    originals[dest] = dest.read_text() if dest.exists() else None
                atomic(dest, content)
            atomic(path, json.dumps(state, indent=2) + '\n')
        except Exception:
            for dest, content in originals.items():
                if content is None:
                    dest.unlink(missing_ok=True)
                else:
                    atomic(dest, content)
            raise
        if action == 'disable' and report.exists():
            report.unlink()
        return {'changed': True, 'pack_id': target, 'action': action}
    finally:
        lock.rmdir()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', default=os.getcwd())
    parser.add_argument('action', choices=['list', 'status', 'enable', 'disable', 'waive'])
    parser.add_argument('target', nargs='?')
    parser.add_argument('--reason')
    args = parser.parse_args()
    try:
        print(json.dumps(run(Path(args.project), args.action, args.target, args.reason), indent=2))
    except (ValueError, OSError) as error:
        parser.exit(1, 'extensions: ' + str(error) + '\n')


if __name__ == '__main__':
    main()
