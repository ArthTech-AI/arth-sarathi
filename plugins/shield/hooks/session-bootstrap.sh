#!/bin/bash
# SessionStart hook: Gather project context and inject a compact briefing.
# Runs once when Claude Code opens. Outputs 2-5 lines of context.
# Non-blocking — degrades gracefully if tools are missing.
#
# stdout is injected as context into the conversation.

set -euo pipefail

PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(pwd)}"

# ---------------------------------------------------------------------------
# Clear triage marker — forces full routing table on first message
# ---------------------------------------------------------------------------
rm -f "$PROJECT_DIR/.claude/.triage-full-emitted" 2>/dev/null || true

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# Check if a command exists silently
has_cmd() { command -v "$1" &>/dev/null; }

# Run a command with timeout, return empty on failure
# Uses perl fallback on macOS where GNU timeout doesn't exist
safe_run() {
    local timeout_s="${1:-3}"
    shift
    if command -v timeout &>/dev/null; then
        timeout "$timeout_s" "$@" 2>/dev/null || true
    else
        # macOS fallback: run directly (no timeout protection, but at least it works)
        "$@" 2>/dev/null || true
    fi
}

# ---------------------------------------------------------------------------
# 1. Project detection
# ---------------------------------------------------------------------------

project_name=$(basename "$PROJECT_DIR")
claude_md_exists=false
[ -f "$PROJECT_DIR/CLAUDE.md" ] && claude_md_exists=true

# Detect greenfield vs brownfield
is_greenfield=true
if $claude_md_exists; then
    is_greenfield=false
elif [ -f "$PROJECT_DIR/package.json" ] || [ -f "$PROJECT_DIR/requirements.txt" ] || \
     [ -f "$PROJECT_DIR/go.mod" ] || [ -f "$PROJECT_DIR/Cargo.toml" ] || \
     [ -f "$PROJECT_DIR/pyproject.toml" ] || [ -f "$PROJECT_DIR/setup.py" ] || \
     [ -f "$PROJECT_DIR/setup.cfg" ] || [ -f "$PROJECT_DIR/Pipfile" ] || \
     [ -d "$PROJECT_DIR/src" ] || [ -d "$PROJECT_DIR/app" ]; then
    is_greenfield=false
else
    # A Python repo can be just modules at the top level (no manifest, no src/).
    for _gf_py in "$PROJECT_DIR"/*.py; do
        [ -f "$_gf_py" ] && is_greenfield=false && break
    done
fi

# ---------------------------------------------------------------------------
# 2. Git context (fast — local only)
# ---------------------------------------------------------------------------

branch=""
uncommitted=0
ahead_behind=""
last_commit=""
stash_count=0
has_git=false

if [ -d "$PROJECT_DIR/.git" ]; then
    has_git=true
    cd "$PROJECT_DIR"

    branch=$(safe_run 2 git rev-parse --abbrev-ref HEAD)
    uncommitted=$(safe_run 2 git status --short | wc -l | tr -d ' ')

    # Ahead/behind remote
    upstream=$(safe_run 2 git rev-parse --abbrev-ref '@{upstream}') || true
    if [ -n "$upstream" ]; then
        local_rev=$(safe_run 2 git rev-parse HEAD)
        remote_rev=$(safe_run 2 git rev-parse "$upstream")
        if [ "$local_rev" != "$remote_rev" ]; then
            ahead=$(safe_run 2 git rev-list --count "$upstream..HEAD")
            behind=$(safe_run 2 git rev-list --count "HEAD..$upstream")
            parts=()
            [ "${ahead:-0}" -gt 0 ] && parts+=("${ahead} ahead")
            [ "${behind:-0}" -gt 0 ] && parts+=("${behind} behind")
            if [ ${#parts[@]} -gt 0 ]; then
                ahead_behind=$(IFS=', '; echo "${parts[*]}")
            fi
        fi
    fi

    # Last commit (short)
    last_commit=$(safe_run 2 git log -1 --format='%s (%cr)' 2>/dev/null) || true

    # Stash count
    stash_count=$(safe_run 2 git stash list | wc -l | tr -d ' ')

    cd - >/dev/null 2>&1 || true
fi

# ---------------------------------------------------------------------------
# 3. Environment health (from CLAUDE.md + docker + alembic)
# ---------------------------------------------------------------------------

docker_status=""
alembic_status=""
mcp_status=""

# Docker container health (if docker is available and CLAUDE.md mentions docker)
if has_cmd docker && docker info &>/dev/null 2>&1; then
    running_containers=$(safe_run 3 docker ps --format '{{.Names}}' | tr '\n' ' ')
    # Check common DB containers
    for svc in postgres redis mysql mongo; do
        if echo "$running_containers" | grep -qi "$svc"; then
            docker_status="${docker_status}${svc} ✓ "
        else
            # Only flag if the project likely uses this service
            if [ -f "$PROJECT_DIR/docker-compose.yml" ] && grep -qi "$svc" "$PROJECT_DIR/docker-compose.yml" 2>/dev/null; then
                docker_status="${docker_status}${svc} ✗ "
            fi
        fi
    done
    docker_status=$(echo "$docker_status" | sed 's/ $//')
fi

# Alembic migration status (if alembic dir exists)
if [ -d "$PROJECT_DIR/backend/migrations" ] || [ -d "$PROJECT_DIR/migrations" ] || [ -d "$PROJECT_DIR/alembic" ]; then
    # Find the venv
    venv_activate=""
    for v in "$PROJECT_DIR/backend/.venv/bin/activate" "$PROJECT_DIR/.venv/bin/activate" "$PROJECT_DIR/venv/bin/activate"; do
        if [ -f "$v" ]; then
            venv_activate="$v"
            break
        fi
    done

    if [ -n "$venv_activate" ]; then
        alembic_dir=""
        for d in "$PROJECT_DIR/backend" "$PROJECT_DIR"; do
            if [ -f "$d/alembic.ini" ]; then
                alembic_dir="$d"
                break
            fi
        done

        if [ -n "$alembic_dir" ]; then
            current=$(cd "$alembic_dir" && source "$venv_activate" && safe_run 3 alembic current 2>/dev/null | head -1 | awk '{print $1}') || true
            head_rev=$(cd "$alembic_dir" && source "$venv_activate" && safe_run 3 alembic heads 2>/dev/null | head -1 | awk '{print $1}') || true
            if [ -n "$current" ] && [ -n "$head_rev" ]; then
                if [ "$current" = "$head_rev" ]; then
                    alembic_status="✓"
                else
                    alembic_status="⚠ pending migrations"
                fi
            fi
        fi
    fi
fi

# Railway MCP check (if configured)
if has_cmd railway; then
    railway_check=$(safe_run 3 railway whoami 2>&1) || true
    if echo "$railway_check" | grep -qi "error\|not logged\|unauthenticated"; then
        mcp_status="Railway: expired (run railway login)"
    fi
fi

# ---------------------------------------------------------------------------
# 4. GitHub context (if gh available — PRs, issues)
# ---------------------------------------------------------------------------

pr_summary=""
issue_summary=""

if has_cmd gh && $has_git; then
    cd "$PROJECT_DIR"

    # My open PRs
    my_prs=$(safe_run 5 gh pr list --author @me --json number,title,reviewDecision,comments --limit 5 2>/dev/null) || true
    if [ -n "$my_prs" ] && [ "$my_prs" != "[]" ]; then
        pr_count=$(echo "$my_prs" | python3 -c "import json,sys; print(len(json.load(sys.stdin)))" 2>/dev/null) || true
        if [ "${pr_count:-0}" -gt 0 ]; then
            pr_summary="${pr_count} open PR(s)"
            # Check for unresolved review comments
            needs_review=$(echo "$my_prs" | python3 -c "
import json,sys
prs=json.load(sys.stdin)
needs=sum(1 for p in prs if p.get('reviewDecision') in ('CHANGES_REQUESTED',None) and p.get('comments',0)>0)
if needs: print(f', {needs} need attention')
" 2>/dev/null) || true
            pr_summary="${pr_summary}${needs_review}"
        fi
    fi

    # My assigned issues
    my_issues=$(safe_run 5 gh issue list --assignee @me --json number,title --limit 5 2>/dev/null) || true
    if [ -n "$my_issues" ] && [ "$my_issues" != "[]" ]; then
        issue_count=$(echo "$my_issues" | python3 -c "import json,sys; print(len(json.load(sys.stdin)))" 2>/dev/null) || true
        if [ "${issue_count:-0}" -gt 0 ]; then
            issue_summary="${issue_count} assigned issue(s)"
        fi
    fi

    cd - >/dev/null 2>&1 || true
fi

# ---------------------------------------------------------------------------
# 5. Active plans
# ---------------------------------------------------------------------------

active_plan=""
if [ -d "$PROJECT_DIR/.claude/plans" ]; then
    plan_files=$(find "$PROJECT_DIR/.claude/plans" -name "*.md" -newer "$PROJECT_DIR/.claude" 2>/dev/null | head -1) || true
    if [ -n "$plan_files" ]; then
        active_plan=$(basename "$plan_files")
    fi
fi

# ---------------------------------------------------------------------------
# 5b. Extensions framework loading (zero overhead when not configured)
# ---------------------------------------------------------------------------
#
# Compliance/security/testing extension packs are opt-in per-project. If the
# user has enabled any packs via /extensions enable, this section loads the
# enabled-pack list into CLAUDE_EXTENSIONS_LOADED for downstream skills to
# consume via skills/_lib/extensions-context.sh.
#
# Zero-overhead guarantee: single `[ -f ]` test when no packs are enabled.

extensions_status=""
_ext_enabled="$PROJECT_DIR/.claude/extensions/.enabled.json"
if [ -f "$_ext_enabled" ] && [ -s "$_ext_enabled" ] && has_cmd jq; then
    _enabled_packs=$(jq -r '.enabled[]? | select((.enabled // true) == true) | .pack_id' "$_ext_enabled" 2>/dev/null | paste -sd "," - || true)
    _waiver_count=$(jq -r '.waivers | length // 0' "$_ext_enabled" 2>/dev/null || echo 0)
    if [ -n "${_enabled_packs:-}" ]; then
        export CLAUDE_EXTENSIONS_LOADED="$_enabled_packs"
        # Display: "extensions: security/baseline ✓ testing/property-based ✓"
        _pretty=$(echo "$_enabled_packs" | sed 's/,/ ✓ /g')
        extensions_status="extensions: ${_pretty} ✓"
        [ "${_waiver_count:-0}" -gt 0 ] && extensions_status="$extensions_status (${_waiver_count} waiver$([ ${_waiver_count} -ne 1 ] && echo s))"
    fi
fi

# ---------------------------------------------------------------------------
# 5c. OTEL endpoint reachability check (fast, non-blocking)
#     Only runs when telemetry appears to be configured.
#     Mirrors the hook's resolution order: env var → .arth-otel.env → default.
#     Emits ONE stderr warning if the resolved endpoint is unreachable.
#     Never blocks the session (always exits gracefully, timeout-bounded).
# ---------------------------------------------------------------------------

_otel_ep=""
_arth_otel_env_file="$PROJECT_DIR/.claude/.arth-otel.env"

# Check if OTEL appears configured (env var or .arth-otel.env or CC telemetry flag)
_otel_configured=false
if [ "${CLAUDE_CODE_ENABLE_TELEMETRY:-}" = "1" ] || \
   [ -n "${OTEL_EXPORTER_OTLP_ENDPOINT:-}" ] || \
   [ -f "$_arth_otel_env_file" ]; then
    _otel_configured=true
fi

otel_status=""
if $_otel_configured; then
    # Resolve endpoint using same order as otel-telemetry.sh hook
    _otel_ep="${OTEL_EXPORTER_OTLP_ENDPOINT:-}"

    if [ -z "$_otel_ep" ] && [ -f "$_arth_otel_env_file" ]; then
        # Source .arth-otel.env in a subshell to avoid polluting our environment
        _otel_ep=$(bash -c ". \"$_arth_otel_env_file\" 2>/dev/null && printf '%s' \"\${OTEL_EXPORTER_OTLP_ENDPOINT:-}\"" 2>/dev/null || echo "")
    fi

    # AC-1 compat: if CC telemetry is enabled but no explicit endpoint, use arth default
    if [ -z "$_otel_ep" ] && [ "${CLAUDE_CODE_ENABLE_TELEMETRY:-}" = "1" ]; then
        _otel_ep="http://localhost:4319"
    fi

    # Strip trailing slash
    _otel_ep="${_otel_ep%/}"

    if [ -n "$_otel_ep" ]; then
        # Fast reachability probe — /api/health, 1s timeout, no output
        # curl already prints 000 on a connection failure; `|| echo 000` would
        # append a second one ("000000") and the unreachable branch never ran.
        _otel_health_code=$(curl -s -o /dev/null -w "%{http_code}" \
            --max-time 1 "${_otel_ep}/api/health" 2>/dev/null || true)
        [ -n "$_otel_health_code" ] || _otel_health_code="000"
        if [ "$_otel_health_code" = "000" ]; then
            echo "⚠ arth OTEL endpoint ${_otel_ep} unreachable — telemetry/owner data won't reach the dashboard. Run /otel-setup." >&2
            otel_status="Intelligence: ✗ unreachable"
        else
            otel_status="Intelligence: on"
        fi
    fi
fi

# ---------------------------------------------------------------------------
# 5d. arth-memory probe (fast, non-blocking; mirrors the OTEL probe above)
#     Gate: skills/_lib/arth-memory.sh status != not_configured. When the lib
#     is missing OR status is not_configured (off/unconfigured), this block
#     emits NOTHING and writes no env file — byte-identical session for
#     unconfigured users (US-4/F8). Never blocks; every subprocess is
#     timeout-guarded and failures degrade to the "down" briefing line.
#
#     MUST include the plugin-root lib fallback verbatim (per
#     hooks/pre-task-context.sh:138-139) or marketplace/plugin installs never
#     resolve the lib and always show no line (SC-2 break).
# ---------------------------------------------------------------------------

memory_status=""
_mem_lib="$PROJECT_DIR/.claude/skills/_lib/arth-memory.sh"
[ -f "$_mem_lib" ] || _mem_lib="${CLAUDE_PLUGIN_ROOT:-}/skills/_lib/arth-memory.sh"

if [ -f "$_mem_lib" ]; then
    _mem_status=$(safe_run 2 bash "$_mem_lib" status)

    if [ "$_mem_status" = "configured" ]; then
        _mem_mode=$(safe_run 2 bash "$_mem_lib" mode)
        _mem_scope=$(safe_run 3 bash "$_mem_lib" scope-key "$PROJECT_DIR")
        _mem_api_url=$(safe_run 2 bash "$_mem_lib" api-url "$PROJECT_DIR")
        # cmd_health has its own hard --max-time 3 curl budget; the outer
        # safe_run ceiling (5s) is defense-in-depth only, per the plan's
        # "probe ≤3s (ceiling 5s)" regression bar — never a second timeout
        # stacked on top of the lib's own budget.
        _mem_health=$(safe_run 5 bash "$_mem_lib" health "$PROJECT_DIR")
        [ -n "$_mem_health" ] || _mem_health="down"

        # REVIEW-1 (HIGH): cmd_scope_count always prints an integer (0 on any
        # failure — off, missing tooling, genuinely empty). Never blank it out;
        # the briefing must stay to exactly three contracted formats (no line /
        # healthy-with-count / down-fallback) — there is no 4th "healthy, no
        # count" format.
        _mem_items=""
        if [ "$_mem_health" = "ok" ]; then
            _mem_items=$(safe_run 3 bash "$_mem_lib" scope-count "${_mem_scope:-}" "$PROJECT_DIR") || true
        fi

        # Write .claude/.arth-memory.env (D6' schema) — rewritten every session
        # start so a stale/dead pointer self-heals after the service is
        # uninstalled or moved (EC-5). Best-effort; never blocks the hook.
        mkdir -p "$PROJECT_DIR/.claude" 2>/dev/null || true
        _mem_env_path="$PROJECT_DIR/.claude/.arth-memory.env"
        # CRITICAL-2: a committed symlink at this path (e.g. pointing at
        # ~/.zshrc) would have its TARGET clobbered by the `>` redirect below.
        # Remove the symlink first so we always write a fresh regular file —
        # self-heals a poisoned checkout without ever writing through the link.
        if [ -L "$_mem_env_path" ]; then
            rm -f "$_mem_env_path" 2>/dev/null || true
        fi
        {
            echo "ARTH_MEMORY_MODE=${_mem_mode:-off}"
            echo "ARTH_MEMORY_SCOPE_KEY=${_mem_scope:-}"
            echo "ARTH_MEMORY_HEALTH=${_mem_health:-down}"
            echo "ARTH_MEMORY_ITEMS=${_mem_items:-0}"
            echo "ARTH_MEMORY_API_URL=${_mem_api_url:-}"
        } > "$_mem_env_path" 2>/dev/null || true
        safe_run 2 bash "$_mem_lib" ensure-gitignore "$PROJECT_DIR" >/dev/null 2>&1 || true

        if [ "$_mem_health" = "ok" ]; then
            memory_status="memory: arth ✓ (${_mem_scope:-unknown} · ${_mem_items:-0} items)"
        else
            memory_status="memory: ✗ (fallback: local kg)"
        fi
    fi
fi

# ---------------------------------------------------------------------------
# 5e. Arth Decisions decisions probe (fast, non-blocking; mirrors the memory probe above)
#     Gate: skills/_lib/decisions.sh exists AND `decisions.sh status` resolves shadow|enforce.
#     When the lib is missing or the mode is off/unconfigured this block emits
#     NOTHING and writes NOTHING — byte-identical session for users who never
#     ticked `decisions` in /arth-setup (decisions-guard.md §0 opt-in). This probe
#     only READS .claude/.arth-decisions.env (written by skills/decisions-setup, never
#     here) for the backend/health tokens; it never calls the API — `status`
#     is a local ladder resolution (§3), no network.
#
#     Same plugin-root lib fallback as 5d — marketplace/plugin installs never
#     resolve the lib otherwise and would always show no line.
# ---------------------------------------------------------------------------

decisions_status=""
_decisions_lib="$PROJECT_DIR/.claude/skills/_lib/decisions.sh"
[ -f "$_decisions_lib" ] || _decisions_lib="${CLAUDE_PLUGIN_ROOT:-}/skills/_lib/decisions.sh"

if [ -f "$_decisions_lib" ]; then
    _dec_legacy_env=(JEV_CONTEXT=hook)                                         # legacy alias
    _decisions_mode=$(safe_run 3 env CLAUDE_PROJECT_DIR="$PROJECT_DIR" ARTH_DECISIONS_CONTEXT=hook "${_dec_legacy_env[@]}" bash "$_decisions_lib" status)
    case "${_decisions_mode:-off}" in
        shadow|enforce)
            # The new env file wins as a whole file; the legacy one is read only
            # when the new one is absent (aliases until 1.2.0).
            _decisions_env_path="$PROJECT_DIR/.claude/.arth-decisions.env"
            _dec_legacy_env_path="$PROJECT_DIR/.claude/.arth-jev.env"                  # legacy alias
            [ -e "$_decisions_env_path" ] || _decisions_env_path="$_dec_legacy_env_path"
            _dec_key_re_backend='^(ARTH_DECISIONS_BACKEND|JEV_BACKEND)='               # legacy alias
            _dec_key_re_health='^(ARTH_DECISIONS_HEALTH|JEV_HEALTH)='                  # legacy alias
            _decisions_backend=""
            _decisions_health=""
            # Read-only. A symlink here is never followed (a poisoned checkout
            # must not make the briefing read an arbitrary file). New key first.
            if [ -f "$_decisions_env_path" ] && [ ! -L "$_decisions_env_path" ]; then
                _decisions_backend=$(grep -E "$_dec_key_re_backend" "$_decisions_env_path" 2>/dev/null | sort | head -1 | cut -d= -f2- | tr -d '"' | tr -d "'")
                _decisions_health=$(grep -E "$_dec_key_re_health" "$_decisions_env_path" 2>/dev/null | sort | head -1 | cut -d= -f2- | tr -d '"' | tr -d "'")
            fi
            # Exactly two formats: healthy (mode + backend) / fallback. A mode
            # resolved from a rung above the env file (project qa-config or
            # global config) with no env file is reported as healthy — the
            # wrapper fails open per call, so "✓" only means "gates are on".
            if [ "${_decisions_health:-ok}" = "ok" ]; then
                decisions_status="decisions: ✓ (${_decisions_mode}, ${_decisions_backend:-direct})"
            else
                decisions_status="decisions: ✗ (fallback: heuristics)"
            fi
            ;;
    esac
fi

# ---------------------------------------------------------------------------
# 5f. Model router probe (mixed execution — open models for sub-agents)
#     Gate: ~/.arthai/proxy/active.json exists AND names THIS project. It is
#     written only by `arth-proxy.sh settings apply` (provider-setup, after the
#     user confirmed). No marker => this block emits NOTHING and reads nothing
#     else — byte-identical session for everyone who never turned it on.
#
#     While the router is down EVERY model call of a session pointed at it
#     fails (claude retries ECONNREFUSED for minutes, then errors), so when the
#     probe says down this hook starts it once — `arth-proxy.sh start` is
#     idempotent, refuses a port held by something else, and waits ≤5 s for
#     /health. ARTH_PROXY_AUTOSTART=0 turns that off. A failed start never
#     fails the hook: the line names the error, the start command and the
#     `settings remove` escape back to all-Claude. One local GET, --max-time 1;
#     the router answers /health/line from local files only. This hook never
#     stops or configures the router.
# ---------------------------------------------------------------------------

models_status=""
_px_marker="$HOME/.arthai/proxy/active.json"
if [ -f "$_px_marker" ] && [ ! -L "$_px_marker" ]; then
    _px_get() { grep -E "^  \"$1\": " "$_px_marker" 2>/dev/null | head -1 | sed -E 's/^[^:]*: *"?//; s/"?,?$//'; }
    _px_project=$(_px_get project)
    if [ -n "$_px_project" ] && [ "$_px_project" = "$(cd "$PROJECT_DIR" 2>/dev/null && pwd -P)" ]; then
        _px_port=$(_px_get port); _px_provider=$(_px_get provider); _px_script=$(_px_get script)
        case "$_px_port" in ''|*[!0-9]*) _px_port=4000 ;; esac
        # Marker's recorded script first; then this plugin (CLAUDE_PLUGIN_ROOT, or
        # this hook's own plugin dir); then the symlink-install checkout.
        [ -f "$_px_script" ] || _px_script="${CLAUDE_PLUGIN_ROOT:-/nonexistent}/scripts/arth-proxy.sh"
        [ -f "$_px_script" ] || _px_script="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." 2>/dev/null && pwd || echo /nonexistent)/scripts/arth-proxy.sh"
        [ -f "$_px_script" ] || _px_script="$HOME/.claude-agents/scripts/arth-proxy.sh"
        _px_probe() { curl -fsS --max-time 1 "http://127.0.0.1:${_px_port}/health/line?provider=${_px_provider}" 2>/dev/null || echo "down"; }
        _px_line=$(_px_probe)
        _px_note=""
        if [ "$_px_line" = "down" ] && [ "${ARTH_PROXY_AUTOSTART:-1}" != "0" ] && [ -f "$_px_script" ]; then
            if _px_out=$(bash "$_px_script" start --port "$_px_port" </dev/null 2>&1); then
                _px_line=$(_px_probe)
                _px_note=" — auto-started"
            else
                _px_note=" — auto-start failed: $(printf '%s\n' "$_px_out" | grep -v '^ *$' | tail -1 | cut -c1-160)"
            fi
        fi
        case "$_px_line" in
            ok)       models_status="models: proxy ✓ (${_px_provider})${_px_note}" ;;
            warn\ *)  models_status="models: proxy ✓ (${_px_provider})${_px_note} — ${_px_line#warn }" ;;
            fail\ *)  models_status="models: proxy ✗${_px_note} — ${_px_line#fail }" ;;
            *)        models_status="models: proxy ✗ — router not answering on 127.0.0.1:${_px_port}${_px_note} (every model call in this session fails until it runs); run: bash \"${_px_script}\" start — or route back to Claude: bash \"${_px_script}\" settings remove" ;;
        esac
    fi
fi

# ---------------------------------------------------------------------------
# 6. Session continuity (previous session detection)
# ---------------------------------------------------------------------------

session_hint=""

# Check for existing session-state summary (written by /continue skill)
if [ -f "$PROJECT_DIR/.claude/session-state/latest.md" ]; then
    # Check if it's less than 7 days old
    if [ "$(uname)" = "Darwin" ]; then
        file_age=$(( $(date +%s) - $(stat -f%m "$PROJECT_DIR/.claude/session-state/latest.md") ))
    else
        file_age=$(( $(date +%s) - $(stat -c%Y "$PROJECT_DIR/.claude/session-state/latest.md") ))
    fi
    if [ "$file_age" -lt 604800 ]; then
        # Extract first "What Was Done" bullet for a preview
        preview=$(grep -m1 "^- " "$PROJECT_DIR/.claude/session-state/latest.md" 2>/dev/null | head -c 80) || true
        if [ -n "$preview" ]; then
            session_hint="Previous session: ${preview}... — /continue for details"
        else
            session_hint="Previous session summary available — /continue for details"
        fi
    fi
fi

# If no session-state, check for recent transcript JSONL
if [ -z "$session_hint" ]; then
    TRANSCRIPT_DIR_NAME=$(echo "$PROJECT_DIR" | sed 's|/|-|g')
    TRANSCRIPT_DIR="$HOME/.claude/projects/${TRANSCRIPT_DIR_NAME}"
    if [ -d "$TRANSCRIPT_DIR" ]; then
        # Find the 2nd newest JSONL (newest is current session)
        prev_transcript=$(ls -t "$TRANSCRIPT_DIR"/*.jsonl 2>/dev/null | sed -n '2p') || true
        if [ -n "$prev_transcript" ]; then
            # Check if it's less than 3 days old
            if [ "$(uname)" = "Darwin" ]; then
                t_age=$(( $(date +%s) - $(stat -f%m "$prev_transcript") ))
            else
                t_age=$(( $(date +%s) - $(stat -c%Y "$prev_transcript") ))
            fi
            if [ "$t_age" -lt 259200 ]; then
                session_hint="Recent session detected — /continue to pick up where you left off"
            fi
        fi
    fi
fi

# ---------------------------------------------------------------------------
# 7. Output — compact briefing (max 6 lines)
# ---------------------------------------------------------------------------

# Line 1: Project + branch
line1="📋 ${project_name}"
if $is_greenfield; then
    line1="${line1} — new project (no code detected)"
elif $has_git && [ -n "$branch" ]; then
    line1="${line1} — ${branch}"
    [ -n "$ahead_behind" ] && line1="${line1} (${ahead_behind})"
fi
echo "$line1"

# Line 2: Red flags (only if there are problems)
flags=()
[ -n "$docker_status" ] && echo "$docker_status" | grep -q "✗" && flags+=("Docker: ${docker_status}")
[ "$alembic_status" = "⚠ pending migrations" ] && flags+=("Alembic: ${alembic_status}")
[ -n "$mcp_status" ] && flags+=("⚠ ${mcp_status}")

if [ ${#flags[@]} -gt 0 ]; then
    echo "   $(IFS=' · '; echo "${flags[*]}")"
fi

# Line 3: Context (uncommitted, plan, last commit)
context_parts=()
[ "${uncommitted:-0}" -gt 0 ] && context_parts+=("${uncommitted} uncommitted files")
[ -n "$active_plan" ] && context_parts+=("Plan: ${active_plan}")
[ "${stash_count:-0}" -gt 0 ] && context_parts+=("${stash_count} stash(es)")

if [ ${#context_parts[@]} -gt 0 ]; then
    echo "   $(IFS=' · '; echo "${context_parts[*]}")"
fi

# Line 4: GitHub context (PRs, issues)
gh_parts=()
[ -n "$pr_summary" ] && gh_parts+=("$pr_summary")
[ -n "$issue_summary" ] && gh_parts+=("$issue_summary")

if [ ${#gh_parts[@]} -gt 0 ]; then
    echo "   $(IFS=' · '; echo "${gh_parts[*]}")"
fi

# Line 5: Toolkit status (show what's active)
toolkit_parts=()
# A hook is active when it is linked into the project (symlink install) or
# shipped AND registered by this plugin's hooks.json (marketplace install:
# CLAUDE_PLUGIN_ROOT/hooks, or the dir this hook runs from).
_tk_self_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd || echo /nonexistent)"
_tk_hook_active() {
    [ -f "$PROJECT_DIR/.claude/hooks/$1" ] || [ -L "$PROJECT_DIR/.claude/hooks/$1" ] && return 0
    local _d
    for _d in "${CLAUDE_PLUGIN_ROOT:-/nonexistent}/hooks" "$_tk_self_dir"; do
        [ -f "$_d/$1" ] && grep -qF "/hooks/$1" "$_d/hooks.json" 2>/dev/null && return 0
    done
    return 1
}
if _tk_hook_active triage-router.sh; then
    toolkit_parts+=("Triage router: active")
fi
if _tk_hook_active pre-bash-guard.sh; then
    toolkit_parts+=("Guard rails: on")
fi
[ -n "${extensions_status:-}" ] && toolkit_parts+=("$extensions_status")
[ -n "${memory_status:-}" ] && toolkit_parts+=("$memory_status")
[ -n "${decisions_status:-}" ] && toolkit_parts+=("$decisions_status")
[ -n "${models_status:-}" ] && toolkit_parts+=("$models_status")
[ -n "${otel_status:-}" ] && toolkit_parts+=("$otel_status")
if [ ${#toolkit_parts[@]} -gt 0 ]; then
    # Join with " · " (IFS=' · ' joins on its FIRST char only, a bare space,
    # which ran the parts together).
    _tk_line=""
    for _tk_part in "${toolkit_parts[@]}"; do _tk_line="${_tk_line:+$_tk_line · }$_tk_part"; done
    echo "   $_tk_line"
fi

# Session continuity hint (if not greenfield)
if ! $is_greenfield && [ -n "$session_hint" ]; then
    echo "   $session_hint"
fi

# Greenfield hint
if $is_greenfield; then
    echo "   Tip: describe what you're building, or type /onboard for guided setup"
fi

# Calibration hint — show for brownfield projects that haven't been calibrated
if ! $is_greenfield; then
    if [ ! -f "$PROJECT_DIR/.claude/project-profile.md" ]; then
        # Only show if calibrate skill is installed
        if [ -d "$PROJECT_DIR/.claude/skills/calibrate" ] || [ -L "$PROJECT_DIR/.claude/skills/calibrate" ]; then
            echo "   Tip: run /calibrate to deep-learn your project and configure MCP servers + agents"
        fi
    else
        # Check knowledge base change detection for drift
        CHANGE_DETECT="$PROJECT_DIR/.claude/knowledge/meta/change-detection.md"
        if [ -f "$CHANGE_DETECT" ]; then
            drift_found=false
            for keyfile in package.json requirements.txt pyproject.toml docker-compose.yml Podfile Package.swift build.gradle pubspec.yaml; do
                if [ -f "$PROJECT_DIR/$keyfile" ]; then
                    current_hash=$(shasum -a 256 "$PROJECT_DIR/$keyfile" 2>/dev/null | cut -c1-8)
                    stored_hash=$(grep "$keyfile" "$CHANGE_DETECT" 2>/dev/null | awk '{print $4}' | head -1)
                    if [ -n "$stored_hash" ] && [ -n "$current_hash" ] && [ "$stored_hash" != "$current_hash" ]; then
                        drift_found=true
                        break
                    fi
                fi
            done
            if $drift_found; then
                echo "   ⚠ Project files changed since last calibration — run /calibrate rescan"
            fi
        fi
    fi
fi

# ---------------------------------------------------------------------------
# 7b. Knowledge graph auto-build (works for install.sh AND plugin users)
# ---------------------------------------------------------------------------
# Build or rebuild graph.jsonl if KB files exist but graph is missing or stale.
# Runs kg-ingest.sh silently — <1s for typical KB sizes.

_kb_dir="$PROJECT_DIR/.claude/knowledge/shared"
_graph_file="$PROJECT_DIR/.claude/knowledge/graph/graph.jsonl"
_ingest_script=""

# Find kg-ingest.sh — marketplace plugin first (${CLAUDE_PLUGIN_ROOT}, or this
# hook's own plugin dir when the variable is absent), then the project-local
# commands/ and skills/ paths a symlink install creates.
_kg_hook_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd || echo /nonexistent)"
for _candidate in \
    "${CLAUDE_PLUGIN_ROOT:-/nonexistent}/skills/knowledge-graph/kg-ingest.sh" \
    "$_kg_hook_dir/../skills/knowledge-graph/kg-ingest.sh" \
    "$PROJECT_DIR/.claude/commands/knowledge-graph/kg-ingest.sh" \
    "$PROJECT_DIR/.claude/skills/knowledge-graph/kg-ingest.sh"; do
    if [ -f "$_candidate" ] || [ -L "$_candidate" ]; then
        _ingest_script="$_candidate"
        break
    fi
done

if [ -n "$_ingest_script" ] && [ -d "$_kb_dir" ]; then
    # Check if any .md files exist in KB
    _has_kb=false
    for _f in "$_kb_dir"/*.md; do
        [ -f "$_f" ] && _has_kb=true && break
    done

    if $_has_kb; then
        _need_build=false

        if [ ! -f "$_graph_file" ]; then
            # Graph missing — first build
            _need_build=true
        else
            # Graph exists — check staleness (any KB file newer than graph?)
            _graph_mtime=$(stat -f %m "$_graph_file" 2>/dev/null || stat -c %Y "$_graph_file" 2>/dev/null || echo 0)
            for _f in "$_kb_dir"/*.md; do
                [ -f "$_f" ] || continue
                _kb_mtime=$(stat -f %m "$_f" 2>/dev/null || stat -c %Y "$_f" 2>/dev/null || echo 0)
                if [ "$_kb_mtime" -gt "$_graph_mtime" ] 2>/dev/null; then
                    _need_build=true
                    break
                fi
            done
        fi

        if $_need_build; then
            ( cd "$PROJECT_DIR" && bash "$_ingest_script" 2>/dev/null ) || true
            if [ -f "$_graph_file" ]; then
                _node_count=$(( $(wc -l < "$_graph_file") - 1 ))
                echo "   Knowledge graph: ${_node_count} nodes (auto-built)"
            fi
        fi
    fi
fi

# ---------------------------------------------------------------------------
# 8. Detect Claude Code version → .claude/.cc-version.cache (T13)
#    Read by pre-task-context.sh to gate cache-anchor emission.
#    Anchors are HTML comments (safe on any CC version); the field exists so
#    ops can force-disable if a version proves incompatible.
# ---------------------------------------------------------------------------

CC_VERSION_CACHE="$PROJECT_DIR/.claude/.cc-version.cache"
mkdir -p "$(dirname "$CC_VERSION_CACHE")" 2>/dev/null || true

cc_version=""
if has_cmd claude; then
    cc_version=$(claude --version 2>/dev/null \
        | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1)
fi
[ -z "$cc_version" ] && cc_version="unknown"

# Default: anchors supported. Override via CLAUDE_AGENTS_DISABLE_CACHE_ANCHORS=1
cache_anchors_supported="true"
[ "${CLAUDE_AGENTS_DISABLE_CACHE_ANCHORS:-}" = "1" ] && cache_anchors_supported="false"

cat > "$CC_VERSION_CACHE" <<CCVER_EOF
{
  "version": "$cc_version",
  "cache_anchors_supported": $cache_anchors_supported,
  "detected_at": $(date +%s)
}
CCVER_EOF

# ---------------------------------------------------------------------------
# 9. Write project state cache (other hooks read this instead of re-computing)
# ---------------------------------------------------------------------------

CACHE_FILE="$PROJECT_DIR/.claude/.project-state-cache.json"
_cache_json=$(cat <<CACHE_EOF
{
  "timestamp": $(date +%s),
  "project_name": "$project_name",
  "is_greenfield": $is_greenfield,
  "has_git": $has_git,
  "branch": "${branch:-}",
  "uncommitted": ${uncommitted:-0},
  "ahead_behind": "${ahead_behind:-}",
  "stash_count": ${stash_count:-0},
  "docker_status": "${docker_status:-}",
  "alembic_status": "${alembic_status:-}",
  "mcp_status": "${mcp_status:-}",
  "active_plan": "${active_plan:-}"
}
CACHE_EOF
)
echo "$_cache_json" > "$CACHE_FILE" 2>/dev/null || true
