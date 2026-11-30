#!/usr/bin/env bash
# git-survival.sh — rung-1 git-survival computation (W3).
#
# Fraction of the lines a session wrote that still survive in HEAD after N
# days, attributed via `git blame`. Read-only over git history; the only
# write is the optional --record append to ~/.arthai/survival/git-survival.jsonl.
#
# Opt-in ONLY. Never sourced or invoked by hooks/, install.sh, compiler.sh,
# or skills/_lib (N5) — same posture as provider-registry.sh.
#
# Usage:
#   git-survival.sh --repo <dir> --range main..tip [--days 7] [--record]
#   git-survival.sh --repo <dir> --commits <sha,sha> [--session-id ID]
#
# Exit codes:
#   0  success
#   1  computation error (bad repo / unresolvable range)
#   2  usage error
#   3  missing dependency (python3 or git)

set -uo pipefail

PY="$(dirname "${BASH_SOURCE[0]}")/lib/git_survival.py"

[ -f "$PY" ] || { echo "git-survival.sh: missing $PY" >&2; exit 3; }
command -v python3 >/dev/null 2>&1 || { echo "git-survival.sh: python3 not found" >&2; exit 3; }
command -v git >/dev/null 2>&1 || { echo "git-survival.sh: git not found" >&2; exit 3; }

exec python3 "$PY" "$@"
