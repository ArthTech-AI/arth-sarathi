#!/bin/bash
# decisions-route-outcome.sh — PreToolUse (Skill) hook: labels the triage router's
# last Arth Decisions route decision with the skill that actually started.
#
# The triage router (hooks/triage-router.sh) asks Arth Decisions "which toolkit route does
# this message want?" and remembers the row's decision id in
# .claude/.decisions-pending-outcomes.jsonl (gate "route"). Nothing knew whether that
# route was right. This hook closes the loop: when Claude invokes a skill via
# the Skill tool, the started skill is mapped back to a route option
# (hooks/lib/decisions-routing.py SKILL_TO_ROUTE) and written as the row's
# `outcome` with `outcome_source: skill-start`, so `decisions.sh stats route` reports
# precision instead of only agreement with the keyword ladder.
#
# Deterministic — no judgment, no Arth Decisions call (CLAUDE.md "Decisions Go Through
# Arth Decisions": deterministic checks stay code). Fail-open: any missing piece exits 0
# silently; never blocks the tool call; never prints to the transcript.
#
# Inputs: CLAUDE_TOOL_INPUT (JSON, `skill` key) or the PreToolUse stdin
#         envelope (`tool_input.skill`); CLAUDE_PROJECT_DIR.

set -euo pipefail

PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(pwd)}"
PENDING="$PROJECT_DIR/.claude/.decisions-pending-outcomes.jsonl"
for _dec_n in .decisions-pending-outcomes.jsonl .jev-pending-outcomes.jsonl; do   # legacy alias: the ledger's two names
    [ "$_dec_n" = "${PENDING##*/}" ] || PENDING_OTHER="$PROJECT_DIR/.claude/$_dec_n"
done

# Cheapest exit first: nothing pending in either ledger → nothing to label.
[ -f "$PENDING" ] || [ -f "$PENDING_OTHER" ] || exit 0
grep -qs '"gate": *"route"' "$PENDING" "$PENDING_OTHER" || exit 0
command -v python3 >/dev/null 2>&1 || exit 0

# Which skill is starting? Env form first (what the other hooks read), then
# the stdin envelope. Never read more than one small JSON.
TOOL_INPUT="${CLAUDE_TOOL_INPUT:-}"
if [ -z "$TOOL_INPUT" ] && [ ! -t 0 ]; then
    TOOL_INPUT="$(head -c 65536 2>/dev/null || true)"
fi
[ -n "$TOOL_INPUT" ] || exit 0
SKILL_NAME="$(printf '%s' "$TOOL_INPUT" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    raise SystemExit(0)
if isinstance(d, dict) and isinstance(d.get("tool_input"), dict):
    d = d["tool_input"]
if not isinstance(d, dict):
    raise SystemExit(0)
for k in ("skill", "name", "skill_name"):
    v = d.get(k)
    if isinstance(v, str) and v.strip():
        print(v.strip()); break
' 2>/dev/null || true)"
[ -n "$SKILL_NAME" ] || exit 0

# Resolve the helper and the wrapper the same way triage-router.sh does:
# follow this hook's symlink back to the toolkit checkout, then the plugin
# root, then the default toolkit path.
_hook_self="${BASH_SOURCE[0]}"
while [ -L "$_hook_self" ]; do
    _hook_link="$(readlink "$_hook_self" 2>/dev/null || true)"
    [ -n "$_hook_link" ] || break
    case "$_hook_link" in
        /*) _hook_self="$_hook_link" ;;
        *)  _hook_self="$(dirname "$_hook_self")/$_hook_link" ;;
    esac
done
_HOOK_DIR="$(cd "$(dirname "$_hook_self")" 2>/dev/null && pwd || echo "/nonexistent")"
DECISIONS_HELPER=""
for _d in "$_HOOK_DIR" "${CLAUDE_PLUGIN_ROOT:-/nonexistent}/hooks" "${HOME:-/nonexistent}/.claude-agents/hooks"; do
    if [ -f "$_d/lib/decisions-routing.py" ]; then DECISIONS_HELPER="$_d/lib/decisions-routing.py"; break; fi
done
DECISIONS_SH=""
for _c in "$PROJECT_DIR/.claude/skills/_lib/decisions.sh" \
          "${CLAUDE_PLUGIN_ROOT:-/nonexistent}/skills/_lib/decisions.sh" \
          "$_HOOK_DIR/../skills/_lib/decisions.sh" \
          "${HOME:-/nonexistent}/.claude-agents/skills/_lib/decisions.sh"; do
    if [ -f "$_c" ]; then DECISIONS_SH="$_c"; break; fi
done
[ -n "$DECISIONS_HELPER" ] && [ -n "$DECISIONS_SH" ] || exit 0

# The helper takes the newest pending route row, maps the skill to its route
# and back-fills the log row. Bounded by the helper's own 3 s subprocess
# timeout (no `timeout` binary on macOS); exit 0 whatever happens.
_dec_legacy_env=(JEV_CONTEXT=hook)                                             # legacy alias
CLAUDE_PROJECT_DIR="$PROJECT_DIR" ARTH_DECISIONS_CONTEXT=hook \
    env "${_dec_legacy_env[@]}" python3 "$DECISIONS_HELPER" --outcome-for-skill "$SKILL_NAME" --decisions-sh "$DECISIONS_SH" >/dev/null 2>&1 || true
exit 0
