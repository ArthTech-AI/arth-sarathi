#!/usr/bin/env bash
# token-budget.sh — Measure the toolkit's per-session context injection.
#
# Roadmap Horizon 2.4 ("publish a token budget; cut the default footprint").
# The #1 named anti-pattern in the 2026 ecosystem is context bloat. Being the
# toolkit that *advertises* its context cost is itself a differentiator — but
# only if the number is real. This script measures it by actually running the
# injecting hooks against a throwaway project and counting their output.
#
# What gets injected per session:
#   - SessionStart hooks (session-bootstrap) — once, at session start
#   - UserPromptSubmit triage-router — FULL routing table on the first message,
#     a compact reminder on every message after (the hook's whole reason to exist)
#
# Token estimate: ~4 chars/token (standard rough heuristic).
#
# Usage:  scripts/token-budget.sh [--json]
# Exit 0 always.

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HOOKS="$SCRIPT_DIR/hooks"
JSON=0
[ "${1:-}" = "--json" ] && JSON=1

_tokens() { echo $(( ${1:-0} / 4 )); }
_bytes()  { printf '%s' "${1:-}" | wc -c | tr -d ' '; }

# Throwaway project so hooks don't touch the real repo
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/.claude"

run_hook() { # $1=hook file, rest=env already exported; prints stdout
    [ -f "$1" ] || { echo ""; return; }
    ( CLAUDE_PROJECT_DIR="$TMP" bash "$1" 2>/dev/null ) || true
}

# ---------------------------------------------------------------------------
# 1. SessionStart — session-bootstrap (fires once per session)
# ---------------------------------------------------------------------------
boot_out=$(CLAUDE_PROJECT_DIR="$TMP" bash "$HOOKS/session-bootstrap.sh" 2>/dev/null </dev/null || true)
boot_tok=$(_tokens "$(_bytes "$boot_out")")

# ---------------------------------------------------------------------------
# 2. triage-router FIRST message (full routing table, once)
# ---------------------------------------------------------------------------
rm -f "$TMP/.claude/.triage-full-emitted" 2>/dev/null
first_out=$(CLAUDE_PROJECT_DIR="$TMP" CLAUDE_USER_PROMPT="add a new feature to the backend" \
    bash "$HOOKS/triage-router.sh" 2>/dev/null </dev/null || true)
first_tok=$(_tokens "$(_bytes "$first_out")")

# ---------------------------------------------------------------------------
# 3. triage-router FOLLOW-UP message (compact reminder, every message after)
#    (marker now exists from step 2, so the hook emits the compact path)
# ---------------------------------------------------------------------------
next_out=$(CLAUDE_PROJECT_DIR="$TMP" CLAUDE_USER_PROMPT="now add tests for it" \
    bash "$HOOKS/triage-router.sh" 2>/dev/null </dev/null || true)
next_tok=$(_tokens "$(_bytes "$next_out")")

# ---------------------------------------------------------------------------
# Session model: bootstrap + first-message table, then compact reminder each turn
# ---------------------------------------------------------------------------
startup_tok=$(( boot_tok + first_tok ))
# Illustrative 20-turn session: startup once + compact reminder ×19 more turns
session20_tok=$(( startup_tok + next_tok * 19 ))

if [ "$JSON" = 1 ]; then
    printf '{"session_start_tokens":%d,"first_message_table_tokens":%d,"per_turn_reminder_tokens":%d,"startup_tokens":%d,"est_20turn_session_tokens":%d}\n' \
        "$boot_tok" "$first_tok" "$next_tok" "$startup_tok" "$session20_tok"
    exit 0
fi

echo "Toolkit per-session token budget (measured)"
echo "─────────────────────────────────────────────"
printf "  SessionStart (session-bootstrap):  %5d tokens   (once)\n" "$boot_tok"
printf "  First message (full routing table):%5d tokens   (once)\n" "$first_tok"
printf "  Each turn after (compact reminder): %4d tokens   (per message)\n" "$next_tok"
echo "  ─────────────────────────────────────────────"
printf "  Startup cost:                      %5d tokens\n" "$startup_tok"
printf "  Est. 20-turn session:              %5d tokens   (startup + reminder×19)\n" "$session20_tok"
echo ""
echo "  The triage-router injects the full table ONCE, then compact reminders —"
echo "  the design that keeps steady-state cost low. Re-run after changing hooks"
echo "  to keep the published budget honest."
