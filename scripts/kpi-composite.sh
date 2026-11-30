#!/usr/bin/env bash
# kpi-composite.sh — rung-1 KPI composite: READ-ONLY client over the
# arth-intelligence HTTP API + local ledgers (W3 / N3).
#
# Renders the §5 composite (cost-per-passing-task primary; quality is a gate,
# never traded against cost) from:
#   * GET /api/health + /api/sessions on the intelligence engine
#     (ARTH_ENGINE_URL → OTEL_EXPORTER_OTLP_ENDPOINT when :4319 → :4319)
#   * ~/.arthai/costs/effective-cost.jsonl   (descriptor-priced, W2 #525)
#   * ~/.arthai/survival/git-survival.jsonl  (git-survival.sh --record)
#
# READ-ONLY: GET is the only HTTP verb; zero file writes — report to stdout.
# Fail-open: engine down → "intelligence unreachable — showing
# local-ledger-only view" and the local view renders anyway (exit 0).
#
# Opt-in ONLY. Never sourced or invoked by hooks/, install.sh, compiler.sh,
# or skills/_lib (N5) — same posture as provider-registry.sh.
#
# Usage:
#   kpi-composite.sh                render the composite report
#   kpi-composite.sh --json        raw composite as JSON
#   kpi-composite.sh --fixture <dir>  canned API responses (tests)
#
# Exit codes: 0 success (including fail-open) · 2 usage · 3 missing dependency

set -uo pipefail

PY="$(dirname "${BASH_SOURCE[0]}")/lib/kpi_composite.py"

[ -f "$PY" ] || { echo "kpi-composite.sh: missing $PY" >&2; exit 3; }
command -v python3 >/dev/null 2>&1 || { echo "kpi-composite.sh: python3 not found" >&2; exit 3; }

exec python3 "$PY" "$@"
