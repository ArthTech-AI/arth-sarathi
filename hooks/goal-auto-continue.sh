#!/bin/bash
# Stop hook: Auto-continue the /goal loop when a goal is active.
#
# When /goal has an active objective with auto-continue enabled and unfinished
# subtasks, this hook injects a nudge on stdout and exits with code 2 so the
# model picks the next concrete action without the user having to type
# "continue" each turn.
#
# Reads:  .claude/.goals/current.json
# Writes: nothing (read-only — pure nudge)
# Exit:   0 = no-op (no active goal, paused, awaiting PR, or done)
#         2 = inject the nudge text on stdout, model continues

set -uo pipefail

PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(pwd)}"
GOAL_FILE="$PROJECT_DIR/.claude/.goals/current.json"

# No goal → silent no-op
[ -f "$GOAL_FILE" ] || exit 0

# Self-heal corrupt state (roadmap 3.10): a malformed state file otherwise leaves
# the user stranded in "GOAL ACTIVE" limbo. Quarantine it (never delete user data)
# so the next turn starts clean.
if ! python3 -c "import json,sys; d=json.load(open(sys.argv[1])); assert isinstance(d,dict) and 'status' in d" "$GOAL_FILE" 2>/dev/null; then
    mv "$GOAL_FILE" "$GOAL_FILE.corrupt" 2>/dev/null || true
    echo "Cleared corrupt goal state (saved as current.json.corrupt). Run /goal to start fresh."
    exit 0
fi

# ----------------------------------------------------------------------------
# Loop-guard: prevent runaway nudges if the model isn't actually progressing.
# Counter is per-goal, stored in a sibling file. Reset whenever turns_taken
# advances. If the counter exceeds STOP_HOOK_LOOP_LIMIT consecutive Stop
# events without progress, fall back to silent no-op (user takes the wheel).
# ----------------------------------------------------------------------------
STOP_HOOK_LOOP_LIMIT="${GOAL_AUTO_CONTINUE_LIMIT:-12}"
COUNTER_FILE="$PROJECT_DIR/.claude/.goals/.auto-continue-count"

NUDGE=$(python3 - "$GOAL_FILE" "$COUNTER_FILE" "$STOP_HOOK_LOOP_LIMIT" <<'PYEOF' 2>/dev/null
import json, os, sys

goal_path, counter_path, limit_str = sys.argv[1], sys.argv[2], sys.argv[3]
try:
    limit = int(limit_str)
except ValueError:
    limit = 12

try:
    with open(goal_path) as f:
        g = json.load(f)
except Exception:
    sys.exit(0)

status = g.get("status", "")
if status not in ("active",):
    # clarifying, proposed, paused, awaiting_pr, done, cleared → no nudge
    # (clarifying + proposed are mandatory user-input gates before autonomy starts)
    sys.exit(0)

stops = g.get("stops", {}) or {}
if not stops.get("auto_continue", False):
    sys.exit(0)

if stops.get("blocked_reason"):
    sys.exit(0)

# Find the next actionable subtask
subtasks = g.get("subtasks", []) or []
next_st = None
for st in subtasks:
    if st.get("status") == "in_progress":
        next_st = st
        break
if next_st is None:
    for st in subtasks:
        if st.get("status") in ("pending", None, ""):
            next_st = st
            break

# Loop-guard: read counter, compare turns_taken
turns_taken = (g.get("cost") or {}).get("turns_taken", 0)
goal_id = g.get("id", "unknown")

prev_id, prev_turns, prev_count = "", -1, 0
if os.path.exists(counter_path):
    try:
        with open(counter_path) as f:
            parts = f.read().strip().split("|")
            if len(parts) == 3:
                prev_id, prev_turns, prev_count = parts[0], int(parts[1]), int(parts[2])
    except Exception:
        pass

if prev_id == goal_id and prev_turns == turns_taken:
    new_count = prev_count + 1
else:
    new_count = 1

if new_count > limit:
    # Stuck — stop nudging until the model makes progress
    try:
        with open(counter_path, "w") as f:
            f.write(f"{goal_id}|{turns_taken}|{new_count}\n")
    except Exception:
        pass
    sys.exit(0)

try:
    os.makedirs(os.path.dirname(counter_path), exist_ok=True)
    with open(counter_path, "w") as f:
        f.write(f"{goal_id}|{turns_taken}|{new_count}\n")
except Exception:
    pass

# Build the nudge
objective = g.get("objective", "(no objective)")
if next_st:
    st_id = next_st.get("id", "?")
    st_text = next_st.get("text", "(no text)")
    done_when = next_st.get("done_when", "")
    msg = (
        f"GOAL ACTIVE — \"{objective}\"\n"
        f"Auto-continue: pick the next concrete action for subtask {st_id}: \"{st_text}\".\n"
    )
    if done_when:
        msg += f"This subtask is done when: {done_when}\n"
    msg += (
        "\n"
        "Don't ask, just do. After acting, capture evidence to .claude/.goals/current.json "
        "(append to evidence[], update turns[], increment cost.turns_taken, re-evaluate "
        "subtask + requirements). If the subtask is now done, mark it. If all subtasks "
        "are done and all requirements satisfied, move to Phase 6 (PR) — do not run "
        "`gh pr create` yourself; surface the summary and wait for the user."
    )
else:
    # All subtasks done — nudge to PR phase
    msg = (
        f"GOAL ACTIVE — \"{objective}\"\n"
        "All subtasks appear complete. Re-evaluate requirements against captured "
        "evidence. If all are satisfied, move to Phase 6 (PR): set "
        "status='awaiting_pr', auto_continue=false, and surface the goal summary. "
        "Do not run `gh pr create` yourself — wait for the user.\n"
    )

print(msg)
sys.exit(2)
PYEOF
)
rc=$?

# Python exits 2 with nudge text when a goal is active and progress is wanted.
# Python exits 0 (silent) for no-op cases. Anything else → treat as silent no-op.
if [ "$rc" = "2" ] && [ -n "${NUDGE:-}" ]; then
    printf '%s\n' "$NUDGE"
    exit 2
fi
exit 0
