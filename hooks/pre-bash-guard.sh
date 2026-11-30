#!/bin/bash
# PreToolUse hook (Bash): Guard rails for dangerous commands.
# Blocks known-destructive operations, warns on risky ones.
#
# Exit 0  = allow the command
# Exit 2  = block the command (stdout shown as reason)
# stdout  = injected as context (warnings)
#
# Reads CLAUDE.md "Critical Rules" section for project-specific guards.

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

# The tool input is JSON — extract the command field
COMMAND="${CLAUDE_TOOL_INPUT_COMMAND:-}"

# If no command available, try parsing from CLAUDE_TOOL_INPUT JSON
if [ -z "$COMMAND" ] && [ -n "${CLAUDE_TOOL_INPUT:-}" ]; then
    COMMAND=$(echo "$CLAUDE_TOOL_INPUT" | python3 -c "import json,sys; print(json.load(sys.stdin).get('command',''))" 2>/dev/null) || true
fi

# Nothing to check
[ -z "$COMMAND" ] && exit 0

# A block (exit 2) reaches Claude only on STDERR — Claude Code drops stdout for
# a blocked PreToolUse call. The Codex adapter reads stdout, so say it on both.
_reason() { printf '%s\n' "$*"; printf '%s\n' "$*" >&2; }

# ---------------------------------------------------------------------------
# Hard blocks (exit 2 = block the tool call)
# ---------------------------------------------------------------------------

# Block: railway up (uploads untracked files — known to cause crashes)
if echo "$COMMAND" | grep -qE '(^|[^[:alnum:]_])railway[[:space:]]+up([^[:alnum:]_]|$)'; then
    _reason "⛔ BLOCKED: 'railway up' uploads untracked files and can crash services."
    _reason "Use 'git push' to deploy via Railway's auto-deploy instead."
    exit 2
fi

# Block: git push --force to main/master
if echo "$COMMAND" | grep -qE 'git[[:space:]]+push[[:space:]]+--force' || echo "$COMMAND" | grep -qE 'git[[:space:]]+push[[:space:]]+-f([^[:alnum:]_]|$)'; then
    if echo "$COMMAND" | grep -qE '(^|[^[:alnum:]_])(main|master)([^[:alnum:]_]|$)'; then
        _reason "⛔ BLOCKED: Force push to main is extremely dangerous."
        exit 2
    fi
fi

# Block: git push to main/master (should use a PR), via any remote and any
# destination spelling: `main`, `<src>:main`, `HEAD:main`, `refs/heads/main`,
# and the `+main` force-refspec. A branch merely named like main (main-fix,
# feature/main-fix, maintenance) and `--dry-run` stay allowed. `git -C <dir>` /
# `-c <k=v>` before `push` are accepted.
_GIT_PUSH='(^|[;&|(`"'"'"'[:space:]])git([[:space:]]+(-[Cc][[:space:]]+[^[:space:]]+|-[^[:space:]]+))*[[:space:]]+push'
_PUSH_MAIN="${_GIT_PUSH}"'([[:space:]]+[^;&|]*)?[[:space:]][+]?([^[:space:];&|:]*:)?(refs/heads/)?(main|master)([[:space:];&|)"'"'"']|$)'
# The --dry-run / -n exemption is scoped to each push SEGMENT (`git … push` up
# to the next ; & |), so `git push origin main; echo --dry-run` is still blocked.
while IFS= read -r _push_seg; do
    [ -n "$_push_seg" ] || continue
    if printf '%s' "$_push_seg" | grep -qE "$_PUSH_MAIN" \
       && ! printf '%s' "$_push_seg" | grep -qE '[[:space:]](--dry-run|-n)([[:space:]]|$)'; then
        _reason "⛔ BLOCKED: Never push directly to main. Create a PR instead."
        _reason "Use the /pr skill to create a pull request."
        exit 2
    fi
done <<<"$(printf '%s' "$COMMAND" | grep -oE "${_GIT_PUSH}"'[^;&|]*' || true)"

# Warn: pip uninstall (can break environments — but sometimes needed)
if echo "$COMMAND" | grep -qE '(^|[^[:alnum:]_])pip[[:space:]]+uninstall([^[:alnum:]_]|$)'; then
    echo "⚠️ pip uninstall can break the environment. Verify this is intentional."
    echo "If resolving a dependency conflict, consider using a fresh virtualenv instead."
fi

# Block: recursive rm on / , ~ , $HOME or a top-level project directory.
# POSIX ERE only (no \s / \b): the old pattern ended in \b, which GNU grep
# never matches after a non-word character, so `rm -rf /` and `rm -rf ~` were
# ALLOWED on Linux; BSD grep missed `-fr` and `/*` and blocked `rm -rf /tmp/x`.
# Recursive = any flag cluster with r/R (-rf, -fr, -Rf, -r -f) or --recursive;
# sudo (with its own flags, or path-qualified) is allowed in front; rm itself may be
# path-qualified (/bin/rm, /usr/bin/rm) or escaped (\rm); the target may be quoted.
_RM_PREFIX='(^|[;&|(`"'"'"'[:space:]])(([^;&|[:space:]]*/)?sudo([[:space:]]+-[^[:space:]]+)*[[:space:]]+)?([^;&|[:space:]]*/|\\)?rm[[:space:]]+([^;&|]*[[:space:]])?'
_RM_RECURSIVE="${_RM_PREFIX}"'(-[[:alpha:]]*[rR][[:alpha:]]*|--recursive)([[:space:]]|$)'
_RM_CRITICAL="${_RM_PREFIX}"'["'"'"']?((/|~/?|[$]HOME/?|[$][{]HOME[}]/?)[*]?|(\.git|node_modules/\.\.|backend|frontend|src|app)(/[^[:space:];&|]*)?)["'"'"']?([[:space:];&|)]|$)'
# rm may also start a quoted string (bash -c "rm -rf /", sh -c 'rm -rf ~'). The
# guard matches command TEXT, so a quoted literal such as `echo "rm -rf /"` is
# blocked too (accepted false positive: rephrase the echo). `git rm` only untracks
# files, so it is taken out before matching (`git rm -r --cached src` is allowed).
_RM_TEXT="$(printf '%s' "$COMMAND" | sed -E 's/git([[:space:]]+(-[Cc][[:space:]]+[^[:space:]]+|-[^[:space:]]+))*[[:space:]]+rm([[:space:]]|$)/git-rm\3/g')"
if echo "$_RM_TEXT" | grep -qE "$_RM_RECURSIVE" && echo "$_RM_TEXT" | grep -qE "$_RM_CRITICAL"; then
    _reason "⛔ BLOCKED: Destructive rm -rf on critical directory."
    _reason "This could delete important project files. Be more specific about what to remove."
    exit 2
fi

# Block: git reset --hard (with nuance)
# Allow: git reset --hard HEAD (reset working tree to current commit — safe)
# Block: git reset --hard HEAD~N, origin/main, specific SHAs (loses commits)
if echo "$COMMAND" | grep -qE 'git[[:space:]]+reset[[:space:]]+--hard'; then
    # Allow bare "git reset --hard" or "git reset --hard HEAD" (both = reset to current)
    if echo "$COMMAND" | grep -qE 'git[[:space:]]+reset[[:space:]]+--hard[[:space:]]*$' || echo "$COMMAND" | grep -qE 'git[[:space:]]+reset[[:space:]]+--hard[[:space:]]+HEAD[[:space:]]*$'; then
        echo "⚠️ git reset --hard HEAD — this discards all uncommitted changes."
    else
        _reason "⛔ BLOCKED: git reset --hard to a different commit discards work."
        _reason "If this is intentional, the user should run this command manually."
        exit 2
    fi
fi

# Block: git clean -fd on root (too broad)
if echo "$COMMAND" | grep -qE 'git[[:space:]]+clean[[:space:]]+-fd[[:space:]]*$'; then
    _reason "⛔ BLOCKED: git clean -fd removes all untracked files."
    _reason "This could delete user's work-in-progress files. Be more specific."
    exit 2
fi

# Block: git clean -f -d with -x / -X (also deletes ignored files: .env, build
# caches, local databases), any flag order or cluster (-fdx, -xdf, -f -d -x,
# --force -d -X). -n / --dry-run only lists, so it stays allowed.
_CLEAN_SEG="$(printf '%s' "$COMMAND" | grep -oE 'git([[:space:]]+(-[Cc][[:space:]]+[^[:space:]]+|-[^[:space:]]+))*[[:space:]]+clean([[:space:]]+[^;&|[:space:]]+)*' || true)"
if [ -n "$_CLEAN_SEG" ] \
   && printf '%s' "$_CLEAN_SEG" | grep -qE '[[:space:]](-[[:alpha:]]*f[[:alpha:]]*|--force)([[:space:]]|$)' \
   && printf '%s' "$_CLEAN_SEG" | grep -qE '[[:space:]]-[[:alpha:]]*d[[:alpha:]]*([[:space:]]|$)' \
   && printf '%s' "$_CLEAN_SEG" | grep -qE '[[:space:]]-[[:alpha:]]*[xX][[:alpha:]]*([[:space:]]|$)' \
   && ! printf '%s' "$_CLEAN_SEG" | grep -qE '[[:space:]](-[[:alpha:]]*n[[:alpha:]]*|--dry-run)([[:space:]]|$)'; then
    _reason "⛔ BLOCKED: git clean -fdx also deletes ignored files (.env, caches, local data)."
    _reason "List first with git clean -ndx, then remove specific paths."
    exit 2
fi

# ---------------------------------------------------------------------------
# Soft warnings (exit 0, but inject context)
# ---------------------------------------------------------------------------

# Warn: ruff --fix on broad scope
if echo "$COMMAND" | grep -qE 'ruff[[:space:]]+(check[[:space:]]+)?--fix[[:space:]]+\.' || echo "$COMMAND" | grep -qE 'ruff[[:space:]]+format[[:space:]]+\.'; then
    echo "⚠️ Broad ruff --fix/format scope. Consider targeting specific files only."
    echo "Broad auto-fixes can introduce unrelated changes."
fi

# Warn: commands that look like they target production
if echo "$COMMAND" | grep -qiE '(prod|production)' && ! echo "$COMMAND" | grep -qiE '(staging|test|dev|local)'; then
    echo "⚠️ This command appears to target production. Verify this is intentional."
    echo "DO NOT proceed without explicit user confirmation."
fi

# Warn: database operations on what looks like prod URLs
if echo "$COMMAND" | grep -qE 'psql.*railway\.net|pg_dump.*railway\.net|DATABASE_URL.*railway\.net'; then
    echo "⚠️ Database command targeting Railway (possibly production). Double-check the target."
    echo "DO NOT modify production data without explicit user confirmation."
fi

# Warn: CI/CD pipeline modifications
if echo "$COMMAND" | grep -qiE '(mv|cp|rm|edit|cat[[:space:]]*>).*\.(github|gitlab|circleci|buildkite)' || \
   echo "$COMMAND" | grep -qiE '(mv|cp|rm|edit|cat[[:space:]]*>).*(Jenkinsfile|azure-pipelines|bitbucket-pipelines)'; then
    echo "⚠️ Modifying CI/CD pipeline configuration. This affects the entire team's workflow."
    echo "Verify this change is intentional and won't break existing pipelines."
fi

# Warn: deploy target or infrastructure config changes
if echo "$COMMAND" | grep -qiE '(mv|cp|rm|cat[[:space:]]*>).*(railway\.(json|toml)|vercel\.json|fly\.toml|Dockerfile|docker-compose|terraform|k8s|helm)'; then
    echo "⚠️ Modifying deployment/infrastructure configuration."
    echo "Ask before changing deploy targets, service topology, or infrastructure."
fi

# Warn: npm/pip install of new packages (could affect lock files)
if echo "$COMMAND" | grep -qE '(^|[^[:alnum:]_])(npm|pip)[[:space:]]+install[[:space:]]+[a-zA-Z]' && ! echo "$COMMAND" | grep -qE -- '-r[[:space:]]+requirements'; then
    echo "ℹ️ Installing new package — this will modify lock files."
fi

# ---------------------------------------------------------------------------
# Cascade detection: if .fix-attempt-count exists and is >= 3, warn
# ---------------------------------------------------------------------------
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(pwd)}"
ATTEMPT_FILE="$PROJECT_DIR/.claude/.fix-attempt-count"
if [ -f "$ATTEMPT_FILE" ]; then
    ATTEMPTS=$(cat "$ATTEMPT_FILE" 2>/dev/null || echo "0")
    if [ "${ATTEMPTS:-0}" -ge 3 ]; then
        echo "🛑 CASCADE WARNING: ${ATTEMPTS} consecutive fix attempts detected."
        echo "STOP chaining fixes. Step back and reassess the root cause from scratch."
        echo "Read the original error, trace the code path, understand WHY before trying again."
        echo "If this is intentional, delete .claude/.fix-attempt-count to reset."
    fi
fi

exit 0
