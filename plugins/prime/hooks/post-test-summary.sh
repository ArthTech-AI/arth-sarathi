#!/bin/bash
# PostToolUse hook (Bash): Summarize test results after test runs.
# Detects pytest, jest, vitest, playwright output and injects a compact summary.
#
# stdout is injected as context.
#
# Arth Decisions failure triage (Phase 1 item 1.5, gate `triage`; contract
# skills/_lib/decisions-guard.md §9 hook rules + §10 gate call sites).
# Mode source, cheapest first, so the off path costs nothing (copied from
# hooks/triage-router.sh's pre-gate):
#   1. ARTH_DECISIONS_TRIAGE=0 — kill switch for this hook only, an alias of ARTH_DECISIONS_MODE=off.
#      ARTH_DECISIONS_MODE=off is the canonical switch.
#   2. Nothing that could enable Arth Decisions exists (no ARTH_DECISIONS_MODE, no
#      .claude/.arth-decisions.env, no "decisions" key in .claude/qa-config.json or
#      ~/.arthai/config.json) → off without invoking anything.
#   3. Otherwise `decisions-state.sh triage --mode ${ARTH_DECISIONS_MODE:-shadow}` is called ONCE,
#      only inside the pytest / jest-vitest / playwright blocks, only when the
#      parsed summary has failed>0 (or errors>0). decisions-state.sh resolves the
#      ladder itself (`decisions.sh mode --gate triage`: per-gate override, lock
#      demotion) and asks; the hook never calls `decisions.sh` directly.
# Deadline: ARTH_DECISIONS_CONTEXT=hook (3 s hard deadline inside the wrapper, zero
# retries, no fallback hop). Every Arth Decisions call is `|| true` under `set -e`: any
# wrapper failure (missing, timeout, malformed) → the hook prints exactly
# today's block and exits 0. Shadow prints nothing (the row is logged);
# enforce appends exactly ONE line `TEST TRIAGE (decisions): <cause> <conf>` after
# the block. The lint (ruff) and type-check (tsc) blocks never call Arth Decisions.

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

# Extract the command that was run
COMMAND="${CLAUDE_TOOL_INPUT_COMMAND:-}"
if [ -z "$COMMAND" ] && [ -n "${CLAUDE_TOOL_INPUT:-}" ]; then
    COMMAND=$(echo "$CLAUDE_TOOL_INPUT" | python3 -c "import json,sys; print(json.load(sys.stdin).get('command',''))" 2>/dev/null) || true
fi

# Get the tool output
OUTPUT="${CLAUDE_TOOL_OUTPUT:-}"

[ -z "$COMMAND" ] && exit 0
[ -z "$OUTPUT" ] && exit 0

# ---------------------------------------------------------------------------
# Arth Decisions pre-gate (zero subprocess when nothing could enable Arth Decisions). Only locates
# the state builder; the single call happens in decisions_triage below.
# ---------------------------------------------------------------------------
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(pwd)}"
DECISIONS_STATE_SH=""
# New names first, then the legacy aliases (removed in 1.2.0); widened inline
# so the off path still runs zero subprocesses. Fail-secure: an explicit off
# (kill switch 0/off/false/no, or mode off) under EITHER name wins.
_dec_triage="${ARTH_DECISIONS_TRIAGE:-}"; _dec_triage_old="${JEV_TRIAGE:-}"            # legacy alias
_dec_mode="${ARTH_DECISIONS_MODE:-}"; _dec_mode_old="${JEV_MODE:-}"                    # legacy alias
_dec_legacy_env=".arth-jev.env"                                                # legacy alias
_dec_keys='"(decisions|jev)"[[:space:]]*:'                                     # legacy alias
_dec_killed=0
for _dec_v in "$_dec_triage" "$_dec_triage_old"; do
    case "$_dec_v" in 0|[Oo][Ff][Ff]|[Ff][Aa][Ll][Ss][Ee]|[Nn][Oo]) _dec_killed=1 ;; esac
done
case "$_dec_mode_old" in [Oo][Ff][Ff]) _dec_mode=off ;; esac
case "$_dec_mode" in [Oo][Ff][Ff]) _dec_mode=off ;; esac
[ -n "$_dec_mode" ] || _dec_mode="$_dec_mode_old"
if [ "$_dec_killed" = 0 ] && [ "$_dec_mode" != "off" ]; then
    if [ -n "$_dec_mode" ] || [ -f "$PROJECT_DIR/.claude/.arth-decisions.env" ] \
       || [ -f "$PROJECT_DIR/.claude/$_dec_legacy_env" ] \
       || grep -qsE "$_dec_keys" "$PROJECT_DIR/.claude/qa-config.json" "${HOME:-/nonexistent}/.arthai/config.json"; then
        # install.sh symlinks this hook into <project>/.claude/hooks/; follow
        # the link back to the toolkit checkout (portable: no readlink -f).
        _hook_self="${BASH_SOURCE[0]}"
        while [ -L "$_hook_self" ]; do
            _hook_link="$(readlink "$_hook_self" 2>/dev/null || true)"
            [ -n "$_hook_link" ] || break
            case "$_hook_link" in
                /*) _hook_self="$_hook_link" ;;
                *)  _hook_self="$(dirname "$_hook_self")/$_hook_link" ;;
            esac
        done
        _HOOK_DIR="$(cd "$(dirname "$_hook_self")" 2>/dev/null && pwd || echo "/nonexistent")"
        for _decisions_cand in "$PROJECT_DIR/.claude/skills/_lib/decisions-state.sh" \
                         "${CLAUDE_PLUGIN_ROOT:-/nonexistent}/skills/_lib/decisions-state.sh" \
                         "$_HOOK_DIR/../skills/_lib/decisions-state.sh" \
                         "${HOME:-/nonexistent}/.claude-agents/skills/_lib/decisions-state.sh"; do
            if [ -f "$_decisions_cand" ]; then
                DECISIONS_STATE_SH="$_decisions_cand"
                break
            fi
        done
    fi
fi

# decisions_triage <runner> — prints at most one `TEST TRIAGE (decisions): …` line
# (enforce, acting token only); prints nothing for off/shadow/fallback/
# uncertain or on any failure. Never returns non-zero.
decisions_triage() {
    [ -n "$DECISIONS_STATE_SH" ] || return 0
    local _runner="$1" _tmp="" _line=""
    _tmp="$(mktemp 2>/dev/null)" || return 0
    printf '%s\n' "$OUTPUT" > "$_tmp" 2>/dev/null || true
    # The hook's values must win under either name (same values under the
    # legacy aliases, so no conflict warning; until 1.2.0).
    local _dec_timeout="${ARTH_DECISIONS_TIMEOUT_MS:-${JEV_TIMEOUT_MS:-3000}}"   # legacy alias
    local _dec_legacy_env=(JEV_CONTEXT=hook JEV_TIMEOUT_MS="$_dec_timeout")     # legacy alias
    # The mode: an explicit env mode, else `auto` (the wrapper's own ladder
    # decides). Never a default "shadow": that would upgrade a ladder that
    # resolved off (env file, config) into an ask.
    local _dec_hook_mode="${_dec_mode:-auto}"
    _line=$(ARTH_DECISIONS_CONTEXT=hook ARTH_DECISIONS_TIMEOUT_MS="$_dec_timeout" \
            env "${_dec_legacy_env[@]}" bash "$DECISIONS_STATE_SH" triage --mode "$_dec_hook_mode" \
                --skill post-test-summary --step triage --runner "$_runner" \
                --command "$COMMAND" --exit "${CLAUDE_TOOL_EXIT_CODE:-1}" \
                --output "$_tmp" 2>/dev/null | head -n1 || true)
    rm -f "$_tmp" 2>/dev/null || true
    case "$_line" in
        decision=off|decision=shadow|decision=fallback|decision=uncertain|decision=uncertain\ *|decision=) return 0 ;;
        decision=*) echo "TEST TRIAGE (decisions): ${_line#decision=}" ;;
    esac
    return 0
}

# ---------------------------------------------------------------------------
# Detect test runner and parse results
# ---------------------------------------------------------------------------

# pytest
if echo "$COMMAND" | grep -qE '\bpytest\b|python\s+-m\s+pytest'; then
    # Look for the summary line: "X passed, Y failed, Z errors in Ns"
    summary_line=$(echo "$OUTPUT" | grep -oE '[0-9]+ passed|[0-9]+ failed|[0-9]+ error' | head -5) || true

    if [ -n "$summary_line" ]; then
        passed=$(echo "$summary_line" | grep -oE '[0-9]+ passed' | grep -oE '[0-9]+') || passed=0   # (a bare `|| echo 0` printed a stray "0" into the summary)
        failed=$(echo "$summary_line" | grep -oE '[0-9]+ failed' | grep -oE '[0-9]+') || failed=0
        errors=$(echo "$summary_line" | grep -oE '[0-9]+ error' | grep -oE '[0-9]+') || errors=0

        echo "TEST SUMMARY (pytest): ${passed:-0} passed, ${failed:-0} failed, ${errors:-0} errors"

        # Extract failure names (FAILED lines)
        if [ "${failed:-0}" -gt 0 ] || [ "${errors:-0}" -gt 0 ]; then
            echo "  Failures:"
            echo "$OUTPUT" | grep -E '^FAILED |^ERROR ' | head -5 | while read -r line; do
                echo "    ${line}"
            done
            decisions_triage pytest
        fi
    fi
    exit 0
fi

# jest / vitest
if echo "$COMMAND" | grep -qE '\bnpm\s+test\b|\bnpx\s+(jest|vitest)\b|\bvitest\b'; then
    # Jest summary: "Test Suites: X passed, Y failed" / "Tests: X passed, Y failed"
    suite_line=$(echo "$OUTPUT" | grep -oE 'Test Suites:.*|Test Files[[:space:]].*' | head -1) || true
    test_line=$(echo "$OUTPUT" | grep -oE 'Tests:.*|Tests[[:space:]].*' | head -1) || true

    if [ -n "$suite_line" ] || [ -n "$test_line" ]; then
        echo "TEST SUMMARY (jest/vitest):"
        [ -n "$suite_line" ] && echo "  ${suite_line}"
        [ -n "$test_line" ] && echo "  ${test_line}"

        # Extract failed test names
        echo "$OUTPUT" | grep -E '✕|✗|FAIL ' | head -5 | while read -r line; do
            echo "  ${line}"
        done || true
        if printf '%s\n%s' "$test_line" "$suite_line" | grep -qE '\b[1-9][0-9]* failed'; then
            _js_runner="jest"
            case "$COMMAND" in *vitest*) _js_runner="vitest" ;; esac
            decisions_triage "$_js_runner"
        fi
    fi
    exit 0
fi

# playwright
if echo "$COMMAND" | grep -qE '\bplaywright\s+test\b'; then
    # Playwright summary: "X passed" / "X failed"
    summary=$(echo "$OUTPUT" | grep -oE '[0-9]+ passed|[0-9]+ failed|[0-9]+ skipped' | head -5) || true

    if [ -n "$summary" ]; then
        passed=$(echo "$summary" | grep -oE '[0-9]+ passed' | grep -oE '[0-9]+') || passed=0
        failed=$(echo "$summary" | grep -oE '[0-9]+ failed' | grep -oE '[0-9]+') || failed=0

        echo "TEST SUMMARY (playwright): ${passed:-0} passed, ${failed:-0} failed"

        if [ "${failed:-0}" -gt 0 ]; then
            echo "  Failed tests:"
            echo "$OUTPUT" | grep -E '✘|FAILED|failed' | head -5 | while read -r line; do
                echo "    ${line}"
            done
            decisions_triage playwright
        fi
    fi
    exit 0
fi

# Lint checks (ruff, eslint). POSIX [0-9] / [^[:space:]], not \d / \S: GNU grep has no
# \d in ERE, so on Linux these counts were always 0 (BSD grep accepts it).
if echo "$COMMAND" | grep -qE '\bruff\s+check\b'; then
    error_count=$(echo "$OUTPUT" | grep -cE '^[^[:space:]]+:[0-9]+:[0-9]+:' 2>/dev/null) || error_count=0
    if [ "${error_count:-0}" -gt 0 ]; then
        echo "LINT SUMMARY (ruff): ${error_count} issues found"
        # Show first 3 errors
        echo "$OUTPUT" | grep -E '^[^[:space:]]+:[0-9]+:[0-9]+:' | head -3 | while read -r line; do
            echo "  ${line}"
        done
        [ "$error_count" -gt 3 ] && echo "  ... and $((error_count - 3)) more"
    fi
    exit 0
fi

# TypeScript type check
if echo "$COMMAND" | grep -qE '\btsc\s+--noEmit\b'; then
    error_count=$(echo "$OUTPUT" | grep -cE '^.+\([0-9]+,[0-9]+\): error' 2>/dev/null) || error_count=0
    if [ "${error_count:-0}" -gt 0 ]; then
        echo "TYPE CHECK SUMMARY (tsc): ${error_count} type errors"
        echo "$OUTPUT" | grep -E '^.+\([0-9]+,[0-9]+\): error' | head -3 | while read -r line; do
            echo "  ${line}"
        done
        [ "$error_count" -gt 3 ] && echo "  ... and $((error_count - 3)) more"
    fi
    exit 0
fi

exit 0
