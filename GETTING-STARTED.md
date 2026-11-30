# Getting Started with Claude Agents

Complete user guide for the Claude Agents toolkit -- 18 agents, 19 skills, and 13 hooks for [Claude Code](https://docs.anthropic.com/en/docs/claude-code).

---

## Table of Contents

1. [Quick Start](#1-quick-start)
2. [Prerequisites](#2-prerequisites)
3. [Installation](#3-installation)
4. [Brownfield Guide](#4-brownfield-guide)
5. [Daily Usage](#5-daily-usage)
6. [Skill Reference](#6-skill-reference)
7. [Agent Reference](#7-agent-reference)
8. [How It Works](#8-how-it-works)
9. [Customization](#9-customization)
10. [Multi-Engine Support](#10-multi-engine-support)
11. [Troubleshooting](#11-troubleshooting)
12. [Admin: Managing License Keys](#admin-managing-license-keys)

---

## 1. Quick Start

Two steps, thirty seconds:

```bash
# 1. Clone + license
git clone https://github.com/ArthTech-AI/arth-sarathi.git ~/.claude-agents
~/.claude-agents/install.sh --key ARTH-XXXX-XXXX-XXXX-XXXX

# 2. Install into your project
~/.claude-agents/install.sh /path/to/project
```

Open Claude Code -- agents, skills, and hooks are active. Auto-syncs on every session start.

```
# 3. In your first Claude Code session, calibrate the toolkit to your project
> /calibrate
```

`/calibrate` deep-learns your project's architecture, coding patterns, and domain language, then recommends and installs the right MCP servers, agents, skills, and workflows. This is what makes the toolkit feel alive for your project.

Using this project from Codex as well? Install the Codex adapter separately; calibration data is shared, but each host's skills, agents, MCP setup, and hooks have their own installation steps. See [Use Arth with Claude Code and Codex](docs/guides/claude-codex-shared-setup.md) for the combined setup and handoff checks.

### Two install methods — pick yours

| Method | Best for | Steps | License activation |
|--------|----------|-------|-------------------|
| **Plugin Marketplace** (recommended) | Most users | 1. `npx arthai-activate ARTH-XXXX-...` (terminal)<br>2. `/plugin marketplace add ArthTech-AI/arth-sarathi` (Claude Code)<br>3. `/plugin install prime@arthai` (Claude Code) | `npx arthai-activate` writes key to `~/.arthai/license` — one-time, machine-wide |
| **Clone** (advanced) | Contributors, full control | `git clone ... ~/.claude-agents` then `install.sh --key ARTH-XXXX-... /path/to/project` | Built into `install.sh --key` |

Both methods produce the same result — agents, skills, and hooks in your project's `.claude/` directory.

### After install — same for all methods

| Step | When | Command |
|------|------|---------|
| **Calibrate** | First session | `/calibrate` — deep-learns your project's architecture, patterns, domain |
| **Onboard** | Every session | `/onboard` — shows open PRs, issues, priorities |
| **Rescan** | After major changes | `/calibrate rescan` — updates profile with what changed |

**What each command does:**

- **`install.sh`** — Installs toolkit files (agents, skills, hooks) into your project via symlinks. Run once per project. Auto-syncs on every session start.
- **`/calibrate`** — Run once in Claude Code. Reads actual source code to learn your architecture, conventions, and domain. Recommends and installs MCP servers. Generates custom agents/skills if needed. Creates `.claude/project-profile.md` and `.claude/knowledge/` for agents to reference. **Restart your session after `/calibrate`** — the knowledge graph is built by the session-bootstrap hook on startup.
- **`/calibrate rescan`** — Run after major changes (new framework, new service, new database). Diffs against existing profile, shows what changed, updates recommendations.
- **`/onboard`** — Run every session. Shows open PRs, issues, priorities, recent changes. Routes you to the right work.

The installer auto-detects your project state and does the right thing:

- **No `.claude/` directory** -- runs full scaffold (equivalent to `--init`)
- **Existing `.claude/` without config** -- suggests `--assess` to review before changing anything
- **Config already exists** -- runs a silent sync (creates missing symlinks only)

Already have `.claude/` files in your project? Use the brownfield workflow instead:

```bash
~/.claude-agents/install.sh --assess .    # See what you have vs toolkit (read-only)
~/.claude-agents/install.sh --upgrade .   # Interactive per-file conversion
```

---

## 2. Prerequisites

| Requirement | Notes |
|-------------|-------|
| [Claude Code CLI](https://docs.anthropic.com/en/docs/claude-code) | `claude --version` to verify |
| **Node.js 22+** | Required for `npx arthai-activate` (plugin path) |
| Git | For cloning the toolkit repo |
| [GitHub CLI](https://cli.github.com/) (`gh`) | Used by `/pr` and `/issue` skills |
| **macOS or Linux** | Windows users — install via WSL |
| License key | Format: `ARTH-XXXX-XXXX-XXXX-XXXX` — email productive@getarth.ai or ask your team lead |
| Python 3 | Used by hooks for JSON parsing and settings.json merge |
| (Optional) [Railway CLI](https://docs.railway.app/guides/cli) | Only if you deploy on Railway |

Your Claude Code `settings.json` must include:

```json
{
  "env": {
    "CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS": "1"
  }
}
```

The installer configures this automatically during `--init` and `--setup`.

---

## 3. Installation

### Option A: npm (recommended for most users)

```bash
# 1. Activate your license (one time)
npx arthai-activate ARTH-XXXX-XXXX-XXXX-XXXX

# 2. Install a bundle into your project
/plugins install prime@arthai

# 3. Open Claude Code in your project
/calibrate                  # first session — learn your project
/onboard                    # every session — get briefed
/arth-help <question>        # how do I…? answered from the bundled Arth docs, with the page cited
```

Your key is saved at `~/.arthai/license` — all future installs use it automatically. You can also set `ARTHAI_LICENSE_KEY` as an env var for CI/teams.

Browse bundles without a key: `/plugins list` and `/plugins info forge`.

### Option B: Marketplace (Claude Code plugin)

```bash
# 1. Activate your license first (in terminal)
npx arthai-activate ARTH-XXXX-XXXX-XXXX-XXXX

# 2. In Claude Code:
/plugin marketplace add ArthTech-AI/arth-sarathi
/plugin install prime@arthai

# 3. Enable auto-updates (recommended): /plugin -> Marketplaces tab ->
#    arthai-plugins -> Enable auto-update

# 4. Calibrate
/calibrate
```

### Option C: Clone (advanced — for contributors or full control)

#### Step 1: Clone the repo

```bash
git clone https://github.com/ArthTech-AI/arth-sarathi.git ~/.claude-agents
```

This installs to `~/.claude-agents/` in your home directory. Shared across all projects.

#### Step 2: Store your license key

```bash
~/.claude-agents/install.sh --key ARTH-XXXX-XXXX-XXXX-XXXX
```

The key is validated against a local hashed allowlist. You will see `License key stored. Key validated successfully.` on success.

Don't have a key? Email **productive@getarth.ai** or ask your team lead — see [Admin: Managing License Keys](#admin-managing-license-keys) below.

### Step 3: Install into your project

Pick the mode that matches your situation:

### Install Modes Reference

| Mode | Command | Use Case |
|------|---------|----------|
| **Sync** (default) | `install.sh .` | Create missing symlinks, skip existing files |
| **Init** (greenfield) | `install.sh --init .` | New project: scaffold dirs + CLAUDE.md template + settings.json + full sync |
| **Setup** (interactive) | `install.sh --setup .` | Pick which categories to install interactively |
| **Convert** (migrate) | `install.sh --convert .` | Replace file copies that match toolkit content with symlinks |
| **Assess** (read-only) | `install.sh --assess .` | Brownfield analysis: classify every file, show diffs, change nothing |
| **Upgrade** (interactive) | `install.sh --upgrade .` | Brownfield conversion: auto-convert IDENTICAL, prompt per STALE file |
| **Status** | `install.sh --status .` | Report: what is symlinked, overridden, or missing |
| **Generate config** | `install.sh --generate-config .` | Derive `.claude-agents.conf` from existing `.claude/` contents |
| **Uninstall** | `install.sh --uninstall .` | Clean removal: restore backups, remove all toolkit symlinks |
| **Key** | `install.sh --key KEY` | Store or update license key |

### Flags

| Flag | Effect |
|------|--------|
| `--railway` | Include 13 Railway deployment skills |
| `--yes` | Auto-approve all upgrade prompts (no interactive questions) |
| `--skip file1,file2` | Exclude specific files from installation |
| `--categories cat1,cat2` | Install specific categories non-interactively (comma-separated) |
| `--json-output` | Output machine-readable JSON summary on completion (suppresses interactive prompts) |

### Greenfield example (new project)

```bash
~/.claude-agents/install.sh --init /path/to/my-project
```

Creates:
- `.claude/agents/` -- 18 agent symlinks
- `.claude/skills/` -- 16 skill symlinks (+ 1 Railway meta-skill with `--railway`)
- `.claude/hooks/` -- 11 hook symlinks
- `.claude/plans/` -- empty directory for plan files
- `.claude/qa-knowledge/` -- empty directory for QA knowledge base
- `.claude/settings.json` -- Claude Code config with hooks wired
- `CLAUDE.md` -- project template with TODO sections to fill in

### Smart First-Run Detection

When you run `install.sh /path/to/project` without an explicit mode flag, the installer inspects the project and chooses the right action automatically:

| Project State | What the installer does |
|---------------|------------------------|
| No `.claude/` directory and no config | Runs the full greenfield flow (scaffold + interactive setup) |
| `.claude/` exists but no `.claude-agents.conf` | Prints options: `--assess`, `--generate-config`, `--setup` |
| Config exists | Silent sync from config (creates missing symlinks, skips overrides) |
| `--categories` flag provided | Writes config with those categories and syncs (no prompts) |

This means the bare command `install.sh /path/to/project` is safe to run in any situation -- it will never overwrite existing files or make changes without asking.

### Interactive setup (pick categories)

```bash
~/.claude-agents/install.sh --setup /path/to/my-project
```

The installer presents each category with a description and default selection:

| Category | Contents | Default |
|----------|----------|---------|
| Core (required) | explore-light, /sync, /scan, sync-agents hook | On |
| Strategy & Design | architect, code-reviewer, design-studio (3), design-spec-writer, PM, GTM | On |
| Development | frontend, python-backend, ops, /planning, /implement, /pr, /issue | On |
| Quality Assurance | qa (6 agents), /qa, /ci-fix, /qa-incident, /qa-learn | On |
| Operations | sre agent, /sre, /restart, /discord-ops | On |
| Hooks | triage-router, sync-worktree | On |
| Guardrails | session-bootstrap, bash/edit guards, lint/test/deploy hooks, /onboard | On |
| Railway | 13 Railway skills + Railway worktree hook | Off |
| Superpowers | /superpowers (brainstorming, TDD, debugging patterns) | Off |
| Research | /wiki-knowledge-base, /explore (deep), explore-light agent, knowledge-graph | Off |
| Observability | OTel workflow tracing + `/otel-setup` interactive configuration | Off |
| Memory | arth-memory decision/memory layer + `memory-setup` (team edition; Local Docker or Global AWS) | Off |
| Smart routing | Arth Router plan/credit-aware decisions + `router-setup` one-command install (team edition) + `/router` operations | Off |

> **One command for all four optional Arth layers:** `/arth-setup` sets up
> observability (intelligence), memory, smart routing, and decisions (typed
> Arth Decisions gates, shadow first) behind a single
> umbrella — local (pick any subset, no login) or cloud (one SSO sign-in for
> everything). It also handles `switch <local|cloud|off>` and `uninstall`.
> Already installed before the decisions product existed? See
> [Upgrading an existing install](customer-docs/docs/decisions.md#upgrading-an-existing-install)
> — no uninstall; the gates arrive with the next sync or plugin update.

### Existing project (sync mode)

```bash
~/.claude-agents/install.sh /path/to/my-project
```

Creates symlinks only for items that do not already exist. Never overwrites existing files. Safe to run repeatedly.

### With Railway

```bash
~/.claude-agents/install.sh --railway /path/to/my-project
```

Adds 13 Railway skills: central-station, database, deploy, deployment, domain, environment, metrics, new, projects, railway-docs, service, status, templates.

### Non-Interactive Install (CI/Scripts)

For CI pipelines, Docker builds, or scripted setups, use `--categories` and `--json-output` to avoid interactive prompts:

```bash
# Install specific categories (core is always included automatically)
~/.claude-agents/install.sh --categories core,development,quality /path/to/project

# Get machine-readable output for downstream tools
~/.claude-agents/install.sh --categories development,quality --json-output /path/to/project
```

The `--json-output` flag suppresses all interactive prompts and completion messages. The last line of stdout is a JSON summary:

```json
{
  "status": "success",
  "mode": "categories",
  "target": "/path/to/project",
  "stats": { "created": 24, "updated": 0, "skipped": 3, "errors": 0 },
  "categories": "core development quality",
  "configPath": "/path/to/project/.claude/.claude-agents.conf"
}
```

Valid categories: `core`, `strategy`, `development`, `quality`, `operations`, `hooks`, `guardrails`, `railway`, `superpowers`, `research`, `consulting`, `observability`.

### With Observability (OTel Tracing)

> ⚠️ **Experimental — limited preview.** Observability is in active development. Expect rough edges, breaking changes between releases, and gaps in coverage. Feedback welcome at productive@getarth.ai.

```bash
~/.claude-agents/install.sh --categories observability /path/to/my-project
```

Adds the `otel-telemetry.sh` hook (22 event types) and the `/otel-setup` interactive configuration skill.

#### Prerequisites

- **Docker Desktop** installed and running (for Local option)
- **Ports 4319, 3100, 5432 available** on `localhost` (engine, dashboard, postgres)
- **sentinel bundle** installed (plugin users: `/plugin install sentinel@arthai`)

#### Step 1: Install the observability category

**For direct installs:**
```bash
~/.claude-agents/install.sh --categories observability /path/to/my-project
```

**For plugin users:**
```
/plugin install sentinel@arthai
```

#### Step 2: Run `/otel-setup`

On your next Claude Code session, the hook auto-detects unconfigured OTEL and prompts you to run `/otel-setup`. Or run it manually:

```
/otel-setup
```

`/otel-setup` is telemetry-only. To enable the dashboard's **Explain this session** summary or the experimental **Cloud Orchestrator**, run `/cloud-setup` (or `arth cloud-setup`) afterward.

The skill asks how you want to set up. **Pick "Local"** (option 2).

**Prerequisite:** [Docker Desktop](https://www.docker.com/products/docker-desktop/) installed and running. Verify: `docker info` in your terminal should show version info.

The skill handles the entire backend setup automatically:

1. Checks Docker is running
2. Creates `~/.arthai/docker-compose.yml` with:
   - `arthai/intelligence:latest` — engine (port 4319) + dashboard (port 3000)
   - `postgres:15-alpine` — database with persistent volume (`arthai_data`)
3. Starts all containers through the start gate (`compose-loopback.py up`), which refuses anything published beyond `127.0.0.1`
4. Waits for health check at `http://localhost:4319/api/health` (30s timeout)
5. Writes 6 env vars to your shell profile (`~/.zshrc` or `~/.bashrc`):
   - `CLAUDE_CODE_ENABLE_TELEMETRY=1` — enables Claude Code native metrics (cost, tokens, PRs, commits)
   - `OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4319` — where spans are sent
   - `OTEL_EXPORTER_OTLP_HEADERS` — auth headers (empty for local)
   - `OTEL_METRICS_EXPORTER=otlp` — route native metrics to OTLP
   - `OTEL_LOGS_EXPORTER=otlp` — route native logs to OTLP
   - `OTEL_TRACES_EXPORTER=otlp` — route native traces to OTLP
6. Creates `~/.arthai/otel-configured` marker so the hook doesn't prompt again

#### Step 3: Restart Claude Code

Run `source ~/.zshrc` or restart your terminal. Traces flow automatically on every Claude Code session from now on.

#### What you see in the dashboard

Open `http://localhost:3000` in your browser:

- **Session waterfall** — swimlanes grouped by span type (session/user/agent/task/tool/permission)
- **Agent cost tiers** — which agents ran at Opus (60x), Sonnet (10x), Haiku (1x), read from agent definition frontmatter
- **Tool call duration** — real wall-clock time per tool call (paired pre/post events)
- **Workflow phase detection** — spec generation, scope debate, feasibility, plan finalization, codebase scan
- **Session-end summary** — total duration, agent count, task count, skill name, workflow round
- **Error tracking** — tool failures, permission denials with error messages
- **Live polling** — dashboard updates every 3s while a session is running

#### Managing the local install

```bash
# Stop Arth Intelligence
docker compose -f ~/.arthai/docker-compose.yml down

# Start Arth Intelligence (through the start gate: docs/arth-intelligence.md#start-the-stack-safely)
CL=$(ls ~/.claude-agents/skills/otel-setup/compose-loopback.py 2>/dev/null || find ~/.claude/plugins -path '*/commands/compose-loopback.py' 2>/dev/null | sort -V | tail -1)
python3 "$CL" up ~/.arthai/docker-compose.yml $(ls ~/.arthai/docker-compose.override.yml 2>/dev/null)

# View logs
docker compose -f ~/.arthai/docker-compose.yml logs -f

# Update to latest version (pull, then restart through the start gate)
docker compose -f ~/.arthai/docker-compose.yml pull
CL=$(ls ~/.claude-agents/skills/otel-setup/compose-loopback.py 2>/dev/null || find ~/.claude/plugins -path '*/commands/compose-loopback.py' 2>/dev/null | sort -V | tail -1)
python3 "$CL" up ~/.arthai/docker-compose.yml $(ls ~/.arthai/docker-compose.override.yml 2>/dev/null)

# Remove everything (deletes trace data)
docker compose -f ~/.arthai/docker-compose.yml down -v
```

#### Disabling OTEL

```bash
export OTEL_DISABLED=true
```

Or remove the `# --- arth-otel-begin ---` block from your shell profile

**Calibrate integration:** If you run `/calibrate` and the observability hook is installed but unconfigured, the evaluator flags it in its post-install recommendations.

**Measuring models and stacks:** once your stack is set up, `/eval quick` runs a canned 3-task contrast of your current stack vs claude-only (bare `/eval` opens the full wizard). Grading is deterministic, the spend ceiling is confirmed last, and the report leads with a plain verdict — see the [/eval guide](customer-docs/docs/skills/eval.md).

See `observability/README.md` for manual configuration, team setup, and remote collector instructions.

---

## 4. Brownfield Guide

If your project already has `.claude/` files (agents, skills, hooks), the brownfield workflow lets you adopt the toolkit without losing your customizations.

### Step 1: Assess (read-only)

```bash
~/.claude-agents/install.sh --assess .
```

This classifies every file in your `.claude/` against the toolkit and outputs a color-coded report. Nothing is changed.

### Classification System

| Classification | Meaning | What happens on upgrade |
|----------------|---------|------------------------|
| **SYMLINK** | Already managed by toolkit | Skipped (already linked) |
| **IDENTICAL** | Same content as toolkit version | Auto-converted to symlink |
| **STALE** | Much smaller than toolkit (<70% size) | Prompted per file with diff preview |
| **MODIFIED** | Similar size but different content (70-150%) | Skipped (your edits preserved) |
| **CUSTOMIZED** | Much larger than toolkit (>150% size) | Skipped (project-specific content) |
| **PROJECT-ONLY** | No toolkit equivalent | Left untouched |

STALE files are the ones that need attention. They are typically outdated copies from before the toolkit grew. The assess report shows size comparisons and content previews for each one.

### Step 2: Upgrade (interactive)

```bash
~/.claude-agents/install.sh --upgrade .
```

This does two things:
1. **Auto-converts IDENTICAL files** -- same content, safe swap to symlink
2. **Prompts for each STALE file** -- shows a diff preview, asks you to convert or skip

Use `--yes` to auto-approve all STALE files:

```bash
~/.claude-agents/install.sh --upgrade --yes .
```

### Step 3: Migrate copy-based installs

If you previously copied files from the toolkit (instead of symlinking):

```bash
~/.claude-agents/install.sh --convert .
```

This replaces copies whose content matches the toolkit with symlinks. Different files are skipped.

### Step 4: Generate config

If you installed files manually and have no `.claude-agents.conf`:

```bash
~/.claude-agents/install.sh --generate-config .
```

Scans your `.claude/` directory and writes a config file that reflects what you currently have installed.

---

## 5. Daily Usage

### Session start

```bash
cd /path/to/my-project
claude
```

On session start, three things happen automatically:

1. **sync-agents.sh** pulls the latest toolkit repo (`git pull --ff-only`)
2. License key is re-validated (cached for 24 hours)
3. Symlinks are re-synced via `install.sh` using your `.claude-agents.conf`

If you are offline, the pull fails silently and you continue with whatever version you had.

### First-session vs returning-session workflow

| Session | Command | What happens |
|---------|---------|--------------|
| **First time on a project** | `/calibrate` | Deep-learns code patterns, recommends + installs MCP servers, agents, skills, workflows |
| **Every subsequent session** | `/onboard` | Session briefing with open PRs, issues, priorities, recent changes |
| **After major changes** | `/calibrate rescan` | Re-scans the project, detects drift, updates recommendations |

The first time you open Claude Code on a new project, run `/calibrate` before anything else. It reads actual source code to understand your architecture, then configures everything to fit. After that, `/onboard` is all you need for day-to-day sessions.

### Cost-aware triage routing

The triage router hook runs on every user prompt. It injects a routing table that tells Opus (the orchestrator) to delegate to cheaper agents first:

```
You type a message
    |
triage-router.sh injects routing table
    |
Opus reads the table and uses the SPEED test:
  S - Scope: How many files?
  P - Project: Needs CLAUDE.md context?
  E - Expertise: Domain-specific?
  E - Effort: Multi-turn workflow?
  D - Dollars: Cheaper model enough?
    |
  Score 0-1 -> Claude Code built-in tools (Read, Grep, Edit)
  Score 2+  -> Toolkit agent or skill
  Score 3+  -> Team orchestration (/planning, /implement)
```

Routing examples:

| Request | Route | Cost |
|---------|-------|------|
| "what's in config.py?" | Read tool (built-in) | 0 |
| "find all API routes" | explore-light (Haiku) | 1x |
| "run tests" | ops agent (Haiku) | 1x |
| "fix the auth bug" | python-backend (Sonnet) | 10x |
| "create a PR" | /pr skill | 1x-10x |
| "deploy to staging" | /sre skill | 10x |
| "design the notification system" | architect (Opus) | 60x |

### Common workflows

**Explore the codebase:**
```
> where are the API route handlers?
  [delegates to explore-light -- Haiku, cheap]

> /explore how does authentication work
  [explicit skill invocation]
```

**Plan a feature:**
```
> /planning user-notifications
  [spawns Product Manager + Architect]
  [output: .claude/plans/user-notifications.md]

> /planning user-notifications --gtm
  [adds Design Thinker + GTM Expert to the team]
```

**Implement a feature:**
```
> /implement user-notifications
  [reads plan file, spawns frontend + backend + QA agents]

> /implement user-notifications --frontend-only
  [only the frontend agent]
```

**Ship code:**
```
> /pr
  [runs /qa commit -> stages -> commits -> pushes -> creates PR]
```

**Fix CI failures:**
```
> /ci-fix
  [investigates failure, attempts 3 fix cycles, alerts Discord on exhaustion]
```

**Manage issues:**
```
> /issue Add dark mode support --assign prashanth
> /issue list
> /issue close #42
> /issue remind
```

**Start a session cold:**
```
> hey
  [routes to /onboard -- project briefing, work prioritization]
```

### Project Calibration

`/calibrate` is the comprehensive project-learning skill. It goes far deeper than `/scan` -- reading actual source code to understand architecture patterns, coding conventions, domain language, and testing style. It then recommends and installs the exact MCP servers, agents, skills, and workflows your project needs.

**How `/calibrate`, `/scan`, and `/onboard` relate:**

| Skill | Purpose | Depth | When to use |
|-------|---------|-------|-------------|
| `/scan` | Populates CLAUDE.md with tech stack basics (languages, frameworks, services, test commands) | Surface-level, fast | Quick CLAUDE.md setup, or when you just need the basics |
| `/calibrate` | Deep-learns code patterns + recommends MCP servers + generates custom agents/skills + installs everything | Comprehensive, first-time | First session on a new project, or after major changes |
| `/onboard` | Session briefing with open PRs, issues, priorities, recent changes | Session-level | Every session start after initial calibration |

**What `/calibrate` produces:**

- **`project-profile.md`** -- lives in your project root. A deep profile of your project's architecture, patterns, conventions, and domain language. This is the toolkit's long-term memory of your project.
- **`.claude/knowledge/`** -- a knowledge base directory with pattern files, convention docs, and domain glossaries extracted during calibration. Agents reference this for project-aware behavior. See also `/wiki-knowledge-base` for topic-centric research wikis that complement the project KB.
- **Knowledge graph** -- automatically built from the knowledge base on first session (or when KB files change). Indexes conventions, domain rules, patterns, and vocabulary into a ranked, queryable JSONL graph. Workflows like `/fix` query the graph to get the most relevant KB context for each task instead of loading every file. No setup needed — it auto-builds via the session-bootstrap hook. See [docs/knowledge-graph.md](docs/knowledge-graph.md) for details.
- **MCP server recommendations** -- detects databases, APIs, and services your project uses and recommends matching MCP servers.
- **Custom agents and skills** -- can generate project-specific agents and skills tailored to your codebase.

**Calibration modes:**

```
> /calibrate              # Full calibration (first time)
> /calibrate rescan       # Re-scan after major changes — detect drift, update recommendations
> /calibrate recommend    # Show recommendations without installing (read-only)
> /calibrate status       # Show current calibration state
```

**When to re-calibrate:** Run `/calibrate rescan` after adding a new framework, a new service, a new database, or any significant architectural change. It compares the current project state against the existing profile and shows what changed.

### Browseable Project Wiki

Every skill output -- plans, specs, QA reports, goals, knowledge-base entries, the project profile, topic wikis -- is automatically mirrored as a sibling `.html` file the moment it's written, and rolled up into `.claude/html-index.html`. Open that one file in your browser and you have a searchable, cross-linked wiki of everything the toolkit has produced for this project.

**How to open:**

```
open .claude/html-index.html        # macOS
xdg-open .claude/html-index.html    # Linux
```

**Three tabs:**

- **Overview** -- card grid grouped by kind (plans, specs, goals, KB, QA, wikis), with cross-link chips when a plan/report references a KB file (e.g., `↗ conventions, patterns`).
- **Recent** -- flat chronological table of every HTML artifact, newest first. Date, link, kind, size.
- **Tree** -- collapsible folder hierarchy mirroring `.claude/` on disk. Top-level folders open by default; deeper folders collapse to keep the view scannable.

A search bar across the top filters cards, recent rows, and tree leaves simultaneously, auto-expanding tree folders so matches stay visible.

**What triggers a render:** any `.md` written under `.claude/{plans,specs,qa,reports,.goals,knowledge,wikis}` or `.claude/project-profile.md`. The `post-html-render` hook fires after the tool call, never blocks it, and is idempotent (no diff on re-run).

**Arth Intelligence panel:** if an Arth install is detected at a sibling, sub-, or `~/.arth` path (or `ARTH_HOME` is set), the index surfaces a hero badge linking to the Arth dashboard at `localhost:3000`. When absent, the index is a pure project wiki -- fully project-agnostic.

**Disable:** set `CLAUDE_AGENTS_DISABLE_HTML=1` to skip rendering entirely. For quiet hook output (no console chatter), set `CLAUDE_HTML_QUIET=1`.

### Autonomous Mode (/autopilot)

For hands-off operation. Claude acts like a junior engineer -- picks up issues, implements fixes, runs QA, creates PRs. Only stops for merge approval or when risk is high.

```
/autopilot              # Auto-picks highest priority issue
/autopilot 141          # Start with specific issue
/autopilot --dry-run    # Preview without acting
```

**How it works:**
1. Assesses project state (issues, PRs, git status)
2. Picks the highest priority item
3. Runs a risk pre-flight (scores 0-12 across blast radius, reversibility, confidence, domain sensitivity)
4. Plans, implements, runs QA, creates PR
5. **Stops for human merge approval** (mandatory)
6. After merge, loops back to pick up the next item

**When it stops automatically:**
- PR ready for merge (always)
- Risk score >= 9 (auth, billing, migrations, infra)
- Confidence below 50%
- QA fails after 2 fix attempts
- Scope grew beyond plan

**Exiting autopilot:**
Say "stop", "pause", or give a specific instruction. State is saved -- resume with `/autopilot`.

---

## 6. Skill Reference

Skills are invoked with `/name` in Claude Code. The portable skills below ship with the toolkit (consulting/Prime bundle skills are listed separately at the end).

### Core Skills

| Skill | Usage | Description |
|-------|-------|-------------|
| `/calibrate` | `/calibrate [rescan\|recommend\|status]` | Deep-learn project, recommend + install MCP servers, agents, skills, workflows |
| `/onboard` | `/onboard` | Session onboarding: project briefing, state detection (greenfield vs brownfield), work prioritization |
| `/welcome` | `/welcome` | Role-aware welcome menu for non-engineers — intent-based entry point instead of a blank terminal |
| `/wizard` | `/wizard <role> <step>` | Guided step-by-step workflows for non-engineers. Role-based flows for common tasks |
| `/explore` | `/explore <query>` | Fast codebase search using the explore-light agent (Haiku). Cheap exploration |
| `/scan` | `/scan [section]` | Scan codebase and auto-populate CLAUDE.md with project context (services, ports, test commands, infra) |
| `/sync` | `/sync` | Pull latest toolkit and re-sync symlinks. Also: `/sync status`, `/sync push <path>` (contribute back) |
| `/setup` | `/setup <module>` | Bootstrap a project from empty repo to deployed app. Modular — full or targeted |
| `/templates` | `/templates <type> <topic>` | Generate structured deliverables from templates |

### Development Skills

| Skill | Usage | Description |
|-------|-------|-------------|
| `/planning` | `/planning <feature> [--no-design] [--gtm]` | Phase 1: PM writes the PRD (user stories, edge cases, success criteria), architect drops a feasibility note. Generates a design spec HTML with user journey flow diagrams by default (skip with `--no-design`). Output: `.claude/specs/<feature>.md` + `<feature>-design.html`. Review, then run `/implementation-plan`. |
| `/implementation-plan` | `/implementation-plan <feature> [--fast\|--lite\|--full] [--design] [--gtm]` | Phase 2: read the reviewed PRD and run the architecture debate (PM + Architect + Devil's Advocate). Output: `.claude/plans/<feature>.md`, consumed by `/implement` |
| `/implement` | `/implement <feature> [--frontend-only] [--backend-only]` | Spawn implementation team from a plan file. Reads `.claude/plans/<feature>.md`, spawns backend/frontend/QA agents based on plan layers |
| `/fix` | `/fix <description\|#issue> [--severity critical\|high\|medium] [--hotfix]` | Formal bug fix pipeline: root cause analysis, scope lock, behavior contract, differential testing, regression proof |
| `/perf` | `/perf <scope> [--backend-only] [--frontend-only] [--audit-only] [--deep]` | Cross-functional performance optimization pass |
| `/tech-debt` | `/tech-debt` | Survey, prioritize, and propose plans for technical debt |
| `/precheck` | `/precheck` | Local CI in 30s — catches failures before push |
| `/pr` | `/pr` | Full pre-merge workflow: run `/qa commit` -> stage -> commit -> push -> create PR -> post-merge cleanup. Never pushes to main |
| `/ship` | `/ship` | One-shot commit + push + PR shortcut |
| `/share` | `/share <plan-name> [--format md\|slack\|twitter]` | Format plans/strategies for sharing — adds attribution, cleans sensitive info |
| `/review-pr` | `/review-pr <#N\|branch> [--type bug\|feature]` | Differentiated PR review — scope compliance, regression tests, behavior contract |
| `/revert-check` | `/revert-check` | Detect accidental reverts of recently-merged PRs in the working tree before commit |
| `/issue` | `/issue <title>`, `/issue close #N`, `/issue list`, `/issue remind` | GitHub issue management: create, close, list open, remind on stale issues |
| `/docs` | `/docs <audit\|write\|check>` | Audit and generate documentation for skills, agents, and hooks |

### Quality Skills

| Skill | Usage | Description |
|-------|-------|-------------|
| `/qa` | `/qa`, `/qa full`, `/qa staging`, `/qa prod` | QA checks at different levels. Commit mode: lint + type-check + unit tests. Full: + integration + E2E. Staging/prod: deployed environment checks |
| `/ci-fix` | `/ci-fix [ci\|staging\|prod] [branch]` | Auto-remediate CI, staging, and production failures. 3-attempt retry with investigation. Discord alert on exhaustion |
| `/qa-incident` | `/qa-incident <description>` | Manually create a QA incident in the knowledge base from a known issue |
| `/qa-learn` | `/qa-learn [prune]` | Review QA knowledge base stats, prune stale entries, show learning metrics |

### Compliance Extensions Skills (Shield bundle — opt-in)

The extensions framework loads compliance/security/testing rule packs into the
planning + PR chain when enabled. Four MVP packs ship: `security/baseline`,
`testing/property-based`, `compliance/soc2`, `compliance/hipaa`. Zero overhead
when no packs are opted into. See `extensions/PACK-AUTHORING.md` to author new packs.

| Skill | Usage | Description |
|-------|-------|-------------|
| `/extensions list` | `/extensions list` | Show all packs on disk with enabled/disabled status, version, restrictiveness. Skill: `extensions-list` |
| `/extensions enable` | `/extensions enable <domain>/<name>` | Opt into a pack (e.g., `compliance/hipaa`). Auto-resolves rule conflicts by restrictiveness (LD-3); EC-5 re-enable preserves audit trail. Skill: `extensions-enable` |
| `/extensions disable` | `/extensions disable <pack> "<reason>"` | Mark a pack disabled and archive its evidence report. Skill: `extensions-disable` |
| `/extensions waive` | `/extensions waive <pack>/<RULE-ID> "<reason>"` | Waive a specific rule for this project — appears as `waived` in the next evidence report. Skill: `extensions-waive` |
| `/extensions status` | `/extensions status` | Per-pack status: evidence freshness, waiver counts, conflict log presence. Skill: `extensions-status` |

### Operations Skills

| Skill | Usage | Description |
|-------|-------|-------------|
| `/sre` | `/sre <command>` | SRE operations: `status`, `health`, `logs`, `deploy-check`, `ci`, `sleep`, `wake`, `debug`. Reads infra config from CLAUDE.md |
| `/incident` | `/incident <description>` | Incident triage orchestrator — classifies severity, diagnoses in parallel, routes to /sre, /ci-fix, or /fix |
| `/restart` | `/restart [service]` | Kill and restart local dev servers. Reads service config (ports, commands) from CLAUDE.md |
| `/deploy` | `/deploy <local\|staging\|preview\|testflight-internal> <service>` | Deploy to local or staging environments. Refuses production — those go through review |
| `/deploy-ios` | `/deploy-ios <simulator\|testflight\|appstore> [--device] [--scheme]` | Build and deploy iOS apps to Simulator, TestFlight, or App Store |
| `/discord-ops` | `/discord-ops` | Reference for Discord ChatOps commands and how the system works |

### Automation Skills

| Skill | Usage | Description |
|-------|-------|-------------|
| `/autopilot` | `/autopilot [issue-number]` | Autonomous work loop. Picks up issues, implements, QAs, creates PRs. Stops for merge approval |
| `/autopilot` | `/autopilot --dry-run` | Preview what autopilot would do without doing it |
| `/goal` | `/goal <objective>` | Single-objective fast loop. Drives toward a measurable target with evidence + completion criteria (e.g. "cut homepage LCP to under 2s") |
| `/schedule-routine` | `/schedule-routine [--list] [--delete <name>]` | Set up Claude Code cloud-hosted scheduled routines — cron, GitHub webhook, or API trigger |

### Advanced Skills

| Skill | Usage | Description |
|-------|-------|-------------|
| `/superpowers` | `/superpowers` | Advanced operations -- extended capabilities and power-user workflows |
| `/wiki-knowledge-base` | `/wiki-knowledge-base <init\|ingest\|query\|lint\|status> <topic>` | Build persistent LLM-powered topic wikis for research, competitive analysis, and domain deep-dives. Based on the [LLM Wiki pattern](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f) by Andrej Karpathy. Wikis are auto-discovered by `/planning`, `/fix`, `/implement`, `/review-pr` for domain context. See [Obsidian integration guide](docs/wiki-obsidian-guide.md) for Marp slides, Dataview dashboards, and graph view |
| `/kb-architecture-diagram` | `/kb-architecture-diagram` | Render the project knowledge base as an architecture diagram (Mermaid or DOT/SVG) |
| `/magazine-generator` | `/magazine-generator` | Generate magazine-style writeups from project artifacts |
| `/railway` | `/railway` | Railway-specific operations. Requires `--railway` flag during install. Includes 13 sub-skills: central-station, database, deploy, deployment, domain, environment, metrics, new, projects, railway-docs, service, status, templates |

### Consulting Skills (Prime bundle — opt-in)

Installed only when the `prime` bundle is selected. Aimed at AI-strategy and consulting workflows.

| Skill | Usage | Description |
|-------|-------|-------------|
| `/consulting` | `/consulting <client> [--phase discovery\|assess\|propose\|design\|deliver\|track]` | Run a full AI consulting engagement |
| `/client-discovery` | `/client-discovery <client>` | Client discovery and AI readiness assessment |
| `/market-research` | `/market-research <client> [--focus industry\|competitors\|trends]` | Industry AI adoption, competitor, and trend research |
| `/opportunity-map` | `/opportunity-map <client>` | Map AI opportunities by ROI and effort, recommend target orgs |
| `/solution-architect` | `/solution-architect <client> [--initiative]` | Design AI solutions for consulting engagements |
| `/roi-calculator` | `/roi-calculator <client> [--initiative]` | ROI for AI initiatives with sensitivity analysis |
| `/pitch-generator` | `/pitch-generator <client> [--format proposal\|exec-summary\|deck-outline]` | Generate consulting proposals and pitch documents |
| `/deliverable-builder` | `/deliverable-builder <client> [--type ...]` | Build client-ready consulting deliverables |
| `/engagement-tracker` | `/engagement-tracker <client> [--action status\|update\|milestone]` | Track consulting engagement progress and milestones |

---

## 7. Agent Reference

Agents are specialized AI workers. You do not invoke them directly -- the triage router and skills spawn them automatically based on the task.

### All 18 Agents by Cost Tier

#### Haiku (1x cost) -- cheap, fast

| Agent | Description | Triggered by |
|-------|-------------|-------------|
| `explore-light` | Fast codebase exploration: find files, search code, summarize structure | "find", "search", "where is", "what files" |
| `ops` | Local dev orchestration: git ops, test runs, linting, server restarts | "run tests", "git status", "lint", "restart" |
| `qa-baseline-updater` | Manages test snapshots and golden files for API response validation | QA workflows when baselines need updating |
| `qa-test-promoter` | Converts generated test scenarios that caught real bugs into permanent baseline tests | QA workflows after bug-catching tests |

#### Sonnet (10x cost) -- balanced

| Agent | Description | Triggered by |
|-------|-------------|-------------|
| `frontend` | React/Next.js specialist with design skills. Builds UI components, pages, features | Frontend code changes, `/implement` |
| `python-backend` | Python specialist: FastAPI, Django, Flask with async DB, migrations | Backend code changes, `/implement` |
| `sre` | Deployment, monitoring, incident response for any platform | `/sre`, deploy/infra tasks |
| `qa` | QA orchestrator: testing across backend, frontend, and E2E layers | `/qa`, test validation |
| `qa-domain` | Domain logic validator: state machines, enum consistency, constraint rules | Domain integrity checks |
| `qa-e2e` | E2E test specialist: Playwright browser tests for user workflows | E2E test creation and debugging |
| `qa-challenger` | Adversarial QA: red-teams test plans to find gaps the strategy missed | `/qa`, code review QA |
| `code-reviewer` | Code review against quality, security, and maintainability standards | Code review tasks |
| `design-studio:think` | UX research, user journey mapping, design briefs | Pre-implementation design exploration |
| `design-studio:critique` | Design review using the 4 Lenses framework (Rams, Norman, Vignelli, Spool) | Design review and critique |
| `design-spec-writer` | Writes HTML design spec with horizontal flow diagrams for user journeys, key screens, interaction principles, accessibility, and design system | `/planning` (default) |

#### Opus (60x cost) -- deep reasoning, last resort

| Agent | Description | Triggered by |
|-------|-------------|-------------|
| `architect` | System design: architecture planning, design tradeoffs, execution plans | `/planning`, complex system design |
| `product-manager` | Product strategy: PRDs, roadmaps, prioritization. Synthesizes Cagan, Doshi, Rachitsky methodologies | `/planning`, product specs |
| `gtm-expert` | Go-to-market strategy: launch plans, positioning, viral growth, GTM execution | `/planning --gtm`, launch strategy |
| `design-studio:create` | Design hub: orchestrates design thinking, implementation, and critique into cohesive workflows | Design tasks, UI/UX implementation |

---

## 8. How It Works

### Symlink Architecture

Every portable file is a symlink from your project into `~/.claude-agents/`:

```
your-project/.claude/agents/architect.md  -->  ~/.claude-agents/agents/architect.md
your-project/.claude/skills/planning/     -->  ~/.claude-agents/skills/planning/
your-project/.claude/hooks/triage-router.sh --> ~/.claude-agents/hooks/triage-router.sh
```

Update the toolkit repo once, all projects update. No copying, no drift.

### Auto-Sync (sync-agents.sh)

The `sync-agents.sh` hook runs on every Claude Code `SessionStart` event:

```
Claude Code opens
    |
SessionStart hook fires
    |
sync-agents.sh:
  1. cd ~/.claude-agents && git pull --ff-only
  2. Validate license key (cached 24h)
  3. Load .claude-agents.conf from project
  4. Re-run install.sh --sync-from-config (respects your category selections)
    |
All symlinks updated to latest versions
Project overrides untouched
```

If the repo adds new agents and your config includes the category they belong to, they appear in your project automatically on next session start.

### Config System (.claude-agents.conf)

The config file lives at `.claude/.claude-agents.conf` and records what you have installed:

```bash
INSTALLED_CATEGORIES="core strategy development quality operations hooks guardrails"
INSTALLED_AGENTS="explore-light architect code-reviewer frontend python-backend ops qa sre"
INSTALLED_SKILLS="sync scan planning implement pr issue qa ci-fix restart onboard"
INSTALLED_HOOKS="sync-agents triage-router session-bootstrap pre-bash-guard pre-edit-guard"
INSTALLED_RAILWAY=""
INSTALLED_AT="2026-02-21T11:51:28Z"
SETTINGS_HOOKS_ADDED="sync-agents triage-router session-bootstrap pre-bash-guard"
BACKUP_EXISTS=false
```

The sync hook reads this file to know which categories to sync. If no config exists, sync-agents.sh runs `--generate-config` first, then syncs.

### Triage Router

The triage router is a `UserPromptSubmit` hook that runs on every user message. It outputs a markdown routing table that the Opus orchestrator reads. The table maps request patterns to agents/skills with cost annotations.

The router is config-aware: it reads `.claude-agents.conf` to build the table dynamically, only showing agents and skills you actually have installed. It also auto-discovers project-specific agents and skills (regular files, not symlinks) and adds them to the table.

Static fallback rows cover common patterns (git ops, test runs, CI fixes, deploy). The footer includes the SPEED scoring rubric and routing rules.

### Hook Wiring

Hooks are wired into `.claude/settings.json` automatically during install. The installer uses embedded Python to safely merge hook entries without touching other settings. Each hook has a fingerprint for deduplication.

| Hook Event | Matcher | Hooks |
|------------|---------|-------|
| `SessionStart` | `""` | sync-agents.sh, session-bootstrap.sh |
| `UserPromptSubmit` | `""` | triage-router.sh |
| `PreToolUse` | `"Bash"` | pre-bash-guard.sh |
| `PreToolUse` | `"Task"` | pre-task-context.sh |
| `PreToolUse` | `"Edit"` | pre-edit-guard.sh |
| `PreToolUse` | `"Write"` | pre-edit-guard.sh |
| `PostToolUse` | `"Bash"` | post-test-summary.sh, post-deploy-health.sh |
| `PostToolUse` | `"Edit"` | post-edit-lint.sh |

### Workflow State (Autopilot)

Autopilot persists state in `.claude/.workflow-state.json`. This file tracks the current work item, loop position, and risk assessment. The triage router reads this file to maintain continuity between turns -- if autopilot was active, the router injects context so the next turn picks up where it left off. The `post-git-state.sh` hook detects merges and resets the loop so autopilot advances to the next item.

### All 13 Hooks

| Hook | Event | Purpose |
|------|-------|---------|
| `triage-router.sh` | UserPromptSubmit | Injects cost-aware routing table into every user prompt |
| `session-bootstrap.sh` | SessionStart | Gathers project context, injects a 2-5 line briefing |
| `sync-agents.sh` | SessionStart | Auto-pulls toolkit repo and re-syncs symlinks |
| `pre-bash-guard.sh` | PreToolUse (Bash) | Blocks dangerous commands (rm -rf, drop database, etc.) |
| `pre-edit-guard.sh` | PreToolUse (Edit, Write) | Warns on edits to protected files (migrations, configs) |
| `pre-task-context.sh` | PreToolUse (Task) | Injects CLAUDE.md context into spawned agents (skips Haiku agents for speed) |
| `post-test-summary.sh` | PostToolUse (Bash) | Detects pytest/jest/vitest/playwright output, injects compact summary |
| `post-deploy-health.sh` | PostToolUse (Bash) | Auto-hits health endpoints after deploy commands |
| `post-edit-lint.sh` | PostToolUse (Edit) | Runs linter on edited file, catches errors at point of introduction |
| `post-git-state.sh` | PostToolUse (Bash) | Detects merges, resets autopilot phase for next work item |
| `sync-worktree.sh` | PostToolUse (Bash) | Syncs deployment config across git worktrees |
| `sync-railway-worktree.sh` | PostToolUse (Bash) | Railway-specific worktree config sync |
| `session-start.sh` | SessionStart | Legacy session start hook (superpowers integration) |

---

## 9. Customization

### Override System

Every toolkit file is a symlink. To customize any file for your project:

```bash
# 1. Remove the symlink
rm .claude/agents/architect.md

# 2. Copy the original as a starting point
cp ~/.claude-agents/agents/architect.md .claude/agents/architect.md

# 3. Edit your copy
vim .claude/agents/architect.md
```

Your file is now a **project override** -- a regular file, not a symlink. The installer will skip it on all future syncs. The triage router auto-discovers it and adds it to the routing table.

To revert to the toolkit version:

```bash
rm .claude/agents/architect.md
~/.claude-agents/install.sh .
```

### What to customize (recommended)

| File | Why |
|------|-----|
| `triage-router.sh` | Add project-specific routing patterns |
| `planning/SKILL.md` | Fill in project name, tech stack, stage |
| `implement/SKILL.md` | Fill in project name, stack, directory paths |
| `pr/SKILL.md` | Add CI/CD and deployment specifics |
| `restart/SKILL.md` | Configure your services, ports, start commands |

### What to keep as symlinks (usually)

| File | Why |
|------|-----|
| `architect.md` | Generic system design principles |
| `explore-light.md` | Simple Haiku explorer, no project specifics |
| `product-manager.md` | Generic PM methodology |
| `sync-agents.sh` | Auto-sync logic -- should stay consistent |
| `pre-bash-guard.sh` | Safety guards -- shared across projects |

### Auto-generated agents and skills via /calibrate

`/calibrate` can automatically generate project-specific agents and skills based on what it learns about your codebase. For example, if it detects a complex domain model, it may generate a domain-specific agent. If it finds a recurring workflow pattern, it may generate a skill to automate it. These are created as regular files (not symlinks), so they are project overrides by default -- the installer will never overwrite them.

### Creating a new agent

Create a `.md` file in `.claude/agents/`:

```markdown
---
name: my-agent
description: What this agent does. Used by Claude to decide when to spawn it.
tools: Read, Edit, Write, Bash, Grep, Glob
model: sonnet
---

# My Agent

Instructions for the agent...
```

Key frontmatter fields:

| Field | Values | Required |
|-------|--------|----------|
| `name` | Identifier Claude uses to refer to this agent | Yes |
| `description` | When Claude should spawn this agent (be specific) | Yes |
| `tools` | Comma-separated list of allowed tools | Yes |
| `model` | `haiku` (1x), `sonnet` (10x), `opus` (60x) | Yes |

### Creating a new skill

Create a directory in `.claude/skills/` with a `SKILL.md` file:

```markdown
---
name: my-skill
description: "What this skill does. Usage: /my-skill [args]"
user-invocable: true
arguments: "[args]"
---

# /my-skill

Instructions for the skill...
```

The skill is immediately available as `/my-skill` in Claude Code.

### Contributing back via /sync push

When you create or improve an agent/skill and want to share it with all projects:

```bash
# In Claude Code:
> /sync push .claude/agents/my-new-agent.md
```

This copies the file to `~/.claude-agents/`, adds it to `portable.manifest`, creates a branch, commits, and opens a PR. After merge, all projects get it on next session start.

You can also do it manually:

```bash
# 1. Copy to toolkit repo
cp .claude/agents/my-new-agent.md ~/.claude-agents/agents/

# 2. Add to manifest
echo "agent agents/my-new-agent.md" >> ~/.claude-agents/portable.manifest

# 3. Branch, commit, PR
cd ~/.claude-agents
git checkout -b add/my-new-agent
git add agents/my-new-agent.md portable.manifest
git commit -m "feat: add my-new-agent"
git push -u origin add/my-new-agent
gh pr create --title "Add my-new-agent" --body "New agent from my-project"
```

**Rules for contributing back:**
- Always use a branch + PR -- never push directly to main
- Remove project-specific references (file paths, env vars, service names)
- The symlink in your project is recreated automatically after merge + sync

---

## 10. Multi-Engine Support

The Claude Agents toolkit is designed for Claude Code, but companion tools extend it to other AI editors and team workflows.

### clade -- AI Tool Translator

**clade** translates the Claude Agents toolkit to other AI coding tools: Cursor, Codex, Kiro, and Gemini. It reads your installed agents, skills, and hooks and generates equivalent configurations for each target engine.

```bash
clade sync              # Translate toolkit to all supported engines
clade sync --cursor     # Cursor only
clade sync --codex      # Codex only
```

If `clade` is installed, the installer's completion message shows `clade sync` as a suggested next step.

### arth -- Team Orchestrator

**arth** is a team-level orchestrator that adds a dashboard, project registry, and multi-project management on top of claude-agents. It is designed for teams running the toolkit across multiple repositories.

```bash
arth setup .            # One-shot: toolkit install + multi-engine + dashboard
arth status             # Dashboard: all projects, sync state, agent activity
arth registry           # Manage project registry
```

`arth setup .` is the recommended single command for teams -- it runs the claude-agents installer, sets up clade for multi-engine support, and registers the project in the team dashboard.

If `arth` is installed, the installer's completion message shows `arth setup .` as a suggested next step.

---

## 11. Troubleshooting

### "No license key found"

```bash
~/.claude-agents/install.sh --key ARTH-XXXX-XXXX-XXXX-XXXX
```

### "Invalid license key"

Your key hash is not in `authorized-keys.txt`. Contact your team lead for a valid key.

### Symlinks are broken

```bash
# Check what's broken
~/.claude-agents/install.sh --status .

# Re-sync
~/.claude-agents/install.sh .
```

Broken symlinks mean the toolkit repo was updated and a file was moved or removed. Re-syncing recreates them. If the source file was deleted from the repo, remove the broken symlink manually.

### Claude is not delegating to agents

Verify the triage router hook is in `.claude/settings.json`:

```json
{
  "hooks": {
    "UserPromptSubmit": [
      {
        "matcher": "",
        "hooks": [
          {
            "type": "command",
            "command": "$CLAUDE_PROJECT_DIR/.claude/hooks/triage-router.sh",
            "timeout": 5
          }
        ]
      }
    ]
  }
}
```

If missing, re-run the installer:

```bash
~/.claude-agents/install.sh --setup .
```

### Auto-sync is not running

Verify the SessionStart hook is in `.claude/settings.json`:

```json
{
  "hooks": {
    "SessionStart": [
      {
        "matcher": "",
        "hooks": [
          {
            "type": "command",
            "command": "bash -c 'export HOME=$(eval echo ~$(id -un)); [ -x \"$HOME/.claude-agents/hooks/sync-agents.sh\" ] && \"$HOME/.claude-agents/hooks/sync-agents.sh\" || true'",
            "timeout": 30
          }
        ]
      }
    ]
  }
}
```

> **Why not just `$HOME`?** Claude Desktop runs Claude Code in a sandboxed environment where `$HOME` resolves to `/root/` instead of your actual home directory. The `eval echo ~$(id -un)` pattern resolves the real home directory from the OS user database regardless of what `$HOME` is set to. The `|| true` ensures it skips gracefully if claude-agents isn't installed.

### Claude Desktop gets stuck on session start

**Symptom:** `/bin/sh: 1: /root/.claude-agents/hooks/sync-agents.sh: not found`

**Cause:** Claude Desktop's sandbox sets `$HOME=/root/` instead of your real home directory. If the SessionStart hook uses `$HOME` directly, the path won't resolve.

**Fix:** Update the SessionStart hook command in your project's `.claude/settings.json` to use the portable version:

```json
"command": "bash -c 'export HOME=$(eval echo ~$(id -un)); [ -x \"$HOME/.claude-agents/hooks/sync-agents.sh\" ] && \"$HOME/.claude-agents/hooks/sync-agents.sh\" || true'"
```

This works in:
- **Terminal (macOS/Linux):** `id -un` returns your username, `~username` resolves correctly
- **Claude Desktop (sandbox):** `id -un` returns the sandbox user, `~user` resolves from the OS user database (not `$HOME`)
- **New machines:** If claude-agents isn't installed, `|| true` skips gracefully — no crash

### Skills are not showing up

Check three things:

1. **Symlink exists:** `ls -la .claude/skills/my-skill`
2. **SKILL.md has proper frontmatter:** must include `user-invocable: true`
3. **Restart Claude Code** after adding new skills

### Agent teams are not working

Verify `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS` is set:

```json
{
  "env": {
    "CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS": "1"
  }
}
```

### I want to undo everything

```bash
~/.claude-agents/install.sh --uninstall .
```

This removes all toolkit symlinks, restores backed-up `settings.json` and `.gitignore`, removes the config file and backup directory. Your project-specific files (overrides, project-only files) are untouched.

### I want to see what changed in the toolkit

```bash
cd ~/.claude-agents
git log --oneline -10
git diff HEAD~1
```

### Hooks are running slowly

Each hook has a timeout configured in `settings.json`. If a hook times out, Claude Code skips it silently. Check for:

- Network issues (sync-agents.sh does `git pull`)
- Missing `python3` (several hooks use it for JSON parsing)
- Large CLAUDE.md files (pre-task-context.sh injects it into spawned agents)

### Config is out of sync

If your `.claude-agents.conf` does not reflect reality:

```bash
# Regenerate from what actually exists
~/.claude-agents/install.sh --generate-config .

# Then sync
~/.claude-agents/install.sh .
```

---

## Admin: Managing License Keys

This section is for repo admins who need to generate and distribute license keys to team members.

### How license keys work

- Keys use the format `ARTH-XXXX-XXXX-XXXX-XXXX` (alphanumeric segments)
- Only the SHA-256 **hash** of the key is stored in the repo (`authorized-keys.txt`)
- The plaintext key is never committed — you generate it, share it privately, and only the hash goes into git
- Validation is offline — no network call, just a local hash check

### Generate a new key for a team member

```bash
# 1. Generate the key
KEY="ARTH-$(uuidgen | tr -d '-' | head -c 4 | tr '[:lower:]' '[:upper:]')-$(uuidgen | tr -d '-' | head -c 4 | tr '[:lower:]' '[:upper:]')-$(uuidgen | tr -d '-' | head -c 4 | tr '[:lower:]' '[:upper:]')-$(uuidgen | tr -d '-' | head -c 4 | tr '[:lower:]' '[:upper:]')"
echo "Key to share: $KEY"

# 2. Hash it
HASH=$(echo -n "$KEY" | shasum -a 256 | awk '{print $1}')
echo "Hash to commit: $HASH"

# 3. Add the hash to authorized-keys.txt
echo "# teammate-name" >> ~/.claude-agents/authorized-keys.txt
echo "$HASH" >> ~/.claude-agents/authorized-keys.txt

# 4. Commit and push
cd ~/.claude-agents
git add authorized-keys.txt
git commit -m "feat: add license key for teammate-name"
git push origin main
```

### Share with the team member

Send them these instructions privately (Slack DM, email, etc.):

```
# 1. Clone the toolkit (first time only)
git clone https://github.com/ArthTech-AI/arth-sarathi.git ~/.claude-agents

# 2. Store your license key
~/.claude-agents/install.sh --key ARTH-XXXX-XXXX-XXXX-XXXX

# 3. Install into your project
~/.claude-agents/install.sh /path/to/project
```

Replace `ARTH-XXXX-XXXX-XXXX-XXXX` with the actual key you generated.

### If a team member already has the toolkit installed

They only need to update their remote and re-key:

```bash
cd ~/.claude-agents
git remote set-url origin https://github.com/ArthTech-AI/arth-sarathi.git
git pull origin main
~/.claude-agents/install.sh --key ARTH-XXXX-XXXX-XXXX-XXXX
```

Everything else (symlinks, hooks, project configs) stays intact.

### Revoking a key

Remove the hash line from `authorized-keys.txt`, commit, and push. The key stops working on the team member's next session start (when `sync-agents.sh` pulls the latest repo).

---

## Quick Reference Card

```
INSTALL:
  install.sh --key KEY              Store license
  install.sh --init .               New project (greenfield)
  install.sh --setup .              Interactive category picker
  install.sh .                      Sync (auto-detects project state)
  install.sh --railway .            Add Railway skills
  install.sh --categories c1,c2 .   Non-interactive category install
  install.sh --json-output .        Machine-readable JSON summary
  install.sh --status .             Check status
  install.sh --assess .             Brownfield analysis (read-only)
  install.sh --upgrade .            Brownfield upgrade (interactive)
  install.sh --convert .            Migrate copies to symlinks
  install.sh --generate-config .    Derive config from existing files
  install.sh --uninstall .          Clean removal

SKILLS:
  /calibrate [rescan]               Deep-learn project + install recommendations
  /autopilot [issue]                Autonomous work loop (implement + QA + PR)
  /onboard                          Session briefing + priorities
  /explore <query>                  Search codebase (Haiku, cheap)
  /scan [section]                   Auto-populate CLAUDE.md
  /sync                             Pull + re-sync toolkit
  /planning <feature> [--design]    Plan a feature (team)
  /implement <feature>              Build from plan (team)
  /pr                               QA + PR + post-merge
  /issue <title>                    GitHub issue management
  /qa [full|staging|prod]           QA checks
  /ci-fix [ci|staging|prod]         Fix CI failures (3 retries)
  /qa-incident <desc>               Log QA incident
  /qa-learn [prune]                 QA knowledge base
  /sre <cmd>                        SRE operations
  /restart [service]                Restart dev servers
  /discord-ops                      Discord ChatOps reference
  /wiki-knowledge-base <cmd> <topic> Topic wiki (research, analysis)
  knowledge-graph                   Auto-built KB index (no slash cmd — runs automatically)
  /superpowers                      Advanced operations
  /railway                          Railway ops (needs --railway)

INTERNAL (toolkit dev — not in customer plugins):
  /register <path> external|internal  Register/promote a skill or agent
  /repo-map [docs|install|dont]       Canonical repo architecture map
                                      — print before editing anything cross-repo
  /sync                               Pull latest toolkit updates

COST TIERS:
  Haiku  (1x)   explore-light, ops, qa-baseline-updater, qa-test-promoter
  Sonnet (10x)  frontend, python-backend, sre, qa (5), code-reviewer, design-studio (2)
  Opus   (60x)  architect, product-manager, gtm-expert, design-studio:create

OVERRIDE:
  rm .claude/agents/X.md             Delete symlink
  cp ~/.claude-agents/agents/X.md .  Copy + edit
  (future syncs skip your override)
```
