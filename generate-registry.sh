#!/bin/bash
# generate-registry.sh — Build .claude/registry.json from installed skills/agents.
#
# Scans SKILL.md and agent .md frontmatter, determines visibility from
# portable.manifest, and writes a structured index for intent-based routing.
#
# Usage:
#   ./generate-registry.sh [project-dir]
#   ./generate-registry.sh --manifest path/to/portable.manifest [project-dir]
#
# Called by: sync-agents.sh (SessionStart), install.sh (sync), /calibrate, compiler.sh
# Output:    <project-dir>/.claude/registry.json

set -euo pipefail

# Parse --manifest flag
MANIFEST_OVERRIDE=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --manifest)
            if [[ $# -lt 2 ]]; then
                echo "ERROR: --manifest requires a path argument" >&2
                exit 1
            fi
            MANIFEST_OVERRIDE="$2"
            shift 2
            ;;
        *)
            break
            ;;
    esac
done

PROJECT_DIR="${1:-${CLAUDE_PROJECT_DIR:-$(pwd)}}"
CLAUDE_DIR="$PROJECT_DIR/.claude"
REGISTRY_FILE="$CLAUDE_DIR/registry.json"

# Resolve toolkit source directory
REAL_HOME="$(eval echo ~"$(id -un)" 2>/dev/null || echo "$HOME")"
AGENTS_DIR="$REAL_HOME/.claude-agents"
MANIFEST="${MANIFEST_OVERRIDE:-$AGENTS_DIR/portable.manifest}"

# Require .claude/ directory
if [ ! -d "$CLAUDE_DIR" ]; then
    exit 0
fi

# Require python3 for frontmatter extraction
if ! command -v python3 &>/dev/null; then
    exit 0
fi

# ═══════════════════════════════════════════════════════════════════════════════
# Extract frontmatter from a .md file and output JSON
# ═══════════════════════════════════════════════════════════════════════════════
extract_frontmatter() {
    local file="$1"
    local entry_type="$2"   # "skill" or "agent"
    local source="$3"       # "portable" or "project"
    local visibility="$4"   # "public" or "internal"

    python3 << PYEOF
import re, json, sys

def extract(filepath, entry_type, source, visibility):
    try:
        with open(filepath, 'r') as f:
            content = f.read()
    except Exception:
        return None

    # Extract YAML frontmatter between --- delimiters
    match = re.match(r'^---\s*\n(.*?)\n---', content, re.DOTALL)
    if not match:
        return None

    fm_text = match.group(1)
    fm = {}
    for line in fm_text.split('\n'):
        line = line.strip()
        if ':' in line:
            key, _, val = line.partition(':')
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            fm[key] = val

    name = fm.get('name', '')
    if not name:
        return None

    # Skip non-invocable skills
    if entry_type == 'skill' and fm.get('user-invocable', 'true').lower() == 'false':
        return None

    description = fm.get('description', '')
    # Clean description — remove usage suffix for cleaner display
    desc_clean = re.split(r'\s*Usage:', description)[0].strip()

    # Extract trigger patterns (from frontmatter or auto-generate from name + description)
    trigger = fm.get('trigger', '')
    if not trigger:
        # Auto-generate from name and description keywords
        words = set()
        # Name variants: "wiki-knowledge-base" → "wiki knowledge base", "wiki.knowledge.base", "wiki-knowledge-base"
        words.add(name.replace('-', ' '))
        words.add(name.replace('-', '.'))
        words.add(name)
        # Individual name parts (e.g., "wiki", "knowledge", "base")
        for part in name.split('-'):
            if len(part) >= 3:
                words.add(part)
        # Extract meaningful words from description (4+ chars, skip common words)
        stop = {'this','that','with','from','into','when','what','will','have','been',
                'does','each','then','they','them','your','also','just','used','uses',
                'tool','agent','skill','usage','based','using','more','only','some',
                'like','over','than','most','very','such','make','take','give','come',
                'know','want','need','find','tell','help','keep','work','show','after',
                'before','about','every','other','first','could','would','should','these',
                'those','which','their','there','where','while','between','through'}
        for w in re.findall(r'[a-z]{4,}', description.lower()):
            if w not in stop:
                words.add(w)
        # Extract 2-word phrases from description for better matching
        desc_words = re.findall(r'[a-z]+', description.lower())
        for i in range(len(desc_words) - 1):
            a, b = desc_words[i], desc_words[i+1]
            if len(a) >= 3 and len(b) >= 3 and a not in stop and b not in stop:
                words.add(f'{a}.{b}')  # dot = regex any-char (catches "bug fix", "bug-fix", "bugfix")
        # Escape regex metacharacters in auto-generated patterns (NOT in explicit triggers)
        # Use re.escape for words containing special chars, preserve dots (used as wildcards)
        _meta = set('()[]{}*+?^$')
        def _esc(w):
            if any(c in _meta for c in w):
                return re.escape(w)
            return w
        words = {_esc(w) for w in words}
        trigger = '|'.join(sorted(words)[:12])  # Cap at 12 patterns

    cost = fm.get('cost', '')
    if not cost:
        model = fm.get('model', 'sonnet')
        cost = {'haiku': '1x', 'sonnet': '10x', 'opus': '60x'}.get(model, '10x')

    try:
        priority = max(1, min(100, int(fm.get('priority', '50'))))
    except (ValueError, TypeError):
        priority = 50  # Default if non-integer

    # Reject overly broad trigger patterns (security: prevents routing hijack)
    if trigger:
        safe_parts = []
        for p in trigger.split('|'):
            p = p.strip()
            if p and p not in ('.*', '.+', '(.*)') and len(p) >= 2:
                safe_parts.append(p)
        trigger = '|'.join(safe_parts) if safe_parts else name

    # Extract usage from description if it contains "Usage:"
    usage = ''
    usage_match = re.search(r'Usage:\s*(.+?)(?:\"|$)', description)
    if usage_match:
        usage = usage_match.group(1).strip()
    elif entry_type == 'skill':
        usage = '/' + name

    entry = {
        'name': name,
        'type': entry_type,
        'trigger': trigger,
        'description': desc_clean,
        'usage': usage,
        'cost': cost,
        'priority': priority,
        'source': source,
        'visibility': visibility
    }

    # Extract arguments if present
    args = fm.get('arguments', '')
    if args:
        entry['arguments'] = args

    # Extract replaces_subagent_type for project agents (calibrate-created substitutions)
    replaces = fm.get('replaces_subagent_type', '')
    if replaces and source == 'project' and entry_type == 'agent':
        entry['replaces_subagent_type'] = replaces

    # Extract composition fields for additive integration (calibrate-created items)
    if source == 'project':
        composition = fm.get('composition', '')
        integrates_with = fm.get('integrates_with', '')
        phase = fm.get('phase', '')
        if composition:
            # Validate composition value
            valid_compositions = ('replace', 'augment', 'extend')
            if composition not in valid_compositions:
                print(f"WARNING: {filepath} has invalid composition '{composition}' — must be one of {valid_compositions}", file=sys.stderr)
            else:
                entry['composition'] = composition
        if integrates_with:
            # Validate integrates_with references a known workflow skill
            valid_workflows = ('implement', 'planning', 'qa', 'fix', 'review-pr', 'perf', 'incident', 'autopilot', 'pr', 'sre', 'ci-fix')
            if integrates_with not in valid_workflows:
                print(f"WARNING: {filepath} has unknown integrates_with '{integrates_with}' — known workflows: {valid_workflows}", file=sys.stderr)
            else:
                entry['integrates_with'] = integrates_with
        if phase:
            # Validate phase value
            valid_phases = ('pre-baseline', 'post-baseline', 'post-main')
            if phase not in valid_phases:
                print(f"WARNING: {filepath} has invalid phase '{phase}' — must be one of {valid_phases}", file=sys.stderr)
            else:
                entry['phase'] = phase
        # Validate: replace composition requires replaces_subagent_type
        if composition == 'replace' and not replaces:
            print(f"WARNING: {filepath} has composition 'replace' but no replaces_subagent_type — the replacement won't be wired into workflows", file=sys.stderr)

    return entry

result = extract("$file", "$entry_type", "$source", "$visibility")
if result:
    print(json.dumps(result))
PYEOF
}

# ═══════════════════════════════════════════════════════════════════════════════
# Determine visibility: in portable.manifest → public, else → internal
# ═══════════════════════════════════════════════════════════════════════════════
get_visibility() {
    local path="$1"  # relative path like "skills/fix" or "agents/architect.md"

    if [ ! -f "$MANIFEST" ]; then
        echo "internal"  # No manifest = fail closed (don't leak internal skills)
        return
    fi

    # Use fixed-string grep with trailing space/EOL to avoid both:
    # - substring collisions (skills/pr matching skills/precheck)
    # - regex injection (skills/f.x matching skills/fix via dot wildcard)
    if grep -qF " ${path}" "$MANIFEST" 2>/dev/null && grep -q "^[a-z-]* ${path}$" "$MANIFEST" 2>/dev/null; then
        echo "public"
    else
        echo "internal"
    fi
}

# ═══════════════════════════════════════════════════════════════════════════════
# Scan and collect entries
# ═══════════════════════════════════════════════════════════════════════════════
ENTRIES=()

# --- Skills ---
if [ -d "$CLAUDE_DIR/skills" ]; then
    for skill_entry in "$CLAUDE_DIR/skills/"*; do
        [ ! -e "$skill_entry" ] && continue
        name="$(basename "$skill_entry")"
        name="${name%.md}"

        # Find the SKILL.md file
        skill_file=""
        if [ -d "$skill_entry" ] && [ -f "$skill_entry/SKILL.md" ]; then
            skill_file="$skill_entry/SKILL.md"
        elif [ -f "$skill_entry" ] && [[ "$skill_entry" == *.md ]]; then
            skill_file="$skill_entry"
        fi
        [ -z "$skill_file" ] && continue

        # Determine source and visibility
        if [ -L "$skill_entry" ] || [ -L "${skill_entry%/}" ]; then
            source="portable"
            # Try both with and without .md suffix (manifest may have either form)
            visibility=$(get_visibility "skills/$name")
            if [ "$visibility" = "internal" ]; then
                visibility=$(get_visibility "skills/${name}.md")
            fi
        else
            source="project"
            visibility="internal"
        fi

        entry=$(extract_frontmatter "$skill_file" "skill" "$source" "$visibility")
        if [ -n "$entry" ]; then
            ENTRIES+=("$entry")
        fi
    done
fi

# --- Agents ---
if [ -d "$CLAUDE_DIR/agents" ]; then
    for agent_file in "$CLAUDE_DIR/agents/"*.md; do
        [ ! -f "$agent_file" ] && continue
        name="$(basename "$agent_file" .md)"

        # Determine source and visibility
        if [ -L "$agent_file" ]; then
            source="portable"
            visibility=$(get_visibility "agents/$name.md")
        else
            source="project"
            visibility="internal"
        fi

        entry=$(extract_frontmatter "$agent_file" "agent" "$source" "$visibility")
        if [ -n "$entry" ]; then
            ENTRIES+=("$entry")
        fi
    done
fi

# ═══════════════════════════════════════════════════════════════════════════════
# Deduplicate and write registry.json
# When a skill and agent share the same name, keep the skill (user-invocable
# workflows take priority over sub-agents spawned programmatically).
# Uses Python for JSON manipulation to avoid shell quoting issues.
# ═══════════════════════════════════════════════════════════════════════════════
GENERATED=$(date -u +"%Y-%m-%dT%H:%M:%SZ")

# Write raw entries as JSON lines, then let Python dedup and format
{
    # Bash 3.2 treats an empty array as unset under nounset. Blank lines are
    # ignored by the JSON reader below, preserving a valid empty registry.
    for entry in "${ENTRIES[@]:-}"; do
        echo "$entry"
    done
} | python3 -c "
import json, sys

entries = []
for line in sys.stdin:
    line = line.strip()
    if line:
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            pass

# Dedup: skills take priority over agents with the same name,
# BUT preserve agents with replaces_subagent_type (calibrate-created substitutions)
skill_names = {e['name'] for e in entries if e['type'] == 'skill'}
deduped = [e for e in entries if e['type'] == 'skill' or e['name'] not in skill_names or e.get('replaces_subagent_type')]

registry = {
    'version': 1,
    'generated': '$GENERATED',
    'entries': deduped
}
print(json.dumps(registry, indent=2, ensure_ascii=False))
" > "$REGISTRY_FILE.tmp"

# Validate JSON before replacing
if python3 -c "import json; json.load(open('$REGISTRY_FILE.tmp'))" 2>/dev/null; then
    mv "$REGISTRY_FILE.tmp" "$REGISTRY_FILE"
else
    # Fallback: try jq validation
    if command -v jq &>/dev/null && jq empty "$REGISTRY_FILE.tmp" 2>/dev/null; then
        mv "$REGISTRY_FILE.tmp" "$REGISTRY_FILE"
    else
        rm -f "$REGISTRY_FILE.tmp"
        exit 1
    fi
fi
