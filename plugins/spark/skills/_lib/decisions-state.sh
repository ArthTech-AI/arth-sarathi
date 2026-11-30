#!/usr/bin/env bash
# decisions-state.sh — gate call sites' ONE command (skills/_lib/decisions-guard.md §10).
#
# Thin, fail-open bash entry for decisions-state.py (python3 stdlib only), which
# builds a gate's state JSON from argv-named files, resolves the per-gate
# mode through decisions.sh, asks, applies the question file's thresholds and
# prints a decision token. Same shape as decisions.sh: this wrapper only locates
# the implementation and execs python3.
#
# ── Usage ────────────────────────────────────────────────────────────────────
#   decisions-state.sh <gate> --mode <off|shadow|enforce> --skill S --step T [gate inputs…]
#   decisions-state.sh outcome <gate> --ids '<json qid→decision_id>' <outcome inputs…>
#   gates: verifier_qa verifier_pr pbt review_depth triage strategy a2 kb_dedupe
#
# ── stdout / exit ───────────────────────────────────────────────────────────
#   decision=<token>        (off | shadow | fallback | the gate's enforce tokens)
#   ids=<json>              ({} when no ask ran)
#   pbt --index adds `function=<name>`; pbt --count prints only the integer;
#   outcome prints `outcome=<json qid→value>`.
#   Exit 0 always. `--mode off` → decision=off with zero subprocesses (handled
#   here, before python3 is even looked up). python3 or decisions-state.py missing →
#   decision=off, exit 0 (the gate takes today's path).
#
# Plugin-root idiom at call sites (one trivial command per line):
#   bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" pbt --mode "$DECISIONS_MODE_RESOLVED" …

set -uo pipefail

# `--mode off` (or --mode=off) → nothing runs, not even python3.
_prev=""
for _arg in "$@"; do
  if [ "$_prev" = "--mode" ] && [ "$_arg" = "off" ] || [ "$_arg" = "--mode=off" ]; then
    echo "decision=off"
    echo "ids={}"
    exit 0
  fi
  _prev="$_arg"
done

# Locate the implementation without external commands (dirname is not a
# builtin — this must work even when PATH is empty).
_DECISIONS_SELF="${BASH_SOURCE[0]}"
_DECISIONS_DIR="${_DECISIONS_SELF%/*}"
[ "$_DECISIONS_DIR" = "$_DECISIONS_SELF" ] && _DECISIONS_DIR="."
DECISIONS_STATE_PY="$_DECISIONS_DIR/decisions-state.py"

if ! command -v python3 >/dev/null 2>&1 || [ ! -f "$DECISIONS_STATE_PY" ]; then
  echo "decision=off"
  echo "ids={}"
  exit 0
fi

exec python3 "$DECISIONS_STATE_PY" "$@"
