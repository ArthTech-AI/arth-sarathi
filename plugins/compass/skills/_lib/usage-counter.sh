#!/usr/bin/env bash
# usage-counter.sh — per-skill invocation counter for the mode-line decay rule.
#
# Reads/writes .claude/.skill-usage.json. Used by skills emitting mode lines
# (planning, implement, fix, qa, calibrate, pr, review-pr, autopilot) to
# decide whether to render the boxed-ladder (flashy) or single-line (dim)
# form of the mode line.
#
# Usage:
#   bash .claude/skills/_lib/usage-counter.sh increment <skill-name>
#     → increments counter + updates last_used; prints the new count
#
#   bash .claude/skills/_lib/usage-counter.sh should-show-hint <skill-name>
#     → prints "yes" or "no" based on decay rule (legacy v1 single-line hint)
#
#   bash .claude/skills/_lib/usage-counter.sh should-show-ladder <skill-name>
#     → prints "flashy" or "dim" (v4 boxed-ladder vs single-line decay)
#       Skills add their own escalation/explicit-flag detection on top of this.
#
#   bash .claude/skills/_lib/usage-counter.sh get <skill-name>
#     → prints "count last_used" (whitespace-separated; "0 -" if absent)
#
# The decay rule (matches skills/_lib/mode-line.md):
#   show hint/ladder when count <= 3 (first 3 invocations) OR last_used > 30 days ago
#
# Concurrency: NOT thread-safe. The counter is advisory (drives UX-only hint
# decay), so a lost increment under concurrent skill invocations (e.g.,
# autopilot running multiple skills in parallel) just delays decay by one
# invocation. Acceptable for the use case. If concurrency hardening is
# needed later, switch to flock(1) on COUNTER_FILE.
#
# Failure modes (all fail open — never blocks the caller):
# - jq missing: increment prints "1", should-show-hint "yes", should-show-ladder "flashy"
# - last_used unparseable on either BSD or GNU date: forces hint/ladder to "yes"/"flashy"
# - .skill-usage.json missing/corrupt: ensure_counter_file resets it to {}

set -euo pipefail

PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(pwd)}"
COUNTER_FILE="$PROJECT_DIR/.claude/.skill-usage.json"

ensure_counter_file() {
    mkdir -p "$(dirname "$COUNTER_FILE")"
    [ -f "$COUNTER_FILE" ] || echo '{}' > "$COUNTER_FILE"
}

cmd="${1:-}"
skill="${2:-}"

if [ -z "$cmd" ] || [ -z "$skill" ]; then
    echo "usage: $0 <increment|should-show-hint|should-show-ladder|get> <skill-name>" >&2
    exit 1
fi

ensure_counter_file

case "$cmd" in
    increment)
        # Read current, increment, write back. Print new count.
        if command -v jq >/dev/null 2>&1; then
            now=$(date -u +"%Y-%m-%dT%H:%M:%SZ")
            tmp="$COUNTER_FILE.tmp"
            jq --arg s "$skill" --arg now "$now" \
                '(.[$s].count // 0) as $cur | .[$s] = {count: ($cur + 1), last_used: $now}' \
                "$COUNTER_FILE" > "$tmp" && mv "$tmp" "$COUNTER_FILE"
            jq -r --arg s "$skill" '.[$s].count' "$COUNTER_FILE"
        else
            # No jq — fail open: print "1" so skills proceed without crashing.
            echo "1"
        fi
        ;;

    should-show-hint)
        # Decay rule: show if count <= 3 (first 3 invocations) OR last_used > 30 days ago.
        if ! command -v jq >/dev/null 2>&1; then
            echo "yes"
            exit 0
        fi
        count=$(jq -r --arg s "$skill" '.[$s].count // 0' "$COUNTER_FILE")
        last_used=$(jq -r --arg s "$skill" '.[$s].last_used // ""' "$COUNTER_FILE")

        if [ "$count" -le 3 ]; then
            echo "yes"
            exit 0
        fi

        if [ -z "$last_used" ]; then
            echo "yes"
            exit 0
        fi

        # macOS uses BSD date; Linux uses GNU date. Try both.
        last_epoch=$(date -j -f "%Y-%m-%dT%H:%M:%SZ" "$last_used" "+%s" 2>/dev/null \
                     || date -d "$last_used" "+%s" 2>/dev/null \
                     || echo "0")
        now_epoch=$(date -u +"%s")
        delta_days=$(( (now_epoch - last_epoch) / 86400 ))

        if [ "$delta_days" -gt 30 ]; then
            echo "yes"
        else
            echo "no"
        fi
        ;;

    should-show-ladder)
        # v4 decay rule: same trigger as should-show-hint, but returns
        # "flashy" or "dim" instead of "yes"/"no" so callers can render the
        # boxed ladder vs single dim line.
        if ! command -v jq >/dev/null 2>&1; then
            echo "flashy"
            exit 0
        fi
        count=$(jq -r --arg s "$skill" '.[$s].count // 0' "$COUNTER_FILE")
        last_used=$(jq -r --arg s "$skill" '.[$s].last_used // ""' "$COUNTER_FILE")

        if [ "$count" -le 3 ]; then
            echo "flashy"
            exit 0
        fi

        if [ -z "$last_used" ]; then
            echo "flashy"
            exit 0
        fi

        last_epoch=$(date -j -f "%Y-%m-%dT%H:%M:%SZ" "$last_used" "+%s" 2>/dev/null \
                     || date -d "$last_used" "+%s" 2>/dev/null \
                     || echo "0")
        now_epoch=$(date -u +"%s")
        delta_days=$(( (now_epoch - last_epoch) / 86400 ))

        if [ "$delta_days" -gt 30 ]; then
            echo "flashy"
        else
            echo "dim"
        fi
        ;;

    get)
        if command -v jq >/dev/null 2>&1; then
            count=$(jq -r --arg s "$skill" '.[$s].count // 0' "$COUNTER_FILE")
            last=$(jq -r --arg s "$skill" '.[$s].last_used // "-"' "$COUNTER_FILE")
            echo "$count $last"
        else
            echo "0 -"
        fi
        ;;

    *)
        echo "unknown command: $cmd" >&2
        echo "usage: $0 <increment|should-show-hint|should-show-ladder|get> <skill-name>" >&2
        exit 1
        ;;
esac
