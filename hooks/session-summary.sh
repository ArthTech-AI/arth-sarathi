#!/bin/bash
# Hook: Stop
# Prints engagement session summary.
# Shows files modified in the last 2 hours under clients/ directory,
# grouped by client, with current phase from engagement.json if available.

set -uo pipefail

# Find the project root — look for clients/ directory
PROJECT_ROOT=""
if [ -d "clients" ]; then
  PROJECT_ROOT="."
elif [ -d "../clients" ]; then
  PROJECT_ROOT=".."
else
  # Try project dir from Claude Code environment
  if [ -n "${CLAUDE_PROJECT_DIR:-}" ] && [ -d "${CLAUDE_PROJECT_DIR}/clients" ]; then
    PROJECT_ROOT="$CLAUDE_PROJECT_DIR"
  fi
fi

# If no clients directory found, exit silently
if [ -z "$PROJECT_ROOT" ]; then
  exit 0
fi

CLIENTS_DIR="${PROJECT_ROOT}/clients"

# Find markdown files modified in last 2 hours under clients/
MODIFIED_FILES=$(find "$CLIENTS_DIR" -name '*.md' -mmin -120 -type f 2>/dev/null | sort)

# Also check for JSON files (engagement.json, etc.)
MODIFIED_JSON=$(find "$CLIENTS_DIR" -name '*.json' -mmin -120 -type f 2>/dev/null | sort)

ALL_MODIFIED=$(printf '%s\n%s' "$MODIFIED_FILES" "$MODIFIED_JSON" | grep -v '^$' | sort -u)

# If nothing was modified, exit silently
if [ -z "$ALL_MODIFIED" ]; then
  exit 0
fi

# Collect unique client slugs
CLIENT_SLUGS=$(echo "$ALL_MODIFIED" | sed -n "s|${CLIENTS_DIR}/\([^/]*\)/.*|\1|p" | sort -u)

# If no client slugs found, exit silently
if [ -z "$CLIENT_SLUGS" ]; then
  exit 0
fi

# Count totals
TOTAL_FILES=$(echo "$ALL_MODIFIED" | wc -l | tr -d ' ')
TOTAL_CLIENTS=$(echo "$CLIENT_SLUGS" | wc -l | tr -d ' ')

# Print summary box
echo ""
echo "┌──────────────────────────────────────────────────┐"
echo "│            SESSION SUMMARY                       │"
echo "├──────────────────────────────────────────────────┤"
printf "│  Files modified:  %-30s│\n" "$TOTAL_FILES"
printf "│  Clients touched: %-30s│\n" "$TOTAL_CLIENTS"
echo "├──────────────────────────────────────────────────┤"

while IFS= read -r SLUG; do
  [ -z "$SLUG" ] && continue

  # Get current phase from engagement.json if it exists
  PHASE=""
  ENGAGEMENT_FILE="${CLIENTS_DIR}/${SLUG}/engagement.json"
  if [ -f "$ENGAGEMENT_FILE" ]; then
    PHASE=$(grep -o '"currentPhase"[[:space:]]*:[[:space:]]*"[^"]*"' "$ENGAGEMENT_FILE" 2>/dev/null | sed 's/.*"currentPhase"[[:space:]]*:[[:space:]]*"//;s/"$//' | head -1)
  fi

  if [ -n "$PHASE" ]; then
    printf "│  CLIENT: %-20s Phase: %-10s│\n" "$SLUG" "$PHASE"
  else
    printf "│  CLIENT: %-40s│\n" "$SLUG"
  fi

  # List files for this client
  CLIENT_FILES=$(echo "$ALL_MODIFIED" | grep "${CLIENTS_DIR}/${SLUG}/")
  while IFS= read -r FPATH; do
    [ -z "$FPATH" ] && continue
    # Show path relative to clients/<slug>/
    REL_PATH=$(echo "$FPATH" | sed "s|${CLIENTS_DIR}/${SLUG}/||")
    printf "│    - %-44s│\n" "$REL_PATH"
  done <<< "$CLIENT_FILES"

  echo "│                                                  │"
done <<< "$CLIENT_SLUGS"

echo "└──────────────────────────────────────────────────┘"
echo ""

exit 0
