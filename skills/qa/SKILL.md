---
name: qa
description: "Run QA checks. Usage: /qa (commit), /qa full (comprehensive), /qa staging (deployed), /qa prod (read-only), /qa e2e-gen (opt-in), /qa visual (opt-in). Flags: <--commit-strict> <--workflow|--classic> <--invoked-by VALUE> <--decisions off|shadow|enforce>"
user-invocable: true
arguments: "<mode> <--commit-strict> <--workflow|--classic> <--invoked-by VALUE> <--decisions off|shadow|enforce>"
verifier-hints: '{"input":["code"],"output":["qa-report"],"checks":["report-exists"]}'
priority: 55
trigger: "run tests|test suite|qa|check quality|validate|verify|are tests passing"
---

# Universal QA Framework

## Quick Reference

**Modes** — first positional arg, default `commit`:
- `commit` — `git diff HEAD~1`, targeted checks on changed files only, 2-4 agents, 5-8 scenarios (~1-3 min)
- `full` — multi-surface QA (web + iOS + domain + challenger in parallel), `git diff main...HEAD`, all checks across full codebase, all worker agents, 10-15 scenarios (~10-20 min)
- `staging` — staging URLs from `CLAUDE.md`, health + smoke + E2E against deployed staging
- `prod` — production URLs from `CLAUDE.md`, **READ-ONLY** health + smoke, no mutations
- `e2e-gen` — analyze frontend diff, map components → routes, spawn qa-e2e-gen, run exploratory Playwright tests (~3-8 min)
- `visual` — analyze frontend diff, spawn qa-visual, navigate routes at desktop+mobile, screenshot + evaluate (~5-15 min)
- `ios` — iOS Simulator visual QA via computer-use MCP (macOS only, requires Xcode + built `.app` bundle, ~5-10 min)

**Flags:** `--commit-strict` (suppress A2 escalation) · `--workflow|--classic` (full-mode F3 fan-out path, classic default — Step F2.5) · `--invoked-by <implement|fix|pr>` (chained call: skip the duplicate continuation prompt) · `--decisions off|shadow|enforce` (legacy `--jev`) (Arth Decisions mode override, resolved once in A1-J; `off` = today's flow; the routing trace's `Why:` carries `Arth Decisions: {mode}` when not off).

**Four-Layer test strategy** (every run): baseline → generated scenarios → property-based → coverage audit.

**Composition (Step 1c):** before spawning agents, load `.claude/registry.json` and apply AGENT_SUBSTITUTIONS / AGENT_AUGMENTS / SKILL_EXTENSIONS — never skip this in autopilot or fast-context invocations.

**Continuation:** pass → suggest `/review-pr` then `/pr` · fail → up to 2 fix attempts (autopilot) or report and ask (guided).

**See also:** `## Reference: Four-Layer Test Strategy` (full layer details) · `## Reference: Monitor Integration — CI Status Watching` (event-driven staging/prod auto-watch) · `## Reference: MCP Automation Tiering` (PRIMARY/SECONDARY/TERTIARY tools) · `## Reference: qa-config.json Walkthrough` (full mode configuration).

## Mode Detection

Parse the mode from the argument:
- No argument / empty → **commit** mode IF the diff has changes; otherwise → **empty-diff picker** (see below)
- "commit" → **commit** mode
- "full" → **full** mode
- "staging" → **staging** deployment verification
- "prod" / "production" → **prod** deployment verification
- "e2e-gen" → **e2e-gen** mode (generate exploratory Playwright tests for changed components)
- "e2e" (exact — not "e2e-gen") → **e2e** sub-mode: spawn the `qa-e2e` agent only, per the Sub-Mode Routing Matrix in `## Mode: full`
- "visual" → **visual** mode (computer-use visual regression check)
- "ios" → **ios** mode (computer-use iOS Simulator visual QA, macOS only)

Flags (combine with any mode):
- `--commit-strict` — commit mode only: suppress the A2 verifier→qa-domain auto-escalation (semantics defined in A2 below; declared here so the flag is discoverable).
- `--workflow` / `--classic` — full mode only: force the F3 fan-out execution path (decided in Step F2.5). **Classic is the default.**
- `--invoked-by <implement|fix|pr>` — set by calling skills. A known caller value skips the guided pass-path continuation prompt and returns the report + verdict to the caller (the caller's own flow contains the user's next-step decision). Unknown value → warn and treat as standalone. Standalone invocations are unchanged, and the failure prompt ("fix and re-run?") is NEVER suppressed.
- `--decisions off|shadow|enforce` — per-invocation override of the Arth Decisions mode (ladder: flag → `ARTH_DECISIONS_MODE` env → project `.claude/qa-config.json` → `.claude/.arth-decisions.env` → global `~/.arthai/config.json`; see `skills/_lib/decisions-guard.md` §3). Resolved once in A1-J via `decisions.sh mode`. `off` is byte-identical to today. Unknown value → warn and treat as unset.

### A1 Empty-diff picker (no-arg + nothing in diff)

When `/qa` is invoked with no argument AND `git diff HEAD` is empty
(nothing changed since last commit), don't silently default to commit mode
— it would have nothing to do. Instead, print a one-line picker:

```
🧪 /qa — diff is empty. [Enter] for full audit · [?] more options · [c] cancel
```

Three keystrokes available, one default action on Enter. Use AskUserQuestion
with three options: "Full audit (default)", "Show more options", "Cancel".

If the user picks "Show more options" (or types `?`), present the full
numbered menu. Discover project-specific QA agents by scanning
`.claude/agents/qa-*.md` for items beyond the toolkit defaults — read each
agent file's frontmatter `description:` for the menu label:

```
🧪 /qa modes:
  [1] commit  · diff-targeted        (~28u, default with diff)
  [2] full    · entire suite         (~61u)
  [3] staging · health + smoke       (~15u)
  [4] prod    · health + smoke       (~15u)
  [5] e2e-gen · gen tests from diff  (~25u)
  [6] visual  · screenshot regress   (~30u)
  [7] ios     · iOS simulator        (~35u)

  Project-specific (from /calibrate):
  {discovered_agents}

  [Enter→2] · [c]ancel
```

In non-interactive mode (CI / autopilot), empty-diff + no mode arg is a
hard error: print `/qa: empty diff — specify mode (commit|full|staging|…)`
and exit non-zero.

### A1-J Arth Decisions mode — resolve once, before the mode line

Resolve the Arth Decisions mode after the mode/arguments above are parsed and before the A1 mode line prints (ladder + semantics: `skills/_lib/decisions-guard.md` §3). `DECISIONS_FLAG` is the value of `--decisions` (empty when absent):

```bash
DECISIONS_MODE_RESOLVED=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions.sh" mode --decisions "${DECISIONS_FLAG:-}" 2>/dev/null || echo off)
```

This is the only Arth Decisions call in Phase 0 (a missing wrapper resolves to `off`); the gates arrive in later phases and must read `DECISIONS_MODE_RESOLVED` rather than re-resolving. The A1 mode line prints `· Arth Decisions: {DECISIONS_MODE_RESOLVED}` on every variant, and the routing trace's `Why:` line carries `Arth Decisions: {DECISIONS_MODE_RESOLVED}` whenever it is not `off`.

### A1-J.1 Gate decisions — shared semantics (Phase 1, read once)

If `DECISIONS_MODE_RESOLVED` is `off`, nothing in this section applies. The Phase 1 gates (G1 + G3 in Step 3, G2 in Step 4b, G6 in Step 10, G4 in Step 11, G5 in A2) never call the wrapper's `ask` from this file. Every gate block starts with the same guard — **if `DECISIONS_MODE_RESOLVED` is `off`, skip the block entirely: today's behaviour, no Arth Decisions command runs, no scratch file is written** — and then calls ONE command (contract: `skills/_lib/decisions-guard.md` §10), parsing its two-line stdout the same way everywhere:

```bash
DECISIONS_OUT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" <gate> --mode "$DECISIONS_MODE_RESOLVED" --skill qa --step <step> <gate inputs>)
DECISION=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^decision=//p')
IDS=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^ids=//p')
```

- `DECISION` is the token the gate branches on; `IDS` is the `{question_id: decision_id}` JSON handed back on that gate's `outcome` call (`{}` when no ask ran — then skip the outcome call).
- **`decision=shadow` always means "do today's path"**: the row is logged with today's decision as `old_decision` and nothing printed changes. **Outcomes are still back-filled in shadow** — that is the calibration data — so each gate's `outcome` call runs after its grounding event (the Sonnet verdict, the pbt-qa result, the review's severity, qa-domain's confirmation) in shadow exactly as in enforce.
- `decision=fallback` (wrapper error, missing python3, validation failure) and `decision=off` → today's path, no outcome call.
- The enforce-only printed lines (`COMPLETION CHECK: PASS (decisions, n=5)`, `GAPS FOUND (decisions): …`, `PBT: no candidates (decisions)`, `(decisions: <surface> <conf>)`) never appear in shadow.
- Scratch inputs: a gate that needs files first runs `DECISIONS_TMP=${DECISIONS_TMP:-$(mktemp -d)}` inside its guard, so nothing is created when off. `DIFF_RANGE` is the Step 2 range — `HEAD~1` in commit mode, `main...HEAD` in full mode — set once in G1 (Step 3).
- Per-gate overrides (`decisions.gates.<gate>.mode`) and lock demotions are resolved inside `decisions-state.sh` (`decisions.sh mode --gate <gate>`); this file only ever reads `DECISIONS_MODE_RESOLVED`.
- Phase 1 ships every gate in shadow; the enforce branches below describe what each token means once an operator flips that gate.

### A1 Mode line — print on every invocation

After the mode is resolved (whether from arg, from default-with-diff, or
from the empty-diff picker), increment usage and print the mode line:

```bash
COUNT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/usage-counter.sh" increment qa)
TIER=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/usage-counter.sh" should-show-ladder qa)
DIFF_FILES=$(git diff --name-only HEAD 2>/dev/null | wc -l | tr -d ' ')
```

**Format** per `skills/_lib/mode-line.md` spec (v4 ladder with `[?]` overflow
since /qa has 7+ modes).

**Case 1 — User passed mode arg explicitly** (e.g., `/qa full`):
```
🧪 /qa {mode} · {mode} from your input · Arth Decisions: {DECISIONS_MODE_RESOLVED}
```
Single line — explicit choice.

**Case 2 — Default fired AND `TIER=flashy`** (first 3 uses or after 30 days):
Render the boxed ladder with `[?]` overflow (top 3 modes shown by name; rest
named in the overflow line so users know what's available):
```
╭─ 🧪 /qa · commit mode picked ────────────────────────────────────
│  Why picked: {DIFF_FILES} files in diff · Arth Decisions: {DECISIONS_MODE_RESOLVED}
│
│  Modes:  → commit   diff-targeted        ~28u  (picked)
│            full     entire suite         ~61u
│            staging  health + smoke       ~15u
│            [?]      4 more: e2e-gen, visual, ios, qa-domain-* (project-specific)
│
│  Switch:  Ctrl-C, ↑, append mode flag, Enter (or [?] to list all)
╰──────────────────────────────────────────────────────────────────
```
The top-3 list shows: picked first, then the two closest by typical use
(default→full as the next-level-up, plus staging as the most-used non-diff
sibling). `[?]` overflow names ALL remaining modes including project-specific
qa-domain-* agents discovered via `.claude/agents/qa-*.md` scan.

**Case 3 — Default fired AND `TIER=dim`** (steady-state):
```
🧪 /qa commit · {DIFF_FILES} files · Arth Decisions: {DECISIONS_MODE_RESOLVED} · [?] modes
```
Single dim line with persistent `[?] modes` escape hatch.

**Case 4 — Picked from empty-diff picker:**
Same as Case 1 (treat as explicit). No ladder.

## Core Execution

You are the Chief QA Agent. Execute the QA framework in the mode resolved above. Commit mode is the canonical path through the steps below; full mode layers Steps F0–F5 on top (see `## Mode: full` for exactly which core steps it reuses); staging/prod follow their own runbook (`## Mode: staging / prod`).

### Execution Steps

1. **Read configuration**: Load `CLAUDE.md` for test commands, services, infrastructure. Also load `qa-manifest.yml` if it exists — an optional project config file (environments, user journeys, smoke-test specs; format defined in `examples/skills/qa/SKILL.md`). Most projects don't have one; CLAUDE.md remains the primary source for URLs and commands.

1b. **Consult Knowledge Graph + Knowledge Base** (context-loading.md protocol):

   **Compiled Memory Context (arth-memory Tier 0.5 — if configured):** the first
   rung of the 3-rung ladder (full contract: `skills/_lib/arth-memory-tier05.md`).
   Attempted ONLY when both bash gates below pass — each line is a single
   trivial command (a compound block trips the Bash guard):
   ```bash
   bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-memory.sh" status                            # must print "configured" — anything else → skip to Tier 0.5 fallback below
   grep -m1 '^ARTH_MEMORY_HEALTH=' .claude/.arth-memory.env 2>/dev/null   # must be ARTH_MEMORY_HEALTH=ok — anything else (or missing file) → skip to Tier 0.5 fallback below
   bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-memory.sh" scope-key                          # → owner/repo; becomes the compile_context scope_key arg
   ```
   If both gates pass, call `mcp__arth-memory__compile_context` with:
   - `scope_key` — the `scope-key` output above
   - `task` — the same 3-5 keywords ({changed file names} {test keywords}) that
     the kg-query call below uses (extract once, reuse for both — do not derive a
     second keyword set)
   - `budget: 2000`

   If the tool is unavailable, errors, or returns empty: inject nothing and fall
   through to the kg-query call below, unchanged.

   On success: prepend the result under `## Compiled Memory Context
   (arth-memory)`, `[mem:…]` citation tokens preserved verbatim.

   **Tier 0.5 — KG query (fallback rung — fires when arth-memory is absent,
   unhealthy, or returned nothing above; fast, ranked):**
   ```bash
   KG_SCRIPT="${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/kg-query.sh"   # plugin install: Claude Code substitutes the root at load
   [ -f "$KG_SCRIPT" ] || KG_SCRIPT=".claude/skills/knowledge-graph/kg-query.sh"   # symlink install
   if [ -f "$KG_SCRIPT" ]; then
       kg_result=$("$KG_SCRIPT" "{changed file names} {test keywords}" --top 10 --threshold 0.3 2>/dev/null)
       # Exit 0 + non-empty: use ranked nodes to prioritize test areas
       # Otherwise: skip, fall through to Tier 1
   fi
   ```
   KG results surface: past bug patterns in changed areas, domain rules to validate,
   conventions that tests should enforce — all ranked by relevance.

   **Tier 1 — KB files (always read, KG supplements but doesn't replace):**
   - Read `.claude/knowledge/shared/conventions.md` for coding rules that tests should enforce
   - Read `.claude/knowledge/shared/domain.md` for business rules to validate

   **Tier 2 — Selective (grep-then-read):**
   - Grep `.claude/qa-knowledge/bug-patterns.md` for known failure patterns in changed areas
   - Grep `.claude/qa-knowledge/incidents/` for past incidents in affected files

   **Sufficiency check:** If KG returned bug patterns for the changed files, prioritize
   those areas in scenario generation. If KG returned nothing and the changed files have
   had past incidents (from Tier 2 grep), flag as high-risk areas needing extra coverage.

   Use all gathered context to inform test scenario generation (Step 4) — prioritize
   areas with past failures and domain rule violations.

1c. **Composition Loading** (Registry Lookup):

   Read `.claude/registry.json` and build:
   ```
   AGENT_SUBSTITUTIONS: composition == "replace" entries with replaces_subagent_type
   AGENT_AUGMENTS: composition == "augment" and integrates_with == "qa"
   SKILL_EXTENSIONS: composition == "extend" and integrates_with == "qa"
   ```
   If no registry exists, all maps are empty — generic QA runs unchanged.

   Apply `AGENT_SUBSTITUTIONS` when spawning QA agents (baseline, scenario-gen, etc.).
   Spawn `AGENT_AUGMENTS` alongside generic QA agents — they add project-specific test
   scenarios (e.g., credit-deduction checks, auth flow validation).
   Run `SKILL_EXTENSIONS` at their specified phase:
   - `pre-baseline`: before running any tests (e.g., seed test data)
   - `post-baseline`: after baseline tests, before generated scenarios
   - `post-main`: after all QA layers complete, as final gate

2. **Analyze changes**:
   - commit mode: `git diff HEAD~1 --name-only`
   - full mode: `git diff main...HEAD --name-only` + `git log --oneline -10`
   - staging/prod: `git log --oneline -1` (just for commit hash in report)

2a. **Revert-check (commit mode only)**:

   In commit mode, before spawning agents, invoke `/revert-check --advisory`:

   ```
   Skill { skill: "revert-check", args: "--advisory" }
   ```

   - If revert-check flags suspected accidental reverts of merged PRs, **annotate the QA
     report** with a top-level `## Suspected Reverts` section showing the flagged files
     and recent PRs. Do NOT block QA execution — let the test layer catch real failures.
   - This is the second line of defense behind `/precheck` and `/pr`'s revert-check
     invocations. By the time QA runs in commit mode, this should rarely fire — but if
     it does, it gives the human an early-warning signal in the QA report rather than
     burying the discovery in a stale-test-assertion failure.
   - Skip in full/staging/prod modes (they aren't pre-commit gates).

2b. **Find related test files with explore-light** (cost: 1x Haiku):

   Before planning which agents to spawn, find what tests already exist for the changed files:

   ```
   subagent_type: "explore-light"
   prompt: "For each of these changed files, find:
   1. Existing test files that test this code (by import, naming convention, or directory)
   2. Whether the test file has been updated in this diff (or is stale)
   3. Related files that SHOULD be tested but might not have tests

   Changed files: {from step 2}
   Return: mapping of source file → test file (or 'NO TEST' if missing)"
   ```

   Use the results to:
   - Skip spawning test agents for files that have no tests (flag as coverage gap instead)
   - Focus test agents on files that DO have tests (verify they still pass)
   - Identify new code without tests (recommend adding them)

3. **Plan test strategy** using the directory heuristic.
   Apply `AGENT_SUBSTITUTIONS` to each agent type before spawning — if a custom QA agent
   exists for a specific domain, use it instead of (or alongside) the generic.

   | Changed files in... | Spawn agent... |
   |---------------------|----------------|
   | Backend directory | backend-qa (Haiku): lint, type check, tests |
   | Frontend directory | frontend-qa (Haiku): lint, type check, tests, build |
   | Frontend pages/routes or E2E tests | e2e-qa (Sonnet): Playwright/Cypress |
   | Schema/type files (both sides) | contract-qa (Haiku): schema diff |
   | Migration files | contract-qa: migration validation |
   | Domain-specific files | domain-qa (Sonnet): business logic checks |
   | 5+ files changed (commit) or full mode | code-review (Sonnet): architectural review |
   | Utility/pure functions, serializers, validators | pbt-qa (Sonnet): infer properties, generate + run PBT |

   **G1 — Arth Decisions test-strategy classification (per changed file).** If `DECISIONS_MODE_RESOLVED` is `off`, skip this block entirely — today's behaviour (the table above decides alone). Otherwise, once per changed file from Step 2 (question file `skills/_lib/decisions/qa/strategy.json`, thresholds act 0.8 / flag 0.6):

   ```bash
   DECISIONS_TMP=${DECISIONS_TMP:-$(mktemp -d)}
   DIFF_RANGE="HEAD~1"   # main...HEAD in full mode (the Step 2 range)
   git diff "$DIFF_RANGE" > "$DECISIONS_TMP/diff.patch"
   DIFF_FILE="$DECISIONS_TMP/diff.patch"
   for F in $(git diff "$DIFF_RANGE" --name-only); do
     DECISIONS_OUT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" strategy --mode "$DECISIONS_MODE_RESOLVED" --skill qa --step 3 --diff "$DIFF_FILE" --file "$F")
     DECISION=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^decision=//p')
     printf '%s -> %s\n' "$F" "$DECISION"
   done
   ```

   Per file, act on its `DECISION`:
   - `<surface> <conf>` (e.g. `backend 0.91`) → Arth Decisions' surface **replaces** that file's table row: `backend` → backend-qa · `frontend` → frontend-qa · `e2e_route` → e2e-qa · `schema_contract` → contract-qa (schema diff) · `migration` → contract-qa (migration validation) · `domain` → domain-qa · `pure_function` → pbt-qa · `config_docs` → no worker for that file. Any token may carry a trailing ` domain` word (e.g. `backend 0.91 domain`, `table domain`): decisions-state.sh appends it when the `touches_business_rule` noul is in its act band — then ALSO add a domain-qa row for that file, whatever the surface decision was (PRD Resolution 5).
   - `<surface> <conf> advisory` (0.6 ≤ conf < 0.8) → keep the table row AND append `(decisions: <surface> <conf>)` to that file's line in the test plan.
   - `table` · `shadow` · `fallback` · `off` → today's table row, silently.

   The fallback is per file: one file's `table`/`fallback` never changes another file's decision. The code-review row is not per-file — G3 below decides its tier. No outcome call for G1 (its ground truth only appears if Step 10 later traces an escaped bug to a file).

   **G3 — Arth Decisions review depth (the code-review row only).** If `DECISIONS_MODE_RESOLVED` is `off`, skip this block entirely — today's behaviour (code-review on Sonnet whenever its row applies). Otherwise, when the code-review row applies (5+ files in commit mode, or full mode), before spawning it:

   ```bash
   DECISIONS_TMP=${DECISIONS_TMP:-$(mktemp -d)}
   git log -1 --format=%B > "$DECISIONS_TMP/message.txt"
   DECISIONS_OUT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" review_depth --mode "$DECISIONS_MODE_RESOLVED" --skill qa --step 3 --diff "$DIFF_FILE" --files "$(cat "$DECISIONS_TMP/files.json")" --message "$DECISIONS_TMP/message.txt")
   DECISION=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^decision=//p')
   REVIEW_IDS=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^ids=//p')
   ```

   `$DECISIONS_TMP/files.json` is written (Write tool) before the call: one object per Step 2 file, `{"path","additions","deletions","kind"}`, counts from `git diff "$DIFF_RANGE" --numstat`, `kind` ∈ `source|test|migration|lockfile|config|docs` by path. `DIFF_FILE` is the G1 diff above.

   - `haiku` → spawn code-review with `model="haiku"` and the **same prompt** as today (only the tier changes, never the scope).
   - `sonnet` · `shadow` · `fallback` · `off` → code-review on Sonnet exactly as today. **Never downgrade on low confidence**: `haiku` is emitted only for `review_depth=skim` at confidence ≥0.8 with `merge_blocker_likely` ≤0.3 (`skills/_lib/decisions/qa/review-depth.json`); everything else — `standard`, `deep`, `uncertain`, a low-confidence `skim`, missing probabilities — is `sonnet`.
   - After the review returns (Haiku or Sonnet, enforce or shadow), unless `REVIEW_IDS` is `{}`:

   ```bash
   bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" outcome review_depth --ids "$REVIEW_IDS" --severity "$REVIEW_SEVERITY" --depth "$REVIEW_DEPTH"
   ```

   `REVIEW_SEVERITY` is the highest severity in the code-review report (`CRITICAL|HIGH|MEDIUM|LOW|NONE`); `REVIEW_DEPTH` is `skim` when Haiku ran, `standard` when Sonnet ran.

   **backend-qa agent instructions (MANDATORY):**
   When spawning the backend-qa agent, include this explicit instruction in its prompt:
   "Run `ruff check .` (or the project's lint command from CLAUDE.md Test Commands table) on
   the FULL backend directory including the `tests/` subdirectory before running pytest.
   Lint failures are CI blockers — report them the same as test failures. Do NOT skip lint
   because 'only test files changed' — CI runs lint on all files."

   **frontend-qa agent instructions (MANDATORY):**
   When spawning the frontend-qa agent, include this explicit instruction in its prompt:
   "Run `npm run lint` (or the project's lint command from CLAUDE.md Test Commands table) IN
   ADDITION to `npx tsc --noEmit`. ESLint and TypeScript are separate CI steps and both must
   pass. Running only `tsc --noEmit` is insufficient — ESLint rules (unused imports, hook
   dependencies, accessibility) are enforced separately in CI and will fail the build if
   skipped locally."

   **Machine-countable summary line (MANDATORY, every worker spawned from this table — both commit and full mode, classic path):**
   Include in each worker's spawn prompt: "End your report with exactly one machine-countable
   summary line: `RESULT: verdict=PASS|FAIL criticals=N warnings=N`." The orchestrator's
   pass/fail roll-up counts these lines instead of parsing prose.

   Also spawn any `AGENT_AUGMENTS` where `integrates_with == "qa"` — these add
   project-specific test scenarios alongside the generic QA agents. Give them:
   "Focus on domain-specific test scenarios the generic QA may miss. Don't duplicate
   standard lint/type/build checks."

   **3g-qa — Load Model Policy (Single Source of Truth).** Read `model-policy.yml` — resolve from the first that exists: `${CLAUDE_PLUGIN_ROOT}/model-policy.yml` (marketplace plugin), `~/.claude-agents/model-policy.yml` (git-clone install), then `.claude/model-policy.yml` (project copy). Build:

   ```
   POLICY[agent_key] = { "model": ..., "effort": ..., "fallback": ... }
   ```

   The worker spawns in Step 5 reference `{POLICY['<key>']['model']}` so the team's tiers propagate from one file. If `model-policy.yml` is missing or unparseable, use the hardcoded tiers in the table above (Haiku for backend-qa / frontend-qa / contract-qa, Sonnet for the rest) — zero regression.

   **G5 — Arth Decisions lane selector (`spawn_lane`).** `model-policy.yml` gives one model and one effort per agent TYPE, so a one-line copy change and a migration validation spawn on the same lane. This gate right-sizes the lane per sub-task, exactly as in `/implement` Step 5 and `/fix` Step 4.2 (same question file, same floors, same three-rung ladder). If `DECISIONS_MODE_RESOLVED` is `off`, skip this block entirely — today's behaviour (every worker spawns on its table tier, no Arth Decisions command runs, no scratch file is written).

   **Ask only about the TEST WORKERS** this step's table and G1 selected — `backend-qa`, `frontend-qa`, `e2e-qa`, `contract-qa`, `domain-qa`, `pbt-qa`, and any `AGENT_AUGMENTS` with `integrates_with == "qa"`. **Never ask about a reviewer, a red-team or a verifier spawn:** `code-review` has its own gate (G3 above) and is a pinned reviewer, `completion-verifier` has G4, and `qa-challenger` / `qa-domain` (A2) / `qa-test-promoter` are independence spawns whose tier is not this gate's to move. `decisions-state.py` enforces the reviewer pin itself (floor (a) → `pinned`, no ask), but do not send them in the first place.

   For EACH selected test worker, one command before that worker is spawned in Step 5 (question file `$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions/shared/spawn-lane.json`, shared with `/implement` and `/fix`):

   ```bash
   DECISIONS_TMP=${DECISIONS_TMP:-$(mktemp -d)}
   DECISIONS_OUT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" spawn_lane --mode "$DECISIONS_MODE_RESOLVED" --skill qa --step 3 --agent "$LANE_AGENT_KEY" --task "$DECISIONS_TMP/lane-$LANE_NAME.md" --files "$(cat "$DECISIONS_TMP/lane-$LANE_NAME-files.json")" --goal "$QA_SCOPE_TITLE" --policy-model "$LANE_POLICY_MODEL" --policy-effort "$LANE_POLICY_EFFORT")
   LANE_DECISION=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^decision=//p')
   LANE_IDS=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^ids=//p')
   LANE_RUNG=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^rung=//p')
   LANE_AGENT=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^agent=//p')
   ```

   Inputs — written with the Write tool before the call (never whole files, never a diff hunk, never a secret): `LANE_NAME` = the worker's spawn name (`backend-qa`, `frontend-qa`, …); `LANE_AGENT_KEY` = its `model-policy.yml` key (`qa` for the generic test workers, the augment's name for an augment); `$DECISIONS_TMP/lane-$LANE_NAME.md` = that worker's brief — the files it must check and the checks it must run (the builder keeps the first 4,000 characters); `$DECISIONS_TMP/lane-$LANE_NAME-files.json` = the Step 2 paths routed to that worker as a JSON list (at most 50 are sent); `QA_SCOPE_TITLE` = the commit subject (commit mode) or the branch's PR title (full mode); `LANE_POLICY_MODEL` / `LANE_POLICY_EFFORT` = `POLICY[LANE_AGENT_KEY]['model']` (or the table's tier when the policy is unreadable) and `['effort']` (empty when the entry has none) — the `old_decision`, shadow baseline and fallback.

   **Router rung (three-rung ladder: router → decisions → policy).** Identical to `/implement` Step 5: **Arth Decisions JUDGES the sub-task, the router DECIDES** the final model + effort from that judgment plus plan pace, credits, governance and the org's past outcome labels, and the static policy lane is the floor and the last fallback. Whenever `ARTH_ROUTER_URL` is set and the mode is `enforce`, `decisions-state.py` sends ONE `/route` request through `skills/_lib/arth-router.sh` (2 s deadline, zero retries) on every asked spawn, with Arth Decisions' judgments as `task.context` hints, `options.llms` limited to the Claude tiers the floors allow and `options.harnesses=["claude-code"]`. The router's answer is final and the floors apply to it again (it may raise, never lower past a floor); router down / slow / error → Arth Decisions' own lane; Arth Decisions down → `POLICY`. `shadow` never calls the router for this gate; `off` runs nothing.

   Branch on `LANE_DECISION` (enforce only; every other token → the table tier exactly as today):
   - `<model> <effort> <down|up|mixed>` (optionally followed by ` floor`) → spawn THIS worker — and only this worker — with `model=<model>`. **The effort half is only real when the gate printed a non-empty `LANE_AGENT`:** Claude Code reads a sub-agent's reasoning effort from its DEFINITION's frontmatter `effort:` and the Task tool has no per-spawn effort input, so a non-empty `LANE_AGENT` names the generated `<agent-key>-effort-<level>` definition — spawn THAT `subagent_type` instead of the plain one. When `LANE_AGENT` is empty the chosen effort is ADVISORY: append the single line `Reasoning effort for this sub-task: <effort>.` to the END of that worker's prompt and expect nothing from it; the gate records `effort_status` (`advisory`) and the outcome call leaves that dimension unlabelled. The gate will never print one for a `haiku` lane — Haiku's model has no reasoning-effort setting at all, so a `haiku low` answer moves the tier only and the row records `effort_status: not_applicable`. Nor will it when `CLAUDE_CODE_EFFORT_LEVEL` is set, which outranks every agent definition (`effort_status: env_override`). Print `⚙️ /qa lane: <name> <policy model> → <model>/<effort> · Arth Decisions: <down|up|mixed> · rung: <LANE_RUNG>`.
   - `policy` · `policy floor` · `pinned` · `shadow` · `fallback` · `off` → spawn on the table tier exactly as today.
   - Keep `LANE_IDS` per worker and the lane each worker actually ran with for the outcome call after Step 5 (`{}` → no outcome call).

   Outcome, once per asked worker, after that worker's report is in (shadow back-fills exactly as enforce):

   ```bash
   bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" outcome spawn_lane --ids "$LANE_IDS" --result "$LANE_RESULT" --model "$LANE_USED_MODEL" --effort "$LANE_USED_EFFORT" --gates-passed "$LANE_GATES_PASSED" --rework-cycles "$LANE_REWORK_CYCLES" --failure-cause "$LANE_FAILURE_CAUSE"
   ```

   `LANE_RESULT` comes from what this run already observed for that worker — never a fresh judgment: `ok_first_try` (the worker emitted its machine-countable `RESULT:` line on its first pass and was never re-spawned); `retried` (that worker had to be run again — a missing or unparseable `RESULT:` line, or a re-run after a flaky failure); `escalated` (the orchestrator took its checks over, or A2 escalated to `qa-domain` for it); `failed` (the worker never produced a usable report). `LANE_GATES_PASSED` is `true` when that worker's `RESULT:` line said `verdict=PASS`, `false` when it said `verdict=FAIL`, empty when it emitted none. `LANE_REWORK_CYCLES` is how many times that worker was re-run (`0` unless `retried`). `LANE_FAILURE_CAUSE` is `plan` when the re-run was caused by a bad brief or a check the worker could not have run (excluded from the lane's label and never reported to the router), `implementation` when the worker had what it needed and still got it wrong, `unknown` otherwise. **One label set:** when the router rung decided, the same command reports the label to the router for the recorded `decision_id` — once, idempotency key `spawn-lane:<Arth Decisions decision id>`.

4. **Generate test scenarios**: Think like real users. What user-facing behavior changed? What edge cases matter? What could break elsewhere?

4b. **Infer and test properties** (PBT layer):
   If the diff contains functions that exhibit testable properties (pure functions,
   serializers, validators, sorters, idempotent operations), spawn a pbt-qa agent:

   The pbt-qa agent:
   - Reads changed function bodies from the diff (not just filenames)
   - Identifies invariants: idempotency, round-trip, monotonicity, length preservation,
     commutativity, transitivity, referential transparency
   - Detects the project's test framework and PBT support:
     - Python + pytest → generate hypothesis tests (or fallback loop if not installed)
     - JS/TS + jest/vitest → generate fast-check tests (or fallback loop)
     - Go → generate testing/quick tests
     - No framework → generate stdlib random loop tests (100 iterations)
   - Runs the generated tests (100 iterations commit mode, 1000 full mode)
   - Reports counterexamples with shrunk minimal inputs (if framework supports shrinking)
   - If a property violation is found, recommend adding a permanent PBT test

   Skip this step if:
   - The diff only touches config/docs/migrations (no testable functions)
   - staging/prod mode (PBT only applies to code changes)

   **G2 — Arth Decisions PBT gate.** If `DECISIONS_MODE_RESOLVED` is `off`, skip this block entirely — today's behaviour (the heuristic above decides whether pbt-qa spawns). Otherwise, after the skip rules above, with `DIFF_FILE` from Step 3 (G1):

   ```bash
   DECISIONS_TMP=${DECISIONS_TMP:-$(mktemp -d)}
   N=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" pbt --mode "$DECISIONS_MODE_RESOLVED" --skill qa --step 4b --count --diff "$DIFF_FILE")
   for i in $(seq 0 $((N - 1))); do
     DECISIONS_OUT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" pbt --mode "$DECISIONS_MODE_RESOLVED" --skill qa --step 4b --diff "$DIFF_FILE" --index "$i")
     DECISION=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^decision=//p')
     printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^ids=//p' > "$DECISIONS_TMP/pbt-ids-$i.json"
     printf 'fn#%s %s\n' "$i" "$DECISION"
   done
   ```

   `N` is the number of qualifying changed functions in diff order (`--count` prints only the integer; each `--index` call asks the five nouls of `skills/_lib/decisions/qa/pbt.json` — act 0.7 / flag 0.4 — for one function). `N` = 0 or `N` > 15 → make no `--index` call; Step 4b runs exactly as today (the >15 cap is EC-3).
   - Each `--index` call prints a third line `function=<name>`; read it with `sed -n 's/^function=//p'`. Collect every `spawn:<hint,hint>` with its function name (e.g. `normalize_email: is_pure,is_idempotent`). If any → spawn pbt-qa **once**, appending the collected hints to its prompt: "Arth Decisions property hints — <function>: <hints>; test these first, do not re-derive them."
   - No `spawn:` but any plain `spawn` · `shadow` · `fallback` → today's path (spawn pbt-qa as the heuristic above decides, no hints).
   - All `skip` → do not spawn pbt-qa; write `PBT: no candidates (decisions)` in the report's `## Property-Based Tests` section (`Framework: skipped`).
   - Outcome, after pbt-qa returns — once per function that triggered (`spawn:`), and in shadow once per function whenever pbt-qa ran; skip a function whose ids file holds `{}`:

   ```bash
   bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" outcome pbt --ids "$(cat "$DECISIONS_TMP/pbt-ids-$i.json")" --found '{"is_pure":true,"has_roundtrip_pair":false,"is_idempotent":true,"preserves_length":false,"is_order_operation":false}'
   ```

   `--found` maps each noul to whether pbt-qa actually exercised a property of that kind for the function (a violation reported, or a permanent test recommended, in that category).

5. **Create team and spawn agents**: Use TeamCreate + TaskCreate + Task tool. Spawn ALL agents in ONE message for maximum parallelism.

6. **Collect results**: Monitor TaskList, collect SendMessage results from all agents.

7. **Run coverage audit**: Review if existing tests still match the codebase. Flag new code without tests, stale tests, dead tests.

8. **Produce report**: Structured QA report with change analysis, check results, failures, warnings, coverage, E2E results, domain quality, code review, scenario results, and actionable next steps.

   Include in the report:

   ## Property-Based Tests
   - Properties inferred: {N} ({list of property names})
   - Framework: {hypothesis | fast-check | rapid | fallback-loop | skipped}
   - Results: {N passed} | {N failed}
   - Counterexamples: {shrunk inputs for failed properties, or "none"}
   - Advisory: {"Add permanent PBT test for X" if violation found}

8b. **Suggest optional next steps** (if frontend files detected in diff):

   After the main report, append:
   ```
   ---
   ### Optional: Extended QA Checks

   Frontend changes detected. Consider these additional checks:

   1. `/qa e2e-gen` — Generate exploratory Playwright tests for changed components
      Covers: happy path, error states, edge cases, accessibility
      Time: ~3-8 min | Cost: Sonnet (10x)

   2. `/qa visual` — Visual regression check with computer-use
      Covers: layout, responsiveness, text readability, interactive elements
      Requires: local dev server running
      Time: ~5-15 min | Cost: Sonnet (10x)
   ```

9. **Cleanup**: Shutdown all agents, TeamDelete, stop QA-started servers.

10. **Knowledge Base + Knowledge Graph Update** (dual write — KB file + KG node):
   - If a generated scenario caught a real bug → append to `qa-knowledge/bug-patterns.md` + `kg-write.sh domain "{bug pattern}" "qa"`
   - If coverage audit found persistent gaps → append to `qa-knowledge/coverage-gaps.md` + `kg-write.sh domain "coverage gap: {area}" "qa"`
   - If a test was flaky (passed then failed or vice versa) → note in `qa-knowledge/flaky-tests.md` + `kg-write.sh domain "flaky: {test}" "qa"`. When the post-test-summary hook injected a `TEST TRIAGE (decisions): flaky_* <conf>` line for that test this run (enforce-only, so never when `DECISIONS_MODE_RESOLVED` is `off`) and the test then passed on rerun, end the flaky-tests.md entry with `(decisions triage <conf>)` — nothing else about the entry changes
   - If a convention violation was caught by tests → `kg-write.sh convention "{violation}" "qa"`
   - Only write if there's something new — deduplicate against existing entries

   ```bash
   KG_WRITE="${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/kg-write.sh"   # plugin install: Claude Code substitutes the root at load
   [ -f "$KG_WRITE" ] || KG_WRITE=".claude/skills/knowledge-graph/kg-write.sh"   # symlink install
   [ -f "$KG_WRITE" ] && "$KG_WRITE" "{type}" "{one-line summary}" "qa"
   ```

   If a KG node from Step 1b proved useful (a past bug pattern correctly predicted a
   failure area), reinforce it by calling `kg-write.sh` with the same summary.

   **G6 — Arth Decisions KB dedupe (per candidate entry).** If `DECISIONS_MODE_RESOLVED` is `off`, skip this block entirely — today's behaviour (the dedupe rule above, by eye). Otherwise, for each bug-pattern / coverage-gap / flaky entry about to be appended:

   ```bash
   DECISIONS_TMP=${DECISIONS_TMP:-$(mktemp -d)}
   printf 'type: %s\n%s\n' "{bug-pattern|coverage-gap|flaky}" "{entry text}" > "$DECISIONS_TMP/kb-candidate.txt"
   grep -n -i "{module or file keyword}" ".claude/qa-knowledge/{target}.md" > "$DECISIONS_TMP/kb-existing.txt"
   DECISIONS_OUT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" kb_dedupe --mode "$DECISIONS_MODE_RESOLVED" --skill qa --step 10 --candidate "$DECISIONS_TMP/kb-candidate.txt" --existing "$DECISIONS_TMP/kb-existing.txt")
   DECISION=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^decision=//p')
   ```

   The existing file is the grep-narrowed slice of the target KB file (`grep -n`, so each line is `<id>:<text>` with `id` = line number in that file; an empty slice → `append`, EC-12).
   - `duplicate:<id>` → do NOT append; reinforce the matched node instead: `"$KG_WRITE" "{type}" "<text of line <id> in the target file>" "qa"` — the same summary as the existing entry, i.e. the Step 1b reinforcement path.
   - `append` · `shadow` · `fallback` · `off` → today's dedupe rule and append.
   No outcome call: `kb_dedupe` has no automatic ground truth (see `notes` in `skills/_lib/decisions/qa/kb-dedupe.json`).

10b. **Offer test promotion (qa-test-promoter)**: Only runs if Step 10 recorded one or more
   "generated scenario caught a real bug" entries this run. No bug caught → this step is a
   no-op (zero cost).

   - **Interactive (guided) runs** — ask via AskUserQuestion:
     "Promote {N} bug-catching scenario(s) to permanent regression tests?"
     Options: "Promote all ({N})" · "Pick which" · "No — keep ephemeral" (default).
     On "Promote all" (or per picked scenario): spawn `qa-test-promoter`
     (subagent_type="qa-test-promoter", model per model-policy: haiku), passing the
     scenario description, failure details, service (backend|frontend|e2e), and date.
     Cap: at most 3 promotions per run (the agent's own contract). On "No": skip —
     scenarios remain ephemeral.
   - **Non-interactive runs (CI / autopilot / fast-context) — NEVER prompt; default to
     no-promote.** Note the unpromoted catch count in the report so a human can promote later.
   - Report the created test file path(s) and provenance file path(s)
     (`.claude/qa-knowledge/promoted-tests/{date}-{slug}.md`) in the QA report footer and
     the post-run checklist line.

   This is the sanctioned exception to the ephemeral-scenario rule: promotion goes only
   through qa-test-promoter's own verification rules (match project test conventions,
   verify the test passes against current code, refuse false positives).

11. **Completion Verification**: Skip if: (a) mode is staging or prod — the verifier checks plan completion, which is irrelevant for deployment health checks; or (b) commit mode AND `git diff --stat HEAD~1 | tail -1` reports fewer than 50 total insertions+deletions. Both skip rules are evaluated first, exactly as today — when either applies, neither the verifier nor the G4 gate below runs.

**G4 — Arth Decisions verifier pre-check.** If `DECISIONS_MODE_RESOLVED` is `off`, skip this block entirely — today's behaviour (spawn the Sonnet verifier below). Otherwise, write the five inputs, then ask (question file `$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions/verifier.json`, 5 nouls, act 0.85 / flag 0.15):

```bash
DECISIONS_TMP=${DECISIONS_TMP:-$(mktemp -d)}
git diff "$DIFF_RANGE" --name-only > "$DECISIONS_TMP/changed.txt"
DECISIONS_OUT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" verifier_qa --mode "$DECISIONS_MODE_RESOLVED" --skill qa --step 11 --report "$DECISIONS_TMP/report.md" --results "$DECISIONS_TMP/results.txt" --commands "$DECISIONS_TMP/commands.txt" --changed "$DECISIONS_TMP/changed.txt" --required "$DECISIONS_TMP/required.txt")
DECISION=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^decision=//p')
VERIFIER_IDS=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^ids=//p')
```

Inputs — all except `changed.txt` are written with the Write tool before the call, from what this run already holds. **Never query GitHub for them**: commit mode has no PR, `gh` may be absent from the machine (a checkout without it fails the call and, in an eval cell, trips the blindness scan), and PR context is `/pr`'s job. If a step of yours would run `gh`, first check `command -v gh` and skip the step when it is missing.
- `report.md` — the Step 8 QA report text, verbatim.
- `results.txt` — one line per worker spawned in Step 5: `agent=<name> RESULT: verdict=PASS|FAIL criticals=N warnings=N` (the worker's own machine-countable line; a worker that emitted none → `agent=<name> RESULT: missing`).
- `commands.txt` — one line per command the workers ran (from their reports / the tool log): `agent=<name> <command>`.
- `changed.txt` — the Step 2 changed-file list (the `git diff` line above; `DIFF_RANGE` from Step 3).
- `required.txt` — one command per line from the CLAUDE.md `## Test Commands` table read in Step 1.

Then branch on `DECISION`:
- `pass` → write `COMPLETION CHECK: PASS (decisions, n=5)` verbatim as the verifier line in the QA report; do not spawn the verifier.
- `gaps:<qid>` → write `GAPS FOUND (decisions): <statement>` as the verifier line, where `<statement>` is that question's `instructions` sentence from the verifier question file; do not spawn the verifier. Save the line to `$DECISIONS_TMP/verifier-output.txt` (A2 reads it).
- `spawn` · `shadow` · `fallback` · `off` → spawn the completion-verifier exactly as below.
- After the Sonnet verifier returns (`spawn` and `shadow` — the grounding event), unless `VERIFIER_IDS` is `{}`:

```bash
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" outcome verifier_qa --ids "$VERIFIER_IDS" --verdict "$VERIFIER_VERDICT" --gaps "$DECISIONS_TMP/verifier-output.txt"
```

`VERIFIER_VERDICT` is the verifier's own verdict — `PASS`, `GAPS FOUND` or `INCONCLUSIVE`; `$DECISIONS_TMP/verifier-output.txt` holds its full output (written with the Write tool when it returns; `--gaps` is only read for `GAPS FOUND`).

Otherwise, spawn the completion-verifier agent (subagent_type="completion-verifier", model="sonnet"):

```
SKILL_NAME: qa
FEATURE_NAME: {mode or feature context}
PLAN_PATH: .claude/plans/{feature-name}.md (if applicable)
SPEC_PATH: .claude/specs/{feature-name}.md (if applicable)
FAILURE_LOG: .claude/knowledge/shared/completion-failures.jsonl
AUTO_FIX: false
```

Wait for output. Include the verifier's verdict line in the QA report **before** the
continuation prompt — never after it in attention order — displayed verbatim: PASS,
GAPS FOUND, or INCONCLUSIVE.
Non-blocking for the verdict — but NOT optional to run; the post-run checklist line
(Continuation section) makes a skip visible. User decides whether to rerun on gaps.

#### A2 — Auto-escalation when verifier flags domain-logic gap

**Only fires in commit mode.** If `completion-verifier` returned a
`GAPS FOUND` or `INCONCLUSIVE` verdict AND the gap mentions domain-logic
issues (state-machine errors, enum/status inconsistencies, business rule
violations), commit mode's targeted suite was insufficient — auto-escalate
by spawning the `qa-domain` agent.

**Detection (parse verifier output):**
- Verdict is `GAPS FOUND` or `INCONCLUSIVE`
- Gap text contains any of: "state machine", "domain", "business rule",
  "enum", "status", "invariant", "constraint"

**G5 — Arth Decisions domain-logic trigger.** If `DECISIONS_MODE_RESOLVED` is `off`, skip this block entirely — today's behaviour (the keyword list above decides). Otherwise, when the verdict rule matches, ask before applying the keyword test (question file `skills/_lib/decisions/qa/a2.json`, noul `gap_is_domain_logic`, single cutoff 0.6):

```bash
DECISIONS_TMP=${DECISIONS_TMP:-$(mktemp -d)}
DECISIONS_OUT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" a2 --mode "$DECISIONS_MODE_RESOLVED" --skill qa --step A2 --verifier-output "$DECISIONS_TMP/verifier-output.txt")
DECISION=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^decision=//p')
A2_IDS=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^ids=//p')
```

`$DECISIONS_TMP/verifier-output.txt` is the verifier output saved in Step 11 (the Sonnet verifier's full output, or the `GAPS FOUND (decisions): …` line when G4 issued the verdict).
- `escalate` → detected — the keyword list is not consulted.
- `no` → not detected — the keyword list is not consulted.
- `shadow` · `fallback` · `off` → the keyword list above decides, as today.

`--commit-strict` semantics are unchanged: it suppresses the escalation whatever `DECISION` says (EC-7). After qa-domain returns — whenever A2 fired, keyword-triggered in shadow or Arth Decisions-triggered in enforce — unless `A2_IDS` is `{}`:

```bash
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" outcome a2 --ids "$A2_IDS" --confirmed "$A2_CONFIRMED"
```

`A2_CONFIRMED` is `true` when qa-domain's findings confirm a real domain-logic gap, else `false`.

**If detected AND user did NOT pass `--commit-strict`:**

1. Reprint mode line in escalation form (boxed, always — decay does not apply):
```
╭─ 🧪 /qa · commit → spawning qa-domain ───────────────────────────
│  Trigger: verifier flagged {summary of gap}
│  Was:     commit (diff-targeted)
│  Now:     commit + qa-domain (domain-logic validation pass)
│
│  Skip qa-domain: Ctrl-C, ↑, append --commit-strict, Enter
╰──────────────────────────────────────────────────────────────────
```

2. Spawn `qa-domain` (subagent_type="qa-domain", model="sonnet") with the
   verifier's gap output as context. Wait for its findings.

3. Append qa-domain's findings to the unified report. Re-run completion-verifier
   with the augmented context to confirm the gap is closed (one more pass only,
   no infinite escalation).

**If detected AND `--commit-strict` was passed:**

Trust the override. Print soft warning, do not spawn qa-domain.

**If not detected:** Continue with the standard commit-mode flow.

This A2 escalation only adds 1 Sonnet spawn (~7 units) and only when the
verifier itself flagged a domain concern — much cheaper than running full
mode by default.

### Important Notes
- Read CLAUDE.md for ALL project-specific paths, commands, ports, and conventions
- Generated scenarios are NOT persisted as test files — they're one-off explorations
- If a generated scenario catches a bug, Step 10b offers to promote it into a permanent regression test via qa-test-promoter (guided runs only; non-interactive runs default to no-promote)
- Domain validation Tier 3 is ADVISORY ONLY — never gates deployment
- Use 600000ms timeout for E2E Bash calls

## Continuation (Workflow Chaining)

After QA completes, print the post-run checklist line FIRST — the verdict and any
continuation prompt appear after it, never before (mirrors /implement Step 8.5). This
makes a skipped Step 10 KB write, Step 10b promotion offer, or Step 11 verifier visible
instead of silently buried under the reward:

```
Post-run checklist: completion-verifier {✓|✗|skipped: reason} · learning loop: bug-patterns +{N} · gaps +{N} · flaky +{N} · incidents +{N} (or "nothing new") · promotions {N | "none offered"}
QA: {PASS | FAIL — N failure(s)}
```

These tail steps (10, 10b, 11) are non-blocking for the verdict — but NOT optional to run.

**If autopilot is active** (check `.claude/.workflow-state.json` mode == "autopilot"):
- If QA **passed**: proceed to `/review-pr` then `/pr`
  - Detect change type: if `.claude/.fix-scope-lock.json` exists → bug fix, else → feature
  - Run `/review-pr --type {bug|feature}` for automated review
  - If review passes → update workflow state: `phase: "pr"`, create PR
  - If review has blocking issues → attempt fix, re-run QA + review
- If QA **failed**: attempt fix (max 2 rounds), then re-run QA
  - If still failing after 2 attempts: STOP, report failures, wait for human
  - Update workflow state: `phase: "blocked"`, increment `attempts.qa_fixes`

**If guided mode** (no autopilot or mode != "autopilot"):
- If QA **passed** AND `--invoked-by <implement|fix|pr>` was passed: **skip the prompt
  below** — return the report + verdict to the caller and stop. The caller's own flow
  (implement 8.3–8.5 / fix 6.3–6.4 / pr Step 2 onward) already contains the user's
  next-step decision; prompting here would duplicate it. The failure branch below is
  NEVER suppressed.
- If QA **passed**:
  - Detect change type:
    - `.claude/.fix-scope-lock.json` exists → this is a **bug fix**
    - `.claude/plans/*.md` was referenced → this is a **feature**
    - Neither → ask user or default to feature
  - Present:
    ```
    QA passed. Next step: code review before creating PR.

    Detected: {bug fix | feature}
    Recommended: /review-pr {--type bug | --type feature}

    This will check: {scope compliance + regression test (bug) | plan completeness + test coverage (feature)}
    Then: /pr to create the pull request.

    Run /review-pr now? Or skip to /pr?
    ```
  - If user says "skip" → proceed to `/pr` directly
  - If user approves → run `/review-pr`, then suggest `/pr`
- If QA **failed**: "QA found N failures. Here's what went wrong: [details]. Should I fix and re-run?"

## Mode: staging / prod — Deployed-Environment Runbook

Triggered by `/qa staging` or `/qa prod`. These are deployment health runbooks, not code
gates: no diff analysis beyond the commit hash (Step 2), no agent fan-out, no revert-check,
no completion-verifier (Step 11's skip rule).

### Runbook

1. **Resolve URLs**: read the `## Environments` and `## Infrastructure` tables in CLAUDE.md
   for the target environment's base URL and health endpoint. If `qa-manifest.yml` defines
   an environments block, it takes precedence. If neither source has the URL, ask the user
   once — and suggest adding it to CLAUDE.md so the next run is zero-prompt.
2. **Health checks**: hit the health endpoint(s). Verify HTTP 200 AND the JSON body shape
   (status field, dependency checks if exposed). A 200 with a degraded body is a finding,
   not a pass.
3. **Smoke checklist**:
   - **Auth check** — if a test token/credential is available (`.env.test`,
     `QA_USERNAME`/`QA_PASSWORD`), verify an authenticated request succeeds. If not
     available, mark "auth: SKIPPED — no credentials" in the report.
   - **Top-N critical routes** — load the routes named in CLAUDE.md (or qa-manifest
     journeys); verify each returns 200 and renders content, not an error page.
4. **E2E — staging ONLY**: run the project's E2E suite against the deployed staging URL.
   Never run E2E against prod.
5. **Prod is READ-ONLY**: **READ-ONLY** health + smoke, no mutations. Never run
   write-tests against production — GET/health/read flows only: no signups, no form
   submissions, no data creation.
6. **Report**: pass/fail per check, annotated with the deployed commit hash from Step 2.
   On failure → suggest `/ci-fix staging|prod` (deploy/CI-shaped causes) or `/incident`
   (production symptoms) — existing routing, just named here.

**Deploy still in flight?** If the health endpoint isn't serving the expected commit yet,
don't poll — see `## Reference: Monitor Integration — CI Status Watching` for the
event-driven variant, or use the `/monitor` skill (`/monitor deploy <service>`) to wake
`/qa staging` when the deploy completes.

## Mode: e2e-gen — Generate Exploratory Playwright Tests

Opt-in mode. Triggered by `/qa e2e-gen`. Not run automatically during commit or full mode.

### Prerequisites

Before running e2e-gen mode, verify:

1. **Playwright config exists**: Look for `playwright.config.ts` or `playwright.config.js`
   in the project. If not found, report: "Playwright not configured — cannot generate E2E tests."
2. **Dev server running**: Check if the base URL from playwright config responds.
   If not: "Dev server not running. Start with: {start command from CLAUDE.md}"

### Execution

1. **Analyze frontend changes**: Run `git diff HEAD~1 --name-only` (commit mode) or
   `git diff main...HEAD --name-only` (if called standalone) and filter for frontend files
   (`*.tsx`, `*.jsx`, `*.vue`, `*.svelte`, files in `pages/`, `app/`, `components/`, `src/`).

2. **Map changed components to routes**: For each changed frontend file, determine which
   routes render it:
   - Check Next.js `app/` or `pages/` directory structure for page files
   - Grep for the component name in page/route files to find routes that import it
   - Read `CLAUDE.md` Local Dev Services table for the base URL
   - If a component can't be mapped to a route, skip it and note it as "unmappable"

3. **Read existing test patterns**: Find 2-3 Playwright test files in the project.
   Identify the selector conventions, import patterns, and auth fixture style.

4. **Spawn qa-e2e-gen agent**: Pass the following context:
   - Affected routes (URL paths)
   - Component mapping (`componentFile → routes[]`)
   - Playwright config path (absolute)
   - Example test file paths (2-3 for pattern reference)
   - Base URL

5. **Collect results**: Wait for qa-e2e-gen agent's SendMessage with test results.

6. **Append to QA report**:
   ```
   ## E2E Gen Results
   {results from qa-e2e-gen agent}
   ```

7. **Cleanup**: The qa-e2e-gen agent handles temp dir cleanup internally.
   Confirm in the report that temp files were removed.

## Mode: visual — Visual Regression Check

Opt-in mode. Triggered by `/qa visual`. Also spawned as part of `full` mode.

### Prerequisites

Before running visual mode, verify:

1. **Dev server running**: Check if the base URL from CLAUDE.md Local Dev Services responds.
   If not: "Dev server not running. Start with: {start command from CLAUDE.md}"
   Do not proceed if the server isn't up — there's nothing to screenshot.

2. **Computer-use MCP available**: The qa-visual agent uses `mcp__computer-use__*` tools.
   If the MCP is not connected, report: "computer-use MCP not connected — cannot run visual QA.
   Connect the MCP and retry."

### Execution

1. **Analyze frontend changes**: Run `git diff HEAD~1 --name-only` (or `git diff main...HEAD`)
   and filter for frontend files. Map changed components to routes (same as e2e-gen mode Step 2).

2. **Identify auth requirements**: Check if routes require login by looking for auth guards,
   middleware, or protected route patterns. If auth is required, find test credentials from
   `.env.test` or CLAUDE.md.

3. **Spawn qa-visual agent**: Pass the following context:
   - Affected routes (URL paths)
   - Base URL (from CLAUDE.md or playwright config)
   - Auth credentials (if needed)
   - Config (contents of `.claude/qa-config.json` or defaults)
   - Viewports: desktop `1280x800`, tablet `768x1024`, mobile `375x812`
   - Platform: `--platform=web`

4. **Collect results**: Wait for qa-visual agent's SendMessage with findings and severity counts.

5. **Append to QA report**:
   ```
   ## Visual QA Results
   {findings from qa-visual agent}
   ```

6. **Escalate critical issues**: If any CRITICAL findings are reported, flag them at the top
   of the overall QA report as blocking issues that should be fixed before merge.

---

## Mode: ios — iOS Simulator Visual QA

Opt-in mode. Triggered by `/qa ios`. Also spawned as part of `full` mode when iOS surface detected.

### Prerequisites

1. **macOS host**: iOS QA requires macOS with Xcode. On Linux/CI, skip with a SKIPPED log.
2. **computer-use MCP**: Required for simulator screenshot and tap. If unavailable, exit FAIL.
3. **Built .app bundle**: Must exist in `iosAppBundle` path (config) or DerivedData.

### Execution

1. **Check platform**: `uname -s`. If not `Darwin`, log iOS SKIPPED and continue with other surfaces.

2. **Read config**: Load `.claude/qa-config.json` for `iosSimulatorUDID`, `iosAppBundle`, `iosScreens`.

3. **Spawn qa-ios agent**: Pass the following context:
   - Config (contents of `.claude/qa-config.json` or defaults)
   - Timestamp (for artifact naming)

4. **Collect results**: Wait for qa-ios agent's SendMessage with per-screen pass/fail.

5. **Append to QA report**:
   ```
   ## Visual iOS Results
   {findings from qa-ios agent}
   ```

---

## Mode: full — Comprehensive Multi-Surface QA

Full mode runs ALL surfaces in parallel. This is the main mode for pre-PR and CI validation.

**Composition with the core steps:** full mode runs core Steps 1–4b and 7–11 (config,
knowledge, composition, full-mode diff, explore-light mapping, scenario generation, PBT at
1000 iterations, coverage audit, report, cleanup, KB write, promotion offer, verifier),
with Steps F0–F5 below replacing the *surface* handling of Steps 3/5/6/8: the F3 roster is
spawned instead of ad-hoc surface agents (the non-surface Step 3 rows — backend-qa,
frontend-qa, contract-qa, code-review, pbt-qa — still apply), and F4/F5 aggregation
produces the unified report. The Phase 1 Arth Decisions gates (G1/G3 in Step 3, G2 in Step 4b, G6 in
Step 10, G4 in Step 11, G5 in A2) live in those core steps, so they fire identically on
`PATH=classic` and `PATH=workflow` — F2.5 only chooses how the F3 roster is spawned, and the
F3/F3-W roster prompts are untouched.

### Step F0: Read Config — Tasks 4, 5

At the start of `full` mode, read `.claude/qa-config.json` from the project root.
If absent, or for any key it does not set, use these defaults:

```json
{
  "viewports": [[1280, 800], [768, 1024], [375, 812]],
  "pages": ["/"],
  "diffThreshold": 0.05,
  "networkMockPatterns": [],
  "iosSimulatorUDID": null,
  "iosAppBundle": null,
  "iosScreens": [{"name": "home", "taps": []}],
  "authMode": "env"
}
```

Pass the resolved config into every spawned agent's prompt.

### Step F1: Surface Detection — Task 4

Scan the project root to determine which surfaces are present:

```bash
# Web surface
ls package.json 2>/dev/null && echo WEB || echo NO_WEB

# iOS surface
ls *.xcodeproj *.xcworkspace 2>/dev/null && echo IOS || echo NO_IOS
```

| Detected | Surfaces to run |
|----------|----------------|
| `package.json` only | Web (qa-visual + qa-e2e) |
| `*.xcodeproj` / `*.xcworkspace` only | iOS (qa-ios) |
| Both | Multi-surface: all three agents |
| Neither | Web-only (default assumption) |

### Step F2: Graceful-Skip Checks — EC-1/2/3/4/11

Before spawning agents, check each surface for required capabilities:

**iOS checks (EC-1):**
```bash
uname -s  # must be Darwin
which xcrun 2>/dev/null  # must exist
```
If either fails: mark iOS as SKIPPED, do NOT spawn qa-ios. Continue with web surfaces.

**Web visual checks (EC-2, EC-3):**
- computer-use MCP: qa-visual handles its own EC-2 check internally (returns SKIPPED, not FAIL).
- claude-in-chrome: qa-visual falls back to Playwright automatically (EC-3 — handled internally).

**E2E checks (EC-4):**
- Playwright: qa-e2e handles its own EC-4 check internally (returns BLOCKED, not FAIL).

**iOS bundle (EC-11):**
- qa-ios handles DerivedData heuristic and BLOCKED state internally.

Skip decisions are documented in the unified report with the reason string.

### Step F2.5: Execution-Mode Decision (workflow vs classic)

Full mode's F3 fan-out is **workflow-capable**: the F3 roster can spawn either as today's
TeamCreate + Task agents (classic) or as a dynamic Workflow of parallel isolated tasks
returning the existing qa-results JSON schema (workflow). Decide the path here, ONCE,
after the graceful-skip checks — F2 runs first, so SKIPPED surfaces never enter either
path. **This gate exists only in full mode; commit mode has no workflow path.** Full gate
spec: `skills/_lib/workflow-guard.md`.

```
PREFS="$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/workflow-prefs.sh"
```

1. **Resolve mode** —
   `flag` = `--workflow`→on · `--classic`→off · (none)→""
   `PREF` = `bash "$PREFS" get-default`  (auto|on|off)
   `EXECUTION_MODE` = flag ▸ PREF ▸ "auto".
   If `EXECUTION_MODE="off"` → `PATH=classic`, gate done.

2. **Version gate (hard)** — `[ "$(bash "$PREFS" version-ok)" = "yes" ]`; if `no`,
   tell the user once `Dynamic workflows need Claude Code ≥ 2.1.154 — run: claude update`,
   set `PATH=classic`, gate done.

3. **Enabled gate** — `HOW=$(bash "$PREFS" disabled-how)`:
   - `none` → continue.
   - `settings:<path>` → **interactive mode only:** AskUserQuestion (enable prompt,
     workflow-guard §2): *Enable & use workflow* → `bash "$PREFS" enable-in <path>`; continue ·
     *Enable for next session* → `enable-in <path>`; `PATH=classic`, gate done ·
     *Classic this time* → `PATH=classic`, gate done.
     **In NON-INTERACTIVE mode never prompt** — suppress the enable prompt, print one line
     (`Workflows disabled in <path> — running classic full-mode QA.`), `PATH=classic`, gate done.
   - `env` → inform `Workflows off via CLAUDE_CODE_DISABLE_WORKFLOWS=1 — unset to enable`;
     `PATH=classic`, gate done.

4. **Default resolution** — `EXECUTION_MODE="on"` → `PATH=workflow`. Otherwise
   (`EXECUTION_MODE="auto"`: no flag and no/auto pref) → `PATH=classic`. **Classic is the
   default** — a deliberate deviation from workflow-guard's tier default ("on" for qa, §4.1)
   until the workflow F3 path is validated; the override is recorded in workflow-guard's
   EST-table note.

5. **Route** — `PATH=workflow` → run **Step F3-W** instead of F3's TeamCreate spawns,
   wrapped in try/catch: on ANY Workflow failure, fall back to the classic F3 spawns
   silently with one log line — `Workflow unavailable — running classic full-mode QA.` —
   (workflow-guard §6: classic is always the floor). `PATH=classic` → F3 as written.

A2 escalation, the F4 verdict math, the exit codes, and the F5 report format are identical
in both paths — only HOW the F3 agents are spawned changes.

### Step F3: Spawn All Agents in Parallel — Task 4

**If `PATH=workflow` (Step F2.5):** run **Step F3-W** below instead of the spawns in this
section (falling back here on any Workflow failure). **If `PATH=classic` (the default):**
proceed as written.

Spawn all applicable agents simultaneously using TeamCreate + TaskCreate:

| Surface | Agent | Condition |
|---------|-------|-----------|
| Visual Web | `qa-visual` | `package.json` found or default |
| E2E | `qa-e2e` | `package.json` found or default |
| iOS Visual | `qa-ios` | `*.xcodeproj` found AND macOS host |
| Domain | `qa-domain` | always |
| Adversarial | `qa-challenger` | full mode only |

Pass to each agent:
- The resolved `.claude/qa-config.json` contents
- The base URL (from CLAUDE.md or playwright config)
- The timestamp string (for artifact naming consistency)

**qa-results JSON for ALL five agents:** qa-visual, qa-e2e, and qa-ios already write
`qa-results/qa-{name}-{timestamp}.json`. In full mode, qa-domain and qa-challenger must
ALSO write `qa-results/qa-{name}-{timestamp}.json` in the same schema
(`{agent, mode, findings[{type, severity, description, detail}], verdict, artifacts}`) —
**additive** to their SendMessage reports, which are unchanged — so F4's deterministic
aggregation covers all five agents instead of three. Include this requirement in their
spawn prompts.

### Step F3-W: Spawn via Workflow (PATH=workflow only)

Runs INSTEAD of F3's TeamCreate spawns when `PATH=workflow` (Step F2.5). Only HOW the
agents are spawned changes. Build the roster exactly as F3 does — surface detection from
F1, graceful-skip results from F2, and **Composition Step 1c AGENT_SUBSTITUTIONS applied
to the roster first** — then run the applicable agents as parallel isolated Workflow tasks
returning the existing qa-results schema:

```js
export const meta = {
  name: 'qa-full-fanout',
  description: 'Full-mode QA surface fan-out: visual, e2e, ios, domain, challenger',
  phases: [{ title: 'QA Surfaces' }],
}

const QA_RESULT = {
  type: 'object', additionalProperties: false,
  required: ['agent', 'mode', 'findings', 'verdict'],
  properties: {
    agent:    { type: 'string' },
    mode:     { type: 'string' },
    findings: { type: 'array', items: {
      type: 'object', additionalProperties: false,
      required: ['type', 'severity', 'description'],
      properties: {
        type:        { type: 'string' },
        severity:    { type: 'string', enum: ['CRITICAL', 'HIGH', 'MEDIUM', 'LOW', 'INFO'] },
        description: { type: 'string' },
        detail:      { type: 'string' },
      } } },
    verdict:   { type: 'string', enum: ['PASS', 'FAIL', 'BLOCKED', 'SKIPPED'] },
    artifacts: { type: 'array', items: { type: 'string' } },
  },
}

phase('QA Surfaces')
const results = await parallel(ROSTER.map((r) =>
  () => agent(`{r.prompt — same context as the classic F3 spawn: resolved qa-config, base URL, timestamp}`,
    { label: r.name, phase: 'QA Surfaces', schema: QA_RESULT,
      model: `{POLICY[r.name]?.model or 'sonnet'}`,
      agentType: `{AGENT_SUBSTITUTIONS[r.name] or r.name}` })))
return { results }
```

After the Workflow returns, write each task's result object to
`qa-results/qa-{agent}-{timestamp}.json` — **F4 aggregation consumes the same files in
both paths**, and the F4 failure math, exit codes, and F5 report format are unchanged.

**try/catch (workflow-guard §6 floor):** wrap the Workflow call in try/catch. On ANY
Workflow failure, fall back to the classic F3 spawns silently with one log line:
`Workflow unavailable — running classic full-mode QA.` Classic is always the floor.

### Step F4: Collect Results and Aggregate — Task 4

After all agents complete:

1. **Read all results files** from `qa-results/`:
   ```bash
   ls qa-results/*.json 2>/dev/null
   ```

2. **Parse each JSON file** to extract `verdict` and `findings`.

3. **Count failures**: a finding counts as a failure if:
   - `severity == "CRITICAL"` in a `FAIL` verdict file.
   - `verdict == "FAIL"` with findings present.
   - `verdict == "BLOCKED"` does NOT count as failure.
   - `verdict == "SKIPPED"` does NOT count as failure.

4. **Compute top-line verdict**:
   - Zero CRITICAL findings and zero FAIL verdicts → `PASS`
   - One or more CRITICAL findings or FAIL verdicts → `FAIL — N failure(s)`

### Step F5: Write Unified Report — Task 4, US-7

Record start time at the beginning of `full` mode. Record end time here.

Write `qa-report-{timestamp}.md` to the project root:

```markdown
# QA Report — {timestamp}

**{PASS / FAIL — N failure(s)}**

---

## Visual Web

{If qa-visual wrote PASS}: No visual regressions detected across 3 viewports.
  Screenshots: {list artifact filenames}
{If qa-visual wrote FAIL}: **{N} CRITICAL finding(s)**:
  - {page} / {viewport}: {description}
{If qa-visual wrote SKIPPED}: SKIPPED — {reason}
{If qa-visual not spawned}: SKIPPED — web surface not detected or computer-use MCP unavailable.
{If BASELINE ESTABLISHED}: BASELINE ESTABLISHED — no diff performed. Re-run to compare.

## Visual iOS

{If qa-ios wrote PASS}: All {N} screens passed.
  Screens: {list screen names and artifact filenames}
{If qa-ios wrote FAIL}: **{N} FAILED screen(s)**:
  - {screen}: {description}
{If qa-ios wrote SKIPPED}: SKIPPED (not macOS) — iOS testing requires macOS with Xcode.
{If qa-ios wrote BLOCKED}: BLOCKED — {reason}
{If qa-ios not spawned}: SKIPPED (not macOS) — iOS testing requires macOS with Xcode.

## E2E

{If qa-e2e wrote PASS}: All E2E flows passed. Auth: {skipped if no creds | passed}.
{If qa-e2e wrote FAIL}: **{N} CRITICAL finding(s)**:
  - {type}: {description}
{If qa-e2e wrote BLOCKED}: BLOCKED — Playwright not installed.
{If auth flows skipped}: Auth flows: SKIPPED — set QA_USERNAME and QA_PASSWORD to enable.

## Accessibility

{If axe findings present in qa-e2e output}: **{N} violation(s)**:
  - Rule: {rule_id} | Element: {selector} | Fix: {remediation}
{If no axe findings}: No axe-core violations detected.
{If axe skipped}: SKIPPED — @axe-core/playwright not installed.

## Domain

{qa-domain findings or "No issues found"}

---

**Total runtime: {duration}**
```

Exit 0 on PASS. Exit 1 on FAIL.
SKIPPED and BLOCKED entries do NOT affect exit code.

### Sub-Mode Routing Matrix — Task 5

| Invocation | Agents spawned |
|-----------|---------------|
| `/qa visual` | `qa-visual` only (web) |
| `/qa e2e` | `qa-e2e` only |
| `/qa ios` | `qa-ios` only |
| `/qa full` | All surfaces per detection + domain + challenger |

---

## Context Hygiene

After the QA report is delivered (Step 8 / visual mode Step 5), print this block **verbatim**:

```
─────────────────────────────────────────────
💡 Context tip — QA accumulates agent outputs, test logs, and scenario results.

   QA passed → continuing to /pr?
     Stay in session — context pressure is manageable and /pr is next in the chain.
     /compact focus on QA results — passed, ready to PR  (only if session feels slow)

   QA found failures → fixing them now?
     If failures are in the same area as your last change: stay in session, fix inline.
     If failures are in a different area (unrelated): /clear + new session for /fix.
     Don't let unrelated failure context contaminate the fix.

   Full mode QA after a long /implement session?
     High context pressure. /compact focus on QA {passed/failed} — {summary} before /pr.
─────────────────────────────────────────────
```
<a id="four-layer-test-strategy"></a>
## Reference: Four-Layer Test Strategy

Every QA run uses four complementary layers:
1. **Baseline Tests** — existing test suites (regression anchor, same every run)
2. **Generated Scenarios** — fresh every run, thinks like real users based on diff
3. **Property-Based Tests** — infer invariants from code changes, test with random/edge-case inputs
4. **Coverage Audit** — reviews if existing tests still match the codebase

<a id="monitor-integration--ci-status-watching"></a>
## Reference: Monitor Integration — CI Status Watching

For **staging** and **prod** modes, QA can register a Monitor watcher that fires when
CI/CD completes, so you don't need to poll `gh run list` or run `/qa staging` manually
after every push.

### How it works

```
[git push → CI starts]
        │
        ▼
[Monitor registered for this branch + environment]
        │   (zero tokens while CI runs — watching for completion)
        ▼
[GitHub fires workflow_run.completed OR deploy platform fires deploy.succeeded]
        │
        ▼
[/qa agent wakes in staging/prod mode]
        ├─► Resolve staging/prod URLs from CLAUDE.md
        ├─► Hit health endpoints
        ├─► Run smoke tests
        ├─► Run E2E against deployed environment
        └─► Report pass/fail — Discord notification on failure
```

### Setup: Register the CI completion Monitor for staging

Create `.claude/monitors/staging-qa.json`:
```json
{
  "name": "staging-qa-watcher",
  "description": "Run /qa staging automatically when staging deploy completes",
  "trigger": "webhook",
  "endpoint": "/webhooks/deploy-status",
  "filter": "$.environment == 'staging' AND $.status == 'SUCCESS'",
  "skill": "qa",
  "args": "staging"
}
```

Or watch GitHub Actions for the deploy workflow:
```json
{
  "name": "staging-ci-watcher",
  "trigger": "webhook",
  "endpoint": "/webhooks/github",
  "filter": "$.action == 'completed' AND $.workflow_run.name == 'Deploy to Staging' AND $.workflow_run.conclusion == 'success'",
  "skill": "qa",
  "args": "staging"
}
```

### Cost comparison

| Approach | Tokens spent waiting | What triggers QA |
|----------|---------------------|-----------------|
| Manual: run `/qa staging` after deploy | 0 (human waits) | Human remembers |
| Polling CI every 5 min | ~300 tokens/poll × N polls | Scheduled poll |
| Monitor: event-driven | 0 tokens while CI runs | Deploy success event |


<a id="mcp-automation-tiering"></a>
## Reference: MCP Automation Tiering

The QA suite uses three tiers of automation tooling. Always use the highest available tier.

| Tier | Tool | Role | When used |
|------|------|------|-----------|
| PRIMARY | `mcp__claude-in-chrome__*` | DOM-aware navigation, form input, console/network inspection | All web page navigation and flow driving in qa-visual and qa-e2e |
| SECONDARY | Playwright (`@playwright/test`) | Deterministic assertions, `page.on('response'/'console')`, axe-core injection, auth fixtures, `page.route()` mocks | All assertion logic, listener registration, a11y checks |
| TERTIARY | `mcp__computer-use__*` | Viewport screenshots (web), iOS simulator taps and screenshots | Screenshot capture ONLY on web; all interaction + screenshots on iOS |

**Graceful degradation order:**
1. **claude-in-chrome → Playwright-only → skip-with-warning** (web visual):
   - claude-in-chrome available: use for navigation; computer-use for screenshots.
   - claude-in-chrome unavailable (EC-3): fall back to computer-use for navigation + screenshots.
   - computer-use also unavailable (EC-2): write SKIPPED entry; continue with other surfaces.
2. **Playwright available → BLOCKED** (e2e):
   - Playwright missing (EC-4): write BLOCKED entry; other surfaces continue.
3. **macOS + Xcode → SKIPPED** (iOS):
   - Not macOS (EC-1): write SKIPPED; web surfaces continue.

<a id="claude-qa-configjson-walkthrough"></a>
## Reference: qa-config.json Walkthrough

Create `.claude/qa-config.json` in your project root to configure the QA suite.
All fields are optional — the suite runs with defaults when the file is absent.

### Full example

```json
{
  "viewports": [[1280, 800], [768, 1024], [375, 812]],
  "pages": ["/", "/login", "/dashboard"],
  "diffThreshold": 0.05,
  "networkMockPatterns": ["https://api.stripe.com/*", "https://api.stytch.com/*"],
  "iosSimulatorUDID": null,
  "iosAppBundle": "build/Release-iphonesimulator/Shop.app",
  "iosScreens": [
    {"name": "home", "taps": []},
    {"name": "interview-detail", "taps": [[187, 420]]},
    {"name": "settings", "taps": [[187, 420], [187, 650]]}
  ],
  "authMode": "env"
}
```

### Field reference

| Field | Default | Description |
|-------|---------|-------------|
| `viewports` | `[[1280,800],[768,1024],[375,812]]` | Screenshot viewport sizes `[width, height]` in logical pixels |
| `pages` | `["/"]` | URL paths to visit for visual and a11y checks |
| `diffThreshold` | `0.05` | Pixel-diff tolerance (0.0–1.0). Diffs below this are INFO, not FAIL |
| `networkMockPatterns` | `[]` | URL glob patterns to intercept and mock in `page.route()`. Use for external APIs (Stripe, Stytch) that are unavailable in CI |
| `iosSimulatorUDID` | `null` | UDID of a specific simulator to use. `null` = auto-resolve iPhone 16 / iOS 18 |
| `iosAppBundle` | `null` | Path to `.app` bundle. `null` = DerivedData heuristic |
| `iosScreens` | `[{"name":"home","taps":[]}]` | Ordered screen navigation steps. `taps` are `[x, y]` logical-point coordinates to tap before screenshotting |
| `authMode` | `"env"` | Auth credential source. `"env"` = read `QA_USERNAME`/`QA_PASSWORD` from environment |

### Adding a new page

To add `/pricing` to visual and a11y checks:
```json
"pages": ["/", "/login", "/dashboard", "/pricing"]
```

### Mocking Stripe in CI

```json
"networkMockPatterns": ["https://api.stripe.com/*"]
```

qa-e2e will intercept Stripe requests and return mock responses so the checkout flow
runs in offline/sandboxed CI without real API keys.

### Configuring iOS screens with tap navigation

```json
"iosScreens": [
  {"name": "home", "taps": []},
  {"name": "interview-start", "taps": [[195, 500]]},
  {"name": "interview-running", "taps": [[195, 720]]}
]
```

Each entry represents one screen screenshot. `taps` are the taps needed to reach that
screen FROM the previous screen. The first entry always starts from the app's launch state.


## Cost

Modeled at ~28-61 units per invocation (mode-dependent). From toolkit cost audit (2026-05-06), full-mode roster reconciled with Step F3 (2026-06).

**Commit mode** (most frequent, called from /pr): ~28 units
- 2 Haiku (backend-qa, frontend-qa for lint/type)
- 2 Sonnet (pbt-qa, code-review)
- 1 Sonnet (completion-verifier)

**Commit mode with Arth Decisions gates enforced (modeled, not measured)**: ~17 units
- 2 Haiku (backend-qa, frontend-qa) — unchanged; G1 only re-labels which worker runs per file
- code-review: Haiku instead of Sonnet when G3 answers `haiku` (modeled on half of commits → ~4u instead of 7u)
- pbt-qa: skipped when G2 answers `skip` for every changed function (modeled 40% → ~4.2u instead of 7u)
- completion-verifier: skipped when G4 answers `pass` or `gaps:<qid>` (modeled 40% → ~4.2u instead of 7u)
- Arth Decisions calls themselves: ~15 decision rows per commit run (2 per file for G1, 5 per function for G2, 3 for G3, 5 for G4) at $0.042 per million input tokens — negligible in unit terms
- (2 + 4 + 4.2 + 4.2) × 1.2 ≈ 17u. The firing rates are modeling assumptions from the PRD (US-15); the ~28u line above remains the measured baseline, and Phase 1 ships shadow-only, so the live figure is still ~28u until a gate is flipped and the pilot study measures it.

**G5 `spawn_lane` (modeled).** One ask per TEST worker this run spawns (never a reviewer, red-team or verifier spawn), eight questions in one call — two lane choices, two floor nouls, four router hints — ≈3k input tokens → ≈$0.00013 per worker at the descriptor price ($0.042 per 1M input tokens, output free), so ≈$0.0003 for a typical two-worker commit run. With `ARTH_ROUTER_URL` set an enforce ask adds one ≤2 s HTTP call and no model spend. Expected direction: DOWN on lint/type workers whose files are trivial (Haiku is already the table tier, so the win is effort, not tier), UP on a migration or contract worker. Off adds nothing (zero calls); shadow adds the asks and changes nothing else. The effort half only changes what runs where `install.sh --apply-model-policy --effort-variants` has generated the matching agent definitions; without them it is advisory and is left unlabelled. Not measured — the labelled rows (`ok_first_try | retried | escalated | failed`) are what will measure it.

**Full mode**: ~61 units (web surfaces; ~70 when the iOS surface also runs)
- 2 Haiku (backend-qa, frontend-qa for lint/type)
- 2 Sonnet (pbt-qa, code-review — core steps)
- 4 Sonnet (F3 roster: qa-visual, qa-e2e, qa-domain always, qa-challenger full-only)
- qa-ios (Sonnet) conditional: iOS surface detected AND macOS host
- 1 Sonnet (completion-verifier)
- e2e-gen is NOT part of full mode — it is opt-in only (`/qa e2e-gen`)

**Staging/Prod modes**: ~15 units (health checks + smoke tests; matches the picker menu).
**E2E-gen mode**: ~25 units (analyze + spawn exploratory e2e).
**Visual mode**: ~30 units (computer-use MCP).
**iOS mode**: ~35 units (computer-use MCP + visual analysis; matches the picker menu).

× 1.2 KB factor (CLAUDE.md, project-profile.md, qa-config.json).

**Optimizations** (see audit): commit mode default from /pr; skip completion-verifier on diffs <50 lines.

Tier weights: Haiku=1, Sonnet=7, Opus=50.
