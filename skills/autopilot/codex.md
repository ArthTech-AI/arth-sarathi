# Autopilot — shared backlog workflow

Work through the user's selected backlog using the native planning, fix/implement,
review-pr, QA and PR workflows. Persist progress in the existing
`.claude/.workflow-state.json` so either Claude or Codex can continue it. Do not create
a separate Codex queue or run another Claude CLI to execute the workflow.

Read shared context using `scripts/runtime-context.py`. Inspect the existing checkpoint:

```
python3 scripts/workflow.py autopilot status PROJECT
```

For a new queue, pass a JSON object to `workflow.py autopilot init PROJECT` on stdin.
Include `priority_queue`, ordering, current item, planned scope and completion criteria
as they become known. Use `checkpoint PROJECT --revision REVISION` with a JSON object
of changed top-level fields, preserving other keys in nested fields. A revision conflict
means another session changed state: reconcile rather than overwrite. The helper keeps
unmentioned Claude fields intact. `pause` preserves phase and evidence; `resume` does
not bypass blocked or awaiting-merge gates.

Follow these phases, recording phase and evidence after each meaningful unit:

1. **Assess:** inspect the explicitly selected repository's issues/PRs and saved queue.
   Honor user-selected urgent-first/least-first ordering. Confirm a saved issue remains
   open before working it; do not invent issue IDs or silently change repositories.
2. **Classify:** assess blast radius, reversibility, uncertainty and domain sensitivity.
   Apply existing project risk rules and configured Arth Decisions/Router policies when available.
   A policy denial blocks execution. Unavailable optional scoring is a reported fallback
   to the documented manual rubric, not permission to ignore risk gates.
3. **Verify:** reproduce a bug or establish a feature's acceptance criteria before editing.
   Record the triggering behavior, expected behavior and relevant tests.
4. **Plan:** name expected files/layers and acceptance checks. Investigate unexpected scope
   growth instead of silently broadening the task. Preserve unrelated local changes.
5. **Implement:** execute work inline by default. Use Codex-native subagents only when
   that capability is available in this runtime, the user or project authorizes delegation,
   and the task has bounded independent parts. Otherwise do not imply parallel execution
   or Claude agent-team fan-out. Track actual worker IDs and outcomes when subagents run;
   isolate overlapping changes. Use the current configured model unless a supported,
   validated route is explicitly configured. Do not promise model selection, cost, or
   token savings that this runtime cannot guarantee; unknown usage and cost stay unknown.
6. **QA:** run the project's actual checks via bundled `scripts/verify.py`. Failed checks
   invalidate prior success. After two failed repairs, record `phase: blocked` with the
   failure and next diagnostic step. Do not mark unavailable deployed/browser coverage
   as passed. Record successful checks through `workflow.py autopilot record-checks`
   with the current revision and only genuinely covered `--satisfies` criterion IDs.
7. **Review:** inspect scope drift, test evidence and the final diff. Obtain independent
   review when required and available; do not call a worker's own self-review independent.
8. **PR/merge:** use the native PR workflow within existing publication authorization.
   Persist the PR number/URL and head before proceeding. Without merge authorization,
   set `awaiting_merge`. With standing authorization, require passing remote checks,
   required reviews and the reviewed head before merging. Never bypass branch protection.
9. **Post-merge:** verify the actual merged state, record review/merge evidence, complete
   the item and recheck the queue. Do not duplicate completed issues or reported outcomes.

Keep the existing `evidence`, `attempts`, `session_summary`, `cost`, `next_item`,
`planned_scope`, `actual_scope` and completion-criteria fields updated from real evidence.
Retain routing decision IDs for outcome attribution. Unknown usage/cost stays unknown.
No durable memory write follows solely from finishing an item; use existing authorization.

On interruption or a switch of harness, inspect checkpoint, worktree, workers and remote
PR state before resuming the saved phase. Persist pending/unknown outcomes rather than
reissuing ambiguous writes. Pause/cancel requests take effect before new work; stop native
workers through the host's cancellation tool when available, preserve their partial work
and record it. When worker cancellation is unavailable, stop issuing work to them and
report that their completion state could not be confirmed.

Continue authorized queue work in the current session. Automatic continuation after a
turn requires installed/trusted native hooks; otherwise save the exact next action for
explicit resume. Do not activate hooks by modifying trust settings. An exhausted or
blocked queue is a reportable state, not a reason to invent new work.

Completion through the checkpoint helper requires fresh recorded executable checks
covering every acceptance criterion. File paths, manual assertions and unknown evidence
types alone cannot satisfy the completion gate; configure a meaningful check for each
required artifact or external acceptance condition, then use `record-checks --satisfies`.
Unverifiable external conditions remain pending. Nested object updates preserve unmentioned
shared fields; list updates replace the list and must retain required existing entries.
