#!/usr/bin/env bash
# eval-annotate.sh — auxiliary Arth Decisions annotations for /eval (decisions-gates E5, #574).
#
# Opt-in ONLY. Never sourced or invoked by hooks/, install.sh, compiler.sh or
# skills/_lib (N5) — enforced by tests/suites/mechanical/75. Annotations are
# a SEPARATE file that `/eval report --annotations <file>` prints as its own
# section; the journal, the attempts stream and pass/fail never read them.
#
# Usage:
#   eval-annotate.sh markers       --run RUN_ID [--out FILE]
#   eval-annotate.sh failures      --run RUN_ID [--out FILE]
#   eval-annotate.sh scaffold-leak --goal-file FILE | --task-id ID
#   eval-annotate.sh judge         --run RUN_ID [--judge-dir DIR] [--out FILE] [--rater-id ID]
#
# Refusal rule: a run whose config arm includes `decisions` gets NO annotations
# (exit 1, nothing written) — Arth Decisions never annotates work Arth Decisions steered.
#
# Exit codes: 0 ok · 1 refusal · 2 usage error · 3 wrapper answered nothing
#             (python3 / PyYAML missing → 3, as eval-runner.sh)

set -uo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$(dirname "${BASH_SOURCE[0]}")/lib/eval_annotate.py"

[ -f "$PY" ] || { echo "eval-annotate.sh: missing $PY" >&2; exit 3; }
command -v python3 >/dev/null 2>&1 || { echo "eval-annotate.sh: python3 not found" >&2; exit 3; }
python3 -c 'import yaml' 2>/dev/null || {
  echo "eval-annotate.sh: PyYAML missing. Fix: python3 -m pip install pyyaml" >&2; exit 3; }

exec python3 "$PY" --repo-root "$REPO_DIR" "$@"
