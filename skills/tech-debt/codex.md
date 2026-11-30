---
name: tech-debt
description: Audit a codebase for grounded technical debt and maintain its shared Arth baseline.
---

# Audit technical debt

Audit the requested scope (default `all`) for substantial duplication, dead code,
maintainability smells, deviations from patterns documented by this repository, and
deprecated patterns that this repository itself demonstrates are obsolete. This is
read-only with respect to application source. Do not fix findings or modify source,
tests, configuration, or user-authored knowledge.

## Context and scope

Read `CLAUDE.md` and `.claude/project-profile.md` when present, then shared
`.claude/knowledge/shared/conventions.md` and `patterns.md`. Read
`.claude/tech-debt-config.json` when present. Honor `ignore_paths` and
`ignore_patterns`; default severity caps are 25 critical, 50 important, and unlimited
suggestions. Invalid/missing config fields fall back individually to those defaults.
Use the existing `.claude/knowledge/shared/tech-debt-baseline.md` as the prior
baseline when present. Treat these `.claude` paths as shared Arth state: Claude and
Codex must read and update the same files, never provider-specific copies.

Parse an optional scope, `--audit-only`, and `--invoked-by VALUE`. Valid invocation
identities are `direct`, `calibrate_rescan`, `autopilot`, `pr`, `implement`, and
`onboard`; warn and use `direct` for any other value. Do not claim Claude's Haiku or
Sonnet model, workflow engine, hooks, telemetry, or independent parallel auditors.
If this Codex runtime exposes native child agents and delegation materially helps,
they may audit disjoint dimensions; report only delegation that actually occurred.
Otherwise perform the bounded audit in this session and state that it was a single
Codex audit. A single-file scope needs no repository-wide scan.

## Evidence and findings

Inspect relevant source, tests, manifests, and repository history locally. Cite exact
repository-relative paths and current line numbers for every finding. Verify each
reported symbol, usage search, and location before including it. Be conservative:
do not call exported entrypoints, dynamically discovered tests, or public APIs dead
without evidence; do not infer deprecation or project conventions from outside the
repository. A duplication finding needs both locations and repeated meaningful logic,
not a short common expression. Never label personal style preferences as debt.

Use these severities:

- `CRITICAL`: structural debt actively harms correctness or development velocity.
- `IMPORTANT`: evidenced debt worth addressing in the next one or two sprints.
- `SUGGESTION`: a specific, low-urgency improvement.

Deduplicate findings with the same dimension and location. If an existing QA incident
store is present, mark matching open incidents `ALREADY TRACKED` and exclude them
from new counts. Do not access the network, create issues, or send messages. Apply
configured severity caps after sorting and report how many items were omitted.

Return a concise report with scope/date, audit dimensions, counts by dimension and
severity, file-cited findings, tracked overlaps, and any coverage limits. Compare
against the prior baseline only when it is parseable: identify new/resolved counts
and do not treat missing evidence as proof a finding was resolved.

## Shared baseline outputs

Unless `--audit-only` is set, update the following shared artifacts after the audit;
create parent directories if needed. Never overwrite unrelated knowledge files.

1. `.claude/knowledge/shared/tech-debt-baseline.md`: date, scope, invocation source,
   severity totals, dimensions, and finding titles with current `file:line` locations.
2. `.claude/knowledge/shared/tech-debt-baseline.json`, preserving this schema:

   ```json
   {
     "timestamp": "ISO-8601 timestamp",
     "scope": "scope",
     "invoked_by": "direct",
     "dimensions_run": ["dry", "dead_code", "smells", "coupling", "deprecated"],
     "findings": {"critical": 0, "important": 0, "suggestion": 0},
     "delta_vs_baseline": {"new": 0, "resolved": 0},
     "baseline_existed": false
   }
   ```

3. Append one dated summary to `.claude/knowledge/agents/tech-debt.md`, creating it
   if absent. Include scope, totals, delta (or `not comparable`), and up to three
   critical finding titles. Do not erase prior entries.

Before writing, validate counts, JSON syntax, scope, and cited source locations.
Report exactly which shared artifacts were written. With `--audit-only`, do not
write any files. Never stage, commit, or push. The user decides whether to fix or
track any finding.
