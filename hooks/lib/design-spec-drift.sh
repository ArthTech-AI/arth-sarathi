#!/usr/bin/env bash
# hooks/lib/design-spec-drift.sh — Shared helper for design-spec drift detection.
#
# LIBRARY — source this file; do NOT execute it directly.
#
# Exposes two functions:
#
#   compute_prd_body_hash <feature-name> <specs-dir>
#     Computes and prints the SHA-256 body hash of the PRD for <feature>.
#     Reads:  <specs-dir>/<feature>.md
#     Prints: hex SHA-256 string to stdout
#     Exit 0: success
#     Exit 1: PRD file missing
#
#   compare_prd_hash <feature-name> <specs-dir>
#     Compares the current PRD body hash against the prd_hash recorded in the
#     design spec (<specs-dir>/<feature>-design.html frontmatter).
#     Exit 0: hashes match — design spec is in sync with PRD
#     Exit 1: hash mismatch — PRD has drifted; design spec is stale
#     Exit 2: PRD file missing
#     Exit 3: design spec missing
#     Exit 4: design spec has no prd_hash field (malformed frontmatter)
#     On exit 1: writes a 3-line diagnostic to stderr.
#
# Body normalization (canonical — MUST match hooks/spec-drift-check.sh lines 50-59):
#   body = re.sub(r'^---\s*\n.*?\n---\s*\n', '', content, count=1, flags=re.DOTALL)
#   body = ' '.join(body.split())
#   hashlib.sha256(body.encode()).hexdigest()
#
# Usage:
#   source hooks/lib/design-spec-drift.sh
#   compare_prd_hash "my-feature" ".claude/specs"
#   compute_prd_body_hash "my-feature" ".claude/specs"
#
# NOTE: This file must NOT contain set -euo pipefail at the top level — doing so
# would clobber the caller's errexit/nounset/pipefail state.  All error handling
# is done with explicit `return N` and `local` variables.

# Guard against double-sourcing
if [ -n "${_DESIGN_SPEC_DRIFT_LOADED:-}" ]; then
    return 0
fi
_DESIGN_SPEC_DRIFT_LOADED=1

# ---------------------------------------------------------------------------
# compute_prd_body_hash <feature-name> <specs-dir>
#
# Prints the SHA-256 body hash of <specs-dir>/<feature>.md to stdout.
# ---------------------------------------------------------------------------
compute_prd_body_hash() {
    local feature="$1"
    local specs_dir="$2"
    local prd_path="${specs_dir}/${feature}.md"

    if [ ! -f "$prd_path" ]; then
        return 1
    fi

    # Use a temp file to avoid shell-interpolation attacks on file content
    # (single-quotes, backslashes, etc. in the PRD body would break inline -c).
    local _tmp
    _tmp=$(mktemp) || return 1

    # Copy the PRD content to temp file so python3 reads it via open(), not shell
    # interpolation.  The cat avoids any race with concurrent writes.
    cat "$prd_path" > "$_tmp" 2>/dev/null
    local _rc=$?
    if [ "$_rc" -ne 0 ]; then
        rm -f "$_tmp"
        return 1
    fi

    local _hash
    _hash=$(python3 -c "
import re, hashlib, sys
with open(sys.argv[1]) as f:
    content = f.read()
# Strip frontmatter — canonical normalization, matches spec-drift-check.sh lines 50-59
body = re.sub(r'^---\s*\n.*?\n---\s*\n', '', content, count=1, flags=re.DOTALL)
# Normalize whitespace
body = ' '.join(body.split())
print(hashlib.sha256(body.encode()).hexdigest())
" "$_tmp" 2>/dev/null)
    local _py_rc=$?
    rm -f "$_tmp"

    if [ "$_py_rc" -ne 0 ] || [ -z "$_hash" ]; then
        return 1
    fi

    printf '%s\n' "$_hash"
    return 0
}

# ---------------------------------------------------------------------------
# compare_prd_hash <feature-name> <specs-dir>
#
# Compares the current PRD body hash to the prd_hash stored in the design spec.
# ---------------------------------------------------------------------------
compare_prd_hash() {
    local feature="$1"
    local specs_dir="$2"
    local prd_path="${specs_dir}/${feature}.md"
    local design_path="${specs_dir}/${feature}-design.html"

    # --- Guard: PRD must exist ---
    if [ ! -f "$prd_path" ]; then
        return 2
    fi

    # --- Guard: design spec must exist ---
    if [ ! -f "$design_path" ]; then
        return 3
    fi

    # --- Compute current PRD body hash ---
    local current_hash
    current_hash=$(compute_prd_body_hash "$feature" "$specs_dir")
    local _hash_rc=$?
    if [ "$_hash_rc" -ne 0 ] || [ -z "$current_hash" ]; then
        # If we can't compute the hash something is wrong — treat as missing PRD
        return 2
    fi

    # --- Extract prd_hash from design spec frontmatter ---
    local _tmp_design
    _tmp_design=$(mktemp) || return 4
    cat "$design_path" > "$_tmp_design" 2>/dev/null

    local recorded_hash
    recorded_hash=$(python3 -c "
import re, sys
with open(sys.argv[1]) as f:
    content = f.read()
match = re.match(r'^---\s*\n(.*?)\n---', content, re.DOTALL)
if not match:
    sys.exit(1)
for line in match.group(1).split('\n'):
    if line.strip().startswith('prd_hash:'):
        val = line.split(':', 1)[1].strip()
        print(val)
        sys.exit(0)
# prd_hash key absent
sys.exit(2)
" "$_tmp_design" 2>/dev/null)
    local _py_rc=$?
    rm -f "$_tmp_design"

    if [ "$_py_rc" -eq 2 ] || [ -z "$recorded_hash" ]; then
        # prd_hash field absent — malformed design spec
        return 4
    fi

    if [ "$_py_rc" -ne 0 ]; then
        # Frontmatter parse failed — treat as malformed
        return 4
    fi

    # --- Compare ---
    if [ "$current_hash" = "$recorded_hash" ]; then
        return 0
    fi

    # Mismatch — emit 3-line diagnostic to stderr
    cat >&2 <<EOF
Design spec drifted: PRD hash ${current_hash} | recorded ${recorded_hash}
Source: ${prd_path}
Fix:    /planning ${feature} --design-spec-only  (v1)  or  --sync  (v1.1+)
EOF
    return 1
}
