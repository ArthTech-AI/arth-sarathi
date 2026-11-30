#!/bin/bash
# PostToolUse hook (Edit/Write): Remind to restart after config file changes.
# Detects modifications to docker-compose, .env, Dockerfile, nginx, and port
# configs, then reminds the user that a /restart may be needed.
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

# Extract the file path from tool input
FILE_PATH="${CLAUDE_TOOL_INPUT_FILE_PATH:-}"
if [ -z "$FILE_PATH" ] && [ -n "${CLAUDE_TOOL_INPUT:-}" ]; then
    FILE_PATH=$(echo "$CLAUDE_TOOL_INPUT" | python3 -c "import json,sys; print(json.load(sys.stdin).get('file_path',''))" 2>/dev/null) || true
fi

[ -z "$FILE_PATH" ] && exit 0

# ---------------------------------------------------------------------------
# Check if the modified file is a config that affects running services
# ---------------------------------------------------------------------------

BASENAME=$(basename "$FILE_PATH")
NEEDS_RESTART=false
REASON=""

case "$BASENAME" in
    docker-compose.yml|docker-compose.yaml|docker-compose.*.yml|docker-compose.*.yaml|compose.yml|compose.yaml)
        NEEDS_RESTART=true
        REASON="Docker Compose config changed — containers may need rebuilding"
        ;;
    .env|.env.local|.env.development|.env.production)
        NEEDS_RESTART=true
        REASON="Environment variables changed — servers need restart to pick up new values"
        ;;
    Dockerfile|Dockerfile.*)
        NEEDS_RESTART=true
        REASON="Dockerfile changed — container needs rebuilding"
        ;;
    nginx.conf|nginx.*.conf)
        NEEDS_RESTART=true
        REASON="Nginx config changed — needs reload"
        ;;
    next.config.js|next.config.mjs|next.config.ts)
        NEEDS_RESTART=true
        REASON="Next.js config changed — dev server needs restart"
        ;;
    vite.config.js|vite.config.ts|vite.config.mjs)
        NEEDS_RESTART=true
        REASON="Vite config changed — dev server needs restart"
        ;;
    tsconfig.json|tsconfig.*.json)
        NEEDS_RESTART=true
        REASON="TypeScript config changed — dev server may need restart"
        ;;
    webpack.config.js|webpack.config.ts)
        NEEDS_RESTART=true
        REASON="Webpack config changed — dev server needs restart"
        ;;
    package.json)
        NEEDS_RESTART=true
        REASON="package.json changed — may need npm install + restart"
        ;;
    pyproject.toml|setup.py|setup.cfg|requirements.txt|requirements.*.txt)
        NEEDS_RESTART=true
        REASON="Python dependencies changed — may need pip install + restart"
        ;;
    Procfile|Procfile.*)
        NEEDS_RESTART=true
        REASON="Procfile changed — process definitions updated"
        ;;
esac

# Also check for port-related changes in any file
if [ "$NEEDS_RESTART" = "false" ]; then
    # Check if the file path contains common config directories
    if echo "$FILE_PATH" | grep -qE '(config/|conf/|\.config)'; then
        NEEDS_RESTART=true
        REASON="Config file modified — services may need restart"
    fi
fi

$NEEDS_RESTART || exit 0

echo "CONFIG CHANGED — $REASON. Run /restart to apply."

exit 0
