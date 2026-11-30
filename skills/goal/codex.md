# Goal — shared Claude/Codex execution

Drive one freeform objective through project-aware scouting, clarification, an approved
plan, implementation, verification and a review-ready PR handoff. `/goal` is the
single-objective, speed-first workflow; `/autopilot` remains the ranked multi-issue queue.
Keep prototype and full modes distinct: prototype may defer noncritical scope to tracked
follow-up work; full mode does not defer scope without the user's agreement and requires
independent evidence for each deliverable. Existing authorization carries forward only
within its stated bounds. Starting `/goal` does not itself authorize production mutation,
delegation, publishing or merging.

Read scoped context with `scripts/runtime-context.py`, project instructions and relevant
extension/agent definitions. Before codebase scouting, read available project profile,
shared knowledge files, `.claude/knowledge/shared/goals-history.md`,
`.claude/knowledge/skills/goal.md`, and relevant `.claude/.goals/archive/*.json`;
skip files that do not exist. Read shared memory/knowledge-graph context through installed
Codex-supported tools/scripts when configured; do not claim a tool ran when unavailable.
Reuse `.claude/.goals/current.json`: that established path is the shared checkpoint
consumed by Claude as well as Codex. Never create a competing Codex goal store.

## Commands and approval gates

- `/goal <objective> [--prototype|--full]` starts one objective. Full is the default
  unless the user explicitly requests prototype or clearly describes a demo or spike.
- `/goal status` (also bare `/goal` with active state) reports objective, phase, subtasks,
  requirements with evidence, blockers, agents and next action.
- `/goal pause` stops new work and preserves phase/evidence. `/goal resume` resumes only
  a paused/active goal; it cannot bypass clarifying, plan-confirmation, blocked,
  awaiting-PR or completed gates.
- `/goal clear` requires explicit user instruction and archives the current checkpoint
  with `status: "cleared"`. A completed goal is archived with its `done` status preserved.
  Replacing another active goal requires asking first; archive it only after confirmation.
- `--merge-on-green` preauthorizes a merge after the PR only when required reviews,
  branch protection and remote checks pass on the reviewed head. It does not itself
  authorize creating or publishing the PR.

Before edits, scout relevant knowledge and repository behavior, then ask only questions
whose answers change the outcome. Ask together in one concise block and record answers in
`clarifications[]`. Save the proposed approach, requirements and ordered subtasks as
`status: "proposed"` with `stops.auto_continue: false`; show the plan and wait for explicit
confirmation. Only after confirmation checkpoint `status: "active"`. The helper's `init`
default is `clarifying` with auto-continuation off. Preserve that gate until answers and
plan confirmation are complete. Do not claim the goal is running while it waits for an
answer or approval.

Use the bundled helper, relative to this installed skill directory:

```
python3 scripts/workflow.py goal status PROJECT
python3 scripts/workflow.py goal init PROJECT < goal.json
python3 scripts/workflow.py goal checkpoint PROJECT --revision REVISION < changes.json
python3 scripts/workflow.py goal pause PROJECT --revision REVISION
python3 scripts/workflow.py goal resume PROJECT --revision REVISION
python3 scripts/workflow.py goal archive PROJECT --revision REVISION
```

The input documents are JSON objects, not shell programs. `init` refuses an existing
checkpoint. `checkpoint` updates specified top-level fields and preserves other fields;
when changing a nested object, carry forward its other keys. Every mutation returns the
new revision. On a revision conflict, reread and reconcile; never force a stale write.
`archive` moves the revision-matched goal to
`.claude/.goals/archive/{id}-{slug}.json`, preserving `done` for completed goals and
setting `cleared` for a clear/replacement; it refuses collisions. Use only after explicit
clear, confirmed replacement or goal completion. Preserve corrupt state for diagnosis
instead of overwriting it.

Initialize the clarified objective, lowercase-kebab `slug`, chosen mode, acceptance
`requirements` with unique IDs/text/satisfied, and `subtasks` with IDs/text/done_when/status.
Record scout findings, `context_sources`, approach summary, clarifications and project
relationships. Resolve ordinary choices from evidence; ask only for missing decisions
that change the desired outcome. Persist decisions and plan before implementation.

Execute the next pending or in-progress subtask. For independent work, use available
native Codex subagents when authorized by the user or applicable project instructions.
Provide each worker a bounded objective, ownership, required context and acceptance
checks. Use isolated worktrees when workers would otherwise edit overlapping files.
Record actual worker identifiers, branch/worktree and status in `agents`; reading an
agent definition does not mean it ran. Inherit the session's model configuration unless
an explicitly configured route selects another supported model. Track observed usage
and routing decision IDs; unavailable cost remains unknown.

After a substantive change, run meaningful checks using bundled `scripts/verify.py`.
Record the current passing receipt with:

```
python3 scripts/workflow.py goal record-checks PROJECT --revision REVISION --satisfies REQUIREMENT_ID
```

Only link requirements that those checks actually establish. Keep external/manual
criteria unsatisfied until their real evidence exists. Capture changed files, decisions,
review findings, evidence and next action; increment `cost.turns_taken` after progress.
Checkpoint after each completed unit, before handing work to another harness and before
ending the session. State files are excluded from the source fingerprint so recording
evidence does not invalidate it; changes to source or staged content still do.

On resume, read the checkpoint and inspect current Git state, worker state and verification
freshness. Reconcile completed side effects before retrying GitHub operations or writes.
Do not retry an ambiguous mutation merely because the previous session disconnected.
Stop a failing repair loop after two unsuccessful attempts and preserve its diagnostics.
A paused/blocked checkpoint is not permission to resume other workers automatically.

For each active turn, select one concrete action from the first in-progress or pending
subtask, record its outcome in `turns[]`, append evidence with a truthful `verified`
value, update `connections` and the exact next action, then checkpoint using the latest
revision. For code changes, run the changed-file syntax/lint check, relevant tests and
type checks when used by the project; broaden checks for material changes. A passing
command is evidence only for what it actually tested. Mark the subtask done only when its
`done_when` is supported by verified evidence. In full mode, independently rerun each
worker's claimed checks and do not claim independent review unless a separate reviewer
actually performed it. In prototype mode, list deferred scope and proposed follow-up
issues; do not silently expand the goal.

Use inline work by default. Delegate only to Codex-native workers that are actually
available and authorized, with bounded ownership and acceptance checks. Record real
worker IDs and outcomes; do not substitute Claude agent labels or claim parallel work
that did not run. Use the session's selected Codex model unless a supported configured
route returns a validated decision. Unknown model usage and cost remain unknown.
Pause for user input on architecture forks, high-risk or production changes, an exceeded
spawn budget, stuck work, or any decision that changes the intended outcome. Do not
pretend native lifecycle hooks continued execution. Without installed and trusted hooks,
save the next action and wait for an explicit user resume/continue.

Complete only when every subtask and requirement has evidence, no required check is
missing, the final diff is reviewed and verification is fresh. The helper refuses `done`
without completed criteria/subtasks and a current passing receipt. This is a local
consistency gate, not a tamper-proof authorization boundary or semantic proof. Before
PR handoff, ensure no changed artifact remains unverified and set
`status: "awaiting_pr"`, `stops.auto_continue: false`; provide requirement-to-evidence,
subtask, diff, test, agent and remaining-risk summaries. Require explicit authorization
to create/publish the PR regardless of `--merge-on-green`. If creation is authorized and
`--merge-on-green` is set, use the installed PR workflow and require passing remote checks
and required reviews on the reviewed head before merge; obey branch protection. After the
user confirms PR creation, verify the actual PR, checkpoint its reference and review
outcome, then mark done and archive only when the completion checks remain fresh. Never
treat a local receipt as remote CI or mark an external condition complete without its
evidence.

Continue in the current session while authorized work remains. Native Stop hooks may
provide reminders only when installed and trusted; never edit hook trust or claim an
untrusted hook ran. Without trusted hooks, persist the next action for explicit resume.

Record durable knowledge only within the user's authorization, using the shared store
and existing memory connection. Do not copy transcripts or secrets into project memory.

Completion through the checkpoint helper requires fresh recorded executable checks
covering every acceptance criterion. File paths, manual assertions and unknown evidence
types alone cannot satisfy the completion gate; configure a meaningful check for each
required artifact or external acceptance condition, then use `record-checks --satisfies`.
Unverifiable external conditions remain pending. Nested object updates preserve unmentioned
shared fields; list updates replace the list and must retain required existing entries.
