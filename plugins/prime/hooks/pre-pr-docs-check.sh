#!/usr/bin/env bash
# Docs coverage check for new skills/agents/hooks.
#
# Default mode (advisory): runs from /pr, exits 0 always, prints warning if gaps.
# Strict mode (--strict):  runs from CI, exits 1 if gaps found. Used by docs-gap job.
#
# Detects new files added in this branch vs main and verifies they appear in
# README.md and GETTING-STARTED.md (skills only).

set -euo pipefail

STRICT=0
if [ "${1:-}" = "--strict" ]; then
    STRICT=1
fi

PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(pwd)}"

# Resolve base ref. CI sets BASE_REF; fall back to origin/main, then main.
BASE_REF="${BASE_REF:-}"
if [ -z "$BASE_REF" ]; then
    if git -C "$PROJECT_DIR" rev-parse --verify origin/main >/dev/null 2>&1; then
        BASE_REF="origin/main"
    else
        BASE_REF="main"
    fi
fi

# In advisory mode, skip if we're already on main (no diff to check).
BRANCH=$(git -C "$PROJECT_DIR" branch --show-current 2>/dev/null || echo "")
if [ "$STRICT" -eq 0 ] && [ "$BRANCH" = "main" ]; then
    exit 0
fi

# Find new skill/agent/hook files added since BASE_REF
NEW_ITEMS=$(git -C "$PROJECT_DIR" diff "$BASE_REF"...HEAD --name-only --diff-filter=A 2>/dev/null \
    | grep -E "^skills/.*/SKILL\.md$|^agents/.*\.md$|^hooks/.*\.sh$" || true)

# Items registered in internal.manifest are intentionally not customer-facing —
# they get internal docs (release notes + architecture guide) instead of
# README.md / GETTING-STARTED.md entries. Build an allowlist of those names so
# the loop below can skip them.
INTERNAL_MANIFEST="$PROJECT_DIR/internal.manifest"
internal_skip() {
    local name="$1"
    [ -f "$INTERNAL_MANIFEST" ] || return 1
    # Match "skill-dir skills/<name>" or "agent agents/<name>.md" entries,
    # ignoring comments and blank lines.
    grep -E "^[[:space:]]*(skill-dir[[:space:]]+skills/${name}([[:space:]]|$|/)|agent[[:space:]]+agents/${name}\.md([[:space:]]|$)|hook[[:space:]]+hooks/${name}\.sh([[:space:]]|$))" \
        "$INTERNAL_MANIFEST" >/dev/null 2>&1
}

# Check each new item for doc coverage. Skipped (loop body never runs) when no
# new items, but the customer-docs section coverage further down still runs —
# it's homepage-level drift, not per-item, and must fire on every PR.
GAPS=""
for item in ${NEW_ITEMS:-}; do
    case "$item" in
        skills/*/SKILL.md)
            name=$(echo "$item" | sed 's|skills/||;s|/SKILL.md||')
            ;;
        agents/*.md)
            name=$(basename "$item" .md)
            ;;
        hooks/*.sh)
            name=$(basename "$item" .sh)
            ;;
        *)
            continue
            ;;
    esac

    # Skip items registered as internal — they're documented in internal/
    # release-notes/ and docs/guides/, not in customer-facing READMEs.
    if internal_skip "$name"; then
        continue
    fi

    # Skip skills with `user-invocable: false` in frontmatter — they're
    # infrastructure (e.g., knowledge-graph, _lib) that other skills call,
    # not slash commands users invoke. Documenting them in customer-facing
    # READMEs would just confuse users.
    if [[ "$item" == skills/*/SKILL.md ]]; then
        if head -10 "$PROJECT_DIR/$item" 2>/dev/null | grep -qE "^user-invocable:[[:space:]]*false[[:space:]]*$"; then
            continue
        fi
    fi

    # README.md — required for all new items
    if ! grep -q "$name" "$PROJECT_DIR/README.md" 2>/dev/null; then
        GAPS="${GAPS}  ${name}: not in README.md\n"
    fi

    # GETTING-STARTED.md — required for skills only
    if [[ "$item" == skills/* ]]; then
        if ! grep -q "$name" "$PROJECT_DIR/GETTING-STARTED.md" 2>/dev/null; then
            GAPS="${GAPS}  ${name}: not in GETTING-STARTED.md\n"
        fi
    fi

    # ─── Per-skill customer doc page (Phase 3 bar) ───────────────────────────
    # Every NEW user-invocable skill must ship a full customer page at
    # customer-docs/docs/skills/<name>.md (pro.manifest skills: customer-docs-pro/
    # docs/skills/<name>.md, the pro edition's docs) with all required sections, AND be
    # discoverable from a task surface (Phase 4 bar) unless the page declares
    # `discoverability: standalone`. Existing skills are grandfathered by
    # construction — this loop only sees files ADDED in this branch.
    if [[ "$item" == skills/*/SKILL.md ]]; then
        PAGE_TREE="customer-docs"
        if grep -qE "^skill-dir[[:space:]]+skills/${name}([[:space:]]|$)" "$PROJECT_DIR/pro.manifest" 2>/dev/null; then
            PAGE_TREE="customer-docs-pro"
        fi
        PAGE="$PROJECT_DIR/${PAGE_TREE}/docs/skills/${name}.md"
        SECTIONS_FILE="$PROJECT_DIR/customer-docs/skills-page-required-sections.txt"

        if [ ! -f "$PAGE" ]; then
            GAPS="${GAPS}  ${name}: no customer doc page (${PAGE_TREE}/docs/skills/${name}.md). Run /docs write ${name}.\n"
        else
            # Required sections present?
            if [ -f "$SECTIONS_FILE" ]; then
                while IFS= read -r heading; do
                    [ -z "$heading" ] && continue
                    [[ "$heading" =~ ^# ]] && continue
                    if ! grep -E "^##[[:space:]]+.*${heading}" "$PAGE" >/dev/null 2>&1; then
                        GAPS="${GAPS}  ${name}: page missing required section '## ${heading}'\n"
                    fi
                done < "$SECTIONS_FILE"
            fi

            # Task-surface discoverability (Phase 4): routing table / workflow
            # recipe / workflow-comparison / a guide must mention the skill —
            # unless the page opts out explicitly.
            if ! head -15 "$PAGE" | grep -qE "^discoverability:[[:space:]]*standalone"; then
                if ! grep -q "/${name}" "$PROJECT_DIR/customer-docs/docs/workflow-comparison.md" 2>/dev/null \
                   && ! grep -q "/${name}" "$PROJECT_DIR/generate-docs.sh" 2>/dev/null \
                   && ! grep -rq "/${name}" "$PROJECT_DIR/customer-docs/docs/guides" 2>/dev/null; then
                    GAPS="${GAPS}  ${name}: not referenced from any task surface (README routing/workflows template, workflow-comparison.md, or a guide). Add it where users would look for the GOAL it serves — or add 'discoverability: standalone' to the page frontmatter with rationale.\n"
                fi
            fi
        fi
    fi
done

if [ -n "$GAPS" ]; then
    if [ "$STRICT" -eq 1 ]; then
        echo "::error::Docs gap detected for new items in this PR:"
        echo -e "$GAPS"
        echo "::error::Run /docs write to generate missing entries, then commit."
        exit 1
    else
        echo "Docs gap detected for new items in this PR:"
        echo -e "$GAPS"
        echo "Run /docs write to generate missing entries, or proceed anyway."
    fi
fi

# ─── Customer-docs section coverage ─────────────────────────────────────────
# customer-docs/README.md is the gh-pages homepage for both marketplace repos
# (canary and stable). It's regenerated by generate-docs.sh. The required-sections
# allowlist guards against the kind of drift that let the Observability section
# silently disappear from the homepage even though docs/getting-started.md had
# the full setup. We grep the *generated output*, so this catches gaps even
# when the generator template is the thing that's wrong.
ALLOWLIST="$PROJECT_DIR/customer-docs/required-sections.txt"
README="$PROJECT_DIR/customer-docs/README.md"
SECTION_GAPS=""

if [ -f "$ALLOWLIST" ] && [ -f "$README" ]; then
    while IFS= read -r heading; do
        # Skip blanks and comments
        [ -z "$heading" ] && continue
        [[ "$heading" =~ ^# ]] && continue
        # Match "## <heading>" or "### <heading>" anywhere in the README
        if ! grep -E "^#{2,3}[[:space:]]+.*${heading}" "$README" >/dev/null 2>&1; then
            SECTION_GAPS="${SECTION_GAPS}  customer-docs/README.md: missing section '${heading}'\n"
        fi
    done < "$ALLOWLIST"
fi

if [ -n "$SECTION_GAPS" ]; then
    if [ "$STRICT" -eq 1 ]; then
        echo "::error::Customer-docs section gap — required headings missing:"
        echo -e "$SECTION_GAPS"
        echo "::error::Allowlist is at customer-docs/required-sections.txt. Either add the section to the source (generate-docs.sh README template) and re-run generate-docs.sh, or remove the heading from the allowlist with rationale."
        exit 1
    else
        echo "Customer-docs section gap — required headings missing:"
        echo -e "$SECTION_GAPS"
        echo "Edit generate-docs.sh README template + site/template.html, or update customer-docs/required-sections.txt."
    fi
fi

exit 0
