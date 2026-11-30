#!/bin/bash
# generate-site.sh — Auto-generate site/index.html from source data.
#
# Reads portable.manifest + SKILL.md/agent .md frontmatter + bundles/*.json +
# hook-defs.json → injects live JS data arrays into the HTML template.
# Only includes public (manifest-listed) items.
#
# Usage:
#   ./generate-site.sh                    # Generate site/index.html
#   ./generate-site.sh --check            # Validate without writing
#
# Called by: compiler.sh, compile-marketplace.yml, release-plugin.yml
# Output:    site/index.html

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MANIFEST="$SCRIPT_DIR/portable.manifest"
BUNDLES_DIR="$SCRIPT_DIR/bundles"
HOOK_DEFS="$SCRIPT_DIR/hook-defs.json"
TEMPLATE="$SCRIPT_DIR/site/template.html"
OUTPUT="$SCRIPT_DIR/site/index.html"
VERSION_FILE="$SCRIPT_DIR/VERSION"
CHECK_ONLY=0
HANDLE="arthai-plugins"          # GitHub repo — only for `marketplace add <org>/<repo>`
MARKET_NAME="arthai"             # marketplace.json `name` — for install/remove/update/select (same in BOTH repos)

while [[ $# -gt 0 ]]; do
    case "$1" in
        --check) CHECK_ONLY=1; shift ;;
        --output) OUTPUT="$2"; shift 2 ;;
        --handle) HANDLE="$2"; shift 2 ;;
        --market-name) MARKET_NAME="$2"; shift 2 ;;
        *) echo "Unknown option: $1" >&2; exit 1 ;;
    esac
done

# ── Validate prerequisites ───────────────────────────────────────────────────

for req in python3 jq; do
    if ! command -v "$req" &>/dev/null; then
        echo "ERROR: $req is required" >&2
        exit 1
    fi
done

for f in "$MANIFEST" "$HOOK_DEFS" "$TEMPLATE"; do
    if [ ! -f "$f" ]; then
        echo "ERROR: Required file not found: $f" >&2
        exit 1
    fi
done

if [ ! -d "$BUNDLES_DIR" ]; then
    echo "ERROR: bundles/ directory not found" >&2
    exit 1
fi

VERSION="1.0.0"
if [ -f "$VERSION_FILE" ]; then
    VERSION="$(cat "$VERSION_FILE" | tr -d '[:space:]')"
fi

# ── Extract all data and generate site ───────────────────────────────────────

export SCRIPT_DIR MANIFEST BUNDLES_DIR HOOK_DEFS TEMPLATE OUTPUT VERSION CHECK_ONLY HANDLE MARKET_NAME

python3 << 'PYEOF'
import json, re, os, sys
from pathlib import Path

SCRIPT_DIR = os.environ.get("SCRIPT_DIR", ".")
MANIFEST = os.environ.get("MANIFEST", f"{SCRIPT_DIR}/portable.manifest")
BUNDLES_DIR = os.environ.get("BUNDLES_DIR", f"{SCRIPT_DIR}/bundles")
HOOK_DEFS = os.environ.get("HOOK_DEFS", f"{SCRIPT_DIR}/hook-defs.json")
TEMPLATE = os.environ.get("TEMPLATE", f"{SCRIPT_DIR}/site/template.html")
OUTPUT = os.environ.get("OUTPUT", f"{SCRIPT_DIR}/site/index.html")
VERSION = os.environ.get("VERSION", "1.0.0")
CHECK_ONLY = os.environ.get("CHECK_ONLY", "0") == "1"
HANDLE = os.environ.get("HANDLE", "arthai-plugins")
MARKET_NAME = os.environ.get("MARKET_NAME", "arthai")

# ═══════════════════════════════════════════════════════════════════════════════
# Parse portable.manifest → sets of public paths by type
# ═══════════════════════════════════════════════════════════════════════════════

manifest_agents = []  # "agents/architect.md"
manifest_skills = []  # "skills/planning" or "skills/explore.md"
manifest_hooks = []   # "hooks/triage-router.sh"

with open(MANIFEST) as f:
    for line in f:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        entry_type, path = parts
        if entry_type == "agent":
            manifest_agents.append(path)
        elif entry_type in ("skill", "skill-dir"):
            manifest_skills.append(path)
        elif entry_type == "hook":
            manifest_hooks.append(path)
        # Skip railway-skill-dir, cowork-skill-dir (not customer-facing in main bundles)

# ═══════════════════════════════════════════════════════════════════════════════
# Extract frontmatter from .md files
# ═══════════════════════════════════════════════════════════════════════════════

def extract_frontmatter(filepath):
    """Extract YAML frontmatter dict from a .md file."""
    try:
        with open(filepath) as f:
            content = f.read()
    except Exception:
        return {}
    match = re.match(r'^---\s*\n(.*?)\n---', content, re.DOTALL)
    if not match:
        return {}
    fm = {}
    lines = match.group(1).split('\n')
    i = 0
    while i < len(lines):
        line = lines[i]
        # top-level keys only — nested/indented keys (e.g. extension_points
        # entries with their own description:) must not clobber real fields
        if line[:1] not in (' ', '\t', '-', '#') and ':' in line:
            key, _, val = line.partition(':')
            key, val = key.strip(), val.strip()
            if val in ('|', '>', '|-', '>-'):
                block = []
                i += 1
                while i < len(lines) and (lines[i][:1] in (' ', '\t') or not lines[i].strip()):
                    block.append(lines[i].strip())
                    i += 1
                fm[key] = ' '.join(b for b in block if b)
                continue
            fm[key] = val.strip('"').strip("'")
        i += 1
    return fm

# ═══════════════════════════════════════════════════════════════════════════════
# Build skills data
# ═══════════════════════════════════════════════════════════════════════════════

# Category mapping based on skill purpose
SKILL_CATEGORIES = {
    # Development
    "planning": "Development", "implement": "Development", "pr": "Development",
    "precheck": "Development", "review-pr": "Development", "perf": "Development",
    # Quality
    "fix": "Quality", "ci-fix": "Quality", "qa": "Quality",
    "qa-incident": "Quality", "qa-learn": "Quality",
    # Operations
    "sre": "Operations", "incident": "Operations", "restart": "Operations",
    "arth": "Operations", "custom-domain": "Operations",
    # Consulting
    "consulting": "Consulting", "client-discovery": "Consulting",
    "engagement-tracker": "Consulting", "opportunity-map": "Consulting",
    "pitch-generator": "Consulting", "roi-calculator": "Consulting",
    "solution-architect": "Consulting", "deliverable-builder": "Consulting",
    "market-research": "Consulting", "share": "Consulting",
    "templates": "Consulting",
    # Research
    "wiki-knowledge-base": "Research", "scan": "Research", "calibrate": "Research",
    "explore": "Research",
    # Setup
    "brainstorm": "Setup",
    "onboard": "Setup", "setup": "Setup", "welcome": "Setup", "arth-help": "Setup", "sync": "Setup",
    "wizard": "Setup", "discord-ops": "Setup", "issue": "Setup",
    "skills": "Setup", "routing": "Setup",
    # Development (cont.)
    "autopilot": "Development", "goal": "Development", "ship": "Development",
    "implementation-plan": "Development", "docs": "Development",
    # Quality (cont.)
    "tech-debt": "Quality", "revert-check": "Quality", "eval": "Quality",
    "extensions-enable": "Quality", "extensions-disable": "Quality",
    "extensions-list": "Quality", "extensions-status": "Quality",
    "extensions-waive": "Quality",
    # Operations (cont.)
    "deploy": "Operations", "deploy-ios": "Operations", "otel-setup": "Operations",
    "cloud-setup": "Operations", "memory-setup": "Operations", "arth-setup": "Operations",
    "marker": "Operations", "schedule-routine": "Operations",
    "router": "Operations", "router-setup": "Operations",
    # Research (cont.)
    "kb-architecture-diagram": "Research",
    # Consulting (cont.)
    "magazine-generator": "Consulting",
}

skills = []
for skill_path in sorted(manifest_skills):
    name = os.path.basename(skill_path).replace('.md', '')

    # Find the SKILL.md or .md file
    full_path = os.path.join(SCRIPT_DIR, skill_path)
    if os.path.isdir(full_path):
        skill_file = os.path.join(full_path, "SKILL.md")
    elif os.path.isfile(full_path):
        skill_file = full_path
    else:
        continue

    if not os.path.isfile(skill_file):
        continue

    fm = extract_frontmatter(skill_file)
    if not fm.get("name"):
        continue

    # Skip non-user-invocable
    if fm.get("user-invocable", "true").lower() == "false":
        continue

    desc = fm.get("description", "")
    # Clean description — remove "Usage: ..." suffix
    desc_clean = re.split(r'\s*Usage:', desc)[0].strip()

    # Extract usage from description or arguments
    usage = ""
    usage_match = re.search(r'Usage:\s*(.+?)(?:"|$)', desc)
    if usage_match:
        usage = usage_match.group(1).strip()
    elif fm.get("arguments"):
        usage = f"/{name} {fm['arguments']}"
    else:
        usage = f"/{name}"

    cat = SKILL_CATEGORIES.get(name)
    if cat is None:
        cat = "Setup"
        print(f"WARN: skill '{name}' has no entry in SKILL_CATEGORIES — defaulting to 'Setup'. "
              f"Add it to generate-site.sh SKILL_CATEGORIES.", file=sys.stderr)

    skills.append({
        "name": name,
        "desc": desc_clean,
        "usage": usage,
        "cat": cat,
    })

# ═══════════════════════════════════════════════════════════════════════════════
# Build agents data
# ═══════════════════════════════════════════════════════════════════════════════

agents = []
for agent_path in sorted(manifest_agents):
    full_path = os.path.join(SCRIPT_DIR, agent_path)
    if not os.path.isfile(full_path):
        continue

    fm = extract_frontmatter(full_path)
    if not fm.get("name"):
        continue

    name = fm["name"]
    desc = fm.get("description", "")
    desc_clean = re.split(r'\s*Usage:', desc)[0].strip()
    desc_clean = re.sub(r'<example>.*?</example>', '', desc_clean, flags=re.S)
    desc_clean = re.sub(r'\s*Examples?:\s*$', '', desc_clean.strip())
    desc_clean = ' '.join(re.split(r'(?<=[.!?])\s+', desc_clean)[:2]).strip()
    model = fm.get("model", "sonnet")

    agents.append({
        "name": name,
        "model": model,
        "desc": desc_clean,
    })

# ═══════════════════════════════════════════════════════════════════════════════
# Build bundles data
# ═══════════════════════════════════════════════════════════════════════════════

BUNDLE_COLORS = {
    "forge": "b-blue", "scalpel": "b-blue", "prism": "b-blue",
    "spark": "b-green", "atlas": "b-green",
    "sentinel": "b-orange",
    "shield": "b-yellow",
    "canvas": "b-purple", "compass": "b-purple", "counsel": "b-purple",
    "cruise": "b-red", "prime": "b-red",
}

bundles = []
for bundle_file in sorted(Path(BUNDLES_DIR).glob("*.json")):
    try:
        with open(bundle_file) as f:
            bdata = json.load(f)
    except Exception:
        continue

    name = bdata.get("name", bundle_file.stem)
    desc = bdata.get("description", "")
    include_all = bdata.get("include_all", False)
    deps = bdata.get("dependencies", [])

    if include_all:
        agent_count = len(manifest_agents)
        skill_count = len(manifest_skills)
        hook_count = len(manifest_hooks)
        includes = "Every agent, skill, and hook in the toolkit. The complete package."
    else:
        b_agents = bdata.get("agents", [])
        b_skills = bdata.get("skills", [])
        b_hooks = bdata.get("hooks", [])
        agent_count = len(b_agents)
        skill_count = len(b_skills)
        hook_count = len(b_hooks)

        # Build includes text
        parts = []
        if b_skills:
            skill_names = [os.path.basename(s).replace('.md', '') for s in b_skills]
            parts.append(", ".join(skill_names))
        if b_agents:
            agent_names = [os.path.basename(a).replace('.md', '') for a in b_agents]
            parts.append(" + ".join(agent_names))
        if b_hooks:
            parts.append(" + ".join(b_hooks))
        includes = " + ".join(parts) if parts else desc

    if deps:
        dep_note = f" (requires {'+'.join(deps)})"
    else:
        dep_note = ""

    counts = f"{agent_count} agents, {skill_count} skills, {hook_count} hooks"
    install = f"/plugin install {name}@{MARKET_NAME}"

    bundles.append({
        "name": name,
        "color": BUNDLE_COLORS.get(name, "b-blue"),
        "desc": desc.split(" — ")[0] if " — " in desc else desc,
        "counts": counts,
        "install": install,
        "includes": includes,
    })

# ═══════════════════════════════════════════════════════════════════════════════
# Build hooks data (grouped by event)
# ═══════════════════════════════════════════════════════════════════════════════

with open(HOOK_DEFS) as f:
    hook_defs = json.load(f)

# Map hook script filenames back to their manifest entry for visibility check
manifest_hook_scripts = set()
for h in manifest_hooks:
    manifest_hook_scripts.add(os.path.basename(h))

# Hook descriptions — extracted from hook script comments or hardcoded
HOOK_DESCRIPTIONS = {
    "sync-agents": "Syncs agent definitions from the toolkit source",
    "session-bootstrap": "Gathers git state, Docker status, open PRs, and arth-memory health for the status line",
    "project-setup": "Ensures .claude/ directories and project config exist",
    "ensure-client-dir": "Creates client engagement directories for consulting workflows",
    "triage-router": "Routes every message through the SPEED scoring system to decide toolkit vs direct",
    "decisions-route-outcome": "Labels the triage router's Arth Decisions route decision with the skill that actually started — the precision back-fill for `decisions.sh stats route`",
    "pre-bash-guard": "Blocks destructive commands (rm -rf /, drop database, force push to main)",
    "pre-edit-guard": "Protects critical files from accidental modification (migrations, locks, CI config)",
    "constraint-gate": "Checks edits against arth-memory constraints before they land — advisory warnings, fail-open when memory is off",
    "pre-task-context": "Injects relevant project context before tool execution",
    "pre-server-port-guard": "Prevents port conflicts when starting dev servers",
    "post-test-summary": "Summarizes test results after test commands complete; with Arth Decisions on, adds one TEST TRIAGE line (flaky vs real) on failures",
    "post-edit-lint": "Auto-lints files after edits to catch style issues immediately",
    "post-deploy-health": "Checks deployment health endpoints after deploy commands",
    "post-diff-test-compare": "Compares test results before and after changes to catch regressions",
    "post-git-state": "Tracks git state changes after git operations",
    "post-merge-cleanup": "Cleans up branches and worktrees after merges",
    "post-server-crash-watch": "Detects server crashes after start commands and suggests fixes",
    "post-config-change-restart-reminder": "Reminds to restart servers when config files change",
    "check-deliverable": "Validates consulting deliverables against quality standards",
    "escalation-guard": "Prevents agents from taking actions above their authority level",
    "session-end": "Cleans up temporary files and running background processes",
    "session-summary": "Writes session summary with key decisions and next steps",
    "otel-telemetry": "OpenTelemetry tracing for full observability",
    "autopilot-auto-continue": "Keeps /autopilot working through the issue queue without manual prompts",
    "goal-auto-continue": "Keeps /goal driving toward its objective between steps",
    "intent-classifier": "Suggests a matching skill when your message looks like one",
    "kb-diagram-refresh": "Refreshes the knowledge-base architecture diagram when the KB changes",
    "post-html-render": "Mirrors skill outputs into a browsable HTML project wiki",
    "pre-pr-docs-check": "Blocks PRs that add skills/agents/hooks without documentation",
    "spec-drift-check": "Warns when an implementation drifts from its locked spec",
}

# Group hooks by event
event_hooks = {}  # event -> [{name, desc}]
seen_hooks = set()

for hook_name, hook_def in hook_defs.items():
    # Check if this hook's script is in the manifest (public)
    script = hook_def.get("script", "")
    if script not in manifest_hook_scripts:
        continue

    desc = HOOK_DESCRIPTIONS.get(hook_name, hook_name)
    entries = hook_def.get("entries", [])

    for entry in entries:
        event = entry.get("event", "Unknown")

        # Special handling for otel — group under "All Events" if it has many events
        if hook_name == "otel-telemetry":
            event_count = len(entries)
            if event_count > 5:
                key = "All Events"
                if (hook_name, key) not in seen_hooks:
                    event_hooks.setdefault(key, [])
                    event_hooks[key].append({
                        "name": hook_name,
                        "desc": f"{desc} \u2014 {event_count} event types",
                    })
                    seen_hooks.add((hook_name, key))
                break

        dedup_key = (hook_name, event)
        if dedup_key in seen_hooks:
            continue
        seen_hooks.add(dedup_key)

        event_hooks.setdefault(event, [])
        event_hooks[event].append({"name": hook_name, "desc": desc})

# Order events logically
EVENT_ORDER = [
    "SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse",
    "SessionEnd", "All Events",
]
hook_groups = []
for event in EVENT_ORDER:
    if event in event_hooks:
        hook_groups.append({"event": event, "hooks": event_hooks[event]})
# Add any remaining events
for event in sorted(event_hooks.keys()):
    if event not in EVENT_ORDER:
        hook_groups.append({"event": event, "hooks": event_hooks[event]})

# ═══════════════════════════════════════════════════════════════════════════════
# Render customer-docs/docs/*.md → SPA doc sections
# ═══════════════════════════════════════════════════════════════════════════════
# Every page listed here is rendered to HTML at generation time and appears in
# the site sidebar under "Docs". New skills/agents/hooks auto-appear in the
# reference sections from the manifest; new doc pages auto-appear by adding a
# (filename, title) row here.

import base64, html as html_mod

DOCS_DIR = os.path.join(SCRIPT_DIR, "customer-docs", "docs")
ASSETS_DIR = os.path.join(DOCS_DIR, "assets")

DOCS_PAGES = [
    ("what-is-arthai", "What is arthai?"),
    ("getting-started", "Getting Started"),
    ("uninstall", "Uninstall"),
    ("arth-intelligence", "Arth Intelligence"),
    ("decisions", "Decisions (Arth Decisions)"),
    ("deployment-modes", "Deployment Modes"),
    ("single-user-guide", "Single-User Guide"),
    ("team-setup-guide", "Team Setup Guide"),
    ("prerequisites", "Prerequisites"),
    ("configuration", "Configuration"),
    ("qa-guide", "QA Guide"),
    ("monitors", "Monitors"),
    ("workflow-comparison", "Workflow Comparison"),
    ("bypass-permissions", "Bypass Permissions"),
    ("faq", "FAQ"),
]
DOC_NAMES = {n for n, _ in DOCS_PAGES}
CROSS_NAV = {"skills-reference": "skills", "agents-reference": "agents",
             "hooks-reference": "hooks", "plugin-catalog": "bundles"}

# Sub-directory doc groups — auto-discovered. Drop a page in any of these dirs
# (skills/ has a _TEMPLATE.md) and it renders on the site automatically.
DOC_GROUPS = [
    ("skills", "Skill Guides", "skill"),
    ("tutorials", "Tutorials", "tut"),
    ("guides", "Guides", "guide"),
    ("concepts", "Concepts", "concept"),
]
group_pages = {}   # dirname -> [stem, ...]
for dirname, _, _ in DOC_GROUPS:
    d = os.path.join(DOCS_DIR, dirname)
    names = []
    if os.path.isdir(d):
        for p in sorted(Path(d).glob("*.md")):
            if p.stem.startswith("_"):
                continue
            names.append(p.stem)
    group_pages[dirname] = names
SKILL_PAGE_NAMES = set(group_pages["skills"])
GROUP_NAME_SETS = {dirname: set(v) for dirname, v in group_pages.items()}
GROUP_PREFIX = {dirname: pfx for dirname, _, pfx in DOC_GROUPS}

MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".webp": "image/webp", ".gif": "image/gif", ".svg": "image/svg+xml"}

def gh_slug(text):
    # GitHub slugging: lowercase, drop punctuation, each space -> '-', NO collapsing
    text = re.sub(r'[`*_]', '', text).strip().lower()
    text = re.sub(r'[^a-z0-9 -]', '', text)
    return text.replace(' ', '-')

def embed_image(alt, rel):
    path = os.path.join(DOCS_DIR, rel)
    ext = os.path.splitext(rel)[1].lower()
    if os.path.isfile(path) and ext in MIME:
        with open(path, "rb") as fimg:
            b64 = base64.b64encode(fimg.read()).decode()
        return f'<img src="data:{MIME[ext]};base64,{b64}" alt="{html_mod.escape(alt)}" loading="lazy">'
    return f'<em>{html_mod.escape(alt)}</em>'

def inline_md(text, docname):
    # protect inline code spans before escaping/formatting
    codes = []
    def stash(m):
        codes.append(m.group(1))
        return f"\x00{len(codes)-1}\x00"
    text = re.sub(r'`([^`]+)`', stash, text)
    text = html_mod.escape(text, quote=False)
    # images: ![alt](assets/x.png)
    text = re.sub(r'!\[([^\]]*)\]\((assets/[^)]+)\)',
                  lambda m: embed_image(m.group(1), m.group(2)), text)
    # links
    def link(m):
        label, url = m.group(1), m.group(2)
        if url.startswith(("http://", "https://")):
            return f'<a href="{url}" target="_blank" rel="noopener">{label}</a>'
        if url.startswith("#"):
            return f'<a href="#" data-anchor="{docname}--{url[1:]}">{label}</a>'
        m2 = re.match(r'(?:\.\./)?(?:(skills|tutorials|guides|concepts)/)?([\w-]+)\.md(#[\w-]+)?$', url)
        if m2:
            gdir, name = m2.group(1), m2.group(2)
            if gdir and name in GROUP_NAME_SETS.get(gdir, set()):
                pfx = GROUP_PREFIX[gdir]
                return f'<a href="#doc-{pfx}-{name}" data-nav="doc-{pfx}-{name}">{label}</a>'
            if name in SKILL_PAGE_NAMES:
                return f'<a href="#doc-skill-{name}" data-nav="doc-skill-{name}">{label}</a>'
            for gdir2, _, pfx in DOC_GROUPS:
                if name in GROUP_NAME_SETS.get(gdir2, set()):
                    return f'<a href="#doc-{pfx}-{name}" data-nav="doc-{pfx}-{name}">{label}</a>'
            if name in DOC_NAMES:
                return f'<a href="#doc-{name}" data-nav="doc-{name}">{label}</a>'
            if name in CROSS_NAV:
                return f'<a href="#{CROSS_NAV[name]}" data-nav="{CROSS_NAV[name]}">{label}</a>'
            if name == "README":
                return f'<a href="#getting-started" data-nav="getting-started">{label}</a>'
        return label  # unknown target: render as plain text
    text = re.sub(r'\[([^\]]+)\]\(([^)\s]+)\)', link, text)
    text = re.sub(r'\*\*([^*]+)\*\*', r'<strong>\1</strong>', text)
    text = re.sub(r'(?<![\w*])\*([^*\n]+)\*(?![\w*])', r'<em>\1</em>', text)
    text = re.sub(r'(?<![\w])_([^_\n]+)_(?![\w])', r'<em>\1</em>', text)
    def unstash(m):
        return f'<code>{html_mod.escape(codes[int(m.group(1))])}</code>'
    return re.sub(r'\x00(\d+)\x00', unstash, text)

def md_to_html(md, docname):
    lines = md.split('\n')
    out, i, n = [], 0, len(lines)
    para = []

    def flush_para():
        if para:
            out.append(f'<p>{inline_md(" ".join(para), docname)}</p>')
            para.clear()

    while i < n:
        line = lines[i]
        stripped = line.strip()
        fence = re.match(r'^(\s*)```(\w*)\s*$', line)
        if fence:
            flush_para()
            lang, buf = fence.group(2), []
            i += 1
            while i < n and not re.match(r'^\s*```\s*$', lines[i]):
                buf.append(lines[i]); i += 1
            i += 1
            code = html_mod.escape('\n'.join(buf))
            if lang == "mermaid":
                out.append(f'<div class="mermaid">{code}</div>')
            else:
                out.append(f'<pre><code>{code}</code><button class="copy-btn" aria-label="Copy">Copy</button></pre>')
            continue
        if not stripped:
            flush_para(); i += 1; continue
        m = re.match(r'^(#{1,4})\s+(.*)$', stripped)
        if m:
            flush_para()
            lvl = len(m.group(1))
            hid = f"{docname}--{gh_slug(m.group(2))}"
            out.append(f'<h{lvl} id="{hid}">{inline_md(m.group(2), docname)}</h{lvl}>')
            i += 1; continue
        if re.match(r'^---+\s*$', stripped):
            flush_para(); out.append('<hr>'); i += 1; continue
        if stripped.startswith('>'):
            flush_para()
            buf = []
            while i < n and lines[i].strip().startswith('>'):
                buf.append(re.sub(r'^\s*>\s?', '', lines[i])); i += 1
            inner = md_to_html('\n'.join(buf), docname)
            out.append(f'<blockquote>{inner}</blockquote>')
            continue
        if stripped.startswith('|') and i + 1 < n and re.match(r'^\s*\|[\s:|-]+\|\s*$', lines[i+1]):
            flush_para()
            headers = [c.strip() for c in stripped.strip('|').split('|')]
            rows = []
            i += 2
            while i < n and lines[i].strip().startswith('|'):
                # split on unescaped pipes only
                cells = [c.strip().replace('\\|', '|') for c in re.split(r'(?<!\\)\|', lines[i].strip().strip('|'))]
                rows.append(cells); i += 1
            t = '<table><thead><tr>' + ''.join(f'<th>{inline_md(h, docname)}</th>' for h in headers) + '</tr></thead><tbody>'
            for r in rows:
                t += '<tr>' + ''.join(f'<td>{inline_md(c, docname)}</td>' for c in r) + '</tr>'
            out.append(t + '</tbody></table>')
            continue
        lm = re.match(r'^(\s*)([-*]|\d+\.)\s+(.*)$', line)
        if lm:
            flush_para()
            ordered = lm.group(2) not in ('-', '*')
            tag = 'ol' if ordered else 'ul'
            items = []
            while i < n:
                lm = re.match(r'^(\s*)([-*]|\d+\.)\s+(.*)$', lines[i])
                if lm and (lm.group(2) not in ('-', '*')) == ordered:
                    items.append([lm.group(3)]); i += 1
                    # absorb indented continuation lines (incl. fenced code) into the item
                    while i < n:
                        nxt = lines[i]
                        if re.match(r'^\s*```', nxt):
                            buf = [nxt]; i += 1
                            while i < n and not re.match(r'^\s*```\s*$', lines[i]):
                                buf.append(lines[i]); i += 1
                            if i < n: buf.append(lines[i]); i += 1
                            inner = '\n'.join(re.sub(r'^\s{2,3}', '', b) for b in buf)
                            items[-1].append('\x01' + inner)
                            continue
                        if nxt.strip() and re.match(r'^\s{2,}', nxt) and not re.match(r'^(\s*)([-*]|\d+\.)\s+', nxt):
                            items[-1].append(nxt.strip()); i += 1; continue
                        break
                else:
                    break
            lis = ''
            for it in items:
                parts, codeblocks = [], []
                for chunk in it:
                    if chunk.startswith('\x01'):
                        codeblocks.append(md_to_html(chunk[1:], docname))
                    else:
                        parts.append(chunk)
                body = inline_md(' '.join(parts), docname) + ''.join(codeblocks)
                lis += f'<li>{body}</li>'
            out.append(f'<{tag}>{lis}</{tag}>')
            continue
        para.append(stripped)
        i += 1
    flush_para()
    return ''.join(out)

def strip_page_frontmatter(md_src):
    m = re.match(r'^---\s*\n.*?\n---\s*\n', md_src, re.DOTALL)
    return md_src[m.end():] if m else md_src

# ═══════════════════════════════════════════════════════════════════════════════
# Global search index — {type, section, anchor, title, snippet} entries +
# a build-time inverted token index. Populated below as skills/agents/bundles/
# hooks/docs are processed. Embedded via /*__SEARCH_INDEX__*/.
# ═══════════════════════════════════════════════════════════════════════════════

STOPWORDS = {
    "a", "an", "the", "and", "or", "but", "of", "to", "in", "on", "for", "is",
    "are", "with", "this", "that", "it", "as", "by", "be", "at", "from",
    "your", "you", "can", "will", "if", "not", "into", "then", "than", "so",
}

def tokenize(text):
    text = (text or "").lower()
    text = re.sub(r'[^a-z0-9\s]', ' ', text)
    return [t for t in text.split() if t and t not in STOPWORDS and len(t) > 1]

search_entries = []    # [{t, s, a, n, d}] — d is a display-truncated snippet
entry_index_text = []  # full (untruncated) body text per entry, aligned by index —
                        # used only to build the inverted index, never emitted to JSON
page_meta = {}          # section_id (no "sec-" prefix) -> {title, breadcrumb, prev, next}

# Short keys (t/s/a/n/d) keep the embedded index compact — see client-side
# SEARCH.entries reader in template.html, which expects these exact names.
def add_search_entry(etype, section, anchor, title, snippet):
    full = (snippet or "").strip()
    search_entries.append({
        "t": etype, "s": section, "a": anchor,
        "n": title, "d": full[:90],
    })
    entry_index_text.append(full[:280])

def extract_doc_headings(md_src):
    """Walk markdown source, pairing each heading with the plain-text body
    that follows it (up to the next heading). Skips fenced code blocks;
    table rows are flattened into plain text so their content is still
    searchable (a lot of the reference tables carry the only mention of a
    term, e.g. 'cost' in configuration.md's OTEL tables)."""
    lines = md_src.split('\n')
    out = []
    current = None
    buf = []
    in_code = False
    for line in lines:
        if re.match(r'^\s*```', line):
            in_code = not in_code
            continue
        if in_code:
            continue
        m = re.match(r'^(#{1,4})\s+(.*)$', line.strip())
        if m:
            if current:
                out.append((current[0], current[1], ' '.join(buf).strip()))
            current = (len(m.group(1)), re.sub(r'[`*_]', '', m.group(2)).strip())
            buf = []
        elif current:
            clean = line.strip()
            if not clean:
                continue
            if clean.startswith('|'):
                if re.match(r'^\|[\s:|-]+\|$', clean):
                    continue  # header separator row, e.g. |---|---|
                clean = ' '.join(c.strip() for c in clean.strip('|').split('|'))
            clean = re.sub(r'[`*_#>]', '', clean)
            clean = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', clean)
            if clean:
                buf.append(clean)
    if current:
        out.append((current[0], current[1], ' '.join(buf).strip()))
    return out

def index_doc_search(md_src, docname, section_id, doc_type):
    for lvl, htext, hbody in extract_doc_headings(md_src):
        if lvl > 3:
            continue
        anchor = f"{docname}--{gh_slug(htext)}"
        add_search_entry(doc_type, section_id, anchor, htext, hbody)

# Skills / Agents / Bundles / Hooks reference entries
for sk in skills:
    sec = f"doc-skill-{sk['name']}" if sk["name"] in SKILL_PAGE_NAMES else "skills"
    add_search_entry("Skills", sec, "", "/" + sk["name"], sk["desc"])
for a in agents:
    add_search_entry("Agents", "agents", "", a["name"], a["desc"])
for b in bundles:
    add_search_entry("Bundles", "bundles", "", b["name"], b["desc"])
for grp in hook_groups:
    for h in grp["hooks"]:
        add_search_entry("Hooks", "hooks", "", h["name"], h["desc"])

docs_nav_html = ""
docs_sections_html = ""
for doc_name, doc_title in DOCS_PAGES:
    doc_path = os.path.join(DOCS_DIR, f"{doc_name}.md")
    if not os.path.isfile(doc_path):
        continue
    with open(doc_path) as fdoc:
        md_src = fdoc.read()
    body = md_to_html(md_src, doc_name)
    sec_id = f"doc-{doc_name}"
    docs_nav_html += f'<a class="sidebar-link indent" data-nav="{sec_id}">{doc_title}</a>\n'
    docs_sections_html += (
        f'<div class="section" id="sec-{sec_id}">'
        f'<div class="doc-nav-top"></div>'
        f'<a class="back-link" data-nav="home">&larr; Back to overview</a>'
        f'<div class="doc-body">{body}</div>'
        f'<div class="doc-nav-bottom"></div>'
        f'</div>\n'
    )
    index_doc_search(md_src, doc_name, sec_id, "Docs")
    page_meta[sec_id] = {
        "title": doc_title, "breadcrumb": ["Docs", doc_title],
        "backTarget": "home", "backLabel": "Back to overview",
        "prev": None, "next": None,
    }

# Sub-directory groups → sidebar groups (only when pages exist)
def page_title(dirname, stem, md_src):
    if dirname == "skills":
        return f"/{stem}"
    m = re.search(r'^#\s+(.+)$', md_src, re.M)
    return re.sub(r'[`*]', '', m.group(1)).strip() if m else stem

GROUP_BACK = {
    "skills": ("skills", "Back to Skill Guides"),
    "tutorials": ("home", "Back to Tutorials"),
    "guides": ("home", "Back to Guides"),
    "concepts": ("home", "Back to Concepts"),
}
PAGINATED_GROUPS = {"tutorials", "guides"}  # ordered prev/next sequences

skill_guides_nav_html = ""
learn_nav_html = ""
for dirname, group_title, pfx in DOC_GROUPS:
    names = group_pages[dirname]
    if not names:
        continue
    is_open = " open" if dirname == "tutorials" else ""
    group_html = (
        f'<div class="sidebar-divider"></div>\n'
        f'<details class="sidebar-group"{is_open}><summary class="sidebar-section-title">'
        f'{group_title} <span class="group-count">({len(names)})</span></summary>\n'
    )
    back_target, back_label = GROUP_BACK.get(dirname, ("home", "Back to overview"))
    titles_by_name = {}
    for sname in names:
        with open(os.path.join(DOCS_DIR, dirname, f"{sname}.md")) as fdoc:
            raw = fdoc.read()
        md_src = strip_page_frontmatter(raw)
        titles_by_name[sname] = page_title(dirname, sname, md_src)

    for i, sname in enumerate(names):
        with open(os.path.join(DOCS_DIR, dirname, f"{sname}.md")) as fdoc:
            raw = fdoc.read()
        md_src = strip_page_frontmatter(raw)
        docname = f"{pfx}-{sname}"
        sec_id = f"doc-{docname}"
        body = md_to_html(md_src, docname)
        title = titles_by_name[sname]
        group_html += f'<a class="sidebar-link indent" data-nav="{sec_id}">{title}</a>\n'
        docs_sections_html += (
            f'<div class="section" id="sec-{sec_id}">'
            f'<div class="doc-nav-top"></div>'
            f'<a class="back-link" data-nav="{back_target}">&larr; {back_label}</a>'
            f'<div class="doc-body">{body}</div>'
            f'<div class="doc-nav-bottom"></div>'
            f'</div>\n'
        )
        index_doc_search(md_src, docname, sec_id, group_title)

        prev_entry = None
        next_entry = None
        if dirname in PAGINATED_GROUPS:
            if i > 0:
                pname = names[i - 1]
                prev_entry = {"id": f"doc-{pfx}-{pname}", "title": titles_by_name[pname]}
            if i < len(names) - 1:
                nname = names[i + 1]
                next_entry = {"id": f"doc-{pfx}-{nname}", "title": titles_by_name[nname]}

        page_meta[sec_id] = {
            "title": title,
            "breadcrumb": ["Docs", group_title, title],
            "backTarget": back_target, "backLabel": back_label,
            "prev": prev_entry, "next": next_entry,
        }
    group_html += '</details>\n'
    if dirname == "skills":
        skill_guides_nav_html += group_html
    else:
        learn_nav_html += group_html

# Build two flat inverted indexes — title/name hits vs. body/snippet hits —
# instead of one index of [entry_idx, weight] pairs. A title hit is always
# worth more than a body hit (spec: title/name > description > body), and the
# weight is constant within each map, so we only need to store entry indices,
# not a weight alongside every posting. That roughly halves the embedded
# index's JSON size for the same recall, leaving headroom to index more body
# text per entry (client sums TITLE_WEIGHT/BODY_WEIGHT hits at query time —
# see template.html's scoreQuery()).
title_index = {}
body_index = {}
for idx, e in enumerate(search_entries):
    # sorted(), not a bare set() iteration: Python randomizes string hash
    # seeds per process, so iterating a set directly makes the dict
    # insertion order (and therefore the emitted JSON key order) vary
    # between runs of this script — sorted() pins a deterministic order.
    for t in sorted(set(tokenize(e["n"]))):
        title_index.setdefault(t, []).append(idx)
    for t in sorted(set(tokenize(entry_index_text[idx]))):
        body_index.setdefault(t, []).append(idx)

search_index_data = {"entries": search_entries, "title": title_index, "body": body_index}

# ═══════════════════════════════════════════════════════════════════════════════
# Count unique hooks (for display)
# ═══════════════════════════════════════════════════════════════════════════════

unique_public_hooks = set()
for hook_name, hook_def in hook_defs.items():
    script = hook_def.get("script", "")
    if script in manifest_hook_scripts:
        unique_public_hooks.add(hook_name)

# ═══════════════════════════════════════════════════════════════════════════════
# Collect unique skill categories for filter pills
# ═══════════════════════════════════════════════════════════════════════════════

skill_categories = sorted(set(s["cat"] for s in skills))

# ═══════════════════════════════════════════════════════════════════════════════
# Counts
# ═══════════════════════════════════════════════════════════════════════════════

num_skills = len(skills)
num_agents = len(agents)
num_bundles = len(bundles)
num_hooks = len(unique_public_hooks)

# ═══════════════════════════════════════════════════════════════════════════════
# Read template and inject data
# ═══════════════════════════════════════════════════════════════════════════════

with open(TEMPLATE) as f:
    html = f.read()

# Helper: JSON-encode for JS embedding (safe for HTML)
# sort_keys=True is defense-in-depth for build determinism: it only reorders
# keys *within* each JS object (harmless — JS reads named properties, not key
# order), but it means any future dict built from a non-sorted set/dict-comp
# still serializes identically across runs instead of depending on Python's
# per-process string hash randomization.
def js_data(obj):
    return json.dumps(obj, ensure_ascii=True, separators=(',', ':'), sort_keys=True)

# Replace data placeholders
for sk in skills:
    sk["page"] = sk["name"] in SKILL_PAGE_NAMES
html = html.replace('/*__SKILLS_DATA__*/', js_data(skills))
html = html.replace('/*__AGENTS_DATA__*/', js_data(agents))
html = html.replace('/*__BUNDLES_DATA__*/', js_data(bundles))
html = html.replace('/*__HOOKS_DATA__*/', js_data(hook_groups))
html = html.replace('/*__SEARCH_INDEX__*/', js_data(search_index_data))
html = html.replace('/*__PAGE_META__*/', js_data(page_meta))

# Replace count placeholders
html = html.replace('__NUM_SKILLS__', str(num_skills))
html = html.replace('__NUM_AGENTS__', str(num_agents))
html = html.replace('__NUM_BUNDLES__', str(num_bundles))
html = html.replace('__NUM_HOOKS__', str(num_hooks))
html = html.replace('__VERSION__', VERSION)

# Replace repo handle (allows marketplace vs plugins targeting)
html = html.replace('@arthai-plugins', '@' + MARKET_NAME)            # install handle = marketplace name
html = html.replace('arthai-plugins', HANDLE)                       # remaining = repo (marketplace add)

# Replace docs placeholders (rendered markdown pages)
html = html.replace('<!--__DOCS_NAV__-->', docs_nav_html)
html = html.replace('<!--__LEARN_NAV__-->', learn_nav_html)
html = html.replace('<!--__SKILL_GUIDES_NAV__-->', skill_guides_nav_html)
html = html.replace('<!--__DOCS_SECTIONS__-->', docs_sections_html)

# Replace skill filter pills placeholder
pills_html = '<span class="filter-pill active" data-filter="all">All</span>\n'
for cat in skill_categories:
    pills_html += f'<span class="filter-pill" data-filter="{cat}">{cat}</span>\n'
html = html.replace('<!--__SKILL_FILTER_PILLS__-->', pills_html)

# Replace bundle picker placeholder
picker_lines = []
for b in bundles:
    desc_short = b["desc"]
    code_color = {"b-blue": "#6c8cff", "b-green": "#22c55e", "b-orange": "#f59e0b",
                  "b-yellow": "#eab308", "b-purple": "#a78bfa", "b-red": "#ef4444"}.get(b["color"], "#6c8cff")
    picker_lines.append(
        f'<div style="color:#9ca3af"><strong style="color:#e2e8f0">{desc_short}</strong></div>'
        f'<div><code style="color:{code_color}">{b["name"]}</code></div>'
    )
picker_html = "\n".join(picker_lines)
html = html.replace('<!--__BUNDLE_PICKER__-->', picker_html)

if CHECK_ONLY:
    # Validate all placeholders were replaced
    remaining = re.findall(r'__[A-Z_]+__|/\*__[A-Z_]+__\*/', html)
    if remaining:
        print(f"ERROR: Unreplaced placeholders: {remaining}", file=sys.stderr)
        sys.exit(1)
    print(f"OK: {num_skills} skills, {num_agents} agents, {num_bundles} bundles, {num_hooks} hooks")
    sys.exit(0)

os.makedirs(os.path.dirname(OUTPUT), exist_ok=True)
with open(OUTPUT, 'w') as f:
    f.write(html)

print(f"Generated {OUTPUT}: {num_skills} skills, {num_agents} agents, {num_bundles} bundles, {num_hooks} hooks")
PYEOF
