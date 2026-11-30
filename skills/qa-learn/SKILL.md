---
name: qa-learn
description: "Review QA knowledge base stats, prune stale entries, show learning metrics. Usage: /qa-learn [prune]"
user-invocable: true
arguments: "<command>"
priority: 55
---

# QA Learning Review

Review the self-improving QA system's accumulated knowledge.

## Default: Show Stats

Read and summarize the QA knowledge base:

1. **Incidents**: Count files in `.claude/qa-knowledge/incidents/`. Show covered vs uncovered.
2. **Promoted tests**: Count files in `.claude/qa-knowledge/promoted-tests/`. List test file paths. These are produced by `/qa` Step 10b — when a generated scenario catches a real bug, the user is offered promotion and `qa-test-promoter` writes the test + provenance file. A count of 0 means no promotion has been approved yet (non-interactive runs never auto-promote).
3. **Bug patterns**: Count patterns in `.claude/qa-knowledge/bug-patterns.md`.
4. **Coverage gaps**: Count gaps in `.claude/qa-knowledge/coverage-gaps.md`.
5. **Challenger log**: Count entries in `.claude/qa-knowledge/challenger-log.md`. Show hit rate (attacks that found issues / total attacks).
6. **Arth Decisions decisions** (only when the decision layer is on — `bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions.sh" status` returns `shadow` or `enforce`; `off` ⇒ skip the row, print nothing): run `bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions.sh" stats` and summarise the per-question × backend table — rows, rows with outcomes, agreement (shadow), precision at the fitted threshold, and the one-line recommendation (`ready to enforce` / `keep shadow: n=<x>/100` / `reverted` / `drop`). Rows live in `.claude/qa-knowledge/decisions.jsonl`; flipping a gate to enforce is the weekly owner review in `docs/guides/decisions-architecture.md`, never something this skill does.

Present as a structured table:

| Metric | Count | Details |
|--------|-------|---------|
| Incidents (uncovered) | N | {list titles} |
| Incidents (covered) | N | {list titles} |
| Promoted tests | N | {list file paths} |
| Bug patterns | N | |
| Coverage gaps | N | |
| Challenger attacks (total) | N | |
| Challenger hit rate | X% | {found issues / total} |
| Arth Decisions decisions | N rows | {per question: backend · precision@fitted · recommendation} — only when `decisions.sh status` ≠ off |

## `/qa-learn prune`

Remove stale entries:
1. Incidents with `status: covered` older than 30 days -> archive or delete
2. Promoted tests whose source test file no longer exists -> remove provenance
3. Coverage gaps that now have test coverage -> remove
4. Challenger log entries older than 90 days -> truncate
5. Arth Decisions decision rows are **never** pruned here — they are calibration data; `decisions.sh stats --check-locks` owns their lifecycle

Report what was pruned.

## If Knowledge Base Doesn't Exist

If `.claude/qa-knowledge/` doesn't exist, report:
"QA knowledge base not initialized. Run `/qa commit` or `/qa full` to start accumulating knowledge."

## Cost

Negligible — inline tools only (find, file reads, deterministic counters). No agent spawns.
