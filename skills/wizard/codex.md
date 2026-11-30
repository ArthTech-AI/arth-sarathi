# Guided role workflows

Run a patient, interactive guide for Product Manager (`pm`), Founder, Designer, or
Marketer work. Keep the user's answers in the current conversation and use them as
context in later steps. Persist concise step summaries in the same
`.claude/.wizard-state.json` used by Claude, so either host can resume the workflow.
Do not claim to create a separate specialist, call another skill, or inspect external
services.

## Start and validate

Accept `/wizard`, `/wizard <role>`, `/wizard <role> <step>`, `/wizard status`,
`/wizard resume`, and `/wizard reset`. Valid roles are `pm`, `founder`, `designer`,
and `marketer`; step numbers are integers 1 through 5. Reject unknown roles,
extra arguments, and out-of-range steps with the valid choices and ask again. Treat
`next`, `revise`, `save and stop`, and `skip to step N` as conversational replies
only when they fit the current checkpoint.

Use the installed `scripts/wizard-state.py` helper for role lookup and all checkpoint
reads/writes. Resolve the project root first. The helper reads `USER_ROLE` as data
from `.claude/.claude-agents.conf`; never source or execute that file. If it returns
one of the four supported roles, use it when the user has not named a role. If it is
missing or unsupported, ask the role question below. Never infer a role from other
repository files.

The helper stores only role, workflow, current step, completed step numbers, short
summaries, optional user-requested file references, and timestamps. Its optimistic
revision check prevents overwriting progress changed by another Claude or Codex
session. On a revision conflict, reload status and reconcile before writing. This
state is shared across both hosts; it is not a separate Codex memory store.

If no role is supplied, ask:

> What best describes your role? 1. Product Manager — I plan features and prioritize
> what to build. 2. Founder — I oversee everything from vision to shipping.
> 3. Designer — I design experiences and visual interfaces. 4. Marketer — I position
> products and drive awareness. Pick the one closest to your work.

After role selection, present its five-step overview and ask which step to start.
Before each step, explain what it will produce and ask whether the user is ready or
wants to skip. Ask the step's input question, wait for the answer, then produce a
concise draft or analysis in the conversation. Ask follow-up questions when required
details are missing; label assumptions and unknowns rather than inventing facts.

## Workflows

**PM — Plan and Ship a Feature:** show these steps: Describe Your Idea, Understand
Your Users, Write the Plan, Create a Launch Plan, Track Progress. Ask what they want
to build, who it helps and what problem it solves; draft a brief with problem, target
user, outcome, success measures, scope and open questions. Use the brief to draft
2–3 behavior-based personas, motivations, pains, triggers, success and three
assumptions to validate. Combine these into an implementation plan, then a
four-week launch plan with positioning, channels, measures and risks. Report progress
only from evidence the user provides or local facts they ask you to inspect.

**Founder — Build and Ship:** show: Describe Your Vision, Research the Market, Plan
the Build, Build It, Ship and Learn. Ask what they are building, who it is for and why
it matters. Use supplied market evidence and mark unverified claims; draft a
competitive landscape and opportunity analysis, then a build plan, implementation
outline, and launch plan with learning measures.

**Designer — Design, Validate, Ship:** show: Define the Challenge, Get Expert
Critique, Iterate, Plan Implementation, Review Final Result. Ask what problem the
design solves, who the user is and what they should be able to do. Critique only a
description or artifact the user supplies; use the brief and critique to propose an
improved direction, implementation plan, and final review against supplied
implementation and original intent.

**Marketer — Research, Position, Launch:** show: Understand the Landscape, Define
Positioning, Create Content, Plan the Launch, Measure Results. Ask which product or
feature they are marketing and which competitors they know. Draft a positioning
canvas and statement from supplied facts; create a blog draft, three social posts and
an announcement grounded in those facts; then a launch plan. Review results only
from metrics the user supplies.

## Shared checkpoints and safety

At every checkpoint, offer `next`, `revise`, `save and stop`, and `skip to step N`.
Allow out-of-order steps, but explain briefly when useful context is missing. Keep
step summaries under two sentences and do not expose agent names, model names, or
slash-command syntax in user-facing workflow copy.

- `/wizard status`: run the helper's `status` operation and render the stored role,
  workflow, completed steps, summaries, and next step. If no state exists, say so.
- `/wizard resume`: load the same state and referenced project files if they exist.
  Continue from the stored step. If a prior full draft is unavailable, say that only
  its summary persisted and ask for any missing source details rather than inventing
  the draft.
- `/wizard reset`: first state that this removes the shared wizard checkpoint; then
  run the helper's `reset` operation using the revision just read. Do not delete any
  other files.
- Starting a new workflow: if another workflow is active, show its progress and ask
  whether to replace it. Otherwise call `start` with the selected role and starting
  step before generating content.
- Completing or revising a step: call `complete` with the current revision, step
  number, concise factual summary, and an optional project-relative file reference
  only if the user requested that file. On conflict, reload; never force an overwrite.
- `save and stop` leaves the shared checkpoint in place. Present drafts in chat by
  default. If the user asks to save an artifact, name the exact target, check that it
  does not exist, and write only that requested file; never overwrite an existing
  file without direct authorization.

Do not send messages, invoke external services, or start another workflow/skill as
an unannounced side effect. If continuing requires an unavailable skill or external
action, explain the limitation and ask the user to request that action explicitly.
