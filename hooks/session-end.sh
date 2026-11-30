#!/bin/bash
# SessionEnd hook — saves session state to memory for next conversation
# Receives JSON on stdin with: session_id, transcript_path, cwd, reason

set -euo pipefail

# Parse stdin
INPUT=$(cat)
TRANSCRIPT_PATH=$(echo "$INPUT" | python3 -c "import sys,json; print(json.load(sys.stdin).get('transcript_path',''))" 2>/dev/null || echo "")
SESSION_ID=$(echo "$INPUT" | python3 -c "import sys,json; print(json.load(sys.stdin).get('session_id',''))" 2>/dev/null || echo "unknown")
CWD=$(echo "$INPUT" | python3 -c "import sys,json; print(json.load(sys.stdin).get('cwd',''))" 2>/dev/null || echo "")

# Skip if no working directory
if [ -z "$CWD" ]; then
    exit 0
fi

# Derive project memory directory from CWD
# Claude Code stores project memory at ~/.claude/projects/-<path-with-dashes>/memory/
PROJECT_KEY=$(echo "$CWD" | sed 's|^/||' | sed 's|/|-|g')
MEMORY_DIR="$HOME/.claude/projects/-${PROJECT_KEY}/memory"
SESSION_STATE="$MEMORY_DIR/last-session.md"
TASK_DIR="$HOME/.claude/tasks"

mkdir -p "$MEMORY_DIR"

# Get current git state
BRANCH=$(cd "$CWD" 2>/dev/null && git branch --show-current 2>/dev/null || echo "unknown")
UNCOMMITTED=$(cd "$CWD" 2>/dev/null && git diff --name-only 2>/dev/null | head -10 || echo "none")
LAST_COMMIT=$(cd "$CWD" 2>/dev/null && git log --oneline -1 2>/dev/null || echo "unknown")

# Get task list state (if any active team)
TASKS=""
for team_dir in "$TASK_DIR"/*/; do
    if [ -d "$team_dir" ]; then
        TEAM_NAME=$(basename "$team_dir")
        for task_file in "$team_dir"*.json; do
            if [ -f "$task_file" ]; then
                TASK_INFO=$(python3 -c "
import json, sys
try:
    with open('$task_file') as f:
        t = json.load(f)
    status = t.get('status', 'unknown')
    subject = t.get('subject', 'unknown')
    if status != 'completed':
        print(f'- [{status}] {subject}')
except: pass
" 2>/dev/null)
                if [ -n "$TASK_INFO" ]; then
                    TASKS="$TASKS\n$TASK_INFO"
                fi
            fi
        done
    fi
done

# Extract last ~20 assistant messages from transcript for summary context
RECENT_CONTEXT=""
if [ -n "$TRANSCRIPT_PATH" ] && [ -f "$TRANSCRIPT_PATH" ]; then
    RECENT_CONTEXT=$(tail -50 "$TRANSCRIPT_PATH" 2>/dev/null | python3 -c "
import sys, json
messages = []
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        msg = json.loads(line)
        role = msg.get('role', '')
        if role == 'assistant':
            content = msg.get('content', '')
            if isinstance(content, list):
                text_parts = [p.get('text','') for p in content if isinstance(p, dict) and p.get('type') == 'text']
                content = ' '.join(text_parts)
            if isinstance(content, str) and len(content) > 20:
                # Take first 200 chars of each message
                messages.append(content[:200])
    except: pass
# Show last 5 messages
for m in messages[-5:]:
    print(f'- {m}')
" 2>/dev/null || echo "Could not parse transcript")
fi

# Write session state
cat > "$SESSION_STATE" << ENDOFSTATE
# Last Session State
**Updated**: $(date -u +"%Y-%m-%d %H:%M UTC")
**Session**: $SESSION_ID
**Branch**: $BRANCH
**Last Commit**: $LAST_COMMIT

## Uncommitted Changes
$UNCOMMITTED

## Pending Tasks
$(echo -e "$TASKS" | grep -v '^$' || echo "None")

## Recent Activity (last 5 messages)
$RECENT_CONTEXT

## Next Steps
Check /continue for full context restoration.
ENDOFSTATE

# ── Rebuild Knowledge Graph if KB files changed during this session ──────
# Check if any .claude/knowledge/shared/*.md files were modified
if [ -d "$CWD/.claude/knowledge/shared" ]; then
    # Marketplace plugin first (${CLAUDE_PLUGIN_ROOT}, or this hook's own
    # plugin dir), then the project-local path a symlink install creates.
    KG_INGEST=""
    _kg_hook_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd || echo /nonexistent)"
    for _kg_cand in "${CLAUDE_PLUGIN_ROOT:-/nonexistent}/skills/knowledge-graph/kg-ingest.sh" \
                    "$_kg_hook_dir/../skills/knowledge-graph/kg-ingest.sh" \
                    "$CWD/.claude/skills/knowledge-graph/kg-ingest.sh"; do
        if [ -f "$_kg_cand" ]; then KG_INGEST="$_kg_cand"; break; fi
    done
    if [ -n "$KG_INGEST" ]; then
        # Check if any KB files have been modified in the last 60 minutes (during this session)
        KB_CHANGED=$(find "$CWD/.claude/knowledge/shared" -name "*.md" -mmin -60 2>/dev/null | head -1)
        if [ -n "$KB_CHANGED" ]; then
            # Rebuild graph in background — don't block session end
            (cd "$CWD" && bash "$KG_INGEST" --rebuild 2>/dev/null) &
        fi
    fi
fi

exit 0
