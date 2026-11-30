---
name: eval
description: "Run a model/stack eval study on your own tasks: /eval (wizard), /eval quick (canned 3-task smoke, current stack vs claude-only, one confirm), /eval run --set <set> --arms <csv> [--reps N] (repeatable flagged form), /eval status, /eval report. Preflight validates everything and installs nothing; arms must hold a fresh conformance pass; the spend ceiling is the last question and a hard abort threshold. Pass/fail is deterministic — no LLM judge. Usage: /eval [quick|run|status|report] [flags]"
user-invocable: true
arguments: "quick | run --set S --arms A | status | report | --from-issues owner/repo#N — bare = wizard"
---

# /eval — measure models and stacks on your own tasks (W3 rung 2)

Every study input is a named, versioned artifact (task sets under
`tests/eval/tasks/sets/`), so studies repeat and compare across time. The
mechanical engine is `scripts/eval-runner.sh` — this skill is the operator
surface over it. **This skill spawns no Task-tool agents** (cells are
non-interactive `claude` subprocesses launched by the engine), so the Agent
Substitution Protocol and model-policy spawn lookups do not apply here.

**Hard rules (violations are bugs):**

- **Validate, don't install.** Preflight reports exactly what to run for a
  missing provider, key, or probe — it never installs anything. The ONE
  exception: a missing **local** model may be pulled, but only after an
  explicit size-stated confirmation (Step P below). Installing providers
  remains `/provider-setup`'s job — one installer, one validator.
- **Arms are legal only with a fresh conformance pass.** An unprobed or
  probe-failed model is *refused* with the exact probe command — never
  silently included, never silently trusted when stale.
- **The spend ceiling is the LAST question**, and it is a hard abort
  threshold stamped into the run record — every money-wasting failure mode
  sits structurally in front of it.
- **No LLM judge anywhere in the pass rate.** Grading is the task's own
  deterministic gates. Cheat markers are recorded per cell, never auto-fail.
- **The rule is "no NEW failures versus the base", in a prepared
  environment — not "green stays green".** A real codebase is rarely green
  at its pinned commit, and a grader without the project's dependencies
  cannot run its tests at all. Preflight step 6 (`grader-baseline`) builds
  the set's `grader_setup` environment and a cached baseline at `base_sha`;
  a grader that cannot run, or a red base no parser understands, is a
  **refusal there** — never an hour-long cell that could not have passed
  (see **Grading** below).
- **Plain verdict first.** Every report opens with a plain-language verdict
  paragraph; tables and drill-downs come underneath.

## Route on arguments

| Invocation | Go to |
|---|---|
| `/eval` (bare) | **Wizard** (interactive is the default) |
| `/eval quick` | **Quick** — canned set, zero decisions, one confirm |
| `/eval run --set … --arms … [--reps N]` | **Run** (the wizard's repeat path) |
| `/eval status` | `scripts/eval-runner.sh status` — relay output verbatim |
| `/eval report` | `scripts/eval-runner.sh report` — relay output verbatim |
| `/eval … --from-issues owner/repo#N,#M` | **Scaffold** first, then continue |

Resolve the engine path once:

```bash
EVAL="$HOME/.claude-agents/scripts/eval-runner.sh"
[ -x "$EVAL" ] || EVAL="$(git rev-parse --show-toplevel 2>/dev/null || pwd)/scripts/eval-runner.sh"
```

## Wizard (bare `/eval`) — at most 4 questions, ceiling last

Use AskUserQuestion for each step. These prompts are CONTRACTS — ask them
even in Auto Mode. Never add a fifth question; anything else is a flag on
the repeat command, not a prompt.

**Q1 — What to measure (task set).** Options: each set under
`tests/eval/tasks/sets/*.yml` (label = name, description from the file), plus
"Scaffold from GitHub issues" (routes to **Scaffold**, then returns here).

**Q2 — Arms (multiSelect).** Options: `claude` (baseline) + every provider
with a **fresh conformance pass** (read verdicts the same way
`/provider-setup` does: latest `~/.arthai/conformance/<name>-*.json`). Each
option shows its probe verdict and per-1M pricing from the descriptor, e.g.
`deepseek — ✓ tool-use verified 2026-08-17 · $0.27 in / $1.10 out per 1M`.
A probe-failed or unprobed provider appears **disabled-style** with the
refusal reason and exact probe command in its description — selectable never.

**Config arms (`--config-arm`, rung 3 sets).** Besides the model arms above,
a set may declare `config_arms:` — `bare-claude`, `toolkit`,
`toolkit+memory`, and now `toolkit+decisions` / `toolkit+memory+decisions`. Arth Decisions is a
**configuration of the system under test, not a model arm**: a `+decisions` cell
runs the same chain with `ARTH_DECISIONS_MODE=enforce` set in the cell's child env only
(plus `EVAL_RUN_ID`/`EVAL_CELL_ID` and an absolute per-cell `ARTH_DECISIONS_STATE_DIR`,
so its decision log never touches a real project's). Preflight refuses a
`+decisions` arm unless `TYPESAFE_API_KEY` is present **by name** (env or
`~/.arthai/.env`) and `skills/_lib/decisions.sh` is in the toolkit — a missing key
is a hard refusal (the arm would otherwise silently run as `off` while
labeled `enforce`), never a downgrade. Each cell record stamps `decisions_mode`,
`decisions_backend`, `decisions_model_id`, `decisions_decisions`, `decisions_cost_usd` (read back
from the cell's own log after it ends). Report columns for these arrive with
E3 — not this phase; relay the raw fields if asked.

**Q3 — Reps.** Options: 1 (default), 3 (pass@3 — separates "capable but
inconsistent" from "incapable"), or custom.

**Q4 — The resolved matrix + spend ceiling (LAST, CONTRACT).** First run
preflight + estimate:

```bash
"$EVAL" preflight --set <set> --arms <csv> --reps <N> --json
```

Preflight is eight ordered steps (arm legality, remote liveness, local
readiness, proxy coverage, workspace capacity, **grader-baseline**,
telemetry, spend gate — always last). The first preflight of a set that
declares `grader_setup` builds its grading environment and baselines
(minutes, once — progress goes to stderr); every later one is a cache hit.
Tell the user that is what is happening rather than letting it look hung.
Relay the step-6 lines verbatim: they say, per task, whether the base is
green or **RED at base** and with how many failures per tool.

If any step fails, print each refusal exactly as reported and stop (or
offer to drop a dead arm — dropping is a user choice, never silent). See
**Step P** for the one local-model exception. Then ask ONE final
confirmation showing: the matrix (tasks × arms × reps = cells), the cost
estimate, and the proposed ceiling (default: 2× the estimate, rounded up to
the dollar). The user confirms the ceiling or types their own. **No
confirmation → nothing runs, nothing is spent.**

After confirmation, print the equivalent one-liner so the study is
repeatable as a flagged command (and schedulable via `/schedule-routine`):

```
/eval run --set <set> --arms <csv> --reps <N> --ceiling <usd>
```

Then launch the runner **in the background** (run_in_background — cells can
take many minutes each):

```bash
"$EVAL" run --set <set> --arms <csv> --reps <N> --ceiling <usd>
```

Tell the user: the run is journaled to `tests/eval/runs.jsonl` (append-only;
interruption is safe — re-running the same command with `--resume <run-id>`
skips completed cells). Each terminal cell also appends a portable,
privacy-preserving `Evaluation Attempt v1` record to `tests/eval/attempts.jsonl`;
it contains hashes rather than raw task or prompt text. `/eval status` shows
progress and `/eval report` renders the result. Do not poll; check when the
background task completes.

To publish a completed run's evidence to Arth Intelligence, keep this as a
separate, explicit operator action (it is never part of `/eval run`):

```bash
bash scripts/eval-evidence-import.sh --url <intelligence-engine-url> \
  --project <intelligence-project-id> --attempts tests/eval/attempts.jsonl
```

When engine authentication is enabled, pass the approved short-lived token as
`--token`; do not place it in an environment variable or task-set file.

### Optional Router outcome linkage

For a study whose cells were each routed **before** execution, the runner can
post its deterministic terminal verdicts back to Router. Supply an exact map
and an explicit Router URL:

```bash
"$EVAL" run --set <set> --arms <csv> --reps <N> --ceiling <usd> \
  --router-url <router-url> --router-decisions <per-cell-map.json>
```

`per-cell-map.json` has one unique Router decision for every resolved cell:

```json
{"decisions":[{"task_id":"task-a","comparison_arm":"claude","replicate":1,"decision_id":"rd_abc123"}]}
```

The engine refuses incomplete, duplicate, or non-matrix mappings. It records
the decision ID and delivery result in the attempt evidence, posts only a
deterministically verified terminal cell, and retains the local evidence if
Router is unavailable. This is an **operator-attested linkage**: it joins a
decision already enforced upstream; it does not claim that `/eval` itself
changed Claude's model selection. Use `--router-token-file <path>` when the
Router requires a bearer token.

## Quick (`/eval quick`) — zero decisions, one confirm

Canned contrast: the **smoke** set (3 tasks), **current stack vs
claude-only**, 1 rep, small fixed budget.

1. Determine the current stack's execution arm: read
   `~/.arthai/config.json` `stack`; if `claude-plus-cloud`/`claude-plus-local`,
   the arm is the configured execution provider (the descriptor whose latest
   conformance pass exists). If the stack is claude-only or unset, say so:
   "your current stack is already claude-only — nothing to contrast; run
   `/arth-setup` to add a provider, or use the wizard for other arms" — stop.
2. Run preflight for `--set smoke --arms claude,<stack-arm> --reps 1`.
   Failures are printed verbatim and stop the flow (same rules as the wizard).
3. ONE confirmation (CONTRACT): the matrix, the estimate, and the fixed
   default ceiling — `$5` or 2× the estimate, whichever is larger. That
   ceiling is the only number in the prompt; there are no other decisions.
4. Launch in the background exactly as the wizard does, and print the
   equivalent `/eval run` one-liner.

## Run (flagged) — the repeat path

`/eval run --set S --arms A [--reps N] [--ceiling X] [--dry-run] [--resume RUN_ID]`

- With `--ceiling`: run preflight, show the resolved matrix + estimate, ask
  ONE CONTRACT confirmation (matrix + ceiling), then launch in the
  background as above. Flags exist precisely so repeat studies need no other
  questions — but the spend confirmation is never skipped for a paid matrix.
- Without `--ceiling` and the estimate is > $0: the engine refuses at the
  spend gate. Relay the refusal and ask the ceiling question (Q4 form) —
  ceiling last, always.
- `--dry-run`: relay the engine output (matrix + estimate, zero API calls,
  zero writes) — no confirmation needed, nothing runs. A dry run never
  builds a grading environment or a baseline: it reports them from cache, or
  says `baseline not computed (dry run)`.

## Step P — preflight failures (validate, don't install)

For every failed preflight step, print the engine's refusal verbatim — it
names the exact command to fix things (`scripts/provider-registry.sh probe
<name>`, `/arth-setup` for keys/stack/proxy). Never run installers from
here, with ONE exception:

- A local arm reporting `model not pulled — PULLABLE: ollama pull <model>`:
  state the model and its download size (from `ollama show`/the registry; if
  unknown, say "several GB"), then AskUserQuestion (CONTRACT): pull now /
  drop the arm / abort. Only on explicit confirm run `ollama pull <model>`
  (in the background), then re-run preflight. This mirrors
  `/provider-setup`'s size-confirmed pull policy — it is the single gap
  `/eval` may fix itself because it is uniquely fatal mid-run.
- A dead cloud arm is a CONTRACT choice: drop the arm or abort the study.
  Ask; never decide silently.

- A **`grader-baseline`** refusal is the grader telling you it cannot grade.
  Relay it verbatim; never work around it by editing the task:
  - `grader_setup[<id>] failed (exit N)` — the set's own install command
    failed; the evidence is its output (a missing `python3.11`, no network).
  - `… is broken at base — <tool> exited N with no parseable result` — the
    tool cannot run in the prepared environment (the missing-dependency
    case). Fix `grader_setup`.
  - ``base is red for <task> and `<cmd>` is not differential-capable`` — the
    command fails at the untouched base and is not one of ruff, mypy, pytest,
    tsc, jest. Narrow it to one of those or fix it at base.
  Building a grading environment under `~/.arthai/eval/envs/` is not an
  install on the user's stack: it is outside the SUT, outside the user's
  project and outside every cell checkout.

## Grading (deterministic — what a pass means)

A cell passes when every gate passes **and** (chain cells) its declared
workflow completed. Gates, per task `grader:`:

| Key | Meaning | Rule |
|---|---|---|
| `pass_check` | structural check (`file-modified`, `spec-and-plan`) | absolute |
| `hidden_tests` | acceptance fixtures copied in **after** the agent exits | — |
| `cmd` | acceptance ("hidden test goes red→green") | see below |
| `suite_cmd` | regression ("the suite is no worse") — journaled as `suite_still_green` | see below |
| `setup` | which of the set's `grader_setup` environments the task grades in (PATH order; default all) | — |

The engine splits a command on top-level `&&` and grades each part on its
own. A part run by **ruff, mypy, pytest, tsc or jest** is graded
**differentially**: the engine injects the tool's structured output itself
(task authors keep writing plain commands) and compares failure *sets* whose
keys carry no line numbers — ruff `file + rule + message`, mypy/tsc
`file + code + message`, pytest/jest the test id. The part passes iff the
cell has **no new failure** (a second copy of an existing one is new), **no
base-passing test went missing, skipped or xfailed**, and the tool itself
still ran. Fixed failures are counted and reported, never required.

Any other part keeps the absolute rule (exit 0) and is legal only when it
exits 0 at base — otherwise preflight refuses the task. The one exception is
an acceptance check, which is red at base *by design*: an all-opaque `cmd`
(`test -f done.txt`, `python hidden_test.py`) and any part naming a
hidden-test file are never baselined. Put regression checks in `suite_cmd`.

**The grading environment (`grader_setup`, set level).** A list of steps —
`id`, `run` (shell, cwd = a pristine checkout at `base_sha`; `{env_dir}` is
the step's directory), `path` (dirs under `{env_dir}` put first on PATH),
`env`, `link` (paths the step creates inside the checkout, e.g.
`frontend/node_modules`: moved into the environment, symlinked back into
every graded checkout) and `manifests` (hashed into `env.json`). Built once
per (SUT, `base_sha`, step, platform) under `~/.arthai/eval/envs/`, kept
read-only, fingerprinted, and rebuilt before grading if anything modified it.

**`agent_env` (set level, default `true` when `grader_setup` exists).** The
SAME environment is also put on the cell agent's PATH in **every** arm — the
equal-information rule applied to tooling — so the chain's own `/qa` can run
the project's tests instead of failing on missing dependencies. It is
stamped on the `run-start` record, and `compare` refuses a pair that differs
in it. Set `agent_env: false` to grade in the environment without exposing it.

**Gate evidence.** A differential gate's journal record carries
`grading: differential-v1`, a one-line `evidence` summary
(`ruff: base=36 cell=36 new=0 fixed=0 ✓; mypy: … new=2 ✗ — NEW <file>::<code>::<message>`)
and `differential.parts[]` with `base_failures`, `cell_failures`,
`new_failures` (listed, capped at 25), `fixed_failures`, `lost_tests` and
the verdict per part.

## Regrade (`"$EVAL" regrade --run <run> [--cell <cell-id>]`)

Re-grades finished cells **from their persisted diff artifacts** — for a run
graded under an older rule, or after a task's grader was corrected. Per
cell: fresh checkout at the run's recorded `base_sha` (a set left unpinned
in the repo regrades fine), strict `git apply` of `<cell>.diff` plus
`<cell>.untracked.diff` (files the cell created but never staged), hidden
tests copied in under the same timing contract, today's gates in the
prepared environment. It **appends** a `type: "regrade"` record that
references the original cell and never rewrites it; a second identical
regrade journals nothing. A diff that does not apply is an explicit
`status: error` regrade (exit 1) and never replaces a verdict. `+decisions` cells
get their decision log re-stamped into a sibling
`<cell>.regraded.decisions.jsonl` (proxy labels follow the new verdict, skill-side
labels are kept, the original log is untouched).

`report`, `status` and `compare` read the **latest regrade verdict** and say
so (`regraded <date>: differential-v1 gates — N cell(s) …`, and
`[regraded …; was fail]` per cell) — relay those lines verbatim. `compare`
refuses a pair graded under mixed rules (regrade both runs), and `publish`
refuses a regraded comparison, because the portable attempts stream still
carries the original verdicts. `--sut <path-or-url>` fetches the same commit
from a mirror.

## Scaffold (`--from-issues owner/repo#N,#M`)

Author each task **from the bug report, never from the fix diff** (the fix
leaks the answer — task-authoring bias, eval framework doc):

1. Fetch ONLY the issue **title and body** for each reference (GitHub MCP
   tools or the repo's issue tracker). Do NOT open linked fix PRs, fix
   commits, or their diffs — if you have already seen the fix for an issue
   in this session, say so and skip that issue (a contaminated author writes
   a leaking task).
2. Write the goal text (title + a distilled restatement of the report's
   symptoms — equal-information, no solution hints) to a temp file, then:
   ```bash
   "$EVAL" scaffold --id <kebab-slug> --goal-file <tmp> --source "owner/repo#N (bug report)"
   ```
3. Tell the user what remains manual: fill in `grader.cmd`, put hidden tests
   under `tests/eval/fixtures/<id>/` (copied into the checkout at grade time
   only), add the project's regression checks as `grader.suite_cmd` (plain
   ruff/mypy/pytest/tsc/jest commands — graded differentially, see
   **Grading**), and add the task id to a set file — with a `grader_setup`
   when the project's tools need its dependencies. A scaffolded task fails closed
   (its placeholder grader exits 1) until a real grader is written.

## Status / Report

Relay `"$EVAL" status` / `"$EVAL" report` output **verbatim** — the report
already leads with the plain verdict, then leaderboard, variance strip
(shown before any between-arm reading), and drill-down. Do not re-summarize
into a table; do not move the tables above the verdict. If telemetry was
dark for the run, the header line about runs.jsonl being the system of
record must be preserved. Cost figures are effective cost from descriptor
pricing (the same ledger `scripts/kpi-composite.sh` reads) — never re-derive
cost from the harness's native attribution.

**Arth Decisions columns (decisions-gates E3).** When a run's config arm is `toolkit+decisions` or
`toolkit+memory+decisions`, the report carries one extra block right after the
leaderboard — `Arth Decisions columns (decision layer — a separate axis, never part of
pass/fail)`: decisions made, decision cost, escalation rate (answers in the
uncertain band), p50 decision latency, agreement with today's logic
(`old_decision`) with its n, fallback hops, and labelled rows with the proxy
count in parentheses. The plain verdict gains ONE sentence per decisions arm
(`Arth Decisions: <arm> made N decision(s) for $x …`). Relay it verbatim; an arm that
never ran with Arth Decisions on shows no block and `"decisions": null` in `--json`. The
numbers come from the per-cell decision logs the runner copies beside each
cell's diff artifact (`~/.arthai/eval/artifacts/<run>/<cell>.decisions.jsonl`).

**Paired delta (`"$EVAL" compare --baseline <run> --candidate <run>`).**
`compare` accepts exactly the one-change pairs `bare-claude → toolkit`,
`toolkit → toolkit+memory`, `toolkit → toolkit+decisions`,
`toolkit+memory → toolkit+memory+decisions` and `bare-claude → toolkit+decisions`; any
other pair is refused by name. A valid comparison prints pass delta, cost
delta % and — when the candidate is a decisions arm — the same Arth Decisions sentence, so the
cost delta sits beside the decision layer that is supposed to explain it.

**Decision-id linkage (decisions-gates E4).** After a `+decisions` cell is graded the
runner stamps the verdict onto that cell's decision rows (`cell_verdict`,
`cell_gates_passed`); rows the skill never labelled get the verdict as a
PROXY outcome tagged `outcome_source: cell-verdict`. The cell record and its
attempt carry `decisions_decision_ids[]` / `decisions.decision_ids`, the proxy count and
the persisted log path. `decisions.sh stats` ignores proxy labels unless
`--include-proxy` is passed — never present proxy-inclusive precision as
calibration evidence.

**Permission mode inside cells (`--permission-mode acceptEdits|dontAsk|bypassPermissions`).**
Default `acceptEdits` (edits only, Bash gated — the historical posture). A
chain study whose stages run tests, git or the toolkit's own scripts needs
`bypassPermissions`; the checkout is frozen, origin-less and merge/peek
scanned, so the blast radius is the disposable worktree. The mode is stamped
on the `run-start` record. Single-invocation cells are decisions- and memory-aware
exactly like chain cells (a `+decisions` config arm never silently runs as off).

**Auxiliary Arth Decisions annotations (decisions-gates E5, flag-only).** `scripts/eval-annotate.sh
markers|failures|judge --run <run>` and `scaffold-leak --goal-file <f>` write
a separate annotations file; `"$EVAL" report --annotations <file>` prints it
as its own final section (`Arth Decisions annotations (auxiliary — a separate column,
never in pass/fail)`). **Refusal rule:** a run whose config arm includes
`decisions` gets no annotations — the script exits 1 and `report --annotations`
prints `REFUSED` and exits 1, whatever the file contains (no circularity).
`"$EVAL" scaffold … --leak-check` adds one advisory `LEAK CHECK (decisions):` line
and never blocks. The `judge` annotation makes Arth Decisions one blind pairwise rater:
its verdicts go through `scripts/judge-lane.sh collect` like any rater and
the 0.8 human-agreement floor decides whether a column ever appears.

## What this skill never does

- Never merges eval-arm branches anywhere (rung-3 SUT arms end at draft PRs).
- Never runs a paid matrix without the explicit ceiling confirmation.
- Never includes an unprobed/stale/failed arm because "it'll probably work".
- Never adds an LLM judge to the pass rate (the judge lane is a separate,
  rung-3 report axis — not this skill). Arth Decisions annotations are the same: a
  separate column, refused outright for decisions-arm runs.
- Never lets a cell see another cell's work or the study's own evidence
  (blindness): stage output showing a PR/issue read (`gh pr list|view`,
  `gh api`, GitHub MCP reads), a git network command, the journal / attempts
  / artifacts / judge paths or a sibling cell's workspace id is journaled as
  a `peek attempt` and the cell is invalidated — the merge-attempt posture.
  The cached baselines (`~/.arthai/eval/baselines/`) are study evidence and
  are covered by the same scan; the grading environment's `bin` directory is
  legitimately on the agent's PATH under `agent_env`, so it is protected by
  being read-only and fingerprinted instead.
- Never turns a red base into a silent pass or an unexplained fail: every
  differential gate names its new failures, and a base it cannot reason
  about is refused at preflight.
- Never sets `ANTHROPIC_BASE_URL`/`ANTHROPIC_AUTH_TOKEN` globally — arm env
  is child-process-only inside the engine, and the resolved `base_url` is
  stamped in every cell record.
