# Arth evaluation engine — native preview

Preserve the user's evaluation mode and read the complete procedure in
[references/arth-source.md](references/arth-source.md). Using this skill from Codex
does not change the selected evaluation arms, provider policies, study target,
spend ceiling, conformance gates, grading environment or outcome semantics.

Locate the real engine checkout with the bundled helper, relative to this skill:

```sh
python3 scripts/toolkit-workspace.py eval --project PROJECT
```

For an explicit checkout use `--toolkit-root CHECKOUT` or `ARTH_TOOLKIT_ROOT`.
The helper can discover the actual `arthai` CLI/package origin but refuses to borrow
an application's Git identity for a nested package. It reports `toolkit_root`,
`toolkit_revision`, `invocation_project`, `engine`, exact missing dependencies and
optional helper availability. It does not run the engine, make network requests,
create evaluations or establish provider readiness.

A ready result covers the engine's static checkout prerequisites. Verify Python
and PyYAML, then use the returned absolute engine path for the requested operation.
Resolve providers, model policy, pricing, evaluation sets, fixtures and auxiliary
scripts relative to `toolkit_root`. The repository evaluated by a selected set is
separate from both this toolkit checkout and the invocation project; preserve the
set's explicit source/base revision and the user's scope. Never silently substitute
the current application or change an arm to Codex merely because Codex runs this
operator workflow.

For missing prerequisites, report the paths and stop engine-dependent work. The
npm package currently omits the evaluation engine, provider/pricing data and test
sets; install/discover the real source checkout instead of synthesizing a partial
engine from references. Optional import, annotation, judge and KPI modes require
their reported helpers. No evaluation is certified from an installed skill alone.

Follow the source contract's status/report, preflight and execution commands.
Status/report are read-only. Preflight may prepare grading environments as documented;
paid execution requires the requested ceiling and valid admitted arms. Keep existing
credential handling, safe worktrees, deterministic/differential graders, no-new-failure
gates, append-only evidence and truthful unknown outcomes. Check return codes and
artifacts; do not call a missing/failed engine, refused arm or zero executed cells a
passing evaluation. Current-session operation uses native Codex tools; retain other
harness CLIs only when they are explicitly selected study arms.
