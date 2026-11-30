#!/bin/bash
# PostToolUse hook (Bash): Auto-check health after deploy commands.
# Detects deploy-related commands and hits health endpoints from CLAUDE.md.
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

PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(pwd)}"

# Extract the command
COMMAND="${CLAUDE_TOOL_INPUT_COMMAND:-}"
if [ -z "$COMMAND" ] && [ -n "${CLAUDE_TOOL_INPUT:-}" ]; then
    COMMAND=$(echo "$CLAUDE_TOOL_INPUT" | python3 -c "import json,sys; print(json.load(sys.stdin).get('command',''))" 2>/dev/null) || true
fi

[ -z "$COMMAND" ] && exit 0

# ---------------------------------------------------------------------------
# Detect deploy-related commands
# ---------------------------------------------------------------------------

is_deploy=false

# Railway deploys
echo "$COMMAND" | grep -qE '\brailway\s+(deploy|redeploy)\b' && is_deploy=true

# Vercel deploys
echo "$COMMAND" | grep -qE '\bvercel\s+(deploy|--prod)\b' && is_deploy=true

# Fly.io deploys
echo "$COMMAND" | grep -qE '\bflyctl\s+deploy\b' && is_deploy=true

# kubectl apply/rollout
echo "$COMMAND" | grep -qE '\bkubectl\s+(apply|rollout)\b' && is_deploy=true

# Git push to main (triggers auto-deploy on Railway/Vercel/etc.)
echo "$COMMAND" | grep -qE 'git\s+push.*\b(main|master)\b' && is_deploy=true

$is_deploy || exit 0

# ---------------------------------------------------------------------------
# Find health endpoints from CLAUDE.md
# ---------------------------------------------------------------------------

[ ! -f "$PROJECT_DIR/CLAUDE.md" ] && exit 0

# Extract URLs that look like health endpoints
health_urls=$(grep -oE 'https?://[^ ]+/health[^ ]*' "$PROJECT_DIR/CLAUDE.md" 2>/dev/null | head -3) || true

if [ -z "$health_urls" ]; then
    # Try to find any domain + /health pattern
    health_urls=$(grep -oE 'https?://[a-zA-Z0-9._-]+\.(app|dev|io|com)[^ ]*/health' "$PROJECT_DIR/CLAUDE.md" 2>/dev/null | head -3) || true
fi

[ -z "$health_urls" ] && exit 0

# ---------------------------------------------------------------------------
# Wait for deploy to propagate
# ---------------------------------------------------------------------------
# MONITOR ALTERNATIVE (zero-cost, event-driven):
#   If your deploy platform supports webhooks, register a Monitor watcher in
#   .claude/monitors/deploy-health.json instead of using this sleep-and-poll hook.
#   The Monitor fires only when the deploy completes — no fixed wait time, no wasted tokens.
#   See docs/architecture/monitor-integration.md for setup instructions.
#
# This hook is the polling fallback for environments without webhook support.

# Read deploy wait time from CLAUDE.md, default 30s for cloud deploys
DEPLOY_WAIT=30
if [ -f "$PROJECT_DIR/CLAUDE.md" ]; then
    custom_wait=$(grep -oE 'deploy_health_wait:\s*([0-9]+)' "$PROJECT_DIR/CLAUDE.md" 2>/dev/null | head -1 | grep -oE '[0-9]+') || true
    [ -n "$custom_wait" ] && DEPLOY_WAIT="$custom_wait"
fi

echo "DEPLOY DETECTED — checking health endpoints (waiting ${DEPLOY_WAIT}s for deploy to propagate)..."
echo "(Tip: configure .claude/monitors/deploy-health.json for event-driven health checks instead)"
sleep "$DEPLOY_WAIT"

while IFS= read -r url; do
    [ -z "$url" ] && continue
    status=$(timeout 10 curl -sf -o /dev/null -w "%{http_code}" "$url" 2>/dev/null) || status="timeout"

    if [ "$status" = "200" ]; then
        echo "  ✓ ${url} → ${status}"
    else
        echo "  ✗ ${url} → ${status}"
    fi
done <<< "$health_urls"

exit 0
