#!/bin/bash
# PreToolUse hook (Edit, Write): Check pending edits against arth-memory constraints.
# ADVISORY by default — constraint hits are injected as context, never blocked
# (Phase 3 of the integration plan flips HARD hits to blocking after dogfooding).
#
# Opt-in blocking: ARTH_CONSTRAINT_GATE=blocking makes HARD hits exit 2.
#
# stdout is injected as context. Exit 0 = allow (warnings only).
# Exit 2 = block the tool call (only in blocking mode, only on HARD hits).
#
# Absolutely fail-open: lib missing, memory off, timeout, malformed input →
# exit 0 with no output. Zero friction when arth-memory isn't installed.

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

PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(pwd)}"

# ---------------------------------------------------------------------------
# Cheap gates FIRST — this hook fires on EVERY Edit/Write, so the common case
# (arth-memory not installed / off) must cost only file tests, no spawns.
# ---------------------------------------------------------------------------

# Locate the arth-memory lib (repo-local install first, then plugin root).
# Not installed → not our concern, add zero friction.
MEM_LIB="$PROJECT_DIR/.claude/skills/_lib/arth-memory.sh"
[ -f "$MEM_LIB" ] || MEM_LIB="${CLAUDE_PLUGIN_ROOT:-}/skills/_lib/arth-memory.sh"
[ -f "$MEM_LIB" ] || exit 0

# Mirror of the lib's cmd_mode inputs (env override > marker > config.json):
# when none exist, mode resolves to off — bail before any python3/json work.
case "${ARTH_MEMORY:-}" in
    off|none|0|false|disabled) exit 0 ;;
esac
if [ -z "${ARTH_MEMORY:-}" ] \
    && [ ! -f "$HOME/.arthai/memory-configured" ] \
    && [ ! -f "$HOME/.arthai/config.json" ]; then
    exit 0
fi

# Extract file path from tool input
FILE_PATH="${CLAUDE_TOOL_INPUT_FILE_PATH:-}"
if [ -z "$FILE_PATH" ] && [ -n "${CLAUDE_TOOL_INPUT:-}" ]; then
    FILE_PATH=$(echo "$CLAUDE_TOOL_INPUT" | python3 -c "import json,sys; print(json.load(sys.stdin).get('file_path',''))" 2>/dev/null) || true
fi

[ -z "$FILE_PATH" ] && exit 0

# Short summary of the new content (Edit → new_string, Write → content)
SUMMARY=""
if [ -n "${CLAUDE_TOOL_INPUT:-}" ]; then
    SUMMARY=$(echo "$CLAUDE_TOOL_INPUT" | python3 -c "
import json, sys
d = json.load(sys.stdin)
text = d.get('new_string') or d.get('content') or ''
print(' '.join(text.split())[:300])
" 2>/dev/null) || true
fi

rel_path="${FILE_PATH#$PROJECT_DIR/}"
[ -z "$SUMMARY" ] && SUMMARY="edit $rel_path"

# Check the change against stored constraints. The lib no-ops (empty output,
# exit 0) when memory is off; hard 5s timeout so the hook can never hang a session.
HITS=""
if command -v timeout &>/dev/null; then
    HITS=$(timeout 5 bash "$MEM_LIB" constraint-check "$SUMMARY" "$rel_path" 2>/dev/null) || HITS=""
else
    HITS=$(bash "$MEM_LIB" constraint-check "$SUMMARY" "$rel_path" 2>/dev/null) || HITS=""
fi

# No matching constraints — stay silent
[ -z "$HITS" ] && exit 0

HARD_HITS=$(printf '%s\n' "$HITS" | grep '^HARD:' || true)
SOFT_HITS=$(printf '%s\n' "$HITS" | grep '^SOFT:' || true)

# ---------------------------------------------------------------------------
# HARD constraints — advisory by default, blocking only when opted in
# ---------------------------------------------------------------------------

if [ -n "$HARD_HITS" ]; then
    if [ "${ARTH_CONSTRAINT_GATE:-advisory}" = "blocking" ]; then
        # Exit 2 feedback travels on STDERR (Claude Code drops stdout for a
        # blocked PreToolUse call) — keep every line of the explanation there.
        {
            echo "⛔ BLOCKED: ${rel_path} — this change violates HARD constraint(s) in team memory:"
            echo "$HARD_HITS"
            [ -n "$SOFT_HITS" ] && echo "$SOFT_HITS"
            echo "Supersede the constraint in arth-memory if it no longer applies,"
            echo "or unset ARTH_CONSTRAINT_GATE to fall back to advisory mode."
        } >&2
        exit 2
    fi
    echo "🛑 HARD CONSTRAINT: ${rel_path} — this change appears to violate HARD constraint(s) from team memory:"
    echo "$HARD_HITS"
    echo "Do NOT proceed without addressing the constraint, or confirming with the user"
    echo "that it no longer applies (then supersede it in memory)."
fi

# ---------------------------------------------------------------------------
# SOFT constraints — always advisory context
# ---------------------------------------------------------------------------

if [ -n "$SOFT_HITS" ]; then
    echo "⚠️ Constraint advisory for ${rel_path}:"
    echo "$SOFT_HITS"
    echo "Team memory flags this pattern. Verify the change is intentional."
fi

exit 0
