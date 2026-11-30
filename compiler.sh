#!/bin/bash
# compiler.sh — Arthai Plugin Compiler
#
# Reads bundle definitions from bundles/*.json and compiles them into
# Claude Code plugin directories under dist/plugins/.
#
# Usage:
#   ./compiler.sh               Compile all bundles
#   ./compiler.sh --bundle NAME Compile a single bundle by name
#   ./compiler.sh --dry-run     Show what would be compiled without writing
#   ./compiler.sh --edition open|pro
#                               open: skip visibility "pro" bundles, drop pro.manifest paths
#                               pro:  compile only visibility "pro" bundles, keep only
#                                     pro.manifest paths
#                               (no --edition: unchanged output)
#
# Requirements: jq

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Allow DIST_DIR override from environment (used by tests and CI)
DIST_DIR="${DIST_DIR:-$SCRIPT_DIR/dist}"
BUNDLES_DIR="$SCRIPT_DIR/bundles"
MANIFEST="$SCRIPT_DIR/portable.manifest"
PRO_MANIFEST="$SCRIPT_DIR/pro.manifest"
HOOK_DEFS_FILE="$SCRIPT_DIR/hook-defs.json"
VERSION_FILE="$SCRIPT_DIR/VERSION"

# shellcheck source=/dev/null
source "$SCRIPT_DIR/scripts/lib/path-canon.sh"

# ── Validate prerequisites ────────────────────────────────────────────────────

if ! command -v jq &>/dev/null; then
    echo "ERROR: jq is required. Install with: brew install jq  or  apt-get install jq" >&2
    exit 1
fi

if [ ! -f "$VERSION_FILE" ]; then
    echo "ERROR: VERSION file not found at $VERSION_FILE" >&2
    exit 1
fi

if [ ! -f "$HOOK_DEFS_FILE" ]; then
    echo "ERROR: hook-defs.json not found at $HOOK_DEFS_FILE" >&2
    exit 1
fi

if [ ! -d "$BUNDLES_DIR" ]; then
    echo "ERROR: bundles/ directory not found at $BUNDLES_DIR" >&2
    exit 1
fi

VERSION="$(cat "$VERSION_FILE" | tr -d '[:space:]')"

# ── Argument parsing ──────────────────────────────────────────────────────────

SINGLE_BUNDLE=""
DRY_RUN=0
EDITION=""
EDITION_SEEN=0

COMPILER_USAGE="Usage: compiler.sh [--bundle NAME] [--dry-run] [--edition open|pro]"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --bundle)
            SINGLE_BUNDLE="$2"
            shift 2
            ;;
        --dry-run)
            DRY_RUN=1
            shift
            ;;
        --edition)
            if [ $# -lt 2 ]; then
                echo "ERROR: --edition requires a value (open|pro)" >&2
                echo "$COMPILER_USAGE" >&2
                exit 2
            fi
            if [ "$EDITION_SEEN" -eq 1 ]; then
                echo "ERROR: --edition given more than once" >&2
                echo "$COMPILER_USAGE" >&2
                exit 2
            fi
            EDITION_SEEN=1
            EDITION="$2"
            case "$EDITION" in
                open|pro) ;;
                *)
                    echo "ERROR: invalid --edition '$EDITION' (must be open or pro)" >&2
                    echo "$COMPILER_USAGE" >&2
                    exit 2
                    ;;
            esac
            shift 2
            ;;
        --help|-h)
            echo "$COMPILER_USAGE"
            exit 0
            ;;
        *)
            echo "Unknown option: $1" >&2
            exit 1
            ;;
    esac
done

# ── Helper: resolve hook script filename from logical name ────────────────────

resolve_hook_script() {
    local hook_name="$1"
    jq -r --arg name "$hook_name" '.[$name].script // empty' "$HOOK_DEFS_FILE"
}

# ── Helper: get hook entries as newline-separated JSON objects ────────────────

get_hook_entries() {
    local hook_name="$1"
    jq -c --arg name "$hook_name" '.[$name].entries[]' "$HOOK_DEFS_FILE"
}

# ── Helper: check if a hook name exists in hook-defs.json ────────────────────

hook_exists() {
    local hook_name="$1"
    jq -e --arg name "$hook_name" '.[$name] != null' "$HOOK_DEFS_FILE" &>/dev/null
}

# ── Edition filtering (--edition open|pro) ────────────────────────────────────
# pro.manifest lists the paths that ship only in the Pro edition. Without
# --edition none of this runs and output is unchanged.

PRO_PATHS=""
if [ -n "$EDITION" ]; then
    if [ ! -f "$PRO_MANIFEST" ]; then
        echo "ERROR: pro.manifest not found at $PRO_MANIFEST (required with --edition)" >&2
        exit 1
    fi
    # Fail closed: a malformed or stale pro.manifest must stop the build, not
    # silently filter nothing (open edition would then leak pro content).
    _pm_lineno=0
    while IFS= read -r _pm_line || [ -n "$_pm_line" ]; do
        _pm_lineno=$((_pm_lineno + 1))
        _pm_line="${_pm_line%$'\r'}"
        case "$_pm_line" in
            *[![:space:]]*) ;;
            *) continue ;;
        esac
        _pm_trim="${_pm_line#"${_pm_line%%[![:space:]]*}"}"
        case "$_pm_trim" in "#"*) continue ;; esac
        read -r _pm_type _pm_raw _pm_rest <<< "$_pm_trim"
        if [ -z "$_pm_raw" ] || [ "${_pm_raw#"#"}" != "$_pm_raw" ]; then
            echo "ERROR: pro.manifest:$_pm_lineno: expected 'TYPE PATH', got '$_pm_trim'" >&2
            exit 1
        fi
        _pm_path="$(normalize_path "$_pm_raw")"
        if [ -z "$_pm_path" ]; then
            echo "ERROR: pro.manifest:$_pm_lineno: empty path" >&2
            exit 1
        fi
        if ! awk -v want="$_pm_path" '
                { sub(/\r$/, "") }
                /^[[:space:]]*#/ || NF < 2 { next }
                { p = $2; while (p ~ /\/$/) sub(/\/$/, "", p); if (p == want) found = 1 }
                END { exit found ? 0 : 1 }' "$MANIFEST"; then
            echo "ERROR: pro.manifest:$_pm_lineno: '$_pm_path' is not in portable.manifest" >&2
            exit 1
        fi
        if [ ! -e "$SCRIPT_DIR/$_pm_path" ]; then
            echo "ERROR: pro.manifest:$_pm_lineno: '$_pm_path' does not exist" >&2
            exit 1
        fi
        PRO_PATHS="${PRO_PATHS}${_pm_path}"$'\n'
    done < "$PRO_MANIFEST"
    if [ -z "$PRO_PATHS" ]; then
        echo "ERROR: pro.manifest has no entries (refusing to filter with an empty list)" >&2
        exit 1
    fi
fi

# Resolve symlinks to a real absolute path (bash 3.2 safe: readlink without -f,
# cd -P / pwd -P; python3 is only an optional dependency of this script).
real_path() {
    local p="$1" t d b n=0
    while [ -L "$p" ] && [ "$n" -lt 20 ]; do
        t="$(readlink "$p")"
        case "$t" in
            /*) p="$t" ;;
            *)  p="$(dirname "$p")/$t" ;;
        esac
        n=$((n + 1))
    done
    if [ -d "$p" ]; then
        (cd -P "$p" 2>/dev/null && pwd -P) || printf '%s' "$p"
    else
        d="$(dirname "$p")"; b="$(basename "$p")"
        d="$(cd -P "$d" 2>/dev/null && pwd -P)" || d="$(dirname "$p")"
        printf '%s/%s' "$d" "$b"
    fi
}

# Exact (normalised) second-field paths of portable.manifest, and the real
# paths of every pro.manifest entry (symlink-alias defence).
PORTABLE_PATHS=""
PRO_REAL=""
if [ -n "$EDITION" ]; then
    PORTABLE_PATHS="$(awk '{ sub(/\r$/, "") } /^[[:space:]]*#/ || NF < 2 { next } { p = $2; while (p ~ /\/$/) sub(/\/$/, "", p); print p }' "$MANIFEST")"
    while IFS= read -r _pp; do
        [ -z "$_pp" ] && continue
        PRO_REAL="${PRO_REAL}$(real_path "$SCRIPT_DIR/$_pp")"$'\n'
    done <<< "$PRO_PATHS"
fi

# Succeeds when PATH is listed in pro.manifest, or resolves (through symlinks)
# to the same real path as a pro.manifest entry. Both sides canonicalised.
is_pro_path() {
    local c
    c="$(canonical_path "$(normalize_path "$1")")"
    printf '%s\n' "$PRO_PATHS" | grep -qxF -- "$c" && return 0
    printf '%s\n' "$PRO_REAL" | grep -qxF -- "$(real_path "$SCRIPT_DIR/$c")"
}

# Succeeds when PATH belongs in the current edition (open: not pro; pro: pro only).
edition_keeps_path() {
    if [ "$EDITION" = "pro" ]; then
        is_pro_path "$1"
    else
        ! is_pro_path "$1"
    fi
}

# Every path a bundle resolves must be an EXACT portable.manifest entry
# (whole PATH field). Rejects ./x, a//b, trailing /, container dirs, case variants.
check_bundle_exact() {
    local bf="$1" bname item script
    bname="$(jq -r '.name' "$bf")"
    while IFS= read -r item; do
        [ -z "$item" ] && continue
        if ! printf '%s\n' "$PORTABLE_PATHS" | grep -qxF -- "$item"; then
            echo "ERROR: bundle $bname lists '$item', which is not an exact portable.manifest entry" >&2
            exit 1
        fi
    done < <(jq -r '(.agents[]?, .skills[]?, .cowork_skills[]?, .scripts[]?, (.extensions[]? | "extensions/" + .))' "$bf")
    while IFS= read -r item; do
        [ -z "$item" ] && continue
        script="$(resolve_hook_script "$item")"
        [ -z "$script" ] && continue
        if ! printf '%s\n' "$PORTABLE_PATHS" | grep -qxF -- "hooks/$script"; then
            echo "ERROR: bundle $bname lists 'hooks/$script', which is not an exact portable.manifest entry" >&2
            exit 1
        fi
    done < <(jq -r '.hooks[]?' "$bf")
}

# In --dry-run, report what the edition filter removes (used to check EC-16).
edition_note_drop() {
    [ "$DRY_RUN" -eq 1 ] && echo "  [dry-run] dropped ($EDITION): $1"
    return 0
}

# Filters the per-bundle arrays in place. Called after BOTH array-building
# branches (include_all and explicit), before any copy loop.
apply_edition_filter() {
    [ -z "$EDITION" ] && return 0
    local item script _kept

    _kept=()
    for item in "${AGENT_PATHS[@]:-}"; do
        [ -z "$item" ] && continue
        if edition_keeps_path "$item"; then _kept+=("$item"); else edition_note_drop "$item"; fi
    done
    AGENT_PATHS=()
    [ ${#_kept[@]} -gt 0 ] && AGENT_PATHS=("${_kept[@]}")

    _kept=()
    for item in "${SKILL_PATHS[@]:-}"; do
        [ -z "$item" ] && continue
        if edition_keeps_path "$item"; then _kept+=("$item"); else edition_note_drop "$item"; fi
    done
    SKILL_PATHS=()
    [ ${#_kept[@]} -gt 0 ] && SKILL_PATHS=("${_kept[@]}")

    _kept=()
    for item in "${COWORK_SKILL_PATHS[@]:-}"; do
        [ -z "$item" ] && continue
        if edition_keeps_path "$item"; then _kept+=("$item"); else edition_note_drop "$item"; fi
    done
    COWORK_SKILL_PATHS=()
    [ ${#_kept[@]} -gt 0 ] && COWORK_SKILL_PATHS=("${_kept[@]}")

    _kept=()
    for item in "${EXTENSION_PATHS[@]:-}"; do
        [ -z "$item" ] && continue
        if edition_keeps_path "$item"; then _kept+=("$item"); else edition_note_drop "$item"; fi
    done
    EXTENSION_PATHS=()
    [ ${#_kept[@]} -gt 0 ] && EXTENSION_PATHS=("${_kept[@]}")

    _kept=()
    for item in "${SCRIPT_PATHS[@]:-}"; do
        [ -z "$item" ] && continue
        if edition_keeps_path "$item"; then _kept+=("$item"); else edition_note_drop "$item"; fi
    done
    SCRIPT_PATHS=()
    [ ${#_kept[@]} -gt 0 ] && SCRIPT_PATHS=("${_kept[@]}")

    # Hooks are logical names: map to hook-defs.json .script -> hooks/<script>.
    # A name with no script mapping is kept untouched so the later
    # "not found in hook-defs.json" diagnostics still fire.
    _kept=()
    for item in "${HOOK_NAMES[@]:-}"; do
        [ -z "$item" ] && continue
        script="$(resolve_hook_script "$item")"
        if [ -z "$script" ] || edition_keeps_path "hooks/$script"; then
            _kept+=("$item")
        else
            edition_note_drop "hooks/$script"
        fi
    done
    HOOK_NAMES=()
    [ ${#_kept[@]} -gt 0 ] && HOOK_NAMES=("${_kept[@]}")
    return 0
}

# With --edition every processed bundle must declare visibility (open|pro).
# Validated before dist/ is touched so a bad bundle fails with no side effects.
if [ -n "$EDITION" ]; then
    if [ -n "$SINGLE_BUNDLE" ]; then
        _vis_files="$BUNDLES_DIR/$SINGLE_BUNDLE.json"
    else
        _vis_files="$(find "$BUNDLES_DIR" -name "*.json" | sort)"
    fi
    while IFS= read -r _bf; do
        [ -f "$_bf" ] || continue
        _vis=$(jq -r '.visibility // empty' "$_bf")
        case "$_vis" in
            open|pro)
                if [ -n "$SINGLE_BUNDLE" ] && [ "$_vis" != "$EDITION" ]; then
                    echo "ERROR: bundle $SINGLE_BUNDLE is $_vis, not in edition $EDITION" >&2
                    exit 1
                fi
                if [ "$_vis" = "$EDITION" ] && [ "$(jq -r '.include_all // false' "$_bf")" != "true" ]; then
                    check_bundle_exact "$_bf"
                fi
                ;;
            "")
                echo "ERROR: $(basename "$_bf") has no \"visibility\" field (required with --edition)" >&2
                exit 1
                ;;
            *)
                echo "ERROR: $(basename "$_bf") has invalid visibility '$_vis' (must be open or pro)" >&2
                exit 1
                ;;
        esac
    done <<< "$_vis_files"
fi

# ── Clean and prepare dist/ ───────────────────────────────────────────────────

if [ "$DRY_RUN" -eq 0 ]; then
    if [ -n "$SINGLE_BUNDLE" ]; then
        rm -rf "$DIST_DIR/plugins/$SINGLE_BUNDLE"
    else
        rm -rf "$DIST_DIR/plugins"
    fi
    mkdir -p "$DIST_DIR/plugins"
fi

echo "Arthai Plugin Compiler v$VERSION"
echo "Output: $DIST_DIR/plugins/"
echo ""

# ── Determine which bundle files to process ───────────────────────────────────

if [ -n "$SINGLE_BUNDLE" ]; then
    if [ ! -f "$BUNDLES_DIR/$SINGLE_BUNDLE.json" ]; then
        echo "ERROR: Bundle '$SINGLE_BUNDLE' not found at $BUNDLES_DIR/$SINGLE_BUNDLE.json" >&2
        exit 1
    fi
    BUNDLE_FILES=("$BUNDLES_DIR/$SINGLE_BUNDLE.json")
else
    # Use a while loop to read into array (compatible with bash 3 on macOS)
    BUNDLE_FILES=()
    while IFS= read -r _bf; do
        BUNDLE_FILES+=("$_bf")
    done < <(find "$BUNDLES_DIR" -name "*.json" | sort)
fi

COMPILED=0
ERRORS=0

# ── Process each bundle ───────────────────────────────────────────────────────

for bundle_file in "${BUNDLE_FILES[@]}"; do
    NAME=$(jq -r '.name' "$bundle_file")
    DESC=$(jq -r '.description' "$bundle_file")
    INCLUDE_ALL=$(jq -r '.include_all // false' "$bundle_file")

    # Validate NAME is a safe identifier before using it as a path component.
    # Reject anything with slashes, dots, or non-alphanumeric/hyphen characters.
    if ! echo "$NAME" | grep -qE '^[a-z0-9-]{1,64}$'; then
        echo "  ERROR: Bundle name '$NAME' in $(basename "$bundle_file") is invalid (must match ^[a-z0-9-]{1,64}$). Skipping." >&2
        ((ERRORS++)) || true
        continue
    fi

    PLUGIN_DIR="$DIST_DIR/plugins/$NAME"

    if [ -n "$EDITION" ]; then
        BUNDLE_VIS=$(jq -r '.visibility' "$bundle_file")
        if [ "$BUNDLE_VIS" != "$EDITION" ]; then
            echo "Skipping: $NAME (visibility $BUNDLE_VIS, edition $EDITION)"
            continue
        fi
    fi

    echo "Compiling: $NAME"

    if [ "$DRY_RUN" -eq 1 ] && [ -z "$EDITION" ]; then
        echo "  [dry-run] Would create: $PLUGIN_DIR"
        continue
    fi

    # With --edition, --dry-run still resolves the bundle and runs the edition
    # filter (below) so dropped paths are reported; only the writes are skipped.
    if [ "$DRY_RUN" -eq 0 ]; then
    mkdir -p "$PLUGIN_DIR/.claude-plugin"
    mkdir -p "$PLUGIN_DIR/agents"
    mkdir -p "$PLUGIN_DIR/skills"
    mkdir -p "$PLUGIN_DIR/commands"
    mkdir -p "$PLUGIN_DIR/hooks"
    mkdir -p "$PLUGIN_DIR/templates"
    mkdir -p "$PLUGIN_DIR/cowork-skills"

    # ── 1. Write plugin.json ──────────────────────────────────────────────────
    # Use jq --arg to safely encode all string values — prevents JSON injection
    # via embedded quotes or special characters in bundle name/description.

    jq -n \
        --arg name "$NAME" \
        --arg description "$DESC" \
        --arg version "$VERSION" \
        '{"name": $name, "description": $description, "version": $version, "author": {"name": "Arth AI"}}' \
        > "$PLUGIN_DIR/.claude-plugin/plugin.json"

    # ── 1b. Copy templates/ for project-setup hook ───────────────────────────
    # project-setup.sh reads templates from ${CLAUDE_PLUGIN_ROOT}/templates/
    for tmpl in CLAUDE.md.template CLAUDE.md.managed-block; do
        if [ -f "$SCRIPT_DIR/templates/$tmpl" ]; then
            cp "$SCRIPT_DIR/templates/$tmpl" "$PLUGIN_DIR/templates/$tmpl"
        fi
    done
    # Also copy VERSION so project-setup.sh can read it
    if [ -f "$SCRIPT_DIR/VERSION" ]; then
        cp "$SCRIPT_DIR/VERSION" "$PLUGIN_DIR/VERSION"
    fi
    # Ship model-policy.yml at the plugin root (issue #453). calibrate, implement,
    # planning, perf, fix, sre, and implementation-plan read it as the single source
    # of truth for model tiers; without it on a marketplace install they silently
    # fall back to hardcoded defaults and per-project overrides never apply.
    # Skills resolve it via ${CLAUDE_PLUGIN_ROOT}/model-policy.yml.
    if [ -f "$SCRIPT_DIR/model-policy.yml" ]; then
        cp "$SCRIPT_DIR/model-policy.yml" "$PLUGIN_DIR/model-policy.yml"
    fi

    fi

    # ── 2. Determine agents/skills/hooks lists ────────────────────────────────

    if [ "$INCLUDE_ALL" = "true" ]; then
        # prime bundle: read everything from portable.manifest
        AGENT_PATHS=()
        SKILL_PATHS=()
        HOOK_NAMES=()
        COWORK_SKILL_PATHS=()
        EXTENSION_PATHS=()
        SCRIPT_PATHS=()

        while IFS= read -r line; do
            # Skip comments and blank lines
            [[ "$line" =~ ^#.*$ || -z "$line" ]] && continue
            type="${line%% *}"
            path="${line#* }"
            case "$type" in
                agent)       AGENT_PATHS+=("$path") ;;
                skill|skill-dir) SKILL_PATHS+=("$path") ;;
                cowork-skill-dir) COWORK_SKILL_PATHS+=("$path") ;;
                extension-dir) EXTENSION_PATHS+=("$path") ;;
                script)      SCRIPT_PATHS+=("$path") ;;
                hook)
                    # Extract logical name: hooks/triage-router.sh -> triage-router
                    script_file="$(basename "$path" .sh)"
                    # Find matching logical name in hook-defs.json
                    logical=$(jq -r --arg s "$script_file.sh" 'to_entries[] | select(.value.script == $s) | .key' "$HOOK_DEFS_FILE" | head -1)
                    if [ -n "$logical" ]; then
                        # Avoid duplicates (pre-edit-guard covers both matchers)
                        already=0
                        for h in "${HOOK_NAMES[@]:-}"; do
                            [ "$h" = "$logical" ] && already=1 && break
                        done
                        [ "$already" -eq 0 ] && HOOK_NAMES+=("$logical")
                    fi
                    ;;
            esac
        done < "$MANIFEST"
    else
        AGENT_PATHS=()
        while IFS= read -r _ap; do AGENT_PATHS+=("$_ap"); done < <(jq -r '.agents[]' "$bundle_file" 2>/dev/null || true)
        SKILL_PATHS=()
        while IFS= read -r _sp; do SKILL_PATHS+=("$_sp"); done < <(jq -r '.skills[]' "$bundle_file" 2>/dev/null || true)
        HOOK_NAMES=()
        while IFS= read -r _hn; do HOOK_NAMES+=("$_hn"); done < <(jq -r '.hooks[]' "$bundle_file" 2>/dev/null || true)
        COWORK_SKILL_PATHS=()
        while IFS= read -r _csp; do COWORK_SKILL_PATHS+=("$_csp"); done < <(jq -r '.cowork_skills[]' "$bundle_file" 2>/dev/null || true)
        # User-run helper scripts (portable.manifest `script` entries) — e.g.
        # scripts/arth-keys.sh, which /arth-setup's key steps tell the user to
        # run in their own terminal via $CLAUDE_PLUGIN_ROOT/scripts/.
        SCRIPT_PATHS=()
        while IFS= read -r _scp; do SCRIPT_PATHS+=("$_scp"); done < <(jq -r '.scripts[]?' "$bundle_file" 2>/dev/null || true)
        # Extension packs — bundle declares e.g. "extensions": ["security/baseline", ...]
        # Compiler resolves each entry against extension-dir entries in portable.manifest
        EXTENSION_NAMES=()
        while IFS= read -r _en; do EXTENSION_NAMES+=("$_en"); done < <(jq -r '.extensions[]' "$bundle_file" 2>/dev/null || true)
        # Build EXTENSION_PATHS by reading manifest for extension-dir entries matching EXTENSION_NAMES
        EXTENSION_PATHS=()
        if [ ${#EXTENSION_NAMES[@]} -gt 0 ]; then
            while IFS= read -r line; do
                [[ "$line" =~ ^#.*$ || -z "$line" ]] && continue
                [[ "${line%% *}" != "extension-dir" ]] && continue
                _ep="${line#* }"
                _en="${_ep#extensions/}"
                for _want in "${EXTENSION_NAMES[@]}"; do
                    if [ "$_en" = "$_want" ]; then
                        EXTENSION_PATHS+=("$_ep")
                        break
                    fi
                done
            done < "$MANIFEST"
        fi
    fi

    apply_edition_filter

    if [ "$DRY_RUN" -eq 1 ]; then
        echo "  [dry-run] Would create: $PLUGIN_DIR"
        continue
    fi

    # ── 2b. Dependency validation ────────────────────────────────────────────
    # Verify all bundle items exist in portable.manifest (unless include_all)

    if [ "$INCLUDE_ALL" != "true" ]; then
        for agent_path in "${AGENT_PATHS[@]:-}"; do
            [ -z "$agent_path" ] && continue
            if ! grep -qF "$agent_path" "$MANIFEST" 2>/dev/null; then
                echo "  ERROR: $NAME references $agent_path but it's not in portable.manifest" >&2
                ((ERRORS++)) || true
            fi
        done
        for skill_path in "${SKILL_PATHS[@]:-}"; do
            [ -z "$skill_path" ] && continue
            if ! grep -qF "$skill_path" "$MANIFEST" 2>/dev/null; then
                echo "  ERROR: $NAME references $skill_path but it's not in portable.manifest" >&2
                ((ERRORS++)) || true
            fi
        done
        for hook_name in "${HOOK_NAMES[@]:-}"; do
            [ -z "$hook_name" ] && continue
            if ! hook_exists "$hook_name"; then
                echo "  ERROR: $NAME references hook $hook_name but it's not in hook-defs.json" >&2
                ((ERRORS++)) || true
            fi
        done
        for script_path in "${SCRIPT_PATHS[@]:-}"; do
            [ -z "$script_path" ] && continue
            if ! grep -qE "^script +$script_path\$" "$MANIFEST" 2>/dev/null; then
                echo "  ERROR: $NAME references $script_path but it's not a script entry in portable.manifest" >&2
                ((ERRORS++)) || true
            fi
        done
    fi

    # ── 3. Copy agents ────────────────────────────────────────────────────────

    AGENT_COUNT=0
    for agent_path in "${AGENT_PATHS[@]:-}"; do
        [ -z "$agent_path" ] && continue
        src="$SCRIPT_DIR/$agent_path"
        if [ ! -f "$src" ]; then
            echo "  WARNING: Agent not found: $src" >&2
            ((ERRORS++)) || true
            continue
        fi
        cp "$src" "$PLUGIN_DIR/agents/"
        ((AGENT_COUNT++)) || true
    done

    # ── 4. Copy skills → commands/ (user-invocable) or skills/ (agent-invoked) ──
    #
    # Claude Code plugin system:
    #   commands/*.md  → slash commands users type (/plugin:name)
    #   skills/*/SKILL.md → context skills Claude auto-invokes
    #
    # We detect user-invocable skills by checking for "user-invocable: true"
    # in SKILL.md frontmatter. These become flat .md files in commands/.
    # Custom frontmatter fields (user-invocable, arguments) are stripped
    # since Claude Code doesn't recognize them.

    SKILL_COUNT=0
    CMD_COUNT=0
    for skill_path in "${SKILL_PATHS[@]:-}"; do
        [ -z "$skill_path" ] && continue
        src="$SCRIPT_DIR/$skill_path"
        if [ -d "$src" ] && [ -f "$src/SKILL.md" ]; then
            # Check if this is a user-invocable skill → goes to commands/
            if grep -q 'user-invocable:.*true' "$src/SKILL.md" 2>/dev/null; then
                # Copy SKILL.md to commands/<name>.md, stripping custom fields
                skill_name=$(basename "$src")
                sed '/^user-invocable:/d; /^arguments:/d' "$src/SKILL.md" \
                    > "$PLUGIN_DIR/commands/$skill_name.md"
                # Copy any supporting files (references, scripts) alongside
                find "$src" -maxdepth 1 -not -name __pycache__ -not -name "*.pyc" -not -name SKILL.md -not -name "$(basename "$src")" -not -type l -not -path "$src" | while IFS= read -r extra; do
                    # Harness-specific entry bodies are not Claude slash commands.
                    if [ -f "$SCRIPT_DIR/codex-support.json" ] && \
                        jq -e --arg file "${extra#"$SCRIPT_DIR/"}" \
                            '.skills | any(.body == $file)' "$SCRIPT_DIR/codex-support.json" >/dev/null; then
                        continue
                    fi
                    if [ -d "$extra" ]; then
                        rsync -a --no-links --exclude=__pycache__ --exclude="*.pyc" "$extra" "$PLUGIN_DIR/commands/"
                    elif [ -f "$extra" ]; then
                        cp "$extra" "$PLUGIN_DIR/commands/"
                    fi
                done
                ((CMD_COUNT++)) || true
            else
                # Agent-invoked skill → stays in skills/
                rsync -a --no-links --exclude=__pycache__ --exclude="*.pyc" "$src" "$PLUGIN_DIR/skills/"
                ((SKILL_COUNT++)) || true
            fi
        elif [ -d "$src" ]; then
            # Directory without SKILL.md — check for nested skills (container dir)
            if find "$src" -mindepth 2 -name "SKILL.md" -print -quit 2>/dev/null | grep -q .; then
                # Container dir — process each sub-skill
                for sub_skill in "$src"/*/; do
                    [ -f "$sub_skill/SKILL.md" ] || continue
                    if grep -q 'user-invocable:.*true' "$sub_skill/SKILL.md" 2>/dev/null; then
                        sub_name=$(basename "$sub_skill")
                        sed '/^user-invocable:/d; /^arguments:/d' "$sub_skill/SKILL.md" \
                            > "$PLUGIN_DIR/commands/$sub_name.md"
                        ((CMD_COUNT++)) || true
                    else
                        rsync -a --no-links --exclude=__pycache__ --exclude="*.pyc" "$sub_skill" "$PLUGIN_DIR/skills/"
                        ((SKILL_COUNT++)) || true
                    fi
                done
            else
                rsync -a --no-links --exclude=__pycache__ --exclude="*.pyc" "$src" "$PLUGIN_DIR/skills/"
                ((SKILL_COUNT++)) || true
            fi
        elif [ -f "$src" ]; then
            # Flat .md file (e.g., explore.md)
            if grep -q 'user-invocable:.*true' "$src" 2>/dev/null; then
                sed '/^user-invocable:/d; /^arguments:/d' "$src" \
                    > "$PLUGIN_DIR/commands/$(basename "$src")"
                ((CMD_COUNT++)) || true
            else
                cp "$src" "$PLUGIN_DIR/skills/"
                ((SKILL_COUNT++)) || true
            fi
        else
            echo "  WARNING: Skill not found: $src" >&2
            ((ERRORS++)) || true
        fi
    done

    # ── 4b. Copy user-run helper scripts → scripts/ ──────────────────────────
    # Manifest `script` entries (prime) / the bundle's "scripts" field. These
    # are commands the setup skills print for the USER to run in a terminal
    # (e.g. `bash "$CLAUDE_PLUGIN_ROOT/scripts/arth-keys.sh" set <NAME>`), so
    # they must resolve under the plugin root exactly as under ~/.claude-agents.
    SCRIPT_COUNT=0
    for script_path in "${SCRIPT_PATHS[@]:-}"; do
        [ -z "$script_path" ] && continue
        src="$SCRIPT_DIR/$script_path"
        if [ ! -f "$src" ]; then
            echo "  WARNING: Script not found: $src" >&2
            ((ERRORS++)) || true
            continue
        fi
        # Keep the repo-relative path: scripts/arth-proxy.sh finds its python
        # at scripts/lib/, and the registry wrapper reads <root>/providers/
        # (named indirectly: suite 58 N1/N5 keeps compiler.sh free of registry references).
        # (scripts/arth-keys.sh still lands at scripts/arth-keys.sh.)
        dest="$PLUGIN_DIR/$script_path"
        mkdir -p "$(dirname "$dest")"
        cp "$src" "$dest"
        case "$dest" in *.sh) chmod +x "$dest" ;; esac
        ((SCRIPT_COUNT++)) || true
    done

    # ── 5. Copy hooks and build hooks.json ────────────────────────────────────

    HOOK_COUNT=0
    HOOKS_JSON='{"hooks":{}}'

    # Hooks that are OG-toolkit-only and must not ship in plugins.
    # sync-agents: pulls git repo + re-syncs symlinks (plugin users get marketplace auto-update)
    PLUGIN_EXCLUDED_HOOKS="sync-agents"

    for hook_name in "${HOOK_NAMES[@]:-}"; do
        [ -z "$hook_name" ] && continue

        # Skip toolkit-internal hooks that don't work in plugin context
        for _excl in $PLUGIN_EXCLUDED_HOOKS; do
            if [ "$hook_name" = "$_excl" ]; then
                echo "  Skipping $hook_name (toolkit-internal, not needed for plugins)"
                continue 2
            fi
        done

        if ! hook_exists "$hook_name"; then
            echo "  WARNING: Hook '$hook_name' not found in hook-defs.json" >&2
            ((ERRORS++)) || true
            continue
        fi

        SCRIPT_FILE="$(resolve_hook_script "$hook_name")"
        src="$SCRIPT_DIR/hooks/$SCRIPT_FILE"

        if [ ! -f "$src" ]; then
            echo "  WARNING: Hook script not found: $src" >&2
            ((ERRORS++)) || true
            continue
        fi

        # Pre-flight (roadmap 3.10 / audit weakness #8): a malformed hook copied
        # blind fails silently downstream. Verify shebang + syntax before shipping.
        # NOTE: the bash -n check assumes hooks are bash (.sh) — true for every hook
        # in the manifest today. A future python/node hook would need a per-shebang
        # syntax check here instead.
        if ! head -1 "$src" | grep -q '^#!'; then
            echo "  WARNING: Hook missing shebang, skipping: $src" >&2
            ((ERRORS++)) || true
            continue
        fi
        if [ "${src##*.}" = "sh" ] && ! bash -n "$src" 2>/dev/null; then
            echo "  WARNING: Hook has a syntax error (bash -n failed), skipping: $src" >&2
            ((ERRORS++)) || true
            continue
        fi

        cp "$src" "$PLUGIN_DIR/hooks/"
        chmod +x "$PLUGIN_DIR/hooks/$SCRIPT_FILE"
        ((HOOK_COUNT++)) || true

        # post-html-render needs companion render scripts in PLUGIN_DIR/scripts/
        if [ "$hook_name" = "post-html-render" ]; then
            mkdir -p "$PLUGIN_DIR/scripts"
            for f in render-html.py render-html.sh render-html-index.py render-html-index.sh; do
                if [ -f "$SCRIPT_DIR/scripts/$f" ]; then
                    cp "$SCRIPT_DIR/scripts/$f" "$PLUGIN_DIR/scripts/"
                    chmod +x "$PLUGIN_DIR/scripts/$f"
                fi
            done
        fi

        # spec-drift-check ships the shared drift lib that /planning,
        # /implementation-plan, and design-spec-writer source at runtime
        # (issue #451 — without it the design-spec drift step fails on
        # marketplace installs). Ship it under hooks/lib/ so consumers can
        # resolve it via ${CLAUDE_PLUGIN_ROOT}/hooks/lib/.
        if [ "$hook_name" = "spec-drift-check" ]; then
            mkdir -p "$PLUGIN_DIR/hooks/lib"
            for f in design-spec-drift.sh; do
                if [ -f "$SCRIPT_DIR/hooks/lib/$f" ]; then
                    cp "$SCRIPT_DIR/hooks/lib/$f" "$PLUGIN_DIR/hooks/lib/"
                    chmod +x "$PLUGIN_DIR/hooks/lib/$f"
                fi
            done
        fi

        # triage-router's Arth Decisions step (decisions-guard.md §9) resolves its helper and
        # question file next to the hook via ${CLAUDE_PLUGIN_ROOT}/hooks/.
        # Without them the step silently stays off (fail-open) on marketplace
        # installs, so ship both whenever the hook ships.
        if [ "$hook_name" = "triage-router" ] || [ "$hook_name" = "decisions-route-outcome" ]; then
            mkdir -p "$PLUGIN_DIR/hooks/lib" "$PLUGIN_DIR/hooks/decisions"
            if [ -f "$SCRIPT_DIR/hooks/lib/decisions-routing.py" ]; then
                cp "$SCRIPT_DIR/hooks/lib/decisions-routing.py" "$PLUGIN_DIR/hooks/lib/"
            fi
            # route.json alone, plus the R1/R2 router bundle (route + six
            # judgments in one request) and every question file it lists.
            for q in route.json route-router.json route-risk.json route-complexity.json \
                     route-blast-radius.json route-tool-reliability.json \
                     route-latency.json route-protected-path.json; do
                if [ -f "$SCRIPT_DIR/hooks/decisions/$q" ]; then
                    cp "$SCRIPT_DIR/hooks/decisions/$q" "$PLUGIN_DIR/hooks/decisions/"
                fi
            done
        fi

        # Build hooks.json entries — one per entry in hook-defs.json
        while IFS= read -r entry_json; do
            EVENT=$(echo "$entry_json" | jq -r '.event')
            MATCHER=$(echo "$entry_json" | jq -r '.matcher')
            TIMEOUT=$(echo "$entry_json" | jq -r '.timeout')

            # Path rewriting: use ${CLAUDE_PLUGIN_ROOT} instead of $CLAUDE_PROJECT_DIR/.claude
            HOOK_CMD="\${CLAUDE_PLUGIN_ROOT}/hooks/$SCRIPT_FILE"

            HOOKS_JSON=$(echo "$HOOKS_JSON" | jq \
                --arg event "$EVENT" \
                --arg matcher "$MATCHER" \
                --arg cmd "$HOOK_CMD" \
                --argjson timeout "$TIMEOUT" \
                '.hooks[$event] += [{"matcher": $matcher, "hooks": [{"type": "command", "command": $cmd, "timeout": $timeout}]}]')
        done < <(get_hook_entries "$hook_name")
    done

    # Write hooks.json only if bundle has hooks
    if [ "$HOOK_COUNT" -gt 0 ]; then
        echo "$HOOKS_JSON" | jq '.' > "$PLUGIN_DIR/hooks/hooks.json"
    fi

    # ── 5b. Copy extension packs → extensions/<domain>/<name>/ ────────────────
    #
    # Extension packs are opt-in compliance/security/testing rule sets.
    # Bundle declares "extensions": ["security/baseline", ...] which the parser
    # above resolved to EXTENSION_PATHS by cross-referencing extension-dir entries
    # in portable.manifest. Each path's directory structure is mirrored under
    # PLUGIN_DIR/extensions/. Packs are inert markdown files at install time —
    # runtime opt-in lives in user's .claude/extensions/.enabled.json.
    #
    # See extensions/README.md for the pack-author contract.

    EXTENSION_COUNT=0
    if [ ${#EXTENSION_PATHS[@]} -gt 0 ]; then
        mkdir -p "$PLUGIN_DIR/extensions"
        for ext_path in "${EXTENSION_PATHS[@]:-}"; do
            [ -z "$ext_path" ] && continue
            src="$SCRIPT_DIR/$ext_path"
            if [ ! -d "$src" ]; then
                echo "  WARNING: Extension pack not found: $src" >&2
                ((ERRORS++)) || true
                continue
            fi
            # Mirror structure: extensions/security/baseline → PLUGIN_DIR/extensions/security/baseline
            rel="${ext_path#extensions/}"
            dest_parent="$PLUGIN_DIR/extensions/$(dirname "$rel")"
            mkdir -p "$dest_parent"
            rsync -a --no-links --exclude=__pycache__ --exclude="*.pyc" "$src/" "$PLUGIN_DIR/extensions/$rel/"
            ((EXTENSION_COUNT++)) || true
        done
    fi

    # ── 6. Copy Cowork dispatch skills → cowork-skills/ ──────────────────────
    #
    # Skills with context: cowork in their SKILL.md frontmatter are Cowork
    # Dispatch-side skills. They fire automatically in the Cowork mobile app
    # (e.g., when a tweet URL is pasted) and use start_code_task to delegate
    # work to a Claude Code session on the user's Mac.
    # These do NOT appear as Claude Code slash commands.

    COWORK_SKILL_COUNT=0
    for cowork_path in "${COWORK_SKILL_PATHS[@]:-}"; do
        [ -z "$cowork_path" ] && continue
        src="$SCRIPT_DIR/$cowork_path"
        if [ -d "$src" ] && [ -f "$src/SKILL.md" ]; then
            rsync -a --no-links --exclude=__pycache__ --exclude="*.pyc" "$src" "$PLUGIN_DIR/cowork-skills/"
            ((COWORK_SKILL_COUNT++)) || true
        else
            echo "  WARNING: Cowork skill not found or missing SKILL.md: $src" >&2
            ((ERRORS++)) || true
        fi
    done

    # Remove empty directories
    rmdir "$PLUGIN_DIR/commands" 2>/dev/null || true
    rmdir "$PLUGIN_DIR/skills" 2>/dev/null || true
    rmdir "$PLUGIN_DIR/hooks" 2>/dev/null || true
    rmdir "$PLUGIN_DIR/templates" 2>/dev/null || true
    rmdir "$PLUGIN_DIR/cowork-skills" 2>/dev/null || true
    rmdir "$PLUGIN_DIR/extensions" 2>/dev/null || true

    echo "  agents=$AGENT_COUNT  commands=$CMD_COUNT  skills=$SKILL_COUNT  hooks=$HOOK_COUNT  cowork-skills=$COWORK_SKILL_COUNT  extensions=$EXTENSION_COUNT"

    # ── Generate and filter registry for this plugin ─────────────────────────
    if command -v python3 &>/dev/null && [ -d "$PLUGIN_DIR" ]; then
        # Create .claude/ dir for registry (generate-registry.sh requires it)
        mkdir -p "$PLUGIN_DIR/.claude"

        # Generate registry using manifest directly (not symlink detection)
        if [ -f "$SCRIPT_DIR/generate-registry.sh" ]; then
            bash "$SCRIPT_DIR/generate-registry.sh" --manifest "$MANIFEST" "$PLUGIN_DIR" 2>/dev/null || true
        fi

        # Filter internal entries from plugin registry (visibility enforcement)
        if [ -f "$PLUGIN_DIR/.claude/registry.json" ]; then
            REGISTRY_PATH="$PLUGIN_DIR/.claude/registry.json" python3 -c "
import json, os, sys
path = os.environ['REGISTRY_PATH']
try:
    with open(path) as f:
        reg = json.load(f)
    before = len(reg['entries'])
    reg['entries'] = [e for e in reg['entries'] if e.get('visibility') != 'internal']
    after = len(reg['entries'])
    with open(path, 'w') as f:
        json.dump(reg, f, indent=2, ensure_ascii=False)
    # Verify: re-read and assert zero internal entries
    with open(path) as f:
        verified = json.load(f)
    leaked = [e['name'] for e in verified['entries'] if e.get('visibility') == 'internal']
    if leaked:
        print(f'  ERROR: internal entries leaked into plugin registry: {leaked}', file=sys.stderr)
        sys.exit(1)
    if before > after:
        print(f'  Filtered {before - after} internal entries from registry')
except Exception as e:
    print(f'  ERROR: Registry filtering failed: {e}', file=sys.stderr)
    sys.exit(1)
" || ((ERRORS++)) || true
        fi
    fi

    ((COMPILED++)) || true
done

echo ""
echo "Compiled $COMPILED plugin(s) to $DIST_DIR/plugins/"

if [ "$ERRORS" -gt 0 ]; then
    echo "WARNING: $ERRORS error(s) encountered during compilation." >&2
    exit 1
fi
