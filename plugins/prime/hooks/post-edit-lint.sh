#!/bin/bash
# PostToolUse hook (Edit): Run linter on edited file and inject results.
# Catches lint errors at the point of introduction.
#
# stdout is injected as context.
# Only runs for known file types. Skips if linter not available.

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

# Extract file path
FILE_PATH="${CLAUDE_TOOL_INPUT_FILE_PATH:-}"
if [ -z "$FILE_PATH" ] && [ -n "${CLAUDE_TOOL_INPUT:-}" ]; then
    FILE_PATH=$(echo "$CLAUDE_TOOL_INPUT" | python3 -c "import json,sys; print(json.load(sys.stdin).get('file_path',''))" 2>/dev/null) || true
fi

[ -z "$FILE_PATH" ] && exit 0
[ ! -f "$FILE_PATH" ] && exit 0

# ---------------------------------------------------------------------------
# Python files — ruff check
# ---------------------------------------------------------------------------
if echo "$FILE_PATH" | grep -qE '\.py$'; then
    # Find ruff — check project venv first, then global
    RUFF=""
    for candidate in \
        "$PROJECT_DIR/backend/.venv/bin/ruff" \
        "$PROJECT_DIR/.venv/bin/ruff" \
        "$PROJECT_DIR/venv/bin/ruff"; do
        if [ -x "$candidate" ]; then
            RUFF="$candidate"
            break
        fi
    done
    [ -z "$RUFF" ] && command -v ruff &>/dev/null && RUFF="ruff"
    [ -z "$RUFF" ] && exit 0

    lint_status=0
    errors=$("$RUFF" check "$FILE_PATH" --no-fix --output-format concise 2>&1) || lint_status=$?
    if [ "$lint_status" -eq 0 ]; then
        echo "LINT (ruff): passed for $(basename "$FILE_PATH")"
    else
        echo "LINT (ruff): exit ${lint_status} in $(basename "$FILE_PATH")"
        printf '%s\n' "$errors" | head -8
    fi
    exit 0
fi

# ---------------------------------------------------------------------------
# TypeScript/JavaScript — eslint (only if fast, single file)
# ---------------------------------------------------------------------------
if echo "$FILE_PATH" | grep -qE '\.(ts|tsx|js|jsx)$'; then
    # Only run if eslint config exists nearby
    eslint_config=""
    for dir in "$(dirname "$FILE_PATH")" "$PROJECT_DIR" "$PROJECT_DIR/frontend"; do
        for cfg in ".eslintrc" ".eslintrc.js" ".eslintrc.json" ".eslintrc.yml" "eslint.config.js" "eslint.config.mjs"; do
            if [ -f "$dir/$cfg" ]; then
                eslint_config="$dir/$cfg"
                break 2
            fi
        done
    done

    # Also check package.json for eslintConfig
    if [ -z "$eslint_config" ]; then
        for dir in "$(dirname "$FILE_PATH")" "$PROJECT_DIR" "$PROJECT_DIR/frontend"; do
            if [ -f "$dir/package.json" ] && grep -q '"eslintConfig"' "$dir/package.json" 2>/dev/null; then
                eslint_config="$dir/package.json"
                break
            fi
        done
    fi

    [ -z "$eslint_config" ] && exit 0

    # Use only installed project eslint; never download packages from a hook.
    ESLINT=""
    for dir in "$(dirname "$FILE_PATH")" "$PROJECT_DIR" "$PROJECT_DIR/frontend"; do
        if [ -x "$dir/node_modules/.bin/eslint" ]; then
            ESLINT="$dir/node_modules/.bin/eslint"
            break
        fi
    done
    [ -z "$ESLINT" ] && exit 0
    lint_status=0
    errors=$("$ESLINT" "$FILE_PATH" --no-warn-ignored --format stylish 2>&1) || lint_status=$?
    if [ "$lint_status" -eq 0 ]; then
        echo "LINT (eslint): passed for $(basename "$FILE_PATH")"
    else
        echo "LINT (eslint): exit ${lint_status} in $(basename "$FILE_PATH")"
        printf '%s\n' "$errors" | head -8
    fi
    exit 0
fi

exit 0
