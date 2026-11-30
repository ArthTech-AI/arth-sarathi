#!/usr/bin/env bash
# path-canon.sh — path normalisation shared by compiler.sh (edition filter) and
# scripts/check-visibility.sh, so both canonicalise paths identically.
# Source this file; it defines functions only and has no side effects.

# Normalise a path: strip CR, surrounding whitespace and trailing slashes.
normalize_path() {
    local p="${1%$'\r'}"
    p="${p#"${p%%[![:space:]]*}"}"
    p="${p%"${p##*[![:space:]]}"}"
    while [ "${p%/}" != "$p" ]; do p="${p%/}"; done
    printf '%s' "$p"
}

# Canonical form of a bundle-resolved path: strip leading ./, collapse //,
# drop inner /./ and trailing /. and /.
canonical_path() {
    # The replacement is held in a variable: a literal "\/" replacement keeps the
    # backslash under bash 3.2 (macOS /bin/bash), turning a//b into a\/b.
    local p="$1" prev="" sl="/"
    while [ "$p" != "$prev" ]; do
        prev="$p"
        while [ "${p#./}" != "$p" ]; do p="${p#./}"; done
        while [ "${p//\/\//$sl}" != "$p" ]; do p="${p//\/\//$sl}"; done
        p="${p//\/.\//$sl}"
        [ "${p%/.}" != "$p" ] && p="${p%/.}"
        [ "${p%/}" != "$p" ] && p="${p%/}"
    done
    printf '%s' "$p"
}
