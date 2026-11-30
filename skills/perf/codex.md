# Performance optimization in Codex

Follow the complete shared workflow in [references/arth-source.md](references/arth-source.md)
for scope flags, scan targets, mode selection, performance audit/validation sections,
severity definitions, and acceptance checks. This adapter maps its Claude-specific
orchestration and protects performance claims.

## Load project evidence and scan

Parse `/perf [scope] [--backend-only|--frontend-only] [--audit-only] [--deep]`.
Default scope is `all`; preserve a file, directory, feature, or endpoint scope exactly.
Reject conflicting backend-only and frontend-only flags. Read applicable `AGENTS.md`
and the shared project context with the installed helper:

```sh
python3 <skill-directory>/scripts/runtime-context.py <project-root> --harness codex-cli --read
```

Use the actual output and source paths. Also inspect configured benchmark/load-test
commands, the relevant code and tests, and matching `.claude/qa-knowledge/incidents/`
only when those files exist. Search shared `.claude/knowledge/` for prior performance
findings, architecture patterns and decisions when present. Use the Knowledge Graph
only through an installed, configured helper. Skip Claude-only commands, memory APIs,
hooks and team-management commands; do not invoke or trust native hooks.

Perform the source workflow's backend, frontend and infrastructure scan for the chosen
scope. Cite file paths and line numbers. Treat static code patterns as findings to
investigate, not proof of runtime impact. Do not claim a bottleneck, production impact,
latency reduction, scalability gain, or other performance improvement without
measurements that directly support that claim. Keep unmeasured issues labeled as
hypotheses or code-level risks.

If the Codex runtime has native subagents and the invocation permits delegation, use
the installed `explore-light`, `performance`, `architect`, `backend`, `frontend`, and
`qa` roles required by the selected mode. Preserve dependencies: audit before
optimization, validate after changes. Read actual child results before reporting
them. If delegation is unavailable, work sequentially in this session and state that
no separate specialist review occurred. Never claim a team, agent result, profile,
benchmark, or QA run that did not occur.

## Select and execute a mode

Apply the shared auto-selection rules: a file or endpoint is targeted; a directory or
feature is targeted; `all` with fewer than five findings is audit; `all` with five or
more findings is targeted; `--deep` or an existing load-test configuration selects
deep. `--audit-only` is read-only and takes precedence over automatic targeting. When
the user has not supplied a mode and auto-detection is ambiguous, ask them to choose
Audit, Targeted, or Deep. Honor backend-only and frontend-only scope throughout scan,
changes and validation.

Audit mode makes no source-code changes. Targeted mode changes only critical/high
findings supported by concrete source evidence and stays within the requested scope.
Deep mode runs only benchmarks, load tests and profilers already configured for a
safe local or test target. Never run load against production or invent a benchmark
configuration. Run relevant tests and build/lint/type checks after changes; report
their actual commands and results. A passing test suite proves correctness coverage,
not improved performance.

## Measure and substantiate results

Before an optimization, record an available baseline with the exact command, successful
exit code, raw output, environment, workload, metric, unit, and sample count. After the change, rerun
the same command and conditions and record the corresponding output. Do not substitute
a new workload, environment, input size or benchmark version for the baseline.
Preserve raw outputs or cite their exact existing paths in the report. Compare
measurements using the installed `scripts/measurements.py compare BEFORE.json AFTER.json`
helper; each JSON record must include those run details and say whether
lower or higher values are better. The helper rejects incomparable runs and calculates
the delta. Its calculation does not establish that the input values came from a real
run; populate records only from observed command output.

If there is no usable baseline, no comparable post-change run, or a command fails,
report “not measured” or “not comparable” and explain the missing evidence. Do not
claim success from source inspection, estimates, tests, or simulated values. Separate
potential impact from measured impact. For a zero baseline, report absolute change and
leave percentage change unavailable.

## Report and knowledge

Produce the complete source-format performance report with audit summary, scalability
assessment, optimizations applied or “audit-only — no changes,” validation, remaining
recommendations and next steps. Distinguish measurements from hypotheses and include
the exact measurement conditions and test commands. If a separate verifier agent was
unavailable, say so.

Save the report under the shared project path `.claude/qa-knowledge/` using
`scripts/measurements.py save-report --project-root <project-root> --scope <scope>
--date YYYY-MM-DD`; pass the finished Markdown report on stdin. The helper creates a
unique date-and-scope name, refuses symlink escapes, and never overwrites an earlier
report. Show the report in the response and give its exact project-relative path.

After the report, run the installed `completion-verifier` role with the source
workflow's `SKILL_NAME=perf`, scope slug as the feature name, the report path as the
deliverable to verify, and `AUTO_FIX=false`. Include existing plan/spec paths only
when the scoped task actually has them. Do not block on gaps. If the role or native
delegation is unavailable, mark completion verification incomplete; do not manufacture
a PASS result.

Write back only durable findings established by evidence. Keep the performance report
as the record of the audit. For an actual architecture pattern or decision, use the
hash-protected shared-knowledge helper: read the existing `patterns` or `decisions`
material and SHA256, append the sourced note while preserving the rest of the file,
then write with that expected hash. On a hash conflict, reread and reconcile; never
overwrite concurrent work. If the helper or shared store is unavailable, report that
gap. Do not write speculative findings or claim a knowledge/graph write that did not happen.
No hook telemetry, hook execution, or hook-trust change is part of this workflow.

End with the source workflow's continuation choices. Print its context-hygiene block
verbatim. Do not report a performance improvement unless the corresponding comparable
before/after measurement is present in the report.
