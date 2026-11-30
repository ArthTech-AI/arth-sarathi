#!/bin/bash
# generate-docs.sh — Auto-generate customer-facing documentation from source data.
#
# Reads portable.manifest + SKILL.md/agent .md frontmatter + bundles/*.json +
# hook-defs.json → generates customer-docs/ with accurate bundle tables, skill
# reference, agent reference. Only includes public (manifest-listed) items.
#
# Usage:
#   ./generate-docs.sh                    # Generate all customer docs
#   ./generate-docs.sh --check            # Validate without writing
#   ./generate-docs.sh --canary           # Canary-channel notes (the canary publish workflow)
#   ./generate-docs.sh --org ORG          # GitHub owner in repo links (default ArthTech-AI;
#                                         # the committed open tree uses __ARTH_ORG__,
#                                         # substituted per release target).
#   ./generate-docs.sh --edition open     # Only items of that edition (drops pro.manifest
#                                         # items and pro bundles; pro keeps only those).
#                                         # Use with --output DIR to avoid rewriting customer-docs/.
#
# Called by: compiler.sh, compile-marketplace.yml, release-plugin.yml
# Output:    customer-docs/README.md, customer-docs/docs/*.md

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MANIFEST="$SCRIPT_DIR/portable.manifest"
BUNDLES_DIR="$SCRIPT_DIR/bundles"
HOOK_DEFS="$SCRIPT_DIR/hook-defs.json"
OUTPUT_DIR="$SCRIPT_DIR/customer-docs"
VERSION_FILE="$SCRIPT_DIR/VERSION"
CHECK_ONLY=0
EDITION=""
PRO_MANIFEST="$SCRIPT_DIR/pro.manifest"
HANDLE="arthai-plugins"          # GitHub repo, only for `marketplace add <ORG>/<repo>`
CANARY=0                         # --canary: render the canary-channel notes
ORG="ArthTech-AI"                # GitHub owner of HANDLE (repo links only)
MARKET_NAME="arthai"             # marketplace.json `name`, for install/remove/update/select (same in BOTH repos)

while [[ $# -gt 0 ]]; do
    case "$1" in
        --check) CHECK_ONLY=1; shift ;;
        --edition)
            [[ $# -ge 2 ]] || { echo "ERROR: --edition needs open|pro" >&2; exit 2; }
            EDITION="$2"
            case "$EDITION" in open|pro) ;; *) echo "ERROR: --edition must be open or pro" >&2; exit 2 ;; esac
            shift 2 ;;
        --output) OUTPUT_DIR="$2"; shift 2 ;;
        --handle) HANDLE="$2"; shift 2 ;;
        --canary) CANARY=1; shift ;;
        --org)
            [[ $# -ge 2 ]] || { echo "ERROR: --org needs a GitHub owner name" >&2; exit 2; }
            ORG="$2"
            [[ "$ORG" =~ ^[A-Za-z0-9_-]+$ ]] || { echo "ERROR: --org must match [A-Za-z0-9_-]+ (got '$ORG')" >&2; exit 2; }
            shift 2 ;;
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

if [ -n "$EDITION" ] && [ ! -f "$PRO_MANIFEST" ]; then
    echo "ERROR: pro.manifest not found (required with --edition)" >&2
    exit 1
fi

for f in "$MANIFEST" "$HOOK_DEFS"; do
    if [ ! -f "$f" ]; then
        echo "ERROR: Required file not found: $f" >&2
        exit 1
    fi
done

VERSION="1.0.0"
if [ -f "$VERSION_FILE" ]; then
    VERSION="$(cat "$VERSION_FILE" | tr -d '[:space:]')"
fi

# ── Generate docs ────────────────────────────────────────────────────────────

export EDITION PRO_MANIFEST SCRIPT_DIR MANIFEST BUNDLES_DIR HOOK_DEFS OUTPUT_DIR VERSION CHECK_ONLY HANDLE MARKET_NAME ORG CANARY

python3 << 'PYEOF'
import json, re, os, sys
from pathlib import Path
from datetime import date

SCRIPT_DIR = os.environ.get("SCRIPT_DIR", ".")
MANIFEST = os.environ.get("MANIFEST", f"{SCRIPT_DIR}/portable.manifest")
BUNDLES_DIR = os.environ.get("BUNDLES_DIR", f"{SCRIPT_DIR}/bundles")
HOOK_DEFS = os.environ.get("HOOK_DEFS", f"{SCRIPT_DIR}/hook-defs.json")
OUTPUT_DIR = os.environ.get("OUTPUT_DIR", f"{SCRIPT_DIR}/customer-docs")
VERSION = os.environ.get("VERSION", "1.0.0")
CHECK_ONLY = os.environ.get("CHECK_ONLY", "0") == "1"
HANDLE = os.environ.get("HANDLE", "arthai-plugins")       # repo (marketplace add)
ORG = os.environ.get("ORG", "ArthTech-AI")                # GitHub owner of HANDLE
MARKET_NAME = os.environ.get("MARKET_NAME", "arthai")     # marketplace name (install/remove/update/select)

# ═══════════════════════════════════════════════════════════════════════════════
# Parse manifest
# ═══════════════════════════════════════════════════════════════════════════════

EDITION = os.environ.get("EDITION", "")
PRO_PATHS = set()
if EDITION:
    with open(os.environ["PRO_MANIFEST"]) as pf:
        for pl in pf:
            pl = pl.strip()
            if not pl or pl.startswith("#"):
                continue
            pp = pl.split(None, 2)
            if len(pp) >= 2:
                PRO_PATHS.add(pp[1].rstrip("/"))
    if not PRO_PATHS:
        print("ERROR: pro.manifest has no entries", file=sys.stderr)
        sys.exit(1)

def in_edition(path):
    """No edition: keep everything. open: drop pro paths. pro: keep only pro paths."""
    if not EDITION:
        return True
    is_pro = path.rstrip("/") in PRO_PATHS
    return is_pro if EDITION == "pro" else not is_pro

manifest_agents = []
manifest_skills = []
manifest_hooks = []

with open(MANIFEST) as f:
    for line in f:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        entry_type, path = parts
        if not in_edition(path):
            continue
        if entry_type == "agent":
            manifest_agents.append(path)
        elif entry_type in ("skill", "skill-dir"):
            manifest_skills.append(path)
        elif entry_type == "hook":
            manifest_hooks.append(path)

# ═══════════════════════════════════════════════════════════════════════════════
# Extract frontmatter
# ═══════════════════════════════════════════════════════════════════════════════

def extract_frontmatter(filepath):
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
# Collect skills
# ═══════════════════════════════════════════════════════════════════════════════

skills = []
for skill_path in sorted(manifest_skills):
    name = os.path.basename(skill_path).replace('.md', '')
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
    if fm.get("user-invocable", "true").lower() == "false":
        continue
    desc = re.split(r'\s*Usage:', fm.get("description", ""))[0].strip()
    usage = ""
    usage_match = re.search(r'Usage:\s*(.+?)(?:"|$)', fm.get("description", ""))
    if usage_match:
        usage = usage_match.group(1).strip()
    elif fm.get("arguments"):
        usage = f"/{name} {fm['arguments']}"
    else:
        usage = f"/{name}"
    skills.append({"name": name, "desc": desc, "usage": usage})

# ═══════════════════════════════════════════════════════════════════════════════
# Collect agents
# ═══════════════════════════════════════════════════════════════════════════════

agents = []
for agent_path in sorted(manifest_agents):
    full_path = os.path.join(SCRIPT_DIR, agent_path)
    if not os.path.isfile(full_path):
        continue
    fm = extract_frontmatter(full_path)
    if not fm.get("name"):
        continue
    desc = re.split(r'\s*Usage:', fm.get("description", ""))[0].strip()
    # strip internal routing examples and trim to the first 2 sentences for customers
    desc = re.sub(r'<example>.*?</example>', '', desc, flags=re.S)
    desc = re.sub(r'\s*Examples?:\s*$', '', desc.strip())
    sentences = re.split(r'(?<=[.!?])\s+', desc)
    desc = ' '.join(sentences[:2]).strip()
    model = fm.get("model", "sonnet")
    agents.append({"name": fm["name"], "desc": desc, "model": model})

# ═══════════════════════════════════════════════════════════════════════════════
# Collect bundles
# ═══════════════════════════════════════════════════════════════════════════════

bundles = []
for bundle_file in sorted(Path(BUNDLES_DIR).glob("*.json")):
    try:
        with open(bundle_file) as f:
            bdata = json.load(f)
    except Exception:
        continue
    if EDITION and bdata.get("visibility") != EDITION:
        continue
    name = bdata.get("name", bundle_file.stem)
    desc = bdata.get("description", "")
    include_all = bdata.get("include_all", False)
    deps = bdata.get("dependencies", [])
    b_agents = [a for a in bdata.get("agents", []) if in_edition(a)]
    b_skills = [k for k in bdata.get("skills", []) if in_edition(k)]
    b_hooks = bdata.get("hooks", [])

    if include_all:
        what = "All agents, skills, and hooks"
    else:
        parts = []
        if b_skills:
            parts.append(", ".join(f"`/{os.path.basename(s).replace('.md','')}`" for s in b_skills))
        if b_agents:
            parts.append(", ".join(os.path.basename(a).replace('.md','') for a in b_agents) + (" agent" if len(b_agents) == 1 else " agents"))
        if b_hooks:
            parts.append(f"{len(b_hooks)} hook" + ("" if len(b_hooks) == 1 else "s"))
        what = " + ".join(parts) if parts else desc

    bundles.append({"name": name, "desc": desc, "what": what, "deps": deps})

# ═══════════════════════════════════════════════════════════════════════════════
# Collect hooks
# ═══════════════════════════════════════════════════════════════════════════════

HOOK_DESCRIPTIONS = {
    "sync-agents": "Syncs agent definitions from the toolkit source",
    "session-bootstrap": "Gathers git state, Docker status, open PRs, and arth-memory health for the status line",
    "project-setup": "Ensures .claude/ directories and project config exist",
    "ensure-client-dir": "Creates client engagement directories for consulting workflows",
    "triage-router": "Routes every message through the SPEED scoring system",
    "decisions-route-outcome": "Labels the triage router's Arth Decisions route decision with the skill that actually started (precision back-fill, deterministic)",
    "pre-bash-guard": "Blocks destructive commands (rm -rf, drop database, force push)",
    "pre-edit-guard": "Protects critical files from accidental modification",
    "constraint-gate": "Checks edits against arth-memory constraints: advisory, fail-open when memory is off",
    "pre-task-context": "Injects relevant project context before tool execution",
    "pre-server-port-guard": "Prevents port conflicts when starting dev servers",
    "post-test-summary": "Summarizes test results after test commands; with Arth Decisions on, adds one TEST TRIAGE line (flaky vs real) on failures",
    "post-edit-lint": "Auto-lints files after edits",
    "post-deploy-health": "Checks deployment health endpoints after deploy",
    "post-diff-test-compare": "Compares test results before/after changes",
    "post-git-state": "Tracks git state changes after git operations",
    "post-merge-cleanup": "Cleans up branches and worktrees after merges",
    "post-server-crash-watch": "Detects server crashes and suggests fixes",
    "post-config-change-restart-reminder": "Reminds to restart on config changes",
    "check-deliverable": "Validates consulting deliverables",
    "escalation-guard": "Prevents agents exceeding authority level",
    "session-end": "Cleans up temporary files and background processes",
    "session-summary": "Writes session summary with key decisions",
    "otel-telemetry": "OpenTelemetry tracing for full observability",
    "autopilot-auto-continue": "Keeps /autopilot working through the issue queue without manual prompts",
    "goal-auto-continue": "Keeps /goal driving toward its objective between steps",
    "intent-classifier": "Suggests a matching skill when your message looks like one",
    "kb-diagram-refresh": "Refreshes the knowledge-base architecture diagram when the KB changes",
    "post-html-render": "Mirrors skill outputs into a browsable HTML project wiki",
    "pre-pr-docs-check": "Blocks PRs that add skills/agents/hooks without documentation",
    "spec-drift-check": "Warns when an implementation drifts from its locked spec",
}

manifest_hook_scripts = set(os.path.basename(h) for h in manifest_hooks)
with open(HOOK_DEFS) as f:
    hook_defs = json.load(f)

public_hooks = []
for hook_name, hook_def in sorted(hook_defs.items()):
    script = hook_def.get("script", "")
    if script in manifest_hook_scripts:
        events = sorted(set(e.get("event", "") for e in hook_def.get("entries", [])))
        desc = HOOK_DESCRIPTIONS.get(hook_name)
        if desc is None:
            desc = hook_name
            print(f"WARN: hook '{hook_name}' has no entry in HOOK_DESCRIPTIONS — "
                  f"customers will see the raw hook name. Add it to generate-docs.sh "
                  f"and generate-site.sh.", file=sys.stderr)
        public_hooks.append({"name": hook_name, "desc": desc, "events": events})

# ═══════════════════════════════════════════════════════════════════════════════
# Counts
# ═══════════════════════════════════════════════════════════════════════════════

num_skills = len(skills)
num_agents = len(agents)
num_bundles = len(bundles)
num_hooks = len(public_hooks)

if CHECK_ONLY:
    print(f"OK: {num_skills} skills, {num_agents} agents, {num_bundles} bundles, {num_hooks} hooks")
    sys.exit(0)

os.makedirs(os.path.join(OUTPUT_DIR, "docs"), exist_ok=True)
today = date.today().isoformat()

# ═══════════════════════════════════════════════════════════════════════════════
# Generate README.md
# ═══════════════════════════════════════════════════════════════════════════════

# Quick Start: the open edition needs no repo invite, licence key or activation
# (licence gate removed); the private (default / pro) render keeps its access step.
if EDITION == "open":
    quickstart_block = f"""## Prerequisites

- [Claude Code](https://claude.ai/code) installed and working
- **Git**
- **macOS or Linux**

No licence key, sign-up or activation is needed.

## Quick Start

> **Already installed?** You don't need these steps again, see [Updating](#updating) to get the latest version, or [Troubleshooting](#troubleshooting) if something's off.

**Step 1: Add the plugin repo** (in Claude Code)
```
/plugin marketplace add {ORG}/{HANDLE}
```

**Step 2: Install a bundle** (in Claude Code)
```
/plugin install prime@{MARKET_NAME}
```
`prime` is the everything bundle: all agents, skills, and hooks. To pick a focused bundle instead, see [Bundles](#bundles) below.

**Step 3: Reload and enable auto-updates** (in Claude Code)
```
/reload-plugins
```
Then run `/plugin`, open the **Marketplaces** tab, select `{MARKET_NAME}`, and choose **Enable auto-update**, new versions land automatically.

**Step 4: Enable observability, _Optional_** ⚠️ *experimental, limited preview* (matches [Getting Started Step 5](docs/getting-started.md))

> **You can skip this step and jump to Step 5 (Calibrate).** The toolkit works without observability. Come back whenever you want a dashboard view of what Claude Code is doing, sessions, tool calls, agent spawns, cost.

See every session, tool call, agent spawn, and dollar spent in a local dashboard ([what is Arth Intelligence?](docs/arth-intelligence.md)):

```
/otel-setup    # telemetry-only: pick "Local" — if you didn't install prime, run /plugin install sentinel@{MARKET_NAME} first
/cloud-setup   # optional: enable "Explain this session" + the experimental Cloud Orchestrator
```

Then **restart Claude Code** and open **http://localhost:3100**. Full setup, verification, dashboard tour, and troubleshooting: **[Arth Intelligence guide](docs/arth-intelligence.md)**.

**Step 5: Calibrate your project** (in Claude Code)
```
/calibrate                  # auto-configure for your codebase (first time)
```

`/calibrate` deep-learns your project's architecture, patterns, and domain, and seeds a knowledge base. The knowledge graph is built from it automatically at the start of your next session, and workflows like `/fix` and `/qa` query it for relevant context.

**Step 6: Start a new Claude Code session**

Restart your Claude Code session so the knowledge graph gets built and the OTEL env block is picked up. Then:

```
/onboard                    # prioritized briefing on what to work on
/planning my-feature        # start building with the toolkit
```

"""
else:
    quickstart_block = f"""## Prerequisites

- [Claude Code](https://claude.ai/code) installed and working
- **Node.js 22+** (only for the optional `npx arthai-activate`)
- **Git**
- **macOS or Linux**
- Access to the private plugin repo (a GitHub collaborator invite). No licence key is required.

## Quick Start

> **Already installed?** You don't need these steps again, see [Updating](#updating) to get the latest version, or [Troubleshooting](#troubleshooting) if something's off.

**Step 1: Get repo access**, email **productive@getarth.ai** with your **GitHub username**. You'll receive a collaborator invite to the private plugin repo. **Accept the GitHub invite before Step 3**, or the marketplace add will fail.

**Step 2 (optional): Activate an existing key** (in terminal, not Claude Code). No licence key is required; skip this unless you already have one.
```bash
npx arthai-activate ARTH-XXXX-XXXX-XXXX-XXXX
```
This stores your key at `~/.arthai/license`.

**Step 3: Add the plugin repo** (in Claude Code)
```
/plugin marketplace add {ORG}/{HANDLE}
```

**Step 4: Install a bundle** (in Claude Code)
```
/plugin install prime@{MARKET_NAME}
```
`prime` is the everything bundle: all agents, skills, and hooks. To pick a focused bundle instead, see [Bundles](#bundles) below.

**Step 5: Reload and enable auto-updates** (in Claude Code)
```
/reload-plugins
```
Then run `/plugin`, open the **Marketplaces** tab, select `{MARKET_NAME}`, and choose **Enable auto-update**, new versions land automatically.

**Step 7: Enable observability, _Optional_** ⚠️ *experimental, limited preview* (matches [Getting Started Step 7](docs/getting-started.md))

> **You can skip this step and jump to Step 8 (Calibrate).** The toolkit works without observability. Come back whenever you want a dashboard view of what Claude Code is doing, sessions, tool calls, agent spawns, cost.

See every session, tool call, agent spawn, and dollar spent in a local dashboard ([what is Arth Intelligence?](docs/arth-intelligence.md)):

```
/otel-setup    # telemetry-only: pick "Local" — if you didn't install prime, run /plugin install sentinel@{MARKET_NAME} first
/cloud-setup   # optional: enable "Explain this session" + the experimental Cloud Orchestrator
```

Then **restart Claude Code** and open **http://localhost:3100**. Full setup, verification, dashboard tour, and troubleshooting: **[Arth Intelligence guide](docs/arth-intelligence.md)**.

**Step 8: Calibrate your project** (in Claude Code)
```
/calibrate                  # auto-configure for your codebase (first time)
```

`/calibrate` deep-learns your project's architecture, patterns, and domain, and seeds a knowledge base. The knowledge graph is built from it automatically at the start of your next session, and workflows like `/fix` and `/qa` query it for relevant context.

**Step 8: Start a new Claude Code session**

Restart your Claude Code session so the knowledge graph gets built and the OTEL env block is picked up. Then:

```
/onboard                    # prioritized briefing on what to work on
/planning my-feature        # start building with the toolkit
```

"""

if EDITION == "open":
    trouble_licence_rows = ""
    trouble_access_row = "| `marketplace add` fails (not found) | Check the repo path: `/plugin marketplace add {ORG}/{HANDLE}` |\n".format(ORG=ORG, HANDLE=HANDLE)
else:
    trouble_licence_rows = """| "LICENSE REQUIRED" on every prompt | Only older plugin releases check a key: update the plugins, or run `npx arthai-activate ARTH-XXXX-...` if you have a key |
| "LICENSE INVALID" | Only older plugin releases check a key: update the plugins, or check `cat ~/.arthai/license` and contact productive@getarth.ai |
"""
    trouble_access_row = """| `marketplace add` fails (auth / not found) | Accept the GitHub collaborator invite from Step 1 first: the plugin repo is private |
"""

IS_CANARY = os.environ.get("CANARY") == "1"   # set by --canary (the canary publish workflow)
if IS_CANARY:
    channel_note = """> **Canary channel.** This repo tracks every toolkit change as it lands, new versions ship many times a day and may occasionally break.
> For day-to-day use, install the manually-promoted **stable** release instead (your Arth AI contact will point you to it)."""
else:
    channel_note = """> **Stable channel.** Versions here are manually promoted releases. A faster-moving canary channel
> also exists, only use it if Arth AI support asks you to test a fix early (see
> [Release channels](docs/concepts/release-channels.md))."""

title_suffix = ". Canary" if IS_CANARY else ""

readme = f"""# Arth AI Plugins{title_suffix}

**arthai** turns Claude Code into a full engineering team. Instead of one assistant doing everything at premium cost, you get {num_agents} specialized agents (QA, SRE, frontend, backend, planning…), {num_skills} slash-command workflows (`/planning`, `/qa`, `/pr`, `/fix`…), and {num_hooks} automatic hooks (guardrails, routing, telemetry), installed as Claude Code plugins and adapted to your codebase by `/calibrate`.

Built for teams that ship with Claude Code daily and want battle-tested workflows, cheaper model routing, and an audit trail of what the AI actually did. Pairs with **[Arth Intelligence](docs/arth-intelligence.md)**, a local dashboard showing every session, tool call, agent spawn, and dollar spent.

New here? Read [What is arthai?](docs/what-is-arthai.md) (2 minutes), then follow the Quick Start below.

{channel_note}

{quickstart_block}## What do you want to do?

| I want to... | Run |
|---|---|
| Think through a vague idea or question (grounded in your repo) | `/brainstorm <thought>` |
| Get a briefing on my project | `/onboard` |
| Plan a feature (PRD + design spec) | `/planning my-feature` |
| Build a feature from a plan | `/implement my-feature` |
| Fix a bug properly (root cause + regression tests) | `/fix #42` |
| Run QA on my changes | `/qa` |
| Ship a PR | `/precheck` then `/pr` |
| Repair a failing CI pipeline | `/ci-fix` |
| Check service health / triage an incident | `/sre status`, `/incident` |
| Work autonomously through my issue backlog | `/autopilot` |
| See every command available, by category | `/skills` |
| Decide which command fits a task | `/routing <task>` |
| See what the AI did: traces, agents, cost | [Arth Intelligence](docs/arth-intelligence.md) |
| Compare models or stacks on my own tasks | `/eval quick`, see the [guide](docs/skills/eval.md) |
| Set up everything infrastructure-shaped in one pass | `/arth-setup`, see the [guide](docs/skills/arth-setup.md) |
| Cut QA / PR cost with typed decision gates (shadow first) | the **decisions** checkbox in `/arth-setup`, see [Decisions](docs/decisions.md) |
| Decide solo vs team for each layer | [Deployment Modes](docs/deployment-modes.md) |
| Set up solo, on one machine | [Single-User Guide](docs/single-user-guide.md) |
| Set up for a team with shared services | [Team Setup Guide](docs/team-setup-guide.md) |
| Check hardware/platform before picking a model preset | [Prerequisites](docs/prerequisites.md) |

Every skill, with usage: [Skills reference](docs/skills-reference.md).

## What each layer adds

**Toolkit** gives you the skills, agents, hooks, and `/calibrate` codebase knowledge. Add **[Arth Intelligence](docs/arth-intelligence.md)** (experimental) for a local dashboard of every session, agent, and dollar. Add **[arth-memory](docs/skills/memory-setup.md)** and the same workflows retrieve knowledge semantically, with citations and constraint checks. Add **[Decisions](docs/decisions.md)** and the same workflows answer their yes/no questions with a typed, calibrated model in under a second, skipping agent spawns where the answer is confident (shadow first, enforce per gate). Each layer is one command, optional, and reversible. The full map, solo or team, is in [Deployment Modes](docs/deployment-modes.md); `/arth-setup` sets any of it up in one pass.

## Bundles

Pick what you need. Each bundle is a self-contained set of agents, skills, and hooks.
"""

# Group bundles by category
dev_bundles = [b for b in bundles if b["name"] in ("forge", "scalpel", "spark")]
ops_bundles = [b for b in bundles if b["name"] in ("sentinel", "prism", "shield")]
strat_bundles = [b for b in bundles if b["name"] in ("canvas", "compass", "counsel", "atlas")]
power_bundles = [b for b in bundles if b["name"] in ("cruise", "prime")]

def bundle_rows(blist):
    rows = ""
    for b in blist:
        dep_note = f" (requires {'+'.join(b['deps'])})" if b['deps'] and "requires" not in b['desc'].lower() else ""
        rows += f"| **{b['name']}** | `/plugin install {b['name']}@{MARKET_NAME}` | {b['desc']}{dep_note} |\n"
    return rows

if dev_bundles:
    readme += "### Development\n\n| Bundle | Install | What you get |\n|--------|---------|-------------|\n"
    readme += bundle_rows(dev_bundles)
    readme += "\n"

if ops_bundles:
    readme += "### Operations\n\n| Bundle | Install | What you get |\n|--------|---------|-------------|\n"
    readme += bundle_rows(ops_bundles)
    readme += "\n"

if strat_bundles:
    readme += "### Strategy\n\n| Bundle | Install | What you get |\n|--------|---------|-------------|\n"
    readme += bundle_rows(strat_bundles)
    readme += "\n"

if power_bundles:
    readme += "### Power\n\n| Bundle | Install | What you get |\n|--------|---------|-------------|\n"
    readme += bundle_rows(power_bundles)
    readme += "\n"

readme += f"""## Workflows

After installing, use skills in Claude Code:

**Start a new project:**
```
/onboard                    # get project briefing
/calibrate                  # auto-configure toolkit for your codebase
/planning my-feature        # design the feature with architect + PM agents
/implement my-feature       # build with parallel agent team
```

**Fix a bug:**
```
/fix #42                    # root cause analysis + fix + regression tests
/ci-fix                     # auto-repair CI failures
```

**Quality assurance:**
```
/qa                         # targeted QA on changed files (4-layer strategy)
/qa full                    # comprehensive check across all files
/qa e2e-gen                 # generate Playwright tests for UI changes (opt-in)
/qa visual                  # visual regression with computer-use (opt-in)
/qa staging                 # validate staging deployment
```

**Ship code:**
```
/precheck                   # local CI in 30s
/qa commit                  # targeted QA on changed files
/pr                         # create PR with QA results
```

**Autonomous mode:**
```
/autopilot                  # picks up issues, implements, QAs, creates PRs
```

**Operations:**
```
/sre status                 # health check all services
/incident                   # triage + parallel diagnosis
/restart                    # restart local dev servers
```

## Browseable Project Wiki

Every skill output, plans, specs, QA reports, goals, knowledge-base entries, project profile, topic wikis, is automatically mirrored to a sibling `.html` file the moment it's written, and rolled up into `.claude/html-index.html`. Open that one file in your browser and you have a searchable, cross-linked wiki of everything the toolkit has produced.

```bash
open .claude/html-index.html        # macOS
xdg-open .claude/html-index.html    # Linux
```

**Three tabs**. Overview (card grid grouped by kind), Recent (flat chronological list, newest first), Tree (collapsible folder hierarchy). A search bar filters all three at once.

**What triggers a render:** any `.md` written under `.claude/{{plans,specs,qa,reports,.goals,knowledge/shared,wikis}}` or `.claude/project-profile.md`. The `post-html-render` hook fires after the tool call, never blocks it, and is idempotent.

**Disable:** `CLAUDE_AGENTS_DISABLE_HTML=1`.

Currently shipped in the `prime` bundle.

## Observability: experimental, limited preview

> ⚠️ **Experimental, limited preview.** Observability is in active development. Expect rough edges, breaking changes between releases, and gaps in coverage. Feedback welcome at productive@getarth.ai.

**[Arth Intelligence](docs/arth-intelligence.md)** is the toolkit's local observability stack. The toolkit's OTEL hook emits a span for every prompt, tool call, agent spawn, skill invocation, and stop event; Claude Code's native OTEL adds per-call cost and token data. Both streams flow into a local Docker container with a dashboard at `http://localhost:3100`. Everything stays on your machine.

### Prerequisites

- **Docker Desktop** installed and running ([download](https://www.docker.com/products/docker-desktop/))
- **Ports 4319, 3100, 5432 available** on `localhost` (engine, dashboard, postgres)
- The **sentinel** plugin installed (or **prime**, which includes sentinel)

### Setup (one time)

```
/plugin install sentinel@{MARKET_NAME}    # otel-telemetry hook + /otel-setup skill
/otel-setup                          # interactive: pick "Local", then restart Claude Code
```

Everything else, what the dashboard shows, step-by-step verification, baseline vs. toolkit A/B comparison, what survives a reboot, updating, disabling, and troubleshooting, lives in the **[Arth Intelligence guide](docs/arth-intelligence.md)**.

## Updating

**The toolkit.** Turn on auto-updates once and new agents, skills, and fixes land automatically: run `/plugin`, open the **Marketplaces** tab, select `{MARKET_NAME}`, choose **Enable auto-update**.

Or update manually at any time:

```
/plugin marketplace update {MARKET_NAME}              # refresh the catalog
/plugin uninstall prime@{MARKET_NAME}                 # then reinstall your bundle
/plugin install prime@{MARKET_NAME}
/reload-plugins
```

**What changed / what version am I on?** Run `/plugin` in Claude Code, installed bundles show their version. Release notes: [CHANGELOG](https://github.com/{ORG}/arthai-plugins/blob/main/CHANGELOG.md).

If an update doesn't seem to take, use the full reset in [Troubleshooting](#troubleshooting).

**Arth Intelligence** (if you enabled observability) updates itself, a Watchtower sidecar pulls the latest image daily and your trace data is preserved. Manual update and details: [Arth Intelligence guide](docs/arth-intelligence.md#operations).

## Uninstall

**Step 1. Remove the plugins (in Claude Code):**

```
/plugin uninstall prime@{MARKET_NAME}        # repeat for each bundle you installed
/plugin marketplace remove {MARKET_NAME}
```

This removes the skills, agents, and hooks that live inside the plugin directory.

**Step 2. Fully quit and reopen Claude Code.** This is the step that prevents
hook errors: it drops the plugin's hooks from the running session. Don't just
`/clear`. Quit the app/CLI completely, clean up, then reopen.

**Step 3. Full clean removal** (managed `CLAUDE.md`/`.gitignore` blocks, toolkit
state files, global cache, and Arth Intelligence/Docker teardown): follow the
complete step-by-step in the **[Uninstall guide](docs/uninstall.md)**.

**What's preserved on purpose:** content the toolkit *generated* for you,
`.claude/knowledge/`, `.claude/plans/`, `.claude/specs/`, `.claude/qa-knowledge/`,
`.claude/wikis/`, `.claude/project-profile.md`, is never deleted by uninstall.
It's yours (the guide shows how to remove it too if you want a bare project).

## Troubleshooting

| Problem | Fix |
|---------|-----|
| Skills not showing after install | `/reload-plugins` then restart Claude Code |
{trouble_licence_rows}| Old version stuck | `rm -rf ~/.claude/plugins/cache/*arthai*` then reinstall |
| Marketplace not loading | `/plugin marketplace remove {MARKET_NAME}` then re-add |
{trouble_access_row}| CLAUDE.md not created after install | Restart Claude Code: setup hook fires on session start |

**Full reset:**
```
/plugin marketplace remove {MARKET_NAME}
rm -rf ~/.claude/plugins/cache/*arthai*
/plugin marketplace add {ORG}/{HANDLE}
/plugin install prime@{MARKET_NAME}
/reload-plugins
```

## Links

- [What is arthai?](docs/what-is-arthai.md)
- [Getting started guide](docs/getting-started.md)
- [Tutorials](docs/tutorials/ship-your-first-pr.md): ship your first PR, calibrate a project, plan-and-implement a feature
- [Guides](docs/guides/fix-a-production-incident.md): task-by-task how-tos (incidents, CI recovery, autonomous work, cost measurement…)
- [Concepts](docs/concepts/architecture.md): how the architecture, knowledge system, and release channels work
- [Arth Intelligence: observability](docs/arth-intelligence.md)
- [Arth Platform usage guide](docs/platform-usage-guide.md): Memory + Router + Intelligence API reference
- [Skills reference](docs/skills-reference.md)
- [Agents reference](docs/agents-reference.md)
- [Hooks reference](docs/hooks-reference.md)
- [Plugin catalog](docs/plugin-catalog.md)
- [QA guide](docs/qa-guide.md)
- [Configuration](docs/configuration.md)
- [FAQ](docs/faq.md)

_Auto-generated on {today}, v{VERSION}_
"""

with open(os.path.join(OUTPUT_DIR, "README.md"), "w") as f:
    f.write(readme)

# ═══════════════════════════════════════════════════════════════════════════════
# Generate docs/skills-reference.md
# ═══════════════════════════════════════════════════════════════════════════════

skills_ref = f"""# Skills Reference

_{num_skills} skills available across all bundles._

| Skill | Usage | Description |
|-------|-------|-------------|
"""

for s in skills:
    page = os.path.join(OUTPUT_DIR, "docs", "skills", f"{s['name']}.md")
    label = f"[**/{s['name']}**](skills/{s['name']}.md)" if os.path.isfile(page) else f"**/{s['name']}**"
    skills_ref += f"| {label} | `{s['usage']}` | {s['desc']} |\n"

skills_ref += f"\n_Auto-generated on {today}_\n"

with open(os.path.join(OUTPUT_DIR, "docs", "skills-reference.md"), "w") as f:
    f.write(skills_ref)

# ═══════════════════════════════════════════════════════════════════════════════
# Generate docs/agents-reference.md
# ═══════════════════════════════════════════════════════════════════════════════

agents_ref = f"""# Agents Reference

_{num_agents} agents available across all bundles._

| Agent | Model | Description |
|-------|-------|-------------|
"""

for a in agents:
    agents_ref += f"| **{a['name']}** | {a['model']} | {a['desc']} |\n"

agents_ref += f"\n_Auto-generated on {today}_\n"

with open(os.path.join(OUTPUT_DIR, "docs", "agents-reference.md"), "w") as f:
    f.write(agents_ref)

# ═══════════════════════════════════════════════════════════════════════════════
# Generate docs/hooks-reference.md
# ═══════════════════════════════════════════════════════════════════════════════

hooks_ref = f"""# Hooks Reference

_{num_hooks} hooks fire automatically at lifecycle events._

| Hook | Events | Description |
|------|--------|-------------|
"""

for h in public_hooks:
    events = ", ".join(h["events"])
    hooks_ref += f"| **{h['name']}** | {events} | {h['desc']} |\n"

hooks_ref += f"\n_Auto-generated on {today}_\n"

with open(os.path.join(OUTPUT_DIR, "docs", "hooks-reference.md"), "w") as f:
    f.write(hooks_ref)

# ═══════════════════════════════════════════════════════════════════════════════
# Generate docs/qa-guide.md
# ═══════════════════════════════════════════════════════════════════════════════

qa_skills = [s for s in skills if s["name"] in ("qa", "qa-incident", "qa-learn", "ci-fix", "fix")]
qa_agents = [a for a in agents if "qa" in a["name"].lower()]

qa_guide = f"""# Quality Assurance Guide

The arthai QA framework uses a four-layer test strategy with {len(qa_agents)} specialized agents.

## Four-Layer Test Strategy

Every QA run uses four complementary layers:

1. **Baseline Tests** — existing test suites (regression anchor, same every run)
2. **Generated Scenarios** — fresh every run, thinks like real users based on the diff
3. **Property-Based Tests** — infer invariants from code changes, test with random/edge-case inputs
4. **Coverage Audit** — reviews if existing tests still match the codebase

## Modes

| Mode | Command | What it does | Time |
|------|---------|-------------|------|
| Commit | `/qa` or `/qa commit` | Targeted checks on changed files, 2-4 agents | ~1-3 min |
| Full | `/qa full` | All checks across full codebase, all agents | ~10-20 min |
| Staging | `/qa staging` | Health + smoke + E2E against deployed staging | a few min |
| Production | `/qa prod` | Read-only health + smoke (NO mutations) | a few min |
| E2E Gen | `/qa e2e-gen` | Generate Playwright tests for changed components (opt-in) | ~3-8 min |
| Visual | `/qa visual` | Computer-use visual regression at desktop + mobile (opt-in) | ~5-15 min |

## QA Agents

| Agent | Model | Role |
|-------|-------|------|
"""

for a in qa_agents:
    qa_guide += f"| **{a['name']}** | {a['model']} | {a['desc'][:80]} |\n"

qa_guide += f"""
## Typical Workflow

**During development:**
```
/qa                     # quick check on changed files
/qa e2e-gen             # generate E2E tests for UI changes (opt-in)
/qa visual              # visual regression check (opt-in, needs dev server)
```

**Before shipping:**
```
/qa full                # comprehensive check across all files
/precheck               # local CI in 30s
/pr                     # create PR with QA results
```

**After deployment:**
```
/qa staging             # validate staging deployment
/qa prod                # read-only production health check
```

## Related Skills

| Skill | Usage | Description |
|-------|-------|-------------|
"""

for s in qa_skills:
    qa_guide += f"| **/{s['name']}** | `{s['usage']}` | {s['desc'][:60]} |\n"

qa_guide += f"""
## QA Knowledge Base

The QA system learns from past runs:

- `qa-knowledge/bug-patterns.md` — patterns that caught real bugs
- `qa-knowledge/coverage-gaps.md` — persistent test gaps
- `qa-knowledge/flaky-tests.md` — tests that pass/fail inconsistently
- `qa-knowledge/incidents/` — past incidents in affected files

Use `/qa-learn` to review stats and prune stale entries.

## Installing QA

The **prism** bundle includes the full QA suite:
```
/plugin install prism@{MARKET_NAME}
```

Or get everything with **prime**:
```
/plugin install prime@{MARKET_NAME}
```

_Auto-generated on {today}_
"""

with open(os.path.join(OUTPUT_DIR, "docs", "qa-guide.md"), "w") as f:
    f.write(qa_guide)

# ═══════════════════════════════════════════════════════════════════════════════
# Generate docs/plugin-catalog.md
# ═══════════════════════════════════════════════════════════════════════════════
# release-plugin.yml overwrites this in arthai-plugins with a per-plugin version
# table built from compiled plugin.json files; this bundle-level version exists so
# the catalog link never 404s in repos that don't run that step (marketplace).

catalog = f"""# Plugin Catalog

_{num_bundles} installable bundles. Install with `/plugin install <name>@{MARKET_NAME}`._

| Bundle | Install | What you get |
|--------|---------|-------------|
"""

for b in bundles:
    dep_note = f" (requires {'+'.join(b['deps'])})" if b['deps'] and "requires" not in b['desc'].lower() else ""
    catalog += f"| **{b['name']}** | `/plugin install {b['name']}@{MARKET_NAME}` | {b['desc']}{dep_note} |\n"

catalog += "\n## What's inside each bundle\n\n"
for b in bundles:
    catalog += f"### {b['name']}\n\n{b['desc']}\n\n**Includes:** {b['what']}\n\n"
    if b['deps']:
        catalog += f"**Requires:** {', '.join(b['deps'])}, install those too, or dependent skills won't run.\n\n"

catalog += f"\n_Auto-generated on {today}_\n"

with open(os.path.join(OUTPUT_DIR, "docs", "plugin-catalog.md"), "w") as f:
    f.write(catalog)

print(f"Generated {OUTPUT_DIR}/: README.md + docs/skills-reference.md + docs/agents-reference.md + docs/hooks-reference.md + docs/qa-guide.md + docs/plugin-catalog.md")
print(f"  {num_skills} skills, {num_agents} agents, {num_bundles} bundles, {num_hooks} hooks")
PYEOF
