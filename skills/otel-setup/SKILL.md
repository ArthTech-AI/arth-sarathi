---
name: otel-setup
description: "Configure OTEL observability — starts the local Arth Intelligence Docker stack (or points at a remote endpoint) and writes the env vars. Usage: /otel-setup"
user-invocable: true
arguments: ""
priority: 50
trigger: "otel setup|observability setup|tracing setup|configure otel|setup traces"
---

# OTEL Setup Skill

Interactive setup for OpenTelemetry observability. Prompts the user for their configuration and writes everything needed so traces flow automatically.

## Step 1: Detect current state

**Step 1.4 (LAN-exposure migration) runs on every path below, before any jump.**

Read the project's `.claude/settings.local.json` (and global env if it's set there) and classify the state into one of three buckets. **This must read the file — env vars alone don't tell you if the on-disk config is complete.**

```bash
# Preflight — jq is required; if missing, abort with an actionable hint
if ! command -v jq >/dev/null 2>&1; then
  echo "❌ /otel-setup requires jq. Install:"
  echo "   macOS:  brew install jq"
  echo "   Linux:  apt-get install jq    (or your distro's equivalent)"
  exit 1
fi

REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
SETTINGS="$REPO_ROOT/.claude/settings.local.json"

# Validate JSON early — malformed file makes every key look "missing"
if [ -f "$SETTINGS" ] && ! jq empty "$SETTINGS" >/dev/null 2>&1; then
  echo "❌ $SETTINGS is not valid JSON. Fix it manually before re-running /otel-setup."
  echo "   (Showing parse error from jq:)"
  jq empty "$SETTINGS"
  exit 1
fi

# These 6 keys are the canonical OTEL env block. Native cost data only flows
# when ALL 6 are set — particularly OTEL_EXPORTER_OTLP_PROTOCOL=http/json
# (without it, Claude Code's native OTEL defaults to gRPC, which the engine
# silently drops).
REQUIRED_KEYS=(
  "CLAUDE_CODE_ENABLE_TELEMETRY"
  "OTEL_EXPORTER_OTLP_ENDPOINT"
  "OTEL_EXPORTER_OTLP_PROTOCOL"
  "OTEL_METRICS_EXPORTER"
  "OTEL_LOGS_EXPORTER"
  "OTEL_TRACES_EXPORTER"
)

# Check which keys are present in the file's env block
present=()
missing=()
if [ -f "$SETTINGS" ]; then
  for key in "${REQUIRED_KEYS[@]}"; do
    if jq -e --arg k "$key" '.env[$k] // empty' "$SETTINGS" >/dev/null 2>&1; then
      present+=("$key")
    else
      missing+=("$key")
    fi
  done
fi

# Classify
if [ ${#present[@]} -eq 0 ]; then
  STATE="not_configured"
elif [ ${#missing[@]} -eq 0 ]; then
  STATE="fully_configured"
else
  STATE="partial_broken"
fi
```

Then branch based on `$STATE`:

### If `not_configured` (no OTEL keys in settings.local.json)

Run **Step 1.4**, then continue to **Step 2** — full interactive setup.

### If `fully_configured` (all 6 keys present)

Tell the user:

> Your OTEL config is complete. All 6 env vars are set in `.claude/settings.local.json`.
>
> Do you want to reconfigure? [y/N]

If `N`, run **Step 1.4** first (it always runs), then jump to **Step 6 (Verify)** to smoke-test the existing config.
If `y`, run **Step 1.4** first (it always runs), then continue to Step 2.

### If `partial_broken` (1–5 keys present, others missing)

This is the silent-failure case — most often caused by a setup that ran before PR #304 introduced `OTEL_EXPORTER_OTLP_PROTOCOL`. Show the user exactly what's missing and offer **one-click repair**:

> ⚠ Your OTEL config is incomplete — only ${#present[@]} of 6 required keys are set.
>
> **Missing:** `${missing[*]}`
>
> Without all 6 keys, Claude Code's native OTEL silently drops cost and token data.
> The toolkit hook still works (you'll see sessions on the dashboard), but cost columns will be empty.
>
> Do you want to:
> 1. **Repair in place** (recommended) — keep your existing endpoint/scope, fill in the missing keys
> 2. **Reconfigure from scratch** — go through full setup again
> 3. **Cancel** — leave config as-is

If `1` (repair):
- Read the existing endpoint from `jq -r '.env.OTEL_EXPORTER_OTLP_ENDPOINT // empty' "$SETTINGS"`
- Run **Step 1.4** first (it always runs), then skip Steps 2–4 — go straight to Step 5 with the existing endpoint and scope (project-local, since we found settings.local.json)
- After Step 5 writes the missing keys, run Step 6 (Verify) to confirm

If `2`, run **Step 1.4** first (it always runs), then continue to Step 2 with full setup.

If `3`, exit cleanly.

## Step 1.4: Migrate a LAN-exposed existing install (always runs)

Installs written before the local-only change publish the stack on every interface
(`"4319:4319"`, `"3100:3000"`), so the engine and dashboard are reachable from the LAN
with no auth, and Watchtower keeps pulling new images under that mapping. Before
anything else, rewrite ONLY those port entries to `127.0.0.1` in the installed compose
file and the cloud override. The rules match `arth otel-setup` (arth-intelligence
`packages/shared/src/local-only.ts`, `packages/cli/src/commands/compose-loopback.ts`).

The script fails closed, and Docker's own parse (`docker compose --profile '*' config`,
so `.env`, `include:`, `extends:` and profiles all count) always has the last word, even
when there is nothing to rewrite:
- The migrated files must pass `docker compose -f <tmp> config -q`. Only then is a new
  backup `<file>.bak-YYYYMMDD-HHMMSS` written (never overwriting one) and the validated
  temp file renamed over the original. A symlinked file is migrated at its target.
- Anything the line scanner can't classify (`network_mode: host`, YAML tags like
  `!override`, JSON or flow-mapping compose, quoted or `?` keys, `${VAR-...}` or
  `${VAR:-host:port}` in a port, unparseable values) is never rewritten. Docker's parse
  of the whole set decides (owner decision 2026-11-29): accepted with a `NOTE:` if it
  shows only loopback, refused otherwise. The start gate re-checks it before every start, so a
  later `.env` or profile change is caught.
- **Nothing is published beyond loopback, and there is no LAN opt-in at launch** (owner
  decision 2026-11-29). Every port of every service and profile ends up on `127.0.0.1`
  (or `::1` / `localhost`), or setup refuses. Networking is an allow-list: `network_mode` may only be unset, `none`,
  `bridge`, `default`, `service:X` (inherits X's result) or `container:<a service of
  this file>`; any other value is a network name that must exist as `bridge` or
  `overlay`. Every attached network is inspected by its real name: an existing one must
  be `bridge`/`overlay` (so a project network named like an existing macvlan is
  refused), an external one must exist, and a new project network may only use the
  `bridge`, `overlay` or `none` driver. An install that
  used the old `AUTH_ENABLED` + `ARTH_ADMIN_TOKEN` opt-in is migrated like any other and
  prints: "LAN access is not supported at launch; use an SSH tunnel (ssh -L
  4319:127.0.0.1:4319 host) or your own reverse proxy."
- Defence in depth: a service reachable beyond loopback that can control the host (a
  Docker/podman/containerd socket or a directory above one via a bind, named volume,
  secret/config file or `volumes_from` such as `[watchtower]`; `privileged`;
  `pid`/`ipc: host`; `cap_add` SYS_ADMIN/ALL; `devices`; `DOCKER_HOST=tcp://`/`ssh://`)
  is named in the refusal.
- A compose file or override that is a symlink pointing outside `~/.arthai` is refused
  (rc 3); a link inside it is migrated at its target.
- Checking needs the `docker` CLI with the compose plugin, not a running daemon.

```bash
CL=""
for c in "${CLAUDE_PLUGIN_ROOT}/commands/compose-loopback.py" \
         "${CLAUDE_PLUGIN_ROOT}/skills/otel-setup/compose-loopback.py" \
         "$HOME/.claude-agents/skills/otel-setup/compose-loopback.py"; do
  [ -n "$c" ] && [ -f "$c" ] && { CL="$c"; break; }
done
BASE="$HOME/.arthai/docker-compose.yml"
OVR="$HOME/.arthai/docker-compose.override.yml"
mig_rc=0
if [ -f "$BASE" ] || [ -f "$OVR" ] || [ -L "$BASE" ] || [ -L "$OVR" ]; then
  if [ -z "$CL" ]; then
    mig_rc=127
    echo "compose-loopback.py not found; can't check ~/.arthai for LAN exposure"
  else
    python3 "$CL" migrate "$BASE" "$OVR" || mig_rc=$?
  fi
fi
```

Only `mig_rc=0` and `mig_rc=10` let setup continue. **Any other value (3, 4, 2, 127, or
anything unexpected) is blocked: do NOT start, restart or recreate the stack.**

- `mig_rc=0`: nothing to change (or no install), and Docker's parse shows nothing beyond
  loopback. If a `NOTE:` line was printed, show it verbatim. Then run the start gate
  below anyway when Docker is running: `up -d` is a no-op for an up-to-date stack, and it
  replaces containers left over from an older install that still publish on `0.0.0.0`
  (a file migration alone never touches running containers).
- `mig_rc=10`: ports were rewritten. **Show the user the printed diff and backup path
  verbatim** (and any `NOTE:` line, e.g. the "LAN access is not supported at launch"
  message), then recreate the stack through the start gate so the new bindings take
  effect (base + override when it exists, so an enabled orchestrator is not stripped):
  ```bash
  if docker info >/dev/null 2>&1 && [ -f "$BASE" ]; then
    CL=""; for c in "${CLAUDE_PLUGIN_ROOT}/commands/compose-loopback.py" \
        "${CLAUDE_PLUGIN_ROOT}/skills/otel-setup/compose-loopback.py" \
        "$HOME/.claude-agents/skills/otel-setup/compose-loopback.py"; do
      [ -n "$c" ] && [ -f "$c" ] && { CL="$c"; break; }; done
    ARTH_F=("$HOME/.arthai/docker-compose.yml")
    [ -f "$HOME/.arthai/docker-compose.override.yml" ] && ARTH_F+=("$HOME/.arthai/docker-compose.override.yml")
    if [ -n "$CL" ]; then python3 "$CL" up "${ARTH_F[@]}"   # start gate: verify these exact files, then up -d
    else echo "BLOCKED: compose-loopback.py not found; not starting the stack"; false; fi
  fi
  ```
  Non-zero means the stack was **not** started: show the output verbatim and stop.
  **If Docker isn't running**, the file is fixed but the old containers are not: they
  have `restart: unless-stopped`, so the moment Docker starts they come back on
  `0.0.0.0` with the old bindings. Tell the user exactly that, and to start Docker and
  run the start gate (or re-run `/otel-setup`) **immediately**, before anything else.
  `verify` refuses (rc 3) while such a container is running, so `/cloud-setup` will not
  proceed until it's done. Then continue.
- `mig_rc=3`: blocked. Docker's parse still shows a publication beyond loopback,
  LAN-attached networking, or a host-control service behind either (printed per
  service), or a compose file is a symlink pointing outside `~/.arthai`, together with
  any entries the scanner couldn't rewrite (printed with line numbers and the reason). Nothing was changed. Tell the
  user the stack may be LAN-reachable, show the lines verbatim, ask them to fix those
  entries (prefix `127.0.0.1:`, set `host_ip: 127.0.0.1`, remove `network_mode: host`,
  fix the `.env` value), then re-run `/otel-setup`. Stop here.
- `mig_rc=4`: blocked. Docker can't load or validate the files (or `docker compose` isn't
  installed). Nothing was changed. Show the printed error verbatim, tell the user the
  stack may be LAN-reachable, and ask them to fix it (or install Docker) and re-run
  `/otel-setup`. Stop here.
- `mig_rc=127` (script or `python3` missing) or any other value: blocked. Run
  `grep -nE '^\s*(-\s*)?"?[0-9]|ports:' "$BASE"`; if any port entry lacks `127.0.0.1:`,
  tell the user to re-run Step 2 → Local (which rewrites the compose file from the
  current loopback template). Do not start the existing stack.

### Start gate (used before EVERY `docker compose up` in this skill and `/cloud-setup`)

Never run `docker compose ... up` directly. Every start goes through this block, which
runs `compose-loopback.py up` on the exact file list: base, plus the override when it
exists (so an enabled orchestrator is never dropped). It loads that list with Docker
(`--profile '*'`, `.env` included), refuses (rc 3) anything published beyond loopback,
LAN-attached networking, a host-control service behind either, or a symlinked file
pointing outside `~/.arthai`; refuses (rc 4) a set Docker can't load; and only then runs
`up -d` on the same list with `--project-directory ~/.arthai`. After `up` it checks that
no `arthai-*` / `claude-agents-*` container is still published beyond loopback (rc 3):

```bash
CL=""; for c in "${CLAUDE_PLUGIN_ROOT}/commands/compose-loopback.py" \
    "${CLAUDE_PLUGIN_ROOT}/skills/otel-setup/compose-loopback.py" \
    "$HOME/.claude-agents/skills/otel-setup/compose-loopback.py"; do
  [ -n "$c" ] && [ -f "$c" ] && { CL="$c"; break; }; done
ARTH_F=("$HOME/.arthai/docker-compose.yml")
[ -f "$HOME/.arthai/docker-compose.override.yml" ] && ARTH_F+=("$HOME/.arthai/docker-compose.override.yml")
if [ -n "$CL" ]; then python3 "$CL" up "${ARTH_F[@]}"   # start gate: verify these exact files, then up -d
else echo "BLOCKED: compose-loopback.py not found; not starting the stack"; false; fi
```

Non-zero means the stack was **not** started: show the output verbatim and stop. A missing script is a failure too.

## Step 1.5: Detect an existing stack (e.g. provisioned by `arth otel-setup`)

Before offering full setup, check whether the **local Arth Intelligence stack is
already up and the global native-OTEL env is already written** — which is exactly what
the no-toolkit CLI path (`arth otel-setup`) produces. The Step 1 check above only reads
the *project* `settings.local.json`; this one looks at the **global** env + the running
stack, so a CLI-provisioned install isn't mistaken for "not configured."

```bash
GLOBAL="$HOME/.claude/settings.json"
stack_ready=true
# Compose present?
[ -f "$HOME/.arthai/docker-compose.yml" ] || stack_ready=false
# Engine healthy on :4319?
curl -fsS http://localhost:4319/api/health 2>/dev/null | grep -q '"ok":true' || stack_ready=false
# All 6 native keys already in GLOBAL settings.json?
if [ -f "$GLOBAL" ]; then
  for key in "${REQUIRED_KEYS[@]}"; do
    jq -e --arg k "$key" '.env[$k] // empty' "$GLOBAL" >/dev/null 2>&1 || stack_ready=false
  done
else
  stack_ready=false
fi
# Was it stood up by the CLI? (informational)
[ -f "$HOME/.arthai/.otel-source" ] && SRC="$(cat "$HOME/.arthai/.otel-source")"
```

**If `stack_ready=true`** (the stack + global env are already in place — typically from
`arth otel-setup`), DO NOT redo the stack or re-write the native env. Tell the user:

> Arth Intelligence is already set up${SRC:+ (via \`$SRC\`)} — the local stack is healthy
> on :4319 and the native-OTEL env is already in your global `~/.claude/settings.json`.
> I won't touch the stack or that env. The only thing the toolkit adds on top is
> **`skill.name`/agent attribution** (lines edited, experiment auto-tags, richer agent
> DAG), wired via `.claude/.arth-otel.env` in this repo.
>
> Add toolkit attribution to this project now? [Y/n]

- If **yes** → skip Steps 2–5 entirely (the stack + global native env already exist).
  Write only the toolkit hook config `.claude/.arth-otel.env` in this repo — the same
  file the **Full**-depth path uses (Step 5 → Step 6.1b), pointing at the existing
  endpoint (`http://localhost:4319`). Then run Step 6 (Verify). Nothing else changes.
- If **no** → you're done; native telemetry already flows for every folder. Exit cleanly.

**If `stack_ready=false`**, continue to Step 2 as normal (full interactive setup).

## Step 2: Ask the user what setup they want

Ask the user (use AskUserQuestion):

> **How do you want to use OTEL?**
>
> 1. **Cloud** — Send traces to Arth Intelligence (app.getarth.ai)
> 2. **Local** — Send traces to a local collector (Docker)
> 3. **Custom** — I have my own OTLP endpoint (Honeycomb, Datadog, Jaeger, etc.)

## Step 2.5: Ask telemetry depth (native-only vs full)

Ask the user (use AskUserQuestion):

> **How much telemetry?**
>
> 1. **Native-only** (works in every folder, no toolkit instrumentation) — Just Claude Code's own OTEL: cost by model, cost by owner (main / subagent / auxiliary), tokens, per-unit model. Writes the env block to **global `~/.claude/settings.json`** so EVERY folder you open emits it — including non-toolkit repos and sessions launched from the desktop app or folders that don't inherit your shell. Nothing per-project.
> 2. **Full** (this + toolkit attribution) — Everything in native-only **plus** the toolkit's `otel-telemetry` hook: `skill.name` / agent attribution, lines edited, experiment auto-tags, richer agent DAG. Wires the hook via `.claude/.arth-otel.env` in addition to the global block.

**Default to Native-only** — it's the safe, universal baseline (the reason a repo like a sandboxed/Drive-rooted/non-toolkit folder shows blank Cost-by-model is that the native block was only ever written per-project; global fixes it for all folders at once). Choose **Full** only when you also want skill/agent-level attribution and you're running the toolkit in that repo.

Record the choice as `DEPTH` (`native` or `full`). It changes **only** whether the hook (`.arth-otel.env`) is also written in Step 5 — both depths write the global native block.

## Step 3: Collect configuration based on choice

### If Cloud (option 1):

Ask: "Enter your Arth project key (get one at app.getarth.ai/register):"

Set these values:
```
OTEL_EXPORTER_OTLP_ENDPOINT=https://ingest.getarth.ai
OTEL_EXPORTER_OTLP_HEADERS=Authorization=Bearer%20<user's key>
```

The `%20` (not a raw space) is required: the W3C env form takes baggage-octet
values, which every consumer URL-decodes back to `Bearer <key>`. A raw space
happens to work in Claude Code's JS exporter but is rejected by strict parsers
(e.g. Python OTEL SDKs), so always write the encoded form.

### If Local (option 2):

**Optional service token (arth-intelligence#233 Phase 2):** the token defaults to
the shared platform token — `ARTH_PLATFORM_TOKEN` in `~/.arthai/.env` (the single
value the team pastes once, `chmod 600`). Resolution: `ARTH_OTEL_TOKEN` wins if the
user wants an OTEL-specific override, else `ARTH_PLATFORM_TOKEN`. If either is set
(or the user says their engine has auth), set
`OTEL_EXPORTER_OTLP_HEADERS=Authorization=Bearer%20<token>` as the `<headers>`
value for Step 5 — same `%20` rule as Cloud above. **Do NOT prompt for a token when
`ARTH_PLATFORM_TOKEN` is already set** — reuse it. Local engines ignore the
credential until `AUTH_ENABLED=true` (Phase 3), so it's safe to write ahead of
enforcement. Don't prompt for a token otherwise — local stacks default to no auth.

**Step A: Check Docker is running**
```bash
docker info >/dev/null 2>&1
```
If Docker is not running, tell the user: "Docker is not running. Start Docker Desktop and re-run /otel-setup."

**Step B.1: UI/cloud features (Explain, Cloud Orchestrator) → `/cloud-setup`**

`/otel-setup` is telemetry-only. The dashboard's **"Explain this session"** LLM
summary and the experimental **Cloud Orchestrator** (calibrate/plan a repo) need an
API key, GitHub token, or feature flag — those are configured by the
separate **`/cloud-setup`** skill, which runs on top of this install. Finish
`/otel-setup` first; it points you to `/cloud-setup` at the end.

**Step B: Write docker-compose.yml**

The engine container mounts `~/.claude/projects` read-only at `/host-claude-projects`, the path its session watcher reads Claude Code transcripts from. Without it the session watcher sees no sessions.

Note: every service has `restart: unless-stopped` so the engine + DB come back automatically after a Mac/Docker reboot. Without this, the customer's dashboard goes dark the next time their machine reboots and they don't know why.

It is written to a temp file first. An existing file that differs from the template
(a customised install) is backed up to `docker-compose.yml.bak-YYYYMMDD-HHMMSS` (never
overwriting one) before it is replaced, and a `docker-compose.yml` that is a symlink is
refused: nothing is written through a link.

```bash
mkdir -p ~/.arthai
# The engine mounts this read-only; create it as you so Docker doesn't create it as root.
mkdir -p ~/.claude/projects
DC="$HOME/.arthai/docker-compose.yml"
if [ -L "$DC" ]; then
  echo "BLOCKED: $DC is a symlink (-> $(readlink "$DC")); not writing through it. Replace it with a regular file and re-run."
  false
elif ! NEW="$(mktemp "$DC.new-XXXXXX")"; then   # created fresh: never follows a planted link
  echo "BLOCKED: can't create a temp file next to $DC"; false
else
cat > "$NEW" << 'COMPOSE'
services:
  db:
    image: postgres:15-alpine
    container_name: arthai-db
    restart: unless-stopped
    volumes: [arthai_data:/var/lib/postgresql/data]
    environment:
      POSTGRES_USER: arth
      POSTGRES_PASSWORD: arth
      POSTGRES_DB: arth_engine
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U arth"]
      interval: 5s
      timeout: 3s
      retries: 5
  app:
    image: arthai/intelligence:latest
    # Multi-arch image (amd64 + arm64): NO platform pin, so Docker pulls the host's
    # native architecture. On Apple Silicon this runs native arm64 — pinning amd64
    # here would force Rosetta emulation (~2x slower SSR on every navigation).
    container_name: arthai-intelligence
    restart: unless-stopped
    # Dashboard mapped to host :3100 to avoid colliding with dev frontends on :3000.
    # Loopback only: the engine and dashboard have no auth. Without the 127.0.0.1
    # prefix Docker publishes both ports on every interface, i.e. to the whole LAN.
    ports: ["127.0.0.1:4319:4319", "127.0.0.1:3100:3000"]
    depends_on:
      db:
        condition: service_healthy
    volumes:
      # Session watcher input: the engine reads Claude Code's session transcripts
      # from /host-claude-projects (its CLAUDE_PROJECTS_DIR default). Read-only: the
      # engine keeps its read offsets in Postgres and never writes here.
      - ${HOME}/.claude/projects:/host-claude-projects:ro
    environment:
      DATABASE_URL: postgres://arth:arth@db:5432/arth_engine
      ENGINE_PORT: "4319"
      # Optional "Explain this session" grounded-LLM key. Expanded by docker-compose
      # from ~/.arthai/.env (written by /cloud-setup). Absent = the explain feature hides gracefully.
      # Use ANY ONE provider (small/flash-tier model is plenty — it just summarizes facts):
      #   Anthropic claude-haiku-4-5 · OpenAI gpt-4o-mini · Gemini gemini-2.0-flash
      #   Ollama llama3.1 (local, free) · Bedrock claude-3-5-haiku (API-key bearer token)
      ANTHROPIC_API_KEY: ${ANTHROPIC_API_KEY:-}
      OPENAI_API_KEY: ${OPENAI_API_KEY:-}
      OPENAI_BASE_URL: ${OPENAI_BASE_URL:-}
      OLLAMA_HOST: ${OLLAMA_HOST:-}
      GEMINI_API_KEY: ${GEMINI_API_KEY:-}
      AWS_BEARER_TOKEN_BEDROCK: ${AWS_BEARER_TOKEN_BEDROCK:-}
      AWS_REGION: ${AWS_REGION:-}
      ARTH_EXPLAIN_PROVIDER: ${ARTH_EXPLAIN_PROVIDER:-}
      ARTH_EXPLAIN_MODEL: ${ARTH_EXPLAIN_MODEL:-}
  watchtower:
    # Auto-updater: checks once a day, pulls the latest arthai/intelligence
    # image, recreates only that container, leaves the postgres volume alone.
    # Stop it with: docker stop arthai-watchtower
    # SECURITY: the docker.sock mount below is host-root-equivalent. Anything that
    # controls this container can start privileged containers and read or write any
    # file on the host. It publishes no ports; keep it that way. Opt out of
    # auto-updates by removing this service (getting-started.md Step 8f).
    image: containrrr/watchtower
    container_name: arthai-watchtower
    restart: unless-stopped
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
    environment:
      # Watchtower pins Docker API 1.25 by default; modern daemons require
      # >= 1.40 — without this it crash-loops and never updates anything
      # (arth-intelligence#235).
      DOCKER_API_VERSION: "1.40"
    command: --interval 86400 --cleanup arthai-intelligence
volumes:
  arthai_data:
COMPOSE
  chmod 644 "$NEW"
  ok=1
  if [ -f "$DC" ] && ! cmp -s "$DC" "$NEW"; then
    BAK="$DC.bak-$(date +%Y%m%d-%H%M%S)"; n=1
    while [ -e "$BAK" ] || [ -L "$BAK" ]; do BAK="$DC.bak-$(date +%Y%m%d-%H%M%S)-$n"; n=$((n+1)); done
    if cp -p "$DC" "$BAK"; then
      echo "Backed up your existing compose file to $BAK"
    else
      echo "BLOCKED: backup failed; not replacing $DC"; rm -f "$NEW"; ok=0; false
    fi
  fi
  [ "$ok" = 1 ] && mv -f "$NEW" "$DC"
fi
```
If it printed `BLOCKED`, stop and show it. If it printed a backup path, show it to the
user (their customisations are in that file).

**Step C: Pull and start (through the start gate)**
```bash
CL=""; for c in "${CLAUDE_PLUGIN_ROOT}/commands/compose-loopback.py" \
    "${CLAUDE_PLUGIN_ROOT}/skills/otel-setup/compose-loopback.py" \
    "$HOME/.claude-agents/skills/otel-setup/compose-loopback.py"; do
  [ -n "$c" ] && [ -f "$c" ] && { CL="$c"; break; }; done
ARTH_F=("$HOME/.arthai/docker-compose.yml")
[ -f "$HOME/.arthai/docker-compose.override.yml" ] && ARTH_F+=("$HOME/.arthai/docker-compose.override.yml")
if [ -n "$CL" ]; then python3 "$CL" up "${ARTH_F[@]}"   # start gate: verify these exact files, then up -d
else echo "BLOCKED: compose-loopback.py not found; not starting the stack"; false; fi
```
Non-zero means the stack was **not** started: show the output verbatim and stop.

**Step D: Wait for health check**
```bash
# Wait up to 30 seconds for engine to be ready
for i in $(seq 1 30); do
    if curl -s http://localhost:4319/api/health | grep -q '"ok":true'; then
        echo "Arth Intelligence is running."
        break
    fi
    sleep 1
done
```

If health check fails after 30s, tell the user: "Arth Intelligence failed to start. Run `docker compose -f ~/.arthai/docker-compose.yml logs` to see what went wrong."

**Step E: Set endpoint**
```
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4319
```

**Step F: UI/cloud features are configured separately**

Once the local stack is healthy, `/otel-setup` is done — it does **not** ask for
API keys or enable the Cloud Orchestrator. To turn on the dashboard's **Explain**
summary and/or the experimental **Cloud Orchestrator**, tell the user to run
**`/cloud-setup`** (it handles the keys, flags, sandbox image, and Docker-socket
access). Surface this as the final next-step after Step 6 verification.

### If Custom (option 3):

Ask: "Enter your OTLP endpoint URL (e.g., https://api.honeycomb.io):"
Ask: "Enter auth headers if needed (e.g., x-honeycomb-team=YOUR_KEY), or leave blank:"

Set the values they provide.

## Step 4: Scope — default to GLOBAL `~/.claude/settings.json`

The native OTEL env block goes into **global `~/.claude/settings.json`** by default. Claude Code reads its user-level settings for **every** session in **every** folder, regardless of shell, per-project config, or launch context (desktop app, IDE, Google-Drive-rooted folders). This is the only target that guarantees a non-toolkit / never-explicitly-set-up folder still emits native cost/token metrics — and it's the single source of truth (no per-repo copy that can silently override it).

Only ask for an alternative if the user has a specific reason:

> **Where should the native OTEL block live?**
>
> 1. **Global (recommended)** — `~/.claude/settings.json`. Every folder on this machine emits native telemetry. Set once, covers all current + future repos.
> 2. **This project only** — `<repo>/.claude/settings.local.json`. Only sessions inside this repo. (Note: a per-project endpoint here OVERRIDES the global one — use only if you deliberately want this repo pointed somewhere different.)

**Default to Global.** We previously wrote per-project `settings.local.json`, which left every folder the user didn't explicitly set up with **no** native telemetry (silent blank Cost-by-model). The `~/.zshrc` approach was dropped earlier too — it depends on shell inheritance, which desktop-/Drive-launched sessions don't get. Global `~/.claude/settings.json` fixes both.

## Step 5: Write env vars

### If Global (recommended — both depths):

Target file: `~/.claude/settings.json` (the user-level settings Claude Code reads for every folder/session). Merge the native OTEL keys into its `env` object — **never overwrite the whole file** — with `jq`:

```bash
SETTINGS="$HOME/.claude/settings.json"
mkdir -p "$(dirname "$SETTINGS")"
[ -f "$SETTINGS" ] || echo '{}' > "$SETTINGS"

jq --arg endpoint "<endpoint>" --arg headers "<headers>" '
  .env = (.env // {}) + {
    "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
    "OTEL_EXPORTER_OTLP_ENDPOINT": $endpoint,
    "OTEL_EXPORTER_OTLP_PROTOCOL": "http/json",
    "OTEL_METRICS_EXPORTER": "otlp",
    "OTEL_LOGS_EXPORTER": "otlp",
    "OTEL_TRACES_EXPORTER": "otlp"
  }
  | if $headers != "" then .env.OTEL_EXPORTER_OTLP_HEADERS = $headers else . end
' "$SETTINGS" > "$SETTINGS.tmp" && mv "$SETTINGS.tmp" "$SETTINGS"
```

This single block is what makes **native-only** work for *every* folder with no per-project setup. **If `DEPTH = full`, also wire the toolkit hook** (so `skill.name`/agent spans flow) by writing `.claude/.arth-otel.env` in the repo — see Step 6.1b for the exact file (the hook reads `.arth-otel.env`, not `settings.json`, because Claude Code strips OTEL env from the hook subprocess). For **native-only**, do NOT write `.arth-otel.env` — skip the hook entirely.

### If This project only (alternative):

Same `jq` merge, but target `<repo_root>/.claude/settings.local.json` (resolve repo root with `git rev-parse --show-toplevel`; fall back to cwd). Use this ONLY when the user deliberately wants this repo pointed at a different engine than the global default — note a per-project endpoint **overrides** the global one (that override is the original silent-failure footgun, so prefer Global).

`OTEL_EXPORTER_OTLP_PROTOCOL=http/json` is **required** — Claude Code's native OTEL emitter defaults to gRPC or http/protobuf, but arth-intelligence (and most simple HTTP collectors) only accept http/json on the configured port. Without it, CC's `/v1/traces`, `/v1/metrics`, and `/v1/logs` POSTs are silently dropped — cost and token data never reaches the dashboard. (#304)

Replace `<endpoint>` and `<headers>` with the values from Step 3. Omit the headers line if empty (the `if $headers != ""` guard above handles that).

Remind the user: the global `~/.claude/settings.json` lives in your home dir (never committed). Native cost/token telemetry now flows for **every** folder on the next Claude Code session — no per-project setup, no `source` needed. (If you chose the per-project alternative, `.claude/settings.local.json` is git-ignored by default.)

### Step 5.5 — Ask about auto-tagging (every session in `/experiments`)

After the 6 OTEL keys are written, ask the user one question:

> **Auto-tag every session for arth's `/experiments` page?** (Y/n)
>
> When ON (default), every Claude Code session you launch in this project automatically gets an `arth.experiment` label like `auto-toolkit-<git-branch>-<unix>` (toolkit) or `auto-baseline-<git-branch>-<prompt-slug>-<unix>` (no-toolkit). This means you can compare any two sessions in arth's `/experiments` tab without running the `export OTEL_RESOURCE_ATTRIBUTES=...` incantation before every `claude` launch.
>
> When OFF, sessions still flow telemetry but only appear in `/experiments` if you set `arth.experiment` manually via the env var.

**If the user says Y or just presses Enter (default):** do nothing — auto-tag is ON by default in both the engine's session-watcher and the toolkit's OTEL hook. The user gets it for free.

**If the user says N:** set the opt-out flag in `settings.local.json`:

```bash
jq '.env = (.env // {}) + { "ARTH_AUTO_EXPERIMENT_DISABLED": "1" }' \
  "$SETTINGS" > "$SETTINGS.tmp" && mv "$SETTINGS.tmp" "$SETTINGS"
echo "Auto-tagging disabled for this project. Sessions won't auto-appear in /experiments — set arth.experiment manually when you want them to."
```

This same env var (`ARTH_AUTO_EXPERIMENT_DISABLED=1`) is read by both the toolkit hook (`hooks/otel-telemetry.sh`) and the engine's session-watcher (`packages/engine/src/session-watcher/jsonl-mapper.ts`), so setting it once disables auto-tagging across both modes for this project.

### If global (option 2):

Detect shell profile:

```bash
if [ -f "$HOME/.zshrc" ]; then
    SHELL_PROFILE="$HOME/.zshrc"
elif [ -f "$HOME/.bashrc" ]; then
    SHELL_PROFILE="$HOME/.bashrc"
elif [ -f "$HOME/.bash_profile" ]; then
    SHELL_PROFILE="$HOME/.bash_profile"
else
    SHELL_PROFILE="$HOME/.zshrc"
fi
```

Write a clearly marked block to the shell profile:

```bash
# Remove any existing arth-otel block first
sed -i.bak '/# --- arth-otel-begin ---/,/# --- arth-otel-end ---/d' "$SHELL_PROFILE"

# Append new block
cat >> "$SHELL_PROFILE" << 'OTELBLOCK'

# --- arth-otel-begin ---
# Arth Intelligence — OTEL observability for Claude Code
# Configured by /otel-setup. Re-run /otel-setup to change.
export CLAUDE_CODE_ENABLE_TELEMETRY=1
export OTEL_EXPORTER_OTLP_ENDPOINT="<endpoint>"
export OTEL_EXPORTER_OTLP_PROTOCOL=http/json
export OTEL_EXPORTER_OTLP_HEADERS="<headers>"
export OTEL_METRICS_EXPORTER=otlp
export OTEL_LOGS_EXPORTER=otlp
export OTEL_TRACES_EXPORTER=otlp
# --- arth-otel-end ---
OTELBLOCK
```

Replace `<endpoint>` and `<headers>` with the actual values from Step 3. If headers are empty, omit that line.

**IMPORTANT:** Show the user exactly what you're about to write and ask for confirmation before writing to their shell profile.

## Step 6: Verify

Don't trust the write blindly — re-read the on-disk config and prove the engine accepts traces. This catches missing-key regressions (the exact bug that caused PR #304's regression to silently break customer cost data) and engine-side protocol mismatches.

### 6.1: Re-read and assert all 6 keys are present

```bash
REQUIRED_KEYS=(
  "CLAUDE_CODE_ENABLE_TELEMETRY"
  "OTEL_EXPORTER_OTLP_ENDPOINT"
  "OTEL_EXPORTER_OTLP_PROTOCOL"
  "OTEL_METRICS_EXPORTER"
  "OTEL_LOGS_EXPORTER"
  "OTEL_TRACES_EXPORTER"
)

# Project-local: re-read settings.local.json
if [ -f "$SETTINGS" ]; then
  for key in "${REQUIRED_KEYS[@]}"; do
    if ! jq -e --arg k "$key" '.env[$k] // empty' "$SETTINGS" >/dev/null 2>&1; then
      echo "❌ MISSING after write: $key"
      exit 1
    fi
  done
  echo "✓ All 6 OTEL keys present in $SETTINGS"
fi

# Global: re-read shell profile
if [ -n "${SHELL_PROFILE:-}" ] && [ -f "$SHELL_PROFILE" ]; then
  for key in "${REQUIRED_KEYS[@]}"; do
    if ! grep -qE "^export $key=" "$SHELL_PROFILE"; then
      echo "❌ MISSING after write: $key in $SHELL_PROFILE"
      exit 1
    fi
  done
  echo "✓ All 6 OTEL keys present in $SHELL_PROFILE"
fi
```

If any key is missing, **fail loudly** with the exact name. Don't proceed to the smoke test.

### 6.1b: Scan `.claude/.arth-otel.env` and detect divergence

The `hooks/otel-telemetry.sh` hook uses a DIFFERENT resolution path than `settings.local.json`:
it walks up from `$PWD` looking for `.claude/.arth-otel.env` and sources it when
`OTEL_EXPORTER_OTLP_ENDPOINT` is not set in the process environment. A stale `.arth-otel.env`
(written by `scripts/install-arth-otel.sh`, NOT by `/otel-setup`) silently wins over
`settings.local.json` — causing every span to go to the wrong endpoint with no error.

The file may also carry an `OTEL_RESOURCE_ATTRIBUTES` line (written by
`scripts/install-arth-otel.sh`) with `project.cwd`/`project.name` plus the optional
identity keys `project.git_remote` (owner/repo slug) and `arth.group_id` (tenant).
That line exists ONLY in `.arth-otel.env` — it is never a divergence, is never
compared against `settings.local.json`, and MUST be carried through the repair
below verbatim (stripping it would silently drop identity attribution from
Claude Code's native telemetry).

Run this check every time, regardless of whether the config was just written or already existed:

```bash
ARTH_OTEL_ENV_FILE="$REPO_ROOT/.claude/.arth-otel.env"

# Read what the hook will ACTUALLY use (the hook's resolution order):
#   1. env var OTEL_EXPORTER_OTLP_ENDPOINT (set by CC from settings.local.json)
#   2. .claude/.arth-otel.env (sourced by the hook when env var is absent)
#   3. http://localhost:4319 (hardcoded default)
SETTINGS_ENDPOINT=$(jq -r '.env.OTEL_EXPORTER_OTLP_ENDPOINT // empty' "$SETTINGS" 2>/dev/null || echo "")
SETTINGS_PROTOCOL=$(jq -r '.env.OTEL_EXPORTER_OTLP_PROTOCOL // empty' "$SETTINGS" 2>/dev/null || echo "")

ENV_FILE_ENDPOINT=""
ENV_FILE_PROTOCOL=""
ENV_FILE_RESOURCE_ATTRS=""
if [ -f "$ARTH_OTEL_ENV_FILE" ]; then
    ENV_FILE_ENDPOINT=$(grep -E '^OTEL_EXPORTER_OTLP_ENDPOINT=' "$ARTH_OTEL_ENV_FILE" 2>/dev/null \
        | sed 's/^OTEL_EXPORTER_OTLP_ENDPOINT=//' | tr -d '"'"'" || echo "")
    ENV_FILE_PROTOCOL=$(grep -E '^OTEL_EXPORTER_OTLP_PROTOCOL=' "$ARTH_OTEL_ENV_FILE" 2>/dev/null \
        | sed 's/^OTEL_EXPORTER_OTLP_PROTOCOL=//' | tr -d '"'"'" || echo "")
    # Capture the OTEL_RESOURCE_ATTRIBUTES line verbatim (may be `export`-prefixed,
    # may carry project.git_remote / arth.group_id identity keys). NOT part of the
    # divergence compare — only endpoint + protocol are — but the repair writer
    # below must re-append it so identity attribution is never stripped.
    ENV_FILE_RESOURCE_ATTRS=$(grep -E '^(export )?OTEL_RESOURCE_ATTRIBUTES=' "$ARTH_OTEL_ENV_FILE" 2>/dev/null | head -1 || echo "")
fi

# Compute what the hook ACTUALLY resolves to (mirrors hook logic)
# When CC passes env vars to hooks, the env var wins. When CC strips them, .arth-otel.env wins.
# Report both to the user so they can see the divergence clearly.
divergence_found=false

if [ -f "$ARTH_OTEL_ENV_FILE" ] && [ -n "$ENV_FILE_ENDPOINT" ]; then
    if [ -n "$SETTINGS_ENDPOINT" ] && [ "$ENV_FILE_ENDPOINT" != "$SETTINGS_ENDPOINT" ]; then
        divergence_found=true
        echo ""
        echo "⚠ DIVERGENCE DETECTED — two config sources disagree:"
        echo "   settings.local.json:  ENDPOINT=$SETTINGS_ENDPOINT  PROTOCOL=$SETTINGS_PROTOCOL"
        echo "   .claude/.arth-otel.env: ENDPOINT=$ENV_FILE_ENDPOINT  PROTOCOL=$ENV_FILE_PROTOCOL"
        echo ""
        echo "   The hook reads .arth-otel.env when env vars are stripped by the Claude Code launcher."
        echo "   If that happens, spans go to $ENV_FILE_ENDPOINT — not $SETTINGS_ENDPOINT."
        echo ""
    fi

    # Also flag wrong protocol in .arth-otel.env
    if [ -n "$ENV_FILE_PROTOCOL" ] && [ "$ENV_FILE_PROTOCOL" != "http/json" ]; then
        divergence_found=true
        echo "⚠ .claude/.arth-otel.env has OTEL_EXPORTER_OTLP_PROTOCOL=$ENV_FILE_PROTOCOL"
        echo "   The arth engine only accepts http/json — protobuf/gRPC spans are silently dropped."
        echo ""
    fi
fi

if $divergence_found; then
    echo "Do you want to reconcile both sources to match settings.local.json? [Y/n]"
fi
```

If the user confirms reconciliation (or if auto-repair is appropriate), **repair `.arth-otel.env`**:

```bash
# Rewrite .arth-otel.env to match settings.local.json (the authoritative source)
CORRECT_ENDPOINT="$SETTINGS_ENDPOINT"
CORRECT_PROTOCOL="${SETTINGS_PROTOCOL:-http/json}"
CORRECT_HEADERS=$(jq -r '.env.OTEL_EXPORTER_OTLP_HEADERS // empty' "$SETTINGS" 2>/dev/null || echo "")

mkdir -p "$(dirname "$ARTH_OTEL_ENV_FILE")"
cat > "$ARTH_OTEL_ENV_FILE" <<ENVFILE
# Arth OTEL config — written by /otel-setup (reconciled with settings.local.json)
# This file is sourced by hooks/otel-telemetry.sh when CC strips env vars.
OTEL_EXPORTER_OTLP_ENDPOINT="${CORRECT_ENDPOINT}"
OTEL_EXPORTER_OTLP_PROTOCOL="${CORRECT_PROTOCOL}"
ENVFILE
if [ -n "$CORRECT_HEADERS" ]; then
    echo "OTEL_EXPORTER_OTLP_HEADERS=\"${CORRECT_HEADERS}\"" >> "$ARTH_OTEL_ENV_FILE"
fi
if [ -n "$ENV_FILE_RESOURCE_ATTRS" ]; then
    # Preserve the resource-attribute line (project.cwd/project.name plus the
    # optional project.git_remote / arth.group_id identity keys) — repairing
    # endpoint/protocol must never strip identity attribution.
    echo "$ENV_FILE_RESOURCE_ATTRS" >> "$ARTH_OTEL_ENV_FILE"
fi
echo "✓ .claude/.arth-otel.env reconciled — hook will use $CORRECT_ENDPOINT with $CORRECT_PROTOCOL"
```

If `.arth-otel.env` does not exist or is already consistent with `settings.local.json`, report clean:

```bash
if [ ! -f "$ARTH_OTEL_ENV_FILE" ]; then
    echo "✓ No .claude/.arth-otel.env file — hook will use env vars from settings.local.json"
elif ! $divergence_found; then
    echo "✓ .claude/.arth-otel.env is consistent with settings.local.json"
fi
```

### 6.2: Smoke-test the engine (through the hook's resolution path)

Send a tiny OTLP-format span to the configured endpoint and assert it returned 2xx. This proves the endpoint accepts the protocol (catches gRPC-vs-http/json mismatches for the local/Arth-Intelligence path) and the endpoint is reachable from this machine.

**IMPORTANT:** Use the HOOK'S resolved endpoint — not just the settings.local.json value — so this test catches the exact divergence from bug #406. Resolve in the same order the hook does:

```bash
# Mirror the hook's resolution order (env var → .arth-otel.env → default)
HOOK_ENDPOINT="${OTEL_EXPORTER_OTLP_ENDPOINT:-}"
if [ -z "$HOOK_ENDPOINT" ] && [ -f "$ARTH_OTEL_ENV_FILE" ]; then
    HOOK_ENDPOINT=$(grep -E '^OTEL_EXPORTER_OTLP_ENDPOINT=' "$ARTH_OTEL_ENV_FILE" 2>/dev/null \
        | sed 's/^OTEL_EXPORTER_OTLP_ENDPOINT=//' | tr -d '"'"'" || echo "")
fi
[ -z "$HOOK_ENDPOINT" ] && HOOK_ENDPOINT="http://localhost:4319"

HOOK_PROTOCOL="${OTEL_EXPORTER_OTLP_PROTOCOL:-}"
if [ -z "$HOOK_PROTOCOL" ] && [ -f "$ARTH_OTEL_ENV_FILE" ]; then
    HOOK_PROTOCOL=$(grep -E '^OTEL_EXPORTER_OTLP_PROTOCOL=' "$ARTH_OTEL_ENV_FILE" 2>/dev/null \
        | sed 's/^OTEL_EXPORTER_OTLP_PROTOCOL=//' | tr -d '"'"'" || echo "")
fi

# Warn if hook would use a different endpoint than settings.local.json
if [ -n "$SETTINGS_ENDPOINT" ] && [ "$HOOK_ENDPOINT" != "$SETTINGS_ENDPOINT" ]; then
    echo "⚠ Smoke test is using hook-resolved endpoint $HOOK_ENDPOINT"
    echo "  (settings.local.json has $SETTINGS_ENDPOINT — these differ!)"
fi

# Reachability probe: curl /api/health first (faster than a full OTLP POST)
health_code=$(curl -s -o /dev/null -w "%{http_code}" \
    --max-time 3 "${HOOK_ENDPOINT}/api/health" 2>/dev/null || echo "000")
if [ "$health_code" = "000" ]; then
    echo "❌ Hook-resolved endpoint $HOOK_ENDPOINT is unreachable (/api/health timed out or connection refused)"
    echo "   This is the EXACT failure mode from bug #406 — the hook is silently dropping all spans."
    echo "   Fix: run /otel-setup → Local to start the engine, or correct the endpoint above."
fi
```

**Read endpoint from the file and forward auth headers** so cloud collectors (Honeycomb, Datadog) don't 401:

```bash
# Use HOOK_ENDPOINT (resolved above in 6.1b) — tests what the hook actually sends to,
# not just what settings.local.json says. HEADERS comes from settings.local.json (auth).
HEADERS=$(jq -r '.env.OTEL_EXPORTER_OTLP_HEADERS // empty' "$SETTINGS" 2>/dev/null || echo "")

if [ -z "$HOOK_ENDPOINT" ]; then
  echo "⚠ Skipping smoke test — no endpoint resolved"
else
  # Build curl auth header args from OTEL_EXPORTER_OTLP_HEADERS (comma-separated key=value)
  curl_header_args=()
  if [ -n "$HEADERS" ]; then
    IFS=',' read -ra header_pairs <<< "$HEADERS"
    for pair in "${header_pairs[@]}"; do
      pair="${pair#"${pair%%[![:space:]]*}"}"  # trim leading
      pair="${pair%"${pair##*[![:space:]]}"}"  # trim trailing
      key="${pair%%=*}"
      value="${pair#*=}"
      curl_header_args+=(-H "$key: $value")
    done
  fi

  # Minimal OTLP traces payload — single span, all-zero IDs
  SMOKE_PAYLOAD='{"resourceSpans":[{"resource":{"attributes":[{"key":"service.name","value":{"stringValue":"otel-setup-smoke-test"}}]},"scopeSpans":[{"scope":{"name":"otel-setup"},"spans":[{"traceId":"00000000000000000000000000000001","spanId":"0000000000000001","name":"otel-setup-smoke","kind":1,"startTimeUnixNano":"0","endTimeUnixNano":"1"}]}]}]}'

  http_code=$(curl -s -o /tmp/otel-smoke.out -w "%{http_code}" \
    -X POST "$HOOK_ENDPOINT/v1/traces" \
    -H "Content-Type: application/json" \
    "${curl_header_args[@]}" \
    --max-time 5 \
    -d "$SMOKE_PAYLOAD" 2>/dev/null)

  # Truncate engine response to 200 bytes — some collectors return HTML
  body_preview=$(head -c 200 /tmp/otel-smoke.out 2>/dev/null)

  is_localhost=$(echo "$HOOK_ENDPOINT" | grep -qE '^https?://(localhost|127\.0\.0\.1|0\.0\.0\.0)' && echo yes || echo no)

  case "$http_code" in
    2*) echo "✓ Hook-resolved endpoint $HOOK_ENDPOINT accepted test span (HTTP $http_code) — cost data should flow on next session" ;;
    401|403)
      if [ -n "$HEADERS" ]; then
        echo "❌ Endpoint returned HTTP $http_code — auth headers may be wrong. Body: $body_preview"
      else
        echo "❌ Endpoint returned HTTP $http_code — no OTEL_EXPORTER_OTLP_HEADERS set. Cloud endpoints (Honeycomb/Datadog) need an auth header."
      fi ;;
    415)
      echo "❌ Endpoint returned 415 Unsupported Media Type — protocol mismatch. Confirm OTEL_EXPORTER_OTLP_PROTOCOL=http/json was written:"
      echo "    jq '.env.OTEL_EXPORTER_OTLP_PROTOCOL' \"$SETTINGS\""
      ;;
    000|"")
      if [ "$is_localhost" = "yes" ]; then
        echo "❌ Could not reach $HOOK_ENDPOINT. Local engine isn't running. Check: docker ps --filter name=arthai-intelligence"
        echo "   Start it with the start gate (/otel-setup Step 1.4): it checks the files, then runs up -d"
      else
        echo "❌ Could not reach $HOOK_ENDPOINT (timeout or DNS failure). Check connectivity from this machine."
      fi ;;
    4*|5*) echo "❌ Endpoint returned HTTP $http_code. Body: $body_preview" ;;
    *) echo "⚠ Unexpected HTTP code $http_code from $HOOK_ENDPOINT" ;;
  esac
fi
```

### 6.3: Tell the user what's next

If both 6.1 and 6.2 passed:

**Project-local:**
> ✓ OTEL config verified end-to-end:
>   • All 6 env keys written to `<repo>/.claude/settings.local.json`
>   • Engine at `<endpoint>` accepted a test span
>
> **Restart your Claude Code session** to pick up the new env block. Then run any prompt — your session will appear on the dashboard at `http://localhost:3100` with cost / token data populated.

**Global:**
> ✓ OTEL config verified end-to-end:
>   • All 6 env keys written to `<shell profile>`
>   • Engine accepted a test span
>
> Run `source <shell profile>` and **start a new Claude Code session** to pick up the env. Dashboard at `http://localhost:3100`.

**Then offer "Explain this session" inline (optional, non-experimental):**

Telemetry above stands alone. Offer Explain here so a user who is NOT enabling the
experimental Cloud Orchestrator can still turn it on without `/cloud-setup`:

> Telemetry is on ✓. Want the dashboard's **"Explain this session"** AI summary too?
> It calls an LLM directly (separate from your Claude subscription) and is **optional** —
> with no key it hides cleanly and telemetry is unaffected. [y/N]

If **yes**, run the **same provider flow as `/cloud-setup` Step 1** (do not duplicate it —
follow that step): ASK which provider (Anthropic / OpenAI / Gemini / Bedrock / **Ollama** /
**LM Studio**), write the matching var to `~/.arthai/.env`, then recreate the app through the start
gate (base + override if present, so an enabled orchestrator is kept; the `.env` change
is re-checked):
```bash
CL=""; for c in "${CLAUDE_PLUGIN_ROOT}/commands/compose-loopback.py" \
    "${CLAUDE_PLUGIN_ROOT}/skills/otel-setup/compose-loopback.py" \
    "$HOME/.claude-agents/skills/otel-setup/compose-loopback.py"; do
  [ -n "$c" ] && [ -f "$c" ] && { CL="$c"; break; }; done
ARTH_F=("$HOME/.arthai/docker-compose.yml")
[ -f "$HOME/.arthai/docker-compose.override.yml" ] && ARTH_F+=("$HOME/.arthai/docker-compose.override.yml")
if [ -n "$CL" ]; then python3 "$CL" up "${ARTH_F[@]}"   # start gate: verify these exact files, then up -d
else echo "BLOCKED: compose-loopback.py not found; not starting the stack"; false; fi
```
Non-zero means the stack was **not** started: show the output verbatim and stop.
- **LM Studio:** set `LMSTUDIO_HOST` (default `http://host.docker.internal:1234`); the
  loaded model (e.g. **qwen**) is auto-detected via `/v1/models`, so `ARTH_EXPLAIN_MODEL`
  is optional. Keep LM Studio on localhost: `lms server start --bind 127.0.0.1` (never
  bind it to `0.0.0.0`, and don't pass `--cors`). On Docker Desktop the container reaches a
  host server bound to 127.0.0.1 through `host.docker.internal`.
  Native Linux Docker: see the Linux note in customer-docs/docs/configuration.md
  ("Local models step-by-step"); never bind the model server to 0.0.0.0 or a LAN IP.
- **Ollama:** set `OLLAMA_HOST` (default `http://host.docker.internal:11434`, model `llama3.1`).

**Then point to the experimental layer (final next-step):**
> Want to point Arth at a repo to **calibrate / plan a feature live**? That's the
> experimental **Cloud Orchestrator** — run **`/cloud-setup`** and opt in. It needs a
> **Claude** API key (the sandbox is Claude-only for now) and a GitHub token.
> It's optional and doesn't affect telemetry or Explain.

If 6.1 failed (missing keys after write) — show the user the exact missing key and re-run Step 5 to repair.

If 6.2 failed (smoke test) — diagnose:
- 415: PROTOCOL key wasn't written or is set to gRPC. Check the file with `jq '.env.OTEL_EXPORTER_OTLP_PROTOCOL' "$SETTINGS"`. Also check `.claude/.arth-otel.env` for a stale `OTEL_EXPORTER_OTLP_PROTOCOL` value.
- Connection refused / timeout to the hook-resolved endpoint: engine container isn't running or the endpoint is wrong. Start it with the **start gate** (Step 1.4), never a bare `compose up`. If `.claude/.arth-otel.env` has a stale endpoint (Step 6.1b would have flagged this), repair it first.
- Endpoint mismatch (hook-resolved ≠ settings.local.json): run Step 6.1b repair to reconcile both sources.
- Other: print the engine response body and let the user investigate.

### 6.4: Reboot durability check

Check that the Arth Intelligence containers (if they exist on this machine) have `restart: unless-stopped`. Customers who set up before this PR have an old compose file where only `watchtower` had a restart policy — their engine and DB silently stay stopped after a Mac/Docker reboot. Detect and offer a one-line migration.

The check natural-gates on container existence: if neither `arthai-intelligence` nor `arthai-db` is running on this host, skip silently — Cloud/Custom users don't have our containers, and first-time Local setups already wrote the new compose template with the right policy.

```bash
needs_migration=()
checked_any=false

for c in arthai-intelligence arthai-db; do
  if ! docker inspect "$c" >/dev/null 2>&1; then
    continue  # container doesn't exist — Cloud/Custom user or first-time setup
  fi
  checked_any=true
  policy=$(docker inspect --format '{{.HostConfig.RestartPolicy.Name}}' "$c" 2>/dev/null || echo "")
  case "$policy" in
    unless-stopped|always|on-failure) ;;  # OK
    no|"") needs_migration+=("$c") ;;
  esac
done

if [ "$checked_any" = "true" ]; then
  if [ ${#needs_migration[@]} -gt 0 ]; then
    echo ""
    echo "⚠ Reboot durability — your existing containers have no restart policy:"
    for c in "${needs_migration[@]}"; do echo "    • $c"; done
    echo ""
    echo "  After your next Mac/Docker reboot, these containers will stay STOPPED."
    echo "  Native OTEL traffic will silently drop until you manually start them."
    echo ""
    echo "  Fix: first recreate the stack through the start gate (Step 1.4 block; it"
    echo "  refuses anything published beyond 127.0.0.1), or re-run /otel-setup → Local"
    echo "  (the template sets restart: unless-stopped on all services). Only if a"
    echo "  container still has no restart policy after that, run:"
    echo "    docker update --restart unless-stopped ${needs_migration[*]}"
    echo "  (Never on containers the gate hasn't checked: an old LAN-bound container"
    echo "  would then come back on 0.0.0.0 after every reboot.)"
  else
    echo "✓ All Arth Intelligence containers will auto-restart after a reboot."
  fi
fi
```

Behavior in each scenario:

| Scenario | Containers exist? | Outcome |
|---|---|---|
| First-time Local setup | Yes (just created) — new template has `unless-stopped` | "✓ All containers will auto-restart" |
| Existing Local customer with legacy compose | Yes — `RestartPolicy: no` | Migration prompt + `docker update` one-liner |
| Existing Local customer already migrated | Yes — `RestartPolicy: unless-stopped` | "✓ All containers will auto-restart" |
| Cloud / Custom (no local containers) | No | Silent skip (no false alarm) |
| Local user who manually ran `docker rm` | No | Silent skip (treated like Cloud) |

## Step 6b: Create marker file

```bash
mkdir -p ~/.arthai
touch ~/.arthai/otel-configured
```

This prevents the hook from re-prompting on future sessions.

## Step 7: Test connectivity (optional)

Ask if they want to test the connection:

```bash
curl -s -o /dev/null -w "%{http_code}" -X POST \
  -H "Content-Type: application/json" \
  ${OTEL_EXPORTER_OTLP_HEADERS:+-H "Authorization: ${OTEL_EXPORTER_OTLP_HEADERS#Authorization=}"} \
  -d '{}' \
  "${OTEL_EXPORTER_OTLP_ENDPOINT}/v1/traces"
```

- 200, 400, 405, 415, 422 = endpoint is reachable (success)
- Connection refused = endpoint not running
- 401, 403 = bad API key

## Step 8: Tell the user how to update later (Local Docker only)

Only relevant if they chose Local Docker (option 2). Tell them:

> **Updates are automatic.** A `watchtower` sidecar shipped in your compose file
> checks once a day and pulls new versions of Arth Intelligence. Your trace data
> stays in the `arthai_data` volume across updates — never destroyed.
>
> To force an update right now without waiting, pull and restart through the
> start gate (it re-checks the files for LAN exposure before starting):
>
> ```sh
> docker compose -f ~/.arthai/docker-compose.yml pull
> # then run the start gate block from /otel-setup Step 1.4
> ```
>
> **Never run `docker compose -f ~/.arthai/docker-compose.yml down -v`** — the
> `-v` flag drops the volume and erases every session. Plain `down` is safe.
>
> See Step 8f, *Updating Arth Intelligence*, in the getting-started guide for the full picture (skill updates, compose-file updates, opt-out).

## Cost

Negligible — inline tools only (jq, bash, .claude/settings.local.json I/O) + AskUserQuestion. No agent spawns.
