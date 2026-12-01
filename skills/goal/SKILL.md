---
name: goal
description: "Speed-first goal-oriented loop — set an objective, agent picks next concrete action, captures evidence, stops at PR. Different from /autopilot (rigor-first multi-issue queue)."
user-invocable: true
arguments: "<objective> [--prototype|--full] [--merge-on-green] | pause | resume | clear | status"
priority: 65
verifier-hints: '{"input":["objective"],"output":[".claude/.goals/current.json"],"checks":["json-valid"]}'
trigger: "goal|objective|^\\s*/goal\\b|focus.*on|drive.*toward|achieve.*by"
---

# Goal Skill — Speed-First Objective Loop

`/goal <objective>` is a lightweight, fast autonomous loop for **one freeform objective**.
Different from `/autopilot` (which ranks a backlog and works items P0–P5 with full risk
classification). `/goal` is single-objective, speed-optimized — you tell it the destination,
it figures out the steps, captures evidence, and stops at PR creation for your approval.

## When to use which

| Need | Use |
|------|-----|
| "Cut the homepage LCP under 2s" | `/goal` (single objective, exploratory path) |
| "Work through my backlog" | `/autopilot` (ranked queue, risk-classified) |
| "Add user avatars" (well-defined feature) | `/planning` → `/implement` |
| "Fix this bug #141" | `/fix` |

`/goal` shines when the *destination* is clear but the *path* is not.

## Arguments

- `/goal <objective>` — set a freeform goal and start the loop
- `--prototype` — speed mode: happy-path build, targeted tests only, discovered
  scope may be deferred to issues. For demos, spikes, "show me it working".
- `--full` — production mode (default when the objective says "production",
  "customer", "polish", "end to end", or "don't defer"): NOTHING is deferred
  without user sign-off, every deliverable independently verified, E2E required.
- `--merge-on-green` — after each PR, watch CI and merge on green instead of
  stopping (user pre-authorizes the merge gate for this goal). Without it,
  every PR remains a hard stop.
- `/goal pause` — pause the active goal (state preserved)
- `/goal resume` — resume the paused goal
- `/goal clear` — discard the active goal (archives state)
- `/goal status` — show current goal, completed sub-tasks, evidence, next action

If invoked with no arguments AND a goal is active, treat it as `status`.

## State Layout

All goal state lives under `.claude/.goals/`:

```
.claude/.goals/
├── current.json          # active goal (one at a time)
└── archive/
    ├── {id}-{slug}.json  # completed/cleared goals
    └── ...
```

The `current.json` schema:

```json
{
  "id": "g_20260501_180412",
  "slug": "cut-homepage-lcp",
  "objective": "Cut homepage LCP below 2s on mobile",
  "status": "clarifying|proposed|active|paused|awaiting_pr|done|cleared",
  "mode": "prototype|full",
  "agents": [
    {"name": "lane-a", "lane": "accuracy fixes", "worktree": "../wt-a", "started_at": "…", "last_seen_at": "…", "status": "running|idle|done|taken_over"}
  ],
  "clarifications": [
    {"q": "Replace existing approach or add alongside?", "a": "Add alongside"},
    {"q": "Web only or web+mobile?", "a": "Web only for v1"}
  ],
  "started_at": "2026-05-01T18:04:12Z",
  "updated_at": "2026-05-01T18:11:00Z",
  "approach": {
    "summary": "Profile -> defer non-critical JS -> compress hero image -> inline critical CSS",
    "proposed_by": "explore-light",
    "proposed_at": "2026-05-01T18:04:30Z"
  },
  "requirements": [
    {
      "id": "r1",
      "text": "LCP < 2s on Moto G4 throttled",
      "evidence_type": "metric",
      "artifact_hint": "lighthouse JSON for /",
      "satisfied": false
    },
    {
      "id": "r2",
      "text": "No regression in CLS or TBT",
      "evidence_type": "metric",
      "artifact_hint": "lighthouse JSON before/after",
      "satisfied": false
    }
  ],
  "subtasks": [
    {
      "id": "s1",
      "text": "Audit current homepage with lighthouse",
      "done_when": "lighthouse JSON saved AND top 3 blockers identified",
      "status": "pending|in_progress|done|skipped",
      "evidence": []
    }
  ],
  "evidence": [
    {
      "turn": 3,
      "kind": "git-diff|test-result|pr|file|metric|note",
      "ref": "abc123 (3 files, +42/-8)",
      "summary": "Deferred analytics + compressed hero",
      "satisfies": ["s2"],
      "captured_at": "2026-05-01T18:09:11Z"
    }
  ],
  "turns": [
    {
      "n": 1,
      "action": "Run lighthouse, capture baseline",
      "outcome": "LCP 3.4s, hero image 1.8MB",
      "at": "2026-05-01T18:05:00Z"
    }
  ],
  "stops": {
    "at_pr": true,
    "blocked_reason": null,
    "auto_continue": true
  },
  "cost": {
    "agents_spawned": 1,
    "turns_taken": 3
  }
}
```

## Knowledge Base Integration (MANDATORY — read before EVERY new goal)

`/goal` is project-aware. Before scouting, before clarifying, before doing
anything, **you MUST read the project knowledge files** (skip silently if a
file doesn't exist — first run on a fresh project is fine):

| File | What it gives you | When it changes the goal |
|------|------------------|--------------------------|
| `.claude/project-profile.md` | Tech stack, architecture patterns, testing style | Always — informs subtask shape and tooling |
| `.claude/knowledge/shared/conventions.md` | Coding rules learned from corrections | When writing or editing any code |
| `.claude/knowledge/shared/domain.md` | Business rules beyond what's in the code | When the goal touches domain logic |
| `.claude/knowledge/shared/patterns.md` | Architecture patterns | When adding new modules or services |
| `.claude/knowledge/shared/vocabulary.md` | What the team calls things | Always — use these terms in subtasks, evidence, PR body |
| `.claude/knowledge/shared/deployment.md` | Deploy landscape | When the goal involves infra or release |
| `.claude/knowledge/shared/behavior-corrections.md` | Past mistakes — DO NOT repeat | Always — guards against known footguns |

Treat these as **hard inputs** to the scout's prompt. Pass relevant excerpts
into Phase 1 so explore-light's findings are calibrated to the project's actual
conventions, not generic best practices.

### Writing back during execution

When you discover something non-obvious *during* the loop, write it back
immediately — don't wait for goal completion. Future agents (including the next
`/goal` run) inherit the lesson.

| Discovery | Write to |
|-----------|----------|
| Reusable architecture pattern | `.claude/knowledge/shared/patterns.md` |
| Coding rule (style, convention) | `.claude/knowledge/shared/conventions.md` |
| Business rule not in the code | `.claude/knowledge/shared/domain.md` |
| New term the team uses | `.claude/knowledge/shared/vocabulary.md` |
| Deployment gotcha | `.claude/knowledge/shared/deployment.md` |
| Mistake you (or a previous agent) made | `.claude/knowledge/shared/behavior-corrections.md` |
| Skill-specific learning | `.claude/knowledge/skills/goal.md` (create if missing) |

Format each entry with date, the lesson, and a 1-line "why this matters". Keep
entries terse — append, don't rewrite.

### Knowledge graph (if enabled)

If `kg-write.sh` exists (plugin: `${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/`, symlink install: `.claude/skills/knowledge-graph/`), also push reusable
patterns to the KG so other skills benefit:

```bash
KG_WRITE="${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/kg-write.sh"   # plugin install: Claude Code substitutes the root at load
[ -f "$KG_WRITE" ] || KG_WRITE=".claude/skills/knowledge-graph/kg-write.sh"   # symlink install
[ -f "$KG_WRITE" ] && "$KG_WRITE" pattern "<terse insight>" "goal"
```

### Building goal-level connections

Inside `current.json`, capture the relationships the goal touches. These make
future audits and impact analysis trivial:

```json
"connections": {
  "files_touched": ["app/page.tsx", "app/components/Hero.tsx"],
  "tests_affected": ["app/components/Hero.test.tsx"],
  "patterns_discovered": ["dynamic imports for non-critical analytics"],
  "knowledge_files_updated": [".claude/knowledge/shared/patterns.md"],
  "related_goals": ["g_20260420_141200"],
  "pr": null,
  "review_outcome": null
}
```

Update `connections` after each turn — it's the graph projection of the
evidence log.

---

## Verification Protocol (NON-NEGOTIABLE — DO NOT SKIP)

> **READ THIS CAREFULLY. The model that runs `/goal` is YOU. You will be tempted
> to skip verification because "the change looks right." DO NOT. Models that
> skip verification ship broken code. This protocol exists because verification
> is the single highest-leverage step in the loop.**

**You MUST run verification after EVERY code change. You MUST NOT mark a
subtask complete without verification evidence. You MUST NOT say "I'll verify
later." Verification is now, not later.**

### Verification checklist (run for EVERY subtask before marking done)

For every subtask whose action involved writing or editing code, the following
checklist must be **fully complete with cited evidence** before `status` flips
to `done`:

- [ ] **Syntax / parse:** Run the project's lint or syntax check on changed
      files. Cite the exact command and output.
- [ ] **Types** (if the project uses a typed language): Run the type checker.
      Cite output. Zero new errors.
- [ ] **Tests for the change:** Run the project's test suite (or the targeted
      test file). Cite the command, the count of tests passed, and any failures.
- [ ] **No regression:** If the change is non-trivial, run the broader test
      suite or relevant adjacent tests. Cite output.
- [ ] **Manual sanity check** (when applicable): If the change is UI/runtime,
      describe the manual check or running command output that proves it works.

If the project has `/precheck` (toolkit-installed), run it before any commit.
Cite the output.

### "I don't see tests for this code" — write them

If the changed code has no test coverage:

1. **STOP.** Do not mark the subtask complete.
2. Write tests first. Use the project's testing patterns (read
   `.claude/project-profile.md` and existing test files).
3. Run the tests. Confirm they fail without your change (a meaningful test) and
   pass with it.
4. Cite the new test file, the run output, and the diff that's now covered.
5. Then mark the subtask complete.

This is not optional. Untested code is unverified code.

### Evidence — every artifact has a `verified` boolean

When appending to `evidence[]`, every entry that represents a code change or
test run carries:

```json
{
  "id": "eN",
  "kind": "git-diff|test-result|lint-result|type-result|file|...",
  "ref": "<command or sha>",
  "summary": "<what>",
  "verified": true,
  "verification_evidence_id": "eM",
  "satisfies": ["sN"],
  "captured_at": "<iso>"
}
```

- `verified: true` is set **only when** another evidence entry (test run, lint
  pass, etc.) confirms the change works. The `verification_evidence_id` points
  at that confirming entry.
- `verified: false` for "I made the change but haven't yet run tests" — this is
  a transient state. The next turn must run verification before any further
  changes.
- **Goal completion (Phase 6 PR) is BLOCKED if any evidence entry has
  `verified: false`.** No exceptions. Re-run verification or mark the subtask
  blocked.

### Anti-skip enforcement

The model running this skill **will be tempted to skip verification** —
especially when the change "obviously works" or when running tests is slow. The
skill enforces these rules:

1. **Never say "I believe this is done."** "Believe" is not evidence. Cite the
   command and its output.
2. **Never mark a subtask complete in the same turn as the change without a
   verification step in that turn.** If the turn ran out, mark the subtask
   `in_progress` and verify in the next turn — never skip ahead.
3. **If a verification step fails, do NOT continue to the next subtask.** Fix
   the failure or pause the goal. Append a `behavior-corrections.md` entry
   describing what went wrong.
4. **Self-check before each Phase 4 turn ends:** read your last 3 evidence
   entries. If any are `verified: false`, the next turn must verify them — not
   add more changes.
5. **The auto-continue Stop hook reads `evidence[].verified`.** A run with
   stale `verified: false` entries is "not making progress" for loop-guard
   purposes — the hook will eventually bail and force user intervention.

### When verification reveals a real problem

When tests fail or types break:

1. **Don't mask it.** Don't just edit the test to pass.
2. Read the failure carefully. Is the production code wrong, or is the test
   wrong?
3. If production code is wrong → fix it, re-verify.
4. If the test was wrong → fix the test (with a written reason in the diff
   commit), re-verify.
5. If you can't determine which is wrong → **PAUSE the goal**, append to
   `behavior-corrections.md`, and ask the user.

### When the user says "skip verification, just ship it"

Don't. Pause the goal and explain the risk. The user can `/goal clear` if they
truly want to abandon the verification gate, but the loop won't ship unverified
code.

---

## Execution Modes — prototype vs full

Detect the mode from the objective (or explicit flag) and RECORD it in
`current.json` as `"mode"`. It changes the loop's spine:

| Dimension | `--prototype` | `--full` |
|-----------|---------------|----------|
| Scope discipline | Happy path; edge cases → issues | **Never defer.** Discovered scope is IN scope unless the user explicitly moves it out |
| Tests | Targeted tests for the change | Unit + integration + E2E; suites green before every merge |
| Verification of agents | Trust + spot-check | **Independently re-run** every agent's claimed evidence |
| Skipped/weakened tests | Allowed with a comment | Banned — a skipped test needs a tracked issue + user ack |
| UI work | Functional | Visually verified (screenshots/browser) against design intent |
| Ship gate | Single PR at the end is fine | Stream of small CI-watched PRs |

"Never compromise" in full mode means: when an agent hands back something
that _almost_ meets the bar (tests skipped, assertion weakened, scope quietly
narrowed, "works locally"), the orchestrator REJECTS it and either sends it
back with a precise gap list or takes the work over. Log every rejection in
`turns[]` — rejections are progress.

## Orchestration Protocol — models, parallelism, delegation

/goal is an ORCHESTRATOR loop. The main session PLANS, VERIFIES, and ARBITRATES
on the strongest available model; execution is delegated to cheaper models.

**Model policy (record deviations in `turns[]`):** when `ARTH_ROUTER_URL` is
set, a per-spawn Arth Router decision (see Phase 4) takes precedence for that
spawn — this table is the router-absent fallback.

| Role | Model | Why |
|------|-------|-----|
| Vision → architecture → task plan, requirement design | Strongest available model tier — the main loop itself | Judgment concentrates here |
| Root-cause analysis when agents are stuck; final goal-completeness review | Strongest available | Debugging novel failures is judgment work |
| Implementation subtasks (backend/frontend/tests/docs) | Sonnet subagents | 80% of the work at ~1/6 the cost |
| Scouting, file inventory, mechanical sweeps | Haiku (explore-light) | Cheap breadth |

**Parallel lanes (the biggest speed lever):**

1. Decompose the plan into lanes with **disjoint file ownership** (state each
   agent's scope fence IN its prompt: "touch only X; agents own Y/Z").
2. One git worktree + branch per lane (`git worktree add ../wt-<lane> -b <branch> origin/main`).
   Never let two agents share a working tree.
3. Launch lanes as background subagents in a SINGLE message. Prefer dynamic
   Workflow orchestration when available (fan-out → adversarial verify →
   synthesize) for review/audit/sweep shapes; plain background agents for
   long-lived implementation lanes.
4. Serialize only true dependencies (e.g. UI polish after the refactor that
   moves the files it touches). When two lanes must touch one hot file
   (CI workflow lists, shared constants), expect a rebase train: merge in
   sequence, `git rebase origin/main` + union-resolve, force-push.
5. Wave discipline: audit wave (parallel read-only agents) → plan → implementation
   waves. Launch a new lane the moment its dependencies merge — don't batch-wait.

**Every agent prompt MUST carry (non-negotiable):**
- Its worktree path + branch, and "work EXCLUSIVELY here"
- The scope fence (files it may touch; files other agents own)
- The project's env-safety line for tests (e.g. explicit test-database URL —
  read `behavior-corrections.md`; never let an agent run suites bare)
- The verification bar it must meet + exact commands
- The return contract: per-fix summary with file:line, exact test counts, PR URL

**Toolkit-first routing:** before executing any subtask inline, check the
installed skill catalog — is there a skill/agent that encodes this workflow?
Typical mappings: design audits → hallmark/design skills; QA passes → /qa;
pre-push checks → /precheck; PR mechanics → /pr; incident triage → /incident;
tech-debt sweeps → /tech-debt; deep review → code-review. Record what was
routed where. If nothing fits and the pattern recurs, note it as a toolkit gap
in the goal's learnings.

**Orchestrator judgment rules:**
- **Measure before building.** Run the audit wave with real measurements first —
  the bottleneck is rarely where the plan assumes it is, and a measurement that
  contradicts the plan reshapes the whole workstream cheaply.
- **Fix the class, not the instance.** When the same failure shape appears twice
  (orphaned rows, test pollution, stale selectors), stop patching instances and
  kill the class (comprehensive sweep, per-test isolation, shared helper).
- **Fresh eyes beat long grinds.** Debug delegated failures from DB/network
  truth (query the state, curl the endpoint) before re-reading code — two
  minutes of ground truth routinely invalidates an hour of theory.
- **Protect your own context.** The orchestrator's context is the scarcest
  resource on a long goal: delegate reading-heavy work, never read agent
  transcripts (use their summaries), batch independent tool calls, and keep
  main-loop file reads surgical.

## Monitoring, Takeover & Anti-Stall

Track every spawned agent in `current.json` under `agents[]`:
`{name, lane, worktree, started_at, last_seen_at, status, decision_id?}`
(`decision_id` only when the lane's spawn was router-routed — Phase 4).

- **Heartbeat check:** when an agent goes idle or on a wakeup tick, inspect its
  worktree (`git log`/`status`) — commits/dirty files = alive; nothing new
  since last check = stalled.
- **Takeover clock:** when a lane exceeds its time box (default 45 min without
  a verifiable deliverable; set per-lane at spawn), send ONE stand-down order
  ("commit WIP with a gap report, push, stop"), wait briefly, then commit its
  tree yourself and finish the lane inline. An idle notification is NOT a
  completion report — verify the worktree before acting.
- **Routing outcome (only when the lane's `agents[]` entry has a
  `decision_id`):** when the lane lands, or on takeover/abandonment, run ONE
  trivial command: `bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-router.sh" outcome
  <decision_id> <true|false> [overridden true|false]` — `true` on a clean
  landing, `false` on takeover/abandonment; pass `overridden true` only when a
  router decision was returned but a different model was deliberately used.
  Silent, fail-open, never blocks.
- **Send-back discipline:** an agent gets at most ONE send-back per deliverable
  with a precise gap list. If the second attempt still misses, take over —
  round-tripping a third time is slower than doing it.
- **Wait-mode:** when every next action is gated on running agents, set
  `stops.auto_continue=false` with `blocked_reason: "wait-mode: ..."` and
  schedule a fallback wakeup (20–30 min). Re-enable on the first completion
  event. Never burn turns polling.
- **Scheduled ETA pulse:** on every wakeup/major merge, refresh the ETA (below).

## Escalation — when to come back to the user

Auto-continue is for progress, not for spinning. STOP and ask the user when:

| Trigger | Threshold |
|---------|-----------|
| Same failure surviving distinct fix theories | 2 theories tried with evidence → present findings + options |
| Same subtask without a verified deliverable | 4 turns (the hook's stuck-guard) |
| CI red on main after a merge | Fix-forward once; if the second attempt fails, escalate |
| Anything destructive/irreversible beyond the repo (prod systems, data deletion, force-push to shared branches) | Always, before acting |
| Data loss discovered | Immediately: report scope + containment + recovery options before continuing |
| Architecture forks that change the goal's shape | Present 2–3 options with a recommendation |
| Spawn/cost budget exceeded | Report burn + remaining plan, get an explicit go |

Escalation format: what broke (exact error), why (root cause or best theory),
what was tried, 2–3 options with a recommendation. Never a bare "it failed."

## Loop UX Contract — updates, ETAs, reports

The user should always be able to answer "what's happening, what's left, when
is it done" from the last message.

- **Turn line (every turn):** `GOAL turn {n}: {action} — {outcome}. Subtasks {x}/{y}.`
- **Scoreboard (on merges/completions):** `{N} merged · {list in-CI} · {list building} · reqs {a}/{b}`
- **Per-task completion report (when a lane lands):** what shipped (per-fix
  file:line), model used, test counts, PR link, anything rejected/redone.
- **ETA (on request, on wakeups, and whenever the critical path changes):**
  table of remaining steps with per-step estimates, the current long pole, and
  the takeover clock if one is armed. Say what dominates the ETA.
- **Status command (`/goal status`):** requirements table with per-req proof,
  lanes with per-lane state, incidents/escalations so far, ETA.
- **Final report:** requirement → evidence table, everything shipped grouped by
  theme, bugs found along the way, what was written back to the KB, loose ends
  explicitly listed (nothing silently dropped).

## Environment Safety (enforce ALWAYS)

- **Test isolation:** resolve the project's isolated test resources (test DB,
  test ports) BEFORE spawning anything, and bake them into every agent prompt.
  If test helpers fall back to dev/prod resources when env is unset, treat that
  as a P0 footgun: fix it (guarded resolver that refuses dev/prod names) as
  part of the goal and record it in `behavior-corrections.md`.
- **Port hygiene:** before every browser/E2E run, kill stale dev servers on the
  test ports (`reuseExistingServer` + a stale server = testing stale code, an
  invisible false signal). One stale process can invalidate hours of "results".
- **Dotenv poisoning:** local `.env*` files leak into dev-server children and
  can silently flip feature flags in "flag-off" test servers. Flag-sensitive
  test configs must set the flag env EXPLICITLY (empty string beats dotenv).
- **Green ≠ covered:** when auditing test health, count EXECUTED tests per
  file, not job status — suites can pass green while skipping everything.
- **Snapshot before risky data ops** (schema pushes, backfills): dump first,
  then act.

## The Loop

### Phase 0: PARSE COMMAND

Look at the user's argument:

| Argument | Action |
|----------|--------|
| `pause` | Set `status: "paused"`, write state, report briefly. STOP. |
| `resume` | Read `current.json`, set `status: "active"`, jump to Phase 4 (NEXT ACTION). |
| `clear` | Move `current.json` → `archive/{id}-{slug}.json`, report briefly. STOP. |
| `status` | Print compact status block. STOP. |
| (empty + active goal) | Treat as `status`. |
| (empty + no goal) | Print: "No active goal. Use `/goal <objective>` to start." STOP. |
| `<objective>` text | Phase 1 (NEW GOAL). |

The rest of this skill describes the new-goal flow.

### Phase 1: SCOUT (knowledge-first, codebase-supplementary)

If `current.json` already exists with `status` ∈ {clarifying, proposed, active, paused, awaiting_pr}:

```
Existing goal active: "{objective}" (status: {status}).
Replace it? [r] replace  [k] keep current  [c] cancel
```

Wait for the user. If `r`: archive the existing goal first. If `k` or `c`: stop.

Otherwise, create the new goal.

**Generate the goal id and slug:**
- `id`: `g_YYYYMMDD_HHMMSS` (UTC)
- `slug`: lowercase-kebab of first 4-5 meaningful words from objective, max 40 chars

#### Step 1A: KNOWLEDGE BASE READ (do this FIRST — before any codebase scan)

The knowledge base is the project's accumulated wisdom. **Read it before
reaching for grep.** What the team already documented should not be
rediscovered by scanning files.

Read these files **in order** (skip silently if a file doesn't exist):

```bash
# Project meta
.claude/project-profile.md                          # stack, architecture, testing style

# Shared knowledge (the team's institutional memory)
.claude/knowledge/shared/conventions.md             # coding rules
.claude/knowledge/shared/domain.md                  # business rules
.claude/knowledge/shared/patterns.md                # architecture patterns
.claude/knowledge/shared/vocabulary.md              # team terminology
.claude/knowledge/shared/deployment.md              # deploy landscape
.claude/knowledge/shared/behavior-corrections.md    # past mistakes (do NOT repeat)
.claude/knowledge/shared/goals-history.md           # what /goal runs have done before
.claude/knowledge/skills/goal.md                    # /goal-specific learnings (if it exists)

# External sources (where team knowledge lives outside the repo)
.claude/knowledge/external/sources.md
```

Synthesize what the knowledge base **already tells you** about the goal:

- What's the auth/payment/storage/etc. provider? (don't re-derive — it's in
  `domain.md` or `project-profile.md`)
- What conventions apply? (typing, error handling, test framework — read
  `conventions.md` and `project-profile.md`)
- What patterns should new code follow? (read `patterns.md`)
- Has anyone worked on something similar before? (read `goals-history.md`)
- Are there known footguns to avoid? (read `behavior-corrections.md`)

If the knowledge base answers something definitively, **do not ask the user
about it in CLARIFY**. State it as an assumption ("I see from `domain.md` that
auth is Stytch — Google SSO will be added alongside, not replacing it") and
let the user override if wrong.

#### Step 1B: KNOWLEDGE GRAPH (related prior goals)

Scan `.claude/.goals/archive/*.json` (and `current.json` if any) for prior goals
that touched related files or covered related topics. Read their
`approach.summary`, `clarifications`, `connections`, and final outcomes.

```bash
# List archived goals
ls .claude/.goals/archive/ 2>/dev/null

# For each, read approach + connections.files_touched + connections.patterns_discovered
# Match against the new objective's keywords + likely files.
```

**Compiled Memory Context (arth-memory Tier 0.5 — if configured):** the first
rung of the 3-rung ladder (full contract: `skills/_lib/arth-memory-tier05.md`).
Attempted ONLY when both bash gates below pass — each line is a single
trivial command (a compound block trips the Bash guard):
```bash
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-memory.sh" status                            # must print "configured" — anything else → skip to the ranked-context fallback below
grep -m1 '^ARTH_MEMORY_HEALTH=' .claude/.arth-memory.env 2>/dev/null   # must be ARTH_MEMORY_HEALTH=ok — anything else (or missing file) → skip to the ranked-context fallback below
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-memory.sh" scope-key                          # → owner/repo; becomes the compile_context scope_key arg
```
If both gates pass, call `mcp__arth-memory__compile_context` with:
- `scope_key` — the `scope-key` output above
- `task` — the same `<objective keywords>` that the kg-query call below uses
  (extract once, reuse for both — do not derive a second keyword set)
- `budget: 2000`

If the tool is unavailable, errors, or returns empty: inject nothing and fall
through to the kg-query call below, unchanged.

On success: prepend the result under `## Compiled Memory Context
(arth-memory)`, `[mem:…]` citation tokens preserved verbatim.

If `kg-query.sh` exists (plugin: `${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/`, symlink install: `.claude/skills/knowledge-graph/`), also pull ranked
context (fallback rung — fires when arth-memory is absent, unhealthy, or
returned nothing above):

```bash
KG_QUERY="${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/kg-query.sh"   # plugin install: Claude Code substitutes the root at load
[ -f "$KG_QUERY" ] || KG_QUERY=".claude/skills/knowledge-graph/kg-query.sh"   # symlink install
[ -f "$KG_QUERY" ] && "$KG_QUERY" "<objective keywords>" --top 8 --threshold 0.3
```

Note any related goals — they go into `connections.related_goals[]` later.

#### Step 1C: TARGETED CODEBASE SCAN (only what knowledge didn't cover)

Now spawn `explore-light` to fill gaps the knowledge base didn't answer. The
prompt must include the knowledge findings so the scout doesn't re-derive
them. The codebase scan is **supplementary**, not primary:

```
Use the Task tool with subagent_type="explore-light" and this prompt:

"Goal: {objective}

What we already know from the knowledge base (DO NOT re-derive these — only
verify if needed):
- Stack: {from project-profile.md}
- Relevant conventions: {extracted from conventions.md}
- Domain rules: {extracted from domain.md}
- Existing patterns: {extracted from patterns.md}
- Past relevant goals: {summarized from goals-history.md and prior .goals/}
- Footguns to avoid: {extracted from behavior-corrections.md}

Knowledge gaps you need to fill (focus your scan on these):
{specific list of things the KB didn't cover for this goal — typically: exact
 file paths to touch, current behavior of a specific function, recent test
 patterns for the changed area}

Scan rules:
- Do NOT re-discover what's listed above. If you find conflicting info, flag
  it (the KB may be stale).
- Sample 1-2 files at most for pattern confirmation.
- Under 300 words total.

Return JSON-ish structure:
- kb_confirmed: list of KB facts you confirmed still apply
- kb_stale: list of KB facts that look out-of-date (with new file/line refs)
- new_findings: things the KB didn't cover that matter for this goal
- ambiguities: 0-5 places where the objective is still under-specified.
  For each: the question, why it matters, the most likely default
- approach: 1-3 sentences (best guess given KB + codebase)
- requirements: 2-5 measurable acceptance items
- subtasks: 3-7 ordered steps, each with a 'done_when' clause
- relevant_files: top 5-10 file paths"
```

Wait for the report. If the scout flagged `kb_stale` items, schedule a
write-back to update the affected knowledge file (do this in Phase 7 LEARNINGS,
not now — don't fork the loop).

Save scout output + KB findings to `current.json` partial state with
`status: "clarifying"` so a session interruption can resume from CLARIFY.

Record what informed the goal in `current.json`:

```json
"context_sources": {
  "kb_files_read": [".claude/project-profile.md", ".claude/knowledge/shared/conventions.md", "..."],
  "related_goals": ["g_20260420_141200"],
  "kg_results": 5,
  "scout_files_sampled": 3
}
```

Move to Phase 2 (CLARIFY).

### Phase 2: CLARIFY (Context-Aware Q&A)

**Don't skip this phase.** A goal is "understand intent fully, then execute
autonomously" — not "guess and hope." Even when the user is impatient, a 30-second
Q&A loop saves whole-day rework.

**Build the question list from scout's `ambiguities`:**

For each ambiguity, decide whether to ASK or ASSUME-AND-CONFIRM:

| Situation | Action |
|-----------|--------|
| Codebase clearly answers the question (only one option fits the existing patterns) | ASSUME-AND-CONFIRM (state the assumption in the plan, don't ask) |
| Two+ options are equally plausible AND the choice changes the approach | ASK |
| Ambiguity is downstream (only matters in subtask 5) | DEFER (handle when we get there) |
| Trivial detail (naming, formatting) | ASSUME silently — senior engineer judgment |

**Question quality rules** (this is the difference between useful and a footgun):

- **Context-aware** — phrased using what's actually in the codebase, not generic
  templates. ("I see Stytch in `backend/app/auth/stytch.py` — replace it or add
  Google as a second option?") Generic ("which auth provider?") is wrong.
- **Minimal** — 3-5 questions max. If you have more, pick the top 3 that change
  the approach the most. Defer the rest.
- **Smart** — if scout's findings answer the question, don't ask. State the
  assumption and let the user override.
- **Actionable** — each question's answers should change the subtask list. If
  both answers produce the same plan, don't ask.
- **Concrete options** — give 2-3 named choices when possible, not open-ended.
  Bad: "How should we handle errors?" Good: "Errors: (a) match existing
  `ApiError` shape in `backend/app/errors.py`, (b) introduce a new `AuthError`
  class, or (c) propagate upstream without wrapping?"

**Present questions in one block** — don't drip-feed. Users prefer answering
all at once. Format:

```
GOAL: "{objective}"

I read the project knowledge first, then scanned the codebase. Before I start,
a few questions to make sure I solve the right problem:

What I already know (from .claude/knowledge/ + project-profile.md):
  • {kb_fact_1}
  • {kb_fact_2}
  • {kb_fact_3 — e.g., "behavior-corrections.md says: don't auto-generate Alembic migrations"}

Codebase findings (gaps the KB didn't cover):
  • {finding_1}
  • {finding_2}

Questions:
  Q1. {question_1}
      (a) {option_a}
      (b) {option_b}
      (c) {option_c}
      Default if unanswered: {most_likely_default}

  Q2. {question_2}
      (a) {option_a}
      (b) {option_b}

  Q3. {question_3}
      (open-ended — answer freely if you have a preference, otherwise I'll {default})

Assumptions I'm making (tell me if any are wrong):
  • {assumption_1}
  • {assumption_2}

Answer all at once or one at a time. Or just say "go" to accept all defaults.
```

**Wait for the user's answer.** Parse it — answers can be:
- "Q1: a, Q2: b, Q3: needs to support iOS too" (structured)
- "use option a for Q1, defaults for the rest" (mixed)
- "go" / "ship it" / "defaults" (accept all defaults)
- "actually I want X different from your assumption" (override)

If anything is unclear, ask one focused follow-up — never re-ask the whole list.

**Update scout output with answers.** Adjust `approach`, `requirements`,
`subtasks` based on what the user said. Note overridden assumptions in
`current.json` under `clarifications[]`:

```json
"clarifications": [
  {"q": "Replace Stytch or add Google alongside?", "a": "Add alongside — keep Stytch as fallback"},
  {"q": "Web only or web+mobile?", "a": "Web only for v1"}
]
```

Move to Phase 3 (CONFIRM PLAN).

### Phase 3: CONFIRM PLAN

**Build `current.json`** (now with clarified info):
- Populate `objective`, `id`, `slug`, `started_at`, `clarifications[]`
- Map clarified `approach` → `approach.summary`
- Map clarified `requirements` → `requirements[]` (ids `r1`, `r2`...)
- Map clarified `subtasks` → `subtasks[]` with `status: "pending"`
- Set `stops.at_pr: true` and `stops.auto_continue: false` *for now* (flips to
  true after user confirms)
- Set `status: "proposed"`
- Write the file

**Present the final plan to the user (compact):**

```
GOAL CONFIRMED: "{objective}"

  Approach: {1-line summary, post-clarification}

  Clarifications captured:
    • {clarification_1}
    • {clarification_2}

  Requirements:
    r1  {text}  — evidence: {artifact_hint}
    r2  {text}  — evidence: {artifact_hint}

  Subtasks:
    s1  {text}                    (done when: {done_when})
    s2  {text}                    (done when: {done_when})
    s3  {text}                    (done when: {done_when})

  Auto-continue: ON (will pick next action after each turn)
  Hard stop at: PR creation

  Proceed? [y] yes, start  [n] no, let me adjust  [d] dry-run (no edits, evidence only)
```

**Wait for confirmation.**

| User says | Do |
|-----------|-----|
| `y` / `yes` / `go` / `start` | Set `status: "active"`, `stops.auto_continue: true`. Move to Phase 4. |
| `n` / specific changes | Apply changes to plan, re-show, re-ask. |
| `d` / `dry-run` | Set `status: "active"`, `stops.auto_continue: true`, add `mode: "dry_run"` flag. Phase 4 will execute but skip writes. |
| anything else | Treat as a clarification — apply if applicable, otherwise ask one focused follow-up. |

This is the only confirmation gate before autonomous execution. After this point,
the loop self-paces until PR creation.

### Phase 4: NEXT ACTION

This is the heart of the loop. Each turn picks ONE concrete action and executes it.

**Read `current.json`.** Find the next subtask:
1. The `in_progress` subtask, if any
2. Else the first `pending` subtask

If all subtasks are `done`:
- Check requirements: if all `satisfied: true`, jump to Phase 6 (PR).
- If some unsatisfied: synthesize one more subtask to close the gap, append it.

**Pick the action.** For the active subtask, decide what concrete step makes progress.
Keep it small — one tool call's worth of work, or one file edit, or one test run.
Avoid multi-day excursions.

**Execute it.** Use whatever tools are appropriate — Read, Edit, Bash, or spawn a Sonnet
agent for non-trivial code work:

| Subtask shape | Tool |
|---------------|------|
| Read/explore/grep | Inline (Read, Grep) |
| Single file edit | Inline (Edit) |
| Multi-file backend code | Task subagent_type=python-backend (or detected backend), model=sonnet |
| Multi-file frontend code | Task subagent_type=frontend, model=sonnet |
| Run tests/lint | Inline Bash |
| Architecture decision | Stop and ask the user (escalation) |

**Router-aware spawns (optional, fail-open):** if `ARTH_ROUTER_URL` is set,
before each Task spawn run ONE trivial command (single binary — a compound
block trips the Bash guard):

```bash
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-router.sh" route implementation "<lane task summary>"
```

(type_hint `implementation` for build lanes, `research` for scouting spawns.)
Non-empty output (`model=... effort=... decision_id=...`) → use that model +
effort for the spawn, store the `decision_id` in the lane's `agents[]` entry
in `current.json`, and note it in this turn's evidence. Empty output (router
unset, unreachable, denied, or unmappable) → the table above stands unchanged.
Never blocks, never prompts.

**Spawn budget:** Per goal, do not exceed 6 Sonnet/Opus agent spawns without checking
in with the user — UNLESS the user explicitly authorized broad parallelism
("parallelize as much as possible", "use workflows/subagents", a token budget);
then state the standing authorization once at the confirm gate and track
spawns in `cost.agents_spawned` anyway. Prefer the Orchestration Protocol's
parallel lanes over serial spawns whenever subtasks are file-disjoint.

**Capture evidence (mandatory).** After the action completes, append to `evidence[]`:

| Action | Evidence to capture |
|--------|---------------------|
| Code edit | `kind: "git-diff"`, `ref: <sha-or-WIP>`, `summary: "<files +X/-Y>"` |
| Test run | `kind: "test-result"`, `ref: "<command>"`, `summary: "<N passed / M failed>"` |
| Lighthouse / metric | `kind: "metric"`, `ref: "<file path or URL>"`, `summary: "<key numbers>"` |
| File created | `kind: "file"`, `ref: "<path>"`, `summary: "<purpose>"` |
| Decision/finding | `kind: "note"`, `summary: "<insight>"` |

For git-diffs, capture stats only (don't store the diff itself):

```bash
git diff --stat HEAD
git diff --shortstat HEAD
```

Write the evidence with a `satisfies: ["sN"]` array linking to subtask ids.
Increment `cost.turns_taken`. Append to `turns[]` with `n`, `action`, `outcome`, `at`.

**Run verification (NON-NEGOTIABLE — see "Verification Protocol" above).**
If this turn made any code change:
1. Run lint/syntax on changed files. Append `kind: "lint-result"` evidence.
2. Run type check (if applicable). Append `kind: "type-result"` evidence.
3. Run the relevant test suite or targeted tests. Append `kind: "test-result"`
   evidence.
4. If no tests exist for the change, write tests first, then run them.
5. Mark the change-evidence `verified: true` only after the verifying evidence
   is captured. Link via `verification_evidence_id`.

**You MUST NOT skip verification.** "I'll verify later" is not allowed. If the
turn ran out before verification, leave the subtask `in_progress` and verify
in the next turn — but never advance to a new subtask while previous changes
have `verified: false`.

**Update `connections`** in current.json with the files touched, tests
affected, and any patterns discovered this turn.

**Self-evaluate `done_when`:** For the active subtask, check its `done_when`
clause against the **verified evidence**. If `done_when` mentions tests, you
need a passing `kind: "test-result"` entry — not just a code edit. If
satisfied, mark `status: "done"`. Otherwise leave `in_progress` for the next
turn.

**Self-evaluate requirements:** For each unsatisfied requirement, check if the
new evidence (with `verified: true`) advances or satisfies it. If satisfied,
mark `satisfied: true` and link the evidence id.

**Write back to knowledge during execution:** If this turn surfaced something
non-obvious (a new pattern, a footgun, a stale KB entry), write it to the
appropriate `.claude/knowledge/shared/*.md` file *now*. Don't wait for Phase 7
— future agents inherit the lesson immediately.

**Write `current.json`.** Update `updated_at`.

**Print a one-line update:**
```
GOAL turn {n}: {action} — {outcome}. Subtasks {done}/{total}.
```

### Phase 5: AUTO-CONTINUE NUDGE

The Stop hook (`hooks/goal-auto-continue.sh`) handles auto-continuation **only
during autonomous execution**. The hook is **silent** during `clarifying` and
`proposed` statuses — those phases require user input (CLARIFY questions and
plan confirmation), so the model must wait for the user, not auto-continue.

Once `status` flips to `active` (after Phase 3 confirmation), the hook fires on
each Stop event when `stops.auto_continue: true` and there are unfinished
subtasks. It injects a nudge on stdout with exit code 2:

> "Goal active — pick the next concrete action for subtask {sN}: '{text}'. Don't ask, just do."

This makes the model self-pace through the loop without the user having to type
"continue" each turn. The user can always interrupt with a regular message — the
triage router pauses /goal automatically when intent is clearly off-topic.

### Phase 6: PR (HARD STOP)

When all subtasks are done and all requirements are satisfied:

**Verification gate (MANDATORY):** Before moving to PR, scan `evidence[]`. If
any entry of kind `git-diff`, `file`, or `lint-result` has `verified: false`,
**STOP**. Re-run verification or pause the goal. Goal completion cannot proceed
with unverified evidence — that's the entire point of the verification
protocol.

If the project has `/precheck`, run it now. Append the output as evidence.

1. Set `status: "awaiting_pr"`, `stops.auto_continue: false`. Write `current.json`.
2. Surface the goal summary and propose a PR — but **do not run `gh pr create` yourself**:

```
GOAL "{objective}" — ready for PR review.

  Subtasks: 5/5 done
  Requirements: 2/2 satisfied
    r1 LCP < 2s on Moto G4 → 1.7s (lighthouse-after.json)
    r2 No CLS/TBT regression → CLS 0.02 (was 0.03), TBT 180ms (was 200ms)

  Files changed: 4 (+218/-94)
  Tests: 47 passed, 0 failed
  Agents spawned: 2 | Turns: 7

  Suggested PR title: "perf: cut homepage LCP from 3.4s to 1.7s"
  Suggested branch:   goal/cut-homepage-lcp

  Run `/pr` to create the PR (recommended), or tell me to do it.
  Goal stays paused at this point — no auto-continue past PR creation.
```

Wait for the user. Auto-continue is OFF for `awaiting_pr` status — the human gate is mandatory.

### Phase 7: LEARNINGS

When the user confirms PR was created (or explicitly closes the goal):

1. Set `status: "done"`. Append final summary to state.
2. Move `current.json` → `archive/{id}-{slug}.json`.

3. **Always append to `.claude/knowledge/shared/goals-history.md`** (create
   the file if missing). This is non-optional — institutional memory is the
   point. Format:

```markdown
### {date} — {objective}
- **id**: {goal_id}
- **PR**: {url}
- **status**: done | abandoned (with reason)
- **approach**: {1-2 sentence summary}
- **subtasks completed**: {N}/{total}
- **verification**: {summary — tests run, results}
- **what worked**: {brief}
- **what didn't / footguns**: {brief — link to behavior-corrections.md if added}
- **lessons**: {1-3 bullets future /goal runs should know}
- **files touched**: {top 5 paths}
- **related goals**: {ids of prior goals this built on, if any}
```

4. **Conditionally write to other knowledge files** when something non-routine
   surfaced:

   | Discovery | Append to |
   |-----------|-----------|
   | Reusable pattern | `.claude/knowledge/shared/patterns.md` |
   | Coding rule | `.claude/knowledge/shared/conventions.md` |
   | Domain rule | `.claude/knowledge/shared/domain.md` |
   | Footgun / mistake | `.claude/knowledge/shared/behavior-corrections.md` |
   | New term | `.claude/knowledge/shared/vocabulary.md` |
   | Deploy gotcha | `.claude/knowledge/shared/deployment.md` |
   | Stale KB entry the scout flagged | (correct the affected file in place) |

   Skip these for routine goals. Only write when a future agent would benefit.

5. **Knowledge graph write-back** (if KG is enabled):

```bash
KG_WRITE="${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/kg-write.sh"   # plugin install: Claude Code substitutes the root at load
[ -f "$KG_WRITE" ] || KG_WRITE=".claude/skills/knowledge-graph/kg-write.sh"   # symlink install
if [ -f "$KG_WRITE" ]; then
    "$KG_WRITE" decision "{objective} — {one-line outcome}" "goal"
    # Per pattern discovered:
    "$KG_WRITE" pattern "{terse insight}" "goal"
fi
```

6. Update `connections.pr` and `connections.review_outcome` in the archived
   state file so future goals can query the relationship.

Stay terse in all writes — append, don't rewrite. The goal is durable
institutional memory, not narrative documentation.

## Stop Conditions

The loop pauses or stops in these cases:

| Trigger | Status | Auto-continue |
|---------|--------|---------------|
| Phase 1 finished, awaiting CLARIFY answers | `clarifying` | OFF (mandatory user input) |
| Phase 2 finished, awaiting plan confirmation | `proposed` | OFF (mandatory user input) |
| Verification failed in Phase 4 | stays `active` but blocked_reason set | OFF until fixed |
| Unverified evidence at Phase 6 entry | stays `active` with `blocked_reason: "unverified"` | OFF |
| All subtasks done AND requirements satisfied AND all evidence verified | `awaiting_pr` | OFF (human gate) |
| User says `/goal pause` | `paused` | OFF |
| User says `/goal clear` | `cleared` (archived) | OFF |
| Spawn budget exceeded (>6) | stays `active` but auto-continue OFF | OFF until user OKs |
| Risk escalation needed (e.g. infra change) | `paused` with `blocked_reason` | OFF |
| Same subtask in_progress for 4+ turns | `paused` with `blocked_reason: "stuck"` | OFF |
| Escalation trigger fired (see Escalation table) | `paused` with `blocked_reason: "needs-user"` | OFF |
| All lanes blocked on running agents | stays `active`, wait-mode (`blocked_reason: "wait-mode"`), wakeup scheduled | OFF until an agent returns |

When auto-continue is OFF and the user types again, treat their message as guidance —
re-evaluate, possibly amend the plan, then re-enable auto-continue if appropriate.

## Communication Rules

- Be terse. One-line turn updates. No preamble.
- Don't ask "should I continue?" — auto-continue handles that.
- DO ask before: replacing an existing goal, exceeding spawn budget, risk escalations,
  PR creation (unless `--merge-on-green` pre-authorized the gate).
- After every turn, the one-line update is enough. The state file has the full record.
- Follow the Loop UX Contract above: scoreboards on merges, per-lane completion
  reports, ETAs on wakeups and on request, and an evidence-backed final report.

## Safety Bounds

- **Never run `gh pr merge`.** /goal stops at PR creation.
- **Never push to main.** Use a feature branch (auto-named `goal/{slug}` if user
  isn't on a branch yet).
- **Never modify production config or secrets.** If the goal requires it: pause and ask.
- **Don't touch unrelated files.** Each turn must connect to a subtask. Discovered
  unrelated bugs → `gh issue create` and note in turns[], do not fix inline.

## Cost

| Phase | Model | Cost |
|-------|-------|------|
| Scout (Phase 1) | Haiku via explore-light | 1x |
| Inline edits/reads/grep | parent (Opus/Sonnet) | 0x extra |
| Backend/frontend agent spawn (when needed) | Sonnet | 10x per spawn |
| Auto-continue nudge | Stop hook (no model) | 0x |

A typical goal completes in 4-8 turns with 1-2 agent spawns. If it grows beyond that,
either the objective is too broad (split it) or it's the wrong fit for /goal (use
/planning + /implement instead).

## Differences from /autopilot

| Dimension | `/autopilot` | `/goal` |
|-----------|--------------|---------|
| Scope | Multi-issue queue, P0–P5 ranked | One freeform objective |
| Risk gating | Mandatory CLASSIFY phase | Implicit (escalate when needed) |
| Pace | Item → PR → wait → next item | Action → action → action → PR |
| Default model | Sonnet (auto-detect) | Inline + Sonnet only when needed |
| Stops at | PR per item, every time | PR for the goal, once |
| Best for | Backlog burndown | Targeted, exploratory objectives |

Both stop at PR creation. Both preserve state. Both can pause/resume. /goal is the
"find the path" tool; /autopilot is the "drain the queue" tool.

## Context Hygiene

After 5+ turns, the context is heavy. When the loop pauses (awaiting PR, blocked,
or user-initiated), print this block:

```
─────────────────────────────────────────────
💡 Context tip — /goal accumulates each turn's reads, edits, and tool output.

   Paused for PR review?
     /compact focus on goal — "{objective}" — {N} turns, {M} agents
     Then /clear before next goal. State is in .claude/.goals/current.json.
     Resume with: /goal resume

   Goal complete?
     /clear — state is archived. Start fresh with /goal <new objective>.
─────────────────────────────────────────────
```
