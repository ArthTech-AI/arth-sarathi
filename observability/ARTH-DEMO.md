# Arth Intelligence Demo — End-to-End Runbook

Connect any Claude Code project to Arth Intelligence and see every session
visualized as a waterfall. This doc is the single source of truth for running
the demo from a clean machine.

## What you'll see

After setup, `http://localhost:3000/traces/<traceId>` shows:
- A minimap strip across the top (color-coded span density)
- Swimlanes grouped by Session / User / Agent / Task / Tool / Permission
- Hover any span for skill / tool / duration tooltip
- Click to expand full attribute detail
- Stats tiles: duration, span count, cost, outcome + sparkline

Data is merged from three sources into one timeline:

| Source | Contributes | When |
|---|---|---|
| OTEL hook (`hooks/otel-telemetry.sh`) | tool, agent, task, session, permission spans | Live during session + buffered on disk |
| Claude Code JSONL (`~/.claude/projects/<slug>/*.jsonl`) | full prompts, full responses, reasoning between turns | At session end, via backfill |
| Claude Code native OTEL (`CLAUDE_CODE_ENABLE_TELEMETRY=1`) | per-turn token counts, cost tier | Live, same OTLP endpoint |

## Prerequisites

- macOS or Linux with Docker
- `pnpm` (`npm install -g pnpm@9` if missing)
- Node 22+
- claude-agents toolkit installed at `~/.claude-agents`
- arth repo cloned at `~/ArthAI/arth`

## Step 1 — Start arth

```bash
cd ~/ArthAI/arth
git checkout feat/otlp-ingestion-loader    # or main once merged
pnpm install
pnpm db:up                                   # Postgres on :5433
pnpm --filter engine db:push                 # apply traces + spans schema
pnpm dev                                     # engine :4319 + dashboard :3000
```

**Verify it's really arth (not the spike):**
```bash
curl -s http://localhost:4319/api/health     # should return {"ok":true}
curl -s http://localhost:4319/api/projects   # should return []
```

If you see `{}` on every path, the spike is still running. Kill it:
```bash
lsof -i :4319                                # find the node PID
kill <pid>
```
Then start the real engine (`pnpm dev`).

## Step 2 — Connect your project to Arth

Use any Claude Code project. This walkthrough uses `~/projects/shop`:

```bash
~/.claude-agents/scripts/install-arth-otel.sh ~/projects/shop
```

What that does (idempotent — safe to re-run):
1. Preflight check: arth reachable, `/api/projects` returns 2xx
2. Symlinks `otel-telemetry.sh` → `shop/.claude/hooks/`
3. Merges all 22 OTEL hook-defs into `shop/.claude/settings.json`
4. Writes `shop/.claude/.arth-otel.env` with the right `OTEL_EXPORTER_OTLP_ENDPOINT`
5. Registers shop with arth via `POST /api/projects`
6. Backfills historical JSONL sessions from `~/.claude/projects/-Users-.../` into arth

Flags:
- `--dry-run` — preview without writing
- `--no-backfill` — skip historical JSONL import
- `--endpoint http://...` — override arth URL

## Step 3 — Backfill what's already captured

If you've been running Claude sessions with the hook enabled for a while, there's
already data sitting on disk. Drain it into arth in one shot:

```bash
cd ~/ArthAI/arth
pnpm --filter engine backfill:otel
```

This ingests from two local sources:
- `~/ArthAI/arth/spike/captured/*.json` — legacy OTLP payloads captured by the spike
- `/tmp/claude-agents-otel/*/spans.jsonl` — the hook's local span buffer (primary source — most reliable)

Both merge into the same `traces` + `spans` tables keyed by `(trace_id, span_id)`.
Re-running is idempotent (`ON CONFLICT DO NOTHING` for spans).

## Step 4 — Run a live Claude Code session

```bash
cd ~/projects/shop
source .claude/.arth-otel.env         # sets OTEL_EXPORTER_OTLP_ENDPOINT + resource attrs
claude                                 # or claude-code — your installed CLI
```

Ask Claude to do something — a small task is fine:

> "List the files in this project and summarize the tech stack."

Spans write to `/tmp/claude-agents-otel/<session-id>/spans.jsonl` in real time.
They also stream to `http://localhost:4319/v1/traces` (live OTLP emission).

**Known issue** — the hook's background OTLP HTTP emission can drop bodies
intermittently. The local `spans.jsonl` buffer is the reliable source.
After each session, re-run the backfill to pick up any dropped spans:

```bash
cd ~/ArthAI/arth && pnpm --filter engine backfill:otel
```

(Until the hook emission is hardened, treat live streaming as best-effort and
backfill as authoritative.)

## Step 5 — Open the dashboard

```bash
open http://localhost:3000                  # hub
```

- Hub page shows all projects with session count + cost.
- Click shop → `/projects/<id>/sessions` → list of sessions.
- Click any session → `/traces/<traceId>` → full waterfall.

## Troubleshooting

### "Nothing shows up in the dashboard"

1. Is arth actually running?
   ```bash
   curl -sS http://localhost:4319/api/health
   curl -sS http://localhost:4319/api/projects | head -c 200
   ```
   If you get `{}` everywhere, it's the spike, not the real engine. See Step 1.

2. Is the hook registered in your project?
   ```bash
   ls -la ~/projects/shop/.claude/hooks/otel-telemetry.sh
   # should be a symlink → ~/.claude-agents/hooks/otel-telemetry.sh
   ```
   If missing, re-run `install-arth-otel.sh`.

3. Is the env sourced in your session?
   ```bash
   env | grep OTEL_
   # should show OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4319
   ```
   If missing, `source .claude/.arth-otel.env` before launching `claude`.

4. Is the hook actually emitting?
   ```bash
   ls /tmp/claude-agents-otel/ | head -5
   # should show session dirs (UUIDs)
   cat /tmp/claude-agents-otel/<any-dir>/spans.jsonl | head -3
   # should show real span records
   ```
   If no session dirs, the hook never fired — check `.claude/settings.json` has
   the 22 otel-telemetry hook entries (or re-run the installer).

5. Is arth ingesting?
   ```bash
   curl -sS http://localhost:4319/api/traces | python3 -m json.tool | head -20
   ```
   If `[]`, either no spans have been POSTed successfully, or the backfill
   wasn't run. Run `pnpm --filter engine backfill:otel` to import local data.

### "I see sessions but no span data"

Some sessions have empty span lists because `/api/traces` aggregates faster
than span inserts complete. Refresh after a few seconds. If still empty,
the specific trace_id may have only had a reachability-check POST (empty
OTLP body) reach the server — the real spans were dropped by the hook's
background emission. Run backfill to recover from `spans.jsonl`.

### "Dashboard shows no projects"

Arth's `GET /api/projects` derives from `POST /api/projects` registrations
AND from spans ingested with `project.cwd` resource attribute. If you haven't
run `install-arth-otel.sh` for a project, and none of its spans are ingested
yet, the dashboard won't know about it. Re-run the installer — it registers
explicitly.

### "I want to disable the hook temporarily"

```bash
export OTEL_DISABLED=true               # hook exits 0 immediately on every event
# or
unset OTEL_EXPORTER_OTLP_ENDPOINT        # hook emits to default localhost:4318 (Grafana)
```

## Data flow diagram

```
Claude Code session in ~/projects/shop
  │
  ├── writes session log → ~/.claude/projects/-Users-.../*.jsonl
  │                             │
  │                             ▼
  │                        (Step 3: backfill:otel reads this)
  │                             │
  │                             ▼
  └── fires hook on every event
       │
       ├── writes span → /tmp/claude-agents-otel/<id>/spans.jsonl  (reliable)
       │                      │
       │                      ▼
       │                 (Step 3: backfill:otel reads this too)
       │                      │
       └── POSTs OTLP → arth engine :4319/v1/traces                  (live — flaky)
                              │
                              ▼
                         Postgres (traces + spans tables)
                              │
                              ▼
                         Dashboard :3000/traces/[id]
                              │
                              ▼
                         Minimap + swimlanes + span detail
```

## Known gaps (follow-ups after demo)

1. **Hook live OTLP emission is flaky** — background Python POST occasionally
   drops bodies. Workaround: run backfill after sessions. Proper fix: replace
   fire-and-forget POST with a queued flush-on-session-end pattern.

2. **No live-stream UI** — dashboard polls `/api/traces` on page load; doesn't
   push new spans via SSE/WebSocket during an active session. Refresh to see
   latest.

3. **Cost data requires Claude native OTEL** — the hook doesn't have token
   counts. Set `CLAUDE_CODE_ENABLE_TELEMETRY=1` (already in the env file
   install-arth-otel.sh writes) to get token/cost on each turn.

4. **Hub project cards don't show per-project session counts** — click-through
   to `/projects/:id/sessions` for the list. A badge on the card is a small
   dashboard UI follow-up.

5. **The hook's reachability check fires on SessionStart** — this POSTs an
   empty `{}` body that your new receiver should accept and ignore (don't
   raise 400 on empty payloads — it's a connectivity probe).
