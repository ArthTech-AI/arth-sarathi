#!/usr/bin/env bash
# Explicit transport for the append-only /eval evidence stream. It never runs
# automatically and has no environment-variable configuration surface.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$REPO_DIR/scripts/lib/eval_evidence_import.py" "$@"
