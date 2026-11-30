#!/usr/bin/env bash
# workflow-prefs.sh — dynamic-workflow opt-in preference + capability checks.
#
# Shared helper for the workflow-guard gate (skills/_lib/workflow-guard.md).
# Reads/writes the project preference, exposes scale + capability signals, and
# can flip the on-disk "disabled" flag when the user explicitly opts in.
#
# Preference lives in .claude/settings.json under "workflow-preferences":
#   { "workflow-preferences": { "default_workflow": "auto", "set_at": "..." } }
#   default_workflow ∈ { auto | on | off }   (default: auto)
#
# Usage:
#   bash .claude/skills/_lib/workflow-prefs.sh get-default
#     → prints "auto" | "on" | "off"  (project pref; "auto" if unset/missing)
#
#   bash .claude/skills/_lib/workflow-prefs.sh set-default <auto|on|off>
#     → writes default_workflow + set_at; prints the value written
#       (used by the "Always for this project" answer in the opt-in prompt)
#
#   bash .claude/skills/_lib/workflow-prefs.sh filecount
#     → prints tracked-file count (git ls-files), the scale signal for the
#       fan-out heuristic (e.g. tech-debt: workflow ON when >= 500). "0" on failure.
#
#   bash .claude/skills/_lib/workflow-prefs.sh version-ok
#     → prints "yes" | "no" — is `claude --version` >= MIN_CC (2.1.154)?
#       Fails OPEN to "yes" when the version can't be read (try/catch is the net).
#
#   bash .claude/skills/_lib/workflow-prefs.sh disabled-how
#     → prints how workflows are turned off, one of:
#         none                          — not disabled on disk
#         env                           — CLAUDE_CODE_DISABLE_WORKFLOWS=1 (can't auto-fix)
#         settings:<path>               — "disableWorkflows": true in that settings.json
#       NOTE: plan-level gating (Pro-not-opted-in / Enterprise-off) is invisible
#       on disk — the calling skill must still wrap the Workflow call in try/catch.
#
#   bash .claude/skills/_lib/workflow-prefs.sh enable-in <path>
#     → removes the "disableWorkflows" key from that settings.json (used ONLY
#       after the user explicitly says "go ahead"). Prints "ok" | "failed".
#
# MIN_CC: minimum Claude Code version that supports the Workflow tool (per docs).
#
# Concurrency: NOT thread-safe (advisory, like usage-counter.sh). A lost write
# under concurrent skill runs just re-asks the preference once. flock(1) on the
# settings file if hardening is ever needed.
#
# Failure modes (all fail OPEN — never block the caller):
# - jq missing:        get-default → "auto", set-default → "auto", enable-in → "failed"
# - settings missing:  get-default → "auto", disabled-how → "none"
# - claude not on PATH: version-ok → "yes" (don't block; Workflow try/catch catches real failures)
# - git absent:        filecount → "0" (heuristic falls back to per-skill default)

set -euo pipefail

MIN_CC="2.1.154"
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(pwd)}"
PROJECT_SETTINGS="$PROJECT_DIR/.claude/settings.json"
USER_SETTINGS="$HOME/.claude/settings.json"

cmd="${1:-}"

if [ -z "$cmd" ]; then
    echo "usage: $0 <get-default|set-default|filecount|version-ok|disabled-how|enable-in> [arg]" >&2
    exit 1
fi

# Compare two dotted versions; echoes the lower one (sort -V semantics).
_lowest_version() { printf '%s\n%s\n' "$1" "$2" | sort -V | head -1; }

# True if "disableWorkflows": true in the given JSON file.
_is_disabled_in() {
    local f="$1"
    [ -f "$f" ] || return 1
    command -v jq >/dev/null 2>&1 || return 1
    [ "$(jq -r '.disableWorkflows // false' "$f" 2>/dev/null)" = "true" ]
}

case "$cmd" in
    get-default)
        if [ -f "$PROJECT_SETTINGS" ] && command -v jq >/dev/null 2>&1; then
            jq -r '."workflow-preferences".default_workflow // "auto"' "$PROJECT_SETTINGS" 2>/dev/null \
                || echo "auto"
        else
            echo "auto"
        fi
        ;;

    set-default)
        val="${2:-}"
        case "$val" in
            auto|on|off) ;;
            *) echo "set-default requires <auto|on|off>" >&2; exit 1 ;;
        esac
        if ! command -v jq >/dev/null 2>&1; then
            echo "auto"   # fail open — can't persist without jq
            exit 0
        fi
        mkdir -p "$(dirname "$PROJECT_SETTINGS")"
        [ -f "$PROJECT_SETTINGS" ] || echo '{}' > "$PROJECT_SETTINGS"
        now=$(date -u +"%Y-%m-%dT%H:%M:%SZ")
        tmp="$PROJECT_SETTINGS.tmp"
        if jq --arg v "$val" --arg now "$now" \
            '."workflow-preferences".default_workflow = $v
             | ."workflow-preferences".set_at = $now' \
            "$PROJECT_SETTINGS" > "$tmp" 2>/dev/null && mv "$tmp" "$PROJECT_SETTINGS"; then
            echo "$val"
        else
            rm -f "$tmp" 2>/dev/null || true
            echo "auto"   # fail open — couldn't persist
        fi
        ;;

    filecount)
        if command -v git >/dev/null 2>&1; then
            ( cd "$PROJECT_DIR" 2>/dev/null && git ls-files 2>/dev/null | wc -l | tr -d ' ' ) || echo "0"
        else
            echo "0"
        fi
        ;;

    version-ok)
        ver=$(claude --version 2>/dev/null | awk 'NR==1{print $1}' || true)
        if [ -z "$ver" ]; then
            echo "yes"   # fail open — Workflow try/catch is the real safety net
            exit 0
        fi
        if [ "$(_lowest_version "$MIN_CC" "$ver")" = "$MIN_CC" ]; then
            echo "yes"
        else
            echo "no"
        fi
        ;;

    disabled-how)
        if [ "${CLAUDE_CODE_DISABLE_WORKFLOWS:-}" = "1" ]; then
            echo "env"
        elif _is_disabled_in "$PROJECT_SETTINGS"; then
            echo "settings:$PROJECT_SETTINGS"
        elif _is_disabled_in "$USER_SETTINGS"; then
            echo "settings:$USER_SETTINGS"
        else
            echo "none"
        fi
        ;;

    enable-in)
        path="${2:-}"
        if [ -z "$path" ] || [ ! -f "$path" ] || ! command -v jq >/dev/null 2>&1; then
            echo "failed"
            exit 0
        fi
        tmp="$path.tmp"
        if jq 'del(.disableWorkflows)' "$path" > "$tmp" 2>/dev/null && mv "$tmp" "$path"; then
            echo "ok"
        else
            rm -f "$tmp" 2>/dev/null || true
            echo "failed"
        fi
        ;;

    *)
        echo "unknown command: $cmd" >&2
        echo "usage: $0 <get-default|set-default|filecount|version-ok|disabled-how|enable-in> [arg]" >&2
        exit 1
        ;;
esac
