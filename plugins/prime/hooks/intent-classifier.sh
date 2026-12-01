#!/usr/bin/env bash
# intent-classifier.sh — Suggest the right toolkit skill for objective-shaped prompts.
#
# Fires on UserPromptSubmit. Pattern-matches the user's message and emits a
# one-line suggestion when a clear skill match exists. Silent on no-match.
#
# Suggests one of: /goal, /planning, /fix, /qa, /autopilot, /onboard.
# Reasoning: a /goal would have caught the v4 mode-line plugin-path bug 6
# hours earlier in the 2026-05-07 session — early structure beats ad-hoc.
#
# Skipped when:
# - User already typed a slash command (don't second-guess explicit choice)
# - A /goal is currently active (.claude/.goals/current.json)
# - Message is shorter than 4 words (greeting → /onboard handles it)

set -euo pipefail

PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(pwd)}"

# Claude Code passes hook input as JSON on stdin
PROMPT=""
if [ ! -t 0 ]; then
    PROMPT=$(jq -r '.prompt // ""' 2>/dev/null || true)
fi
[ -z "$PROMPT" ] && exit 0

# Skip if user already chose a skill
case "$PROMPT" in /*) exit 0 ;; esac

# Skip background-task completion notices: not user input (see triage-router.sh)
case "${PROMPT#"${PROMPT%%[![:space:]]*}"}" in
    '<task-notification>'*) exit 0 ;;
    *'[SYSTEM NOTIFICATION - NOT USER INPUT]'*'<task-notification>'*) exit 0 ;;
esac

# Skip if a goal is active — orchestrator is already inside /goal's loop
[ -f "$PROJECT_DIR/.claude/.goals/current.json" ] && exit 0

# Skip greetings / sub-3-word messages — /onboard already covers these.
# 3-word floor lets short-but-meaningful prompts through ("Auth is broken",
# "Implement OAuth login") while still filtering greetings ("hey there").
WORDS=$(echo "$PROMPT" | wc -w | tr -d ' ')
[ "$WORDS" -lt 3 ] && exit 0

LOWER=$(echo "$PROMPT" | tr '[:upper:]' '[:lower:]')
suggestion=""
why=""

# ── Classifier patterns (most-specific first) ──────────────────────────────

# QA / test invocations
if echo "$LOWER" | grep -qE "^(run|trigger|kick off) (the )?(tests?|qa|test suite)|^test (the |this )?[a-z]|validate (the |that )?[a-z]|check (if )?(tests?|build|ci) (is |are )?(passing|green|red|fail)"; then
    suggestion="/qa"
    why="test / validation language"

# Backlog / multi-item autonomous work
elif echo "$LOWER" | grep -qE "work (on|through)[a-z ]{0,20}(issues|backlog|tickets|prs)|autopilot|junior engineer|all (open )?(issues|prs)|pick up (issues|tickets)"; then
    suggestion="/autopilot"
    why="multi-item backlog work"

# Bug fix language (must come before /planning's "fix the X" matching)
elif echo "$LOWER" | grep -qE "^(fix|debug) |fails|broken|bug|crash|regression|not working|doesn't work|throws? (an? )?(error|exception)|stack trace"; then
    suggestion="/fix"
    why="bug-fix language detected"

# Single exploratory objective with a measurable target
elif echo "$LOWER" | grep -qE "(cut|reduce|drive|achieve|optimize|get) .{0,50}(under|below|toward|to [0-9]|by [0-9]|by next|by end)|(cut|reduce|drive|achieve|optimize|get) [^ ]+ [0-9]|^make .{0,40} (faster|smaller|cheaper|under)"; then
    suggestion="/goal"
    why="exploratory objective with target"

# Well-defined feature: build/add/implement language
elif echo "$LOWER" | grep -qE "^(add|build|implement|create|ship) (a |an |the |new )?[a-z]"; then
    suggestion="/planning → /implement"
    why="well-defined feature — plan, then implement"

else
    exit 0
fi

# Emit suggestion as a system-style hint to Claude
# Claude Code shows hook stdout to the model as context.
PREVIEW=$(echo "$PROMPT" | head -c 60 | tr '\n' ' ')
echo "💡 Intent looks like: ${suggestion} (${why})."
echo "   Consider: \`${suggestion} ${PREVIEW}…\`"
echo "   Continue ad-hoc if you prefer — this is a hint, not a redirect."

exit 0
