#!/usr/bin/env bash
# render-html.sh — Convert a single markdown output into a polished HTML sibling.
#
# Wraps render-html.py for skills, hooks, and CLI use. Quiet on success
# (prints the output path); never aborts the caller on render failure.
#
# Usage:
#   render-html.sh <input.md> [output.html]
#
# Returns:
#   0 on success
#   2 on bad arguments
#   1 on any render failure (logged to stderr, suppressed when CLAUDE_HTML_QUIET=1)

set -uo pipefail

if [ $# -lt 1 ]; then
    echo "usage: render-html.sh <input.md> [output.html]" >&2
    exit 2
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="$SCRIPT_DIR/render-html.py"

if [ ! -f "$PY" ]; then
    echo "render-html.sh: missing render-html.py at $PY" >&2
    exit 1
fi

if ! command -v python3 >/dev/null 2>&1; then
    [ "${CLAUDE_HTML_QUIET:-0}" = "1" ] || echo "render-html.sh: python3 not found, skipping HTML render" >&2
    exit 1
fi

if [ "${CLAUDE_HTML_QUIET:-0}" = "1" ]; then
    python3 "$PY" "$@" >/dev/null 2>&1
else
    python3 "$PY" "$@"
fi
