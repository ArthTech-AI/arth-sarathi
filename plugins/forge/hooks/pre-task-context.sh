#!/bin/bash
# PreToolUse hook (Task): Inject project context when spawning agents.
# Gives every agent a warm start with project state awareness.
#
# v3: Emits a byte-stable, cache-anchored STABLE prefix (project identity, stack,
#     conventions, domain rules) followed by a VOLATILE session-state suffix.
#
# The region between <!-- CACHE_ANCHOR_START --> and <!-- CACHE_ANCHOR_END --> is
# byte-identical across agent spawns in the same session (absent input changes).
# This lets Claude Code's automatic prompt caching dedupe it across team-spawned
# agents — M2 of the toolkit-claude-upgrade plan.
#
# Cache is regenerated only when CLAUDE.md, .claude/project-profile.md, or any
# .md under .claude/knowledge/ changes (content hash). Preserves the legacy
# haiku-skip (explore-light, Explore, claude-code-guide) and the 5-minute
# project-state-cache fast path written by session-bootstrap.sh.
#
# stdout is injected as context into the conversation (visible to the spawned agent).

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

# Only act if we have a CLAUDE.md (otherwise nothing to inject)
[ ! -f "$PROJECT_DIR/CLAUDE.md" ] && exit 0

# Don't inject for explore-light or haiku agents (keep them fast/cheap)
SUBAGENT_TYPE="${CLAUDE_TOOL_INPUT_SUBAGENT_TYPE:-}"
if [ -z "$SUBAGENT_TYPE" ] && [ -n "${CLAUDE_TOOL_INPUT:-}" ]; then
    SUBAGENT_TYPE=$(echo "$CLAUDE_TOOL_INPUT" | python3 -c "import json,sys; print(json.load(sys.stdin).get('subagent_type',''))" 2>/dev/null) || true
fi

case "$SUBAGENT_TYPE" in
    explore-light|Explore|explore|claude-code-guide)
        # These are lightweight/research agents — don't add overhead
        exit 0
        ;;
esac

# ---------------------------------------------------------------------------
# CC version gate (T13): disable anchor emission on older Claude Code that
# lacks agent-level prompt caching. session-bootstrap.sh writes the cache.
# ---------------------------------------------------------------------------

CC_VERSION_CACHE="$PROJECT_DIR/.claude/.cc-version.cache"
CACHE_ANCHORS_ENABLED=true

if [ -f "$CC_VERSION_CACHE" ]; then
    cc_anchor_ok=$(python3 -c "
import json, sys
try:
    d = json.load(open('$CC_VERSION_CACHE'))
    print('yes' if d.get('cache_anchors_supported', True) else 'no')
except Exception:
    print('yes')
" 2>/dev/null) || cc_anchor_ok="yes"
    [ "$cc_anchor_ok" = "no" ] && CACHE_ANCHORS_ENABLED=false
fi

# ---------------------------------------------------------------------------
# Hash helper (prefers shasum on macOS, sha256sum on Linux)
# ---------------------------------------------------------------------------

_hash_file() {
    if command -v shasum &>/dev/null; then
        shasum -a 256 "$1" 2>/dev/null | awk '{print $1}'
    elif command -v sha256sum &>/dev/null; then
        sha256sum "$1" 2>/dev/null | awk '{print $1}'
    else
        # Fallback: size+mtime (less precise, still deterministic per boot)
        if [ "$(uname)" = "Darwin" ]; then
            stat -f "%z-%m" "$1" 2>/dev/null
        else
            stat -c "%s-%Y" "$1" 2>/dev/null
        fi
    fi
}

_hash_stdin() {
    if command -v shasum &>/dev/null; then
        shasum -a 256 | awk '{print $1}'
    elif command -v sha256sum &>/dev/null; then
        sha256sum | awk '{print $1}'
    else
        # Fallback: md5/cksum
        cksum | awk '{print $1}'
    fi
}

# ---------------------------------------------------------------------------
# Compute input signature — deterministic, sorted
# ---------------------------------------------------------------------------

_compute_signature() {
    {
        [ -f "$PROJECT_DIR/CLAUDE.md" ] && _hash_file "$PROJECT_DIR/CLAUDE.md"
        [ -f "$PROJECT_DIR/.claude/project-profile.md" ] && _hash_file "$PROJECT_DIR/.claude/project-profile.md"
        if [ -d "$PROJECT_DIR/.claude/knowledge" ]; then
            # -L follows the symlink: .claude/knowledge points into the shared memory
            # store (~/.arthai/memory/<scope>/knowledge). Without -L, find returns 0
            # files for a symlinked dir and the cache would never invalidate.
            find -L "$PROJECT_DIR/.claude/knowledge" -type f -name "*.md" 2>/dev/null \
                | LC_ALL=C sort \
                | while read -r f; do
                    _hash_file "$f"
                done
        fi
    } | _hash_stdin
}

# ---------------------------------------------------------------------------
# Render the stable prefix block (sourced deterministically from inputs)
# ---------------------------------------------------------------------------

_render_stable_block() {
    # Project identity — H1 from CLAUDE.md, else directory basename
    local proj_line=""
    proj_line=$(awk '/^# /{sub(/^# /,""); print; exit}' "$PROJECT_DIR/CLAUDE.md" 2>/dev/null)
    [ -z "$proj_line" ] && proj_line="$(basename "$PROJECT_DIR")"

    echo "<!-- CACHE_ANCHOR_START -->"
    echo "## Project"
    echo "$proj_line"

    # Tech Stack block from CLAUDE.md (## Tech Stack section, capped at 10 lines)
    local stack
    stack=$(awk '/^## Tech Stack/{flag=1;next} /^## /{flag=0} flag && NF' "$PROJECT_DIR/CLAUDE.md" 2>/dev/null | head -10)
    if [ -n "$stack" ]; then
        echo ""
        echo "## Stack"
        echo "$stack"
    fi

    # Memory store pointer — org-wide KB/KG lives in one local store; this repo's
    # .claude/knowledge symlinks into it. Tell agents where it is so skills
    # (/implement, /planning, /qa, …) treat it as the source of context. Byte-stable
    # (a fixed path), so it doesn't disturb the cache anchor.
    local _mem_lib="$PROJECT_DIR/.claude/skills/_lib/arth-memory.sh"
    [ -f "$_mem_lib" ] || _mem_lib="${CLAUDE_PLUGIN_ROOT:-}/skills/_lib/arth-memory.sh"
    if [ -f "$_mem_lib" ]; then
        local _mem_dir
        _mem_dir=$(bash "$_mem_lib" context-dir 2>/dev/null || true)
        if [ -n "$_mem_dir" ] && [ -d "$_mem_dir" ]; then
            echo ""
            echo "## Memory Store"
            echo "Org-wide knowledge (KB/KG for every repo) lives in: $_mem_dir"
            echo "This repo's .claude/{knowledge,project-profile.md,okf} symlink into it. Use it as context."
        fi
    fi

    # Conventions (first 40 lines — enough for headers + top rules)
    if [ -f "$PROJECT_DIR/.claude/knowledge/shared/conventions.md" ]; then
        echo ""
        echo "## Conventions (from .claude/knowledge/shared/conventions.md)"
        head -40 "$PROJECT_DIR/.claude/knowledge/shared/conventions.md"
    fi

    # Domain rules (first 40 lines)
    if [ -f "$PROJECT_DIR/.claude/knowledge/shared/domain.md" ]; then
        echo ""
        echo "## Domain Rules (from .claude/knowledge/shared/domain.md)"
        head -40 "$PROJECT_DIR/.claude/knowledge/shared/domain.md"
    fi

    # Vocabulary (first 20 lines)
    if [ -f "$PROJECT_DIR/.claude/knowledge/shared/vocabulary.md" ]; then
        echo ""
        echo "## Vocabulary (from .claude/knowledge/shared/vocabulary.md)"
        head -20 "$PROJECT_DIR/.claude/knowledge/shared/vocabulary.md"
    fi

    echo "<!-- CACHE_ANCHOR_END -->"
}

# ---------------------------------------------------------------------------
# Emit AGENT CONTEXT header (kept for back-compat with test 16, assertion)
# ---------------------------------------------------------------------------

echo "AGENT CONTEXT (auto-injected by toolkit):"
echo ""

# ---------------------------------------------------------------------------
# Stable prefix: cache hit = reuse; miss = regenerate + save
# ---------------------------------------------------------------------------

if $CACHE_ANCHORS_ENABLED; then
    STABLE_CACHE="$PROJECT_DIR/.claude/.context-block.cache"
    sig=$(_compute_signature 2>/dev/null) || sig=""

    if [ -n "$sig" ]; then
        if [ -f "$STABLE_CACHE" ]; then
            stored_sig=$(head -1 "$STABLE_CACHE" 2>/dev/null | sed 's/^# sig: //')
            if [ "$stored_sig" = "$sig" ]; then
                tail -n +2 "$STABLE_CACHE"
            else
                mkdir -p "$(dirname "$STABLE_CACHE")" 2>/dev/null || true
                { echo "# sig: $sig"; _render_stable_block; } > "$STABLE_CACHE" 2>/dev/null || true
                tail -n +2 "$STABLE_CACHE" 2>/dev/null || _render_stable_block
            fi
        else
            mkdir -p "$(dirname "$STABLE_CACHE")" 2>/dev/null || true
            { echo "# sig: $sig"; _render_stable_block; } > "$STABLE_CACHE" 2>/dev/null || true
            tail -n +2 "$STABLE_CACHE" 2>/dev/null || _render_stable_block
        fi
    else
        # No hash tool available — render inline (still anchor-wrapped but uncached)
        _render_stable_block
    fi
    echo ""
fi

# ---------------------------------------------------------------------------
# Volatile suffix: current session state (read from session-bootstrap cache)
# ---------------------------------------------------------------------------

echo "## Session State"

CACHE_FILE="$PROJECT_DIR/.claude/.project-state-cache.json"
use_cache=false

if [ -f "$CACHE_FILE" ]; then
    if [ "$(uname)" = "Darwin" ]; then
        cache_age=$(( $(date +%s) - $(stat -f%m "$CACHE_FILE") ))
    else
        cache_age=$(( $(date +%s) - $(stat -c%Y "$CACHE_FILE") ))
    fi
    if [ "$cache_age" -lt 300 ]; then
        use_cache=true
    fi
fi

if $use_cache; then
    branch=$(python3 -c "import json; d=json.load(open('$CACHE_FILE')); print(d.get('branch',''))" 2>/dev/null) || true
    uncommitted=$(python3 -c "import json; d=json.load(open('$CACHE_FILE')); print(d.get('uncommitted',0))" 2>/dev/null) || true
    docker_status=$(python3 -c "import json; d=json.load(open('$CACHE_FILE')); print(d.get('docker_status',''))" 2>/dev/null) || true
    alembic_status=$(python3 -c "import json; d=json.load(open('$CACHE_FILE')); print(d.get('alembic_status',''))" 2>/dev/null) || true
    active_plan=$(python3 -c "import json; d=json.load(open('$CACHE_FILE')); print(d.get('active_plan',''))" 2>/dev/null) || true

    [ -n "$branch" ] && echo "  Branch: ${branch} (${uncommitted:-0} uncommitted files)"
    [ -n "$docker_status" ] && echo "  Docker: ${docker_status}"
    if [ "$alembic_status" = "⚠ pending migrations" ]; then
        echo "  ⚠ Alembic: local behind head (run 'alembic upgrade head')"
    elif [ -n "$alembic_status" ] && [ "$alembic_status" != "✓" ]; then
        echo "  Alembic: ${alembic_status}"
    fi
    [ -n "$active_plan" ] && echo "  Active plan: ${active_plan}"
else
    # Slow path: compute directly (backward compatible)
    if [ -d "$PROJECT_DIR/.git" ]; then
        branch=$(git -C "$PROJECT_DIR" rev-parse --abbrev-ref HEAD 2>/dev/null) || true
        uncommitted=$(git -C "$PROJECT_DIR" status --short 2>/dev/null | wc -l | tr -d ' ') || true
        [ -n "$branch" ] && echo "  Branch: ${branch} (${uncommitted:-0} uncommitted files)"
    fi

    if [ -f "$PROJECT_DIR/docker-compose.yml" ] && command -v docker &>/dev/null; then
        running=$(docker ps --format '{{.Names}}' 2>/dev/null | tr '\n' ', ' | sed 's/,$//' ) || true
        [ -n "$running" ] && echo "  Docker running: ${running}"
    fi

    for alembic_dir in "$PROJECT_DIR/backend" "$PROJECT_DIR"; do
        if [ -f "$alembic_dir/alembic.ini" ]; then
            for v in "$alembic_dir/.venv/bin/activate" "$PROJECT_DIR/.venv/bin/activate" "$PROJECT_DIR/venv/bin/activate"; do
                if [ -f "$v" ]; then
                    current=$(cd "$alembic_dir" && source "$v" && timeout 3 alembic current 2>/dev/null | head -1 | awk '{print $1}') || true
                    head_rev=$(cd "$alembic_dir" && source "$v" && timeout 3 alembic heads 2>/dev/null | head -1 | awk '{print $1}') || true
                    if [ -n "$current" ] && [ -n "$head_rev" ]; then
                        if [ "$current" = "$head_rev" ]; then
                            echo "  Alembic: up to date"
                        else
                            echo "  ⚠ Alembic: local behind head (run 'alembic upgrade head')"
                        fi
                    fi
                    break
                fi
            done
            break
        fi
    done

    if [ -d "$PROJECT_DIR/.claude/plans" ]; then
        plan_file=$(ls -t "$PROJECT_DIR/.claude/plans/"*.md 2>/dev/null | head -1) || true
        if [ -n "$plan_file" ]; then
            echo "  Active plan: $(basename "$plan_file")"
        fi
    fi
fi

exit 0
