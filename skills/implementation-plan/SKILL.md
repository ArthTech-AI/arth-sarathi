---
name: implementation-plan
description: "Spin up an adversarial planning team for a feature whose PRD already exists. Reads .claude/specs/<feature>.md, runs the PM + Architect (+ Devil's Advocate) debate, and writes a locked-scope plan to .claude/plans/<feature>.md. Usage: /implementation-plan <feature-name> <--design> <--gtm> <--fast> <--lite> <--sync>"
user-invocable: true
arguments: "<feature-name> <--design> <--gtm> <--fast> <--lite> <--sync>"
verifier-hints: '{"input":[".claude/specs/{feature}.md"],"output":[".claude/plans/{feature}.md"],"checks":["traceability"]}'
priority: 50
trigger: "implementation plan|build plan|generate plan|let.s plan the implementation|ready to plan|plan the build"
---

# Implementation Plan Skill

Reads an existing PRD from `.claude/specs/<feature>.md`, runs the structured adversarial debate (PM + Architect + Devil's Advocate), and writes the implementation plan to `.claude/plans/<feature>.md`.

This skill is **phase 2 of two**. Phase 1 is `/planning`, which produces the PRD. The user reviews the PRD, then runs this skill to generate the locked-scope plan that `/implement` consumes.

## Argument Parsing

Parse from the argument string:
- `feature-name`: Required. The kebab-case name used by `/planning` for the PRD file.
- `--design`: Optional flag. Include Design Thinker + Design Critic teammates.
- `--gtm`: Optional flag. Include GTM Expert teammate.
- `--fast`: Optional flag. PM + Architect debate only (no Devil's Advocate). Single-phase plan, 1 round + checklist risk review. Fastest.
- `--lite`: Optional flag. PM + Architect + DA in 1 combined debate round. Balanced. **Auto-escalates to Full** if DA flags HIGH-risk items (override with `--lite-strict`).
- `--lite-strict`: Optional flag. Same as `--lite` but disables auto-escalation.
- `--sync`: Optional flag. Reconcile the existing plan against spec items added by `/planning --sync`. See "Sync Mode" below.

## Non-Interactive Mode Detection

Before anything else, detect non-interactive mode:

- If env `CLAUDE_AUTOPILOT=1` OR `CI=true` → **non-interactive mode**.
- In non-interactive mode, the skill MUST NOT prompt.
- Required for non-interactive: `feature-name` and one mode flag (`--fast`, `--lite`, or absent for full).
- If any required arg is missing in non-interactive mode, print a clear error and exit non-zero.

Example non-interactive error:
```
/implementation-plan: missing required args in non-interactive mode (CLAUDE_AUTOPILOT=1):
  - feature-name
Exiting.
```

**If `--sync` is provided**, skip to [Sync Mode](#sync-mode) instead of the normal flow.

At the start of skill execution, write a breadcrumb:
```bash
echo "implementation-plan" > .claude/verification-pending
```

## Execution Steps

### 0. Verify PRD Exists (hard precondition)

```bash
SPEC_PATH=".claude/specs/{feature-name}.md"
test -f "$SPEC_PATH"
```

If the PRD does NOT exist, print and exit (non-zero):

```
/implementation-plan: no PRD found at .claude/specs/{feature-name}.md

Run /planning {feature-name} first to generate the PRD (user stories, edge cases,
feasibility note). After you review the PRD, re-run /implementation-plan.

If the feature name is different, list available PRDs:
  ls .claude/specs/
```

Do NOT auto-invoke `/planning` — the user must opt in to PRD generation explicitly.

**Read the PRD** and extract:
- The feature brief (from the `## Feature Brief` section)
- Story IDs (US-N), edge case IDs (EC-N), success criteria IDs (SC-N) via Grep
- The architect's feasibility verdict (parse from frontmatter `feasibility:` field; fall back to GREEN if missing)

Store the full PRD body as `FEATURE_SPEC` and the brief as `FEATURE_BRIEF`.

**Feasibility gate (interactive mode only):** If the PRD's `feasibility:` field is `RED`, pause and ask the user before continuing:

```
⚠ The PRD's tech feasibility note is marked RED:
  {bulleted hard constraints from the architect's note}

Proceeding with /implementation-plan means the debate team will try to find a path
around these constraints, but the cheapest fix is usually to revise the PRD.

Continue anyway? [yes / cancel / open PRD]
```

If the user picks "cancel" or "open PRD", exit. Don't spawn agents. In non-interactive mode, log the RED warning and proceed — the operator chose autopilot.

<!-- INTERACTIVE_RESOLUTION_BOUNDARY_START -->
### 1. Interactive Resolution (mode + experts)

If **non-interactive mode** is active, skip this step entirely. The default mode is full if no mode flag is passed.

Otherwise, ask only the questions whose values weren't passed inline. Every question MUST include "Cancel / exit planning" — selecting Cancel aborts cleanly, does NOT write to `.claude/plans/`, and exits.

#### Q1 — Planning depth (skip if `--fast`, `--lite`, or `--full` was passed inline)

Use AskUserQuestion:
- Question: "Debate depth?"
- Options:
  - **Auto [recommended]** — Picks Fast / Lite / Full based on PRD signals (number of stories, severity of edge cases, feasibility flag).
  - **Fast [baseline]** — PM + Architect, 1 round, no DA. Use for quick iterations, prototyping, small features.
  - **Lite [+DA]** — PM + Architect + Devil's Advocate, 1 combined round.
  - **Full [+DA +2 rounds]** — Scope debate, then feasibility debate. Use for complex or high-stakes work.
  - **Cancel / exit planning** — abort.

**Auto mapping** (uses the PRD as input, not the brief):

| Signal | Mode |
|--------|------|
| ≤ 3 stories, all P0, no Critical edge cases, feasibility=GREEN | `fast` |
| 4-6 stories OR ≥1 Critical edge case OR feasibility=YELLOW | `lite` |
| ≥ 7 stories OR feasibility=RED OR keywords (auth/payments/migrations/security) in brief | `full` |

Store as `DEBATE_MODE`.

### 1b. Load Extension Context (opt-in compliance packs)

If the project has opted into compliance/security/testing extension packs, inject active rules into the PM + Architect + DA prompts so the plan's must-haves and task breakdown reflect applicable constraints. Zero overhead if no packs are enabled.

```bash
source "$(pwd)/skills/_lib/extensions-context.sh" 2>/dev/null || \
  source "${CLAUDE_PLUGIN_ROOT}/skills/_lib/extensions-context.sh" 2>/dev/null || true
EXT_CONTEXT=$(emit_extensions_context "implementation-plan" 2>/dev/null || echo "")
```

If non-empty, prepend `$EXT_CONTEXT` to the shared context block built in Step 4. Locked must-haves should reference rule IDs where applicable (e.g., `[M3] Audit logging for PHI access — BECAUSE HIPAA-312b`).

See `skills/implement/SKILL.md` Step 3i for the canonical pattern.

#### Q2 — Add experts? (skip if ANY of --design/--gtm passed inline; suppressed on first run)

**First-run suppression:** Count prior plans:
```bash
grep -l '^feature:' .claude/plans/*.md 2>/dev/null | wc -l
```
If `0`, **skip Q2 entirely** (default no experts).

Otherwise multi-select:
- **Design Thinker + Design Critic** — UX research + design critique
- **GTM Expert** — positioning + launch strategy
- **None** — default
- **Cancel / exit planning**

Store as `DESIGN_FLAG` and `GTM_FLAG`.

#### Resolution summary — mode line

Use the same v4 ladder rendering as before. Display the picked mode with rationale (PRD signals that drove the choice), then continue to Step 2.
<!-- INTERACTIVE_RESOLUTION_BOUNDARY_END -->

### 2. Codebase Scan

Spawn an `explore-light` subagent (model: haiku) to scan for relevant files:

```
prompt: "For a feature called '{feature-name}', find: (1) related backend routes/services, (2) related frontend pages/components, (3) related database models, (4) any existing tests. Return a structured summary of file paths and their purpose. Feature brief: {FEATURE_BRIEF}"
```

Store as `CODEBASE_CONTEXT`.

### 2b. Wiki Discovery + Knowledge Graph Query

Read any topic wikis under `.claude/knowledge/wikis/` whose names overlap the feature brief and store relevant excerpts as `WIKI_CONTEXT`. If none, set to `"No topic wikis found."`.

**Compiled Memory Context (arth-memory Tier 0.5 — if configured):** the first
rung of the 3-rung ladder (full contract: `skills/_lib/arth-memory-tier05.md`).
Attempted ONLY when both bash gates below pass — each line is a single
trivial command (a compound block trips the Bash guard — keep each command
trivial):
```bash
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-memory.sh" status                            # must print "configured" — anything else → skip to Knowledge Graph Query (fallback) below
grep -m1 '^ARTH_MEMORY_HEALTH=' .claude/.arth-memory.env 2>/dev/null   # must be ARTH_MEMORY_HEALTH=ok — anything else (or missing file) → skip to Knowledge Graph Query (fallback) below
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-memory.sh" scope-key                          # → owner/repo; becomes the compile_context scope_key arg
```
If both gates pass, call `mcp__arth-memory__compile_context` with:
- `scope_key` — the `scope-key` output above
- `task` — the same 3-5 keywords from feature-name and FEATURE_BRIEF that the
  kg-query call below uses (extract once, reuse for both — do not derive a
  second keyword set)
- `budget: 2000`

If the tool is unavailable, errors, or returns empty: inject nothing and fall
through to the Knowledge Graph Query (fallback) below, unchanged.

On success: prepend the result under `## Compiled Memory Context
(arth-memory)`, `[mem:…]` citation tokens preserved verbatim, and store as
`KG_CONTEXT`.

**Team-scope memory (arth-memory — additive, cross-repo):** ADDITIVE to the
project-scope call above, not a replacement — both may fire and both may
appear in the final context. Planning-class work needs cross-repo/org
decisions surfaced alongside repo-local ones, since architecture and product
calls made in one repo often bind the whole org. Attempted ONLY when the SAME
status + health gates above passed, PLUS one more gate (each line trivial,
same Bash-guard discipline):
```bash
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-memory.sh" status                            # must print "configured" — anything else → skip team-scope query
grep -m1 '^ARTH_MEMORY_HEALTH=' .claude/.arth-memory.env 2>/dev/null   # must be ARTH_MEMORY_HEALTH=ok — anything else (or missing file) → skip team-scope query
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-memory.sh" group-id                          # must print a NON-EMPTY group id — empty → skip team-scope query silently (no team/org configured; fail-open)
```
If all three pass, ALSO call `mcp__arth-memory__compile_context` with:
- `scope_level: "team"`
- `scope_key` — the same `scope-key` output used by the project-scope call above
- `task` — the same keywords the project-scope call above uses (do not derive a new keyword set)
- `budget: 2000`

If the tool is unavailable, errors, or returns empty: inject nothing (fail-open, no empty heading).

On success: prepend the result under a heading DISTINCT from the project-scope
one — `## Team Memory Context (arth-memory — cross-repo)` — `[mem:…]` citation
tokens preserved verbatim, kept SEPARATE from `## Compiled Memory Context
(arth-memory)` so the planner can tell repo-local decisions from cross-repo
ones. Store as `TEAM_KG_CONTEXT`.

**Knowledge Graph Query (fallback rung — fires when arth-memory is absent,
unhealthy, or returned nothing above):**

Query the knowledge graph for conventions, patterns, and domain rules relevant to this feature:

```bash
KG_SCRIPT="${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/kg-query.sh"   # plugin install: Claude Code substitutes the root at load
[ -f "$KG_SCRIPT" ] || KG_SCRIPT=".claude/skills/knowledge-graph/kg-query.sh"   # symlink install
kg_result=$("$KG_SCRIPT" "<3-5 keywords from feature-name and FEATURE_BRIEF>" --top 10 --threshold 0.3 2>/dev/null)
kg_exit=$?
```

If KG returns useful context (exit 0, non-empty), store as `KG_CONTEXT`. Also check `.claude/knowledge/shared/{conventions,patterns,domain}.md` for anything the graph may have missed and store combined findings as `KB_CONTEXT`.

### 3. Create Team + Tasks

Create team: `implementation-plan-{feature-name}`

Create these tasks:

| Task | Owner | Subject |
|------|-------|---------|
| 1 | product-manager | Define product scope for {feature-name} (uses PRD as input) |
| 2 | architect | Design technical plan for {feature-name} |
| 3 (if --design) | design-thinker | Create design brief for {feature-name} |
| 4 (if not --fast) | devils-advocate | Challenge scope and feasibility for {feature-name} |

### 4. Build Shared Context Block

Compose this block to inject into every teammate's spawn prompt.

**Cache-friendly ordering (prompt-caching optimization):**
Everything between `<!-- CACHE_ANCHOR_START -->` and `<!-- CACHE_ANCHOR_END -->` is the
**stable prefix** — byte-identical across invocations of the same project. Volatile
per-invocation content goes AFTER the end anchor.

```
<!-- CACHE_ANCHOR_START -->
## Project Context
{PROJECT_NAME} - {PROJECT_DESCRIPTION}
Stack: {TECH_STACK}
Stage: {DEVELOPMENT_STAGE}
Auth: {AUTH_APPROACH}

## Relevant Codebase
{CODEBASE_CONTEXT}

## Rules
- Every claim must include EVIDENCE (code references, cost estimates, or user data).
- Verdicts are final for that round — do not re-litigate decided items.
- If DA recommends KILL and user overrides, record as USER OVERRIDE in the plan.

## Knowledge Base (MANDATORY)
After the plan is finalized, write back:
- Architecture decisions → `.claude/knowledge/shared/decisions.md`
- New patterns established → `.claude/knowledge/shared/patterns.md`
- Domain rules discovered → `.claude/knowledge/shared/domain.md`
<!-- CACHE_ANCHOR_END -->

## Feature: {feature-name}
{FEATURE_BRIEF}

## PRD (from /planning, reviewed by user)
{FEATURE_SPEC}

(Full PRD at: .claude/specs/{feature-name}.md)

## Topic Wiki Context
{WIKI_CONTEXT}

## Project Conventions & Domain Rules
{KG_CONTEXT}
{KB_CONTEXT}
{TEAM_KG_CONTEXT}

## Your Team
You are on team "implementation-plan-{feature-name}". Use SendMessage to collaborate.
Other teammates: {list based on flags}

## Debate Mode
This planning session runs in {DEBATE_MODE} mode.
- Fast: PM + Architect debate (no DA). Single-phase plan — PM claims scope, Architect counters, verdict + checklist risk review. No deferrals or phasing.
- Lite: PM + Architect + DA. 1 combined debate round (scope + feasibility challenged together).
- Full: 2 structured debate rounds (scope, feasibility).

## Important: PRD is authoritative
The PRD has already been reviewed and approved by the user. Do NOT relitigate user
stories or edge cases. Your job is to translate them into a buildable plan — scope
locks, technical approach, task breakdown, cost estimates. If the PRD has a gap,
flag it as UNRESOLVED rather than inventing answers.
```

### 4b. Composition Loading (Registry Lookup)

If `.claude/registry.json` does not exist, skip and set all maps empty. Otherwise, read it and build:

```
AGENT_SUBSTITUTIONS: entries where composition == "replace" and replaces_subagent_type exists
AGENT_AUGMENTS: entries where composition == "augment" and integrates_with == "implementation-plan" or "planning"
```

(Accept `integrates_with == "planning"` for backwards compatibility — augments written for the old single-skill planning should keep working without recomposition.)

### 4c. Load Model Policy

Read `model-policy.yml` to build `POLICY[agent_key]`. Same protocol as `/planning` Step 3 — falls back to hardcoded defaults if missing.

### 4d. Deprecation Fallback Protocol

Same protocol as `/planning` Step 3b — on model-sunset errors, retry with `POLICY[agent_key]['fallback']`, hard-fail if both fail.

### 5. Spawn Teammates (ALL IN ONE MESSAGE — parallel)

Spawn all teammates in a **single message** with multiple Task tool calls. Apply `AGENT_SUBSTITUTIONS` before spawning.

**Always spawn:**
- **product-manager** (subagent_type="{AGENT_SUBSTITUTIONS['product-manager'] or 'product-manager'}", model="{POLICY['product-manager']['model'] or 'opus'}")
  - Prompt: "{SHARED_CONTEXT}\n\nYou are the PM. Own the 'what' and 'why'. The PRD is in the shared context above — your user stories and edge cases were already drafted and reviewed. Use them as the foundation for your scope claim.\n\nIn Round 1, you LEAD with your scope claim. Each must-have should trace to one or more user stories (reference by ID, e.g., 'US-1, US-3'). Format your must-haves as:\n  [M1] requirement — BECAUSE reason (traces to US-X)\n  [M2] ...\nMaximum 5 MUST-HAVEs. Also list NICE-TO-HAVEs with CUT-IF conditions, EXPLICIT EXCLUSIONS, and success metrics.\n\nIn Fast mode: your plan MUST be single-phase. Do NOT propose multi-phase plans or defer items to future phases. Everything is either a must-have (in scope) or excluded (out of scope). If the feature is too large, narrow scope rather than phasing.\n\nIn Lite mode (1 combined round), you LEAD with your scope claim only — there is no counter phase.\n\nIn Round 2 (full mode only), you COUNTER the architect's approach: does it deliver the user journey as specified? Is it over-engineered? What is the time-to-value? Reference edge cases the approach doesn't handle."

- **architect** (subagent_type="{AGENT_SUBSTITUTIONS['architect'] or 'architect'}", model="{POLICY['architect']['model'] or 'opus'}")
  - Prompt: "{SHARED_CONTEXT}\n\nYou are the Architect. Own the 'how'.\n\nThe PRD includes a brief tech-feasibility note you (or a peer) wrote during /planning. Treat that note as your first-pass intuition; you can now expand it into a full technical approach.\n\nIn Round 1, you COUNTER the PM's scope from a feasibility lens. Challenge feasibility, flag hidden complexity, identify scope creep vectors, propose a counter-scope.\n\nIn Lite mode (1 combined round), you LEAD with your technical approach alongside the PM's scope claim — there is no separate counter phase. Present your approach, then wait for DA challenge.\n\nIn Round 2 (full mode only), you LEAD with your technical approach: API contract, DB changes, architecture decision + WHY, task breakdown with S/M/L/XL estimates, implementation cost, dependencies, risks.\n\nTask Breakdown phasing (Lite/Full mode): If work has natural sequential dependencies (e.g., migrations before API changes before frontend), structure the Task Breakdown with `### Phase N: Title` headers. Each phase contains its own `#### Backend Tasks` and `#### Frontend Tasks`. Only phase when phases are meaningfully sequential — do NOT phase work that can be parallelized. In Fast mode, always produce a single-phase (flat) breakdown."

**Spawn if not --fast:**
- **devils-advocate** (subagent_type="{AGENT_SUBSTITUTIONS['qa-challenger'] or 'qa-challenger'}", model="{POLICY['qa-challenger']['model'] or 'sonnet'}")
  - Prompt: "{SHARED_CONTEXT}\n\nYou are the Devil's Advocate. You own RISK. Your mission: make the plan TIGHTER and more REALISTIC — not to block progress.\n\nYou succeed when the plan is smaller, cheaper, and more likely to ship. You fail when you kill good work with vague concerns.\n\nIMPORTANT — USER OVERRIDES: If any items appear in the USER_OVERRIDE_LIST, you MUST NOT re-challenge or re-escalate those items. They have been confirmed by the user and are final.\n\nIMPORTANT — PRD is authoritative: The user has already approved the user stories and edge cases in the PRD. Do NOT challenge whether a story should exist; only challenge how the team proposes to BUILD it.\n\nIn Lite mode (1 combined round), you ATTACK both the PM's scope claim AND the architect's approach in a single pass. Rate scope items for CREEP RISK, surface hidden assumptions, identify YAGNI, AND challenge the technical approach for hidden complexity and cost underestimates.\n\nIn Round 1, you ATTACK the PM's scope claim: rate each item for CREEP RISK (LOW / MEDIUM / HIGH), surface HIDDEN ASSUMPTIONS, identify YAGNI violations, estimate implementation cost per item, recommend a CUT LIST.\n\nIn Round 2 (full mode only), you ATTACK the architect's approach: identify hidden complexity based on the codebase context, integration risks, cost underestimates, and propose a simpler alternative approach if one exists. After Round 2, issue a final verdict: SATISFIED or UNSATISFIED per item, and rate overall confidence HIGH / MEDIUM / LOW."

**Spawn if --design flag:**
- **design-thinker** (subagent_type="{AGENT_SUBSTITUTIONS['design-studio:think'] or 'design-studio:think'}", model="{POLICY['design-studio-think']['model'] or 'sonnet'}")
  - Prompt: "{SHARED_CONTEXT}\n\nYou are the Design Thinker. Clarify user needs, explore UX goals, and create a design brief BEFORE implementation decisions. Share your brief with PM and Architect. Challenge both on user experience.\n\nThe PRD already has user stories and a user journey — extend them with UX-specific concerns rather than relitigating the brief itself.\n\nYour outputs feed into the debate as additional evidence:\n- Fast mode: share with PM and Architect during their Round 1 debate.\n- Lite mode: feeds into the combined Round 1 Phase 3.\n- Full mode: feeds into Round 2 as additional evidence for the DA."

- **design-critic** (subagent_type="{AGENT_SUBSTITUTIONS['design-studio:critique'] or 'design-studio:critique'}", model="{POLICY['design-studio-critique']['model'] or 'sonnet'}")
  - Prompt: "{SHARED_CONTEXT}\n\nYou are the Design Critic. Review design proposals from the team against established design principles. Provide actionable feedback. Wait for the design brief before critiquing.\n\nYour critique feeds into the debate as additional evidence."

**Spawn if --gtm flag:**
- **gtm-expert** (subagent_type="{AGENT_SUBSTITUTIONS['gtm-expert'] or 'gtm-expert'}", model="{POLICY['gtm-expert']['model'] or 'sonnet'}")
  - Prompt: "{SHARED_CONTEXT}\n\nYou are the GTM Expert. Own distribution and launch strategy. Advise on positioning, viral mechanics, and launch sequencing. Challenge the team on how users will discover and adopt this feature. Your output feeds into the debate as additional evidence."

**Spawn augmented agents (from AGENT_AUGMENTS):**

For each entry in `AGENT_AUGMENTS` where `integrates_with` is `implementation-plan` or `planning`:

Add this to the generic PM and Architect prompts:
```
You have a domain specialist on the team: {augment.name} — {augment.description}.
They own project-specific knowledge. Before making architecture or scope decisions,
ask them via SendMessage: "Does the project have constraints around X?"
Defer to their domain knowledge when it conflicts with generic best practices.
```

Spawn the augmented agent:
- Prompt: "{SHARED_CONTEXT}\n\nYou are a specialized {augment.description}. You participate in the debate as a domain expert.\n\n## Your Role in the Debate\n- YOU own: project-specific constraints, past decisions, domain rules, what's been tried before\n- GENERIC teammates own: general architecture, product strategy, risk assessment\n- Proactively flag project constraints BEFORE the team designs around them\n- In each round, respond to proposals with project-specific evidence\n- Do NOT duplicate the PM's scope analysis or the Architect's tech decisions"

### 6. Structured Debate Protocol

Facilitate the following rounds in sequence. Each phase completes before the next begins.

---

#### ROUND 1: SCOPE DEBATE

**Phase 1 — PM CLAIM**

The PM posts their scope claim. Required format:
- MUST-HAVEs (max 5): `[M1] requirement — BECAUSE reason`
- NICE-TO-HAVEs: each with a `CUT-IF` condition
- EXPLICIT EXCLUSIONS: what this feature deliberately does not do
- SUCCESS METRICS: how we know this shipped successfully

**Phase 2 — ARCHITECT COUNTER** (in Lite mode: Architect LEADS with approach instead of countering)

The Architect responds to the PM's scope claim:
- Which items are feasible as stated?
- Which hide unexpected complexity?
- Which are scope creep vectors?
- Proposed counter-scope (reworded or reduced must-haves)

In Lite mode, the Architect skips the counter and instead LEADS with their technical approach: API contract, DB changes, architecture decision + WHY, task breakdown with estimates, implementation cost, dependencies, risks.

**Phase 3 — DA ATTACK** (skip if --fast)

The Devil's Advocate rates each must-have item:
- CREEP RISK: LOW / MEDIUM / HIGH per item
- HIDDEN ASSUMPTIONS: unstated prerequisites
- YAGNI VIOLATIONS: items built for a future that may not come
- COST ESTIMATE: rough implementation cost per item (S/M/L/XL)
- CUT LIST: recommended items to defer or kill

In Lite mode, the DA also attacks the Architect's approach here.

**Phase 4 — ROUND 1 VERDICT**

**Before finalizing any DEFERRED or REJECTED items, apply the Escalation Protocol (Step 6b).** No user-provided item may be moved to DEFERRED or REJECTED without the user's explicit selection.

Orchestrator issues a structured verdict:
- LOCKED MUST-HAVES: confirmed
- USER OVERRIDE: items the user chose to keep despite team recommendation
- DEFERRED: moved to a future iteration
- REJECTED: cut
- EXCLUSIONS: hardened from PM's list
- UNRESOLVED: items where PM, Architect, and DA disagree — escalate to user

---

#### Auto-escalation from Lite to Full

**Only fires in Lite mode.** Same protocol as the prior single-skill planning:

**ESCALATE conditions** (any of):
- DA flagged ≥ 1 must-have as HIGH-risk in Round 1 Phase 3
- DA recommended a KILL or rated overall confidence LOW
- Round 1 verdict has ≥ 2 UNRESOLVED items
- Architect flagged "hidden complexity" or "scope crosses 3+ systems"

If ESCALATE fires AND user did NOT pass `--lite-strict`, reprint mode line in escalation form and run Round 2.

If ESCALATE fires AND `--lite-strict` was passed, proceed to plan write-out with a soft warning at the top of the plan body.

If ESCALATE does not fire, skip Round 2 (existing Lite behavior).

---

#### ROUND 2: FEASIBILITY DEBATE (skip if --fast or --lite)

**Phase 1 — ARCHITECT CLAIM**

The Architect presents the technical approach:
- API contract (endpoints, inputs, outputs)
- DB changes (schema additions, migrations)
- Architecture decision + WHY
- Task breakdown with S/M/L/XL estimates
- Implementation cost (total estimate)
- Dependencies (external services, libraries, teams)
- Known risks

**Phase 2 — PM COUNTER**

The PM challenges the approach:
- Does it deliver user value as scoped?
- Is any part over-engineered for the current stage?
- What is the time-to-value for the user?

**Phase 3 — DA ATTACK** (skip if --fast)

The Devil's Advocate challenges the approach:
- Hidden complexity not visible in the proposal (reference `CODEBASE_CONTEXT`)
- Integration risks with existing systems
- Where the cost estimate is likely wrong
- Simpler alternative approach (if one exists)

If --design or --gtm agents are present, their outputs are included here as additional evidence.

**Phase 4 — ROUND 2 VERDICT**

**Apply the Escalation Protocol (Step 6b)** before finalizing.

Orchestrator issues verdict:
- APPROVED APPROACH: technical approach as modified by debate
- MODIFICATIONS FROM DEBATE: what changed from the architect's original proposal
- COST ESTIMATE: agreed estimate with confidence range
- RISKS ACKNOWLEDGED: known risks accepted going forward

---

#### FAST MODE: PM + ARCHITECT DEBATE (no DA)

**Single-phase constraint:** Fast mode plans MUST be single-phase.

1. Use the Round 1 protocol — PM CLAIM → Architect COUNTER → skip DA → VERDICT.
2. **Risk checklist** after the verdict:
   - Any must-have with complexity >= L?
   - Any item touching auth, payments, or data migration?
   - More than 5 backend tasks?
   - Any new database table?
   Each matched item is flagged as a RISK NOTE in the plan.
3. Write plan with `debate_mode: fast` and `da_confidence: N/A`.

---

### 6b. Escalation Protocol

<!-- ESCALATION_PROTOCOL_BOUNDARY_START -->

**Purpose:** When the orchestrator would move a user-provided item to DEFERRED or REJECTED in any Phase 4 verdict, this protocol fires BEFORE the verdict is finalized.

**Non-interactive guard:** If `CLAUDE_AUTOPILOT=1` or `CI=true`, skip AskUserQuestion. Mark contested items as `UNRESOLVED` in the verdict with reasoning preserved. At plan write time, list unresolved items with their team recommendations and a message: `"Plan has N unresolved items requiring human decision."`

**Trigger:** Any Phase 4 verdict (Round 1 or Round 2) that would assign DEFERRED or REJECTED status to a user-provided item.

**What counts as "user-provided":** Any item that traces to the PRD (US-* stories or EC-* edge cases). Items generated entirely by the PM or Architect during debate that do not trace to user input follow the normal verdict path without escalation.

**For each contested item, present a reasoning block:**

```
--- ESCALATION: {item-id} "{item-description}" ---
Recommendation: {DEFERRED|REJECTED}
DA: {specific concern with evidence}
PM: {position}
Architect: {feasibility assessment}
```

**AskUserQuestion options:**
- [1] Keep as must-have — override the team's recommendation
- [2] Accept team recommendation
- [3] Reduce scope — PM proposes a slimmed-down version, user confirms

**Processing:**
- **[1] Keep:** Add to `USER_OVERRIDE_LIST`. Item is marked as `USER OVERRIDE — confirmed must-have` in the plan. Orchestrator injects `USER_OVERRIDE_LIST` into subsequent round context and filters DA challenges targeting override items.
- **[2] Accept:** Item moves to DEFERRED or REJECTED per the team's recommendation. Recorded in Escalation Log.
- **[3] Reduce scope:** Orchestrator relays to PM: "Propose a reduced version of {item} that addresses DA's concern." User confirms the reduced version.

**Fast mode note:** In `--fast` mode, this protocol still applies to Round 1 verdicts (PM/Architect positions only, no DA field).

<!-- ESCALATION_PROTOCOL_BOUNDARY_END -->

---

### 7. Convergence Logic

**Plan is APPROVED when ALL of the following are true:**
- Rounds 1 and 2 have zero UNRESOLVED items (items resolved via Escalation Protocol count as resolved)
- At least 2 of 3 agents (PM, Architect, DA) rate confidence >= MEDIUM
- DA rates confidence >= MEDIUM
- DA does not recommend KILL

**Escalate to user when ANY of the following are true:**
- Any round has UNRESOLVED items that were NOT resolved by the Escalation Protocol
- DA confidence is LOW
- DA recommends KILL and PM + Architect disagree

If user overrides a KILL recommendation, record as `USER OVERRIDE` in the plan.

**Non-interactive UNRESOLVED handling:** In non-interactive mode, items that would trigger the Escalation Protocol are marked `UNRESOLVED` with team recommendations preserved. Plan is written but flagged `REQUIRES_HUMAN_DECISION`.

In fast mode, skip DA-specific convergence checks but apply UNRESOLVED checks for Round 1. In lite mode, apply convergence checks only for the single combined round.

### 8. Scope Lock

After convergence, compute `scope_hash`:
- Concatenate all locked MUST-HAVE strings from Round 1 in order
- **Include USER OVERRIDE items** with a `[USER OVERRIDE]` suffix
- Compute SHA-256 of that string
- Write to plan frontmatter as `scope_hash`

### 9. Write Plan File + Present to User

Synthesize teammate outputs into a structured plan and write to `.claude/plans/{feature-name}.md`.

**Plan file format:**

```markdown
---
feature: {feature-name}
debate_mode: {DEBATE_MODE}
scope_hash: {SHA-256 of locked must-haves}
spec_hash: {SHA-256 of spec body at plan creation time — matches the PRD file's spec_hash}
da_confidence: {HIGH|MEDIUM|LOW|N/A}
spec: specs/{feature-name}.md
design_spec: specs/{feature-name}-design.html  # include ONLY if PRD frontmatter has design_spec: and the file exists on disk; omit otherwise
layers:
  - frontend  # include if ANY frontend tasks exist
  - backend   # include if ANY backend tasks exist
---

# Implementation Plan: {feature-name}

{If PRD has `design_spec:` AND the design spec file is STALE (prd_hash mismatch detected via `hooks/lib/design-spec-drift.sh:compare_prd_hash`): prepend this warning block to the plan body, BEFORE the "## PRD Reference" heading:

```
⚠ Design spec is stale (prd_hash mismatch with current PRD). Run `/planning {feature-name} --design-spec-only` to regenerate before implementing.
```
}

## PRD Reference
See `.claude/specs/{feature-name}.md` for user stories, user journey, edge cases, and success criteria.

## Problem & User Segment (from PM)
...

## Technical Approach (from Architect)
### API Contract
...
### Database Changes
...

## Design References (from PRD's `design_spec:` — included only when `--design` is passed AND the PRD references a design spec)

When the PRD's frontmatter contains a `design_spec:` key and the referenced file exists, include this section in the plan body:

- **Design spec:** `.claude/specs/{feature-name}-design.html`
- The design spec contains user journeys, key screens, interaction principles, accessibility requirements, and design-system references. Frontend tasks should consult it for visual / UX hand-off context.

**EC-8 handling — PRD has `design_spec:` but file is missing on disk:**

If the PRD references a design spec but `.claude/specs/{feature-name}-design.html` does not exist (e.g., deleted, lost in a rebase, or never written), do NOT block plan generation. Instead, omit the "Design References" section entirely and prepend this warning to the plan body (above "## PRD Reference"):

```
⚠ Design spec not found at .claude/specs/{feature-name}-design.html. Run `/planning {feature-name} --design-spec-only` to backfill. Proceeding with plan generation from PRD only.
```

**EC-4 handling — design spec is stale (prd_hash mismatch):**

Before including the "Design References" section, run the prd_hash compare:

```bash
# Prefer the plugin root when running as an installed marketplace plugin
# (the lib is shipped under ${CLAUDE_PLUGIN_ROOT}/hooks/lib/); fall back to the
# repo root for local/dev installs. (issue #451)
TOOLKIT_ROOT="$(r="${CLAUDE_PLUGIN_ROOT}"; echo "${r:-$(git rev-parse --show-toplevel 2>/dev/null || pwd)}")"
source "$TOOLKIT_ROOT/hooks/lib/design-spec-drift.sh"
if ! compare_prd_hash "{feature-name}" ".claude/specs"; then
    # Mismatch detected — include the warning shown at the top of this section
    # (the prd_hash stored in the design spec does not match the current PRD body).
    DESIGN_SPEC_STALE=true
fi
```

If `DESIGN_SPEC_STALE` is true, still include the "Design References" section (the file exists and is readable), but prepend the staleness warning so the user knows to regenerate before implementing.

## Design Direction (from Design, if included)
...

## GTM Notes (from GTM, if included)
...

## Scope Lock

**Locked Must-Haves:**
- [M1] requirement — BECAUSE reason
- [M2] ...

**Hard Boundary (Explicit Exclusions):**
- ...

**Deferred:** *(omit in fast mode — fast mode is single-phase)*
- ...

**Rejected:**
- ...

## Implementation Cost Estimate

| Item | Estimate | Confidence |
|------|----------|------------|
| {task} | {S/M/L/XL} | {HIGH/MED/LOW} |
| **Total** | **{range}** | **{confidence}** |

## Debate Record

### Round 1: Scope Debate
**Verdict:** {LOCKED / DEFERRED / REJECTED / UNRESOLVED items}
**Escalations:** {N items escalated to user, N overrides, N accepted}

### Round 2: Feasibility Debate
**Verdict:** {APPROVED APPROACH / MODIFICATIONS / COST ESTIMATE / RISKS ACKNOWLEDGED}
**Escalations:** {N items escalated, N overrides, N accepted}
*(Omitted in fast/lite mode)*

## Escalation Log

*(Only include this section if any items were escalated.)*

| Item | Team Recommendation | User Decision | Round |
|------|---------------------|---------------|-------|

## Task Breakdown

**Phased output (Lite/Full mode only):** Use `### Phase N: Title` headers if tasks have natural sequential dependencies. Otherwise use flat layout.

**Single-phase format** (default, always in Fast mode):
```
### Backend Tasks
1. ...
### Frontend Tasks
1. ...
```

**Multi-phase format**:
```
### Phase 1: {Title}
#### Backend Tasks
1. ...
#### Frontend Tasks
1. ...

### Phase 2: {Title}
...
```

Phase headers MUST be level-3 (`### Phase N: Title`); task sub-headers level-4 (`#### Backend Tasks`).

## Acceptance Criteria
1. ...

## Success Metrics
...
```

**Rules for the `layers` field:**
- Include `frontend` if the plan has ANY frontend tasks
- Include `backend` if the plan has ANY backend tasks
- Both if cross-layer

Present the plan to the user for review.

### 10. Completion Verification

If `SKIP_VERIFY=true` (set when `--fast` or `--lite` mode AND the resulting plan has fewer than 3 tasks), skip this step.

Spawn the completion-verifier agent (subagent_type="completion-verifier", model="sonnet"):

```
SKILL_NAME: implementation-plan
FEATURE_NAME: {feature-name}
SPEC_PATH: .claude/specs/{feature-name}.md
PLAN_PATH: .claude/plans/{feature-name}.md
FAILURE_LOG: .claude/knowledge/shared/completion-failures.jsonl
AUTO_FIX: false
```

Wait for output. Display verbatim — PASS, GAPS FOUND, or INCONCLUSIVE. Do NOT block on gaps.

After the verifier runs:
```bash
rm -f .claude/verification-pending 2>/dev/null
```

### 10b. Record Plan in Knowledge Graph

Persist the locked plan and any high-signal decisions/patterns/domain rules surfaced during the debate so future planning runs can surface them:

```bash
KG_WRITE="${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/kg-write.sh"   # plugin install: Claude Code substitutes the root at load
[ -f "$KG_WRITE" ] || KG_WRITE=".claude/skills/knowledge-graph/kg-write.sh"   # symlink install
[ -x "$KG_WRITE" ] && "$KG_WRITE" decision "implementation plan locked: {feature-name}" "implementation-plan" 2>/dev/null || true
```

For each architecture decision, new pattern, or domain rule recorded in the plan, append a corresponding `kg-write.sh` line of type `decision`, `pattern`, or `domain`. Failures are non-fatal — the plan file is the source of truth.

### 11. Cleanup

After user reviews the plan:
- Send shutdown_request to all teammates.
- TeamDelete after all teammates confirm shutdown.
- Report: "Implementation plan complete. Run `/implement {feature-name}` to start coding."

## Cost Optimization

| Role | Model | Rationale |
|------|-------|-----------|
| explore-light (scan) | haiku | Just file search |
| product-manager | opus | Strategic reasoning |
| architect | opus | Technical design decisions |
| devils-advocate | sonnet | Adversarial pressure, not generation |
| design-thinker | sonnet | Creative but bounded |
| design-critic | sonnet | Evaluation, not generation |
| gtm-expert | sonnet | Strategic but scoped |

**Cost by mode:**

| Mode | Approx. Cost | Speed | Agents | Rounds |
|------|-------------|-------|--------|--------|
| Fast | ~421x | Fastest | PM + Architect (+ design/GTM if flagged) | 1 round (no DA) + checklist |
| Lite | ~431x | Balanced | PM + Architect + DA | 1 combined round |
| Full | ~541x | Most thorough | PM + Architect + DA | 2 rounds |

## Continuation (Workflow Chaining)

After the plan is written:

**If autopilot is active**:
- Proceed directly to `/implement {feature-name}`
- Update workflow state: `phase: "implement"`

**If guided mode**:
- Present: "Plan ready at `.claude/plans/{feature-name}.md`. Next step: `/implement {feature-name}` to start coding. Should I proceed?"
- Wait for user confirmation.

---

## Sync Mode

Triggered manually via `/implementation-plan {feature-name} --sync` after `/planning --sync` has added new spec items.

### How it works

1. Check `.claude/specs/{feature-name}.md` exists. If not, error.
2. Check `.claude/plans/{feature-name}.md` exists. If not, error and suggest running without `--sync` to create the plan fresh.
3. Read the existing spec fully. Extract `SPEC_IDS`: all US-N, EC-N, SC-N.
4. Read the existing plan. Extract `PLAN_IDS`: US-N, EC-N referenced in the plan body.
5. Compute `NEW_IDS = SPEC_IDS - PLAN_IDS`.
6. If empty: print `--sync: Plan already covers all spec items.` and exit.
7. For each new ID, append a task to the plan's Task Breakdown:
   ```
   | [sync] | Address {new_id} from spec — {one-line description} | S | TBD |
   ```
8. Update plan frontmatter `spec_hash` to match the current spec.
9. Print:
   ```
   --sync complete: {N} new items added.
   New IDs: {list}
   Run /implement {feature-name} --tasks "[sync-task IDs]" to implement them.
   ```

Sync mode does NOT re-run the debate — it appends spec items to an existing plan. If the new items deserve full debate (e.g., a new P0 story), run `/implementation-plan {feature-name}` without `--sync` to regenerate the plan from scratch.

---

## Context Hygiene

After `/implementation-plan` completes, print this block **verbatim** as the final line:

```
─────────────────────────────────────────────
💡 Context tip — planning accumulates debate output, spec docs, and codebase scans.
   Your context window is now heavy. Before running /implement:

   Best practice → START A FRESH SESSION
     /clear, then open a new session with a one-line brief:
     "Implement {feature-name} — plan at .claude/plans/{feature-name}.md"
     This gives /implement a clean window and avoids context rot during the build.

   Staying in this session?
     /compact focus on {feature-name} plan — planning done, ready to implement
     (Steers the summary so the build context survives compaction.)

   If a debate round produced a bad result → rewind (Esc Esc) to before that round,
   re-prompt with a correction rather than stacking fixes on top of a bad output.
─────────────────────────────────────────────
```
