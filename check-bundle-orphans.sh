#!/bin/bash
# check-bundle-orphans.sh — Detect manifest items not assigned to any non-prime bundle.
#
# Reads portable.manifest and all bundles/*.json, reports items that only exist
# in the prime (include_all) bundle but no curated bundle. These are "orphans"
# that customers installing specific bundles will never get.
#
# Usage:
#   ./check-bundle-orphans.sh              # Report orphans
#   ./check-bundle-orphans.sh --strict     # Exit 1 if orphans found (for CI)
#
# Called by: CI validation, compiler.sh (optional)

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MANIFEST="$SCRIPT_DIR/portable.manifest"
BUNDLES_DIR="$SCRIPT_DIR/bundles"
HOOK_DEFS="$SCRIPT_DIR/hook-defs.json"
STRICT=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        --strict) STRICT=1; shift ;;
        *) echo "Unknown option: $1" >&2; exit 1 ;;
    esac
done

if ! command -v jq &>/dev/null; then
    echo "ERROR: jq is required" >&2
    exit 1
fi

# ── Collect all manifest items ───────────────────────────────────────────────

MANIFEST_AGENTS=()
MANIFEST_SKILLS=()
MANIFEST_HOOKS=()

while IFS= read -r line; do
    [[ "$line" =~ ^#.*$ || -z "$line" ]] && continue
    type="${line%% *}"
    path="${line#* }"
    case "$type" in
        agent) MANIFEST_AGENTS+=("$path") ;;
        skill|skill-dir) MANIFEST_SKILLS+=("$path") ;;
        hook) MANIFEST_HOOKS+=("$path") ;;
    esac
done < "$MANIFEST"

# ── Collect all items referenced in non-prime bundles ────────────────────────

BUNDLED_AGENTS=()
BUNDLED_SKILLS=()
BUNDLED_HOOKS=()

for bundle_file in "$BUNDLES_DIR"/*.json; do
    [ -f "$bundle_file" ] || continue
    INCLUDE_ALL=$(jq -r '.include_all // false' "$bundle_file")
    [ "$INCLUDE_ALL" = "true" ] && continue  # Skip prime

    # Agents
    while IFS= read -r a; do
        [ -n "$a" ] && BUNDLED_AGENTS+=("$a")
    done < <(jq -r '.agents[]' "$bundle_file" 2>/dev/null || true)

    # Skills
    while IFS= read -r s; do
        [ -n "$s" ] && BUNDLED_SKILLS+=("$s")
    done < <(jq -r '.skills[]' "$bundle_file" 2>/dev/null || true)

    # Hooks
    while IFS= read -r h; do
        [ -n "$h" ] && BUNDLED_HOOKS+=("$h")
    done < <(jq -r '.hooks[]' "$bundle_file" 2>/dev/null || true)
done

# ── Helper: check if item is in array ────────────────────────────────────────

in_array() {
    local needle="$1"
    shift
    for item in "$@"; do
        [ "$item" = "$needle" ] && return 0
    done
    return 1
}

# ── Find orphans ─────────────────────────────────────────────────────────────

ORPHAN_AGENTS=()
ORPHAN_SKILLS=()
ORPHAN_HOOKS=()

for agent in "${MANIFEST_AGENTS[@]}"; do
    if ! in_array "$agent" "${BUNDLED_AGENTS[@]:-}"; then
        ORPHAN_AGENTS+=("$agent")
    fi
done

for skill in "${MANIFEST_SKILLS[@]}"; do
    if ! in_array "$skill" "${BUNDLED_SKILLS[@]:-}"; then
        ORPHAN_SKILLS+=("$skill")
    fi
done

# For hooks, we need to map manifest hook paths (hooks/foo.sh) to logical names
# and check against bundle hook names
for hook_path in "${MANIFEST_HOOKS[@]}"; do
    script_file="$(basename "$hook_path")"
    # Find the logical name for this script in hook-defs.json
    logical=$(jq -r --arg s "$script_file" 'to_entries[] | select(.value.script == $s) | .key' "$HOOK_DEFS" 2>/dev/null | head -1)
    [ -z "$logical" ] && continue

    if ! in_array "$logical" "${BUNDLED_HOOKS[@]:-}"; then
        ORPHAN_HOOKS+=("$hook_path ($logical)")
    fi
done

# ── Report ───────────────────────────────────────────────────────────────────

TOTAL_ORPHANS=$(( ${#ORPHAN_AGENTS[@]} + ${#ORPHAN_SKILLS[@]} + ${#ORPHAN_HOOKS[@]} ))

if [ "$TOTAL_ORPHANS" -eq 0 ]; then
    echo "No orphans — every manifest item is in at least one curated bundle."
    exit 0
fi

echo "Bundle Orphan Report"
echo "===================="
echo ""
echo "These manifest items only exist in prime (include_all) but no curated bundle."
echo "Customers installing specific bundles will never get them."
echo ""

if [ "${#ORPHAN_AGENTS[@]}" -gt 0 ]; then
    echo "Orphan agents (${#ORPHAN_AGENTS[@]}):"
    for a in "${ORPHAN_AGENTS[@]}"; do
        echo "  - $a"
    done
    echo ""
fi

if [ "${#ORPHAN_SKILLS[@]}" -gt 0 ]; then
    echo "Orphan skills (${#ORPHAN_SKILLS[@]}):"
    for s in "${ORPHAN_SKILLS[@]}"; do
        echo "  - $s"
    done
    echo ""
fi

if [ "${#ORPHAN_HOOKS[@]}" -gt 0 ]; then
    echo "Orphan hooks (${#ORPHAN_HOOKS[@]}):"
    for h in "${ORPHAN_HOOKS[@]}"; do
        echo "  - $h"
    done
    echo ""
fi

echo "Total: $TOTAL_ORPHANS orphaned items"
echo ""
echo "Fix: Add these items to the appropriate bundle(s) in bundles/*.json"

if [ "$STRICT" -eq 1 ]; then
    exit 1
fi
