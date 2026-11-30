#!/bin/bash
# PostToolUse: track confirmed command failures without evaluating command/output data.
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
python3 - <<'PY'
import atexit, hashlib, json, os, re, shlex, tempfile, time
from pathlib import Path
root = Path(os.environ.get('CLAUDE_PROJECT_DIR', os.getcwd()))
file = root / '.claude/.escalation-state.json'
command = os.environ.get('CLAUDE_TOOL_INPUT_COMMAND', '')
if not command:
    try:
        command = json.loads(os.environ.get('CLAUDE_TOOL_INPUT') or '{}').get('command', '')
    except ValueError:
        command = ''
code = os.environ.get('CLAUDE_TOOL_RESULT_EXIT_CODE', os.environ.get('CLAUDE_TOOL_EXIT_CODE', 'unknown'))
if not isinstance(command, str) or not command or not re.fullmatch(r'-?[0-9]+', code):
    raise SystemExit(0)
try:
    words = shlex.split(command)
except ValueError:
    raise SystemExit(0)
while words and re.match(r'^[A-Za-z_][A-Za-z0-9_]*=', words[0]):
    words.pop(0)
executable = Path(words[0]).name if words else '<command>'
base = executable if re.fullmatch(r'[A-Za-z0-9._-]{1,60}', executable) else '<command>'
if len(words) > 1 and words[1] in ('test', 'run', 'build', 'check', 'install', 'start', 'exec', '-m'):
    base += ' ' + words[1]
if int(code) != 0 and re.match(r'^\s*(ls|cat|head|tail|grep|rg|git\s+(status|log|diff|show|branch)|echo|pwd|which|type|file|wc)\b', command):
    raise SystemExit(0)
if (root / '.claude').is_symlink() or file.is_symlink():
    print('ESCALATION UNVERIFIED: state path is a symlink.')
    raise SystemExit(0)
if int(code) == 0 and not file.exists():
    raise SystemExit(0)
file.parent.mkdir(parents=True, exist_ok=True)
lock = file.with_suffix('.lock')
try:
    lock_fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
except FileExistsError:
    print('ESCALATION UNVERIFIED: another writer holds the state lock.')
    raise SystemExit(0)
os.close(lock_fd)
atexit.register(lambda: lock.unlink(missing_ok=True))
state = {'consecutive_failures': 0, 'last_error_signature': '', 'attempts': [], 'total_circuits_tripped': 0}
if file.exists():
    try:
        if file.stat().st_size > 1048576:
            raise ValueError('oversized')
        state = json.loads(file.read_text())
        if not isinstance(state, dict):
            raise ValueError('not an object')
    except (OSError, ValueError):
        print('ESCALATION UNVERIFIED: invalid existing state preserved.')
        raise SystemExit(0)
if int(code) == 0:
    if not file.exists() or state.get('last_command_base', base) != base:
        raise SystemExit(0)
    state.update(consecutive_failures=0, last_error_signature='', attempts=[])
else:
    error = os.environ.get('CLAUDE_TOOL_RESULT_STDERR') or os.environ.get('CLAUDE_TOOL_RESULT_STDOUT', '')
    normalized = re.sub(r'/[^ ]*|[0-9]{4,}', '', '\n'.join(error.splitlines()[-5:]))[:2000]
    signature = hashlib.sha256((base + ':' + normalized).encode()).hexdigest()[:16]
    same = state.get('last_error_signature') == signature
    state['consecutive_failures'] = int(state.get('consecutive_failures', 0)) + 1 if same else 1
    state['last_error_signature'] = signature
    state['last_command_base'] = base
    # Store command shape/hash only, never raw output or command arguments/tokens.
    state['attempts'] = ((state.get('attempts') or []) if same else [])[-4:] + [{'command': base, 'time': time.time()}]
    count = state['consecutive_failures']
    if count >= 3:
        state['total_circuits_tripped'] = int(state.get('total_circuits_tripped', 0)) + 1
        print(f'CIRCUIT BREAKER TRIPPED — {count} consecutive failures with same error signature.')
        print('STOP blind retries. CONSULT KNOWLEDGE BASE: .claude/knowledge/shared/ and .claude/qa-knowledge/.')
        print('Gather actual error, environment and dependency evidence. If still blocked, present a STUCK REPORT with attempts, evidence and the specific help needed.')
    elif count == 2:
        print('ESCALATION WARNING: 2 consecutive failures with same error pattern. Check the knowledge base before retrying.')
file.parent.mkdir(parents=True, exist_ok=True)
fd, temporary = tempfile.mkstemp(prefix='.escalation-', dir=file.parent)
try:
    with os.fdopen(fd, 'w') as stream:
        json.dump(state, stream, indent=2)
    os.replace(temporary, file)
finally:
    if os.path.exists(temporary):
        os.unlink(temporary)
PY
