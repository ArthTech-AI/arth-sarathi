#!/bin/bash
# Stop hook: Auto-continue the /autopilot loop between phases.
#
# When /autopilot has mode=autopilot and is mid-flight (not awaiting_merge,
# not blocked, not paused, not done), this hook injects a one-line nudge on
# stdout and exits 2 so the model picks up the next phase without the user
# having to type "continue".
#
# Critically: when phase=awaiting_merge or phase=blocked, the hook stays
# silent — those are mandatory human-gate checkpoints (PR review, escalation).
#
# Reads:  .claude/.workflow-state.json
# Writes: nothing (read-only)
# Exit:   0 = silent no-op (no autopilot, paused, awaiting merge, blocked, done)
#         2 = inject nudge, model continues

set -uo pipefail

PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(pwd)}"
STATE_FILE="$PROJECT_DIR/.claude/.workflow-state.json"

[ -f "$STATE_FILE" ] || exit 0

# Self-heal corrupt state (roadmap 3.10): a malformed state file otherwise leaves
# the user stranded mid-autopilot. Quarantine it (never delete user data) so the
# next turn starts clean.
if ! python3 -c "import json,sys; d=json.load(open(sys.argv[1])); assert isinstance(d,dict) and 'mode' in d" "$STATE_FILE" 2>/dev/null; then
    mv "$STATE_FILE" "$STATE_FILE.corrupt" 2>/dev/null || true
    echo "Cleared corrupt autopilot state (saved as .workflow-state.json.corrupt). Run /autopilot to restart."
    exit 0
fi

STOP_HOOK_LOOP_LIMIT="${AUTOPILOT_AUTO_CONTINUE_LIMIT:-15}"
COUNTER_FILE="$PROJECT_DIR/.claude/.autopilot-auto-continue-count"

NUDGE=$(python3 - "$STATE_FILE" "$COUNTER_FILE" "$STOP_HOOK_LOOP_LIMIT" <<'PYEOF' 2>/dev/null
import json, os, sys

state_path, counter_path, limit_str = sys.argv[1], sys.argv[2], sys.argv[3]
try:
    limit = int(limit_str)
except ValueError:
    limit = 15

try:
    with open(state_path) as f:
        s = json.load(f)
except Exception:
    sys.exit(0)

mode = s.get("mode", "")
if mode != "autopilot":
    sys.exit(0)

phase = s.get("phase", "")
# Phases that require human input — never nudge through these
HUMAN_GATES = {"awaiting_merge", "blocked", "paused", "done", "stopped"}
if phase in HUMAN_GATES:
    sys.exit(0)

# Per-item spawn budget already exceeded → don't nudge through (matches Phase 5 rule)
cost = s.get("cost", {}) or {}
if cost.get("agents_spawned_this_item", 0) >= 6:
    sys.exit(0)

current = s.get("current_item") or {}
item_label = ""
if current:
    n = current.get("number")
    t = current.get("title", "")
    if n:
        item_label = f"#{n} {t}".strip()
    else:
        item_label = t

# Loop guard: track current_item.number + phase + qa_fixes attempts to detect no-progress
attempts = s.get("attempts", {}) or {}
qa_fixes = attempts.get("qa_fixes", 0)
fingerprint = f"{current.get('number','-')}|{phase}|{qa_fixes}"

prev_fp, prev_count = "", 0
if os.path.exists(counter_path):
    try:
        with open(counter_path) as f:
            parts = f.read().strip().split("|", 1)
            if len(parts) == 2:
                prev_fp = parts[0]
                prev_count = int(parts[1])
    except Exception:
        pass

if prev_fp == fingerprint:
    new_count = prev_count + 1
else:
    new_count = 1

if new_count > limit:
    try:
        os.makedirs(os.path.dirname(counter_path), exist_ok=True)
        with open(counter_path, "w") as f:
            f.write(f"{fingerprint}|{new_count}\n")
    except Exception:
        pass
    sys.exit(0)

try:
    os.makedirs(os.path.dirname(counter_path), exist_ok=True)
    with open(counter_path, "w") as f:
        f.write(f"{fingerprint}|{new_count}\n")
except Exception:
    pass

# Phase-specific next-action nudges
PHASE_NUDGES = {
    "assess":      "Continue Phase 1 (ASSESS): rank the queue and pick the next item.",
    "classify":    "Continue Phase 2 (CLASSIFY): score risk for the current item before touching code.",
    "verify":      "Continue Phase 3 (VERIFY): confirm the issue is reproducible before planning.",
    "plan":        "Continue Phase 4 (PLAN): finalize approach and planned_scope, then move to implement.",
    "implement":   "Continue Phase 5 (IMPLEMENT): make progress on the next file/step in the plan.",
    "qa":          "Continue Phase 6 (QA): run tests/lint/types and resolve any failures.",
    "self-review": "Continue Phase 7 (SELF-REVIEW): scope guard + completion criteria check, then move to PR.",
    "pr":          "Continue Phase 8 (PR): create the PR, then STOP for human merge approval.",
}

phase_nudge = PHASE_NUDGES.get(phase, f"Continue the autopilot workflow (phase: {phase}).")

prefix = f"AUTOPILOT ACTIVE — phase: {phase}"
if item_label:
    prefix += f" | item: {item_label}"

msg = (
    f"{prefix}\n"
    f"{phase_nudge}\n"
    "\n"
    "Auto-continue: don't ask, just do the next concrete step. After acting, "
    "update .claude/.workflow-state.json (phase, evidence[], completed criteria). "
    "Stop only at: PR creation (Phase 8), QA blocked (>=2 fix attempts), risk "
    "escalation (>=Level 3), or scope grew >1.5x planned."
)

print(msg)
sys.exit(2)
PYEOF
)
rc=$?

if [ "$rc" = "2" ] && [ -n "${NUDGE:-}" ]; then
    printf '%s\n' "$NUDGE"
    exit 2
fi
exit 0
