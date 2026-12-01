---
name: implement
description: "Spin up an implementation team from a plan. Usage: /implement <feature-name> <--frontend-only> <--backend-only> <--no-redteam> <--redteam-once> <--redteam-once-strict> <--redteam-strict> <--phase> <--phases> <--all-phases> <--tasks> <--resume-from> <--workflow|--classic> <--decisions off|shadow|enforce>"
user-invocable: true
arguments: "<feature-name> <--frontend-only> <--backend-only> <--no-redteam> <--redteam-once> <--redteam-once-strict> <--redteam-strict> <--phase> <--phases> <--all-phases> <--tasks> <--resume-from> <--workflow|--classic> <--decisions off|shadow|enforce>"
verifier-hints: '{"input":[".claude/plans/{feature}.md"],"output":["changed-files"],"checks":["artifact-in-diff"]}'
priority: 50
trigger: "implement|build from plan|start building|execute plan|let.s code|ready to build|start coding"
---

# Implementation Team Skill

Automates the implementation team workflow into a single command.

## Argument Parsing

- `feature-name`: Required. Kebab-case name (used in team name `impl-{feature-name}`).
- `--frontend-only`: Override. Force frontend-only even if plan says both.
- `--backend-only`: Override. Force backend-only even if plan says both.
- `--no-redteam`: Skip red team entirely (Fast mode — build only).
- `--redteam-once`: Run red team once at end only (Guarded mode — balanced). **A2 auto-escalates** to BLOCK-on-HIGH when ≥2 HIGH findings or any HIGH in auth/payments/migrations zones (override with `--redteam-once-strict`).
- `--redteam-once-strict`: Same as `--redteam-once` but disables A2 auto-escalation — accepts the once-pass verdict as-is even on HIGHs.
- `--redteam-strict`: Block on any unresolved HIGH finding (stricter than default which only blocks on CRITICAL).
- `--phase N`: Execute only phase N of a multi-phase plan.
- `--phases N-M`: Execute a contiguous range of phases (e.g., `--phases 2-4`).
- `--all-phases`: Execute all remaining (pending/failed) phases sequentially.
- `--tasks "T3,T4"`: Filter implementation to specific task IDs. Parse the comma-separated list into `TASK_FILTER`. After task extraction (Step 2), keep only tasks whose ID (e.g., `T3`, `T4`, `V2b-T1`) appears in `TASK_FILTER`; discard all others. If `TASK_FILTER` contains an ID not found in the plan, log a warning: "⚠ Task {ID} not found in plan — skipping." If filtering leaves 0 tasks, exit with "No matching tasks found for filter: {TASK_FILTER}. Check task IDs in the plan."
- `--workflow` / `--classic`: Force the red-team execution path (decided in Step 5b.0). `--workflow` runs the red-team finding GENERATION as a dynamic Workflow (two isolated tasks returning structured findings via a schema); `--classic` runs today's SendMessage-based red-team spawns. **Classic is the default** when neither flag nor a project preference selects workflow — this is a deliberate deviation from workflow-guard's tier default of "on" for /implement, recorded until the workflow path is validated. In BOTH paths the challenge-defend cycle with the live builder team, the verdict gate, A2 escalation, and the 2-cycle cap are identical — only the source of findings changes.
- `--decisions off|shadow|enforce` (legacy `--jev`): per-invocation override of the Arth Decisions mode (ladder: flag → `ARTH_DECISIONS_MODE` env → project `.claude/qa-config.json` → `.claude/.arth-decisions.env` → global `~/.arthai/config.json`; see `skills/_lib/decisions-guard.md` §3). Resolved once in A1-J via `decisions.sh mode`. `off` is byte-identical to today. Unknown value → warn and treat as unset.
- `--resume-from N`: Resume at Step N. After completing Step 1 (plan loading), immediately skip to Step N. Steps 1b (mode selection) through N-1 are skipped — Steps 1b–3e use these defaults: `REDTEAM_MODE=once`, codebase scan skipped, registry empty. **Exception:** if an explicit red-team flag (`--no-redteam`, `--redteam-once`, `--redteam-once-strict`, `--redteam-strict`) was also passed, the explicit flag wins over resume's forced `REDTEAM_MODE=once`. Step 5 (Spawn Teammates) is the most common resume target — pass a note in the shared context: "This is a targeted re-run via --resume-from {N}. Focus only on the assigned tasks."

**Flag conflict:** `--frontend-only` and `--backend-only` together → error out with a clear message (`/implement: --frontend-only and --backend-only are mutually exclusive — pass at most one.`) and exit.

If no feature name is provided, Step 0 below handles resolution (picker or error).

## Non-Interactive Mode Detection

Before anything else, detect non-interactive mode:

- If env `CLAUDE_AUTOPILOT=1` OR `CI=true` → **non-interactive mode**.
- In non-interactive mode, the skill MUST NOT prompt. All args must come from the CLI.
- Required for non-interactive: `feature-name` (so the plan file can be located) and a red-team flag (`--no-redteam`, `--redteam-once`, or `--redteam-strict`).
- **In non-interactive mode the red-team flag is the FALLBACK mode, not an Arth Decisions bypass.** Step 1b's `implement_mode` gate still runs (unless `DECISIONS_MODE_RESOLVED` is `off`); in `enforce` its recommendation is taken automatically, the flag decides only when the gate returns `auto`, `shadow`, `fallback` or `off`. `--redteam-strict` is a floor: Arth Decisions may raise the mode, never lower it below an explicit strict. Step 5's `implement_delegation` gate runs the same way, and so does the per-worker `spawn_lane` gate (it never prompts: `POLICY` is its fallback). Without this, a headless run never asks Arth Decisions at all (observed in the 2026-09-19 study: zero `/implement` decisions across both arms).
- If any required arg is missing in non-interactive mode, print a clear error listing the missing args and exit non-zero. Do NOT invoke AskUserQuestion.
- **Phase args in non-interactive mode:** If the loaded plan is multi-phase (detected in Step 1a), one of `--phase N`, `--phases N-M`, or `--all-phases` is also required. This validation is deferred to Step 1a (after plan load) because phase detection requires reading the plan file first. The pre-flight check here only validates `feature-name` and red-team flag.

Example non-interactive error:
```
/implement: missing required args in non-interactive mode (CLAUDE_AUTOPILOT=1):
  - feature-name
  - red-team flag (pick one of --no-redteam / --redteam-once / --redteam-strict)
Exiting.
```

Example non-interactive error (multi-phase, deferred — fires in Step 1a):
```
/implement: multi-phase plan detected but no phase arg in non-interactive mode:
  - pick one of --phase N / --phases N-M / --all-phases
  Plan has 3 phases. Exiting.
```

At the start of skill execution (after argument parsing), write a breadcrumb:
```bash
echo "implement" > .claude/verification-pending
```

## Execution Steps

**Calibration hint (non-blocking).** Before the first step, run this
deterministic file check. It only prints a hint: it never stops the skill,
never prompts, and prints nothing once the project is calibrated.

```bash
_CAL_ROOT="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel 2>/dev/null || pwd)}"
[ -f "$_CAL_ROOT/.claude/project-profile.md" ] || echo "Tip: run /calibrate first so this skill knows your project's conventions."
```

<!-- INTERACTIVE_RESOLUTION_BOUNDARY_START -->
### 0. Interactive Resolution (plan picker)

If **non-interactive mode** is active, skip this entire step.

Otherwise, if `feature-name` was **not** passed inline, this step resolves it via a plan picker.

**Every question in this step MUST include a "Cancel / exit" option.** If the user selects Cancel, the skill aborts cleanly:
- Print: `Implementation cancelled. Re-run /implement anytime.`
- Do NOT create a team.
- Exit the skill.

#### Q1 — Which plan? (skip if `feature-name` was passed inline)

Enumerate existing plans:
```bash
ls .claude/plans/*.md 2>/dev/null
```

**Hard-error case:** If the list is empty (no plans exist yet), do NOT open a picker. Print and exit:
```
/implement: no plans found in .claude/plans/. Run `/planning <feature-name>` to draft the PRD, then `/implementation-plan <feature-name>` to generate the plan.
```

Otherwise, use AskUserQuestion to pick:
- Question: "Which plan do you want to implement?"
- Options: one per plan file found.
  - **Label preference:** display the `feature` field from the plan's YAML frontmatter.
  - **Fallback:** if a plan file has no `feature:` field (legacy or hand-authored), use the filename stem (e.g., `my-plan` from `my-plan.md`). Never drop a plan from the picker silently.
  - **Description:** each plan option's description is `{layers} · {task_count} tasks · {phase_count or 'single-phase'}` (from the plan's frontmatter `layers` and its `## Task Breakdown` section), so the user can tell plans apart before picking.
  - **Truncation:** if there are more than 3 plans, show the 3 most recently modified and include an **"Other plan (type name)"** free-text affordance for the rest.
- Always include: **"Cancel / exit"** — abort cleanly.

Store the user's choice as `feature-name`.

Note: The **red-team mode** question is not asked here — it stays at Step 1b (below) so it can use auto-detection based on the loaded plan's task count and risk flags.
<!-- INTERACTIVE_RESOLUTION_BOUNDARY_END -->

### 1. Load the Plan

**First**, check for a plan file at `.claude/plans/{feature-name}.md` (written by `/planning`).

If the plan file exists:
- Read it with the Read tool.
- Parse the YAML frontmatter to extract the `layers` array (`frontend`, `backend`, or both).
- Parse the `spec` field from frontmatter (e.g., `spec: specs/feature-name.md`).
- Use `layers` to determine which agents to spawn (see Agent Selection below).
- Use the full file content as `PLAN`.

**Also check for a spec file** at `.claude/specs/{feature-name}.md` (written by `/planning` Phase 0):
- If it exists, read it and store as `FEATURE_SPEC`.
- Extract `USER_STORIES` (the ## User Stories section) and `EDGE_CASES` (the ## Edge Cases section).
- These are passed to implementation agents and QA for better coverage.

If the plan file does NOT exist:
- Check conversation history for a recent `/planning` output. If found, use it as `PLAN` and infer layers from task breakdown.
- If neither exists, ask the user with AskUserQuestion:
  - Question: "Paste or describe the implementation plan — include: (1) what to build, (2) API contract (if any), (3) task breakdown (frontend vs backend tasks), (4) acceptance criteria."
  - Options: user provides via "Other" free-text. Also include **"Cancel / exit"** — abort cleanly (print `Implementation cancelled. Re-run /implement anytime.` and exit).
  - Then infer layers from the user's response.

Store as `PLAN`.

### 1a. Phase Detection + State Loading

After loading the plan, detect multi-phase structure:

1. **Scan** the `## Task Breakdown` section of `PLAN` for `### Phase N:` headers (level-3 headings matching the pattern `### Phase \d+:`). Only scan between the `## Task Breakdown` heading and the next `##` heading (or EOF). Do NOT match phase references in other sections (Problem, Technical Approach, Debate Record, etc.).

2. **If 0 or 1 phase headers found:**
   - Set `IS_MULTI_PHASE = false`
   - Skip the rest of Step 1a and Step 1c entirely
   - Proceed to Step 1b unchanged — existing single-phase behavior preserved

3. **If 2+ phase headers found:**
   - Set `IS_MULTI_PHASE = true`
   - Extract `PHASE_COUNT` and `PHASE_LIST`: array of `{number, title, backend_tasks[], frontend_tasks[]}` per phase
   - Each phase's tasks are the content under its `### Phase N: Title` header until the next `### Phase` header or section end

#### 1a.state: Load State File

If `IS_MULTI_PHASE = true`:

**Check for** `.claude/plans/{feature-name}.state.json`:

**If the file exists and is valid JSON:**
- Load phase statuses into `PHASE_STATE`
- **Plan hash check:** Compute SHA-256 of the current plan file content. Compare to `plan_hash` in state file. If they differ:
  - Use AskUserQuestion:
    - Question: "Plan file has changed since last run. Phase statuses may not reflect current plan."
    - Options:
      - "Reset all phases to pending" — overwrites state with fresh pending entries
      - "Continue from current state" — trust existing phase statuses
      - "Cancel / exit" — abort cleanly
  - If Cancel: print `Implementation cancelled. Re-run /implement anytime.` and exit
- **In-progress recovery:** Check for any phase with status `in_progress` (indicates interrupted previous run):
  - Use AskUserQuestion:
    - Question: "Phase {N} ({title}) was interrupted (status: in_progress). How should I handle it?"
    - Options:
      - "Re-run this phase from scratch" — reset to pending
      - "Mark as failed and continue" — set status to failed
      - "Cancel / exit" — abort cleanly
  - If Cancel: print `Implementation cancelled. Re-run /implement anytime.` and exit
- **Display phase status table:**
  ```
  Phase Status for {feature-name}:
    Phase 1: {title}  [{status}]  {timestamp or "—"}
    Phase 2: {title}  [{status}]  {timestamp or "—"}
    ...
  ```
- **All-complete check:** If ALL phases have status `complete`:
  - Use AskUserQuestion:
    - Question: "All {N} phases are complete. What would you like to do?"
    - Options:
      - "Re-run a specific phase" — proceed to Step 1c with re-run context
      - "Exit — nothing to do" — print summary and exit
      - "Cancel / exit" — abort cleanly
  - If "Exit" or Cancel: print completion summary and exit

**If the file does not exist:**
- Initialize `PHASE_STATE` with all phases as `pending`
- State file will be created on first phase completion

**If the file exists but is malformed JSON:**
- Use AskUserQuestion:
  - Question: "State file for {feature-name} is corrupted. Treat all phases as pending?"
  - Options:
    - "Yes — reset all phases to pending" — overwrite with fresh state
    - "Cancel / exit" — abort cleanly
  - If Cancel: print `Implementation cancelled. Re-run /implement anytime.` and exit

#### 1a.ci: Non-Interactive Phase Validation (deferred check)

If **non-interactive mode** AND `IS_MULTI_PHASE = true`:
- Require one of: `--phase N`, `--phases N-M`, `--all-phases`
- If none provided: print error (see Non-Interactive Mode Detection section) and exit
- Validate args:
  - `--phase N`: N must be in range [1, PHASE_COUNT]
  - `--phases N-M`: N and M must be in range [1, PHASE_COUNT], N <= M
  - `--all-phases`: no additional validation needed
- Set `SELECTED_PHASES` from the CLI arg and skip Step 1c

### 1b. Mode Selection (Red Team Trade-Off)

**If a red team flag was passed on the CLI** (`--no-redteam`, `--redteam-once`, or `--redteam-strict`) **in an interactive session**, skip this prompt and use the corresponding mode directly. In non-interactive mode (`CLAUDE_AUTOPILOT=1` / `CI=true`) the flag is only the fallback: run the Arth Decisions block below first.

**Arth Decisions mode selector (`implement_mode`, Phase 2).** If `DECISIONS_MODE_RESOLVED` is `off`, skip this block entirely — today's behaviour (the prompt below renders exactly as written, no Arth Decisions command runs, no scratch file is written). `DECISIONS_MODE_RESOLVED` is A1-J's value; its one-liner depends only on the parsed `--decisions` flag, so run A1-J first when it has not run yet (A1-J itself is unchanged). In an interactive session the explicit-flag bypass above runs BEFORE this block: a red-team flag means zero Arth Decisions calls and no prompt (EC-3). In non-interactive mode the block runs even with a flag (the flag is the fallback, see Non-Interactive Mode Detection). Otherwise write the plan, the spec and the touched-file list, then ask ONE command (contract `skills/_lib/decisions-guard.md` §11; question file `$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions/implement/mode.json`, which lists the shared rubric `skills/_lib/decisions/shared/risk-rubric.json` — four Scores + nouls `requires_migration`, `touches_auth_or_payment`):

```bash
DECISIONS_TMP=${DECISIONS_TMP:-$(mktemp -d)}
IMPL_FILES_JSON=$(cat "$DECISIONS_TMP/files.json")
DECISIONS_OUT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" implement_mode --mode "$DECISIONS_MODE_RESOLVED" --skill implement --step 1b --plan "$DECISIONS_TMP/plan.md" $IMPL_SPEC_ARG --files "$IMPL_FILES_JSON" --area-has-tests "$IMPL_AREA_HAS_TESTS" $IMPL_MIGRATION_FLAG $IMPL_AUTH_FLAG)
IMPL_DECISIONS_DECISION=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^decision=//p')
IMPL_DECISIONS_IDS=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^ids=//p')
```

Inputs — written with the Write tool before the call, from what Step 1 already holds:
- `plan.md` — `PLAN` verbatim: every phase of a multi-phase plan (EC-2 — the gate scores the whole plan, not only `SELECTED_PHASES`).
- `spec.md` — `FEATURE_SPEC` verbatim when Step 1 found one; then `IMPL_SPEC_ARG` is the literal `--spec $DECISIONS_TMP/spec.md`. No spec → do not write the file and leave `IMPL_SPEC_ARG` empty (the call omits `--spec`).
- `files.json` — every distinct file the plan references, aggregated across all phases: `[{"path": "...", "kind": "..."}]` with `kind` ∈ `source|test|migration|config|docs|other`, derived from the path (`tests/`, `test_`, `.test.`/`.spec.` → `test`; `migrations/`, `alembic/` → `migration`; `.md` → `docs`; `.yml`/`.yaml`/`.json`/`.toml`/`.env*` → `config`; else `source`).
- `IMPL_AREA_HAS_TESTS` — `true` when a test file already exists in (or beside) the directory of at least one touched `source` file, else `false`. `IMPL_MIGRATION_FLAG` — the literal `--migration-present` when any entry has kind `migration`, else empty. `IMPL_AUTH_FLAG` — the literal `--auth-paths-present` when any path matches `auth|payment|billing|webhook|stripe`, else empty (the same signals the `RISK_FLAGS` check below reads).

Then branch on `IMPL_DECISIONS_DECISION`:
- `guarded <sum>` · `strict <sum>` (enforce only; `<sum>` is the 0–12 sum of the four rubric levels, printed only when every dimension cleared its confidence floor) → present the prompt below with the SAME five options in the SAME order. The only two differences from today: the `[recommended]` marker moves from Auto to the named option (Guarded or Strict), and that option's label gains the suffix ` · Arth Decisions: <token> <sum>/12` — e.g. `Guarded [+1 red team cycle] [recommended] · Arth Decisions: guarded 3/12`. Picking that option, pressing Enter, or picking Auto all resolve to the Arth Decisions recommendation (the Auto-detection table below is not consulted for this run); any other pick is honoured as written. In non-interactive mode (`CLAUDE_AUTOPILOT=1`/`CI=true`, detected above) the recommended option auto-fires with no AskUserQuestion; `--redteam-strict` on the CLI is a floor, so a `guarded` recommendation under that flag still resolves to strict.
- `auto` · `shadow` · `fallback` · `off` → the prompt renders exactly as today (Auto `[recommended]`, no suffix) and Auto uses today's table; in non-interactive mode the CLI red-team flag decides. `shadow` logs the row with `old_decision` = the table's own pick, computed in code by decisions-state.py from the same inputs; nothing printed changes.
- Keep `IMPL_DECISIONS_IDS` for the outcome call after Step 5b's first verdict (`{}` → no outcome call).

**Otherwise**, present the following prompt via AskUserQuestion. Use the same relative-cost framing as `/planning` Step 0 Q3 (no raw multipliers in user-facing copy):

- Question: "Implementation mode?"
- Options (Auto first — that's the recommended default):
  - **Auto [recommended]** — Decides based on plan size and risk keywords. Cheapest correct mode for the work. Picks Fast for tiny plans, Guarded for medium, Strict only when auth/payments/migrations involved.
  - **Guarded [+1 red team cycle]** — Red team once at end. Balanced.
  - **Fast [baseline, no red team]** — Build only. Fastest.
  - **Strict [+1 red team cycle per major step]** — Most thorough. Use for risky scope.
  - **Cancel / exit** — abort cleanly, no side effects.

If Cancel is selected: print `Implementation cancelled. Re-run /implement anytime.`, do NOT create a team, and exit the skill.

**Auto-detection logic** (used when user picks `auto` or presses Enter):

1. Count `TASK_COUNT` = total tasks extracted from `PLAN`.
2. Count `FILE_COUNT` = total distinct files referenced in the plan.
3. Check `RISK_FLAGS` = plan mentions auth, payments, data migration, security, or PII.

| Condition | Auto Mode |
|-----------|-----------|
| `TASK_COUNT < 3` AND `FILE_COUNT < 5` | Fast |
| `TASK_COUNT < 3` AND `FILE_COUNT >= 5` | Guarded |
| `TASK_COUNT` between 3 and 9 (inclusive) AND no `RISK_FLAGS` | Guarded |
| `TASK_COUNT >= 10` OR `RISK_FLAGS` present | Strict |

**Map selection to internal flags:**

| Selection | Internal flag | `BLOCK_ON_HIGH` | Red team behavior |
|-----------|--------------|-----------------|-------------------|
| Fast / `--no-redteam` | `REDTEAM_MODE=none` | `false` | Skip Step 5b entirely |
| Guarded / `--redteam-once` | `REDTEAM_MODE=once` | `false` | Run Step 5b once after all steps complete |
| Strict (explicit pick) | `REDTEAM_MODE=strict` | `false` | Run Step 5b after each major step group |
| `--redteam-strict` | `REDTEAM_MODE=strict` | `true` | Strict + block on any unresolved HIGH |

Store as `REDTEAM_MODE` and `BLOCK_ON_HIGH`.

**Set `SKIP_VERIFY`** now that `REDTEAM_MODE` and the task count are known: `SKIP_VERIFY=true` when `REDTEAM_MODE=none` AND task count < 3; else `SKIP_VERIFY=false`. Consumed by Step 6d (Completion Verification).

#### A1-J Arth Decisions mode — resolve once, before the mode line

Resolve the Arth Decisions mode after the mode/arguments above are parsed and before the A1 mode line prints (ladder + semantics: `skills/_lib/decisions-guard.md` §3). `DECISIONS_FLAG` is the value of `--decisions` (empty when absent):

```bash
DECISIONS_MODE_RESOLVED=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions.sh" mode --decisions "${DECISIONS_FLAG:-}" 2>/dev/null || echo off)
```

This is the only Arth Decisions call in Phase 0 (a missing wrapper resolves to `off`); the gates arrive in later phases and must read `DECISIONS_MODE_RESOLVED` rather than re-resolving. The A1 mode line prints `· Arth Decisions: {DECISIONS_MODE_RESOLVED}` on every variant, and the routing trace's `Why:` line carries `Arth Decisions: {DECISIONS_MODE_RESOLVED}` whenever it is not `off`.

#### A1 Mode line — print after mode selection

**Increment usage counter and decide rendering tier:**
```bash
COUNT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/usage-counter.sh" increment implement)
TIER=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/usage-counter.sh" should-show-ladder implement)
# TIER ∈ {flashy, dim} — escalation/explicit-flag handled by case logic below
```

**Format the mode line** per `skills/_lib/mode-line.md` spec (v4 ladder).

**Case 1 — User passed `--no-redteam` / `--redteam-once` / `--redteam-strict`:**
```
⚙️ /implement {REDTEAM_MODE} · --{flag} from your input · Arth Decisions: {DECISIONS_MODE_RESOLVED}
```
Single line — explicit choice.

**Case 2 — Auto-detection fired AND `TIER=flashy`** (first 3 uses or after 30 days):
Render the boxed ladder:
```
╭─ ⚙️ /implement · {REDTEAM_MODE} mode picked ─────────────────────
│  Why picked: {TASK_COUNT}-task plan, {risk_summary} · Arth Decisions: {DECISIONS_MODE_RESOLVED}
│
│  Modes:  {ladder showing none / once / strict, → on picked}
│
│  Switch:  Ctrl-C, ↑, append flag, Enter
╰──────────────────────────────────────────────────────────────────
```
Where `{ladder}` shows all three modes:
```
  → once    1 redteam after build, advisory       ~1×   (picked)
    none    skip redteam entirely (--no-redteam)  fastest
    strict  redteam every step, block on HIGH     ~3×
```
(Picked mode first, remaining ordered by typical recommendation gradient.)

**Case 3 — Auto-detection fired AND `TIER=dim`** (steady-state):
```
⚙️ /implement {REDTEAM_MODE} · {TASK_COUNT} tasks · Arth Decisions: {DECISIONS_MODE_RESOLVED} · [?] modes
```

**Case 4 — User picked explicitly via Q3 (non-Auto):**
Same as Case 1 — single line, no ladder.

### Agent Selection

Determine which agents to spawn using this priority:

1. **CLI flags override everything**: `--frontend-only` or `--backend-only` wins.
2. **Plan file `layers` field**: If no flags, use `layers` from `.claude/plans/{feature-name}.md`.
3. **Inferred from tasks**: If no plan file, scan the plan text for frontend or backend file paths and task headers.
4. **Default**: Spawn both frontend and backend if ambiguous.

| layers | Agents spawned |
|--------|---------------|
| `[frontend]` | frontend + qa |
| `[backend]` | backend + qa |
| `[frontend, backend]` | frontend + backend + qa |

### 1c. Phase Selection (multi-phase only)

**Skip this step if** `IS_MULTI_PHASE` is false OR `SELECTED_PHASES` was already set by CLI args (Step 1a.ci).

Determine pending phases: filter `PHASE_LIST` where `PHASE_STATE[phase].status` is `pending` or `failed`.

If no pending/failed phases remain, this was handled in Step 1a.state (all-complete check).

Use AskUserQuestion (range entry is folded into this question — there is no separate range sub-prompt):
- Question: "This plan has {PHASE_COUNT} phases ({N} pending, {M} complete, {K} failed). How would you like to proceed?"
- Options:
  - "One phase at a time (pause between phases)" — sets `PHASE_MODE=sequential`
  - "Implement phases {first_pending}-{last_pending}" — sets `PHASE_MODE=range` with the pre-filled pending range
  - "Other (type a custom range, e.g., 2-4)" — free text; sets `PHASE_MODE=range` with the typed range
  - "Implement all remaining phases" — sets `PHASE_MODE=all`
  - "Cancel / exit" — abort cleanly

If Cancel: print `Implementation cancelled. Re-run /implement anytime.` and exit.

**If `PHASE_MODE=sequential`:**
- Set `SELECTED_PHASES = [next_pending_or_failed_phase]`
- Set `PAUSE_BETWEEN = true`

**If `PHASE_MODE=range`:**
- If the pre-filled "{first_pending}-{last_pending}" option was picked: use that range directly, no parsing needed.
- If the free-text "Other" path was used:
  - Parse the range: extract start and end numbers from `N-M` format
  - Validate: both bounds in [1, PHASE_COUNT], start <= end
  - If invalid: show error message with valid range, re-prompt the free-text entry (max 2 retries, then abort)
- Set `SELECTED_PHASES = [start..end]`
- Set `PAUSE_BETWEEN = false`

**If `PHASE_MODE=all`:**
- Set `SELECTED_PHASES = all pending/failed phases (in order)`
- Set `PAUSE_BETWEEN = false`

**Filter completed phases:** Remove any phase from `SELECTED_PHASES` where `PHASE_STATE[phase].status == "complete"`. Log a notice for each skipped phase: `Skipping Phase {N} ({title}) — already complete.` (To re-run a completed phase, use the "Re-run a specific phase" option from the all-complete prompt in Step 1a.)

**Show execution preview before starting:**
```
Will implement: Phase {list of SELECTED_PHASES}
Skipped (already complete): Phase {list} (or "none")

Phase {N}: {title}
  Tasks: {count} ({backend_count} backend, {frontend_count} frontend)
Phase {N+1}: {title}
  Tasks: {count} ...
```

<!-- MULTI_PHASE_BOUNDARY_START -->
### Setup-Once Block (run before phase loop)

**If `IS_MULTI_PHASE = true`:** Run Steps 3b, 3c (wiki), 3d (KB), and 3f ONCE here, before entering the phase loop. Store results as session-level variables:
- `CODEBASE_PATTERNS` (from 3b)
- `WIKI_CONTEXT` (from 3c)
- `KNOWLEDGE_CONTEXT` (from 3d)
- `AGENT_SUBSTITUTIONS`, `AGENT_AUGMENTS`, `SKILL_EXTENSIONS` (from 3f)

These are shared across all phases — do NOT re-run them per phase.

**If `IS_MULTI_PHASE = false`:** Skip this block entirely — jump straight to Step 2 below. Steps 3b, 3c, 3d, 3f will run in their normal positions within the single execution of Steps 2-7. Nothing about single-phase behavior changes.

### Phase Execution Loop

**If `IS_MULTI_PHASE = false`:** Skip this loop wrapper entirely and proceed directly to Step 2. Execute Steps 2 through 7 exactly once, in their original order, with no phase scoping. All original single-phase behavior is preserved unchanged — the phase loop does not exist for single-phase plans.

**If `IS_MULTI_PHASE = true`:** For each phase number in `SELECTED_PHASES`, in order:

**Before each phase iteration:**
1. Set `CURRENT_PHASE` = current phase from `PHASE_LIST`
2. Update state: `PHASE_STATE[CURRENT_PHASE].status = "in_progress"`, `started_at = ISO timestamp`
3. Write `PHASE_STATE` to `.claude/plans/{feature-name}.state.json`
4. Print: `--- Starting Phase {N}: {title} ---`

**Execute scoped Steps 2-7 for this phase** (see below — each step scopes to `CURRENT_PHASE`).

**After each phase iteration:**
1. If agents completed successfully:
   - Update state: `PHASE_STATE[CURRENT_PHASE].status = "complete"`, `completed_at = ISO timestamp`
   - Write state to `.state.json`
2. If agents reported failure or red team issued BLOCK:
   - Update state: `PHASE_STATE[CURRENT_PHASE].status = "failed"`, `completed_at = ISO timestamp`
   - Write state to `.state.json`
   - **Halt behavior:**
     - If `PHASE_MODE=all` or `PHASE_MODE=range`: Use AskUserQuestion:
       - Question: "Phase {N} ({title}) failed. What should I do?"
       - Options:
         - "Retry this phase" — re-run the phase iteration
         - "Skip to next phase" — mark as failed, continue
         - "Stop here" — exit loop, proceed to Step 8
         - "Cancel / exit" — abort cleanly
     - If `PHASE_MODE=sequential`: failure is shown in the between-phase prompt below

**Between-phase pause (if `PAUSE_BETWEEN = true` AND more phases remain):**
- Compute remaining: `REMAINING_PHASES` = phases in `SELECTED_PHASES` not yet executed
- **Show remaining phases summary** (satisfies AC2 — downstream awareness):
  ```
  Remaining phases:
    Phase {next}: {title} — {task_count} tasks
    Phase {next+1}: {title} — {task_count} tasks
    ...
  ```
- Use AskUserQuestion:
  - Question: "Phase {N} ({title}) complete. {count} phases remain (shown above). Proceed to Phase {next} ({next_title})?"
  - Options (embed Phase {next}'s task summary in the option descriptions so most users can decide without a detail round-trip):
    - "Yes — proceed to Phase {next}" — description: "{task_count} tasks ({backend_count} backend / {frontend_count} frontend): {short task titles, truncated}". Add next pending phase to `SELECTED_PHASES` and continue loop
    - "Show Phase {next} details" — fallback for when the summary isn't enough: display full task list for next phase, then re-prompt this question
    - "Stop here — re-run /implement later" — exit loop, proceed to Step 8
    - "Cancel / exit" — abort cleanly
- If "Show details": print the next phase's task breakdown (backend tasks, frontend tasks, acceptance criteria for that phase), then re-prompt

**End of phase loop** → proceed to Step 8.

---

**Below: Steps 2-7 execute per phase when `IS_MULTI_PHASE = true`, or once when `IS_MULTI_PHASE = false`.**

<!-- MULTI_PHASE_BOUNDARY_END -->

### 2. Parse Tasks from Plan

**If `IS_MULTI_PHASE = true`:** Extract tasks scoped to `CURRENT_PHASE` only (the content under the current `### Phase N:` header). Use `PHASE_` prefixed variables:
- **PHASE_API_CONTRACT**: Endpoints introduced in THIS phase
- **PHASE_BACKEND_TASKS**: Backend tasks for THIS phase
- **PHASE_FRONTEND_TASKS**: Frontend tasks for THIS phase
- **PHASE_ACCEPTANCE_CRITERIA**: Criteria testable after THIS phase

Also extract from the full `PLAN`:
- **DOWNSTREAM_PHASES**: Summary of phases after `CURRENT_PHASE` (titles + task counts). Gives agents awareness of what comes next without executing it.
- **COMPLETED_PHASES**: Summary of previously completed phases (titles + what was done). Gives agents context of what exists.

**If `IS_MULTI_PHASE = false`:** Extract from `PLAN` as before:
- **API_CONTRACT**: Endpoint signatures, request/response shapes (if any)
- **BACKEND_TASKS**: List of backend tasks (routes, services, models, migrations)
- **FRONTEND_TASKS**: List of frontend tasks (components, pages, API integration)
- **ACCEPTANCE_CRITERIA**: What "done" looks like

If tasks aren't clearly split, infer from the plan based on file ownership rules defined in your project structure.

**Task filtering (`--tasks` flag):** If `--tasks` was passed, filter BACKEND_TASKS and FRONTEND_TASKS now, per the `--tasks` definition in Argument Parsing.

**Resume step (`--resume-from` flag):** If `--resume-from N` was passed, set `RESUME_STEP=N` and apply the resume behavior defined in Argument Parsing (skip to Step N with the documented defaults).

### 3. Create Team + Tasks

**If `IS_MULTI_PHASE = true`:** Create team: `impl-{feature-name}-phase-{N}` (where N is `CURRENT_PHASE.number`). Use `PHASE_BACKEND_TASKS` and `PHASE_FRONTEND_TASKS`.

**If `IS_MULTI_PHASE = false`:** Create team: `impl-{feature-name}`.

Create one TaskCreate per task extracted from the plan (or current phase). Tag each with its owner:
- Backend tasks → owner: `backend`
- Frontend tasks → owner: `frontend`
- QA tasks → owner: `qa`

If tasks have dependencies (e.g., frontend needs backend endpoint first), set `addBlockedBy` accordingly.

### 3b. Scan existing patterns with explore-light (cost: 1x Haiku)

Before agents start writing code, understand what patterns already exist:

```
subagent_type: "explore-light"
prompt: "Scan the codebase to find existing patterns for:
1. How routes/endpoints are structured (naming, middleware, validation)
2. How services/business logic is organized (file structure, naming)
3. How tests are written (fixture approach, assertion style, file naming)
4. How similar features were implemented (find the closest existing feature to {feature-name})

Focus on: {BACKEND_DIR} and {FRONTEND_DIR}
Return: concrete examples with file paths and code snippets."
```

Include the results in the shared context block below so agents match existing
patterns instead of inventing new ones. This is 60x cheaper than having each
Sonnet agent independently explore the codebase.

### 3c. Wiki Discovery (context-loading.md Tier 1→2)

Check for topic wikis relevant to this feature:

```bash
ls -d .claude/wikis/*/wiki/index.md 2>/dev/null
```

If wikis exist, grep each index for keywords from `PLAN` and `feature-name`.
Read matching pages (max 5 total). Store as `WIKI_CONTEXT`.
If any wiki has > 20 pages, use explore-light (haiku) to search instead.

Include `WIKI_CONTEXT` in the shared context block alongside `CODEBASE_PATTERNS`.
This gives implementation agents domain knowledge (API constraints, vendor
behavior, regulatory requirements) without them needing to research from scratch.

### 3d. Consult Knowledge Base (before agents start)

**Compiled Memory Context (arth-memory Tier 0.5 — if configured):** the first
rung of the 3-rung ladder (full contract: `skills/_lib/arth-memory-tier05.md`).
Attempted ONLY when both bash gates below pass — each line is a single
trivial command (a compound block trips the Bash guard — keep each command
trivial, same discipline as the org memory KB block further down):
```bash
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-memory.sh" status                            # must print "configured" — anything else → skip to Knowledge Graph Query (fallback) below
grep -m1 '^ARTH_MEMORY_HEALTH=' .claude/.arth-memory.env 2>/dev/null   # must be ARTH_MEMORY_HEALTH=ok — anything else (or missing file) → skip to Knowledge Graph Query (fallback) below
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-memory.sh" scope-key                          # → owner/repo; becomes the compile_context scope_key arg
```
If both gates pass, call `mcp__arth-memory__compile_context` with:
- `scope_key` — the `scope-key` output above
- `task` — the same 3-5 keywords from feature-name and plan that the kg-query
  call below uses (extract once, reuse for both — do not derive a second
  keyword set)
- `budget: 2000`

If the tool is unavailable, errors, or returns empty: inject nothing and fall
through to the Knowledge Graph Query (fallback) below, unchanged (the org
memory KB read stays active too).

On success: prepend the result under `## Compiled Memory Context
(arth-memory)`, `[mem:…]` citation tokens preserved verbatim, start
`KNOWLEDGE_CONTEXT` with it, AND skip the "3d-org Consult the Org Memory KB"
block below (D3′ — same org memory; the compiled, cited form supersedes the
raw file-read).

**Knowledge Graph Query (fallback rung — fires when arth-memory is absent,
unhealthy, or returned nothing above)** — it returns ranked, relevant context
in milliseconds:

```bash
KG_SCRIPT="${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/kg-query.sh"   # plugin install: Claude Code substitutes the root at load
[ -f "$KG_SCRIPT" ] || KG_SCRIPT=".claude/skills/knowledge-graph/kg-query.sh"   # symlink install
kg_result=$("$KG_SCRIPT" "<3-5 keywords from feature-name and plan>" --top 10 --threshold 0.3 2>/dev/null)
kg_exit=$?
```

If kg-query.sh returns useful context (exit 0, non-empty), start with that as
`KNOWLEDGE_CONTEXT` — it gives you the most relevant hits fast.

Then check the raw KB files for anything the graph may have missed:

```
1. .claude/knowledge/shared/conventions.md — coding rules and project gotchas
2. .claude/knowledge/shared/patterns.md — architecture patterns to follow
3. .claude/qa-knowledge/ — past incidents in the same area
```

Use judgment on depth: if KG already surfaced the relevant conventions, skim the
raw files for additions rather than reading end-to-end. If KG returned nothing
(or doesn't exist), read the raw files fully.

Include combined findings in the shared context block as `KNOWLEDGE_CONTEXT`.
The goal is best available context — KG accelerates, it doesn't replace.

**Write-back protocol:** When implementation surfaces a new convention, pattern,
or domain rule, persist it via `kg-write.sh`:

```bash
KG_WRITE="${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/kg-write.sh"   # plugin install: Claude Code substitutes the root at load
[ -f "$KG_WRITE" ] || KG_WRITE=".claude/skills/knowledge-graph/kg-write.sh"   # symlink install
[ -x "$KG_WRITE" ] && "$KG_WRITE" convention "{summary}" "implement"
```

This dual-writes both the KB markdown file and the KG node so future skills
benefit from the learning without re-discovery.

### 3d-org. Consult the Org Memory KB (arth-memory — if downloaded)

SKIPPED when the Compiled Memory Context block above already succeeded (D3′ —
same org memory, already compiled + cited). Runs only on its absence/failure.

If `memory-setup` has run, the org's **Decisions, Constraints, and Facts** (every repo,
distilled) are on disk as files. Read the CURRENT repo's slice and fold it into
`KNOWLEDGE_CONTEXT` so EVERY teammate you spawn inherits the org's rules in its prompt —
this is the reliable path (the global CLAUDE.md pointer alone is skipped mid-implement).
Graceful absence: if the KB isn't present this step is a no-op with zero impact.

**Step 1 — locate the KB (simple, analyzable commands only — a single complex bash block
trips the Bash permission guard, so keep each command trivial):**

```bash
[ "${ARTH_MEMORY:-}" = off ] && echo "memory off — skip org KB"   # honor the off switch
ls -d "$HOME"/.arthai/memory/*/arth-memory-okf 2>/dev/null    # the downloaded org KB root(s); skip if off
git remote get-url origin                                      # → owner/repo for the repos/ path
```

The repo's KB slice is `<kb-root>/repos/<owner>/<repo>/` (e.g.
`~/.arthai/memory/<org>/arth-memory-okf/repos/<owner>/<repo>`). If that folder
doesn't exist (this repo isn't seeded), use `<kb-root>/org/` instead. If no KB root exists,
skip this whole step.

**Step 2 — read it with the Read + Grep tools (NOT a bash heredoc):**
- **Read** `<repo-kb>/architecture.md` — the agent-friendly synthesis (components, stack,
  integrations, relationships). Read this first.
- **Grep** `<repo-kb>/constraints` and `<repo-kb>/decisions` for 3–5 keywords from the
  feature-name + plan (`-l` to list, then **Read** the top matches). These are the HARD/SOFT
  house rules and the "why" behind them.

Append the architecture + matched constraints/decisions to `KNOWLEDGE_CONTEXT` (above the
project-local KB findings — org Decisions/Constraints are authoritative house rules). When a
constraint conflicts with what the plan or an agent would do by default, the **constraint wins**;
call it out in the shared context so teammates follow it, not their default. If the live MCP
bridge is also registered (optional), `compile_context`/`constraint_check` give always-fresh,
scoped results — but the files above are sufficient and always available.

### 3e. Escalation Protocol for Implementation Agents

Add this to every implementation agent's prompt:

```
## When You Get Stuck (MANDATORY PROTOCOL)

If a command fails or a fix doesn't work:
1. DO NOT retry the same approach more than twice
2. After 2 failures with same error: STOP and consult knowledge base
   - .claude/knowledge/shared/conventions.md
   - .claude/qa-knowledge/ (search for error keywords)
   - git log --all --grep="<error keyword>" --oneline -10
3. After 3 failures: escalate with a STUCK REPORT:
   - Error: [exact message]
   - Attempts: [what you tried, why each failed]
   - Evidence: [logs, state, KB results]
   - What you need: [access/data/decision]
   - Recommendation: [your best option]
4. Send the stuck report to team-lead via SendMessage
5. If a troubleshooter agent is available, team-lead may spawn one to help
```

### 3f. Composition Loading (Registry Lookup)

If `.claude/registry.json` does not exist, skip this step and set all three maps empty. Otherwise, read it and build three maps from `source == "project"` entries:

```
AGENT_SUBSTITUTIONS: entries where composition == "replace" and replaces_subagent_type exists
  → map: { "python-backend": "django-backend", "frontend": "react-native-dev" }
  → When spawning agents, use the custom agent instead of the generic

AGENT_AUGMENTS: entries where composition == "augment" and integrates_with == "implement"
  → list: [{ name, subagent_type, description, integrates_with }]
  → Spawn alongside the generic agent with complementary focus

SKILL_EXTENSIONS: entries where composition == "extend" and integrates_with == "implement"
  → list: [{ name, phase, description }]
  → Run at the specified phase (pre-baseline, post-baseline, post-main)
```

If no registry exists or JSON is malformed, all three maps are empty — zero regression
for uncalibrated projects. All generic agents and workflows run unchanged.

### 3g. Load Model Policy (Single Source of Truth)

Read `model-policy.yml` — resolve from the first that exists: `${CLAUDE_PLUGIN_ROOT}/model-policy.yml` (marketplace plugin), `~/.claude-agents/model-policy.yml` (git-clone install), then `.claude/model-policy.yml` (project copy). Build:

```
POLICY[agent_key] = { "model": ..., "effort": ..., "fallback": ... }
```

Spawns below reference `{POLICY['<key>']['model']}` so the team's model tiers
propagate from one file. If `model-policy.yml` is missing/unparseable, use the
hardcoded defaults ("sonnet" / "opus" / "haiku") shown in each spawn — zero regression.

### 3g-r. Router Resolution (optional, fail-open)

If `ARTH_ROUTER_URL` is set, consult the Arth Router per spawn to refine each
teammate's model tier. The ladder is explicit: **router (`ARTH_ROUTER_URL`) →
`model-policy.yml` POLICY (Step 3g) → hardcoded defaults in each spawn** —
each rung falls back to the next, and with `ARTH_ROUTER_URL` unset this step
is skipped entirely (zero behavior change, same posture as the triage-router
fast path).

At spawn time, for each agent_key being spawned, run ONE trivial command
(single binary — a compound block trips the Bash guard):

```bash
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-router.sh" route <type_hint> "<lane task summary>"
```

- `type_hint` map: backend / frontend / augments → `implementation`;
  qa → `testing`; red-challenger / red-reviewer → `code_review`.
- description = that lane's task summary from the plan.
- If the owner/repo scope key from Step 3d is already in scope, pass it as a
  third argument; otherwise omit it.

Output is ONE line (`model=<tier> effort=<e> decision_id=<rd_...> llm=<id>`)
or NOTHING. On non-empty output record:

```
ROUTED[agent_key] = { "model": ..., "effort": ..., "decision_id": ... }
```

and the spawn uses `ROUTED[agent_key]` model/effort in place of POLICY. Empty
output (router unset, unreachable, denied, or an unmappable model) → POLICY
stands unchanged.

Rules:
- Routing overrides the MODEL only, never the `subagent_type` — Step 3f
  `AGENT_SUBSTITUTIONS` apply exactly as before.
- Step 3h's deprecation fallback still applies to a router-chosen model: on a
  sunset error, retry with `POLICY[agent_key]['fallback']` and mark that
  decision overridden when reporting outcomes (Step 7).
- Never blocks, never prompts — safe under CLAUDE_AUTOPILOT/CI.

### 3h. Deprecation Fallback Protocol

When a Task spawn returns a model-sunset/deprecation error:

1. Read `POLICY[agent_key]['fallback']`.
2. Emit: `⚠ <model> deprecated for <agent_key>; retrying with <fallback>`.
3. Retry the spawn with `model={POLICY[agent_key]['fallback']}`.
4. If the fallback also fails, hard-fail the skill pointing to `model-policy.yml`.

Never silently drop a teammate — implement relies on backend + frontend + qa
coordinating via SendMessage; a missing agent breaks the contract.

### 3i. Load Extension Context (opt-in compliance/security/testing packs)

If the project has opted into one or more extension packs (`.claude/extensions/.enabled.json` exists with enabled entries), inject the active rules into every spawned agent's prompt. Otherwise this step is a no-op with zero overhead.

```bash
# Source the loader and emit context for this skill's agents
source "$(pwd)/skills/_lib/extensions-context.sh" 2>/dev/null || source "${CLAUDE_PLUGIN_ROOT}/skills/_lib/extensions-context.sh" 2>/dev/null || true
EXT_CONTEXT=$(emit_extensions_context "implement" 2>/dev/null || echo "")
```

If `$EXT_CONTEXT` is non-empty, inject it into the SHARED_CONTEXT block (template at Step 4 below) as the `{EXT_CONTEXT}` placeholder — AFTER the cache anchor end. Extension state is volatile across projects, so it MUST go below the cache anchor to avoid defeating prompt caching.

If `$EXT_CONTEXT` is empty (no packs enabled), omit the `## Active Compliance Extensions` section from the shared context entirely. Do NOT emit an empty section header — agents shouldn't see "no packs enabled" noise.

See `extensions/README.md` for the framework overview and `skills/_lib/extensions-context.sh` for the loader implementation. Zero-overhead invariant: this step adds <50ms when no packs are enabled, verified by `tests/suites/mechanical/16-extensions-prompt-budget.sh`.

### 4. Build Shared Context Block

**Cache-friendly ordering (M2 — prompt-caching optimization):**
Everything between `<!-- CACHE_ANCHOR_START -->` and `<!-- CACHE_ANCHOR_END -->` is the
**stable prefix** — byte-identical across invocations of the same project. Per-feature /
per-phase content (plan, phase header, stories, API contract, team roster) goes AFTER
the end anchor. This lets Claude Code's automatic prompt caching anchor on the stable
prefix and skip re-billing project context across team-spawned agents (backend, frontend,
qa, augments, red-team).

Do NOT move volatile content above the end anchor, and do NOT introduce timestamps,
random IDs, or other per-run noise into the stable prefix — a single byte drift
defeats the cache.

```
<!-- CACHE_ANCHOR_START -->
## Project Context
{PROJECT_NAME} - {PROJECT_DESCRIPTION}
Stack: {TECH_STACK}
Stage: {DEVELOPMENT_STAGE}
Auth: {AUTH_APPROACH}

## File Ownership (STRICT)
- Frontend agent: ONLY modify files in {FRONTEND_DIR}
- Backend agent: ONLY modify files in {BACKEND_DIR}
- Violations will be rejected.

## Generic + Specialist Coordination (if augmented agents exist)
Generic agents own standard patterns and best practices.
Specialist agents own project-specific knowledge, conventions, and domain rules.
Neither duplicates the other's work. When in doubt, ask via SendMessage before acting.
The goal is the best outcome from all available knowledge, not two agents doing the same thing.

## Knowledge Base (MANDATORY — follow your agent's KB Integration protocol)
Write back discoveries during work:
- New coding convention → `.claude/knowledge/shared/conventions.md`
- New architecture pattern → `.claude/knowledge/shared/patterns.md`
- New business/domain rule → `.claude/knowledge/shared/domain.md`
- Agent-specific learning → `.claude/knowledge/agents/{your-name}.md`

## When Done
Mark your tasks as completed. Notify team lead.

## Red Team Protocol
After each major implementation step, a red team will challenge your work:
- red-challenger attacks: "this will break because..."
- red-reviewer validates against plan: "this doesn't match step N because..."

When you receive a challenge via SendMessage:
1. If valid: fix the code, reply "FIXED: {what you changed}"
2. If invalid: reply "DEFENDED: {why not a real issue}"
3. If partial: reply "ACKNOWLEDGED: {risk accepted because...}"

When you complete a step group, notify team-lead:
  SendMessage: "Completed: {summary}. Files: {list}. Ready for red team."
<!-- CACHE_ANCHOR_END -->

{EXT_CONTEXT}

## Org + Project Knowledge (authoritative — follow before defaults)
{KNOWLEDGE_CONTEXT}

(From the org memory KB — step 3d-org — and the project KB/KG — step 3d. Org Decisions and
Constraints are house rules: when one conflicts with a default approach, FOLLOW THE CONSTRAINT.
If empty, no KB was available — proceed normally.)

## Implementation Plan
{PLAN}

## Current Phase (if multi-phase)
{If IS_MULTI_PHASE: "You are implementing Phase {N}: {title}. Focus ONLY on this phase's tasks."}
{If IS_MULTI_PHASE: "Downstream phases (for awareness, NOT for implementation): {DOWNSTREAM_PHASES}"}
{If IS_MULTI_PHASE: "Previously completed phases: {COMPLETED_PHASES}"}
{If not IS_MULTI_PHASE: omit this section entirely}

## User Stories (from spec — trace your work to these)
{USER_STORIES}

(If no spec exists, this section is omitted.)

## Edge Cases (from spec — handle these in your implementation)
{EDGE_CASES}

(If no spec exists, this section is omitted.)

## API Contract
{If IS_MULTI_PHASE: PHASE_API_CONTRACT, else: API_CONTRACT}

## Acceptance Criteria
{If IS_MULTI_PHASE: PHASE_ACCEPTANCE_CRITERIA, else: ACCEPTANCE_CRITERIA}

## Your Team
{If IS_MULTI_PHASE: You are on team "impl-{feature-name}-phase-{N}".}
{If not IS_MULTI_PHASE: You are on team "impl-{feature-name}".}
Use SendMessage to collaborate. Teammates: {list based on flags}
```

### 5. Spawn Teammates (ALL IN ONE MESSAGE — parallel)

**Arth Decisions delegation selector (`implement_delegation`).** If `DECISIONS_MODE_RESOLVED` is `off`, skip this block entirely — today's behaviour (the Agent Selection table decides, no Arth Decisions command runs). Otherwise ask ONE command before any spawn (question file `$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions/implement/delegation.json`; inputs are the same `plan.md` / `files.json` / `IMPL_AREA_HAS_TESTS` Step 1b wrote, plus the layers the Agent Selection section resolved):

```bash
DECISIONS_TMP=${DECISIONS_TMP:-$(mktemp -d)}
DECISIONS_OUT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" implement_delegation --mode "$DECISIONS_MODE_RESOLVED" --skill implement --step 5 --plan "$DECISIONS_TMP/plan.md" --files "$(cat "$DECISIONS_TMP/files.json")" --layers "$LAYERS_CSV" --area-has-tests "$IMPL_AREA_HAS_TESTS")
DELEGATION=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^decision=//p')
DELEGATION_IDS=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^ids=//p')
```

`LAYERS_CSV` is the Agent Selection result as `frontend,backend` (or one of them). Branch on `DELEGATION` (enforce only; every other token → today's table):
- `inline <conf>` → spawn NO implementation worker: the orchestrator makes the edits itself, runs the project's lint/type/test commands itself, and skips the qa worker. Step 5b (red team) and Step 6d (completion verification) still run per `REDTEAM_MODE` / `SKIP_VERIFY`. Print `⚙️ /implement delegation: inline · Arth Decisions: inline <conf>`.
- `single <conf>` → spawn ONE implementation worker for the dominant layer (backend when both are listed and the plan's backend tasks outnumber frontend tasks, else frontend) and no separate qa worker; the orchestrator does the review the qa worker would have done. Print `⚙️ /implement delegation: single (<layer>) · Arth Decisions: single <conf>`.
- `team <conf>` · `auto` · `shadow` · `fallback` · `off` → today's Agent Selection table exactly as below (per-layer workers + qa). `shadow` logs the row with `old_decision = team`; nothing printed changes.
- Keep `DELEGATION_IDS` for the outcome call in Step 6d (`{}` → no outcome call).

Why this gate exists: the same plan cost 3.7× more when the orchestrator coded inline for 71 turns instead of handing the work to one worker (2026-09-19 pilot study). The staffing choice was the single largest cost decision in the chain and nothing decided it deliberately.

**Arth Decisions lane selector (`spawn_lane`).** `model-policy.yml` gives one model and one effort per agent TYPE, so a rename and a concurrency fix spawn on the same lane. This gate right-sizes the lane per sub-task. If `DECISIONS_MODE_RESOLVED` is `off`, skip this block entirely — today's behaviour (every spawn below uses `ROUTED` / `POLICY` exactly as written, no Arth Decisions command runs, no scratch file is written). Otherwise, for EACH worker Step 5 / 5a is about to spawn (`backend`, `frontend`, `qa`, each augment — after the delegation branch above decided which exist; `inline` spawns nothing, so it asks nothing) ask ONE command before that spawn (question file `$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions/shared/spawn-lane.json`, shared with `/fix`). Run this gate BEFORE Step 3g-r's per-spawn `arth-router.sh route` call for that worker: in `enforce` with `ARTH_ROUTER_URL` set this gate has ALREADY made the one router decision for that spawn (it consults the router on every worker it asks about — see below), so skip the 3g-r call for every worker whose token is not `pinned`, `fallback` or `off` — one router decision per spawn. On `pinned` / `fallback` / `off`, and whenever this gate is off, run 3g-r exactly as today.

```bash
DECISIONS_TMP=${DECISIONS_TMP:-$(mktemp -d)}
DECISIONS_OUT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" spawn_lane --mode "$DECISIONS_MODE_RESOLVED" --skill implement --step 5 --agent "$LANE_AGENT_KEY" --task "$DECISIONS_TMP/lane-$LANE_NAME.md" --files "$(cat "$DECISIONS_TMP/lane-$LANE_NAME-files.json")" --goal "$FEATURE_TITLE" --policy-model "$LANE_POLICY_MODEL" --policy-effort "$LANE_POLICY_EFFORT" --area-has-tests "$IMPL_AREA_HAS_TESTS")
LANE_DECISION=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^decision=//p')
LANE_IDS=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^ids=//p')
LANE_RUNG=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^rung=//p')
LANE_AGENT=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^agent=//p')
```

**Router rung (three-rung ladder: router → decisions → policy).** The gate works WITH the Arth Router, not beside it: **Arth Decisions JUDGES the sub-task, the router DECIDES** the final model + effort from that judgment plus plan pace, credits, governance and the org's past outcome labels, and the static `model-policy.yml` lane is the floor and the last fallback. Whenever `ARTH_ROUTER_URL` is set and the mode is `enforce`, `decisions-state.py` itself sends ONE `/route` request through `skills/_lib/arth-router.sh` (2 s deadline, zero retries) — on EVERY asked spawn, not only when Arth Decisions moved the lane, because the router sees pace and credits that Arth Decisions cannot: the redacted sub-task text, a `type_hint`, Arth Decisions' judgments as `task.context` hints (`complexity`, `blast_radius`, `risk`, `tool_use_reliability_needed`, `latency_sensitivity` — each only when its own confidence cleared act — plus `protected_path`, `hint_source=arth-decisions`, `hint_confidence`), `options.llms` limited to the Claude tiers the floors allow and `options.harnesses=["claude-code"]`. The router's answer is final and the floors apply to it again (it may raise, never lower past a floor — an answer floored back onto the policy lane prints `policy floor` with `rung=router`); router down / slow / error → Arth Decisions' own lane; Arth Decisions down → `POLICY`. The rung that decided is printed on a third stdout line (`rung=router|decisions|policy`, plus `router=<decision_id>` when the router answered) and recorded on the decision row. `shadow` never calls the router for this gate (the would-be request is logged on the row); `off` runs nothing.

Inputs — written with the Write tool before the call, from what Steps 2–4 already hold (never whole files, never `SHARED_CONTEXT`, never a secret):
- `LANE_NAME` — the worker's spawn name (`backend`, `frontend`, `qa`, `{augment.name}`); `LANE_AGENT_KEY` — its `model-policy.yml` key (`python-backend`, `frontend`, `qa`, `{augment.name}`).
- `$DECISIONS_TMP/lane-$LANE_NAME.md` — that worker's sub-task: its assigned tasks from Step 2 with their acceptance lines (for `qa`: the review brief plus the task titles it must verify). The builder keeps the first 4,000 characters.
- `$DECISIONS_TMP/lane-$LANE_NAME-files.json` — the Step 1b `files.json` entries inside that worker's directory (`[]` when none; at most 50 are sent).
- `FEATURE_TITLE` — the plan's title line (the parent goal).
- `LANE_POLICY_MODEL` / `LANE_POLICY_EFFORT` — `POLICY[LANE_AGENT_KEY]['model']` (or the spawn's hardcoded default when the policy is unreadable) and `POLICY[LANE_AGENT_KEY]['effort']` (empty when the entry has none). This is `old_decision`: the shadow baseline and the fallback.

Branch on `LANE_DECISION` (enforce only; every other token → `POLICY` exactly as today):
- `<model> <effort> <down|up|mixed>` (optionally followed by ` floor`) → record `LANE[LANE_NAME] = { "model": <model>, "effort": <effort> }` and spawn THIS worker — and only this worker — with `model=<model>`. **The effort half is only real when the gate printed a non-empty `LANE_AGENT`:** Claude Code reads a sub-agent's reasoning effort from its DEFINITION's frontmatter `effort:` and the Task tool has no per-spawn effort input, so a non-empty `LANE_AGENT` names the generated `<agent-key>-effort-<level>` definition — spawn THAT `subagent_type` instead of the plain one (it is a byte-for-byte copy of the agent apart from `name:` and `effort:`). When `LANE_AGENT` is empty the chosen effort is ADVISORY: append the single line `Reasoning effort for this sub-task: <effort>.` to the END of that worker's prompt (after `{SHARED_CONTEXT}` and the role text — never inside the cached prefix) and expect nothing from it; the gate records `effort_status` (`advisory`) and the outcome call leaves that dimension unlabelled. The gate will never print one for a `haiku` lane — Haiku's model has no reasoning-effort setting at all, so a `haiku low` answer moves the tier only and the row records `effort_status: not_applicable`. Nor will it when `CLAUDE_CODE_EFFORT_LEVEL` is set, which outranks every agent definition (`effort_status: env_override`). Print `⚙️ /implement lane: <name> <policy model> → <model>/<effort> · Arth Decisions: <down|up|mixed> · rung: <LANE_RUNG>`. `down` is the cost win (a cheap-and-safe sub-task leaves Sonnet for Haiku, or drops to low effort); `up` is the quality win (a hard sub-task gets Opus or high effort before it fails once). Both directions are logged in the decision row.
- `policy` · `policy floor` · `pinned` · `shadow` · `fallback` · `off` → spawn with `POLICY` exactly as today. `shadow` logs the row with `old_decision` = the policy lane; nothing printed changes.
- Keep `LANE_IDS` per worker (`LANE_IDS_BY_NAME[LANE_NAME]`) and the lane each worker actually ran with (`LANE_USED[LANE_NAME]` = the model and effort passed to its spawn) for the outcome call in Step 7 (`{}` → no outcome call).

Floors Arth Decisions can never lower (enforced in `decisions-state.py`, not in this prose): (a) `code-reviewer`, `code-reviewer-skim` and any agent whose policy model is a `claude-*` pin print `pinned` with no ask — so Step 5b's `red-reviewer` is never touched, and this block does not ask about the red-team spawns at all (they are the review lane); (b) a migration / auth / payment path among the files, or the `requires_migration` / `touches_auth_or_payment` noul at or above its flag threshold (0.3), means the lane is never below `POLICY`'s tier or effort — raising is still allowed, a clipped answer carries the trailing ` floor`; (c) `uncertain` or a confidence below act (0.8) keeps `POLICY` for that dimension. Step 3h's deprecation fallback applies to an Arth Decisions-chosen model exactly as it does to a policy one.

Use the Agent Selection result from the Agent Selection section to determine which agents to spawn.
**Apply `AGENT_SUBSTITUTIONS` from Step 3f** — before spawning each agent, check if its
`subagent_type` has a replacement in the map. If yes, use the custom agent instead.

**Spawn if `backend` is in layers:**

The `backend` agent is adaptive — it handles Python, Node.js, Go, Rust, Ruby, Java, Elixir,
and more. It detects the framework at runtime from project files. Always use it for backend work.

| Signal Found | subagent_type | Notes |
|-------------|---------------|-------|
| Any backend code (Python, Node, Go, Rust, Ruby, Java, Elixir) | `python-backend` | The agent is named python-backend in Claude Code's registry but handles ALL backends. It reads project files to detect the actual framework and adapts. |
| `.claude/project-profile.md` exists with backend info | `python-backend` | Agent reads the profile for pre-detected framework and conventions |
| `AGENT_SUBSTITUTIONS` has entry for `python-backend` | Use custom agent | Calibrate-created agent replaces the default |
| Unknown / ambiguous | `python-backend` | Agent will detect at runtime |

Check `AGENT_SUBSTITUTIONS` first (from Step 3f). Then `.claude/project-profile.md` (if /calibrate has run). Otherwise the agent auto-detects from project files.

- **backend** (subagent_type="{AGENT_SUBSTITUTIONS['python-backend'] or detected-type}", model="{LANE['backend']['model'] if 'backend' in LANE else ROUTED['python-backend']['model'] if 'python-backend' in ROUTED else POLICY['python-backend']['model'] or 'sonnet'}", name="backend")
  - Prompt: "{SHARED_CONTEXT}\n\nYou are the Backend engineer. Implement your assigned tasks. Share endpoint signatures with the frontend teammate via SendMessage BEFORE implementing so they can build against the contract. Run linters and type checkers before marking tasks done. Only modify files in {BACKEND_DIR}."

**Spawn if `frontend` is in layers:**
- **frontend** (subagent_type="{AGENT_SUBSTITUTIONS['frontend'] or 'frontend'}", model="{LANE['frontend']['model'] if 'frontend' in LANE else ROUTED['frontend']['model'] if 'frontend' in ROUTED else POLICY['frontend']['model'] or 'sonnet'}", name="frontend")
  - Prompt: "{SHARED_CONTEXT}\n\nYou are the Frontend engineer. Implement your assigned tasks. If you depend on backend endpoints, wait for the backend teammate to share the API contract via SendMessage. Run type checkers and linters before marking tasks done. Only modify files in {FRONTEND_DIR}."

**Always spawn:**
- **qa** (subagent_type="{AGENT_SUBSTITUTIONS['qa'] or 'qa'}", model="{LANE['qa']['model'] if 'qa' in LANE else ROUTED['qa']['model'] if 'qa' in ROUTED else POLICY['qa']['model'] or 'sonnet'}", name="qa")
  - Prompt: "{SHARED_CONTEXT}\n\nYou are QA. Your job: (1) Review backend and frontend implementations as they complete. (2) Verify each user story from the spec is covered by the implementation — flag any story that has no corresponding code. (3) Verify each edge case from the spec is handled — flag any unhandled edge case. (4) Ask teammates 'why did you do X?' when something looks wrong. (5) Run validation checks (linters, type checkers, build commands). (6) Report issues back to the responsible teammate. (7) Mark your tasks done when all checks pass. Do NOT write code — only review and validate.\n\nWhen reviewing, trace each acceptance criterion back to its user story ID (US-1, US-2, etc.) and confirm the implementation satisfies it. Check edge cases (EC-1, EC-2, etc.) have explicit handling in the code."

### 5a. Spawn Augmented Agents (from AGENT_AUGMENTS)

For each entry in `AGENT_AUGMENTS` where `integrates_with == "implement"`:

Spawn alongside the generic agent it augments. Both agents see the full picture but
own different slices — they must coordinate, not compete.

**Add this coordination block to EVERY generic agent's prompt when augments exist:**

```
## Coordination with Specialized Teammates
You have a specialized teammate: {augment.name} — {augment.description}.

Division of work:
- YOU own: standard patterns, general best practices, framework defaults
- THEY own: project-specific conventions, domain rules, past incidents in this codebase
- OVERLAP RULE: Before implementing a non-trivial decision, check with your specialist
  via SendMessage: "Planning to do X — any project-specific reason not to?"
- If they flag a concern, defer to their project knowledge unless you have a strong
  technical reason not to.
- Do NOT re-review or redo what they've already validated.
```

**Augmented agent prompt:**

- **{augment.name}** (subagent_type="{augment.name}", model="{LANE[augment.name]['model'] if augment.name in LANE else ROUTED[augment.name]['model'] if augment.name in ROUTED else POLICY[augment.name]['model'] if augment.name in POLICY else 'sonnet'}", name="{augment.name}")
  - Prompt: "{SHARED_CONTEXT}\n\nYou are a specialized {augment.description}. You run alongside the generic {augment.replaces_subagent_type or 'team'} agent.\n\n## Your Role\nYou own project-specific concerns — domain rules, framework idioms, conventions from .claude/knowledge/, past incidents. The generic agent handles standard patterns and best practices. Together you cover the full picture.\n\n## Coordination Rules\n- When the generic agent asks 'any project-specific reason not to?', respond with evidence from the knowledge base or codebase.\n- Proactively flag project-specific pitfalls BEFORE the generic agent hits them — don't wait to be asked.\n- Do NOT duplicate the generic agent's standard checks (linting, type safety, general patterns). Focus on what only you know.\n- If you and the generic agent disagree, provide project-specific evidence (file paths, past incidents, convention docs) — don't just assert.\n- Share your findings via SendMessage with subject 'SPECIALIST: {topic}'."

Use judgment: if the augmented agent's description overlaps heavily with a generic agent
that's already spawned as a replacement, skip the augment — the replacement already covers it.

### 5aa. Run Skill Extensions — pre-baseline (from SKILL_EXTENSIONS)

For each entry in `SKILL_EXTENSIONS` where `integrates_with == "implement"` and `phase == "pre-baseline"`:

Run the custom skill before the main implementation begins. These are setup steps
that need to happen first (e.g., database scaffolding, environment prep).

```
Invoke skill: .claude/skills/{extension.name}/SKILL.md
```

### 5b. Red Team Phase

#### 5b.0: Execution-Mode Decision (workflow vs classic)

The red team's finding GENERATION (5b.2) is **workflow-capable**: it can run either as
today's SendMessage-based spawns (classic) or as a 2-task dynamic Workflow returning
structured findings (workflow). Decide the path here, ONCE, and reuse the result for every
red-team cycle this run. Full gate spec: `skills/_lib/workflow-guard.md`. This decision is
skipped along with the rest of Step 5b when `REDTEAM_MODE=none`; it never alters
`REDTEAM_MODE`, `BLOCK_ON_HIGH`, the challenge-defend cycle, the verdict gate, A2, or the
cycle cap — only where findings come from.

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
     (`Workflows disabled in <path> — running classic red team.`), `PATH=classic`, gate done.
   - `env` → inform `Workflows off via CLAUDE_CODE_DISABLE_WORKFLOWS=1 — unset to enable`;
     `PATH=classic`, gate done.

4. **Default resolution** — `EXECUTION_MODE="on"` → `PATH=workflow`. Otherwise
   (`EXECUTION_MODE="auto"`: no flag and no/auto pref) → `PATH=classic`. **Classic is the
   default** — a deliberate deviation from workflow-guard's tier default ("on" for implement,
   §4.1) until the workflow red-team path is validated; classic remains the default execution
   path everywhere (spec §7).

5. **Route** — `PATH=workflow` → 5b.2 runs the Workflow generation variant (**5b.2-W**),
   wrapped in try/catch: on ANY Workflow failure, fall back to the classic 5b.2 spawns
   silently with one log line — `Workflow unavailable — running classic red team.` —
   (workflow-guard §6: classic is always the floor). `PATH=classic` → 5b.2 as written.

**Skip this entire step if `REDTEAM_MODE=none`.**

**Trigger:** A developer sends a SendMessage with "step complete" (or the implementation reaches the end of all steps if `REDTEAM_MODE=once`). For `REDTEAM_MODE=once`: ignore individual "step complete" messages and only trigger Step 5b after ALL implementation steps are done.

#### 5b.1: Compute Diff

Run `git diff` to capture all changes since the last red team review (or since implementation started if this is the first cycle). Store as `STEP_DIFF`.

Track `REDTEAM_CYCLE` (starts at 1, increments after each cycle). Maximum 2 cycles — after cycle 2, remaining HIGHs become warnings rather than blockers.

#### 5b.2: Spawn Red Team Agents (parallel)

**If `PATH=workflow` (Step 5b.0):** run the Workflow generation variant in **5b.2-W** below instead of the spawns in this section (falling back here on any Workflow failure). **If `PATH=classic` (the default):** proceed as written.

Spawn both agents in a single message:

**red-challenger** (subagent_type: "{AGENT_SUBSTITUTIONS['qa-challenger'] or 'qa-challenger'}", model: "{ROUTED['qa-challenger']['model'] if 'qa-challenger' in ROUTED else POLICY['qa-challenger']['model'] or 'sonnet'}", name: "red-challenger"):

```
Prompt:
You are a security and reliability adversary. Your job is to break this implementation
before it reaches production.

## Step Diff
{STEP_DIFF}

## Implementation Plan
{PLAN}

## Your Task
Generate 3-5 attack scenarios targeting the code changes above. For each:

1. Describe the attack vector or failure mode concretely.
2. Show the exact input, state, or sequence that triggers it.
3. Classify severity: CRITICAL / HIGH / MEDIUM / LOW
   - CRITICAL: data loss, auth bypass, security breach, production outage
   - HIGH: wrong behavior under realistic conditions, data corruption, broken contract
   - MEDIUM: edge case failures, degraded UX, performance issue
   - LOW: cosmetic, unlikely edge case, minor inconsistency
4. Name the file(s) and line(s) affected.

Format each finding as:
ATTACK-{N} [{SEVERITY}]: {title}
Trigger: {exact scenario}
Impact: {what breaks}
Location: {file:line}

After generating all attacks, send each HIGH and CRITICAL finding directly to the
responsible developer via SendMessage with subject "RED TEAM ATTACK".
Then send your full report to team-lead via SendMessage with subject "RED TEAM REPORT".
End the report with exactly one machine-countable summary line:
VERDICT-INPUT: criticals_unresolved=N highs_unresolved=M
where N/M count your CRITICAL/HIGH findings not yet resolved by a developer reply
(FIXED for CRITICAL; FIXED or DEFENDED for HIGH).
```

**red-reviewer** (subagent_type: "{AGENT_SUBSTITUTIONS['code-reviewer'] or 'code-reviewer'}", model: "{ROUTED['code-reviewer']['model'] if 'code-reviewer' in ROUTED else POLICY['code-reviewer']['model'] or 'sonnet'}", name: "red-reviewer"):

```
Prompt:
You are a plan compliance reviewer. Your job is to verify the implementation matches
what was planned — no more, no less.

## Step Diff
{STEP_DIFF}

## Implementation Plan
{PLAN}

## API Contract
{API_CONTRACT}

## Acceptance Criteria
{ACCEPTANCE_CRITERIA}

## Your Task
Validate the implementation against the plan:

1. Every planned task has corresponding code — flag any gaps.
2. API contract is honoured — method, path, request/response shape, status codes.
3. Acceptance criteria are satisfiable by the code as written.
4. No scope creep — no features added beyond the plan.
5. No scope gaps — no planned features omitted without explanation.

For each finding, classify: CRITICAL / HIGH / MEDIUM / LOW (same scale as attacker).

Format each finding as:
REVIEW-{N} [{SEVERITY}]: {title}
Expected: {what the plan required}
Actual: {what the code does}
Location: {file:line or "missing"}

Send HIGH and CRITICAL findings to the responsible developer via SendMessage
with subject "PLAN COMPLIANCE FINDING".
Send your full report to team-lead via SendMessage with subject "REVIEW REPORT".
End the report with exactly one machine-countable summary line:
VERDICT-INPUT: criticals_unresolved=N highs_unresolved=M
where N/M count your CRITICAL/HIGH findings not yet resolved by a developer reply
(FIXED for CRITICAL; FIXED or DEFENDED for HIGH).
```

#### 5b.2-W: Red Team Generation via Workflow (PATH=workflow only)

Runs INSTEAD of the 5b.2 spawns when `PATH=workflow` (Step 5b.0). Only the SOURCE of
findings changes: the two red-team roles run as isolated Workflow tasks returning
structured findings via a schema instead of free-text SendMessage reports. Everything
downstream — challenge-defend with the live builders (5b.3), the verdict gate and A2
escalation (5b.4), the 2-cycle cap, and shutdown (5b.5) — is unchanged and consumes
these findings exactly as it would the classic reports.

Build the two task prompts from the 5b.2 templates verbatim (red-challenger task = the
qa-challenger prompt with `STEP_DIFF` + `PLAN`; red-reviewer task = the code-reviewer
prompt with `STEP_DIFF` + `PLAN` + `API_CONTRACT` + `ACCEPTANCE_CRITERIA`), MINUS each
template's SendMessage and VERDICT-INPUT closing instructions — findings come back
through the schema instead. Model tiers and agent substitutions are identical to the
classic spawns.

```js
export const meta = {
  name: 'implement-redteam',
  description: 'Red-team finding generation: attack scenarios + plan compliance, structured',
  phases: [{ title: 'Red Team' }],
}

const FINDINGS = {
  type: 'object', additionalProperties: false, required: ['findings'],
  properties: { findings: { type: 'array', items: {
    type: 'object', additionalProperties: false,
    required: ['severity','id','title','trigger','impact','file','line'],
    properties: {
      severity: { type: 'string', enum: ['CRITICAL','HIGH','MEDIUM','LOW'] },
      id:       { type: 'string', description: 'ATTACK-{N} or REVIEW-{N}' },
      title:    { type: 'string' },
      trigger:  { type: 'string', description: 'Exact scenario (attack) or expected-vs-actual (review)' },
      impact:   { type: 'string' },
      file:     { type: 'string' },
      line:     { type: ['integer','string'] },
    } } } },
}

phase('Red Team')
const [attacks, review] = await parallel([
  () => agent(`{RED_CHALLENGER_PROMPT — 5b.2 template minus SendMessage/VERDICT-INPUT closing}`,
    { label: 'red-challenger', phase: 'Red Team', schema: FINDINGS,
      model: `{ROUTED['qa-challenger']['model'] if 'qa-challenger' in ROUTED else POLICY['qa-challenger']['model'] or 'sonnet'}`,
      agentType: `{AGENT_SUBSTITUTIONS['qa-challenger'] or 'qa-challenger'}` }),
  () => agent(`{RED_REVIEWER_PROMPT — 5b.2 template minus SendMessage/VERDICT-INPUT closing}`,
    { label: 'red-reviewer', phase: 'Red Team', schema: FINDINGS,
      model: `{ROUTED['code-reviewer']['model'] if 'code-reviewer' in ROUTED else POLICY['code-reviewer']['model'] or 'sonnet'}`,
      agentType: `{AGENT_SUBSTITUTIONS['code-reviewer'] or 'code-reviewer'}` }),
])
return { findings: [...((attacks && attacks.findings) || []), ...((review && review.findings) || [])] }
```

**Feed the structured findings to the live builder team exactly as today:** for each
finding with severity HIGH or CRITICAL, the orchestrator sends it to the responsible
developer via SendMessage — subject "RED TEAM ATTACK" for `ATTACK-*` ids, "PLAN
COMPLIANCE FINDING" for `REVIEW-*` ids — rendered in the classic finding format
(`{id} [{severity}]: {title}` / Trigger / Impact / Location: `{file}:{line}`). The full
findings array is the red-team report for this cycle. Then proceed to 5b.3 unchanged:
developers reply FIXED / DEFENDED / ACKNOWLEDGED, and the verdict gate (5b.4) computes
unresolved counts directly from the structured findings plus developer replies.

**try/catch (workflow-guard §6 floor):** wrap the Workflow call in try/catch. On ANY
Workflow failure, fall back to the classic 5b.2 spawns silently with one log line:
`Workflow unavailable — running classic red team.` Classic is always the floor.

#### 5b.3: Challenge-Defend Cycle

Developers must reply to each ATTACK and FINDING via SendMessage. Valid responses:

- `FIXED: {what you changed}` — code was updated; red team issue is resolved.
- `DEFENDED: {why not a real issue}` — explains why the attack does not apply.
- `ACKNOWLEDGED: {risk accepted because...}` — known risk, deliberately not fixed.

Track unresolved items: an item is unresolved if the developer has not replied FIXED, DEFENDED, or ACKNOWLEDGED.

If a developer completes their next step with 2 or more unresolved items from the previous cycle, the orchestrator sends them a blocking SendMessage: "You have {N} unresolved red team items from the last cycle. Resolve them before proceeding."

#### 5b.4: Verdict Gate

After all developer responses are received (or timeout), compute:

```
unresolved_criticals = items where severity=CRITICAL AND response != FIXED
unresolved_highs     = items where severity=HIGH AND response not in (FIXED, DEFENDED)

block_threshold = 1 if BLOCK_ON_HIGH else 3
```

**Preferred input for these counts:** the red-team agents' final
`VERDICT-INPUT: criticals_unresolved=N highs_unresolved=M` summary lines (classic path)
or the structured findings array plus developer replies (workflow path). If a
VERDICT-INPUT line is missing or stale, fall back to counting from the report prose and
SendMessage replies as before.

#### A2 — Auto-escalation in `--redteam-once` mode

**Only fires when `REDTEAM_MODE=once` AND `BLOCK_ON_HIGH=false`.**

The cheap default (`--redteam-once`) deliberately runs only one redteam
cycle on the cumulative diff and treats HIGH findings as warnings, not
blockers. That's the right default for routine features. **But if the
once-pass surfaces a meaningful number of HIGH findings, that's a signal
the cheap path was too lenient for this particular implementation.**

A2 escalation: promote `BLOCK_ON_HIGH=false → true` for this specific
verdict-gate evaluation, effectively converting the single redteam-once
pass into the same gate that `--redteam-strict` would have applied from
the start.

**ESCALATE conditions** (any of):
- `unresolved_highs >= 2` (multiple HIGHs across the diff signal a
  pattern, not a single edge case)
- Plan layers include touched_zones with `auth/`, `payments/`,
  `migrations/`, `crypto/`, or `pii/` in their file paths AND
  `unresolved_highs >= 1` (any HIGH in a high-risk area earns block)

**If ESCALATE fires AND user did NOT pass `--redteam-once-strict`:**

1. Print escalation mode line (boxed, always — decay does not apply):
```
╭─ ⚙️ /implement · redteam-once → BLOCK_ON_HIGH ───────────────────
│  Trigger: {N} HIGH findings, {risk_summary}
│  Was:     redteam-once (1 redteam after build, advisory)
│  Now:     redteam-once + BLOCK_ON_HIGH (HIGH findings now block merge)
│
│  Force advisory: Ctrl-C, ↑, append --redteam-once-strict, Enter
╰──────────────────────────────────────────────────────────────────
```

2. Set `BLOCK_ON_HIGH=true` for this verdict-gate evaluation.

3. Apply the verdict table below with the escalated threshold.

**If ESCALATE fires AND `--redteam-once-strict` was passed:**

Trust the override. Print soft warning, do not escalate, apply verdict
with original `block_threshold=3`.

#### Verdict table (after A2 escalation, if any)

| Condition | Verdict | Action |
|-----------|---------|--------|
| `unresolved_criticals > 0` | BLOCK | Pause. Escalate to user: "Red team found {N} unresolved CRITICAL(s). [fix / override / abort]"<br>- fix: Send unresolved CRITICALs back to developers for another fix attempt<br>- override: Accept risks, mark all unresolved CRITICALs as ACKNOWLEDGED, proceed to PASS<br>- abort: Stop implementation, present findings to user for manual review |
| `unresolved_highs >= block_threshold` | FIX | Send findings back to developer. Allow up to 2 cycles total. |
| Otherwise | PASS | Continue to next step or final QA. |

If `REDTEAM_CYCLE >= 2` and the verdict would be FIX: downgrade to PASS with warnings — remaining HIGHs are logged but do not block.

**Arth Decisions outcome (`implement_mode`) — first verdict only.** If `DECISIONS_MODE_RESOLVED` is `off`, or `IMPL_DECISIONS_IDS` is empty or `{}`, skip this block entirely — today's behaviour. Otherwise, right after the FIRST red-team cycle's verdict is computed (Strict runs 5b per step group: only the first cycle back-fills, later cycles skip), back-fill from the verdict inputs — the grounding event (US-10), in shadow exactly as in enforce:

```bash
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" outcome implement_mode --ids "$IMPL_DECISIONS_IDS" --redteam-found "$IMPL_REDTEAM_FOUND"
```

`IMPL_REDTEAM_FOUND` is `true` when this cycle's findings contain at least one CRITICAL or HIGH item as raised — counted from the report / `VERDICT-INPUT` line before FIXED/DEFENDED responses are applied (a defended HIGH was still found); `false` when the cycle raised none. Fast mode (`REDTEAM_MODE=none`) has no red-team cycle and therefore no grounding event: no outcome call, the row stays `outcome=null`.

#### 5b.5: Shutdown Red Team

After PASS (or user override of BLOCK):
- Send shutdown_request to red-challenger and red-reviewer.
- Store cycle results as `REDTEAM_RESULTS[cycle_N]` for the final report.
- Increment `REDTEAM_CYCLE`.

### 6. Monitor + Coordinate

**Standard coordination:**
- Watch TaskList for progress.
- If backend finishes API endpoints, nudge frontend to unblock.
- If a teammate is stuck, relay context from the other teammate.
- If teammates disagree on API contract, make a decision.
- When a developer sends "step complete" via SendMessage, trigger Step 5b (unless `REDTEAM_MODE=none`).
- If `REDTEAM_MODE=once`, defer Step 5b until all implementation steps are complete.
- Track `REDTEAM_CYCLE`. If a BLOCK verdict is returned from Step 5b.4, pause all progress and escalate to the user before continuing.

**Escalation handling (when an agent sends a STUCK REPORT):**

When an agent reports they're stuck (via SendMessage with stuck report format):

1. **Assess scope:** Is this a local issue (one file, one test) or systemic (architecture problem, wrong approach)?

2. **If local issue (single file/test failure):**
   - Check if another teammate can help (e.g., backend stuck on a frontend integration → ask frontend agent)
   - Spawn a troubleshooter agent with the stuck report + error context
   - Relay the troubleshooter's diagnosis back to the stuck agent
   - If troubleshooter confidence is LOW → escalate to user with structured options

3. **If systemic issue (architecture problem, multiple agents affected):**
   - PAUSE all agents (don't let them keep building on a broken foundation)
   - Escalate to user immediately:
     ```
     IMPLEMENTATION BLOCKED

     What happened: [agent] hit [error] after [N] attempts
     Scope: [local/systemic] — [why you think so]
     Impact: [which tasks are blocked]
     Troubleshooter says: [diagnosis if spawned]

     Options:
       [1] Fix the root cause (I'll explain what needs to change)
       [2] Adjust the plan (scope down to avoid this area)
       [3] Abort implementation (save work done so far)
     ```

4. **If two agents are stuck simultaneously:**
   - This is almost always a systemic issue → treat as systemic
   - Do NOT spawn two troubleshooters — diagnose once, fix at the root

5. **If a task shows no progress for 3+ consecutive idle cycles:**
   - Check in with the agent: "What's your status on Task #N?"
   - If no meaningful progress → treat as stuck (even without explicit stuck report)

**Red team finding escalation:**

When red team finds issues that the developer can't fix:
- If the fix requires changes outside their file ownership → orchestrator makes the cross-cutting change
- If the fix requires a plan change → escalate to user: "Red team found [issue] that requires changing the plan. Original plan said [X], but we need [Y]. Approve?"
- If the fix is beyond the team's capability → acknowledge, log it, and add to the PR description as a known limitation

### 6b. Run Skill Extensions — post-baseline (from SKILL_EXTENSIONS)

For each entry in `SKILL_EXTENSIONS` where `integrates_with == "implement"` and `phase == "post-baseline"`:

Run after main implementation is complete but before cleanup. These are validation
or transformation steps (e.g., project-specific lint rules, domain constraint checks).

```
Invoke skill: .claude/skills/{extension.name}/SKILL.md
```

If the extension fails, report to user but don't block — these are advisory by default.

### 6c. Run Skill Extensions — post-main (from SKILL_EXTENSIONS)

For each entry in `SKILL_EXTENSIONS` where `integrates_with == "implement"` and `phase == "post-main"`:

Run as final gates before PR creation. These are compliance/quality checks that must
pass (e.g., HIPAA compliance, license audit). If they fail, block and report to user.

```
Invoke skill: .claude/skills/{extension.name}/SKILL.md
```

### 6d. Completion Verification

If `SKIP_VERIFY=true` (set in Step 1b), skip this step.

Spawn the completion-verifier agent (subagent_type="completion-verifier", model="sonnet"):

```
SKILL_NAME: implement
FEATURE_NAME: {feature-name}
PLAN_PATH: .claude/plans/{feature-name}.md
SPEC_PATH: .claude/specs/{feature-name}.md (if exists)
FAILURE_LOG: .claude/knowledge/shared/completion-failures.jsonl
AUTO_FIX: false
```

Wait for output. Display verbatim — PASS, GAPS FOUND, or INCONCLUSIVE.
Non-blocking for the PR — but NOT optional to run; the checklist line in Step 8 makes skips visible. User decides whether to rerun on gaps.

**Arth Decisions outcome (`implement_delegation`).** If `DECISIONS_MODE_RESOLVED` is `off`, or `DELEGATION_IDS` is empty or `{}`, skip this block entirely — today's behaviour. Otherwise back-fill the delegation gate's outcome from that verdict (the staffing shape was right when completion verification passed; `INCONCLUSIVE` writes nothing):

```bash
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" outcome implement_delegation --ids "$DELEGATION_IDS" --completion "$COMPLETION_VERDICT"
```

`COMPLETION_VERDICT` is `PASS`, `GAPS` or `INCONCLUSIVE` from the verifier output above. When `SKIP_VERIFY=true` no verdict exists and no outcome is written.

After the verifier runs, remove the breadcrumb:
```bash
rm -f .claude/verification-pending 2>/dev/null
```

### 7. Cleanup Implementation Team

- Send shutdown_request to all teammates.
- TeamDelete after all confirm.

**Report routing outcomes (only when Step 3g-r recorded decisions — otherwise skip
entirely):** for each `ROUTED[agent_key]` with a `decision_id`, run ONE trivial
command per lane:

```bash
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-router.sh" outcome <decision_id> <true|false> [overridden]
```

- `success=true` when that lane completed without a takeover or an unresolved
  BLOCK verdict (Step 5b.4); `false` otherwise.
- `overridden=true` ONLY when the router returned a decision but a different
  model was deliberately used (user override, A2 escalation, or the Step 3h
  deprecation retry); default `false`.
- Silent and fail-open — never blocks cleanup, never prompts (CLAUDE_AUTOPILOT/CI safe).

**Arth Decisions outcome (`spawn_lane`).** If `DECISIONS_MODE_RESOLVED` is `off`, or no worker has `LANE_IDS` other than `{}`, skip this block entirely — today's behaviour. Otherwise back-fill ONE command per worker that was asked in Step 5 (the label: did that spawned sub-task succeed first time on the lane it ran with):

```bash
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" outcome spawn_lane --ids "$LANE_IDS" --result "$LANE_RESULT" --model "$LANE_USED_MODEL" --effort "$LANE_USED_EFFORT" --gates-passed "$LANE_GATES_PASSED" --rework-cycles "$LANE_REWORK_CYCLES" --failure-cause "$LANE_FAILURE_CAUSE"
```

`LANE_GATES_PASSED` is `true` when Step 6d's verdict was PASS, `false` when it reported GAPS in that worker's files, empty when `SKIP_VERIFY=true`; `LANE_REWORK_CYCLES` is how many times that sub-task was re-run (`0` unless `retried`). **`LANE_FAILURE_CAUSE`** (empty unless `LANE_RESULT` is `retried` / `escalated` / `failed`) separates label noise from lane noise, from what this run already saw: `plan` when the worker's STUCK REPORT named a missing requirement or a plan gap, or Step 6d's GAPS were gaps in the PLAN rather than in the worker's code — the lane was not the reason; `implementation` when the worker had everything it needed and still got it wrong; `unknown` when neither is clear. A `plan` cause is EXCLUDED from the lane's label and never reported to the router (the row is annotated and left unlabelled), the same way the router drops an overridden decision — otherwise a plan gap would teach the lane that a perfectly adequate model was too small. **One label set:** when the router rung decided, the same command also reports the label to the router for the recorded router `decision_id` — once, idempotency key `spawn-lane:<Arth Decisions decision id>`: `ok_first_try` → success (+ `gates_passed`), `retried` → success with `rework_cycles`, `escalated` / `failed` → failure, `overridden` when the spawn did not run the router's pick, `evaluation_id` from `.arthai-eval-attempt` when that file exists. A worker whose lane came from this gate has no `ROUTED` entry, so the "Report routing outcomes" block above never double-reports it.

`LANE_USED_MODEL` / `LANE_USED_EFFORT` are the model and effort that worker's spawn actually carried (`LANE_USED` from Step 5; effort `default` when none was passed). `LANE_RESULT` comes from what this run already observed for that worker — never a fresh judgment:
- `ok_first_try` — the worker marked all its tasks complete, sent no STUCK REPORT, was never re-spawned or taken over, and Step 6d's verdict was PASS (or named no gap in that worker's files; with `SKIP_VERIFY=true` the 6d clause is not consulted).
- `retried` — the same sub-task had to be run again: the worker was re-spawned for it, or Step 6d reported GAPS in that worker's files. A Step 3h deprecation retry is NOT a retry (the model was unavailable, not too small).
- `escalated` — the worker sent a STUCK REPORT, a troubleshooter was spawned for it, or the user had to be asked (Step 6 escalation handling).
- `failed` — the orchestrator took the sub-task over, the run was aborted on it, or it ended under an unresolved BLOCK verdict (Step 5b.4).

`decisions-state.py` turns that into the row label per dimension (rule in `spawn-lane.json` notes): a lane that succeeded first time labels Arth Decisions' same-or-higher answer, a lane that did not labels Arth Decisions' same-or-lower answer wrong and a higher answer right; a cheaper lane that was never tried gets no label. Silent and fail-open — never blocks cleanup, never prompts.

**If `IS_MULTI_PHASE = true`:** This cleanup ends the current phase iteration. The report below is per-phase. After cleanup, the phase loop (defined above) handles state update, between-phase pause, and loop continuation. Do NOT proceed to Step 8 here — the loop wrapper controls when Step 8 runs (after all selected phases complete or on early exit).

**If `IS_MULTI_PHASE = false`:** Report what was built and proceed to Step 8.

- Report what was built:

```markdown
# {If IS_MULTI_PHASE: "Phase {N} Complete: {title}" else: "Implementation Complete: {feature-name}"}

## What was built
- Backend: {summary}
- Frontend: {summary}

## Files Changed
{list}

## Red Team Summary
- Mode: {Fast / Guarded / Strict}
- Challenges raised: {N}
- Critical found and fixed: {N}
- Plan compliance gaps fixed: {N}
- Defenses accepted (false positives): {N}
- Cycles: {N}
- Key fixes: {list of FIXED items, or "none" if REDTEAM_MODE=none}
```

Omit the Red Team Summary section entirely if `REDTEAM_MODE=none`.

**If `IS_MULTI_PHASE = false`:** Then proceed directly to Step 8 (Post-Implementation Workflow).
**If `IS_MULTI_PHASE = true`:** Return to the Phase Execution Loop (the loop wrapper handles Step 8 after all phases).

### 8. Post-Implementation Workflow

**Phase-aware summary (if `IS_MULTI_PHASE = true`):**

Before starting the QA/PR workflow, show an aggregate summary:

```
Implementation Summary for {feature-name}:
  Phase 1: {title} — {status} ({files_changed} files)
  Phase 2: {title} — {status} ({files_changed} files)
  Phase 3: {title} — skipped (pending)
  ...

Total files changed: {N}
Phases completed this run: {M} of {PHASE_COUNT}
```

If not all phases were executed, append: `Remaining phases can be implemented by re-running /implement {feature-name}.`

This is the coordinated handoff from implementation to PR. No redundant QA runs —
each step has a distinct purpose.

#### 8.0b: Tech-Debt Nudge (large implementations only)

Before asking about QA level, check whether this implementation warrants a
tech-debt reminder.

```bash
CHANGED_FILES=$(git diff --name-only HEAD 2>/dev/null | wc -l | tr -d ' ')
NEW_FILES=$(git ls-files --others --exclude-standard 2>/dev/null | wc -l | tr -d ' ')
TOTAL_TOUCHED=$((CHANGED_FILES + NEW_FILES))
```

Nudge conditions (SUGGEST — non-blocking, one-line note):
- `TOTAL_TOUCHED >= 10`
- AND `.claude/tech-debt-config.json` does NOT have `"implement": "disabled"`

If condition met, print before the QA prompt:
```
💡 This implementation touched {TOTAL_TOUCHED} files. After the PR merges,
   consider /tech-debt to audit for drift from accumulated changes.
   (Suppress with: {"triggers": {"implement": "disabled"}} in .claude/tech-debt-config.json)
```

If condition not met, or trigger is disabled: skip silently.

#### 8.1: Ask user what QA level to run

Use AskUserQuestion:

```
Implementation complete. What level of QA should I run?

  [1] commit  — targeted checks on changed files only (~1-3 min)
  [2] full    — comprehensive checks across full codebase (~10-20 min)
  [3] staging — deploy verification against staging environment
  [4] skip    — I'll test manually, skip automated QA

Default: commit
```

Store the choice as `QA_LEVEL`.

#### 8.2: Run /qa at chosen level

If user chose `skip`, skip to Step 8.3.

Otherwise, invoke `/qa {QA_LEVEL}` via the Skill tool:

1. Run `/qa {QA_LEVEL} --invoked-by implement` (the flag suppresses /qa's own continuation prompt — this workflow owns the next step)
2. **If QA fails** — show failures. Ask user: "Fix these issues? [yes / skip / abort]"
   - `yes` → fix the issues (re-enter implementation if needed), then re-run QA
   - `skip` → proceed anyway (user takes responsibility)
   - `abort` → stop the workflow
3. **If QA passes** — continue to Step 8.3

Record QA results as `QA_RESULT` for the PR body.

#### 8.3: Restart local servers and ask user to test

**Check if local services exist** — read CLAUDE.md `## Local Dev Services` table.

If the table exists and has entries:

```bash
# Restart services using the Start Command from the Local Dev Services table
# For each service row in the table:
#   {Start Command} from {Directory}

# Example:
# cd frontend && npm run dev &
# cd backend && source .venv/bin/activate && uvicorn app.main:app --reload &
```

If the project has a `/restart` skill configured, invoke `/restart` instead.

After restart (or if no local services), ask the user:

```
Local servers restarted. Please test the changes manually.

When you're done testing, let me know:
  [ready]  — looks good, proceed to PR
  [issues] — found problems (describe them)
```

**If user says `issues`**: Address the problems, re-run QA at `commit` level only
(since the scope is narrow), then ask again.

**If user says `ready`**: Proceed to Step 8.4.

#### 8.4: File Inventory (before PR creation)

Before invoking `/pr`, enumerate ALL files that were modified or created during implementation
to prevent utility files extracted by agents from being silently omitted:

```bash
# 1. List modified tracked files
git diff --name-only HEAD

# 2. List new untracked files
git ls-files --others --exclude-standard

# 3. Filter to backend/ and frontend/ paths only
```

Compare the combined list against the plan's "Files to modify" section:
- **Expected files missing**: flag — they may not have been implemented yet.
- **Extra files present** (not in plan): these are files agents created beyond the plan
  (extracted utilities, helper modules, shared types). Include ALL of them in the PR — do
  NOT silently drop them. If an extra file is in `backend/` or `frontend/`, it is required.

Pass the complete file list (planned + extra) to `/pr --skip-qa` so nothing is omitted.

**Revert check (advisory):** Run `/revert-check` on the working tree — the same guard `/pr` and `/qa` already run — to catch accidental reverts of recently-merged work. Non-blocking: if it flags files, surface them to the user before proceeding to Step 8.4b.

#### 8.4b: Create PR via /pr --skip-qa

Invoke `/pr --skip-qa` — this tells /pr to skip its own `/qa commit` step since QA
already ran in Step 8.2. /pr will only:

1. Run a **quick sanity check** (lint + type check — 10 seconds, not a full QA run)
2. Stage and commit changes
3. Find or create GitHub issue
4. Push to feature branch
5. Open PR with:
   - Summary of changes
   - QA results from Step 8.2 (passed to /pr)
   - User testing confirmation from Step 8.3
6. Return PR URL

#### 8.5: Ask what's next

After PR is created, print the post-deliverable checklist line FIRST — the PR URL appears after it, never before. This makes a skipped completion-verifier (Step 6d) or KB write-back (Step 3d protocol) visible instead of silently buried under the reward:

```
Post-deliverable checklist: completion-verifier {✓|✗} · KB write-back {✓|✗}
PR #{number} created: {url}

What's next?
  [1] Review another PR — /review-pr
  [2] Start next feature — /planning <feature>
  [3] Pick up an issue — /fix #N
  [4] See project status — /onboard
  [5] Done for now
```

If autopilot is active, skip this prompt and continue the autopilot loop.

## Cost Optimization

| Role | Model | Rationale |
|------|-------|-----------|
| backend | sonnet | Code generation, bounded scope |
| frontend | sonnet | Code generation, bounded scope |
| qa | sonnet | Needs reasoning for review + orchestrating test agents |
| red-challenger | sonnet | Adversarial reasoning, needs depth |
| red-reviewer | sonnet | Plan compliance analysis, needs reasoning |

### Staffing (implement_delegation)

| Shape | Workers | Typical cost vs team |
|-------|---------|----------------------|
| inline | none — orchestrator edits | lowest for a 1–2 file change; **highest** when misapplied to real work (71 turns, 3.7× team, 2026-09-19) |
| single | one implementation worker, no qa worker | ~0.6× |
| team | per-layer workers + qa (today's default) | 1× |

Arth Decisions picks the shape in enforce (Step 5); shadow logs it; off uses the table.

### Lane (spawn_lane)

| Move | Example | Cost direction (modeled, not measured) |
|------|---------|----------------------------------------|
| down | a rename / formatting / templated-test sub-task leaves Sonnet for Haiku, or drops to low effort | that worker's spend falls to roughly a third (the Haiku:Sonnet price ratio); the expected saving of the gate |
| up | a concurrency or subtle domain sub-task gets Opus or high effort | that worker costs more up front; the win is one avoided retry / troubleshooter / takeover |
| policy · pinned · floor | everything else, every reviewer pin, every protected path | 1× — today's `model-policy.yml` lane |

Arth Decisions `spawn_lane` selector (**modeled**): one ask per spawned worker, eight questions in one call (two lane choices, two floor nouls, four router hints), ≈3k input tokens (sub-task ≤4,000 chars + ≤50 paths + the question text) → ≈$0.00013 per spawn at the descriptor price ($0.042 per 1M input tokens, output free), ≈$0.0004 for a three-worker team; the router consult (enforce-act only, `ARTH_ROUTER_URL` set) adds one ≤2 s HTTP call and no model spend. Off adds nothing (zero calls); shadow adds the asks and changes nothing else; enforce is expected to LOWER run cost (most sub-tasks in a plan are ordinary or mechanical) while raising first-try success on the hard ones. Not measured — the labelled rows (`ok_first_try | retried | escalated | failed`) are what will measure it. Measured on three live sub-tasks (2026-09-19): a two-file rename answered `haiku low down` (0.97 / 0.99 confidence, 262 ms); an atomic-and-idempotent credit deduction across concurrent finalize calls answered `opus high up` (0.99 / 1.0, auth/payment noul 0.85, 220 ms); an auth refresh endpoint on a protected path was held at `policy` (auth noul 0.98, 195 ms) — the floor working, not the model guessing. The effort half only changes what runs where `install.sh --apply-model-policy --effort-variants` has generated the matching agent definitions; without them it is advisory and is left unlabelled, so the numbers above are a MODEL-TIER saving only.

### Mode Cost Estimates

| Mode | Flag | Approx. Cost | Red Team |
|------|------|-------------|----------|
| Fast | `--no-redteam` | ~31x | None — build only |
| Guarded | `--redteam-once` | ~40x | +9x for one end-of-run cycle |
| Strict | (explicit pick) | ~49x | +18x for per-step red team (typical 2-step build) |
| Strict + block on HIGH | `--redteam-strict` | ~49x | Same as Strict, stricter verdict gate |

Note: there is no bare "default" mode — interactively the default is Auto (the recommended option in the Step 1b prompt); non-interactive runs require an explicit red-team flag.

Arth Decisions `implement_mode` selector (Phase 2, **modeled**): in enforce, when the selector recommends Guarded where the Auto table would have picked Strict (routine plans whose only Strict trigger is a risk keyword), the run saves ~65 units — the per-step red-team cycles and their challenge-defend rounds. Off adds nothing (zero calls); shadow — `DECISIONS_MODE_RESOLVED` = `shadow` — adds one `decisions-state.sh` call per run (≈$0.00004 per ask) and changes nothing else. Modeled from the build plan, not measured — the pilot study replaces this number.

## Common Patterns

### Frontend-only change (e.g., UI fix)
```
/implement fix-component --frontend-only
```
Spawns: frontend + qa only. No backend agent.

### Backend-only change (e.g., new endpoint)
```
/implement add-api-endpoint --backend-only
```
Spawns: backend + qa only. No frontend agent.

### Full-stack feature
```
/implement new-feature
```
Spawns: frontend + backend + qa. Backend shares API contract first.

## Continuation (Workflow Chaining)

After Step 8.5:

**If autopilot is active** (check `.claude/.workflow-state.json` mode == "autopilot"):
- Update workflow state: `phase: "awaiting_merge"`, `pr_number: N`
- **STOP HERE** — never merge without human approval

**If guided mode** (no autopilot or mode != "autopilot"):
- Wait for user's choice from Step 8.5 and route accordingly

## Context Hygiene

After Step 8.5 (PR created, "What's next?" presented), print this block **verbatim**:

```
─────────────────────────────────────────────
💡 Context tip — implementation accumulates plan context, agent outputs, red team
   cycles, and QA results. Your context window is now heavy.

   PR open → starting next task?
     Best practice: /clear + brief new session
     "Work on {next-task} — {one line description}"

   Staying in this session for a follow-up?
     /compact focus on {feature-name} — implementation done, PR #{pr_number} open

   If a build step failed and you're about to retry:
     Rewind first (Esc Esc) to before that step, then re-prompt with the correction.
     Don't stack a new attempt on top of a bad one — the context carries the failure.
─────────────────────────────────────────────
```
