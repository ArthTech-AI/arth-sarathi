---
name: autopilot
description: "Autonomous work loop — picks up issues, implements, QAs, PRs. Stops for merge approval. Flags: <--dry-run> <--urgent-first|--least-first> <--decisions off|shadow|enforce>"
user-invocable: true
arguments: "<issue_number> <--dry-run> <--urgent-first|--least-first> <--decisions off|shadow|enforce>"
priority: 70
verifier-hints: '{"input":["issue"],"output":[".claude/.workflow-state.json"],"checks":["json-valid"]}'
trigger: "autopilot|work on issues|pick up tickets|handle backlog|autonomous|auto mode"
---

# Autopilot Skill — Autonomous Junior Engineer

Runs a continuous work loop: assess → plan → implement → QA → PR → wait for merge → repeat.
Acts like a junior engineer — takes initiative on scoped work, escalates when unsure,
never merges without human approval.

## Arguments

- `issue-number` (optional): Start with a specific issue. If omitted, ranks the backlog
  P0–P5 and asks the user which direction to work through it.
- `--dry-run` (optional): Show what would be done without doing it. Useful for trust-building.
- `--urgent-first` (optional): Work P0 → P5 (critical/emergency items first, nice-to-haves last).
- `--least-first` (optional): Work P5 → P0 (warm up on nice-to-haves, build toward critical).
  If neither flag is provided and no issue number is given, Phase 1 asks the user to pick
  a direction before starting work. `--urgent-first` should be the default unless the user
  explicitly wants to warm up on small work.
- `--decisions off|shadow|enforce` (legacy `--jev`) (optional): per-invocation override of the Arth Decisions mode (ladder: flag → `ARTH_DECISIONS_MODE` env → project `.claude/qa-config.json` → `.claude/.arth-decisions.env` → global `~/.arthai/config.json`; see `skills/_lib/decisions-guard.md` §3). Resolved once in A1-J via `decisions.sh mode`. `off` is byte-identical to today. Unknown value → warn and treat as unset. Resolved once per autopilot session, not per item.

## A1-J Arth Decisions mode — resolve once, before the mode line

Resolve the Arth Decisions mode after the mode/arguments above are parsed and before the A1 mode line prints (ladder + semantics: `skills/_lib/decisions-guard.md` §3). `DECISIONS_FLAG` is the value of `--decisions` (empty when absent):

```bash
DECISIONS_MODE_RESOLVED=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions.sh" mode --decisions "${DECISIONS_FLAG:-}" 2>/dev/null || echo off)
```

This is the only Arth Decisions call in Phase 0 (a missing wrapper resolves to `off`); the gates arrive in later phases and must read `DECISIONS_MODE_RESOLVED` rather than re-resolving. The A1 mode line prints `· Arth Decisions: {DECISIONS_MODE_RESOLVED}` on every variant, and the routing trace's `Why:` line carries `Arth Decisions: {DECISIONS_MODE_RESOLVED}` whenever it is not `off`.

## A1 Mode line — print after Phase 0 resolves the run mode

After Phase 0 (Session Context Cache) loads context AND Phase 1 resolves the
mode, increment usage and print the mode line per `skills/_lib/mode-line.md`
v4 ladder spec. Fired ONCE per autopilot session (not per item).

```bash
COUNT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/usage-counter.sh" increment autopilot)
TIER=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/usage-counter.sh" should-show-ladder autopilot)
```

**Case 1 — User passed an explicit mode flag** (`--dry-run`, `--urgent-first`, `--least-first`, or specific issue number):
```
⚙️ /autopilot {RUN_MODE} · {flag} from your input · Arth Decisions: {DECISIONS_MODE_RESOLVED}
```
Where `RUN_MODE` is one of:
- `single-issue` (issue number passed) — work just that issue
- `urgent-first` — P0→P5 ranked queue
- `least-first` — P5→P0 ranked queue
- `dry-run` — preview mode, no actual work

Single line, no ladder. (Single-issue counts as explicit — the user named a
specific item. They can still invoke `--urgent-first` next time to see the
queue ladder, and the dim form's `[?] modes` escape hatch surfaces it.)

**Case 2 — Default fired AND `TIER=flashy`** (first 3 uses or after 30 days):
Render the boxed ladder showing the 4-mode autopilot space:
```
╭─ ⚙️ /autopilot · {RUN_MODE} mode picked ─────────────────────────
│  Why picked: {auto-detect signal — e.g. "no flag, asking via Phase 1" or "user picked urgent-first in Phase 1 prompt"} · Arth Decisions: {DECISIONS_MODE_RESOLVED}
│
│  Modes:  → urgent-first  P0→P5 ranked queue            ~38u/item (picked)
│            least-first   P5→P0 ranked queue (warm-up)  ~38u/item
│            single-issue  pass an issue number          ~38u/item
│            dry-run       preview without doing         ~5u
│
│  Switch:  Ctrl-C, ↑, append flag (or issue #), Enter
╰──────────────────────────────────────────────────────────────────
```
(Picked first; rest in suggested-default order. Cost-per-item is the same
across queue modes — the cost differs only when scope changes via dry-run.)

**Case 3 — Default fired AND `TIER=dim`** (steady-state):
```
⚙️ /autopilot {RUN_MODE} · {short why} · Arth Decisions: {DECISIONS_MODE_RESOLVED} · [?] modes
```

## Priority Ranking (P0–P5)

Every candidate issue is ranked on this scale (conventional industry definition —
lower number = more urgent). This is a **UX / customer-impact severity** scale,
separate from the internal risk score used in Phase 2 (which measures blast radius
and reversibility of the fix).

| Rank | Meaning | Typical examples |
|------|---------|------------------|
| **P0** | Critical / Emergency — system-down or core functionality failure, instant action required | Login broken, site down, CI broken on main, production outage, data-loss risk, active security incident |
| **P1** | High — significant functionality issue with major customer impact, must be resolved urgently | Auth token refresh failing mid-session, payment webhook dropping events, core flow broken under a common condition (e.g., network drop during interview) |
| **P2** | Medium / Normal — important bug but not an immediate blocker; ordinary workload | Counter/display mismatch on billing, feature malfunction in a secondary flow, mid-sized bug with a known fix |
| **P3** | Low — minor usability or functional issues, deferrable to a future sprint | Button state glitch on a rarely-used page, tooltip missing, non-blocking edge case |
| **P4** | Informational / Cosmetic — cosmetic bugs, minor inconveniences, small UI improvements | Typo, misaligned icon, copy tweak, small styling polish, doc fixes |
| **P5** | Nice-to-have — non-critical suggestions, feature improvements addressed only if time allows | Refactor requests, optional polish, speculative features, DX improvements |

**Scoring rules (pick the most severe P-rank that applies):**

- **Labels override scan.** `P0`/`p0`/`priority:0`, `critical`, `urgent`, `security`,
  `incident`, `outage`, `blocker` labels → P0. `P1`/`p1` → P1. `bug` label alone with
  user impact → P2 minimum. `cosmetic`, `polish`, `copy`, `docs`, `chore` → P4. `nice-to-have`,
  `enhancement`, `idea` → P5.
- **CI/CD failure on main** → P0 regardless of issue content.
- **Auth/login/payment broken for real users** → P0.
- **Core flow breaks under a common condition** (e.g., network drop, browser refresh) → P1.
- **PR with unaddressed review comments** → P1 (someone is blocked waiting).
- **Stale PR (yours, > 5 days)** → P2.
- **Display/counting/trust bug that doesn't block usage** → P2.
- **Minor usability on a non-core flow** → P3.
- **No acceptance criteria, vague** → leave unranked and flag for clarification (do not
  auto-pick these — the user must triage).

**Important — separate from risk:** A P0/P1 item is urgent for *users*, not necessarily
risky to *fix*. Phase 2 CLASSIFY scores fix risk independently (blast radius, reversibility,
confidence, domain sensitivity). A cosmetic P4 that touches payment code is low UX severity
but high fix risk — handle accordingly.

Ranking is heuristic, not exact. When two issues tie, break ties by age (oldest first)
within the chosen direction.

## Workflow State

All state lives in `.claude/.workflow-state.json`. This file:
- Persists between turns (triage router reads it to maintain continuity)
- Tracks current work item, phase, risk, confidence, scope
- Records session history (what was completed, what's pending)

On first run, create the file. On subsequent runs (after merge, or user says "continue"),
read the file and resume from the current phase.

### State Schema

```json
{
  "mode": "autopilot",
  "started_at": "ISO timestamp",
  "sort_direction": "urgent-first|least-first",
  "priority_queue": [
    {
      "type": "issue|pr",
      "number": 141,
      "title": "description",
      "rank": "P3",
      "rank_reasoning": "bug label + touches shared billing service",
      "age_days": 7
    }
  ],
  "current_item": {
    "type": "issue|pr|bug",
    "number": 141,
    "title": "description",
    "rank": "P3",
    "source": "gh-issue|gh-pr|qa-finding|manual"
  },
  "risk": {
    "score": 5,
    "blast_radius": 1,
    "reversibility": 1,
    "confidence": 85,
    "domain_sensitivity": 2,
    "reasoning": "why this score",
    "decisions": {
      "score": 5,
      "decision_ids": {"blast_radius": "decision-uuid", "...": "..."},
      "mode": "shadow|enforce",
      "human_intervention": false
    }
  },
  "phase": "assess|classify|verify|plan|implement|qa|self-review|pr|awaiting_merge|done",
  "planned_scope": {
    "files": ["list of expected files"],
    "layers": ["backend", "frontend"]
  },
  "actual_scope": {
    "files_changed": [],
    "layers_touched": []
  },
  "attempts": {
    "qa_fixes": 0,
    "stuck_turns": 0
  },
  "cost": {
    "agents_spawned": 0,
    "agents_spawned_this_item": 0,
    "items_completed": 0
  },
  "next_item": {
    "type": "issue|pr|bug|null",
    "number": 162,
    "title": "description",
    "risk_preview": { "score": 3, "reasoning": "quick assessment" },
    "files_preview": ["backend/app/services/feedback.py"],
    "status": "pre-assessed|none"
  },
  "completion_criteria": [
    {
      "id": "c1",
      "text": "tests pass",
      "done_when": "pytest exit 0 AND no new lint errors",
      "satisfied": false,
      "evidence_id": null
    },
    {
      "id": "c2",
      "text": "PR approved",
      "done_when": "PR has at least one approving review AND no requested changes",
      "satisfied": false,
      "evidence_id": null
    }
  ],
  "evidence": [
    {
      "id": "e1",
      "phase": "implement|qa|self-review|pr|post-merge",
      "kind": "git-diff|test-result|lint-result|type-result|file|pr|review-status|note",
      "ref": "abc123 (3 files, +42/-8)",
      "summary": "1-line description of what this evidence shows",
      "satisfies": ["c1"],
      "captured_at": "ISO timestamp"
    }
  ],
  "session_summary": {
    "completed": [{"item": "#141", "pr": 275, "agents_spawned": 3}],
    "prs_open": [275],
    "blocked": [],
    "issues_filed": []
  }
}
```

## Evidence Mapping (capture as you work)

Every meaningful action emits an entry in `evidence[]`. The append-only log gives
PR descriptions, debugging, and post-merge analysis a deterministic record of
what actually happened — not just what the model claimed.

**When to append:**

| Phase | Trigger | `kind` | What goes in `ref` / `summary` |
|-------|---------|--------|--------------------------------|
| IMPLEMENT | After each commit (or significant edit) | `git-diff` | `<sha-or-WIP> (N files, +X/-Y)` / brief intent |
| IMPLEMENT | After file create/delete | `file` | `<path>` / purpose |
| QA | After test run | `test-result` | `<command>` / `<P passed / F failed>` |
| QA | After lint | `lint-result` | `<command>` / `<N warnings / M errors>` |
| QA | After type check | `type-result` | `<command>` / `<N errors>` |
| SELF-REVIEW | After scope guard | `note` | (no ref) / scope decision summary |
| PR | After `gh pr create` | `pr` | `<PR URL>` / PR title |
| POST-MERGE | After review activity | `review-status` | `<PR URL>` / `<approved / changes-requested / commented>` |
| POST-MERGE | After CI run | `test-result` | `<run URL>` / `<conclusion>` |

Each evidence entry has a stable id (`e1`, `e2`, ...). When an entry causes a
completion criterion to flip to `satisfied: true`, link it via the criterion's
`evidence_id` AND add the criterion id to the evidence's `satisfies` array.

**Why this matters:**
- The PR body in Phase 8 reads from `evidence[]` directly — no recall needed.
- If the autopilot loop pauses and resumes, evidence is the durable handoff.
- Post-merge audits compare planned scope vs. actual evidence to detect drift.
- The Stop-hook auto-continue trusts `evidence[]` to decide whether progress is real.

Keep entries terse. Don't store diffs themselves — only stats. The point is a
forensic log, not a backup.

## Declarative Completion Criteria

Every work item has a `completion_criteria[]` array. Each criterion is a self-evaluable
statement of done-ness. The model uses these (not gut feel) to decide when an item
is finished.

**Default criteria** (auto-populated in Phase 4 PLAN if the item is silent on done-ness):

| Item type | Default criteria |
|-----------|------------------|
| Bug fix | `tests pass`, `regression test added`, `PR approved` |
| Feature | `acceptance criteria from issue met`, `tests pass`, `PR approved` |
| Refactor | `tests pass (no behavior change)`, `lint clean`, `PR approved` |
| Infra/deploy | `health check passes post-deploy`, `no rollback needed`, `PR approved` |
| Docs | `links resolve`, `PR approved` |

**Custom criteria** come from:
- Acceptance criteria written in the GitHub issue
- "done when X" lines in a plan file at `.claude/plans/{feature}.md`
- Explicit user instruction ("done when latency under 200ms")

**The `done_when` clause must be objectively verifiable.** Good: `pytest exit 0`,
`PR has at least one approving review`, `lighthouse LCP < 2s`. Bad: `looks right`,
`feels clean`, `done`.

**Self-evaluation runs at every phase boundary.** After QA, after self-review,
after PR creation, after merge:
1. For each unsatisfied criterion, scan recent evidence (last 5 entries) for a
   match against `done_when`.
2. If matched, set `satisfied: true` and link `evidence_id`.
3. The item is complete only when all criteria are satisfied.

**Don't move past Phase 8 (PR) until at least the implementation/QA criteria are
satisfied.** PR-approval criteria flip during Phase 9 (POST-MERGE).

If a criterion can't be satisfied with available evidence, **stop and ask** —
don't fudge it. Pretending a criterion is met when it isn't is the worst kind
of autopilot failure.

## Auto-Continue (Stop Hook)

Autopilot is paired with a **Stop hook** at `hooks/autopilot-auto-continue.sh`
that fires when a turn ends. If `mode == "autopilot"` and the current `phase` is
not a human-gate phase, the hook injects a phase-appropriate nudge on stdout
and exits with code 2 — telling the model to continue immediately rather than
wait for user input.

**Phases that trigger auto-continue:**
`assess`, `classify`, `verify`, `plan`, `implement`, `qa`, `self-review`, `pr`

**Phases that DO NOT auto-continue (mandatory human gates):**
- `awaiting_merge` — PR is open, user must merge
- `blocked` — escalation needed (risk Level 3+, QA stuck after 2 attempts, scope >1.5x)
- `paused` — user paused or auto-paused after 24h staleness
- `done` — session complete

**Per-item budget guard:** If `cost.agents_spawned_this_item >= 6`, the hook
also stays silent — matches the existing per-item cost ceiling rule.

**Loop guard:** The hook tracks a fingerprint of `(item_number, phase, qa_fixes)`
and counts consecutive Stop events with no progress. After 15 with no fingerprint
change, it stops nudging — the model is genuinely stuck and the user needs to
intervene.

This means: once the user kicks off `/autopilot`, the loop self-paces through
ASSESS → CLASSIFY → VERIFY → PLAN → IMPLEMENT → QA → SELF-REVIEW → PR without
the user typing "continue" between phases. Only the hard gates (PR review,
escalation, blocker) wait for human input.

The user can interrupt anytime by typing a message — the triage-router pauses
autopilot when intent shifts, so a normal request like "what's in foo.py?"
naturally stops the auto-loop.

## The Loop

### Phase 0: Session Context Cache (O5 — runs once per session)

> Optimization landed in PR #354 (Toolkit cost audit O5). Across a multi-item
> session, every spawned agent (backend, frontend, qa, etc.) reads the same
> CLAUDE.md, `.claude/project-profile.md`, and a handful of KB files at startup.
> That's ~20k tokens × N agents × M items = a lot of redundant context-load
> cost. This phase reads them ONCE and caches into `SESSION_CONTEXT`. Subsequent
> phases pass the cached blob into spawn prompts instead of having each agent
> re-read from disk.

**At session start (or first call after `state.cost.session_started_at` is unset):**

1. Read once and concatenate into `SESSION_CONTEXT`:
   ```
   <project_root_claude_md>
   {full content of CLAUDE.md}
   </project_root_claude_md>

   <project_profile>
   {full content of .claude/project-profile.md, if it exists}
   </project_profile>

   <conventions>
   {full content of .claude/knowledge/shared/conventions.md, if it exists}
   </conventions>

   <domain>
   {full content of .claude/knowledge/shared/domain.md, if it exists}
   </domain>

   <patterns>
   {full content of .claude/knowledge/shared/patterns.md, if it exists}
   </patterns>

   <vocabulary>
   {full content of .claude/knowledge/shared/vocabulary.md, if it exists}
   </vocabulary>

   <autopilot_history>
   {full content of .claude/knowledge/skills/autopilot.md, if it exists}
   </autopilot_history>
   ```

2. Compute `SESSION_CONTEXT_HASH = sha256(SESSION_CONTEXT)`.

3. Persist into the workflow state file (`.claude/.autopilot-state.json`):
   ```json
   {
     "session_context": {
       "hash": "<sha256>",
       "captured_at": "<ISO timestamp>",
       "content_length": <bytes>,
       "files_read": ["CLAUDE.md", ".claude/project-profile.md", "..."]
     }
   }
   ```
   Skip writing the full content — keep state file small. Subsequent phases
   re-read from disk into memory each turn (cheap, single-process), gated
   by the hash check below.

4. **Hash-check on every phase entry**: at the start of each phase, recompute
   `current_hash = sha256(<concatenation of source files>)`. If
   `current_hash != session_context.hash`, the user changed CLAUDE.md / KB
   mid-session. Refresh `SESSION_CONTEXT` and update the hash. Print:
   ```
   ℹ project context changed mid-session (CLAUDE.md or KB updated) — refreshed cache
   ```

**Spawn-prompt pattern** (used by Phases 4, 5, 6 when launching agents):

Instead of telling each agent "Read CLAUDE.md and project-profile.md", inject
`SESSION_CONTEXT` into the prompt.

**Cache-friendly ordering (prompt-caching optimization):**
Everything between `<!-- CACHE_ANCHOR_START -->` and `<!-- CACHE_ANCHOR_END -->` is the
**stable prefix** — byte-identical across every agent spawn in the same autopilot
session (`SESSION_CONTEXT_HASH` is the integrity check). Per-item / per-role content
(issue body, plan reference, role instructions) goes AFTER the end anchor. This lets
Claude Code's automatic prompt caching anchor on the stable prefix and skip re-billing
project context across the N agents × M items autopilot spawns in a session.

Do NOT move volatile content above the end anchor, and do NOT introduce timestamps,
item numbers, or other per-spawn noise into the stable prefix — a single byte drift
defeats the cache.

```
<!-- CACHE_ANCHOR_START -->
## Cached Project Context (from Phase 0 — DO NOT re-read CLAUDE.md / shared/*.md)
{SESSION_CONTEXT}
<!-- CACHE_ANCHOR_END -->

You are the {role} agent. Use the cached project context above — the
orchestrator already loaded CLAUDE.md, project-profile.md, and shared/*.md
for you.

## Item Context
{item-specific issue body, plan reference, etc.}

## Your Task
{role-specific instructions}
```

Critical: the role intro (`You are the {role} agent...`) lives AFTER the
end anchor so the cached prefix is byte-identical across backend/frontend/qa
spawns. If the role text moved above the anchor, each role would write its
own cache entry and the dedup savings would collapse to per-role caching.

**What this saves**: ~20k tokens × number of spawned agents per item ×
number of items. For a typical 5-item autopilot session with 4 agents per
item, that's ~400k tokens of redundant context-load avoided per session
(~25-40% of total session cost; see audit O5).

**Doesn't apply when** the agent specifically needs to re-read a file the
orchestrator did NOT cache (e.g., a specific source file under `app/`,
issue body content, plan files). The cache covers ONLY toolkit-level
project context (CLAUDE.md + KB) — not work-item-specific reads.

### Phase 1: ASSESS

If `current_item` is null or `phase` is "assess":

**Load past learnings (KG → KB fallback):**

Tier 0.5 — Knowledge Graph (fast ranked context):
```bash
KG_SCRIPT="${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/kg-query.sh"   # plugin install: Claude Code substitutes the root at load
[ -f "$KG_SCRIPT" ] || KG_SCRIPT=".claude/skills/knowledge-graph/kg-query.sh"   # symlink install
if [ -f "$KG_SCRIPT" ]; then
    kg_result=$("$KG_SCRIPT" "autopilot patterns conventions domain" --top 10 --threshold 0.3 2>/dev/null)
    # Surfaces: past bug patterns, conventions, domain rules — all ranked
fi
```

Tier 1 — KB files: **already loaded in Phase 0's `SESSION_CONTEXT`** (autopilot
history, conventions, domain). Don't re-read here — reference the cached
context block. KG result still augments per-item if it returns ranked nodes.

Skip gracefully if files don't exist (first run) — Phase 0 already handled
the existence checks.

1. Gather project state (same signals as /onboard but faster — no full briefing):

```bash
# Run in parallel
git status --short
git log --oneline -5
gh pr list --author @me --json number,title,state,headRefName --limit 10
gh issue list --assignee @me --json number,title,labels --limit 10
gh issue list --json number,title,labels,assignees --limit 15
```

2. If a specific `issue-number` was provided as argument, skip ranking and use that
   issue directly. Jump to step 7.

3. **Check for pre-assessed next item:** If `next_item.status == "pre-assessed"` (from
   the previous cycle's lookahead), use it directly — skip the ranking scan and risk
   preview since they were already done. Verify the issue is still open:
   ```bash
   gh issue view <number> --json state --jq '.state'
   ```
   If still open, promote `next_item` to `current_item` and jump to Phase 3 (VERIFY).
   If closed/resolved, clear `next_item` and fall through to normal ranking.

4. **Rank every candidate P0–P5** using the scoring rules in the "Priority Ranking"
   section above. Include open issues assigned to you, unassigned open issues, your
   stale PRs, and PRs with unaddressed review comments. Skip issues with no acceptance
   criteria (flag them separately for user triage).

   Build the `priority_queue` array sorted by rank, then by age:
   ```json
   "priority_queue": [
     {"type": "issue", "number": 141, "title": "Short session credit refund", "rank": "P4", "rank_reasoning": "bug + touches billing service", "age_days": 7},
     {"type": "issue", "number": 162, "title": "Feedback nudge reappears", "rank": "P2", "rank_reasoning": "single component, clear repro", "age_days": 3},
     {"type": "issue", "number": 71,  "title": "Sentry env vars", "rank": "P1", "rank_reasoning": "infra chore, small surface", "age_days": 12}
   ]
   ```

5. **Determine direction:**
   - If `--urgent-first` was passed: `sort_direction = "urgent-first"` (P0 → P5).
   - If `--least-first` was passed: `sort_direction = "least-first"` (P5 → P0, warm up on small items).
   - If neither was passed AND `sort_direction` is not already set in state: ask the user.
   - If `sort_direction` is already set from a previous turn: reuse it silently.

6. **Present the ranked queue and ask for direction** (only when direction is unset):

```
AUTOPILOT: Ranked 7 open items.

  P0  (none)
  P1  #203 Auth token refresh race              (2d)
  P1  #141 Short session credit refund          (7d, assigned to you)
  P2  #188 Role picker loses selection on back  (4d)
  P2  #162 Feedback nudge reappears             (3d)
  P3  #71  Sentry env vars                     (12d)
  P4  #175 Dashboard empty state copy           (5d)
  P4  #92  Typo on pricing page                 (8d)

  Which direction should I work?
    [u] Urgent-first — P0 → P5 (critical items first, then wind down)   ← recommended default
    [l] Least-first  — P5 → P0 (warm up on small items, build to urgent)

  (Tip: pass --urgent-first or --least-first next time to skip this prompt.)
```

Wait for the user's choice. Save it to `sort_direction` in workflow state.

7. **Pick the first item** according to `sort_direction`:
   - Urgent-first: pick the most severe item (P0 first, ties broken by oldest age).
   - Least-first: pick the least severe item (P5 first, ties broken by oldest age).
   - Specific issue number argument: override — use that issue regardless of rank.

8. Announce the choice:
```
AUTOPILOT: Starting #203 "Auth token refresh race" (P1, urgent-first mode).

  Remaining queue (urgent-first): #141 (P1), #188 (P2), #162 (P2), #71 (P3), #175 (P4), #92 (P4).
```

9. Update workflow state: `phase: "classify"`, `current_item: {...}`, preserve
   `sort_direction` and `priority_queue` for the next iteration.

### Phase 2: CLASSIFY (Risk Pre-Flight)

Before touching any code, evaluate the work item:

**Read the issue/PR carefully.** Then score each dimension 0-3:

| Dimension | 0 | 1 | 2 | 3 |
|-----------|---|---|---|---|
| **Blast radius** | 1 isolated file | 1 feature area | Shared component (auth, API client, billing service) | Infrastructure, deployment, database schema |
| **Reversibility** | Simple git revert | Revert + minor cleanup | Needs migration or manual data fix to undo | Data loss possible, can't fully undo |
| **Confidence** | Clear requirements, existing test patterns | Some ambiguity, mostly follows codebase patterns | Novel approach needed, unclear requirements | Don't understand the existing code well enough |
| **Domain sensitivity** | Docs, tests, UI copy, styling | Feature logic, new endpoints, new components | Auth flows, payment logic, data models, API contracts | Secrets, production DB, CI/CD pipelines, infra config |

**Sum the scores (0-12) and decide:**

| Score | Level | Action |
|-------|-------|--------|
| 0-5 | **Proceed** | Work autonomously. No notification needed. |
| 6-8 | **Proceed with notice** | Tell the user what you're doing and why. Continue unless they object. |
| 9-10 | **Stop and ask** | Present the risk assessment. Wait for explicit approval. |
| 11-12 | **Refuse** | Tell the user this requires manual intervention. |

**Automatic escalation triggers (override score):**
- Confidence below 50 → STOP regardless of score
- Requires database migration → minimum Level 3 (stop and ask)
- Touches auth middleware or payment webhooks → minimum Level 3
- No test suite exists for the area → flag it, write tests first
- Issue requirements are vague (no acceptance criteria, no reproduction steps) → STOP, ask for clarification

**Arth Decisions score source (`autopilot_classify`, Phase 2 — never prompts, in any mode).** If `DECISIONS_MODE_RESOLVED` is `off`, skip this block entirely — today's behaviour (the manual 0–3 scoring above decides, no Arth Decisions command runs, no scratch file is written). Otherwise write the item, the plan tasks and the predicted files, then ask ONE command (contract `skills/_lib/decisions-guard.md` §11; question file `$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions/autopilot/classify.json`, which lists the shared rubric `skills/_lib/decisions/shared/risk-rubric.json` — the four Scores above as named levels + nouls `requires_migration`, `touches_auth_or_payment_webhook`, `requirements_vague`):

```bash
DECISIONS_TMP=${DECISIONS_TMP:-$(mktemp -d)}
AP_FILES_JSON=$(cat "$DECISIONS_TMP/files.json")
DECISIONS_OUT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" autopilot_classify --mode "$DECISIONS_MODE_RESOLVED" --skill autopilot --step 2 --item "$DECISIONS_TMP/item.md" $AP_PLAN_ARG --files "$AP_FILES_JSON" --area-has-tests "$AP_AREA_HAS_TESTS" $AP_MIGRATION_FLAG $AP_AUTH_FLAG)
AP_DECISIONS_DECISION=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^decision=//p')
AP_DECISIONS_IDS=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^ids=//p')
AP_DECISIONS_OVERRIDES=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^overrides=//p')
```

Inputs — written with the Write tool before the call, from what Phase 1 already holds:
- `item.md` — the work item verbatim: title, body and acceptance criteria (`gh issue view N --json title,body` / `gh pr view N --json title,body` output, or the qa-finding/manual text for other sources).
- `plan-tasks.md` — the task list of an existing `.claude/plans/{feature-name}.md` when one exists for this item; then `AP_PLAN_ARG` is the literal `--plan-tasks $DECISIONS_TMP/plan-tasks.md`. No plan yet (Phase 4 has not run) → do not write the file and leave `AP_PLAN_ARG` empty.
- `files.json` — the predicted files (the `files_preview` shape from Phase 1's pre-assessment, or read off the item text + Phase 0's cached project map): `[{"path": "...", "kind": "..."}]` with `kind` ∈ `source|test|migration|config|docs|other` (`tests/`, `test_`, `.test.`/`.spec.` → `test`; `migrations/`, `alembic/` → `migration`; `.md` → `docs`; `.yml`/`.yaml`/`.json`/`.toml`/`.env*` → `config`; else `source`).
- `AP_AREA_HAS_TESTS` — `true` when a test file already exists in (or beside) the directory of at least one predicted `source` file, else `false`. `AP_MIGRATION_FLAG` — the literal `--migration-present` when any entry has kind `migration`, else empty. `AP_AUTH_FLAG` — the literal `--auth-paths-present` when any path matches `auth|payment|billing|webhook|stripe`, else empty.

Then branch on `AP_DECISIONS_DECISION` — the manual per-dimension scores above are STILL written to state in every mode; Arth Decisions replaces ONLY the sum that picks the band:
- `proceed <sum>` · `notice <sum>` · `ask <sum>` · `refuse <sum>` (enforce only; printed only when every dimension cleared its confidence floor) → `<sum>` is the score and the token names the band in the unchanged 0–5 / 6–8 / 9–10 / 11–12 table above. "Stop and ask" and "Refuse" keep their existing present-assessment-and-wait behaviour — the gate adds no AskUserQuestion (US-4).
- `manual` · `shadow` · `fallback` · `off` → the manual sum decides the band exactly as today. `shadow` logs the row with `old_decision` = the manual sum computed in code by decisions-state.py from the same inputs; nothing printed changes.
- `AP_DECISIONS_OVERRIDES` (third line, enforce only: `{"requires_migration": true|false, "touches_auth_or_payment_webhook": true|false, "requirements_vague": true|false}`) feeds the **Automatic escalation triggers** above, which stay as written: `requires_migration: true` → "Requires database migration → minimum Level 3"; `touches_auth_or_payment_webhook: true` → "Touches auth middleware or payment webhooks → minimum Level 3"; `requirements_vague: true` → "vague → STOP, ask for clarification". A trigger your own reading of the item fires still fires when the noul is `false` — Arth Decisions augments the triggers, it never suppresses one (EC-4). "Confidence below 50" and "No test suite exists" remain orchestrator-computed facts, not Arth Decisions questions.
- Keep `AP_DECISIONS_IDS` in state (below) for the Phase 9 outcome call (`{}` → no outcome call).

**Write to workflow state:**
```json
"risk": {
  "score": 5,
  "blast_radius": 1,
  "reversibility": 1,
  "confidence": 85,
  "domain_sensitivity": 2,
  "reasoning": "Billing-adjacent but no Stripe integration. 3 backend files, existing test patterns.",
  "decisions": {
    "score": 5,
    "decision_ids": {"blast_radius": "…", "reversibility": "…", "confidence": "…", "domain_sensitivity": "…", "requires_migration": "…", "touches_auth_or_payment_webhook": "…", "requirements_vague": "…"},
    "mode": "shadow",
    "human_intervention": false
  }
}
```

`decisions` is written only when `DECISIONS_MODE_RESOLVED` is not `off` (off keeps the block byte-identical to today): `score` is Arth Decisions' `<sum>` (enforce) or the manual sum (shadow/fallback), `decision_ids` is `AP_DECISIONS_IDS` verbatim, `mode` is `DECISIONS_MODE_RESOLVED`. `human_intervention` starts `false` and flips to `true` the moment this item waits for human input anywhere other than Phase 8's mandatory merge gate — the "Stop and ask"/"Refuse" bands here, a Phase 5 stuck escalation, the Phase 6 QA ceiling, the cost ceiling. Phase 9 reads it for the outcome.

If proceeding, move to Phase 3. If stopping, present assessment and wait.

### Phase 3: VERIFY

Before planning or writing any code, confirm the issue is real and reproducible.

**For bug fixes:**
1. Read the issue description for reproduction steps, error messages, or failing test names
2. Attempt to reproduce:
   - If the issue references a test: run it and confirm it fails
   - If the issue describes a user-visible bug: trace the code path, check for the described behavior
   - If the issue includes an error message: grep the codebase for it, verify conditions still exist
3. Record what you found:

```json
"verification": {
  "status": "confirmed|cannot_reproduce|partial",
  "evidence": "test_session.py::test_short_refund fails with AssertionError",
  "steps": ["ran pytest test_session.py", "confirmed failure on line 42"]
}
```

**If confirmed:** Proceed to Phase 4 (PLAN).

**If cannot reproduce:**
- Check if the issue is stale (fixed in a recent commit): `git log --oneline --grep="<keywords>" -10`
- If already fixed: comment on the issue and close it. Move to next item.
- If unclear: **STOP**. Report: "Cannot reproduce #141. Tried: [steps]. Need more context."

**If partial** (some symptoms present but not the exact scenario):
- Note what you can and cannot reproduce
- Proceed with caution — plan should address confirmed symptoms only

**For features:** Skip verification (nothing to reproduce). Proceed directly to Phase 4.

Update phase to "plan".

### Phase 4: PLAN

**For bug fixes (risk 0-5):**
Skip formal planning. Read the issue, use verification evidence to identify root cause, describe the fix approach in 2-3 sentences.
Write to workflow state and proceed to Phase 5.

**For bug fixes (risk 6-8):**
Brief plan: root cause analysis (informed by verification), proposed fix, files to change, potential side effects.
Share with user as an FYI (don't wait for approval unless risk >= 9).

**For features (any risk):**
Check if a plan already exists at `.claude/plans/{feature-name}.md`.
- If yes: read it, verify it's current, use it.
- If no: create a brief plan. For risk 0-5, write it inline (no team needed).
  For risk 6+, spawn a `/planning` session and wait for the plan.

**Scope definition (critical for Phase 7 scope guard):**
After planning, write the expected scope:
```json
"planned_scope": {
  "files": ["backend/app/services/session_service.py", "backend/tests/test_session.py"],
  "layers": ["backend"]
}
```

**Populate completion_criteria.** Use the issue's acceptance criteria if present;
otherwise use the type-specific defaults (see "Declarative Completion Criteria"
section above). Every criterion needs a `done_when` clause that's objectively
verifiable. Example:

```json
"completion_criteria": [
  {"id": "c1", "text": "credit deduction is atomic", "done_when": "test_atomic_deduct.py passes AND no race in stress test (1000 iterations)", "satisfied": false, "evidence_id": null},
  {"id": "c2", "text": "no regression on existing billing tests", "done_when": "pytest backend/tests/billing/ exit 0", "satisfied": false, "evidence_id": null},
  {"id": "c3", "text": "PR approved", "done_when": "PR has at least one approving review AND no requested changes", "satisfied": false, "evidence_id": null}
]
```

Initialize `evidence: []` (empty array) so subsequent phases can append.

Update phase to "implement".

### Phase 5: IMPLEMENT

**Composition Loading (Registry Lookup):** Read `.claude/registry.json` and build:

```
AGENT_SUBSTITUTIONS: composition == "replace" entries with replaces_subagent_type
AGENT_AUGMENTS: composition == "augment" and integrates_with == "implement"
SKILL_EXTENSIONS: composition == "extend" and integrates_with == "implement"
```

If `.claude/registry.json` doesn't exist or is malformed, note it and proceed with all
default agents — composition is optional and the workflow must not block on its absence.

Apply `AGENT_SUBSTITUTIONS` to all `subagent_type` values below.
Spawn `AGENT_AUGMENTS` alongside generic agents (same coordination protocol as /implement).
Run `SKILL_EXTENSIONS` at their specified phase.

**Spawn the right agents based on plan layers (apply `AGENT_SUBSTITUTIONS` first):**

| Layers in plan | Agents to spawn |
|----------------|----------------|
| backend only | `AGENT_SUBSTITUTIONS['python-backend']` or auto-detect backend (Sonnet) + QA (Sonnet) |
| frontend only | `AGENT_SUBSTITUTIONS['frontend']` or frontend (Sonnet) + QA (Sonnet) |
| both | backend + frontend (with substitutions) + QA (Sonnet) |
| infra/deploy | sre (Sonnet) |

**Router-aware spawns (optional, fail-open):** if `ARTH_ROUTER_URL` is set,
before each agent spawn run ONE trivial command (single binary — a compound
block trips the Bash guard):

```bash
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-router.sh" route implementation "<item summary>"
```

(type_hint `implementation` for build agents, `testing` for QA spawns.)
Non-empty output (`model=... effort=... decision_id=...`) → use that model +
effort for the spawn instead of the Sonnet defaults above and record the
`decision_id` with the item's state. When the item concludes (PR opened, or
item abandoned), report best-effort with ONE trivial command:
`bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-router.sh" outcome <decision_id> <true|false> [overridden true|false]`
— `true` when the item landed cleanly, `false` on failure/abandonment;
`overridden true` only when a router decision was returned but a different
model was deliberately used. Empty output (router unset, unreachable, denied,
or unmappable) → the table above stands unchanged, byte-identical to today.
Never blocks, never prompts — safe in the unattended loop.

**Spawn-prompt context injection (O5):** Every agent prompt MUST start with
the cached `SESSION_CONTEXT` from Phase 0. Don't tell agents to re-read
CLAUDE.md or KB files — they already have it. Wrap the stable prefix with
`<!-- CACHE_ANCHOR_START/END -->` so Claude Code's prompt caching can dedupe
across the backend/frontend/qa spawns within this item and across items in
the session (see Phase 0 "Cache-friendly ordering" for rules). Format:

```
<!-- CACHE_ANCHOR_START -->
## Cached Project Context (from autopilot session start — DO NOT re-read)
{SESSION_CONTEXT}
<!-- CACHE_ANCHOR_END -->

## Current Item
{issue body, plan reference, layers, completion criteria}

## Your Role
{agent-specific instructions}
```

This saves ~20k tokens per agent spawn. Across a 5-item session with 4
agents per item that's ~400k tokens of redundant reads avoided. With the
cache anchors in place, the stable prefix is billed once per session
(cache write) and replayed at ~10% cost on every subsequent spawn — an
additional ~3-5x reduction on top of the dedup savings above.

**Backend agent detection:** Check `AGENT_SUBSTITUTIONS` first. Then CLAUDE.md Tech Stack, then project files (`requirements.txt` → python-backend, `package.json` with backend framework → frontend agent as Node backend, `go.mod`/`Cargo.toml` → general-purpose). Default: python-backend.

**QA agent** (subagent_type="{AGENT_SUBSTITUTIONS['qa'] or 'qa'}", model="sonnet", name="qa"):
Always spawned alongside implementation agents (except for simple fixes handled inline).
The QA agent does NOT write code — it reviews and validates:
1. Reviews implementations as they complete
2. Verifies acceptance criteria from the issue/plan are met
3. Runs the project's test suite, linter, and type checker
4. Reports issues back to the responsible implementation agent via SendMessage
5. Marks its tasks done when all checks pass

**Use agent teams for multi-agent work:**
1. Create team `autopilot-{item-number}`
2. Create tasks from the plan
3. Spawn agents, assign tasks
4. Monitor progress via TaskList and teammate messages

**For simple fixes (1-3 files, risk 0-3):**
Skip teams entirely. Use tools directly (Read, Edit, Write, Bash).
This is faster and cheaper than spawning agents for trivial changes.

**Track actual scope:**
As files are changed, update `actual_scope` in workflow state.

**Capture evidence.** After each commit (or significant edit batch), append to
`evidence[]`:

```json
{"id": "eN", "phase": "implement", "kind": "git-diff",
 "ref": "<sha or WIP> (<files>, +X/-Y)",
 "summary": "<brief intent>", "satisfies": [], "captured_at": "<iso>"}
```

Use `git diff --shortstat` to capture stats — never store the diff body. If a new
file was created, also append a `kind: "file"` entry.

Update phase to "qa" when implementation is complete.

### Phase 6: QA

**If a QA agent was spawned (team-based implementation):**

The QA agent handles validation as part of the team workflow:
1. Wait for the QA agent to complete its review and test run
2. If the QA agent reports failures via SendMessage, relay to the implementation agent for fixes
3. Track fix attempts in `attempts.qa_fixes`
4. If still failing after 2 fix attempts: **STOP** and escalate (see below)

**If no QA agent (simple inline fix):**

Run validation directly, appropriate to the change:

**Minimum (always):**
- Run the project's test suite (read CLAUDE.md for the command)
- Run linter
- Run type checker

**For backend changes:**
```bash
cd backend && source .venv/bin/activate && python -m pytest
cd backend && ruff check .
```

**For frontend changes:**
```bash
cd frontend && npm run lint
cd frontend && npx tsc --noEmit
cd frontend && npm test
```

**If QA fails (either path):**
1. Analyze the failure. Is it related to your changes?
2. If yes: fix it (increment `attempts.qa_fixes`).
3. Re-run QA.
4. If still failing after 2 fix attempts: **STOP**.
   - Update workflow state: `phase: "blocked"`
   - Report: "QA failed after 2 fix attempts. Here's what's failing and why I'm stuck."
   - Wait for human guidance.

**Capture evidence (mandatory).** For each QA action:

```json
{"id":"eN","phase":"qa","kind":"test-result","ref":"pytest backend/","summary":"42 passed, 0 failed","satisfies":["c1","c2"],"captured_at":"<iso>"}
{"id":"eN","phase":"qa","kind":"lint-result","ref":"ruff check .","summary":"clean","satisfies":[],"captured_at":"<iso>"}
{"id":"eN","phase":"qa","kind":"type-result","ref":"mypy app/","summary":"clean","satisfies":[],"captured_at":"<iso>"}
```

After capturing, **self-evaluate completion_criteria**: for each unsatisfied
criterion, check whether the new evidence satisfies its `done_when`. If yes,
flip `satisfied: true` and link `evidence_id`.

**If QA passes:**
Update phase to "self-review".

### Phase 7: SELF-REVIEW

Before creating a PR, review your own work. This catches issues QA misses.

**Read the full diff:**
```bash
git diff --stat
git diff
```

**Check against this list:**
1. **Scope guard**: Compare `actual_scope.files_changed` vs `planned_scope.files`.
   - If actual > planned * 1.5: **STOP**. "Scope grew from {N} to {M} files. Review?"
   - If touching layers not in plan: **STOP**. "Started as backend-only, now touching frontend."
2. **Hardcoded values**: Any magic numbers, URLs, credentials, API keys?
3. **Error handling**: Are new code paths handling errors? Especially API calls and DB queries.
4. **Security**: Any user input flowing into queries or templates without sanitization?
5. **Test coverage**: Did you write tests for the new code? If not, why?
6. **Unintended changes**: Files modified that aren't related to the work item?

**Completion criteria check**: For each criterion in `completion_criteria[]`,
verify it's either satisfied (with linked `evidence_id`) or genuinely
out-of-scope-for-this-phase (PR-approval criteria, for instance, only flip
post-merge). If any pre-PR criterion is still unsatisfied with no plausible
evidence path: **STOP**. Don't fudge it.

Append a `kind: "note"` evidence entry summarizing the self-review outcome.

**Risk re-assessment**: Now that code is written, has the risk changed?
If risk increased (e.g., you discovered the fix needs a migration), re-evaluate.
If new risk >= 9: **STOP** and present updated assessment.

**Discovered issues**: If you find unrelated bugs or tech debt during review:
- Do NOT fix them inline
- File separate GitHub issues: `gh issue create --title "..." --body "Found during #141 work"`
- Record in workflow state: `session_summary.issues_filed`

Update phase to "pr" if review passes.

### Phase 8: PR (MANDATORY STOP POINT)

**Always stop here. Never merge without human approval.**

The PR body is **assembled from `evidence[]` and `completion_criteria[]`** — not
from recall. This is the whole point of evidence mapping: the PR description is
a deterministic projection of what actually happened. Read the workflow state
file and synthesize:

```bash
gh pr create --title "fix: short description (#ISSUE)" --body "$(cat <<'EOF'
## Summary
[2-3 bullet points derived from completion_criteria text + planned_scope]

## Completion Criteria
- [x] {c1.text} — {c1.done_when} → satisfied by {evidence ref}
- [x] {c2.text} — {c2.done_when} → satisfied by {evidence ref}
- [ ] {c3.text} — pending PR review

## Risk Assessment
- **Score: X/12 (Level Y)**
- Blast radius: [description] (N/3)
- Reversibility: [description] (N/3)
- Confidence: N% — [reasoning]
- Domain: [description] (N/3)

## Scope Check
- Planned: N files | Actual: M files
- Layers: [backend/frontend/both]
- Scope status: [clean / grew — explanation]

## Evidence
- {e1.kind}: {e1.ref} — {e1.summary}
- {e2.kind}: {e2.ref} — {e2.summary}
- ... (top 5-10 most relevant entries; full log in `.claude/.workflow-state.json`)

## QA Results
- Tests: derived from latest `kind: "test-result"` evidence
- Lint: derived from latest `kind: "lint-result"` evidence
- Types: derived from latest `kind: "type-result"` evidence
- QA fix attempts: N

## What I Didn't Do
- [Things considered but intentionally left out]
- [Related issues filed: #276, #277]

## Test Plan
- [ ] Verify [specific behavior]
- [ ] Check [edge case]

Closes #ISSUE

Co-Authored-By: Claude Autopilot <noreply@anthropic.com>
EOF
)"
```

After `gh pr create` succeeds, **append the PR evidence**:

```json
{"id":"eN","phase":"pr","kind":"pr","ref":"<PR URL>","summary":"<title>","satisfies":[],"captured_at":"<iso>"}
```

**Update workflow state:**
```json
{
  "phase": "awaiting_merge",
  "pr_number": 275
}
```

**Present to user:**
```
AUTOPILOT: PR #275 ready for review.
  "fix: short sessions no longer consume credits (#141)"

  Risk: 5/12 (Level 1 — proceeded autonomously)
  Scope: 3 files planned / 3 actual (clean)
  QA: all tests passing

  Merge when ready. I'll pick up the next item automatically.
```

**Wait for user input.** Do not proceed until the user indicates the PR was merged
(or tells you to move on to the next item).

**Lookahead — prepare the next item while waiting:**

While the PR is open for review, use the idle time to pre-assess the next work item.
This eliminates the cold-start delay between items.

1. Re-run the Phase 1 ranking scan — issues may have been added, closed, or re-labeled
   since the queue was built. Update `priority_queue` in workflow state.
2. Pick the next candidate according to `sort_direction`:
   - Urgent-first: next most-severe rank after the current item (P0 → P5 order),
     skipping anything that overlaps files in the current PR's `actual_scope`.
   - Least-first: next least-severe rank after the current item (P5 → P0 order),
     same overlap rule.
3. Read the issue, run a quick risk classification (Phase 2 level), and record its
   P-rank in the next_item preview.
4. If the candidate is independent (different files/layers), also read the relevant
   source files to understand the problem

Store the result in `next_item`:
```json
"next_item": {
  "type": "issue",
  "number": 162,
  "title": "Feedback nudge reappears after dismiss",
  "rank": "P2",
  "risk_preview": { "score": 3, "reasoning": "1 component, clear repro steps, existing tests" },
  "files_preview": ["backend/app/services/feedback.py", "backend/tests/test_feedback.py"],
  "status": "pre-assessed"
}
```

**Conflict guard:** If the next candidate touches files in the current PR's `actual_scope`,
skip it and try the next one in the queue. Don't start implementation on overlapping files —
that creates merge conflicts when the current PR lands.

**Do NOT start implementation.** Lookahead covers ASSESS + CLASSIFY only. Implementation
waits until the current PR is merged and main is updated.

Present the lookahead in the PR summary (include the P-rank and direction so the user
knows why this one is next):
```
  Next up: #162 "Feedback nudge reappears" (P2, risk 3/12, pre-assessed)
  Direction: descending — 4 items remain in queue after this.
```

### Phase 9: POST-MERGE

**Monitor-aware merge detection**: If `.claude/monitors/pr-merge.json` is configured,
the Monitor watcher registered in Phase 8 fires automatically when GitHub sends the
`pull_request.closed` + `merged=true` event — no user input needed. The post-merge
workflow below runs immediately after the event, with zero token cost while the PR
was open for review.

If Monitor is not configured, the existing manual flow applies: wait for user to
say "continue", "next", or "merged".

When merge is detected (via Monitor event OR user confirms):

0. **Capture review evidence and finalize criteria.** Read PR review status:
```bash
gh pr view <PR> --json reviews,reviewDecision --jq '{decision:.reviewDecision, reviews:[.reviews[] | {state, author:.author.login}]}'
```
Append `kind: "review-status"` evidence and flip the `PR approved` criterion
to `satisfied: true` if `reviewDecision == "APPROVED"`. This closes out the
last criterion before the next item starts.

0b. **Arth Decisions outcomes (`autopilot_classify` + `pr_triage`).** If `DECISIONS_MODE_RESOLVED` is `off`, skip this step entirely — today's behaviour. Otherwise two back-fills, shadow exactly as enforce, each grounded in an event that already happened (US-10):

```bash
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" outcome autopilot_classify --ids "$AP_DECISIONS_IDS" --shipped-unassisted "$AP_SHIPPED_UNASSISTED"
REVIEW_DECISION_RAW=$(gh pr view "$PR_NUMBER" --json reviewDecision --jq '.reviewDecision // ""')
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" outcome pr_triage --pr "$PR_NUMBER" --review-decision "$REVIEW_DECISION"
```

- `AP_DECISIONS_IDS` is `risk.decisions.decision_ids` from the state file (this item's Phase 2 ids; absent or `{}` → skip the first call). `AP_SHIPPED_UNASSISTED` is `true` when `risk.decisions.human_intervention` is `false` — the item reached this step without a "Stop and ask"/"Refuse" band or any other wait for human input beyond Phase 8's mandatory merge gate — else `false`.
- `PR_NUMBER` is the PR merged for this item (Phase 8). `REVIEW_DECISION` maps `REVIEW_DECISION_RAW`: `APPROVED` → `approved`, `CHANGES_REQUESTED` → `changes_requested`, empty / `REVIEW_REQUIRED` / anything else at merge time → `merged_without_review` (never pass the raw GitHub string). `outcome pr_triage --pr N` reads the ids `/review-pr` persisted in `.claude/.decisions-pending-outcomes.jsonl` for that PR number and removes the line; no line (the PR was never reviewed by `/review-pr`) → no-op. For autopilot PRs this call is owned HERE; every other PR is closed out by `/pr`'s post-merge Monitor step (Decision d) — never both.
- Review comments that arrived while the PR was open are handled per `/pr`'s **"Review Activity Handling"** subsection (the shared `comment_size` gate; an `echo` of the session's own comment is never escalated). Autopilot follows that subsection by name rather than duplicating it.

1. **Post-merge CI check (rollback protocol):**

```bash
# Wait briefly for CI to pick up the merge commit, then check
sleep 30
gh run list --branch main --limit 1 --json conclusion,status,databaseId
```

- If CI is **passing** (or still running): proceed normally.
- If CI is **failing** on main after your merge:
  a. Confirm the failure is from your PR (compare failing commit SHA with merge commit)
  b. If your PR broke main:
     ```bash
     git checkout main && git pull
     git revert HEAD --no-edit
     git push origin main
     gh pr create --title "revert: undo #ISSUE (broke CI)" \
       --body "Automated rollback — PR #N caused CI failure on main. Original issue remains open."
     ```
  c. Reopen the original issue with a comment: "Reverted — CI failure: [error summary]"
  d. Record the incident in `.claude/qa-knowledge/incidents/{date}-autopilot-rollback-{issue}.md`
  e. Report to user: "ROLLBACK: PR #275 broke main CI. Reverted. Issue #141 reopened."
  f. Move to next item (do not retry the same issue without human guidance)

2. **Write learnings (dual write — KB + KG):**

Append to `.claude/knowledge/skills/autopilot.md`:
```
### {date} — #{issue_number} ({type})
**Risk**: {score}/12 | **Agents**: {count} | **QA attempts**: {N}
**What worked**: {brief — e.g., "verification caught stale issue, skipped it"}
**What slowed things down**: {brief — e.g., "test fixtures needed Stripe mock, took 2 QA cycles"}
**Pattern**: {reusable insight — e.g., "billing tests in this repo need STRIPE_TEST_KEY env var"}
```

Also write to knowledge graph:
```bash
KG_WRITE="${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/kg-write.sh"   # plugin install: Claude Code substitutes the root at load
[ -f "$KG_WRITE" ] || KG_WRITE=".claude/skills/knowledge-graph/kg-write.sh"   # symlink install
if [ -f "$KG_WRITE" ]; then
    # Write the reusable pattern to KG so other skills benefit too
    "$KG_WRITE" convention "{pattern}" "autopilot"
    # If a rollback occurred, write the incident
    "$KG_WRITE" domain "autopilot rollback: {cause}" "autopilot"
fi
```

Only write when there's something non-obvious to record. Don't log routine successes.

3. **Conditional tech-debt audit** (after 3+ items completed):

```bash
ITEMS_COMPLETED=$(python3 -c "
import json
try:
    with open('.claude/.workflow-state.json') as f:
        d = json.load(f)
    print(len(d.get('session_summary', {}).get('completed', [])))
except:
    print(0)
" 2>/dev/null || echo 0)

CONFIG=".claude/tech-debt-config.json"
TRIGGER_DISABLED=$(python3 -c "
import json, sys
try:
    with open('$CONFIG') as f:
        d = json.load(f)
    print('yes' if d.get('triggers', {}).get('autopilot') == 'disabled' else 'no')
except:
    print('no')
" 2>/dev/null || echo "no")
```

If `ITEMS_COMPLETED >= 3` AND `ITEMS_COMPLETED % 3 == 0` AND trigger is enabled:
Check cumulative LOC changed this session:
```bash
CUMULATIVE_LOC=$(git diff --shortstat $(git log --format='%H' | tail -1) HEAD 2>/dev/null \
    | grep -oE '[0-9]+ insertion' | grep -oE '[0-9]+' || echo 0)
```

If `CUMULATIVE_LOC > 300`: auto-run `/tech-debt --audit-only --invoked-by autopilot` via the Skill tool.
After it completes, log: `AUTOPILOT: Tech-debt audit ran (every 3 items or >300 cumulative LOC). Baseline updated.`

If condition not met OR trigger is disabled: skip silently.

4. Update session summary: add to `completed` (include `agents_spawned` count)
5. Reset `cost.agents_spawned_this_item` to 0
6. If `next_item.status == "pre-assessed"`: promote it to `current_item`, set phase
   to "verify" (skip re-assessment), clear `next_item`. Jump to Phase 3.
7. Otherwise: reset current item and phase to "assess". Loop back to Phase 1.

**If there are no more items** (all issues addressed, no PRs pending):
```
AUTOPILOT: Session complete.

  Completed: 3 items
    ✓ #141 — short session credit refund (PR #275, merged)
    ✓ #162 — feedback nudge fix (PR #276, merged)
    ✓ #71 — sentry env vars (PR #277, merged)

  Filed during work: #278 (stale test cleanup), #279 (billing edge case)
  Agents spawned: 9 total across 3 items

  Nothing left in queue. /autopilot again when new issues come in.
```

Update workflow state: `mode: "idle"`.

## Completion Verification

After each work item's full lifecycle completes (Phase 9: POST-MERGE), spawn the completion-verifier agent (subagent_type="completion-verifier", model="sonnet"):

```
SKILL_NAME: autopilot
FEATURE_NAME: {issue-number or item-slug}
PLAN_PATH: .claude/plans/{feature-name}.md (if applicable)
SPEC_PATH: .claude/specs/{feature-name}.md (if applicable)
FAILURE_LOG: .claude/knowledge/shared/completion-failures.jsonl
AUTO_FIX: false
```

Wait for output. Display verbatim — PASS, GAPS FOUND, or INCONCLUSIVE.
Do NOT block on gaps. User decides whether to rerun.

#### Autopilot Rerun Integration (V2b)

After the completion-verifier output, check if the output contains a `completion_verifier` JSON block.
If it does AND `autopilot_active == true` in `.claude/.workflow-state.json`:

```bash
# Parse the suggested_rerun field
VERIFIER_JSON=$(echo "$verifier_output" | python3 -c "
import sys, re, json
text = sys.stdin.read()
# Extract the first {...} block that contains 'completion_verifier'
match = re.search(r'\{[^{}]*\"completion_verifier\"[^{}]*(?:\{[^{}]*\}[^{}]*)*\}', text, re.DOTALL)
if match:
    try:
        d = json.loads(match.group())
        rerun = d.get('completion_verifier', {}).get('suggested_rerun', {})
        print(rerun.get('skill',''))
        print(rerun.get('feature',''))
        print(rerun.get('flags',''))
    except: pass
" 2>/dev/null)
rerun_skill=$(echo "$VERIFIER_JSON" | sed -n '1p')
rerun_feature=$(echo "$VERIFIER_JSON" | sed -n '2p')
rerun_flags=$(echo "$VERIFIER_JSON" | sed -n '3p')
```

If rerun fields are populated AND gap severity is LARGE: enqueue the rerun command as the next autopilot step before advancing the phase.
If gap severity is SMALL: log the gap and continue the autopilot loop without interrupting.

## Dry Run Mode

If `--dry-run` is passed:
- Run Phase 1 (ASSESS) and Phase 2 (CLASSIFY) normally
- Present the full priority list, risk assessment, and planned approach
- Do NOT proceed to Phase 3+
- Report: "DRY RUN: Would work on #141 (risk 5/12). Plan: [brief]. Approve to start."

This lets users build trust before enabling full autonomy.

## Exiting Autopilot

The user can exit autopilot at any time by:
- Saying "stop", "pause", "exit autopilot"
- Giving a specific instruction (triage router detects non-autopilot intent)

On exit:
1. If mid-implementation: commit work-in-progress, note the branch
2. Update workflow state: `mode: "paused"`, preserve all state
3. Report current status and how to resume

To resume: `/autopilot` (reads existing state and continues).

## Communication Rules

The agent communicates at natural checkpoints, not continuously:

| Event | What to say |
|-------|-------------|
| Starting work on an item | "Starting #141 (risk 5/12). Implementing backend fix for short sessions." |
| QA passed | Nothing (silence = good) |
| QA failed, fixing | "QA: 2 test failures, fixing..." |
| QA failed, stuck | "BLOCKED: Can't resolve test failure after 2 attempts. Need help." |
| Scope grew | "SCOPE: Started at 3 files, now at 6. The fix requires [X]. Continue?" |
| Risk escalation | "RISK: This needs a migration (was risk 5, now risk 9). Approve?" |
| PR ready | Full PR summary (see Phase 8) |
| Moving to next item | "Merged #275. Next: #162 (feedback nudge bug, risk 3/12)." |
| Session done | Full session summary |

**Do NOT:**
- Narrate every file read or edit
- Ask "should I continue?" after every phase (just continue if risk allows)
- Repeat information the user already saw
- Send messages for Level 0-1 actions (just do them)

## Cost Awareness

Minimize API spend by choosing the cheapest capable model:

| Task | Agent/Model | Cost |
|------|-------------|------|
| Project assessment | explore-light (Haiku) or inline | 1x |
| Simple bug fix (1-3 files) | Inline tools (no agent) | 0x (just Opus) |
| Backend implementation | auto-detect backend (Sonnet) | 10x |
| Frontend implementation | frontend (Sonnet) | 10x |
| QA validation (team) | qa (Sonnet) — spawned with impl agents | 10x |
| QA validation (inline) | ops (Haiku) for tests, inline for review | 1x |
| Complex planning | architect (Opus) | 60x — only for risk 6+ |

**Rule: Never spawn an Opus agent for a risk 0-3 task.** Handle it inline or with Sonnet/Haiku.

Arth Decisions `autopilot_classify` selector (Phase 2, **modeled**): ~10 units saved per item in enforce — the band is decided from four logged rubric Scores instead of ad-hoc arithmetic, so routine items stop over-escalating into "Stop and ask" waits and architect-tier planning. Off adds nothing (zero calls); shadow — `DECISIONS_MODE_RESOLVED` = `shadow` — adds one `decisions-state.sh` call per item (≈$0.00004 per ask) and changes nothing else. Modeled from the build plan, not measured.

### Cost Budgets

Track agent spawns in `cost` in workflow state. Increment `agents_spawned` and
`agents_spawned_this_item` every time an agent is spawned (including explore-light).

**Per-item ceiling:**
- If `agents_spawned_this_item >= 6`: **STOP**. Report:
  "COST: This item has used {N} agent spawns (budget: 6). Something is wrong — either
  the scope is too large or the approach needs rethinking. Options: [continue / skip / help]"
- Wait for user input before spawning more agents.

**Session-level tracking:**
- Include `agents_spawned` total in the session summary at the end.
- If total across all items averages > 5 agents per item, note it:
  "Cost note: averaging {N} agents/item this session. Consider breaking large items
  into smaller issues."

**Per-item summary in completed array:**
Each entry in `session_summary.completed` includes `agents_spawned` so users can
spot which items were expensive and why.

---

## Context Hygiene

Autopilot is a loop, not a single completion point. Print this block **verbatim** whenever
the loop **pauses** (waiting for merge approval, user intervention, or explicit stop):

```
─────────────────────────────────────────────
💡 Context tip — autopilot accumulates context across multiple work items,
   planning rounds, QA runs, and agent spawns. Each loop iteration adds more.

   Paused for merge approval?
     This is the right time to /compact or /clear.
     /compact focus on autopilot — {N} items complete, PR #{N} waiting for merge
     Then close the session. The loop state is in .claude/.workflow-state.json.
     When you're ready to continue: /autopilot (it reads the state file and resumes).

   Loop stopped intentionally?
     /clear — state is persisted, the loop resumes cleanly next session.
     Brief: "Continue autopilot — {N} items done, {M} remaining"

   Item took many agent spawns (>5)?
     Context is especially heavy after expensive items. /compact before next item.
     autopilot already tracks this in agents_spawned_this_item — trust the budget.
─────────────────────────────────────────────
```
