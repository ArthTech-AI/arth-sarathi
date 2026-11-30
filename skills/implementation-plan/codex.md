# Build an implementation plan from a reviewed PRD

This is phase 2 of planning. Read the installed `references/arth-source.md` and
`references/codex-runtime.md` for the complete source procedure and Codex limits.
Use the current project only. Read `.claude/specs/<feature>.md` as the approved
source of requirements; generate the locked-scope plan at
`.claude/plans/<feature>.md` for `/implement` to consume. Do not generate a PRD,
change application code, or treat the plan as authorization to implement.

## Parse and validate the request

Accept one kebab-case `feature-name` and the source flags: `--fast`, `--lite`, `--full`,
`--lite-strict`, `--design`, `--gtm`, or `--sync`. No mode flag means Full.
Reject unknown flags, multiple feature names, or path-like feature values. Never
allow a feature name to escape `.claude/specs/` or `.claude/plans/`.

If `CI=true` or the active workflow marks execution non-interactive (including
`CLAUDE_AUTOPILOT=1`), do not ask questions. Require a feature name; use Full
when no mode was specified, as in the source. A RED feasibility warning is
recorded and planning may continue. When interactive, ask only for values not
given by flags. Every choice menu includes `Cancel / exit planning`; cancellation
must leave `.claude/plans/` unchanged.

`--sync` is its own path. Require both the current PRD and an existing plan;
never silently turn sync into a fresh debate or plan creation.

## Preconditions and project evidence

Before analysis, require `.claude/specs/<feature>.md`. If missing, stop and tell
the user to run `/planning <feature>`; never invoke planning automatically.
Read the complete PRD, extract its feature brief, user stories, edge cases and
success criteria (all `US-N`, `EC-N`, and `SC-N` IDs), feasibility field, any
`design_spec` reference, and any `spec_hash`. The PRD
is authoritative: do not remove or relitigate an approved story or edge case. If
the PRD is ambiguous, preserve that as an unresolved question instead of
inventing the answer.

For `feasibility: RED`, show the source warning and offer Continue, Cancel, or
review the PRD and rerun. Do not start any debate if the user cancels or chooses
to review the PRD. In non-interactive mode, include the RED constraints and
warning in the plan.

Inspect the relevant current project files, tests, and configuration before
proposing architecture, API/database changes, dependencies, or estimates. Cite
file paths and symbols for codebase claims. Read only relevant existing shared
conventions, domain, pattern, wiki, registry, and model-policy material. Apply
active project constraints as must-haves and name their IDs when available.
Missing tools, services, or context are limitations; do not claim scans, memory
lookups, compliance checks, or collaborators ran unless they actually did.

## Resolve mode and reviewers

In interactive mode, default the depth question to Auto unless a mode flag was
supplied. Auto chooses from PRD signals: Fast for at most 3 stories,
all P0, no Critical edge cases and GREEN feasibility; Lite for 4–6 stories, any
Critical edge case or YELLOW feasibility; Full for 7+ stories, RED feasibility,
or security/auth/payment/migration risk. Explain the signals behind the choice.

- **Fast:** PM and Architect scope/feasibility debate; no Devil's Advocate. Keep
  the plan single-phase with no deferred work. After the verdict, flag each
  source-defined fast risk: complexity L or higher, auth/payment/migration, more
  than five backend tasks, or a new database table. Use `da_confidence: N/A`.
- **Lite:** PM, Architect, and Devil's Advocate in one combined round. Escalate
  to Full if the DA flags high risk, recommends KILL, reports LOW confidence,
  there are at least two unresolved items, or the Architect finds hidden
  complexity / three or more systems. `--lite-strict` suppresses that escalation
  but requires a visible warning in the plan.
- **Full:** two rounds: scope debate followed by technical feasibility debate.

Ask whether to add Design Thinker/Critic or GTM reviewers only when these flags
were not supplied and it is not the source's first-plan case (zero existing
`.claude/plans/*.md` files with a `feature:` field; first plan defaults to no
optional reviewers). Respect registry substitutions and augments and the
project's model policy when those files exist. Use actual independent native
workers only when the host offers them and they are available and authorized.
Each worker must read its installed full role instructions and the exact PRD.
Collect actual separate outputs before describing a debate. If independent
delegation is unavailable, disclose that limitation and label any in-session
role challenge as a single-session review, never as multiple agent verdicts.

## Debate and scope rules

Use PM for the `what` and `why`, Architect for the `how`, and DA for risk when
included. Each claim needs evidence from the PRD, current project, user input,
or a clearly labeled estimate/assumption. Do not challenge whether an approved
story should exist; challenge implementation scope and feasibility.

Limit must-haves to five, written `[M1] requirement — BECAUSE reason (US-N)`.
Include nice-to-haves with `CUT-IF` conditions, explicit exclusions, success
metrics, assumptions, risks, dependencies, and estimates. DA assesses creep risk,
hidden assumptions, YAGNI, costs, and cuts. In Full, run scope round then technical
round. In Lite, run one combined round and apply its auto-escalation rules. In
Fast, run one scope/architecture exchange plus the stated risk checklist.

Before moving any PRD-traced item to Deferred or Rejected, show the team reasons
and let the user keep it as an override, accept the recommendation, or confirm a
reduced scope. Record overrides as `USER OVERRIDE` and do not let later reviewers
reopen them. In non-interactive mode, preserve contested items as `UNRESOLVED`
and mark the plan `REQUIRES_HUMAN_DECISION`; never silently defer, reject, or
shrink approved requirements. If the team remains unresolved, keep the evidence
and recommendations visible. In Lite, apply the same escalation on contested
PRD items; in Fast, apply it without inventing a DA opinion.

Lock scope only after the decisions above. Compute `scope_hash` as SHA-256 of
the Round 1 locked must-have strings in order, adding `[USER OVERRIDE]` to
overridden items before hashing. Preserve the reviewed PRD's `spec_hash`; if
there is no usable hash, calculate the source-compatible normalized PRD body
hash, and label the provenance. Never substitute a hash from the design file.

## Design references and drift

Include the design reference only when the PRD has `design_spec:` and the named
file exists. If it is missing, omit the design section and write the source
warning. If present, use the bundled shared helper without sourcing project
code:

```sh
bash -c 'source "$1"; compare_prd_hash "$2" "$3"' -- \
  <this-skill>/scripts/design-spec-drift.sh <feature> <project>/.claude/specs
```

Pass validated feature/path arguments separately. Exit 0 means matching, 1 stale,
2 PRD missing, 3 design spec missing, and 4 hash metadata missing. A stale design
remains linked but gets the warning recommending
`/planning <feature> --design-spec-only`. A failed or unavailable check is not a
passing/current design; report it as unknown and keep the warning.

## Write the shared plan

Write `.claude/plans/<feature>.md` using the source schema. Preserve unrelated
plans and any manually authored content. Include YAML frontmatter fields
`feature`, `debate_mode`, `scope_hash`, `spec_hash`,
`da_confidence`, and `spec: specs/<feature>.md`; include `design_spec` only when
the PRD references an existing design file. `layers` contains `frontend` and/or
`backend` only when that layer has tasks.

The plan body must include:

- `## PRD Reference` linking to the source PRD.
- `## Problem & User Segment (from PM)` and `## Technical Approach (from Architect)`
  with API Contract and Database Changes subsections.
- Optional Design References, Design Direction, and GTM Notes only when those
  inputs actually exist and were requested.
- `## Scope Lock` with locked must-haves, hard exclusions, deferred items (omit
  in Fast), and rejected items; retain all overrides and unresolved decisions.
- `## Implementation Cost Estimate` with item, S/M/L/XL estimate, confidence,
  and total range.
- `## Debate Record` for the rounds actually run; include `## Escalation Log` only
  when there were escalations.
- `## Task Breakdown`, `## Acceptance Criteria`, and `## Success Metrics`.
  Each task must trace to a locked requirement or be labeled enabling work.
  Phase tasks only in Lite/Full when dependencies require sequence; use the
  source's `### Phase N` then `#### Backend Tasks` / `#### Frontend Tasks`
  headings. Fast is one flat phase.

If an existing plan would be replaced, preserve its manual edits and approved
decisions; show the proposed replacement and ask before overwriting. For `--sync`,
extract IDs from the current PRD and plan, calculate new IDs, and append only
tasks for new `US-N`, `EC-N`, or `SC-N` IDs. Preserve all existing plan content,
update `spec_hash`, and report the IDs. If there are none, report that the plan
already covers the spec and make no changes. Do not rerun the debate in sync mode.

## Verify and report

Before reporting completion, re-read the written plan and check: frontmatter,
PRD ID traceability, locked scope/hash, exclusions, unresolved decisions, task
breakdown, acceptance criteria, layers, design warnings and any requested sync
IDs. A missing check is a gap, not a pass. Do not claim the source's separate
completion-verifier agent ran unless it actually did.

After presenting the plan, identify `.claude/plans/<feature>.md` and offer
`/implement <feature>` as the next workflow; wait for user authorization before
starting implementation. Shared knowledge or graph write-back is optional and
must use existing authorized project mechanisms; do not invent remote memory or
write shared knowledge without user authorization. The source's session cleanup
and verbatim context-tip block are Claude-specific and are not represented as
Codex actions.
