#!/bin/bash
# PreToolUse hook (Bash): Check port availability before server start commands.
# Detects server start commands and warns if the target port is already occupied
# by an unexpected process.
#
# Exit 0  = allow the command
# Exit 2  = block the command (stdout shown as reason)
# stdout  = injected as context (warnings)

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

# --- PreToolUse context ------------------------------------------------------
# Plain stdout from a PreToolUse hook that exits 0 never reaches the model;
# only hookSpecificOutput.additionalContext does (verified live on Claude Code
# 2.1.332). Under Claude Code (event decoded from stdin above), buffer stdout
# and re-emit it as that JSON. An exit-2 block keeps its stderr reason; callers
# without a stdin event (the Codex adapter, tests) keep plain stdout.
if [ "${CLAUDE_HOOK_EVENT_NAME:-}" = "PreToolUse" ]; then
    _ctx_buf="$(mktemp 2>/dev/null || echo "/tmp/hook-ctx-$$")"
    exec 3>&1 1>"$_ctx_buf"
    _ctx_flush() {
        local rc=$?
        exec 1>&3 3>&-
        if [ "$rc" -eq 0 ] && [ -s "$_ctx_buf" ]; then
            python3 -c '
import json, sys
t = sys.stdin.read().strip()
if t:
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": t}}))
' < "$_ctx_buf" 2>/dev/null || cat "$_ctx_buf"
        elif [ "$rc" -ne 0 ]; then
            cat "$_ctx_buf"
        fi
        rm -f "$_ctx_buf"
        return "$rc"
    }
    trap _ctx_flush EXIT
fi
# -----------------------------------------------------------------------------

COMMAND="${CLAUDE_TOOL_INPUT_COMMAND:-}"
if [ -z "$COMMAND" ] && [ -n "${CLAUDE_TOOL_INPUT:-}" ]; then
    COMMAND=$(echo "$CLAUDE_TOOL_INPUT" | python3 -c "import json,sys; print(json.load(sys.stdin).get('command',''))" 2>/dev/null) || true
fi

[ -z "$COMMAND" ] && exit 0

# ---------------------------------------------------------------------------
# Detect server start commands and extract ports
# ---------------------------------------------------------------------------

declare -a PORTS=()

# Leading/embedded env assignment (e.g. `PORT=3333 npx next start`) — highest precedence
ENV_PORT=$(echo "$COMMAND" | grep -oE '(^|[^[:alnum:]_])PORT=[0-9]+' | head -1 | grep -oE '[0-9]+') || true

# npm/pnpm/yarn dev/start — default port 3000 unless --port/-p/PORT= specified
if echo "$COMMAND" | grep -qE '\b(npm|pnpm|yarn)\s+run\s+(dev|start|serve)\b'; then
    port=$(echo "$COMMAND" | grep -oE '\-\-port\s+([0-9]+)' | awk '{print $2}') || true
    if [ -z "$port" ]; then
        port=$(echo "$COMMAND" | grep -oE '(^|[[:space:]])-p[[:space:]]+[0-9]{1,5}' | grep -oE '[0-9]+') || true
    fi
    PORTS+=("${ENV_PORT:-${port:-3000}}")
fi

# next dev/start — default port 3000
if echo "$COMMAND" | grep -qE '\bnext\s+(dev|start)\b'; then
    port=$(echo "$COMMAND" | grep -oE '\-\-port\s+([0-9]+)' | awk '{print $2}') || true
    if [ -z "$port" ]; then
        port=$(echo "$COMMAND" | grep -oE '(^|[[:space:]])-p[[:space:]]+[0-9]{1,5}' | grep -oE '[0-9]+') || true
    fi
    PORTS+=("${ENV_PORT:-${port:-3000}}")
fi

# vite — default port 5173
if echo "$COMMAND" | grep -qE '\bvite\b' && ! echo "$COMMAND" | grep -qE '\bvite\s+build\b'; then
    port=$(echo "$COMMAND" | grep -oE '\-\-port\s+([0-9]+)' | awk '{print $2}') || true
    PORTS+=("${ENV_PORT:-${port:-5173}}")
fi

# uvicorn — default port 8000
if echo "$COMMAND" | grep -qE '\buvicorn\b'; then
    port=$(echo "$COMMAND" | grep -oE '\-\-port\s+([0-9]+)' | awk '{print $2}') || true
    PORTS+=("${ENV_PORT:-${port:-8000}}")
fi

# gunicorn — default port 8000
if echo "$COMMAND" | grep -qE '\bgunicorn\b'; then
    port=$(echo "$COMMAND" | grep -oE '\-b\s+[^:]+:([0-9]+)' | grep -oE '[0-9]+$') || true
    if [ -z "$port" ]; then
        port=$(echo "$COMMAND" | grep -oE '\-\-bind\s+[^:]+:([0-9]+)' | grep -oE '[0-9]+$') || true
    fi
    PORTS+=("${ENV_PORT:-${port:-8000}}")
fi

# flask run — default port 5000
if echo "$COMMAND" | grep -qE '\bflask\s+run\b'; then
    port=$(echo "$COMMAND" | grep -oE '\-\-port\s+([0-9]+)' | awk '{print $2}') || true
    PORTS+=("${ENV_PORT:-${port:-5000}}")
fi

# docker compose up — check compose file for ports
if echo "$COMMAND" | grep -qE '\bdocker\s+compose\s+up\b'; then
    PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(pwd)}"
    if [ -f "$PROJECT_DIR/docker-compose.yml" ]; then
        # Extract the HOST port from every ports: entry, block or inline list:
        #   "3000:3000" -> 3000   "127.0.0.1:3000:3000" -> 3000   "[::1]:3000:3000" -> 3000
        #   "8000-8005:8000-8005" -> 8000   "3000" (container-only, ephemeral host port) -> skipped
        #   long syntax "published: 8080" -> 8080
        # POSIX awk only (BSD awk on macOS, mawk/gawk on Linux).
        compose_ports=$(awk '
            function emit(e,   n, f) {
                gsub(/["'"'"'[:space:]]/, "", e)
                sub(/\/(tcp|udp|sctp)$/, "", e)
                sub(/^\[[^]]*\]:/, "", e)
                n = split(e, f, ":")
                if (n == 2) e = f[1]; else if (n == 3) e = f[2]; else return
                sub(/-.*/, "", e)
                if (e ~ /^[0-9]+$/) print e
            }
            {
                line = $0
                sub(/[[:space:]]+#.*/, "", line)
                match(line, /^[[:space:]]*/); ind = RLENGTH
                if (line ~ /^[[:space:]]*-?[[:space:]]*ports:[[:space:]]*\[/) {
                    sub(/^[^[]*\[/, "", line); sub(/\].*/, "", line)
                    n = split(line, items, ",")
                    for (i = 1; i <= n; i++) emit(items[i])
                    inports = 0; next
                }
                if (line ~ /^[[:space:]]*ports:[[:space:]]*$/) { inports = 1; pind = ind; next }
                if (!inports || line ~ /^[[:space:]]*$/) next
                if (ind <= pind) { inports = 0; next }
                if (line ~ /^[[:space:]]*-?[[:space:]]*published:/) {
                    sub(/^[^:]*:/, "", line); gsub(/["'"'"'[:space:]]/, "", line)
                    sub(/-.*/, "", line)
                    if (line ~ /^[0-9]+$/) print line
                    next
                }
                if (line ~ /^[[:space:]]*-[[:space:]]*["'"'"']?[0-9[]/) { sub(/^[[:space:]]*-/, "", line); emit(line) }
            }
        ' "$PROJECT_DIR/docker-compose.yml" 2>/dev/null | head -5) || true
        for p in $compose_ports; do
            PORTS+=("$p")
        done
    fi
fi

# rails server — default port 3000
if echo "$COMMAND" | grep -qE '\brails\s+s(erver)?\b'; then
    port=$(echo "$COMMAND" | grep -oE '\-p\s+([0-9]+)' | awk '{print $2}') || true
    PORTS+=("${ENV_PORT:-${port:-3000}}")
fi

# go run with -addr or explicit port
if echo "$COMMAND" | grep -qE '\bgo\s+run\b'; then
    port=$(echo "$COMMAND" | grep -oE ':([0-9]{4,5})' | head -1 | tr -d ':') || true
    port="${ENV_PORT:-$port}"
    [ -n "$port" ] && PORTS+=("$port")
fi

# No server command detected
[ ${#PORTS[@]} -eq 0 ] && exit 0

# ---------------------------------------------------------------------------
# Check each port for conflicts
# ---------------------------------------------------------------------------

if ! command -v lsof >/dev/null 2>&1; then
    echo "PORT CHECK UNVERIFIED — lsof is unavailable; inspect the target port before starting."
    exit 0
fi

for port in "${PORTS[@]}"; do
    [ -z "$port" ] && continue

    pid=$(lsof -nP -iTCP:"$port" -sTCP:LISTEN -t 2>/dev/null | head -1) || true
    if [ -n "$pid" ]; then
        proc_name=$(ps -p "$pid" -o comm= 2>/dev/null) || proc_name="unknown"
        echo "PORT CONFLICT — port $port is already in use by $proc_name (PID $pid)."
        echo "Identify the owning service and stop it only within the authorized task scope."
        echo "Or use a different port."
    fi
done

exit 0
