#!/usr/bin/env bash
# render-html-index.sh — Refresh .claude/html-index.html for the current project.
#
# Wraps render-html-index.py. Idempotent — safe to call after every skill output.
# Quiet on success when CLAUDE_HTML_QUIET=1 (used by the post-html-render hook).
#
# Usage:
#   render-html-index.sh [project_dir]

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="$SCRIPT_DIR/render-html-index.py"

if [ ! -f "$PY" ]; then
    echo "render-html-index.sh: missing render-html-index.py at $PY" >&2
    exit 1
fi

if ! command -v python3 >/dev/null 2>&1; then
    [ "${CLAUDE_HTML_QUIET:-0}" = "1" ] || echo "render-html-index.sh: python3 not found, skipping" >&2
    exit 1
fi

if [ "${CLAUDE_HTML_QUIET:-0}" = "1" ]; then
    python3 "$PY" "$@" >/dev/null 2>&1
else
    python3 "$PY" "$@"
fi
