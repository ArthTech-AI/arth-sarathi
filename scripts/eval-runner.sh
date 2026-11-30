#!/usr/bin/env bash
# eval-runner.sh — the /eval engine: preflight, matrix runner, journal, report.
#
# Opt-in ONLY. Never sourced or invoked by hooks/, install.sh, compiler.sh, or
# skills/_lib (N5) — enforced by tests/suites/mechanical/65. The user-facing
# surface is the /eval skill; this wrapper is its mechanical arm.
#
# Usage:
#   eval-runner.sh preflight --set <name> --arms <csv> [--reps N] [--ceiling USD] [--json]
#   eval-runner.sh run       --set <name> --arms <csv> [--reps N] --ceiling USD
#                            [--dry-run] [--resume RUN_ID] [--attempts PATH]
#   eval-runner.sh regrade   --run RUN_ID [--cell CELL_ID] [--sut PATH_OR_URL]
#   eval-runner.sh status    [--run RUN_ID]
#   eval-runner.sh report    [--run RUN_ID] [--json]
#   eval-runner.sh scaffold  --id <task-id> --goal-file <path> [--source REF]
#
# Contracts (build-plan.md §3-W3):
#   * preflight validates everything, installs nothing; the spend gate is the
#     LAST step and --ceiling is a hard abort threshold stamped into the run
#     record.
#   * arms are validated against fresh conformance passes — an unprobed or
#     probe-failed model is refused with the exact probe command.
#   * --dry-run estimates cost with zero API calls, zero checkouts, zero
#     journal writes (and builds no grading environment or baseline).
#   * pass/fail is deterministic (graders + hidden tests); NO LLM judge.
#     ruff/mypy/pytest/tsc/jest commands are graded DIFFERENTIALLY — no NEW
#     failures versus a cached baseline at base_sha, inside the set's
#     prepared grading environment (grader_setup → ~/.arthai/eval/envs/).
#     Preflight step 6 builds both; a grader that cannot run is a refusal.
#   * regrade re-grades finished cells from their persisted diffs and APPENDS
#     a `regrade` record — a cell record is never rewritten; report/compare
#     read the latest regrade verdict and say so.
#   * each terminal cell additionally emits a privacy-preserving Evaluation
#     Attempt v1 record to attempts.jsonl (raw goals/prompts are hashed, not
#     exported), for optional Intelligence/Router ingestion.
#   * no new environment variables — everything is a flag (N1).
#
# Exit codes:
#   0  success
#   1  preflight refusal / run failure
#   2  usage error (unknown subcommand, unknown set/arm, bad flag)
#   3  missing dependency (python3 or PyYAML)

set -uo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$(dirname "${BASH_SOURCE[0]}")/lib/eval_runner.py"

[ -f "$PY" ] || { echo "eval-runner.sh: missing $PY" >&2; exit 3; }
command -v python3 >/dev/null 2>&1 || { echo "eval-runner.sh: python3 not found" >&2; exit 3; }
python3 -c 'import yaml' 2>/dev/null || {
  echo "eval-runner.sh: PyYAML missing. Fix: python3 -m pip install pyyaml" >&2; exit 3; }

exec python3 "$PY" --repo-root "$REPO_DIR" "$@"
