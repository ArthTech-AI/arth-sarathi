# claude-agents Observability

OpenTelemetry workflow tracing for claude-agents. Emits spans for sessions,
agent spawns, task lifecycle events, and skill invocations.

## Quick Start

**Easiest: Run `/otel-setup`**

```
/otel-setup
```

This interactive skill sets up local Arth Intelligence via Docker — pulls the image, starts engine + dashboard + Postgres, and configures all env vars automatically. Requires Docker Desktop + the **sentinel** plugin or the `observability` install category.

### Manual Setup (Local Collector)

**Step 1: Start the collector**

```bash
observability/start.sh
```

This generates a random Grafana admin password in `observability/.env` (mode 600, gitignored, never printed) on first run, then starts the stack through the start gate (`skills/otel-setup/compose-loopback.py up`, which refuses anything published beyond `127.0.0.1`). It starts `grafana/otel-lgtm` — a single container with Grafana + Tempo + OTel Collector.

All three ports (3000 Grafana, 4317/4318 OTLP) are bound to `127.0.0.1` only. Anonymous access is off. Log in as `admin` with the password from `grep GF_SECURITY_ADMIN_PASSWORD observability/.env`. Grafana itself applies that variable only when its database is first created, so when `start.sh` generates a new password and the `otel_data` volume already exists (an older install, or a deleted `.env`), it writes the new password into the existing database and tells you it changed. To do that by hand: `grep GF_SECURITY_ADMIN_PASSWORD observability/.env | cut -d= -f2- | docker exec -i -e GF_PATHS_DATA=/data/grafana/data claude-agents-otel /otel-lgtm/grafana/bin/grafana cli --homepath /otel-lgtm/grafana admin reset-admin-password --password-from-stdin` (without `GF_PATHS_DATA` it resets a different, unused database). Keep the stack off the LAN.

**Step 2: Install the observability hook**

```bash
~/.claude-agents/install.sh --categories observability
```

Or add `observability` to your existing categories in `.claude-agents.conf`:

```
INSTALLED_CATEGORIES="core development quality observability"
```

**Step 3: Start a Claude Code session and run any skill**

```
/planning add observability to the toolkit
```

**Step 4: View traces in Grafana**

Open http://localhost:3000 (user `admin`, password from `observability/.env`) → Explore → select **Tempo** datasource.

Search by `service.name = "claude-agents"` or filter by `session.id`.

## Configuration

| Environment Variable | Default | Description |
|---------------------|---------|-------------|
| `OTEL_EXPORTER_OTLP_ENDPOINT` | `http://localhost:4318` | OTLP HTTP endpoint (no trailing slash) |
| `OTEL_EXPORTER_OTLP_HEADERS` | (unset) | Auth headers as `key=value,key2=value2` (e.g., `Authorization=Bearer tok123`) |
| `OTEL_DISABLED` | (unset) | Set to `true` to disable all telemetry |
| `OTEL_DIR` | `/tmp/claude-agents-otel` | Temp directory for session state files |

Set in your shell profile or `.env`:

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
```

## Supported Events

| Claude Code Event | Span Name | Key Attributes |
|------------------|-----------|----------------|
| SessionStart | `session.start` | `session.id`, `session.project_dir` |
| UserPromptSubmit | `user.prompt` | `skill.name`, `user.prompt_teaser` |
| SubagentStart | `agent.start` | `agent.name`, `agent.type`, `agent.cost_tier` |
| SubagentStop | `agent.stop` | `agent.name`, `agent.duration_ms` |
| TaskCreated | `task.created` | `task.subject`, `task.id` |
| TaskCompleted | `task.completed` | `task.subject`, `task.id` |
| Stop | `session.response` | `output.teaser` |
| PreToolUse | `tool.pre_use` | `tool.name`, `tool.input_summary` |
| PostToolUse | `tool.use` | `tool.name`, `tool.input_summary`, `tool.output_summary` |
| PostToolUseFailure | `tool.failure` | `tool.name`, `error`, `is_interrupt` (status: ERROR) |
| PermissionDenied | `permission.denied` | `tool.name`, `permission.reason` (status: ERROR) |
| PermissionRequest | `permission.request` | `tool.name`, `tool.input_summary` |
| StopFailure | `session.stop_failure` | all available fields (status: ERROR) |
| PreCompact | `context.pre_compact` | `session.id` |
| PostCompact | `context.post_compact` | `session.id` |
| InstructionsLoaded | `instructions.loaded` | `instructions.file_path`, `instructions.type`, `instructions.count` |
| TeammateIdle | `agent.idle` | `session.id` |
| Notification | `notification` | `notification.message`, `notification.type` |
| CwdChanged | `cwd.changed` | `session.id` |
| WorktreeCreate | `worktree.create` | `session.id` |
| WorktreeRemove | `worktree.remove` | `session.id` |
| SessionEnd | `session.end` | `session.duration_ms`, `session.task_count`, `session.agent_count`, `workflow.round`, `workflow.phase` |

## Semantic Enrichment

At `SessionEnd`, the hook reads all spans from the session and infers:

- `skill.name` — from `/skill-name` pattern in user prompt
- `workflow.round` — from task subjects containing "Round N"
- `workflow.phase` — from task subject keywords (spec_generation, scope_debate, feasibility, plan_finalization, codebase_scan)

## Remote Collectors

Point at any OTLP-compatible backend:

```bash
# Honeycomb
export OTEL_EXPORTER_OTLP_ENDPOINT=https://api.honeycomb.io
export OTEL_EXPORTER_OTLP_HEADERS="x-honeycomb-team=YOUR_API_KEY"

# Jaeger
export OTEL_EXPORTER_OTLP_ENDPOINT=http://jaeger:4318

# Datadog
export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
export OTEL_EXPORTER_OTLP_HEADERS="DD-API-KEY=YOUR_KEY"
```

Headers are automatically passed on every span emission via `OTEL_EXPORTER_OTLP_HEADERS`.

## Arth Intelligence (project-specific dashboard)

Arth Intelligence is a companion project at `~/ArthAI/arth` that ingests OTLP
traces natively and visualizes them as a session timeline (minimap + swimlanes +
per-span detail). It complements raw OTLP with post-session JSONL parsing to fill
gaps the hook can't capture (full prompt/response bodies, subagent internals,
accurate token counts).

### One-shot connect

```bash
# 1. Start Arth (in a separate terminal)
cd ~/ArthAI/arth && pnpm db:up && pnpm dev

# 2. Connect any Claude Code project to Arth
~/.claude-agents/scripts/install-arth-otel.sh ~/projects/shop

# 3. Open Claude Code in that project (the installer wrote the env file)
cd ~/projects/shop && source .claude/.arth-otel.env && claude

# 4. Dashboard: http://localhost:3000
```

The installer is idempotent: symlinks `otel-telemetry.sh` into the target's
`.claude/hooks/`, merges all 22 hook-defs entries into its `.claude/settings.json`,
registers the project with Arth, backfills historical sessions from
`~/.claude/projects/<slug>/*.jsonl`, and writes a sourceable env file at
`.claude/.arth-otel.env`.

### Architecture

```
Claude Code session
  │
  │  otel-telemetry.sh (hook)  ──OTLP/HTTP JSON──▶  arth engine :4319  ──▶  Postgres
  │                                                       │                    │
  │  ~/.claude/projects/<slug>/*.jsonl                    │                    │
  └──────────── parser (arth engine) ─────────────────────┘                    │
                                                                               ▼
                                                         dashboard :3000  ◀─── traces + spans
                                                         /traces/[traceId]
```

The OTLP hook and the JSONL parser upsert into the same `traces` + `spans`
tables by `(trace_id, span_id)`. The dashboard renders the union ordered by
start time — one coherent timeline per session.

### Data sources (what each contributes)

| Source | Provides | Timing |
|---|---|---|
| `otel-telemetry.sh` hook | session.*, user.prompt, agent.*, task.*, tool.*, permission.* spans with precise timestamps | live during session |
| `parsers/claude-code-parser.ts` (arth) | full prompt/response bodies, reasoning between turns, subagent internals, elicitation outcomes | at session end / on backfill |
| `CLAUDE_CODE_ENABLE_TELEMETRY=1` (Claude Code native OTEL) | per-turn token counts, cost tier | live during session, same collector |

### Fallback: emit to Grafana + Arth simultaneously

OTLP fan-out is trivial — set `OTEL_EXPORTER_OTLP_ENDPOINT` to whichever
collector you want for a given session, or run the local Grafana stack AND Arth
on different ports and switch between them per-project by sourcing different
env files.

## Team Setup

For teams sharing a collector, each developer configures:

```bash
# In your shell profile (~/.zshrc or ~/.bashrc)
export OTEL_EXPORTER_OTLP_ENDPOINT=https://your-collector.example.com
export OTEL_EXPORTER_OTLP_HEADERS="Authorization=Bearer YOUR_TEAM_TOKEN"
```

Each developer's traces are attributed via `session.id` (unique per session) and
`session.project_dir` (project path). No additional user identity config is needed
for a small team — filter traces by project directory to see a specific developer's work.

For larger teams, set `ARTH_USER_ID` in your shell profile for explicit user attribution:

```bash
export ARTH_USER_ID="prashant"  # shown in trace attributes as user.id
```

## Claude Code Native Metrics (Cost, Tokens, PRs, LOC)

Claude Code has built-in OTEL support that emits **metrics, events, and traces** for
cost, token usage, PRs, commits, and lines of code. These complement the toolkit-specific
spans emitted by our hook.

### Enable Native Metrics

Add to your shell profile (`~/.zshrc` or `~/.bashrc`):

```bash
# Enable Claude Code's built-in OTEL telemetry
export CLAUDE_CODE_ENABLE_TELEMETRY=1

# Point all signals at the same collector as our hook
export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
export OTEL_METRICS_EXPORTER=otlp
export OTEL_LOGS_EXPORTER=otlp
export OTEL_TRACES_EXPORTER=otlp
```

Then start the local Grafana stack (`observability/start.sh`).

### What Native Metrics You Get

**Counters (in Grafana → Explore → Mimir datasource):**

| Metric | Description |
|--------|-------------|
| `claude_code.cost.usage` | USD per API request (with `model` attribute) |
| `claude_code.token.usage` | Tokens by type: input, output, cacheRead, cacheCreation |
| `claude_code.session.count` | Sessions started |
| `claude_code.pull_request.count` | PRs created |
| `claude_code.commit.count` | Commits created |
| `claude_code.lines_of_code.count` | Lines added/removed (with `type` attribute) |
| `claude_code.code_edit_tool.decision` | Edit accept/reject |

**Events (in Grafana → Explore → Loki datasource):**

| Event | Key Fields |
|-------|-----------|
| `claude_code.api_request` | `cost_usd`, `model`, `input_tokens`, `output_tokens`, `cache_read_tokens`, `duration_ms` |
| `claude_code.tool_result` | `tool_name`, `success`, `duration_ms`, `error` |
| `claude_code.user_prompt` | `prompt_length` (content with opt-in) |

### Privacy Controls

Native telemetry redacts sensitive data by default:

| Setting | What It Does |
|---------|-------------|
| `OTEL_LOG_USER_PROMPTS=1` | Include prompt content in events (off by default) |
| `OTEL_LOG_TOOL_DETAILS=1` | Include tool parameters (bash commands, file paths) |
| `OTEL_LOG_TOOL_CONTENT=1` | Include tool output in traces (60KB max per span) |

### What Goes Where in Grafana

| Grafana Datasource | What You'll See |
|-------------------|-----------------|
| **Tempo** (traces) | Session traces from our hook — skill invocations, agent spawns, tool calls, workflow phases |
| **Mimir** (metrics) | Claude Code native counters — cost, tokens, PRs, commits, LOC |
| **Loki** (logs) | Claude Code native events — per-request cost, tool results, prompts |

### Combined View: Native + Toolkit

With both enabled, you get the full picture:

```
Native metrics (Claude Code):          Our hook (claude-agents):
  ├── cost per session                    ├── which skills were invoked
  ├── tokens used (input/output)          ├── which agents spawned (+ cost tier)
  ├── PRs created                         ├── workflow phases (spec → debate → plan)
  ├── commits created                     ├── tool attempts + failures
  ├── lines of code changed               ├── permission denials
  └── model per request                   ├── context compactions
                                          ├── guard rail blocks
                                          └── prompt classification (skill/freeform/command)
```

### Quick Test: Verify Native Metrics Are Flowing

```bash
# 1. Start collector
observability/start.sh

# 2. Start a Claude Code session (with native OTEL enabled)
CLAUDE_CODE_ENABLE_TELEMETRY=1 \
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318 \
OTEL_METRICS_EXPORTER=otlp \
claude

# 3. Run a few commands, then check Grafana
open http://localhost:3000
# → Explore → Mimir → query: claude_code_cost_usage
# → Explore → Loki → query: {service_name="claude-code"}
# → Explore → Tempo → query: service.name = "claude-agents"
```

## Fail-Silent Behavior

The hook is designed to never block workflow execution:

| Condition | Behavior | Overhead |
|-----------|----------|---------|
| `OTEL_DISABLED=true` | exit 0 immediately | <1ms |
| python3 not found | exit 0 immediately | <1ms |
| Collector unreachable at SessionStart | No endpoint_ok file; all subsequent hooks skip | <1s (one-time) |
| Collector reachable | Background emission (fire-and-forget) | <10ms per event |
| python3 emission error | Silently ignored | 0ms additional |

## Known Limitations

These are Claude Code platform constraints — not fixable by the hook:

| What's missing | Why | Workaround |
|---------------|-----|------------|
| User answers to skill questions (real-time) | AskUserQuestion doesn't fire UserPromptSubmit | Backfilled at session end from transcript |
| Claude's mid-turn reasoning (real-time) | Stop event only fires at turn boundaries | Backfilled at session end from transcript |
| Token counts per agent | Not exposed to hooks | Enable native OTEL (`CLAUDE_CODE_ENABLE_TELEMETRY=1`) for `claude_code.token.usage` per request |
| Cost per session | Not exposed to hooks | Enable native OTEL for `claude_code.cost.usage` per request |
| Model/cost tier per agent | SubagentStart doesn't include model name | Enable native OTEL for `model` attribute on `claude_code.api_request` events |
| PRs created / commits | No hook event for git operations | Enable native OTEL for `claude_code.pull_request.count` and `claude_code.commit.count` |
| Lines of code changed | Not exposed to hooks | Enable native OTEL for `claude_code.lines_of_code.count` |
| Inter-agent messages (SendMessage) | No hook event for agent-to-agent messages | None |

Backfilled spans (user answers, assistant messages, prompt stats) appear in the trace **after the session ends**, not in real-time.

## Stopping the Collector

```bash
cd observability && docker compose down
```

Data is persisted in the `otel_data` Docker volume. To clear all data:

```bash
docker compose down -v
```
