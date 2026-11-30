#!/usr/bin/env bash
# judge-lane.sh — the rung-3 judge lane: blind pairwise packets, verdict
# collection, and the 0.8 human-agreement calibration gate.
#
# Opt-in ONLY. Never sourced or invoked by hooks/, install.sh, compiler.sh,
# or skills/_lib (N5) — enforced by tests/suites/mechanical/67. The judge
# lane is a SEPARATE report axis: `/eval report --chain` shows a judge
# column only when `calibrate` has written a calibrated record, and it is
# never blended into pass rate.
#
# Usage:
#   judge-lane.sh packets   --run RUN_ID [--seed N] [--calibration N]
#   judge-lane.sh collect   --run RUN_ID --verdicts FILE
#   judge-lane.sh calibrate --run RUN_ID --judge-id <model>@YYYY-MM-DD
#
# Contracts (build-plan.md §3-W3 judge lane; tracker #520 step 8):
#   * pairwise + blind: arm identity is stripped and A/B order is randomized
#     by a seeded RNG recorded in every packet (keys/ restores identity at
#     collect time — never shown to a rater).
#   * cross-family only: a judge model never rates its own family's output.
#   * calibration gate: below 0.8 judge-vs-human agreement on the
#     calibration subset, judge-lane columns are REFUSED, never emitted.
#   * no LLM is invoked here — verdicts are ingested files; judging is a
#     human-run step at study time.
#   * no new environment variables — everything is a flag (N1).
#
# Exit codes:
#   0  success
#   1  refusal (uncalibrated / same-family / thin data)
#   2  usage error
#   3  missing dependency (python3 or PyYAML)

set -uo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$(dirname "${BASH_SOURCE[0]}")/lib/judge_lane.py"

[ -f "$PY" ] || { echo "judge-lane.sh: missing $PY" >&2; exit 3; }
command -v python3 >/dev/null 2>&1 || { echo "judge-lane.sh: python3 not found" >&2; exit 3; }
python3 -c 'import yaml' 2>/dev/null || {
  echo "judge-lane.sh: PyYAML missing. Fix: python3 -m pip install pyyaml" >&2; exit 3; }

exec python3 "$PY" --repo-root "$REPO_DIR" "$@"
