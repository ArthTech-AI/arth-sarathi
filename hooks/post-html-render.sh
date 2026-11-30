#!/usr/bin/env bash
# PostToolUse hook (Write/Edit): mirror skill-produced markdown into HTML.
#
# Fires after Write/Edit, looks at the file path, and — when it falls inside
# a skill output directory — produces a sibling .html via render-html.sh and
# refreshes .claude/html-index.html via render-html-index.sh.
#
# Hook contract:
# - stdout = optional context line (only on render). Quiet otherwise.
# - exit 0 always. Render failures are logged but never block the tool call.
# - Idempotent: rendering the same file twice produces the same bytes.
#
# Disable with: CLAUDE_AGENTS_DISABLE_HTML=1
# Cap recursion / index thrash: CLAUDE_HTML_QUIET=1 is set internally.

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

# Bail fast when disabled.
if [ "${CLAUDE_AGENTS_DISABLE_HTML:-0}" = "1" ]; then
    exit 0
fi

PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(pwd)}"

# Resolve the renderer scripts. They can live in:
#  1) <project>/scripts/render-html.{sh,py}     (toolkit source repo)
#  2) <CLAUDE_PLUGIN_ROOT>/scripts/render-html.{sh,py}   (plugin install)
#  3) ~/.claude-agents/scripts/render-html.{sh,py}        (symlink install)
RENDER_SH=""
INDEX_SH=""
for candidate in \
    "$PROJECT_DIR/scripts/render-html.sh" \
    "${CLAUDE_PLUGIN_ROOT:-/nonexistent}/scripts/render-html.sh" \
    "$HOME/.claude-agents/scripts/render-html.sh"; do
    if [ -x "$candidate" ]; then
        RENDER_SH="$candidate"
        INDEX_SH="$(dirname "$candidate")/render-html-index.sh"
        break
    fi
done

# No renderer available — silently no-op (toolkit not installed yet, or partial).
if [ -z "$RENDER_SH" ] || [ ! -x "$RENDER_SH" ]; then
    exit 0
fi

# Extract the file path from the tool input.
FILE_PATH="${CLAUDE_TOOL_INPUT_FILE_PATH:-}"
if [ -z "$FILE_PATH" ] && [ -n "${CLAUDE_TOOL_INPUT:-}" ]; then
    FILE_PATH=$(printf '%s' "$CLAUDE_TOOL_INPUT" | python3 -c "import json,sys
try:
    print(json.load(sys.stdin).get('file_path',''))
except Exception:
    pass" 2>/dev/null) || true
fi

# Nothing to render?
[ -z "$FILE_PATH" ] && exit 0
[ ! -f "$FILE_PATH" ] && exit 0

# Only markdown.
case "$FILE_PATH" in
    *.md) ;;
    *) exit 0 ;;
esac

# Resolve absolute path and check that it's inside one of the watched
# directories under <project>/.claude/. Anything else is ignored — we only
# render skill outputs, not arbitrary doc edits.
ABS_PATH=$(cd "$(dirname "$FILE_PATH")" 2>/dev/null && pwd)/$(basename "$FILE_PATH")
PROJECT_ABS=$(cd "$PROJECT_DIR" 2>/dev/null && pwd)
[ -z "$PROJECT_ABS" ] && exit 0

case "$ABS_PATH" in
    "$PROJECT_ABS/.claude/plans/"*.md) ;;
    "$PROJECT_ABS/.claude/specs/"*.md) ;;
    "$PROJECT_ABS/.claude/qa/"*.md) ;;
    "$PROJECT_ABS/.claude/reports/"*.md) ;;
    "$PROJECT_ABS/.claude/.goals/"*.md) ;;
    "$PROJECT_ABS/.claude/knowledge/shared/"*.md) ;;
    "$PROJECT_ABS/.claude/wikis/"*.md) ;;
    "$PROJECT_ABS/.claude/project-profile.md") ;;
    *) exit 0 ;;
esac

export CLAUDE_HTML_QUIET=1

# Render the .md → .html (sibling). Failures are non-fatal.
RENDER_OUT=$("$RENDER_SH" "$ABS_PATH" 2>&1) || true

# Refresh the project-level index. Also non-fatal.
if [ -x "$INDEX_SH" ]; then
    "$INDEX_SH" "$PROJECT_ABS" >/dev/null 2>&1 || true
fi

# Emit a one-line context message so Claude sees the artifact was produced.
HTML_PATH="${ABS_PATH%.md}.html"
if [ -f "$HTML_PATH" ]; then
    REL_HTML="${HTML_PATH#$PROJECT_ABS/}"
    echo "html: rendered $REL_HTML (open .claude/html-index.html for the project index)"
fi

exit 0
