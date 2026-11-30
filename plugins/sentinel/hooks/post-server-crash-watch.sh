#!/bin/bash
# PostToolUse hook (Bash): Detect server start commands and check for crash loops.
# After a server start is detected, waits briefly then verifies the process is
# still running and the port is responding. Catches services that start then die.
#
# stdout is injected as context.

set -euo pipefail

# --- Tool-call input -------------------------------------------------------
# Claude Code passes the tool call ONLY as stdin JSON ({"hook_event_name",
# "tool_name","tool_input",["tool_response"|"error"]}); it sets no
# CLAUDE_TOOL_* variables (0 occurrences in the 2.1.332 binary). When none is
# set, decode stdin into them so the rest of this hook is unchanged; callers
# that set them (the Codex adapter, tests) keep working. `read -t 1`: an
# inherited stdin that never closes cannot wedge the hook.
if [ -z "${CLAUDE_TOOL_INPUT:-}${CLAUDE_TOOL_INPUT_COMMAND:-}${CLAUDE_TOOL_INPUT_FILE_PATH:-}" ] && [ ! -t 0 ]; then
    _hook_stdin=""
    IFS= read -r -d '' -t 1 _hook_stdin || true
    if [ -n "$_hook_stdin" ] && command -v python3 >/dev/null 2>&1; then
        eval "$(printf '%s' "$_hook_stdin" | python3 -c '
import json, shlex, sys
try:
    d = json.loads(sys.stdin.read())
except Exception:
    sys.exit(0)
if not isinstance(d, dict):
    sys.exit(0)
ti = d.get("tool_input") if isinstance(d.get("tool_input"), dict) else {}
tr = d.get("tool_response")
tr = tr if isinstance(tr, dict) else ({"stdout": tr} if isinstance(tr, str) else {})
ev = str(d.get("hook_event_name") or "")
out, err = str(tr.get("stdout") or ""), str(tr.get("stderr") or "")
if ev == "PostToolUseFailure":
    err, code = err or str(d.get("error") or ""), "1"
else:
    code = next((str(tr[k]) for k in ("exit_code", "exitCode", "returncode", "code") if tr.get(k) is not None),
                "0" if ev == "PostToolUse" else "")
v = {"CLAUDE_TOOL_INPUT": json.dumps(ti), "CLAUDE_TOOL_NAME": str(d.get("tool_name") or ""),
     "CLAUDE_HOOK_EVENT_NAME": ev,
     "CLAUDE_TOOL_INPUT_COMMAND": str(ti.get("command") or ""),
     "CLAUDE_TOOL_INPUT_FILE_PATH": str(ti.get("file_path") or ""),
     "CLAUDE_TOOL_INPUT_SUBAGENT_TYPE": str(ti.get("subagent_type") or "")}
if ev in ("PostToolUse", "PostToolUseFailure"):
    v.update(CLAUDE_TOOL_OUTPUT=(out + ("\n" + err if err else ""))[-32000:],
             CLAUDE_TOOL_RESULT_STDOUT=out[-32000:], CLAUDE_TOOL_RESULT_STDERR=err[-32000:],
             CLAUDE_TOOL_EXIT_CODE=code, CLAUDE_TOOL_RESULT_EXIT_CODE=code)
for k, x in v.items():
    print("export %s=%s" % (k, shlex.quote(x)))
' 2>/dev/null || true)"
    fi
    unset _hook_stdin
fi
# ---------------------------------------------------------------------------

# --- PostToolUse context -----------------------------------------------------
# Plain stdout from a PostToolUse/PostToolUseFailure hook never reaches the
# model; only hookSpecificOutput.additionalContext does (verified live on
# Claude Code 2.1.332). Under Claude Code (event decoded from stdin above),
# buffer stdout and re-emit it as that JSON, capped so a long summary cannot
# flood the context. Other callers (Codex adapter, tests) keep plain stdout.
case "${CLAUDE_HOOK_EVENT_NAME:-}" in PostToolUse|PostToolUseFailure)
    _ctx_buf="$(mktemp 2>/dev/null || echo "/tmp/hook-ctx-$$")"
    exec 3>&1 1>"$_ctx_buf"
    # shellcheck disable=SC2329  # invoked via the EXIT trap below
    _ctx_flush() {
        local rc=$?
        exec 1>&3 3>&-
        if [ -s "$_ctx_buf" ]; then
            python3 -c '
import json, sys
t = sys.stdin.read().strip()
if len(t) > 2000:
    t = t[:2000].rstrip() + "\n… (truncated)"
if t:
    print(json.dumps({"hookSpecificOutput": {"hookEventName": sys.argv[1], "additionalContext": t}}))
' "$CLAUDE_HOOK_EVENT_NAME" < "$_ctx_buf" 2>/dev/null || cat "$_ctx_buf"
        fi
        rm -f "$_ctx_buf"
        return "$rc"
    }
    trap _ctx_flush EXIT ;;
esac
# -----------------------------------------------------------------------------

COMMAND="${CLAUDE_TOOL_INPUT_COMMAND:-}"
if [ -z "$COMMAND" ] && [ -n "${CLAUDE_TOOL_INPUT:-}" ]; then
    COMMAND=$(echo "$CLAUDE_TOOL_INPUT" | python3 -c "import json,sys; print(json.load(sys.stdin).get('command',''))" 2>/dev/null) || true
fi

[ -z "$COMMAND" ] && exit 0

# Only check commands that ran successfully
EXIT_CODE="${CLAUDE_TOOL_RESULT_EXIT_CODE:-0}"
[ "$EXIT_CODE" != "0" ] && exit 0

# ---------------------------------------------------------------------------
# Detect server start commands and extract ports
# ---------------------------------------------------------------------------

PORT=""
SERVICE=""

# Leading/embedded env assignment (e.g. `PORT=3333 npx next start`) — highest precedence
ENV_PORT=$(echo "$COMMAND" | grep -oE '(^|[^[:alnum:]_])PORT=[0-9]+' | head -1 | grep -oE '[0-9]+') || true

# npm/pnpm/yarn dev/start
if echo "$COMMAND" | grep -qE '\b(npm|pnpm|yarn)\s+run\s+(dev|start|serve)\b'; then
    PORT=$(echo "$COMMAND" | grep -oE '\-\-port\s+([0-9]+)' | awk '{print $2}') || true
    if [ -z "$PORT" ]; then
        PORT=$(echo "$COMMAND" | grep -oE '(^|[[:space:]])-p[[:space:]]+[0-9]{1,5}' | grep -oE '[0-9]+') || true
    fi
    PORT="${ENV_PORT:-${PORT:-3000}}"
    SERVICE="Node.js dev server"
fi

# next dev/start
if echo "$COMMAND" | grep -qE '\bnext\s+(dev|start)\b'; then
    PORT=$(echo "$COMMAND" | grep -oE '\-\-port\s+([0-9]+)' | awk '{print $2}') || true
    if [ -z "$PORT" ]; then
        PORT=$(echo "$COMMAND" | grep -oE '(^|[[:space:]])-p[[:space:]]+[0-9]{1,5}' | grep -oE '[0-9]+') || true
    fi
    PORT="${ENV_PORT:-${PORT:-3000}}"
    SERVICE="Next.js server"
fi

# vite (not vite build)
if echo "$COMMAND" | grep -qE '\bvite\b' && ! echo "$COMMAND" | grep -qE '\bvite\s+build\b'; then
    PORT=$(echo "$COMMAND" | grep -oE '\-\-port\s+([0-9]+)' | awk '{print $2}') || true
    PORT="${ENV_PORT:-${PORT:-5173}}"
    SERVICE="Vite dev server"
fi

# uvicorn
if echo "$COMMAND" | grep -qE '\buvicorn\b'; then
    PORT=$(echo "$COMMAND" | grep -oE '\-\-port\s+([0-9]+)' | awk '{print $2}') || true
    PORT="${ENV_PORT:-${PORT:-8000}}"
    SERVICE="Uvicorn"
fi

# gunicorn
if echo "$COMMAND" | grep -qE '\bgunicorn\b'; then
    PORT=$(echo "$COMMAND" | grep -oE '\-b\s+[^:]+:([0-9]+)' | grep -oE '[0-9]+$') || true
    if [ -z "$PORT" ]; then
        PORT=$(echo "$COMMAND" | grep -oE '\-\-bind\s+[^:]+:([0-9]+)' | grep -oE '[0-9]+$') || true
    fi
    PORT="${ENV_PORT:-${PORT:-8000}}"
    SERVICE="Gunicorn"
fi

# flask run
if echo "$COMMAND" | grep -qE '\bflask\s+run\b'; then
    PORT=$(echo "$COMMAND" | grep -oE '\-\-port\s+([0-9]+)' | awk '{print $2}') || true
    PORT="${ENV_PORT:-${PORT:-5000}}"
    SERVICE="Flask"
fi

# docker compose up
if echo "$COMMAND" | grep -qE '\bdocker\s+compose\s+up\b'; then
    SERVICE="Docker Compose services"
    # For docker compose, check container status instead of port
    sleep 8
    down_containers=$(docker compose ps --format '{{.Name}} {{.Status}}' 2>/dev/null | grep -viE 'Up|running' | head -5) || true
    if [ -n "$down_containers" ]; then
        echo "CRASH DETECTED — Docker containers not healthy after 8s:"
        echo "$down_containers"
        echo "Check logs: docker compose logs --tail=30"
    fi
    exit 0
fi

# rails server
if echo "$COMMAND" | grep -qE '\brails\s+s(erver)?\b'; then
    PORT=$(echo "$COMMAND" | grep -oE '\-p\s+([0-9]+)' | awk '{print $2}') || true
    PORT="${ENV_PORT:-${PORT:-3000}}"
    SERVICE="Rails server"
fi

# go run with explicit :port or PORT= prefix
if echo "$COMMAND" | grep -qE '\bgo\s+run\b'; then
    PORT=$(echo "$COMMAND" | grep -oE ':([0-9]{4,5})' | head -1 | tr -d ':') || true
    PORT="${ENV_PORT:-$PORT}"
    if [ -n "$PORT" ]; then
        SERVICE="Go server"
    fi
fi

# No server start detected
[ -z "$SERVICE" ] && exit 0
[ -z "$PORT" ] && exit 0

# ---------------------------------------------------------------------------
# Wait and check for crash loop
# ---------------------------------------------------------------------------

sleep 8

# Check if process is still listening on the port
pid=$(lsof -ti:"$PORT" 2>/dev/null | head -1) || true

if [ -z "$pid" ]; then
    echo "CRASH DETECTED — $SERVICE (port $PORT) is no longer running after 8s."
    echo "The process started but has since exited. Check the terminal output for errors."
    echo "Common causes: missing env vars, port conflict, dependency errors, syntax errors."
    exit 0
fi

# Process is alive — try a quick HTTP health check
http_status=$(timeout 5 curl -sf -o /dev/null -w "%{http_code}" "http://localhost:$PORT/" 2>/dev/null) || http_status="no_response"

if [ "$http_status" = "no_response" ]; then
    # Process exists but not responding to HTTP — might be starting up or non-HTTP
    echo "$SERVICE (port $PORT): process alive (PID $pid) but not responding to HTTP yet. May still be starting."
elif echo "$http_status" | grep -qE '^[2345]'; then
    # Any HTTP response means the server is up
    : # Silent success — don't spam on healthy starts
else
    echo "$SERVICE (port $PORT): process alive but returned HTTP $http_status."
fi

exit 0
