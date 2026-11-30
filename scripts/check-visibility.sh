#!/usr/bin/env bash
# check-visibility.sh — check a COMPILED plugin tree (and optionally the
# assembled/committed customer docs) for open/pro visibility leaks.
#
# Usage:
#   check-visibility.sh [--tree DIR] [--customer-tree DIR] --edition open|pro
#       [--allowlist FILE] [--denylist FILE] [--source DIR] [--terms FILE]
#       [--no-annotations]
#   (at least one of --tree and --customer-tree is required)
#
#   --tree DIR           compiled plugins directory (compiler.sh output: DIR/<plugin>/...)
#   --customer-tree DIR  customer docs tree (customer-docs/: README.md, docs/**), scanned
#                        as-is: pass the committed copy to see what a release would copy
#   --edition E          open | pro
#   --allowlist FILE     default: scripts/visibility-allowlist.txt
#   --denylist FILE      default: export/denylist.txt
#   --source DIR         source checkout holding pro.manifest, internal.manifest and
#                        bundles/ (default: this script's repository)
#   --terms FILE         internal terms, one extended regex per line (default:
#                        <repo>/export/internal-terms.txt; read, never copied)
#   --no-annotations     do not emit ::warning annotations (findings still print and
#                        count); used for the known customer-docs scan
#
# Rules (id: applies, fails when):
#   missing-visibility   always    a bundles/*.json lacks "visibility" of open|pro
#   pro-in-open-tree     open      a tree path is a pro.manifest item (agents/x.md,
#                                  commands/x.md or skills/x/, hooks/x.sh, extensions/a/b/),
#                                  or a pro skill's page sits in the customer docs
#   internal-in-tree     open,pro  a tree path is an internal.manifest item
#   open-references-pro  open      a file (text or binary, any case) mentions skills/<pro>/,
#                                  commands/<pro>.md, ../<pro>/, agents/<pro>.md, a
#                                  /<pro-skill> slash command (word-bounded), a hyphenated
#                                  pro item name on its own, a pro hook script
#                                  (hooks/x.sh or x.sh), an extensions/<a>/<b> path, or a
#                                  bare pack id <a>/<b> (incl. <a>/<b>/<rule>) or <a>-<b>
#   denylisted-path      open,pro  a tree path matches the export denylist, or has an ee/ segment
#   symlink-in-tree      open,pro  a symlink exists anywhere in a scanned tree (also reported
#                                  as pro-in-open-tree when its target is a pro item)
#   internal-term        open      a file mentions an internal name from --terms (org,
#                                  product, people, hosts, private repos, /Users/<user>/
#                                  paths). Matched case-insensitively after NFKC
#                                  normalisation, zero-width stripping and a small
#                                  Cyrillic/Greek homoglyph map, plus a pass that joins
#                                  each line with the next to catch split names. Needs
#                                  python3 (scripts/lib/term-scan.py); exit 2 without it.
#   secret-pattern       open,pro  a file holds a credential shape: sk-ant-[A-Za-z0-9_-]{8,},
#                                  ghp_[A-Za-z0-9]{20,}, github_pat_[A-Za-z0-9_]{20,},
#                                  AKIA[0-9A-Z]{16}, or -----BEGIN ... PRIVATE KEY-----.
#                                  Accepted placeholder shapes: the prefix followed only by
#                                  x or X, dots, an ellipsis, '_' or '-' (sk-ant-..., sk-ant-xxx,
#                                  ghp_xxxxxxxx). The matched value is never printed.
#
# Allowlist, tab separated:   <file><TAB><pattern><TAB># reason (reviewer: owner)
#   <file>     "<plugin>/<path>" or "customer-docs/<path>"; at most a leading "*/" wildcard
#              (exactly one path component: the plugin directory)
#   <pattern>  the matched token (e.g. /consulting). Entries suppress open-references-pro
#              only. Any other rule must be named: "rule:<id> <token>" (internal-in-tree,
#              denylisted-path). pro-in-open-tree on compiled-tree paths, missing-visibility
#              and symlink-in-tree can never be suppressed; "rule:pro-in-open-tree" is only
#              accepted for an exact customer-docs/docs/skills/<name>.md page.
#   internal-term entries are exact phrases ("rule:internal-term <phrase>"): only that
#   phrase is ignored on matching lines, any other internal name in the same file is
#   still reported. secret-pattern can never be suppressed.
#   A bare "*" file or pattern, other glob characters, or a malformed line exit 2.
#
# Output: one "<rule>: <file>:<line> <detail>" line per finding (compiled paths are
# mapped back to their source), then "N findings".
# Exit:   0 clean, 1 findings, 2 usage error / missing or malformed tree / unreadable
#         manifest / scan failure (fails closed). Never reads registry.json.
# Findings and counts come only from tool stdout and exit codes; stderr (for example a
# gawk warning) is never parsed. In GitHub Actions each finding also emits a ::warning annotation (advisory).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
# shellcheck source=/dev/null
source "$SCRIPT_DIR/lib/path-canon.sh"

USAGE="usage: check-visibility.sh [--tree DIR] [--customer-tree DIR] --edition open|pro [--allowlist FILE] [--denylist FILE] [--source DIR] [--terms FILE] [--no-annotations]"
die2() { echo "check-visibility: $1" >&2; echo "$USAGE" >&2; exit 2; }

TREE=""; EDITION=""; CUSTOMER=""; SOURCE="$REPO_DIR"; ANNOTATE=1
TERMS="$REPO_DIR/export/internal-terms.txt"
ALLOWLIST="$REPO_DIR/scripts/visibility-allowlist.txt"
DENYLIST="$REPO_DIR/export/denylist.txt"
while [ $# -gt 0 ]; do
    case "$1" in
        --tree|--edition|--customer-tree|--allowlist|--denylist|--source|--terms)
            [ $# -ge 2 ] || die2 "$1 needs a value"
            case "$1" in
                --tree) TREE="$2" ;;
                --edition) EDITION="$2" ;;
                --customer-tree) CUSTOMER="$2" ;;
                --allowlist) ALLOWLIST="$2" ;;
                --denylist) DENYLIST="$2" ;;
                --source) SOURCE="$2" ;;
                --terms) TERMS="$2" ;;
            esac
            shift 2 ;;
        --no-annotations) ANNOTATE=0; shift ;;
        -h|--help) echo "$USAGE"; exit 0 ;;
        *) die2 "unknown argument: $1" ;;
    esac
done
[ -n "$TREE" ] || [ -n "$CUSTOMER" ] || die2 "--tree or --customer-tree is required"
# a trailing slash must not change labels or counts
while [ "${#TREE}" -gt 1 ] && [ "${TREE%/}" != "$TREE" ]; do TREE="${TREE%/}"; done
while [ "${#CUSTOMER}" -gt 1 ] && [ "${CUSTOMER%/}" != "$CUSTOMER" ]; do CUSTOMER="${CUSTOMER%/}"; done
case "$EDITION" in open|pro) ;; *) die2 "--edition must be open or pro" ;; esac
[ -z "$TREE" ] || [ -d "$TREE" ] || die2 "no such tree: $TREE"
[ -z "$CUSTOMER" ] || [ -d "$CUSTOMER" ] || die2 "no such customer tree: $CUSTOMER"
[ -d "$SOURCE" ] || die2 "no such source directory: $SOURCE"
[ -f "$ALLOWLIST" ] && [ -r "$ALLOWLIST" ] || die2 "allowlist unreadable: $ALLOWLIST"
[ -f "$DENYLIST" ] && [ -r "$DENYLIST" ] || die2 "denylist unreadable: $DENYLIST"
[ -f "$TERMS" ] && [ -r "$TERMS" ] || die2 "internal terms file unreadable: $TERMS"
command -v python3 >/dev/null 2>&1 || die2 "python3 not found (needed for the internal-term and secret-pattern scans)"
TERM_SCAN="$SCRIPT_DIR/lib/term-scan.py"
[ -f "$TERM_SCAN" ] || die2 "missing helper: $TERM_SCAN"
for _m in pro.manifest internal.manifest; do
    [ -f "$SOURCE/$_m" ] && [ -r "$SOURCE/$_m" ] || die2 "manifest unreadable: $SOURCE/$_m"
done
[ -d "$SOURCE/bundles" ] || die2 "bundles/ missing under $SOURCE"

TMP="$(mktemp -d)"
[ -n "$TMP" ] && [ -d "$TMP" ] || die2 "mktemp failed"
trap 'rm -rf "${TMP:?}"' EXIT

FINDINGS=0
emit() {   # rule file line detail
    FINDINGS=$((FINDINGS + 1))
    printf '%s: %s:%s %s\n' "$1" "$2" "$3" "$4"
    if [ "${GITHUB_ACTIONS:-}" = "true" ] && [ "$ANNOTATE" = "1" ]; then
        printf '::warning file=%s,line=%s::%s %s\n' "$2" "$3" "$1" "$4"
    fi
}

KNOWN_RULES=" missing-visibility pro-in-open-tree internal-in-tree open-references-pro denylisted-path symlink-in-tree internal-term secret-pattern "

# ── manifests: "<type> <canonical path>" lines ───────────────────────────────
load_manifest() {   # file out
    local line t p
    : > "$2"
    while IFS= read -r line || [ -n "$line" ]; do
        line="${line%$'\r'}"
        case "$line" in ""|[[:space:]]*"#"*|"#"*) continue ;; esac
        read -r t p _ <<< "$line"
        [ -n "${p:-}" ] || continue
        [ "${p#"#"}" = "$p" ] || continue
        printf '%s %s\n' "$t" "$(canonical_path "$(normalize_path "$p")")" >> "$2"
    done < "$1"
}
load_manifest "$SOURCE/pro.manifest" "$TMP/pro.txt"
load_manifest "$SOURCE/internal.manifest" "$TMP/internal.txt"
if [ "$EDITION" = "open" ] && [ ! -s "$TMP/pro.txt" ]; then
    die2 "pro.manifest has no entries; refusing to check the open edition"
fi

# ── allowlist ────────────────────────────────────────────────────────────────
AL_FILE=(); AL_RULE=(); AL_TOK=()
: > "$TMP/al-terms.tsv"
_n=0
while IFS= read -r line || [ -n "$line" ]; do
    _n=$((_n + 1))
    line="${line%$'\r'}"
    case "$line" in ""|"#"*) continue ;; esac
    IFS=$'\t' read -r f p c <<< "$line"
    bad() { die2 "allowlist line $_n: $1: $line"; }
    if [ -z "${f:-}" ] || [ -z "${p:-}" ] || [ "${c#"#"}" = "${c:-}" ] || [ -z "${c#"#"}" ]; then
        bad "expected '<file><TAB><pattern><TAB># reason (reviewer: owner)'"
    fi
    _f="${f#\*/}"
    case "$_f" in ""|*"*"*|*"?"*|*"["*) bad "file must be a literal path with at most a leading '*/'" ;; esac
    rule="open-references-pro"; tok="$p"
    case "$p" in
        rule:*)
            rule="${p#rule:}"; rule="${rule%% *}"
            tok="${p#rule:"$rule"}"; tok="${tok# }"
            case "$KNOWN_RULES" in *" $rule "*) ;; *) bad "unknown rule '$rule'" ;; esac
            case "$rule" in
                missing-visibility|symlink-in-tree|secret-pattern) bad "rule '$rule' cannot be suppressed" ;;
                pro-in-open-tree)
                    case "$f" in customer-docs/docs/skills/*.md) ;; *) bad "pro-in-open-tree is only suppressible for an exact customer-docs/docs/skills/<name>.md page" ;; esac ;;
            esac ;;
    esac
    case "$tok" in ""|"*") bad "pattern must be a specific token, not '*'" ;; esac
    [ "$rule" != "internal-term" ] || printf '%s\t%s\n' "$f" "$tok" >> "$TMP/al-terms.tsv"
    AL_FILE+=("$f"); AL_RULE+=("$rule"); AL_TOK+=("$tok")
done < "$ALLOWLIST"

allowed() {   # rule label token
    local i f
    i=0
    while [ "$i" -lt "${#AL_FILE[@]}" ]; do
        if [ "${AL_RULE[$i]}" = "$1" ] && [ "${AL_TOK[$i]}" = "$3" ]; then
            f="${AL_FILE[$i]}"
            if [ "${f#\*/}" != "$f" ]; then
                # "*/" is exactly one path component (the plugin directory)
                case "$2" in */*) [ "${2#*/}" = "${f#\*/}" ] && return 0 ;; esac
            else
                [ "$2" = "$f" ] && return 0
            fi
        fi
        i=$((i + 1))
    done
    return 1
}

# ── source mapping: compiled path (plugin-relative) -> source path ───────────
map_source() {   # rel
    local rel="$1" n
    case "$rel" in
        commands/*.md)
            n="$(basename "$rel" .md)"
            if [ -f "$SOURCE/skills/$n/SKILL.md" ]; then echo "skills/$n/SKILL.md"; return; fi
            if [ -f "$SOURCE/skills/$n.md" ]; then echo "skills/$n.md"; return; fi ;;
    esac
    [ -e "$SOURCE/$rel" ] && echo "$rel"
    return 0
}
src_note() { local s; s="$(map_source "$1")"; [ -n "$s" ] && printf ' (source: %s)' "$s"; return 0; }

# ── scan helpers: failures are fatal (exit 2), never skipped ─────────────────
list_tree() {   # dir out : paths (files and symlinks) relative to dir
    if ! ( cd "$1" && find . \( -type f -o -type l \) -print ) > "$TMP/find.raw" 2> "$TMP/find.err"; then
        die2 "cannot list $1: $(head -2 "$TMP/find.err" | tr '\n' ' ')"
    fi
    sed 's#^\./##' "$TMP/find.raw" | LC_ALL=C sort > "$2"
    [ -s "$2" ] || die2 "no files found under $1 (nothing to check)"
}
run_grep() {   # out grep-args... ; rc 0/1 ok, >=2 fatal
    local out="$1" rc=0
    shift
    grep "$@" > "$out" 2> "$TMP/grep.err" || rc=$?
    if [ "$rc" -gt 1 ]; then
        die2 "scan failed (grep rc=$rc): $(head -2 "$TMP/grep.err" | tr '\n' ' ')"
    fi
    return 0
}

# ── 1. missing-visibility ────────────────────────────────────────────────────
for b in "$SOURCE"/bundles/*.json; do
    [ -f "$b" ] || continue
    vis="$(jq -r '.visibility // empty' "$b" 2>/dev/null)" || die2 "unreadable bundle: $b"
    case "$vis" in
        open|pro) ;;
        *) emit missing-visibility "bundles/$(basename "$b")" 1 \
               "bundle has no valid visibility (open|pro); add \"visibility\": \"open\" or \"pro\"" ;;
    esac
done

# ── tree shape (fail closed on the wrong directory) ──────────────────────────
if [ -n "$TREE" ]; then
    if [ -e "$TREE/.claude-plugin" ]; then
        die2 "$TREE contains .claude-plugin: it is a single plugin, not the plugins directory (pass its parent)"
    fi
    _plugins=0
    for d in "$TREE"/*/; do
        [ -f "${d}.claude-plugin/plugin.json" ] && _plugins=$((_plugins + 1))
    done
    [ "$_plugins" -gt 0 ] || die2 "no plugin directories under $TREE (expected <plugin>/.claude-plugin/plugin.json)"
    list_tree "$TREE" "$TMP/tree.txt"
fi

# ── 2/3. pro-in-open-tree, internal-in-tree (case-insensitive) ───────────────
#   agent  agents/x.md -> exact agents/x.md        hook hooks/x.sh -> exact hooks/x.sh
#   skill  skills/x    -> exact commands/x.md, prefix skills/x/
#   ext    extensions/a/b -> prefix extensions/a/b/   cowork-skill-dir -> prefix cowork-skills/x/
match_manifest() {   # manifest listfile
    awk '
        function base(x) { sub(/.*\//, "", x); return x }
        NR == FNR {
            t = $1; p = $2; n = base(p); sub(/\.md$/, "", n)
            if (t == "agent")                       exact[tolower("agents/" n ".md")] = p
            else if (t == "hook")                   exact[tolower("hooks/" base(p))] = p
            else if (t == "skill" || t == "skill-dir") { exact[tolower("commands/" n ".md")] = p; exact[tolower("skills/" n ".md")] = p; prefix[tolower("skills/" n "/")] = p }
            else if (t == "extension-dir") { e = p; sub(/^extensions\//, "", e); prefix[tolower("extensions/" e "/")] = p }
            else if (t == "cowork-skill-dir")       prefix[tolower("cowork-skills/" n "/")] = p
            else if (t == "script")                 exact[tolower("scripts/" base(p))] = p
            next
        }
        {
            full = $0; rel = full; sub(/^[^\/]*\//, "", rel); lr = tolower(rel)
            if (lr in exact) { print full "\t" rel "\t" exact[lr]; next }
            for (k in prefix) if (index(lr, k) == 1) { print full "\t" rel "\t" prefix[k]; next }
        }
    ' "$1" "$2"
}
if [ -n "$TREE" ]; then
    if [ "$EDITION" = "open" ]; then
        match_manifest "$TMP/pro.txt" "$TMP/tree.txt" > "$TMP/pro-hits.txt"
        while IFS=$'\t' read -r full rel entry; do
            [ -n "$full" ] || continue
            emit pro-in-open-tree "$TREE/$full" 1 \
                "pro item $entry shipped in the open tree$(src_note "$rel"); remove it from this open bundle or reclassify it in pro.manifest"
        done < "$TMP/pro-hits.txt"
    fi
    match_manifest "$TMP/internal.txt" "$TMP/tree.txt" > "$TMP/internal-hits.txt"
    while IFS=$'\t' read -r full rel entry; do
        [ -n "$full" ] || continue
        allowed internal-in-tree "$full" "$entry" && continue
        emit internal-in-tree "$TREE/$full" 1 \
            "internal item $entry shipped in the $EDITION tree$(src_note "$rel"); remove it from the bundle or promote it in internal.manifest"
    done < "$TMP/internal-hits.txt"
fi

# ── symlink-in-tree (both trees): a link can smuggle a pro or denylisted file ──
check_symlinks() {   # dir targ
    local dir="$1" targ="$2" rel target lt
    if ! ( cd "$dir" && find . -type l -print ) > "$TMP/links.raw" 2> "$TMP/find.err"; then
        die2 "cannot list symlinks in $dir"
    fi
    while IFS= read -r rel; do
        [ -n "$rel" ] || continue
        rel="${rel#./}"
        target="$(readlink "$dir/$rel")" || die2 "cannot read symlink $dir/$rel"
        emit symlink-in-tree "$targ/$rel" 1 \
            "symlink to '$target'; replace it with a regular file or remove it (links can carry pro or denylisted content)"
        if [ "$EDITION" = "open" ]; then
            lt="$target"
            while [ "${lt#../}" != "$lt" ]; do lt="${lt#../}"; done
            printf 'link/%s\n' "$(canonical_path "$lt")" > "$TMP/link-target.txt"
            match_manifest "$TMP/pro.txt" "$TMP/link-target.txt" > "$TMP/link-hits.txt"
            if [ -s "$TMP/link-hits.txt" ]; then
                emit pro-in-open-tree "$targ/$rel" 1 "symlink target '$target' is a pro item; remove the link"
            fi
        fi
    done < "$TMP/links.raw"
}
[ -z "$TREE" ] || check_symlinks "$TREE" "$TREE"

# ── 4. open-references-pro ───────────────────────────────────────────────────
PAGE_SKIP="$TMP/page-skip.txt"; : > "$PAGE_SKIP"
scan_refs() {   # dir label-prefix skip-file registry-exact(1|0)
    local dir="$1" prefix="$2" skip="$3" regx="${4:-0}" t p n hn token kind spec hit file line rest label rel esc
    while read -r t p; do
        n="$(basename "$p" .md)"
        case "$t" in
            agent) set -- "agents/$n.md|F" ;;
            skill|skill-dir) set -- "skills/$n/|F" "commands/$n.md|F" "../$n/|F" "/$n|S" ;;
            hook) set -- "hooks/$(basename "$p")|F" "$(basename "$p")|W" ;;
            # pack ids as users type them: <domain>/<pack> (also /<rule>) and <domain>-<pack>
            extension-dir) e="${p#extensions/}"; set -- "$p|E" "$e|B" "${e//\//-}|P" ;;
            *) continue ;;
        esac
        # Hyphenated names are distinctive enough to match bare (model-policy keys,
        # tables); single words such as "consulting" are only matched as /slash.
        case "$t" in
            hook) hn="$(basename "$p" .sh)"; case "$hn" in *-*) set -- "$@" "$hn|B" ;; esac ;;
            agent|skill|skill-dir) case "$n" in *-*) set -- "$@" "$n|B" ;; esac ;;
        esac
        for spec in "$@"; do
            token="${spec%|*}"; kind="${spec##*|}"
            case "$kind" in
                F) run_grep "$TMP/hits.txt" -rnaiF -e "$token" "$dir" ;;
                B) run_grep "$TMP/hits.txt" -rnaiE \
                       -e "(^|[^A-Za-z0-9_./-])$token([^A-Za-z0-9_-]|\$)" "$dir" ;;
                W) esc="$(printf '%s' "$token" | sed 's/[.]/\\./g')"
                   run_grep "$TMP/hits.txt" -rnaiE \
                       -e "(^|[^A-Za-z0-9_./-])$esc([^A-Za-z0-9_-]|\$)" "$dir" ;;
                E) esc="$(printf '%s' "$token" | sed 's/[.]/\\./g')"
                   run_grep "$TMP/hits.txt" -rnaiE -e "$esc([^A-Za-z0-9_-]|\$)" "$dir" ;;
                # P: like B, but a preceding "/" is allowed (evidence dirs: .claude/extensions/<a>-<b>/)
                P) run_grep "$TMP/hits.txt" -rnaiE \
                       -e "(^|[^A-Za-z0-9_.-])$token([^A-Za-z0-9_-]|\$)" "$dir" ;;
                S) run_grep "$TMP/hits.txt" -rnaiE \
                       -e "(^|[^A-Za-z0-9_./-])/$n([^A-Za-z0-9_-]|\$)" "$dir" ;;
            esac
            while IFS= read -r hit; do
                [ -n "$hit" ] || continue
                file="${hit%%:*}"; rest="${hit#*:}"; line="${rest%%:*}"
                rel="${file#"$dir"/}"
                # the compiled <plugin>/.claude/registry.json is checked structurally below,
                # by exact path only; every other registry.json is scanned like any file
                if [ "$regx" = "1" ]; then
                    case "$rel" in */.claude/registry.json) [ "${rel%%/*}/.claude/registry.json" = "$rel" ] && continue ;; esac
                fi
                # exact-path skip: a pro skill's own page is reported once, not scanned
                if [ -n "$skip" ] && grep -qxF -- "$rel" "$skip"; then continue; fi
                label="$prefix$rel"
                allowed open-references-pro "$label" "$token" && continue
                emit open-references-pro "${dir}/$rel" "$line" \
                    "mentions pro item '$token'$([ -n "$prefix" ] || src_note "${rel#*/}"); make the text generic or add '<file><TAB>$token<TAB># reason (reviewer: owner)' to the allowlist"
            done < "$TMP/hits.txt"
        done
    done < "$TMP/pro.txt"
}

check_customer_pages() {   # lists pro skill pages; fills PAGE_SKIP with exact page paths
    local t p n rel
    while read -r t p; do
        case "$t" in skill|skill-dir) ;; *) continue ;; esac
        n="$(basename "$p" .md)"
        # every file with this page name, anywhere in the tree (case-insensitive)
        grep -iE "(^|/)$(printf '%s' "$n" | sed 's/[.]/\\./g')\\.md\$" "$TMP/customer.txt" > "$TMP/pages.txt" || true
        while IFS= read -r rel; do
            [ -n "$rel" ] || continue
            if [ "$rel" = "docs/skills/$n.md" ]; then
                echo "$rel" >> "$PAGE_SKIP"
                allowed pro-in-open-tree "customer-docs/$rel" "$p" && continue
                emit pro-in-open-tree "$CUSTOMER/$rel" 1 \
                    "per-skill page for pro item $p is in the open customer docs; omit it when assembling the open docs tree"
            else
                emit pro-in-open-tree "$CUSTOMER/$rel" 1 \
                    "page named for pro item $p at an unexpected path; remove it from the open customer docs"
            fi
        done < "$TMP/pages.txt"
    done < "$TMP/pro.txt"
}

# Compiled <plugin>/.claude/registry.json: parsed (not skipped). Any entry whose
# name, path or source is a pro item is a pro-in-open-tree finding. Unparseable
# registry files fail closed.
check_registries() {
    local reg rel names pro n t p
    for reg in "$TREE"/*/.claude/registry.json; do
        [ -f "$reg" ] || continue
        rel="${reg#"$TREE"/}"
        if ! jq -r '[.. | strings] | .[]' "$reg" > "$TMP/reg-strings.txt" 2> "$TMP/reg.err"; then
            die2 "cannot parse $reg: $(head -1 "$TMP/reg.err")"
        fi
        while read -r t p; do
            n="$(basename "$p" .md)"
            case "$t" in agent|skill|skill-dir|hook|extension-dir) ;; *) continue ;; esac
            if grep -qixF -e "$n" -e "$p" -e "$p/" -e "$n.md" -e "skills/$n" -e "agents/$n.md" "$TMP/reg-strings.txt"; then
                emit pro-in-open-tree "$TREE/$rel" 1 \
                    "registry lists pro item $p; regenerate the plugin registry from the open bundle or remove the entry"
            fi
        done < "$TMP/pro.txt"
    done
}

if [ -n "$CUSTOMER" ]; then
    list_tree "$CUSTOMER" "$TMP/customer.txt"
    check_symlinks "$CUSTOMER" "$CUSTOMER"
fi
if [ "$EDITION" = "open" ]; then
    [ -z "$TREE" ] || scan_refs "$TREE" "" "" 1
    [ -z "$TREE" ] || check_registries
    if [ -n "$CUSTOMER" ]; then
        check_customer_pages
        scan_refs "$CUSTOMER" "customer-docs/" "$PAGE_SKIP" 0
    fi
fi

# ── 5. denylisted-path (+ ee/ segment) ───────────────────────────────────────
# Denylist semantics follow export/check-denylist.sh: '*' (and '**') match any
# characters including '/', a trailing '/' means the directory and everything in
# it, matching ignores case.
deny_paths() {   # list-file label-prefix tree-arg apply-denylist(1|0)
    local listfile="$1" prefix="$2" targ="$3" apply="$4" line entry re path
    run_grep "$TMP/ee-hits.txt" -E '(^|/)ee/' "$listfile"
    while IFS= read -r path; do
        [ -n "$path" ] || continue
        allowed denylisted-path "$prefix$path" "ee/" && continue
        emit denylisted-path "$targ/$path" 1 "path has an ee/ segment (enterprise-only); remove it from the $EDITION tree"
    done < "$TMP/ee-hits.txt"
    [ "$apply" = "1" ] || return 0
    while IFS= read -r line || [ -n "$line" ]; do
        line="${line%$'\r'}"
        line="${line#"${line%%[![:space:]]*}"}"; line="${line%"${line##*[![:space:]]}"}"
        case "$line" in ""|"#"*) continue ;; esac
        entry="$line"
        re="$(printf '%s' "${entry%/}" | tr '[:upper:]' '[:lower:]' | sed -e 's/[][\.^$+?(){}|]/\\&/g' -e 's/\*\**/.*/g')"
        if [ "${entry%/}" != "$entry" ]; then re="^($re)(/.*)?\$"; else re="^$re\$"; fi
        # match against the plugin-relative path (first component is the plugin name)
        RE="$re" awk '{ r = $0; sub(/^[^\/]*\//, "", r); if (tolower(r) ~ ENVIRON["RE"]) print $0 }' "$listfile" > "$TMP/deny-hits.txt"
        while IFS= read -r path; do
            [ -n "$path" ] || continue
            allowed denylisted-path "$prefix$path" "$entry" && continue
            emit denylisted-path "$targ/$path" 1 \
                "path matches export denylist entry '$entry'$(src_note "${path#*/}"); remove it from the $EDITION tree or fix the bundle that ships it"
        done < "$TMP/deny-hits.txt"
    done < "$DENYLIST"
}
[ -z "$TREE" ] || deny_paths "$TMP/tree.txt" "" "$TREE" 1
[ -z "$CUSTOMER" ] || deny_paths "$TMP/customer.txt" "customer-docs/" "$CUSTOMER" 0

# ── 6. internal-term (open) and secret-pattern (open, pro) ───────────────────
# python3 does the Unicode normalisation; any failure is fatal (exit 2), never skipped.
term_scan() {   # mode dir label-prefix tree-arg
    local mode="$1" dir="$2" prefix="$3" targ="$4" rc=0 r f l d
    if [ "$mode" = "terms" ]; then
        python3 -I "$TERM_SCAN" --mode terms --terms "$TERMS" --allow "$TMP/al-terms.tsv" --prefix "$prefix" "$dir" > "$TMP/scan.out" 2> "$TMP/scan.err" || rc=$?
    else
        python3 -I "$TERM_SCAN" --mode secrets --prefix "$prefix" "$dir" > "$TMP/scan.out" 2> "$TMP/scan.err" || rc=$?
    fi
    [ "$rc" -eq 0 ] || die2 "$mode scan failed (rc=$rc): $(head -2 "$TMP/scan.err" | tr '\n' ' ')"
    while IFS=$'\t' read -r r f l d; do
        [ -n "$r" ] || continue
        case "$r" in
            internal-term) emit internal-term "$targ/$f" "$l" "$d; make the text generic, or add '<file><TAB>rule:internal-term <exact phrase><TAB># reason (reviewer: owner)' to the allowlist" ;;
            *) emit secret-pattern "$targ/$f" "$l" "$d; remove the credential and rotate it, or use a placeholder such as sk-ant-..." ;;
        esac
    done < "$TMP/scan.out"
}
if [ -n "$TREE" ]; then
    [ "$EDITION" != "open" ] || term_scan terms "$TREE" "" "$TREE"
    term_scan secrets "$TREE" "" "$TREE"
fi
if [ -n "$CUSTOMER" ]; then
    [ "$EDITION" != "open" ] || term_scan terms "$CUSTOMER" "customer-docs/" "$CUSTOMER"
    term_scan secrets "$CUSTOMER" "customer-docs/" "$CUSTOMER"
fi

echo "$FINDINGS findings"
[ "$FINDINGS" -eq 0 ] || exit 1
exit 0
