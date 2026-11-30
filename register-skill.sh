#!/usr/bin/env bash
# register-skill.sh — One-command registration for a new skill / agent / hook.
#
# Roadmap Horizon 1.2: registering a new item used to mean hand-editing
# portable.manifest + four install.sh functions + the doc generators, with no
# validation — the documented root cause of inventory drift (CLAUDE.md). This
# script does the mechanical edits and then runs the drift validators so you
# know immediately what (if anything) is still missing.
#
# Usage:
#   ./register-skill.sh <name> --category <cat> [--type skill-dir|skill|agent|hook]
#
# Examples:
#   ./register-skill.sh brainstorm --category development
#   ./register-skill.sh my-agent  --category strategy --type agent
#   ./register-skill.sh my-hook.sh --category guardrails --type hook
#
# What it edits automatically:
#   1. portable.manifest         — adds the TYPE PATH entry + bumps the section header count
#   2. install.sh get_category_items() — appends the path to the chosen category
#
# What it CANNOT do for you (prints exact next steps + the docs contract):
#   - get_category_label() / get_category_desc() count + description text
#   - generate-site.sh SKILL_CATEGORIES entry (customer-facing skills)
#   - customer-docs/docs/skills/<name>.md per-skill page (customer-facing skills)
#   It finishes by running the validators so these gaps fail loudly, not silently.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MANIFEST="$SCRIPT_DIR/portable.manifest"
INSTALL="$SCRIPT_DIR/install.sh"

# ---------------------------------------------------------------------------
# Args
# ---------------------------------------------------------------------------
NAME=""
CATEGORY=""
TYPE="skill-dir"

while [ $# -gt 0 ]; do
    case "$1" in
        --category) CATEGORY="$2"; shift 2 ;;
        --type)     TYPE="$2"; shift 2 ;;
        -h|--help)
            grep '^#' "$0" | sed 's/^# \{0,1\}//'
            exit 0
            ;;
        -*) echo "Unknown flag: $1" >&2; exit 2 ;;
        *)  if [ -z "$NAME" ]; then NAME="$1"; else echo "Unexpected arg: $1" >&2; exit 2; fi; shift ;;
    esac
done

[ -n "$NAME" ]     || { echo "ERROR: missing <name>. See --help." >&2; exit 2; }
[ -n "$CATEGORY" ] || { echo "ERROR: missing --category. See --help." >&2; exit 2; }

# ---------------------------------------------------------------------------
# Resolve TYPE → source path + manifest header + valid categories
# ---------------------------------------------------------------------------
case "$TYPE" in
    skill-dir)
        REL="skills/$NAME"
        SRC="$SCRIPT_DIR/$REL/SKILL.md"
        HEADER_PREFIX='# Portable skills ('
        ;;
    skill)
        # single-file skill, e.g. explore.md
        case "$NAME" in *.md) REL="skills/$NAME" ;; *) REL="skills/$NAME.md" ;; esac
        SRC="$SCRIPT_DIR/$REL"
        HEADER_PREFIX='# Portable skills ('
        ;;
    agent)
        case "$NAME" in *.md) REL="agents/$NAME" ;; *) REL="agents/$NAME.md" ;; esac
        SRC="$SCRIPT_DIR/$REL"
        HEADER_PREFIX='# Portable agents ('
        ;;
    hook)
        case "$NAME" in *.sh) REL="hooks/$NAME" ;; *) REL="hooks/$NAME.sh" ;; esac
        SRC="$SCRIPT_DIR/$REL"
        HEADER_PREFIX='# Portable hooks ('
        ;;
    *)
        echo "ERROR: --type must be one of: skill-dir, skill, agent, hook" >&2
        exit 2
        ;;
esac

MANIFEST_LINE="$TYPE $REL"

# ---------------------------------------------------------------------------
# Validate source exists + category is real
# ---------------------------------------------------------------------------
if [ ! -e "$SRC" ]; then
    echo "ERROR: source not found: $SRC" >&2
    echo "       Create the ${TYPE} first, then register it." >&2
    exit 1
fi

if ! grep -qE "^[[:space:]]*$CATEGORY\)" "$INSTALL"; then
    echo "ERROR: '$CATEGORY' is not a category in install.sh get_category_items()." >&2
    echo "       Valid categories:" >&2
    awk '/get_category_items\(\)/{f=1} f&&/^[[:space:]]+[a-z]+\)/{gsub(/[)[:space:]]/,"");print "         - "$0} /^}/{if(f)exit}' "$INSTALL" >&2
    exit 1
fi

# ---------------------------------------------------------------------------
# Idempotency
# ---------------------------------------------------------------------------
ALREADY_MANIFEST=0
ALREADY_CATEGORY=0
grep -qxF "$MANIFEST_LINE" "$MANIFEST" && ALREADY_MANIFEST=1
# Exact token match — pull the category's echo string, split on spaces, and
# compare whole paths, so "skills/pr" doesn't false-match inside "skills/precheck".
_cat_items=$(grep -E "^[[:space:]]*$CATEGORY\)" -A1 "$INSTALL" | grep 'echo "' | head -1 \
    | sed 's/.*echo "//; s/".*//')
if printf '%s\n' $_cat_items | grep -qxF "$REL"; then
    ALREADY_CATEGORY=1
fi

if [ "$ALREADY_MANIFEST" = 1 ] && [ "$ALREADY_CATEGORY" = 1 ]; then
    echo "✓ '$NAME' is already registered in both manifest and install.sh — nothing to do."
    exit 0
fi

# ---------------------------------------------------------------------------
# 1. Manifest: insert entry after the last line of its type + bump header count
# ---------------------------------------------------------------------------
if [ "$ALREADY_MANIFEST" = 0 ]; then
    tmp="$(mktemp)"
    awk -v line="$MANIFEST_LINE" -v typ="$TYPE" -v prefix="$HEADER_PREFIX" '
        # bump the section header count: "# Portable skills (55)" -> (56)
        # literal-prefix match (avoids awk -v escaping the regex backslashes)
        index($0, prefix) == 1 {
            if (match($0, /\([0-9]+\)/)) {
                n = substr($0, RSTART+1, RLENGTH-2) + 1
                $0 = substr($0,1,RSTART-1) "(" n ")" substr($0, RSTART+RLENGTH)
            }
        }
        { lines[NR] = $0; if ($1 == typ) last = NR }
        END {
            for (i = 1; i <= NR; i++) {
                print lines[i]
                if (i == last) print line
            }
        }
    ' "$MANIFEST" > "$tmp"
    # cat>file preserves the original file's mode/inode (mv would not)
    cat "$tmp" > "$MANIFEST"; rm -f "$tmp"
    echo "✓ manifest: added '$MANIFEST_LINE' + bumped section count"
else
    echo "· manifest: already had '$MANIFEST_LINE'"
fi

# ---------------------------------------------------------------------------
# 2. install.sh: append path to the category's echo string
# ---------------------------------------------------------------------------
if [ "$ALREADY_CATEGORY" = 0 ]; then
    tmp="$(mktemp)"
    awk -v cat="$CATEGORY" -v rel="$REL" '
        # match "        core)" exactly within get_category_items
        $0 ~ "^[[:space:]]*" cat "\\)[[:space:]]*$" { incat = 1 }
        incat && /echo "/ {
            # append " <rel>" before the final closing quote
            sub(/"[[:space:]]*$/, " " rel "\"")
            incat = 0
        }
        { print }
    ' "$INSTALL" > "$tmp"
    # cat>file preserves install.sh's executable bit (mv would strip it)
    cat "$tmp" > "$INSTALL"; rm -f "$tmp"
    echo "✓ install.sh: appended '$REL' to category '$CATEGORY'"
else
    echo "· install.sh: category '$CATEGORY' already lists '$REL'"
fi

# ---------------------------------------------------------------------------
# Remaining manual steps (cannot be safely automated)
# ---------------------------------------------------------------------------
echo ""
echo "Next — finish these by hand, then re-run the validators below:"
echo "  1. install.sh get_category_label('$CATEGORY')  — bump the count in the label text"
echo "  2. install.sh get_category_desc('$CATEGORY')   — mention the new item"
echo "  3. install.sh --help                           — update the category summary line"
if [ "$TYPE" = "skill-dir" ] || [ "$TYPE" = "skill" ]; then
    is_internal_b=0
    grep -qiE '^user-invocable:[[:space:]]*false' "$SRC" 2>/dev/null && is_internal_b=1
    if [ "$is_internal_b" = 0 ]; then
        echo "  B. bundles/<bundle>.json                       — add '$REL' to a non-prime bundle's skills[]"
        echo "       (test 21 requires every user-invocable skill in ≥1 non-prime bundle)"
        echo "  C. compliance.json                             — if '$NAME' does NOT use the knowledge graph,"
        echo "       add '$REL' to each protocol's exempt[] (else add the kg-query/kg-write patterns)"
    fi
fi
if [ "$TYPE" = "skill-dir" ] || [ "$TYPE" = "skill" ]; then
    is_internal=0
    grep -qiE '^user-invocable:[[:space:]]*false' "$SRC" 2>/dev/null && is_internal=1
    if [ "$is_internal" = 1 ]; then
        echo "  (skill is user-invocable:false → excluded from customer docs automatically)"
    else
        echo "  4. generate-site.sh SKILL_CATEGORIES           — add '$NAME' (else WARN → defaults to Setup)"
        echo "  5. customer-docs/docs/skills/$NAME.md          — write the per-skill page (/docs write $NAME;"
        echo "     a pro.manifest skill goes in customer-docs-pro/docs/skills/ instead)"
        echo "  6. ./generate-docs.sh && ./generate-site.sh    — regenerate; commit customer-docs/ + site/index.html"
    fi
fi
if [ "$TYPE" = "hook" ]; then
    echo "  4. hook-defs.json + HOOK_DESCRIPTIONS in generate-docs.sh & generate-site.sh"
fi

# ---------------------------------------------------------------------------
# Run the validators so any remaining gap fails loudly
# ---------------------------------------------------------------------------
echo ""
echo "── Validating ──"
"$SCRIPT_DIR/generate-docs.sh" --check >/dev/null 2>&1 \
    && echo "✓ generate-docs.sh --check" \
    || echo "✗ generate-docs.sh --check FAILED — fix before committing"
"$SCRIPT_DIR/generate-site.sh" --check >/dev/null 2>&1 \
    && echo "✓ generate-site.sh --check" \
    || echo "✗ generate-site.sh --check FAILED (likely missing SKILL_CATEGORIES) — fix before committing"
echo ""
echo "Then run: bash tests/run.sh --suite 15,44 --mechanical"
echo "  (15 = every manifest entry maps to an install.sh category; 44 = inventory counts match)"
