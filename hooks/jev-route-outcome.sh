#!/usr/bin/env bash
# Compatibility shim for one release (removed in 1.2.0), source only: it is not
# in hook-defs.json, so it is never compiled. A symlink install that synced
# before the rename still points its settings.json hook entry at this path; the
# hook input arrives on stdin and is passed through unchanged.
_self="${BASH_SOURCE[0]}"
# Follow symlinks so a linked install finds the target next to the real file.
while [ -L "$_self" ]; do
    _link="$(readlink "$_self")"
    case "$_link" in /*) _self="$_link" ;; *) _self="$(dirname "$_self")/$_link" ;; esac
done
exec bash "$(cd "$(dirname "$_self")" && pwd -P)/decisions-route-outcome.sh" "$@"
