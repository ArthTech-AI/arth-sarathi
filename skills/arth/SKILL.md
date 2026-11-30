---
name: arth
description: "Manage Arth services (engine, dashboard, DB) and register projects. Usage: /arth [restart|add|status|fix]"
user-invocable: true
arguments: "<command>"
priority: 50
---

# Arth Operations Skill

Manage the Arth AI Development Orchestrator — its services, projects, and common failure recovery.

## Arth Architecture

Arth runs 3 services locally:

| Service | Port | Process | Purpose |
|---------|------|---------|---------|
| PostgreSQL | 5433 | Docker (`arth-db`) | Project data, sessions, scores |
| Engine | — | Node MCP server | Auto-ingests session logs every 60s |
| Dashboard | 3333 | Next.js dev server | Web UI at http://localhost:3333 |

Config file: `~/.arth/config.json`
PID file: `~/.arth/arth.pid`
Toolkit: `~/.claude-agents/`

## Commands

### `/arth restart` — Full restart of all services

This is the correct restart procedure. The key insight: `arth stop` only kills PIDs
from its PID file. **Orphan processes from crashed sessions can squat on ports**,
causing the dashboard to serve stale data or fail to start. Always kill by port first.

```bash
# Step 1: Stop arth (kills tracked PIDs)
arth stop

# Step 2: Kill ANY orphan processes on arth ports (critical — arth stop misses these)
lsof -ti:3333 | xargs kill -9 2>/dev/null   # Dashboard port
# Do NOT kill port 5433 — that's the Docker postgres container

# Step 3: Verify ports are clear
sleep 1
lsof -i :3333 | grep LISTEN  # Should return nothing

# Step 4: Verify Docker DB is running
docker ps --filter "name=arth-db" --format '{{.Names}} {{.Status}}'
# If not running:
# cd ~/arth && docker compose up -d

# Step 5: Start fresh
arth start

# Step 6: Verify all 3 services
arth status
```

After restart, open http://localhost:3333 and verify all projects appear.

### `/arth add` — Register a new project

The correct and only way to register a project with Arth:

```bash
# Step 1: cd into the project root (must be a git repo)
cd /path/to/project

# Step 2: Install claude-agents toolkit first (if not already installed)
# For a fresh/greenfield project:
~/.claude-agents/install.sh --init .

# For an existing project with .claude/ already set up:
~/.claude-agents/install.sh .

# Step 3: Register with Arth (this also re-syncs toolkit)
arth add .

# Step 4: Verify
arth status
```

**What `arth add .` does:**
1. Detects git remote from `.git/config`
2. Creates `.arth.json` in the project root (config file with gates, tools, mode)
3. Runs `install.sh` to sync toolkit symlinks
4. Inserts project record into the Arth PostgreSQL database
5. Project appears on dashboard after next page load

**Common mistakes (do NOT do these):**
- `arth init` — does not exist
- `arth setup .` — different command (full one-shot setup including multi-engine translation)
- `arth register` — does not exist
- Running `arth add` without installing claude-agents toolkit first

### `/arth status` — Check everything

```bash
arth status
```

Shows: DB status, engine status, dashboard status, all registered projects with health.

### `/arth fix` — Diagnose and fix common issues

Run these checks in order:

**1. Dashboard shows wrong project count or stale data:**
- Root cause: Orphan `next start` or `next dev` process on port 3333 from a previous session
- Fix: `/arth restart` (the full procedure above)

**2. Dashboard not accessible at localhost:3333:**
```bash
# Check if anything is listening
lsof -i :3333 | grep LISTEN

# If nothing: arth start
# If something but not arth: kill it, then arth start
lsof -ti:3333 | xargs kill -9 2>/dev/null
arth start
```

**3. "Database not running" in arth status:**
```bash
docker ps --filter "name=arth-db"
# If not running:
cd ~/arth && docker compose up -d
# Verify:
docker exec arth-db psql -U arth -d arth_engine -c "SELECT count(*) FROM projects;"
```

**4. Project registered in CLI but not on dashboard:**
```bash
# Verify it's in the DB
docker exec arth-db psql -U arth -d arth_engine -c "SELECT name, path FROM projects;"
# If it's there, dashboard is serving stale data → /arth restart
# If it's NOT there, re-register:
cd /path/to/project && arth add .
```

**5. Engine not ingesting sessions:**
```bash
# Check engine process
ps aux | grep 'mcp.*arth' | grep -v grep
# If not running:
arth stop && arth start
```

## Argument Patterns

| User Input | Action |
|-----------|--------|
| `/arth restart` | Full restart with orphan cleanup |
| `/arth add` | Register current project (must be in project dir) |
| `/arth status` | Show all services and projects |
| `/arth fix` | Diagnose and fix common issues |
| `/arth logs export [--since <duration>]` | Export recent logs + telemetry to a zip file |
| `/arth` (no args) | Show status |

### `/arth logs export` — Export recent telemetry and logs

Export a self-contained zip of recent Arth telemetry, docker logs, and DB dump for
sharing or post-mortem analysis.

**Usage:**
```
/arth logs export            # defaults to --since 1h
/arth logs export --since 2h
/arth logs export --since 30m
```

**Steps:**
```bash
# Parse --since flag from arguments (default: 1h)
SINCE="1h"
# Extract --since value if provided
if echo "$SKILL_ARGUMENTS" | grep -q '\-\-since'; then
    SINCE=$(echo "$SKILL_ARGUMENTS" | sed 's/.*--since[[:space:]]*\([^[:space:]]*\).*/\1/')
    [ -z "$SINCE" ] && SINCE="1h"
fi

ARTH_BASE_URL="${ARTH_BASE_URL:-http://localhost:3333}"
TS=$(date +%Y%m%d-%H%M%S)
OUTFILE="./arth-export-$TS.zip"

# Happy path: engine serves a pre-built export zip
CURL_EXIT=0
curl --max-time 30 -fsS \
    "$ARTH_BASE_URL/api/admin/export?since=$SINCE" \
    -o "$OUTFILE" 2>/dev/null || CURL_EXIT=$?

if [ "$CURL_EXIT" -eq 0 ] && [ -s "$OUTFILE" ]; then
    echo "logs exported: $OUTFILE"
    exit 0
fi
# Remove empty file from failed curl attempt
rm -f "$OUTFILE" 2>/dev/null || true

# Fallback: assemble from local sources
TMP_DIR=$(mktemp -d -t arth-export-XXXXXX)
had_any_artifact=0

# Try docker logs (EC-6: skip gracefully if Docker not running)
if command -v docker &>/dev/null; then
    docker_log="$TMP_DIR/docker.log"
    {
        docker logs --since "$SINCE" arth-db    2>&1 || true
        docker logs --since "$SINCE" arth-engine 2>&1 || true
    } > "$docker_log" 2>/dev/null || true
    if [ -s "$docker_log" ]; then
        had_any_artifact=1
    else
        echo "arth logs export: no docker logs found (containers may not be running)" >&2
    fi
else
    echo "arth logs export: docker not available — skipping container logs" >&2
fi

# Try pg_dump of local arth DB (EC-6: skip gracefully if pg_dump not available)
if command -v pg_dump &>/dev/null; then
    PG_DUMP_FILE="$TMP_DIR/arth-db.sql"
    pg_dump -h localhost -p 5433 -U arth arth_engine \
        > "$PG_DUMP_FILE" 2>/dev/null && had_any_artifact=1 || \
        echo "arth logs export: pg_dump failed — skipping DB dump" >&2
else
    echo "arth logs export: pg_dump not available — skipping DB dump" >&2
fi

# Copy OTEL tmp files if present
OTEL_TMP="/tmp/claude-agents-otel"
if [ -d "$OTEL_TMP" ]; then
    cp -r "$OTEL_TMP" "$TMP_DIR/otel-spans" 2>/dev/null && had_any_artifact=1 || true
fi

# Produce the zip (EC-6: exit 0 if any artifact, exit 1 if all failed)
if [ "$had_any_artifact" -eq 0 ]; then
    rm -rf "$TMP_DIR" 2>/dev/null || true
    echo "arth logs export: no artifacts gathered — engine unreachable and no local sources" >&2
    exit 1
fi

if command -v zip &>/dev/null; then
    zip -r "$OUTFILE" "$TMP_DIR/" 2>/dev/null || true
else
    # Fallback to tar if zip unavailable
    OUTFILE="${OUTFILE%.zip}.tar.gz"
    tar -czf "$OUTFILE" -C "$(dirname "$TMP_DIR")" "$(basename "$TMP_DIR")" 2>/dev/null || true
fi
rm -rf "$TMP_DIR" 2>/dev/null || true

if [ -s "$OUTFILE" ]; then
    echo "logs exported (fallback mode — engine unreachable): $OUTFILE"
    exit 0
else
    echo "arth logs export: failed to produce zip" >&2
    exit 1
fi
```

## Key Facts

- Engine is an MCP server (stdio), NOT an HTTP server despite the "port 3100" label
- Dashboard runs in **dev mode** (`next dev`) for live data — NOT `next start`
- Docker container `arth-db` runs PostgreSQL on port 5433 (not default 5432)
- `arth stop` only kills PIDs it knows about — always kill by port for orphans
- `.arth.json` in project root = project is configured for Arth
- `arth add .` is idempotent — safe to re-run

## Cost

Negligible — inline tools only (arth CLI, docker, git, bash). No agent spawns. Cost dominated by local filesystem operations.
