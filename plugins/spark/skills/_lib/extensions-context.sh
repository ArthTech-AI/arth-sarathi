#!/bin/bash
# extensions-context.sh — Shared helper for the extensions framework.
#
# Sourced by skills that need to inject opted-in pack rules into spawned
# agent prompts. Emits a Markdown context block to stdout when packs are
# enabled; emits nothing (zero overhead) when no packs are configured.
#
# Usage:
#   source "$(dirname "$0")/../_lib/extensions-context.sh"
#   EXT_CTX=$(emit_extensions_context "planning")
#   # Inject $EXT_CTX into the spawned agent's prompt
#
# State read:
#   .claude/extensions/.enabled.json  per-project opt-in state
#   extensions/{pack_id}/{name}.md     full rule files (installed via compiler)
#   extensions/{pack_id}/{name}.opt-in.md  pack metadata + applies_to.skills filter
#
# Filter logic:
#   - Reads enabled[].pack_id list
#   - For each, reads opt-in.md applies_to.skills array
#   - Includes only packs whose applies_to.skills contains the calling skill name
#   - If a pack has no applies_to.skills declared, treats as applying to all skills
#
# Conflict resolution (LD-3 — most-restrictive wins):
#   - Future enhancement; current emit doesn't enforce. Loader resolves at
#     session-bootstrap and surfaces conflict-log.md.
#
# Zero-overhead guarantee:
#   First check is `[ -f $enabled_file ]` — no jq, no parse, no work when absent.
#
# This is sourced, not executed. If invoked directly, runs a test self-call.

emit_extensions_context() {
    local skill_name="${1:?usage: emit_extensions_context <skill_name>}"
    local project_dir="${CLAUDE_PROJECT_DIR:-$(pwd)}"
    local enabled_file="$project_dir/.claude/extensions/.enabled.json"

    # Zero-overhead short-circuit — single file-stat, no parse
    [ -f "$enabled_file" ] || return 0
    [ -s "$enabled_file" ] || return 0

    # Need jq for parsing — graceful degradation if missing
    command -v jq >/dev/null 2>&1 || return 0

    local pack_ids
    pack_ids=$(jq -r '.enabled[]? | select(.enabled != false and .disabled_at == null) | .pack_id' "$enabled_file" 2>/dev/null) || return 0
    [ -z "$pack_ids" ] && return 0

    # Resolve extension root — try multiple plausible locations
    local ext_root=""
    for candidate in \
        "$project_dir/extensions" \
        "${CLAUDE_PLUGIN_ROOT:-}/extensions" \
        "$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." 2>/dev/null && pwd)/extensions" \
        "$project_dir/.claude/extensions-installed" \
        "$project_dir/.agents/skills/_lib/extensions"; do
        [ -z "$candidate" ] && continue
        if [ -d "$candidate" ]; then
            ext_root="$candidate"
            break
        fi
    done
    [ -z "$ext_root" ] && return 0

    # Collect applicable packs (filter by applies_to.skills)
    local applicable=()
    while IFS= read -r pack_id; do
        [ -z "$pack_id" ] && continue
        local pack_name="${pack_id##*/}"
        local pack_dir="$ext_root/$pack_id"
        local opt_in_file="$pack_dir/${pack_name}.opt-in.md"
        local rules_file="$pack_dir/${pack_name}.md"

        [ -f "$rules_file" ] || continue

        # Parse applies_to.skills from YAML frontmatter without yq dependency
        # Extract the array under the `applies_to:` key, `skills:` subkey.
        local applies_skills
        applies_skills=$(awk '
            /^---$/{c++; if (c==2) exit; next}
            c==1 && /^applies_to:/ {in_at=1; next}
            c==1 && in_at && /^[a-z_-]+:/ {in_at=0}
            c==1 && in_at && /^  skills:/ {in_sk=1; next}
            c==1 && in_at && in_sk && /^  [a-z_-]+:/ {in_sk=0}
            c==1 && in_at && in_sk && /^    *- / {gsub(/^[[:space:]]*-[[:space:]]*/, ""); print}
        ' "$opt_in_file" 2>/dev/null) || true

        # If no applies_to.skills declared, conservatively apply to all skills
        if [ -n "$applies_skills" ]; then
            if echo "$applies_skills" | grep -qFx "$skill_name"; then
                applicable+=("$pack_id|$rules_file")
            fi
        else
            applicable+=("$pack_id|$rules_file")
        fi
    done <<< "$pack_ids"

    [ ${#applicable[@]} -eq 0 ] && return 0

    # Read waivers (advisory; emitted at the end of the context block)
    local waivers
    waivers=$(jq -r '.waivers[]? | "  - " + .pack_id + "/" + .rule_id + " — " + .reason' "$enabled_file" 2>/dev/null) || true

    # Emit the context block
    echo ""
    echo "## Active Compliance Extensions"
    echo ""
    echo "The following compliance/security/testing packs are enabled for this project."
    echo "Treat each rule as MUST-FOLLOW context. The code-reviewer agent flags"
    echo "violations as BLOCKING findings in PR review. Disclaimer: generated"
    echo "evidence is an internal artifact, not a substitute for human audit attestation."
    echo ""

    for entry in "${applicable[@]}"; do
        local pack_id="${entry%%|*}"
        local rules_file="${entry##*|}"

        echo "### Pack: $pack_id"
        echo "Full rules: $rules_file"
        # Summary mode: strip frontmatter, emit body capped at ~80 lines
        # (Full rules fetched on-demand by the agent if needed.)
        awk '/^---$/{c++; next} c==2' "$rules_file" 2>/dev/null | head -80
        echo ""
    done

    if [ -n "$waivers" ]; then
        echo "### Active Waivers"
        echo ""
        echo "The following rules have explicit user waivers and should NOT be flagged"
        echo "as blocking. Include them in the evidence report with status=waived."
        echo ""
        echo "$waivers"
        echo ""
    fi
}

# emit_extensions_rules_json <skill_name>
#
# Sibling of emit_extensions_context for the Arth Decisions `ext_rules` gate
# (skills/_lib/decisions-guard.md §11, decisions-state.sh ext_rules --rules <json>):
# emits a JSON array of {pack_id, rule_id, title, rule_text, remediation,
# applies_to_globs} parsed from the SAME pack markdown the markdown emitter
# reads (`## Rule <ID>: <title>` sections; `**Rule**:` paragraph → rule_text;
# `**Verification**:` block → remediation; an optional `**Applies to**:` line of
# comma-separated globs → applies_to_globs, else []). Same zero-overhead guard
# and applies_to.skills filter. Waived rules (`.enabled.json` waivers[]) are
# EXCLUDED before emission (US-19: a waived rule never reaches Arth Decisions). Emits
# nothing when no packs are configured, `[]` when packs are enabled but no
# applicable rule exists. The markdown emitter above is untouched.
emit_extensions_rules_json() {
    local skill_name="${1:?usage: emit_extensions_rules_json <skill_name>}"
    local project_dir="${CLAUDE_PROJECT_DIR:-$(pwd)}"
    local enabled_file="$project_dir/.claude/extensions/.enabled.json"

    [ -f "$enabled_file" ] || return 0
    [ -s "$enabled_file" ] || return 0
    command -v jq >/dev/null 2>&1 || return 0

    local pack_ids
    pack_ids=$(jq -r '.enabled[]? | select(.enabled != false and .disabled_at == null) | .pack_id' "$enabled_file" 2>/dev/null) || return 0
    if [ -z "$pack_ids" ]; then
        echo "[]"
        return 0
    fi

    local ext_root=""
    for candidate in \
        "$project_dir/extensions" \
        "${CLAUDE_PLUGIN_ROOT:-}/extensions" \
        "$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." 2>/dev/null && pwd)/extensions" \
        "$project_dir/.claude/extensions-installed" \
        "$project_dir/.agents/skills/_lib/extensions"; do
        [ -z "$candidate" ] && continue
        if [ -d "$candidate" ]; then
            ext_root="$candidate"
            break
        fi
    done
    if [ -z "$ext_root" ]; then
        echo "[]"
        return 0
    fi

    # waived "<pack_id>/<rule_id>" keys, one per line
    local waived
    waived=$(jq -r '.waivers[]? | (.pack_id + "/" + .rule_id)' "$enabled_file" 2>/dev/null) || true

    local out_file
    out_file=$(mktemp) || return 0
    : > "$out_file"

    while IFS= read -r pack_id; do
        [ -z "$pack_id" ] && continue
        local pack_name="${pack_id##*/}"
        local pack_dir="$ext_root/$pack_id"
        local opt_in_file="$pack_dir/${pack_name}.opt-in.md"
        local rules_file="$pack_dir/${pack_name}.md"
        [ -f "$rules_file" ] || continue

        local applies_skills
        applies_skills=$(awk '
            /^---$/{c++; if (c==2) exit; next}
            c==1 && /^applies_to:/ {in_at=1; next}
            c==1 && in_at && /^[a-z_-]+:/ {in_at=0}
            c==1 && in_at && /^  skills:/ {in_sk=1; next}
            c==1 && in_at && in_sk && /^  [a-z_-]+:/ {in_sk=0}
            c==1 && in_at && in_sk && /^    *- / {gsub(/^[[:space:]]*-[[:space:]]*/, ""); print}
        ' "$opt_in_file" 2>/dev/null) || true
        if [ -n "$applies_skills" ]; then
            echo "$applies_skills" | grep -qFx "$skill_name" || continue
        fi

        # One record per `## Rule <ID>: <title>` section. Fields are joined with
        # \x1f (unit separator), records end with \x1e; newlines inside a field
        # become \x1d so jq can restore them. Body = frontmatter stripped.
        awk -v pack="$pack_id" '
            BEGIN { RS = "\n"; FS = "" }
            /^---$/ && fm < 2 { fm++; next }
            fm < 2 { next }
            /^## Rule / {
                flush()
                line = $0
                sub(/^## Rule[[:space:]]+/, "", line)
                id = line; sub(/[[:space:]]*:.*$/, "", id)
                title = line; if (index(line, ":") > 0) { title = substr(line, index(line, ":") + 1) } else { title = "" }
                gsub(/^[[:space:]]+|[[:space:]]+$/, "", title)
                inrule = 1; section = ""; text = ""; rem = ""; globs = ""
                next
            }
            inrule && /^## / { flush(); next }
            inrule && /^---[[:space:]]*$/ { flush(); next }
            inrule && /^\*\*Rule\*\*:?/ { section = "rule"; t = $0; sub(/^\*\*Rule\*\*:?[[:space:]]*/, "", t); text = t; next }
            inrule && /^\*\*(Verification|Remediation)\*\*:?/ { section = "rem"; t = $0; sub(/^\*\*(Verification|Remediation)\*\*:?[[:space:]]*/, "", t); rem = t; next }
            inrule && /^\*\*Applies to\*\*:?/ { t = $0; sub(/^\*\*Applies to\*\*:?[[:space:]]*/, "", t); globs = t; section = ""; next }
            inrule && /^\*\*[A-Za-z ]+\*\*:?/ { section = ""; next }
            inrule && section == "rule" { text = text "\035" $0; next }
            inrule && section == "rem" { rem = rem "\035" $0; next }
            function flush() {
                if (!inrule) return
                printf "%s\037%s\037%s\037%s\037%s\037%s\036", pack, id, title, text, rem, globs
                inrule = 0
            }
            END { flush() }
        ' "$rules_file" >> "$out_file" 2>/dev/null || true
    done <<< "$pack_ids"

    # Build the array with jq (proper JSON escaping); drop waived rules.
    jq -Rs --arg waived "$waived" '
        ($waived | split("\n") | map(select(length > 0))) as $w
        | split("\u001e") | map(select(length > 0))
        | map(split("\u001f"))
        | map({
            pack_id: .[0], rule_id: .[1], title: .[2],
            rule_text: (.[3] | gsub("\u001d"; "\n") | gsub("^\\s+|\\s+$"; "")),
            remediation: (.[4] | gsub("\u001d"; "\n") | gsub("^\\s+|\\s+$"; "")),
            applies_to_globs: (.[5] | split(",") | map(gsub("^\\s+|\\s+$|`"; "")) | map(select(length > 0)))
          })
        | map(select(((.pack_id + "/" + .rule_id) as $k | $w | index($k)) == null))
    ' "$out_file" 2>/dev/null || echo "[]"
    rm -f "$out_file"
}

# Direct invocation for testing: `bash extensions-context.sh <skill_name>`
# or `bash extensions-context.sh --rules-json <skill_name>` for the JSON emitter.
if [ "${BASH_SOURCE[0]:-}" = "${0}" ]; then
    if [ "${1:-}" = "--rules-json" ]; then
        emit_extensions_rules_json "${2:-test}"
    else
        emit_extensions_context "${1:-test}"
    fi
fi
