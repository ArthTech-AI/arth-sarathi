#!/bin/bash
# PreToolUse hook (Edit, Write): Warn on edits to protected files.
# Does NOT block — only injects warnings so Claude thinks twice.
#
# stdout is injected as context. Exit 0 always (warnings only).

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

# Extract file path from tool input
FILE_PATH="${CLAUDE_TOOL_INPUT_FILE_PATH:-}"
if [ -z "$FILE_PATH" ] && [ -n "${CLAUDE_TOOL_INPUT:-}" ]; then
    FILE_PATH=$(echo "$CLAUDE_TOOL_INPUT" | python3 -c "import json,sys; print(json.load(sys.stdin).get('file_path',''))" 2>/dev/null) || true
fi

[ -z "$FILE_PATH" ] && exit 0

# Get just the filename and relative path
filename=$(basename "$FILE_PATH")
rel_path="${FILE_PATH#$PROJECT_DIR/}"

# ---------------------------------------------------------------------------
# Bug fix scope lock enforcement
# ---------------------------------------------------------------------------
# If /fix created a scope lock, enforce Fix Zone / Frozen Zone boundaries.
# Files in the Fix Zone are allowed. Watch Zone files get a warning.
# Frozen Zone files get a strong warning (not a hard block — hook can only warn).

SCOPE_LOCK="$PROJECT_DIR/.claude/.fix-scope-lock.json"
if [ -f "$SCOPE_LOCK" ]; then
    # Check if the file being edited is in the fix zone
    IN_FIX_ZONE=false
    IN_WATCH_ZONE=false

    FIX_ZONE=$(python3 -c "import json; print('\n'.join(json.load(open('$SCOPE_LOCK')).get('fix_zone',[])))" 2>/dev/null) || true
    WATCH_ZONE=$(python3 -c "import json; print('\n'.join(json.load(open('$SCOPE_LOCK')).get('watch_zone',[])))" 2>/dev/null) || true
    FROZEN_PATTERNS=$(python3 -c "import json; print('\n'.join(json.load(open('$SCOPE_LOCK')).get('frozen_zone_patterns',[])))" 2>/dev/null) || true

    # A zone entry matches the file itself or, for a directory, anything under it.
    # Fixed-string compare (a quoted case pattern), not a regex: zone paths carry
    # "." and other regex metacharacters. The loops read a here-string, NOT a
    # pipe: `echo … | while …; do IN_FIX_ZONE=true; done` ran in a subshell, so the
    # flags never left the loop and every edit during /fix (fix-zone files too)
    # was reported as a FROZEN ZONE violation.
    _in_zone() {  # $1 = newline-separated zone list
        local zone_file
        while IFS= read -r zone_file; do
            [ -n "$zone_file" ] || continue
            [ "$rel_path" = "$zone_file" ] && return 0
            case "$rel_path" in "${zone_file%/}"/*) return 0 ;; esac
        done <<<"$1"
        return 1
    }

    # Check fix zone
    if [ -n "$FIX_ZONE" ] && _in_zone "$FIX_ZONE"; then
        IN_FIX_ZONE=true
    fi

    # Check watch zone
    if ! $IN_FIX_ZONE && [ -n "$WATCH_ZONE" ] && _in_zone "$WATCH_ZONE"; then
        IN_WATCH_ZONE=true
    fi

    if $IN_FIX_ZONE; then
        : # Allowed — in Fix Zone
    elif $IN_WATCH_ZONE; then
        echo "⚠️ SCOPE WARNING: ${rel_path} is in the WATCH ZONE for the current bug fix."
        echo "This file is related to the fix but was not expected to need changes."
        echo "Explain WHY this file needs modification before proceeding."
    elif ! $IN_FIX_ZONE && ! $IN_WATCH_ZONE; then
        BUG_DESC=$(python3 -c "import json; print(json.load(open('$SCOPE_LOCK')).get('bug','unknown'))" 2>/dev/null) || true
        echo "🛑 SCOPE VIOLATION: ${rel_path} is in the FROZEN ZONE."
        echo "Bug fix scope: ${BUG_DESC}"
        echo "This file is NOT part of the fix and should NOT be modified."
        echo "If you must modify it, remove .claude/.fix-scope-lock.json first and explain why the scope expanded."
        echo "DO NOT edit this file unless the user explicitly approves the scope change."
    fi
fi

# ---------------------------------------------------------------------------
# Protected file patterns
# ---------------------------------------------------------------------------

# Dependency lock files (modifications should be intentional)
case "$filename" in
    requirements.txt)
        echo "⚠️ Protected file: ${rel_path}"
        echo "This file defines core dependencies. Removing packages can break the project."
        echo "Only modify if explicitly asked by the user."
        ;;
    package-lock.json|yarn.lock|pnpm-lock.yaml)
        echo "⚠️ Lock file: ${rel_path}"
        echo "Lock files should be modified via npm/yarn/pnpm install, not directly."
        ;;
    Cargo.lock)
        echo "⚠️ Lock file: ${rel_path}"
        echo "Cargo.lock should be modified via cargo commands, not directly."
        ;;
esac

# Environment files (may contain secrets)
case "$filename" in
    .env|.env.local|.env.production|.env.staging)
        echo "⚠️ Environment file: ${rel_path}"
        echo "May contain secrets. Never commit to git. Verify changes are intentional."
        ;;
esac

# Migration files (should not be auto-edited)
if echo "$rel_path" | grep -qE 'migrations/versions/|alembic/versions/|prisma/migrations/'; then
    echo "⚠️ Migration file: ${rel_path}"
    echo "Existing migrations should not be modified. Create a new migration instead."
fi

# CI/CD config files — match against rel_path for path-based patterns, filename for simple names
if echo "$rel_path" | grep -qE '\.github/workflows/|\.gitlab-ci\.yml|Jenkinsfile'; then
    echo "ℹ️ Infrastructure file: ${rel_path}"
    echo "Changes may affect CI/CD pipelines or deployments."
fi
case "$filename" in
    Dockerfile|docker-compose.yml|docker-compose.yaml)
        echo "ℹ️ Infrastructure file: ${rel_path}"
        echo "Changes may affect container builds or service topology."
        ;;
esac

exit 0
