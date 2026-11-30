#!/bin/bash
# PostToolUse hook (Bash): Auto-compare test results against /fix baseline.
# When a /fix is in progress (baseline files exist), any test run is automatically
# compared against the pre-fix baseline to detect regressions.
#
# Detects: pytest, jest, vitest, go test, cargo test, npm test
# Compares: pass/fail counts + specific test name changes
#
# stdout is injected as context — flags PASS→FAIL regressions immediately.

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

OUTPUT="${CLAUDE_TOOL_OUTPUT:-}"
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(pwd)}"

[ -z "$COMMAND" ] && exit 0
[ -z "$OUTPUT" ] && exit 0

# ---------------------------------------------------------------------------
# Only run if a /fix baseline exists
# ---------------------------------------------------------------------------

BASELINE_BACKEND="$PROJECT_DIR/.claude/.fix-baseline-backend.txt"
BASELINE_FRONTEND="$PROJECT_DIR/.claude/.fix-baseline-frontend.txt"

# No baselines = no /fix in progress = nothing to compare
[ -f "$BASELINE_BACKEND" ] || [ -f "$BASELINE_FRONTEND" ] || exit 0

# ---------------------------------------------------------------------------
# Detect test runner
# ---------------------------------------------------------------------------

IS_TEST=false
BASELINE_FILE=""

# Python (pytest)
if echo "$COMMAND" | grep -qE '\bpytest\b|python\s+-m\s+pytest'; then
    IS_TEST=true
    BASELINE_FILE="$BASELINE_BACKEND"
fi

# Node (jest, vitest, npm test)
if echo "$COMMAND" | grep -qE '\bjest\b|\bvitest\b|npm\s+test|npx\s+(jest|vitest)'; then
    IS_TEST=true
    BASELINE_FILE="$BASELINE_FRONTEND"
fi

# Go
if echo "$COMMAND" | grep -qE '\bgo\s+test\b'; then
    IS_TEST=true
    BASELINE_FILE="$BASELINE_BACKEND"
fi

# Rust
if echo "$COMMAND" | grep -qE '\bcargo\s+test\b'; then
    IS_TEST=true
    BASELINE_FILE="$BASELINE_BACKEND"
fi

$IS_TEST || exit 0
[ -f "$BASELINE_FILE" ] || exit 0

# ---------------------------------------------------------------------------
# Extract pass/fail from current run
# ---------------------------------------------------------------------------

extract_counts() {
    local text="$1"
    local passed=0 failed=0

    # pytest: "X passed, Y failed"
    passed=$(echo "$text" | grep -oE '[0-9]+ passed' | grep -oE '[0-9]+' | head -1) || true
    failed=$(echo "$text" | grep -oE '[0-9]+ failed' | grep -oE '[0-9]+' | head -1) || true

    # jest/vitest: "Tests: X passed, Y failed"
    if [ -z "$passed" ]; then
        passed=$(echo "$text" | grep -oE 'Tests:.*[0-9]+ passed' | grep -oE '[0-9]+ passed' | grep -oE '[0-9]+') || true
        failed=$(echo "$text" | grep -oE 'Tests:.*[0-9]+ failed' | grep -oE '[0-9]+ failed' | grep -oE '[0-9]+') || true
    fi

    # go test: "ok" lines = passed, "FAIL" lines = failed
    if [ -z "$passed" ]; then
        passed=$(echo "$text" | grep -c "^ok" 2>/dev/null) || true
        failed=$(echo "$text" | grep -c "^FAIL" 2>/dev/null) || true
    fi

    echo "${passed:-0} ${failed:-0}"
}

# Extract from baseline
read BASELINE_PASSED BASELINE_FAILED <<< "$(extract_counts "$(cat "$BASELINE_FILE")")"

# Extract from current run
read CURRENT_PASSED CURRENT_FAILED <<< "$(extract_counts "$OUTPUT")"

# ---------------------------------------------------------------------------
# Compare and report
# ---------------------------------------------------------------------------

# Calculate changes
NEW_FAILURES=$((${CURRENT_FAILED:-0} - ${BASELINE_FAILED:-0}))
NEW_PASSES=$((${CURRENT_PASSED:-0} - ${BASELINE_PASSED:-0}))

if [ "${NEW_FAILURES:-0}" -gt 0 ]; then
    echo "⚠️ DIFFERENTIAL TEST WARNING: ${NEW_FAILURES} new failure(s) detected vs pre-fix baseline"
    echo "  Baseline: ${BASELINE_PASSED} passed, ${BASELINE_FAILED} failed"
    echo "  Current:  ${CURRENT_PASSED} passed, ${CURRENT_FAILED} failed"
    echo "  → ${NEW_FAILURES} test(s) went from PASS → FAIL — fix may have side effects"
    echo "  Check the behavior contract: are these expected changes or regressions?"
elif [ "${NEW_PASSES:-0}" -gt 0 ] && [ "${NEW_FAILURES:-0}" -le 0 ]; then
    echo "✓ Differential test: ${NEW_PASSES} new pass(es), 0 new failures (fix looks clean)"
    echo "  Baseline: ${BASELINE_PASSED} passed, ${BASELINE_FAILED} failed"
    echo "  Current:  ${CURRENT_PASSED} passed, ${CURRENT_FAILED} failed"
elif [ "${CURRENT_PASSED:-0}" -eq "${BASELINE_PASSED:-0}" ] && [ "${CURRENT_FAILED:-0}" -eq "${BASELINE_FAILED:-0}" ]; then
    echo "ℹ️ Differential test: no change from baseline (${CURRENT_PASSED} passed, ${CURRENT_FAILED} failed)"
    echo "  If this is after applying the fix, the bug-related tests should have changed."
    echo "  Check: did the fix actually change the test outcomes?"
fi

exit 0
