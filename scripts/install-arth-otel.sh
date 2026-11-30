#!/usr/bin/env bash
# install-arth-otel.sh — connect any Claude Code project to Arth Intelligence
#
# One-shot setup:
#   1. Verifies the Arth engine is running (or tells you how to start it)
#   2. Symlinks otel-telemetry.sh into <project>/.claude/hooks/
#   3. Merges 22 OTEL hook-defs into <project>/.claude/settings.json
#   4. Registers the project with Arth (POST /api/projects)
#   5. Backfills historical sessions from ~/.claude/projects/<project-slug>/*.jsonl
#   6. Writes per-project env wiring to <project>/.claude/.arth-otel.env
#
# After this runs, opening a Claude Code session in the target project will
# stream OTLP spans live to Arth; historical sessions are already visible.
#
# Usage:
#   scripts/install-arth-otel.sh <project-root>           # default: the current directory
#   scripts/install-arth-otel.sh ~/projects/shop
#   scripts/install-arth-otel.sh ~/my-project --endpoint http://localhost:4319
#   scripts/install-arth-otel.sh . --token <token>        # OTLP auth (or ARTH_OTEL_TOKEN / ARTH_PLATFORM_TOKEN)
#   scripts/install-arth-otel.sh . --no-backfill          # skip JSONL backfill
#   scripts/install-arth-otel.sh . --dry-run              # preflight only, no writes
#
# Exit codes:
#   0 — success
#   1 — usage error
#   2 — target or toolkit files missing
#   3 — arth engine unreachable (when backfill/registration requested)
#   4 — merge/registration failed

set -euo pipefail

# Load the shared platform token (single source of truth) if present, so the
# OTLP service token can fall back to ARTH_PLATFORM_TOKEN without a separate
# paste. Guarded so it never trips `set -e` when the file is absent/unreadable.
set -a; [ -f "$HOME/.arthai/.env" ] && . "$HOME/.arthai/.env" 2>/dev/null || true; set +a

TOOLKIT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MERGE_HELPER="$TOOLKIT_ROOT/scripts/merge-otel-hooks.sh"

# --- Colors ---
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[0;33m'
CYAN='\033[0;36m'
BLUE='\033[0;34m'
BOLD='\033[1m'
NC='\033[0m'

log()  { printf "%b\n" "$*"; }
step() { log "\n${BOLD}${BLUE}==>${NC} ${BOLD}$*${NC}"; }
info() { log "${CYAN}→${NC} $*"; }
ok()   { log "${GREEN}✓${NC} $*"; }
warn() { log "${YELLOW}!${NC} $*"; }
err()  { log "${RED}✗${NC} $*" >&2; }

# --- Defaults ---
TARGET="$PWD"   # no <project-root> given: the current directory
# Arth engine endpoint — prefer ARTH_ENGINE_URL, then OTEL_EXPORTER_OTLP_ENDPOINT only
# if it looks like arth (port 4319), otherwise default to arth's canonical port.
# This way an existing OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318 (Grafana)
# doesn't accidentally become the arth endpoint.
if [ -n "${ARTH_ENGINE_URL:-}" ]; then
    ENDPOINT="$ARTH_ENGINE_URL"
elif [[ "${OTEL_EXPORTER_OTLP_ENDPOINT:-}" == *":4319"* ]]; then
    ENDPOINT="$OTEL_EXPORTER_OTLP_ENDPOINT"
else
    ENDPOINT="http://localhost:4319"
fi
BACKFILL=1
DRY_RUN=0
ENABLE_NATIVE_TELEMETRY=1   # recommend CLAUDE_CODE_ENABLE_TELEMETRY=1 by default
# Optional service token sent as Authorization: Bearer on OTLP exports
# (arth-intelligence#233 phase 2). The engine ignores it until AUTH_ENABLED=true.
# Precedence: --token flag (below) > ARTH_OTEL_TOKEN > shared ARTH_PLATFORM_TOKEN.
OTEL_TOKEN="${ARTH_OTEL_TOKEN:-${ARTH_PLATFORM_TOKEN:-}}"

# --- Parse args ---
positional=()
while [ $# -gt 0 ]; do
    case "$1" in
        --endpoint)       ENDPOINT="$2"; shift 2 ;;
        --endpoint=*)     ENDPOINT="${1#*=}"; shift ;;
        --token)          OTEL_TOKEN="$2"; shift 2 ;;
        --token=*)        OTEL_TOKEN="${1#*=}"; shift ;;
        --no-backfill)    BACKFILL=0; shift ;;
        --no-native)      ENABLE_NATIVE_TELEMETRY=0; shift ;;
        --dry-run)        DRY_RUN=1; shift ;;
        -h|--help)
            sed -n '2,26p' "$0" | sed 's/^# \{0,1\}//'
            exit 0
            ;;
        --*)
            err "unknown flag: $1"
            exit 1
            ;;
        *)
            positional+=("$1"); shift ;;
    esac
done

if [ ${#positional[@]} -gt 0 ]; then
    TARGET="${positional[0]}"
fi

# Expand ~ and resolve absolute path
TARGET="${TARGET/#\~/$HOME}"
if [ ! -d "$TARGET" ]; then
    err "target project does not exist: $TARGET"
    exit 2
fi
TARGET="$(cd "$TARGET" && pwd)"

PROJECT_NAME="$(basename "$TARGET")"
# Claude Code's session slug preserves the leading `/` as `-`, so an absolute
# path `/Users/<name>/project` becomes `-Users-<name>-project`, not `Users-<name>-project`.
SESSION_SLUG="$(echo "$TARGET" | sed 's|/|-|g')"
CLAUDE_SESSIONS_DIR="${HOME}/.claude/projects/${SESSION_SLUG}"

# F1/F2 identity for native-telemetry resource attribution.
# Slug: prefer the cached ARTH_MEMORY_SCOPE_KEY in .claude/.arth-memory.env
# (UNTRUSTED — parsed line-wise with grep+cut, never sourced), else normalize
# `git remote get-url origin` byte-identical to cmd_scope_key in
# skills/_lib/arth-memory.sh. Both values are allowlisted to [A-Za-z0-9._/-],
# which cannot contain ',' or '=', so the OTEL_RESOURCE_ATTRIBUTES KV format
# stays safe. Empty → the key is omitted from the env line entirely.
GIT_REMOTE_SLUG=""
if [ -f "$TARGET/.claude/.arth-memory.env" ]; then
    GIT_REMOTE_SLUG="$(grep -m1 '^ARTH_MEMORY_SCOPE_KEY=' "$TARGET/.claude/.arth-memory.env" 2>/dev/null | cut -d= -f2- || true)"
    case "$GIT_REMOTE_SLUG" in
        *[!A-Za-z0-9._/-]*) GIT_REMOTE_SLUG="" ;;
    esac
fi
if [ -z "$GIT_REMOTE_SLUG" ]; then
    origin_url="$(git -C "$TARGET" remote get-url origin 2>/dev/null || true)"
    if [ -n "$origin_url" ]; then
        origin_url="${origin_url%.git}"
        case "$origin_url" in
            git@*:*)             GIT_REMOTE_SLUG="${origin_url#*:}" ;;
            ssh://*)             GIT_REMOTE_SLUG="$(printf '%s' "$origin_url" | sed -E 's#^ssh://[^/]+/##')" ;;
            https://*|http://*)  GIT_REMOTE_SLUG="$(printf '%s' "$origin_url" | sed -E 's#^https?://[^/]+/##')" ;;
        esac
        case "$GIT_REMOTE_SLUG" in
            *[!A-Za-z0-9._/-]*) GIT_REMOTE_SLUG="" ;;
        esac
    fi
fi
# Tenant (F2): arth-memory MCP env in settings.local.json. jq absent / key
# missing → empty, and arth.group_id is omitted — never defaulted on the wire.
ARTH_GROUP_ID_VAL=""
if [ -f "$TARGET/.claude/settings.local.json" ] && command -v jq >/dev/null 2>&1; then
    ARTH_GROUP_ID_VAL="$(jq -r '.mcpServers["arth-memory"].env.ARTH_GROUP_ID // empty' "$TARGET/.claude/settings.local.json" 2>/dev/null || true)"
    case "$ARTH_GROUP_ID_VAL" in
        *[!A-Za-z0-9._/-]*) ARTH_GROUP_ID_VAL="" ;;
    esac
fi

log "${BOLD}Install Arth OTEL bridge${NC}"
log "  project:         ${BOLD}$TARGET${NC}"
log "  arth endpoint:   $ENDPOINT"
log "  session slug:    $SESSION_SLUG"
log "  backfill JSONL:  $([ $BACKFILL -eq 1 ] && echo yes || echo no)"
log "  dry-run:         $([ $DRY_RUN -eq 1 ] && echo yes || echo no)"

# --- Step 1: Preflight ---
step "1/6  Preflight"

if [ ! -f "$MERGE_HELPER" ]; then
    err "merge helper missing: $MERGE_HELPER"
    exit 2
fi
ok "merge helper present"

if [ ! -x "$MERGE_HELPER" ]; then
    chmod +x "$MERGE_HELPER"
    info "made merge helper executable"
fi

if ! command -v python3 >/dev/null 2>&1; then
    err "python3 is required (used for JSON merging)"
    exit 2
fi
ok "python3 available"

if ! command -v curl >/dev/null 2>&1; then
    err "curl is required (used to reach arth engine)"
    exit 2
fi
ok "curl available"

# --- Step 2: Arth health check ---
step "2/6  Check Arth engine"

arth_reachable=0
health_code="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 3 "$ENDPOINT/api/health" 2>/dev/null || echo 000)"
if [[ "$health_code" =~ ^2[0-9][0-9]$ ]]; then
    # Verify it's actually arth (not just any service on that port) by probing /api/projects
    projects_code="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 3 "$ENDPOINT/api/projects" 2>/dev/null || echo 000)"
    if [[ "$projects_code" =~ ^2[0-9][0-9]$ ]]; then
        arth_reachable=1
        ok "arth engine reachable at $ENDPOINT (health=$health_code, projects=$projects_code)"
    else
        warn "$ENDPOINT/api/health returned $health_code but /api/projects returned $projects_code"
        warn "this doesn't look like arth — is something else running on this port?"
        warn "try: --endpoint http://localhost:4319  (arth default)"
    fi
else
    warn "arth engine not reachable at $ENDPOINT (got HTTP $health_code)"
    warn "to start it:"
    warn "    cd ~/ArthAI/arth && pnpm db:up && pnpm dev"
    if [ $BACKFILL -eq 1 ] || [ $DRY_RUN -eq 0 ]; then
        warn "continuing — the hook will still install, but registration+backfill need arth running."
    fi
fi

# --- Step 3: Install hook + merge settings ---
step "3/6  Install hook + merge settings.json"

if [ $DRY_RUN -eq 1 ]; then
    info "DRY-RUN: would call: $MERGE_HELPER \"$TARGET\""
else
    if ! bash "$MERGE_HELPER" "$TARGET"; then
        err "merge helper failed"
        exit 4
    fi
fi

# --- Step 4: Write per-project env file ---
step "4/6  Write per-project env wiring"

ENV_FILE="$TARGET/.claude/.arth-otel.env"
# Identity attrs appended only when derivable — with neither resolvable the
# line is byte-identical to what this script always wrote.
RESOURCE_ATTRS="service.name=claude-agents,project.cwd=$TARGET,project.name=$PROJECT_NAME"
if [ -n "$GIT_REMOTE_SLUG" ]; then
    RESOURCE_ATTRS="$RESOURCE_ATTRS,project.git_remote=$GIT_REMOTE_SLUG"
fi
if [ -n "$ARTH_GROUP_ID_VAL" ]; then
    RESOURCE_ATTRS="$RESOURCE_ATTRS,arth.group_id=$ARTH_GROUP_ID_VAL"
fi
ENV_CONTENT="# Generated by install-arth-otel.sh on $(date -u +%Y-%m-%dT%H:%M:%SZ)
# Source this before opening Claude Code to stream spans to Arth Intelligence.
# Example: source .claude/.arth-otel.env && claude

export OTEL_EXPORTER_OTLP_ENDPOINT=\"$ENDPOINT\"
export OTEL_SERVICE_NAME=\"claude-agents\"
export OTEL_RESOURCE_ATTRIBUTES=\"$RESOURCE_ATTRS\"
"
if [ -n "$OTEL_TOKEN" ]; then
    ENV_CONTENT="${ENV_CONTENT}
# Service token on every OTLP export (arth-intelligence#233 phase 2). %20 — the
# W3C env form takes baggage-octet values; consumers URL-decode to \"Bearer <token>\".
export OTEL_EXPORTER_OTLP_HEADERS=\"Authorization=Bearer%20$OTEL_TOKEN\"
"
fi
if [ $ENABLE_NATIVE_TELEMETRY -eq 1 ]; then
    ENV_CONTENT="${ENV_CONTENT}
# Enable Claude Code's native OTEL (token counts + cost tier). Optional but recommended.
export CLAUDE_CODE_ENABLE_TELEMETRY=1
"
fi

if [ $DRY_RUN -eq 1 ]; then
    info "DRY-RUN: would write: $ENV_FILE"
    log "----- content preview -----"
    log "$ENV_CONTENT"
    log "----- end preview -----"
else
    printf "%s" "$ENV_CONTENT" > "$ENV_FILE"
    ok "wrote $ENV_FILE"
fi

# --- Step 5: Register project with Arth ---
step "5/6  Register project with Arth"

if [ $arth_reachable -eq 0 ]; then
    warn "skipping registration — arth not reachable"
elif [ $DRY_RUN -eq 1 ]; then
    info "DRY-RUN: would POST $ENDPOINT/api/projects (name=$PROJECT_NAME path=$TARGET)"
else
    # Build request body and POST. Arth's POST /api/projects is idempotent by path.
    body="$(python3 -c "
import json
print(json.dumps({'name': '$PROJECT_NAME', 'path': '$TARGET', 'slug': '$SESSION_SLUG'}))
")"
    if resp="$(curl -sS --max-time 5 -X POST -H 'Content-Type: application/json' -d "$body" "$ENDPOINT/api/projects" 2>&1)"; then
        ok "project registered: $resp"
    else
        warn "registration returned non-zero (arth may not support /api/projects POST yet)"
        warn "response: $resp"
        warn "continuing — the project will still appear after first span is ingested."
    fi
fi

# --- Step 6: Backfill historical JSONL ---
step "6/6  Backfill historical JSONL sessions"

if [ $BACKFILL -eq 0 ]; then
    info "backfill skipped (--no-backfill)"
elif [ $arth_reachable -eq 0 ]; then
    warn "skipping backfill — arth not reachable"
elif [ ! -d "$CLAUDE_SESSIONS_DIR" ]; then
    info "no historical sessions found at $CLAUDE_SESSIONS_DIR"
    info "(will populate as you use Claude Code in this project)"
else
    session_count="$(find "$CLAUDE_SESSIONS_DIR" -type f -name '*.jsonl' 2>/dev/null | wc -l | tr -d ' ')"
    info "found $session_count JSONL session file(s) at $CLAUDE_SESSIONS_DIR"

    if [ "$session_count" -eq 0 ]; then
        info "nothing to backfill"
    elif [ $DRY_RUN -eq 1 ]; then
        info "DRY-RUN: would POST each JSONL to $ENDPOINT/api/ingest/jsonl"
    else
        # Try arth's JSONL ingest endpoint. If it doesn't exist, fall back to a kick
        # that tells arth to re-scan the directory.
        backfilled=0
        failed=0
        while IFS= read -r -d '' jsonl; do
            if curl -sS --max-time 10 -X POST \
                -H 'Content-Type: application/x-ndjson' \
                -H "X-Project-Path: $TARGET" \
                --data-binary "@$jsonl" \
                "$ENDPOINT/api/ingest/jsonl" >/dev/null 2>&1; then
                backfilled=$((backfilled + 1))
            else
                failed=$((failed + 1))
            fi
        done < <(find "$CLAUDE_SESSIONS_DIR" -type f -name '*.jsonl' -print0)

        if [ $backfilled -gt 0 ]; then
            ok "backfilled $backfilled session file(s)"
        fi
        if [ $failed -gt 0 ]; then
            warn "$failed file(s) not accepted — /api/ingest/jsonl may not be live yet"
            warn "falling back to scan trigger…"
            if curl -sS --max-time 5 -X POST \
                -H 'Content-Type: application/json' \
                -d "{\"path\":\"$TARGET\"}" \
                "$ENDPOINT/api/projects/scan" >/dev/null 2>&1; then
                ok "arth scan triggered — historical sessions will import asynchronously"
            else
                warn "scan endpoint also unavailable — arth's parser may need to be invoked manually:"
                warn "    cd ~/ArthAI/arth && pnpm --filter engine run scan -- --project $TARGET"
            fi
        fi
    fi
fi

# --- Done ---
log ""
log "${GREEN}${BOLD}✓ Arth OTEL bridge installed${NC} for $PROJECT_NAME"
log ""
log "${BOLD}What happens next:${NC}"
log "  • Source the env file before opening Claude Code:"
log "      ${CYAN}cd $TARGET && source .claude/.arth-otel.env${NC}"
log "  • Or add to your shell profile for persistent wiring."
log "  • Run your normal Claude Code session. Spans stream to Arth in real time."
log "  • Historical sessions are already imported (if backfill succeeded)."
log ""
log "${BOLD}Verify it's working:${NC}"
log "  • Dashboard:   ${CYAN}http://localhost:3000${NC}"
log "  • Project list: ${CYAN}curl $ENDPOINT/api/projects${NC}"
log "  • Trace list:   ${CYAN}curl $ENDPOINT/api/traces?project=$PROJECT_NAME${NC}"
log ""
log "${BOLD}Disable at any time:${NC}"
log "  • export OTEL_DISABLED=true     (hook exits 0 immediately)"
log "  • Or unset OTEL_EXPORTER_OTLP_ENDPOINT"
log ""
