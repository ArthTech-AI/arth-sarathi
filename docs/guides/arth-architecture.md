<!-- Backfilled 2026-05-30 from SKILL.md; maintainer review recommended. -->

# `arth` — architecture guide (for contributors, not end users)

## Overview (problem solved + at what layer; do not just repeat SKILL.md)

**Problem:** Arth (a local AI development orchestrator) runs three interdependent services (PostgreSQL DB, Node MCP engine, Next.js dashboard) that can fail or become out-of-sync when:
- A previous session crashes, leaving orphaned processes holding ports.
- The dashboard serves stale data because it cached a stale project list.
- The engine dies silently without restarting.
- A developer wants to onboard a new project but doesn't know the registration sequence.

**Layer:** Operational (CLI-level). The skill does not modify Arth itself or add new features. It is a documented runbook that encodes the recovery procedures (restart, register, diagnose, export logs) that Arth's operators must follow. The skill's value is in being a canonical, reproducible source of truth for these procedures.

## Data flow (ASCII diagram, boxes annotated with the owning file/script)

```
┌─────────────────────────────────────────────────────────────────┐
│  User invokes `/arth <cmd>` in Claude Code                     │
│  (skill/arth/SKILL.md — documentation + entry point)           │
└──────────────┬────────────────────────────────────────────────┘
               │
               ├─ `/arth restart`
               │  ├─ Kill by port: lsof -ti:3333 | xargs kill -9
               │  ├─ arth stop (kills tracked PIDs)
               │  ├─ lsof verify (port clear?)
               │  ├─ Docker verify (arth-db running?)
               │  └─ arth start → all 3 services online
               │
               ├─ `/arth add` (register current project)
               │  ├─ pwd → project root (must be git repo)
               │  ├─ ~/.claude-agents/install.sh
               │  │  └─ symlink .claude/ tools into project
               │  ├─ arth add . (external CLI)
               │  │  ├─ read .git/config → detect remote
               │  │  ├─ write .arth.json (gates, tools, mode)
               │  │  └─ INSERT into PostgreSQL (arth-db on 5433)
               │  └─ arth status (verify it worked)
               │
               ├─ `/arth status`
               │  └─ arth status (external CLI)
               │     └─ queries DB, checks processes, lists projects
               │
               ├─ `/arth fix`
               │  └─ 5-step diagnosis cascade
               │     1. Port 3333 orphan check
               │     2. Docker DB health
               │     3. Engine process alive?
               │     4. Project in DB but not on dashboard?
               │     5. Session log ingestion running?
               │
               └─ `/arth logs export [--since <duration>]`
                  ├─ Happy path: curl "$ARTH_BASE_URL/api/admin/export"
                  │  └─ returns pre-built zip
                  │
                  └─ Fallback: assemble from local sources
                     ├─ docker logs --since (arth-db, arth-engine)
                     ├─ pg_dump -h localhost -p 5433 (arth DB snapshot)
                     ├─ copy /tmp/claude-agents-otel/ (OTEL span data)
                     └─ zip -r (produce output)

   Services (external, managed separately):
   ├─ PostgreSQL (Docker arth-db on :5433)
   │  └─ schema: projects table (name, path, health, etc.)
   ├─ Engine (Node MCP server, stdio-based, started by `arth start`)
   │  └─ ingests session logs every 60s from ~/.claude/logs/
   └─ Dashboard (Next.js dev server on :3333)
      └─ reads projects + telemetry from PostgreSQL
```

## Component layout (tree of skills/<name>/ with one line per non-trivial file)

```
skills/arth/
├── SKILL.md
│   └─ Complete runbook: all commands, key facts, cost model.
│      No separate .sh, .py, or .js — the skill IS the documentation.
│      (Implementation is delegated to external arth CLI + ~/.arth/.)
```

**Related files outside skills/arth/:**
- `internal/arth-switch.sh` — converts projects between marketplace plugin and source-symlink install; manages category selection and OTEL container pull.
- `dist/plugins/prime/commands/arth.md` — copy/duplicate of SKILL.md (distributed via marketplace plugin).
- `dist/plugins/prime/agents/setup.md` — references `/arth add` as part of project onboarding.

## Key design decisions

### Decision: No bash implementation, pure documentation

**Why:** The `arth` tool is external (managed in `~/arth/` and `~/.arth/`, not in this repo). The skill's value is as a canonical source of truth for the correct *sequence* of CLI calls, error diagnosis, and recovery procedures.

**Trade-offs:** 
- Pro: Decouples the skill from Arth's evolution; when Arth changes, SKILL.md is the only file to update.
- Con: If the documented procedure becomes outdated, users hit errors. Maintainers must keep SKILL.md in sync with actual `arth` CLI behavior.

### Decision: Orphan process cleanup via `lsof -ti:<port> | xargs kill -9`, not SIGTERM

**Why:** The dashboard (`next dev`) is a long-lived server that may not gracefully shut down on SIGTERM in a crashed session. Hard-killing ensures the port is actually freed so `arth start` doesn't fail with "address in use."

**Trade-offs:**
- Pro: Robust; works even if the process is stuck or ignoring signals.
- Con: Loses any buffered output or in-flight requests; not a clean shutdown.

### Decision: Logs export has happy-path (HTTP) + fallback (local sources)

**Why:** If the engine is healthy, it can serve a pre-built export zip (happy path, fast). If unreachable, assemble from local sources (docker logs, pg_dump, OTEL tmp files) to provide *some* diagnostics even if services are down.

**Trade-offs:**
- Pro: Works in degraded states; gives operators data to debug.
- Con: Fallback is non-deterministic; may omit recent data if a service crashed mid-write. No guarantee of consistency across sources.

### Decision: Default `--since 1h` for logs export

**Why:** 1 hour is a typical session horizon; most incidents are fresh. Smaller windows reduce zip size and export time.

**Trade-offs:**
- Pro: Fast, reasonable default for most bug reports.
- Con: Users with older incidents must remember to pass `--since 24h` or similar.

## Gotchas (things a future contributor would otherwise re-discover)

1. **`arth stop` does NOT kill orphan processes**: The PID file (`~/.arth/arth.pid`) only tracks the PIDs that `arth start` spawned. If a session crashes and a `next dev` process is left hanging on port 3333, `arth stop` won't touch it. The `/arth restart` procedure explicitly kills by port using `lsof -ti:3333 | xargs kill -9` *before* calling `arth stop`.

2. **Dashboard shows stale data if it crashes and restarts without the engine reingesting**: If the dashboard process dies and is restarted, but the engine is also dead or slow, the dashboard will cache the old project list. The fix is to kill both, restart both, and wait for the engine to re-ingest (60s cycle). The `/arth restart` procedure does this correctly.

3. **PostgreSQL port is 5433, not 5432 (the Postgres default)**: Docker Compose maps it this way to avoid conflicts with local Postgres installs. The `pg_dump` command in the logs export uses `-p 5433` explicitly. If you change this port, you must update both the Docker Compose config and the SKILL.md.

4. **`arth add` is idempotent but assumes `.git/config` is readable**: If the project is not a git repo, or if `arth add` runs in the wrong directory, it will fail silently or create a malformed `.arth.json`. The SKILL.md documentation emphasizes "must be a git repo" and "cd into the project root first."

5. **The engine is a Node MCP server (stdio-based), not an HTTP server**: The SKILL.md notes this explicitly because users often confuse "port 3100" (mentioned in some Arth docs) as an HTTP endpoint. It is not; the engine communicates via stdio with the dashboard. This is easy to forget when diagnosing "engine not responding."

6. **Next.js dashboard must run in `next dev` (dev mode), not `next start`**: This ensures the dashboard picks up fresh data from PostgreSQL on each request (no caching). If someone accidentally switches to `next start` (production mode), the dashboard will show stale project lists until it restarts. The SKILL.md documents this; the `/arth status` check implicitly verifies it.

7. **`/arth logs export` fallback cannot preserve transactional consistency across sources**: The fallback assembles a zip from docker logs, pg_dump, and OTEL files, but these are sampled at different times. If a session was in flight during the export, you may see partial entries or duplicates across sources.

8. **No automatic retry in `/arth logs export` if curl times out**: The happy path uses `curl --max-time 30`, which gives the engine 30 seconds to produce the zip. If the engine is overloaded, curl fails and the fallback runs. No exponential backoff or retry loop.

## Extension points (how to add the common next thing)

1. **Add a new `/arth` command** (e.g., `/arth gc` to garbage-collect old session logs):
   - Add a new section in SKILL.md documenting the command, its steps, and failure modes.
   - Update the "Argument Patterns" table.
   - If the new command requires a bash script, store it in `internal/<name>.sh` (not in skills/arth/, which is documentation-only).
   - Test the command manually; update SKILL.md with any corrections.

2. **Add service health checks** (e.g., `/arth health` returns JSON):
   - Extend the arth CLI tool (external) to provide a `health` subcommand that outputs JSON (service status, project count, engine lag, DB connection latency).
   - Update SKILL.md with the new command and its output format.

3. **Integrate with monitoring** (e.g., Prometheus scrape endpoint):
   - Extend the engine (Node MCP server) to expose a `/metrics` HTTP endpoint (separate from the dashboard and the stdio MCP channel).
   - Update SKILL.md with the metrics schema and guidance on setting up Prometheus scrapes.

4. **Support multi-environment Arth** (e.g., `--env staging` to manage a remote Arth instance):
   - Extend the arth CLI to accept a `--base-url` flag (or environment variable `ARTH_BASE_URL`).
   - Update SKILL.md's `/arth logs export` procedure to document the flag.
   - Test against both localhost and remote instances.

5. **Auto-remediation for stale-data issue**:
   - Detect when dashboard has cached stale data and restart it (+ wait for engine to re-ingest) without requiring user intervention.
   - Could be a `/arth self-heal` command or a background watchdog in the arth service manager.
   - Update SKILL.md with the new procedure.

## Dependencies (tools, env vars, other skills)

**External tools (must be installed):**
- `arth` CLI (v? TBD — maintainer to confirm version pinning)
- Docker + Docker Compose (for PostgreSQL and container management)
- Node.js + npm (implicit in `arth start` and `next dev`)
- `bash`, `git`, `lsof`, `pg_dump`, `psql` (POSIX + common utilities)
- `curl`, `zip` or `tar` (for logs export)

**Environment variables:**
- `ARTH_BASE_URL` (optional, defaults to `http://localhost:3333` in logs export fallback)

**Other skills:**
- `setup` — references `/arth add` as part of project onboarding (dist/plugins/prime/commands/setup.md).
- `arth-switch` (via internal/arth-switch.sh) — converts projects between install modes, calls install.sh.

**Configuration files (local to the operator):**
- `~/.arth/config.json` — Arth configuration (created/managed by external arth CLI).
- `~/.arth/arth.pid` — Process ID file for tracked services.
- `~/.arth/docker-compose.yml` — Docker Compose manifest (if OTEL is enabled via /otel-setup).
- Project-local `.arth.json` — Arth registration for a specific project (created by `arth add .`).
- Project-local `.claude/` — claude-agents toolkit symlinks (created by install.sh).
