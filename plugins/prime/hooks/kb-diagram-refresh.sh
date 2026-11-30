#!/bin/bash
# kb-diagram-refresh.sh — PostToolUse hook (Edit/Write on KB shared files)
#
# Fires when a KB markdown file in .claude/knowledge/shared/ is saved.
# Re-renders the KB architecture diagram in the background.
# Uses a lock file to prevent thundering-herd on rapid saves (EC-5).
#
# Hook type: PostToolUse (Edit, Write)
# Fires: after any Edit or Write to .claude/knowledge/shared/*.md
#
# Resilience: this hook MUST NOT break a Claude Code session. Every failure
# path — missing deps, unparseable input, unwritable lock dir, stat failure —
# exits 0 silently. No `set -e`.

# Read hook input (may be empty or malformed)
INPUT=$(cat 2>/dev/null || true)

# Parse file_path with python3 if available; otherwise grep fallback.
FILE_PATH=""
if command -v python3 >/dev/null 2>&1; then
    FILE_PATH=$(printf '%s' "$INPUT" | python3 -c "
import sys, json
try:
    data = json.loads(sys.stdin.read() or '{}')
    ti = data.get('tool_input', {}) or {}
    print(ti.get('file_path', ti.get('filePath', '')))
except Exception:
    print('')
" 2>/dev/null || echo "")
fi

# Only act on KB shared markdown files
case "$FILE_PATH" in
    */.claude/knowledge/shared/*.md) ;;
    *) exit 0 ;;
esac

# Derive project root from file path (strip /.claude/knowledge/shared/...)
PROJECT_ROOT="${FILE_PATH%%/.claude/knowledge/shared/*}"
if [[ -z "$PROJECT_ROOT" ]]; then
    exit 0
fi

LOCK_FILE="${PROJECT_ROOT}/.claude/knowledge/graph/.kb-diagram.lock"
KB_DIAGRAM="${PROJECT_ROOT}/.claude/skills/kb-architecture-diagram/kb-diagram.sh"

# Fall back to looking in the toolkit's own location
if [[ ! -x "$KB_DIAGRAM" ]]; then
    HOOK_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)" || HOOK_DIR=""
    if [[ -n "$HOOK_DIR" ]]; then
        KB_DIAGRAM="${HOOK_DIR}/../skills/kb-architecture-diagram/kb-diagram.sh"
    fi
fi

if [[ ! -x "$KB_DIAGRAM" ]]; then
    # Cannot locate kb-diagram.sh — skip silently
    exit 0
fi

# Lock check: skip if lock file is < 10 seconds old (EC-5 debounce)
if [[ -f "$LOCK_FILE" ]]; then
    lock_mtime=$(stat -f "%m" "$LOCK_FILE" 2>/dev/null || stat -c "%Y" "$LOCK_FILE" 2>/dev/null || echo 0)
    now=$(date +%s 2>/dev/null || echo 0)
    age=$(( now - lock_mtime ))
    if [[ "$age" -ge 0 && "$age" -lt 10 ]]; then
        exit 0
    fi
fi

# Best-effort lock write — NEVER let a mkdir/touch failure break the session
mkdir -p "$(dirname "$LOCK_FILE")" 2>/dev/null || exit 0
touch "$LOCK_FILE" 2>/dev/null || exit 0

# Run kb-diagram.sh in background from project root, suppress all output
( cd "$PROJECT_ROOT" 2>/dev/null && nohup "$KB_DIAGRAM" >/dev/null 2>&1 & ) 2>/dev/null || true

exit 0
