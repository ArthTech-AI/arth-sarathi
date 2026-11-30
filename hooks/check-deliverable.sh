#!/bin/bash
# Hook: PostToolUse (Write)
# Validates deliverable format after writing.
# Prints warnings for missing version headers, dates, or executive summaries.
# Always exits 0 — warnings only, never blocks.

set -uo pipefail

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

# Extract file_path from CLAUDE_TOOL_INPUT (JSON)
FILE_PATH=""
if [ -n "${CLAUDE_TOOL_INPUT:-}" ]; then
  FILE_PATH=$(echo "$CLAUDE_TOOL_INPUT" | grep -o '"file_path"[[:space:]]*:[[:space:]]*"[^"]*"' | head -1 | sed 's/.*"file_path"[[:space:]]*:[[:space:]]*"//;s/"$//')
fi

# Fall back to first argument
if [ -z "$FILE_PATH" ] && [ $# -gt 0 ]; then
  FILE_PATH="$1"
fi

# Nothing to check if we couldn't determine the file path
if [ -z "$FILE_PATH" ]; then
  exit 0
fi

# Only check deliverables and proposals
if ! echo "$FILE_PATH" | grep -qE 'clients/[^/]+/(deliverables|proposals)/'; then
  exit 0
fi

# Resolve the actual file to check
ACTUAL_FILE="$FILE_PATH"
if [ ! -f "$ACTUAL_FILE" ]; then
  # File might not exist yet or path might be relative
  exit 0
fi

FILENAME=$(basename "$FILE_PATH")
WARNINGS=0

# Check for version header (vX.Y pattern) in first 5 lines
if ! head -n 5 "$ACTUAL_FILE" | grep -qiE 'v[0-9]+\.[0-9]+'; then
  echo "⚠️  Missing version header (vX.Y) in ${FILENAME}"
  WARNINGS=$((WARNINGS + 1))
fi

# Check for date (YYYY-MM-DD pattern) in first 10 lines
if ! head -n 10 "$ACTUAL_FILE" | grep -qE '[0-9]{4}-[0-9]{2}-[0-9]{2}'; then
  echo "⚠️  Missing date (YYYY-MM-DD) in ${FILENAME}"
  WARNINGS=$((WARNINGS + 1))
fi

# Check for executive summary if file has more than 50 lines
LINE_COUNT=$(wc -l < "$ACTUAL_FILE" | tr -d ' ')
if [ "$LINE_COUNT" -gt 50 ]; then
  if ! grep -qiE '(executive summary|## summary)' "$ACTUAL_FILE"; then
    echo "⚠️  Missing Executive Summary section in ${FILENAME} (${LINE_COUNT} lines)"
    WARNINGS=$((WARNINGS + 1))
  fi
fi

if [ "$WARNINGS" -gt 0 ]; then
  echo "   ${WARNINGS} format warning(s) for ${FILENAME}"
fi

exit 0
