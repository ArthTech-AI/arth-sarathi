# Ship a scoped change from Codex

Read the full `references/arth-source.md` procedure and `references/codex-runtime.md`.
Preserve explicit invocation, advisory revert-check, selected staging, generated message
visibility, feature-branch guard, authorized commit/push/PR sequence, template and final
links. `$ship` remains the explicit path without running QA itself; prose "ship it"
continues to use the QA-backed `$pr` workflow. Existing authorization carries forward.

Before staging run `python3 <this-skill>/scripts/shipping.py --project <root> preflight`.
For toolkit projects (tests/run.sh exists), this requires a fresh native verification
receipt bound to HEAD, index and working source, finished less than thirty minutes ago. A legacy `.claude/.precheck-passed`
marker alone does not prove Codex checks passed. If missing/stale/failed, run `$precheck`
when authorized, then rerun the helper; never invent that Claude marker or skip the gate.
Run all required checks configured by the actual project, not a replacement trivial test.
For other projects the helper reports no toolkit precheck requirement; do not claim tests
ran. Recheck relevant source/HEAD changes before relying on a preflight result.

Use actual git/gh commands and observed results. Preserve unrelated changes, secrets and
authored messages. Use real commit attribution: do not copy the source's Claude model
co-author or "Generated with Claude Code" footer into a Codex-authored change. Use project
policy for attribution without inventing a model/version. Read actual PR templates and
base branch, verify remote/head and returned PR identity. Creating or updating a PR is
not merging it. An unavailable authenticated remote leaves publication incomplete;
report the completed local actions and exact missing step. Do not commit state receipts
or logs as product changes. Preserve the source's commit hygiene and revert-check outcomes.
