#!/usr/bin/env bash
# Compatibility shim for one release (removed in 1.2.0): this file's old name
# still appears in user-overridden skills and symlink installs. It runs the
# renamed wrapper that sits next to it, with the same arguments, stdin, stdout
# and exit code.
_self="${BASH_SOURCE[0]}"
# Follow symlinks so a linked install finds the target next to the real file.
while [ -L "$_self" ]; do
    _link="$(readlink "$_self")"
    case "$_link" in /*) _self="$_link" ;; *) _self="$(dirname "$_self")/$_link" ;; esac
done
exec bash "$(cd "$(dirname "$_self")" && pwd -P)/decisions-state.sh" "$@"
