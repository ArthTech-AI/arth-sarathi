#!/bin/bash
# Hook: PreToolUse (Write)
# Blocks writes to client deliverable directories without profile.md
# Ensures /client-discovery has been run before any deliverables are created.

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

# Extract file_path from CLAUDE_TOOL_INPUT (JSON)
FILE_PATH=""
if [ -n "${CLAUDE_TOOL_INPUT:-}" ]; then
  FILE_PATH=$(echo "$CLAUDE_TOOL_INPUT" | grep -o '"file_path"[[:space:]]*:[[:space:]]*"[^"]*"' | head -1 | sed 's/.*"file_path"[[:space:]]*:[[:space:]]*"//;s/"$//')
fi

# Fall back to first argument if CLAUDE_TOOL_INPUT didn't yield a path
if [ -z "$FILE_PATH" ] && [ $# -gt 0 ]; then
  FILE_PATH="$1"
fi

# Nothing to check if we couldn't determine the file path
if [ -z "$FILE_PATH" ]; then
  exit 0
fi

# Check if the path matches a client deliverable directory
# Patterns: clients/<slug>/deliverables/*, clients/<slug>/assessment/*,
#           clients/<slug>/proposals/*, clients/<slug>/architecture/*
if echo "$FILE_PATH" | grep -qE 'clients/[^/]+/(deliverables|assessment|proposals|architecture)/'; then
  # Extract the client slug (second path component after clients/)
  CLIENT_SLUG=$(echo "$FILE_PATH" | sed -n 's|.*clients/\([^/]*\)/.*|\1|p')

  if [ -z "$CLIENT_SLUG" ]; then
    exit 0
  fi

  # Determine the project root by looking for clients/ relative to the file path
  # Try common locations: working directory first, then walk up from the file path
  PROFILE_FOUND=false

  # Check relative to current working directory
  if [ -f "clients/${CLIENT_SLUG}/profile.md" ]; then
    PROFILE_FOUND=true
  fi

  # Check if FILE_PATH is absolute and derive project root
  if [ "$PROFILE_FOUND" = false ] && echo "$FILE_PATH" | grep -q '^/'; then
    PROJECT_ROOT=$(echo "$FILE_PATH" | sed "s|/clients/${CLIENT_SLUG}/.*||")
    if [ -f "${PROJECT_ROOT}/clients/${CLIENT_SLUG}/profile.md" ]; then
      PROFILE_FOUND=true
    fi
  fi

  if [ "$PROFILE_FOUND" = false ]; then
    echo "❌ Cannot write to ${FILE_PATH} — client profile not found."
    echo "   Run /client-discovery ${CLIENT_SLUG} first to create the client profile."
    exit 1
  fi
fi

exit 0
