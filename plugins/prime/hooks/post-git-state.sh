#!/bin/bash
# PostToolUse: advance autopilot only for a confirmed successful matching PR merge.
# Pushes, failed/queued merges and paused workflows never imply completion.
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
[ -f "$PROJECT_DIR/.claude/.workflow-state.json" ] || exit 0
python3 - "$PROJECT_DIR" <<'PY'
import datetime, json, os, re, shlex, sys, tempfile
from pathlib import Path
root = Path(sys.argv[1])
file = root / '.claude/.workflow-state.json'
if (root / '.claude').is_symlink() or file.is_symlink() or file.stat().st_size > 1048576:
    sys.exit(0)
if os.environ.get('CLAUDE_TOOL_EXIT_CODE') != '0':
    sys.exit(0)
try:
    raw = file.read_text()
    state = json.loads(raw)
    payload = json.loads(os.environ.get('CLAUDE_TOOL_INPUT') or '{}')
    command = os.environ.get('CLAUDE_TOOL_INPUT_COMMAND') or payload.get('command', '')
    words = shlex.split(command)
except (ValueError, TypeError):
    sys.exit(0)
if not isinstance(state, dict) or words[:3] != ['gh', 'pr', 'merge'] or len(words) < 4:
    sys.exit(0)
if (state.get('mode') != 'autopilot' or state.get('phase') != 'awaiting_merge'
        or state.get('status') in ('paused', 'blocked', 'stopped') or state.get('paused')
        or state.get('blocked_reason')):
    sys.exit(0)
number = str(state.get('pr_number', ''))
if not number.isdigit() or words[3] != number or '--auto' in words:
    sys.exit(0)
# Only accept a single direct invocation, with known merge options.
flags = {'--squash', '--merge', '--rebase', '--delete-branch', '-s', '-m', '-r', '-d'}
options = {'--match-head-commit', '--repo', '-R'}
i = 4
while i < len(words):
    if words[i] in flags:
        i += 1
    elif words[i] in options and i + 1 < len(words):
        i += 2
    else:
        sys.exit(0)
output = os.environ.get('CLAUDE_TOOL_OUTPUT', '')
pattern = r'(?im)^\s*[✓✔]?\s*(?:(?:squashed|rebased)\s+and\s+)?merged pull request\s+(?:[\w.-]+/[\w.-]+)?#' + number + r'\b'
if not re.search(pattern, output):
    sys.exit(0)
if state.get('current_item'):
    item = state['current_item']
    state.setdefault('session_summary', {}).setdefault('completed', []).append({
        'item': '#' + str(item.get('number', '?')), 'title': item.get('title', ''), 'pr': state['pr_number']})
state.update(phase='assess', current_item=None, pr_number=None, planned_scope=None,
             actual_scope={'files_changed': [], 'layers_touched': []}, attempts={'qa_fixes': 0, 'stuck_turns': 0},
             last_state_change=datetime.datetime.now(datetime.timezone.utc).isoformat())
# Preserve intervening user/workflow edits; never advance stale state.
if file.read_text() != raw:
    sys.exit(0)
fd, temporary = tempfile.mkstemp(prefix='.workflow-', dir=file.parent)
try:
    with os.fdopen(fd, 'w') as stream:
        json.dump(state, stream, indent=2)
    os.replace(temporary, file)
finally:
    if os.path.exists(temporary):
        os.unlink(temporary)
print('AUTOPILOT: Matching PR merge confirmed. Re-assessing priorities for next work item.')
PY
