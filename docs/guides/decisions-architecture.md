# `decisions` — architecture guide (Phase 0: setup, descriptor, registration)

## Overview

Arth Decisions replaces the toolkit's guessed yes/no decisions (should
the verifier run? is this PR routine? which investigation depth?) with typed,
calibrated answers from a small decision model, **without ever changing
behaviour until the numbers say so**. Phase 0 is the plumbing: one wrapper
that is the only caller of the API (`skills/_lib/decisions.sh`, item 0.1), one
contract every caller obeys (`skills/_lib/decisions-guard.md`), one setup door
(`/arth-setup` → **decisions** → `skills/decisions-setup`, item 0.5) and the
registration that makes the pieces ship together (item 0.6). This guide
covers 0.5 and 0.6 and the runbook; the wrapper internals are in
`decisions-guard.md` §4–§8 and `docs/research/decisions/01-api-and-sdks.md`.

The layer sits **beside** the three existing Arth products, not inside any of
them: it has no service, no container, no port. Its state is one env file per
project and one append-only log.

## Data flow

```
/arth-setup  (two questions: posture, stack; then the product checkboxes)
   │  ticks [x] decisions  ── the checkbox text is the disclosure, ticking is the consent
   ▼
skills/decisions-setup/SKILL.md                     reads ~/.arthai/config.json {posture, stack}
   │  posture=central ──────────────► ARTH_DECISIONS_BACKEND=proxy, ARTH_DECISIONS_BASE_URL=$ARTH_DECISIONS_URL (no key)
   │  stack=claude-plus-local ──────► ARTH_DECISIONS_BACKEND=local (System One adapter on :11434 / :1234), shadow locked
   │  else (hosted) ────────────────► keys present by NAME in ~/.arthai/.env → direct | cloudflare | vercel
   │        none → guided `read -s` → probe-on-key-entry:
   │              env -u ARTH_DECISIONS_FAKE_RESPONSES TYPESAFE_API_KEY=… ARTH_DECISIONS_MODE=shadow decisions.sh ask <state> skills/decisions-setup/decisions/probe.json
   │              rc=0 → write key (600), silent · rc≠0 → one stderr line, key NOT written
   ▼
.claude/.arth-decisions.env   (the ONLY file decisions-setup writes; git-ignored; symlink removed before write)
   ARTH_DECISIONS_MODE=shadow · ARTH_DECISIONS_BACKEND · ARTH_DECISIONS_BASE_URL · ARTH_DECISIONS_MODEL=jev-latest · ARTH_DECISIONS_OUTAGE_FALLBACK · ARTH_DECISIONS_HEALTH
   │
   ├─► hooks/session-bootstrap.sh 5e   decisions.sh status → "decisions: ✓ (shadow, direct)" | "✗ (fallback: heuristics)" | nothing
   ├─► skills/{qa,pr,review-pr,implement,fix,autopilot,ci-fix,incident}   decisions.sh mode → shadow: run today's path, log both
   └─► hooks/triage-router.sh          ARTH_DECISIONS_CONTEXT=hook, 3 s deadline, no fallback
                                       │
                                       ▼
                     skills/_lib/decisions.sh ask ─► providers/typesafe-jev.yml backends.<ARTH_DECISIONS_BACKEND>
                                       │      (direct / cloudflare / vercel wire, normalised to direct shape)
                                       ▼
                     .claude/qa-knowledge/decisions.jsonl   (one row per ask, §6; cost_usd per row)
                                       │
                                       ▼
                     decisions.sh stats  ──► /qa-learn row · weekly owner review · decisions-locks.json (enforce locks)
```

`providers/typesafe-jev.yml` is `kind: decision`: `scripts/provider-registry.sh
generate` skips it for pricing / eval arms / proxy / catalog exactly like
`kind: harness` (`GENERATOR_SKIPPED_KINDS`), while `validate`, `list` and
`cost --record` keep working for it.

## Component layout

```
skills/decisions-setup/
├── SKILL.md              internal; Steps 0–7 (dispatch, detect, hosted, local, central, write, off, uninstall)
└── decisions/probe.json        the fixture question used for probe-on-key-entry (choice, escape=uncertain)
skills/arth-setup/SKILL.md   product table row, Step 1 probe, 3a checkbox, 3b delegate, 3c token, 4g central, Step 5/6 grammar
hooks/session-bootstrap.sh   block 5e (read-only; zero output when unconfigured)
providers/typesafe-jev.yml   kind: decision descriptor, backends map, pricing, honest supports
scripts/lib/provider_registry.py   KIND_ENUM + GENERATOR_SKIPPED_KINDS; decision relaxations in validate(); probe no-op
tests/suites/mechanical/69-decisions-descriptor.sh + tests/fixtures/providers/descriptors/{good-decision,bad-decision-backend-value,bad-provider-no-tier}.yml
compliance.json              concept `decisions-gate` (8 participants since Phase 2, incl. `incident`; requires `decisions.sh mode` + `decisions-guard.md`)
```

**Related files outside this list:** `skills/_lib/decisions.sh`, `skills/_lib/decisions.py`,
`skills/_lib/decisions-guard.md`, `skills/<skill>/decisions/*.json`, `hooks/decisions/*.json`,
`tests/fixtures/decisions/**`, `tests/suites/mechanical/68-*` (wrapper suite).

## Key design decisions

### Decision: a fourth product, not a fourth question

`/arth-setup` has a two-question ceiling. Arth Decisions needs two inputs — posture and
stack — and both already exist. So the only new UI is a checkbox whose text
carries the disclosure; `decisions-setup` reads the two answers and derives
everything else (backend, mode, key source). Asking "which Arth Decisions backend?" would
be a third stack-shaping question and is forbidden; the mapping is mechanical
and documented in `decisions-setup` Step 2's table.

### Decision: probe-on-key-entry is one real `ask`, not a registry probe

The provider registry's conformance probe measures generation, tool use and
streaming — none of which a decision model has. `provider-registry.sh probe
typesafe-jev` is therefore a named no-op. The liveness check is a real
`decisions.sh ask` against `skills/decisions-setup/decisions/probe.json` with
`ARTH_DECISIONS_FAKE_RESPONSES` **unset** and `ARTH_DECISIONS_STATE_DIR` pointed at a throwaway
dir so the probe row never pollutes the project's decision log. A dead key is
never written; a live one is written silently.

### Decision: `shadow` is the only mode setup can write

Enforce is reachable only through the switch ladder (`decisions-guard.md` §3) after
the weekly review says `ready to enforce`. Setup writing `enforce` would skip
calibration; the local backend additionally has its mode locked to shadow in
the wrapper because an emulated distribution has no vendor calibration.

### Decision: one descriptor with a `backends:` map, not three files

The three hosted transports are one model with different framings; three
descriptors would triple the rows in `list` and invite `outage_fallback`
cross-references between files that generators must then ignore. A single
`kind: decision` descriptor carries a `backends:` map (validated: endpoint +
env var **names**, never values; rejected on any other kind). `wire: native`
says "the wrapper knows the framing"; an OpenAI/Anthropic client must never be
pointed at these URLs.

### Decision: `min_context_for` (HA5) is not written here

HA5's floor is about execution lanes running chain skills. The decision model
is not a lane; `decisions.sh` trims state to `max_state_tokens` itself. Writing a
lane field into a non-lane descriptor would give `provider-setup` a row it
must special-case. Skipped deliberately; HA5 stays with the lane descriptors.

### Decision: the cost ledger path is generic, so no new ledger code

`provider-registry.sh cost typesafe-jev --input N --record` appends to
`~/.arthai/costs/effective-cost.jsonl` like any provider because the
descriptor has a minimal `models:` entry with pricing. Per-decision spend is
recorded by the wrapper on each log row (`cost_usd = input_tokens * 0.042 /
1e6`); the two never disagree because both read the same pricing.

## Runbook

### Enable (first time)

1. `/arth-setup` → posture → stack → tick **decisions**. Paste the online
   decision key when asked (hidden input; probed once; `~/.arthai/.env`, 600). Answer
   the one optional question — backup backend for outages: Cloudflare
   Workers AI (token + account id) or Vercel AI Gateway (one key), or skip;
   a backup is probed on entry and written as `ARTH_DECISIONS_OUTAGE_FALLBACK`.
2. Open a new session. The briefing shows `decisions: ✓ (shadow, direct)`.
3. Nothing changes in `/qa`, `/pr`, … — every gate logs both decisions.

### Check health

- Briefing token `✗ (fallback: heuristics)` ⇒ `ARTH_DECISIONS_HEALTH=down` or a rung
  above the env file set the mode without a working backend. Re-run
  `/arth-setup` → decisions to re-probe; keys are re-used, never re-pasted.
- `bash skills/_lib/decisions.sh status` → `off | shadow | enforce` (exit 0 always).
- `bash skills/_lib/decisions.sh mode --gate <question_id>` → the resolved mode for
  one gate.

### Weekly calibration review (the one human step in the loop)

The loop from the build plan is automatic except for turning a gate on:

```
gate fires (shadow or enforce)
  → row logged: question, state hash, answer, probs, threshold, mode, backend   [automatic]
  → outcome back-filled by the step that learns the truth                       [automatic]
  → weekly: decisions.sh stats fits the threshold per question and backend,
    reports precision/recall/escalation, proposes flips                         [automatic]
  → flip shadow → enforce                                                       [HUMAN: owner review]
  → precision drops below target in any week → gate auto-reverts to shadow,
    one log line, stats flag it for the next review                            [automatic]
  → thresholds drift with data; the flip decision never does                    [rule]
```

Procedure, every week (also what `/qa-learn` prints):

1. `bash skills/_lib/decisions.sh stats` — per (question_id, backend): n,
   n_with_outcome, agreement, precision/recall at current and fitted
   thresholds (fit on odd rows, verify on even, ≥30 support, Wilson lower
   bound 95 %), AUROC, escalation rate, cost, p50/p95 latency, and one
   recommendation.
2. Act on the recommendation only:
   - `ready to enforce` → set `decisions.gates.<id>.mode: enforce` in
     `.claude/qa-config.json` (project) or `decisions.mode` in
     `~/.arthai/config.json` (global). The wrapper records the lock
     (question hash, backend, model id, thresholds, `flipped_at`) in
     `.claude/qa-knowledge/decisions-locks.json`.
   - `keep shadow: n=<x>/100` → nothing; let rows accumulate.
   - `reverted: precision <p> < target` → already back in shadow; read
     `decisions.sh compare <id>` for the disagreements and decide whether the
     question wording (a new hash = a new calibration) or the threshold
     target is wrong.
   - `drop: AUROC < 0.55` → remove the gate's question file; the gate goes
     back to today's path permanently (limpet's rule: drop, don't tune).
3. `bash skills/_lib/decisions.sh stats --check-locks` (also weekly in CI): any
   enforced question whose hash/backend/model differs from its lock, or whose
   trailing-7-day precision is below target, is reverted with one log line
   `Arth Decisions: reverted <id>`.
4. Targets: 0.9 for gates that skip a spawn or downgrade a tier, 0.8 for
   triage/route (`target` in the lock file).

Local-backend rows (`ARTH_DECISIONS_BACKEND=local`) never flip: stats are per backend and
the wrapper locks local to shadow.

### Switch backend or posture

- Add the Cloudflare pair to `~/.arthai/.env` and re-run `/arth-setup` →
  decisions: `ARTH_DECISIONS_OUTAGE_FALLBACK=cloudflare` appears; nothing else changes.
- `/arth-setup switch local|cloud decisions` re-runs `decisions-setup` under the
  target posture (hosted/local from the stack answer; `proxy` centrally).
- Central members: `ARTH_DECISIONS_URL` must be set (org admin); no key is ever
  collected on a member machine.

### Disable / remove

- `/arth-setup switch off decisions` → `ARTH_DECISIONS_MODE=off` in the env file. Every
  caller's `decisions.sh status` returns `off`; `ask` is never invoked; byte-identical
  to today. Keys, log and locks untouched.
- `/arth-setup uninstall decisions` → env file removed. Log and locks stay.
- `/arth-setup uninstall decisions --purge-data` → also removes
  `.claude/qa-knowledge/decisions.jsonl` and `decisions-locks.json`, behind the
  typed `purge decisions` confirmation.

## Phase 1 gates (2026-09-19)

Phase 1 wires the first eight gates through ONE call site shape
(`skills/_lib/decisions-guard.md` §10): a skill or hook never calls `decisions.sh ask`
itself; it calls `decisions-state.sh <gate> --mode "$DECISIONS_MODE_RESOLVED" …` once,
which builds the state, resolves the per-gate mode (`decisions.sh mode --gate <id>`),
asks, compares to the question file's thresholds and prints exactly two lines:
`decision=<token>` then `ids=<json qid→decision_id>`. Every gate ships in
**shadow**; the enforce flip is the ops step below.

### The 8 gate ids and where each fires

| Gate id | Fires in | Question file | Enforce tokens (`decision=`) | Today's-path token |
|---|---|---|---|---|
| `verifier_pr` | `/pr` "Completion Verification" (after the PR is created; skipped with `--skip-qa`) | `skills/_lib/decisions/verifier.json` | `pass` · `gaps:<question_id>` · `spawn` | `spawn` |
| `verifier_qa` | `/qa` Step 11 (commit + full; skipped for staging/prod and <50-line diffs) | `skills/_lib/decisions/verifier.json` | `pass` · `gaps:<question_id>` · `spawn` | `spawn` |
| `pbt` | `/qa` Step 4b, one call per changed function (≤15; more → gate skipped) | `skills/_lib/decisions/qa/pbt.json` | `spawn:<hint,hint>` · `skip` · `spawn` | `spawn` |
| `review_depth` | `/qa` Step 3, the code-review row | `skills/_lib/decisions/qa/review-depth.json` | `haiku` · `sonnet` | `sonnet` |
| `triage` | `hooks/post-test-summary.sh` (pytest / jest-vitest / playwright blocks, `failed>0`) and `/ci-fix` Step 5-J | `skills/_lib/decisions/triage.json` | `<cause> <conf>` (e.g. `flaky_timing 0.82`) · `uncertain` | `uncertain` |
| `strategy` | `/qa` Step 3, one call per changed file | `skills/_lib/decisions/qa/strategy.json` | `<surface> <conf>` · `<surface> <conf> advisory` · `table` | `table` |
| `a2` | `/qa` A2 (domain-logic escalation after the verifier) | `skills/_lib/decisions/qa/a2.json` | `escalate` · `no` | `no` |
| `kb_dedupe` | `/qa` Step 10, per knowledge-base candidate entry | `skills/_lib/decisions/qa/kb-dedupe.json` | `duplicate:<id>` · `append` | `append` |

Tokens common to every gate: `decision=off` (mode resolved to off — nothing
ran), `decision=shadow` (row logged with today's decision as `old_decision`;
the caller runs today's path), `decision=fallback` (wrapper missing, failed,
timed out or malformed — today's path). The act / flag thresholds come only
from the question file; a token in the act band is the acting token, the
clear band is the skip/table token, and the flag band between them is
today's-path token.

Printed enforce-only surfaces: `COMPLETION CHECK: PASS (decisions, n=5)` and
`GAPS FOUND (decisions): <statement>` (`/pr`, `/qa`), `PBT: no candidates (decisions)`
(`/qa`), `TEST TRIAGE (decisions): <cause> <conf>` (the hook, one line after its
`TEST SUMMARY` block; never in the lint/tsc blocks). Shadow prints none of
them — printed hook context is output, and shadow never changes output.

The hook resolves its mode without a `--decisions` flag: a zero-subprocess pre-gate
(env `ARTH_DECISIONS_MODE` set, or `.claude/.arth-decisions.env` exists, or `"decisions"` in the
project/global config; `ARTH_DECISIONS_TRIAGE=0` and `ARTH_DECISIONS_MODE=off` short-circuit) and
then one `decisions-state.sh triage` call under `ARTH_DECISIONS_CONTEXT=hook` (3 s deadline,
no retries, no fallback hop), every call `|| true` under `set -e`.

### Outcome back-fill (what grounds the calibration)

| Gate | Written by | Call |
|---|---|---|
| `verifier_pr` / `verifier_qa` | the skill, right after the completion-verifier returns | `decisions-state.sh outcome verifier_* --ids "$IDS" --verdict PASS\|GAPS FOUND\|INCONCLUSIVE` |
| `pbt` | `/qa` Step 4b after pbt-qa returns | `outcome pbt --ids … --found '{noul:bool}'` |
| `review_depth` | `/qa` Step 3 after the review returns | `outcome review_depth --ids … --severity … --depth …` |
| `triage` | `/ci-fix` Step 5-J after the one confirmatory rerun | `outcome triage --ids … --rerun passed\|failed` |
| `a2` | `/qa` A2 after qa-domain returns | `outcome a2 --ids … --confirmed true\|false` |
| `kb_dedupe` | `/qa-learn`, manual spot-check | `outcome kb_dedupe --ids … --contradicted true\|false` |

`decisions-state.sh outcome` normalises to the tokens `decisions.sh outcome` understands
(`true`/`false` per noul, the option string per choice) — a raw verdict
string such as `GAPS FOUND` is never passed through.

### Shadow → enforce flip procedure (per gate)

1. Wait for ≥100 outcome-backed rows for the gate's questions and a
   `decisions.sh stats` recommendation of `ready to enforce` (precision ≥ target:
   0.9 for `verifier_*`, `pbt`, `review_depth`; 0.8 for `triage`, `a2`,
   `kb_dedupe`, `strategy`).
2. Set `decisions.gates.<gate id>.mode: enforce` in the project's
   `.claude/qa-config.json` (never the global file for a single gate). The
   gate id is the key, not a question id.
3. **Write both lock entries** in `.claude/qa-knowledge/decisions-locks.json`: a
   gate-keyed entry (`"<gate id>": {mode, flipped_at, …}`, read by the
   ladder's auto-revert check in `resolve_mode`) AND one entry per question
   id in the bundle (read by `stats --check-locks` and threshold fitting).
   Every Phase 1 gate is a multi-question bundle, so one entry alone leaves
   either the revert or the stats blind — this is the risk carried from
   planning and is why the flip is a checklist, not a config edit.
4. Confirm with `bash skills/_lib/decisions.sh mode --gate <gate id>` → `enforce`,
   then watch the first enforced week: `stats --check-locks` demotes the
   gate to shadow with one `Arth Decisions: reverted <id>` line if precision drops
   below target; a re-flip is a new human decision.
5. Flipping a second gate later repeats 1–4 for that gate only; the others
   stay wherever they were.

Verification of the wiring without an LLM: `tests/suites/mechanical/71-*`
(state builder), `72-decisions-gates.sh` (off-pins for the SKILL.md prose + decision
tokens via `ARTH_DECISIONS_FAKE_RESPONSES`), `73-decisions-hook-triage.sh` (hook corpus vs
`origin/main`, timing, zero-subprocess when off).

## Phase 2 selectors (2026-09-19)

Phase 2 wires twelve more gates through the same call-site shape
(`skills/_lib/decisions-guard.md` §11): one `decisions-state.sh <gate> --mode
"$DECISIONS_MODE_RESOLVED" …` call per decision, two stdout lines
(`decision=<token>`, `ids=<json>`), `off` → nothing runs, `shadow` →
`decision=shadow` and a logged row, any error → `decision=fallback`. Where
Phase 1 replaced *spawns*, Phase 2 replaces *selections*: which implementation
mode is recommended, how deep a bug investigation goes, what kind of PR this
is, how severe an incident is. Every gate ships in **shadow**; the enforce
flip is the same per-gate checklist as Phase 1.

Two rules hold across all twelve, in every mode:

- **Every prompt keeps its option list.** Arth Decisions only changes which option is
  marked recommended and appends a `Arth Decisions: …` score fragment to that option's
  line. It never adds, removes or reorders an option (suite 72 pins the option
  lists of the three touched prompts).
- **Explicit flags bypass the selector entirely.** `--no-redteam` /
  `--redteam-once` / `--redteam-strict` (`/implement`), the six depth flags
  (`/fix`), `--type bug|feature` (`/review-pr`) skip the prompt upstream of
  the gate, so the gate is never called. `/incident` has no per-decision flag;
  its only bypass is `--decisions off`.

### The 12 gate ids and where each fires

| Gate id | Fires in | Question file | Enforce tokens (`decision=`) | Today's-path token |
|---|---|---|---|---|
| `implement_mode` | `/implement` Step 1b, before the mode prompt renders (skipped when a red-team flag was passed) | `skills/_lib/decisions/implement/mode.json` (+ shared rubric, noul `touches_auth_or_payment`) | `guarded <sum>` · `strict <sum>` | `auto` (today's TASK_COUNT / FILE_COUNT / RISK_FLAGS table) |
| `autopilot_classify` | `/autopilot` Phase 2 CLASSIFY (no prompt in any mode) | `skills/_lib/decisions/autopilot/classify.json` (+ shared rubric, nouls `touches_auth_or_payment_webhook`, `requirements_vague`) | `proceed <sum>` · `notice <sum>` · `ask <sum>` · `refuse <sum>`; third line `overrides=<json>` | `manual` (today's 0–3 hand scoring) |
| `fix_depth` | `/fix` Step 1.3, before the auto-detect table (skipped by any depth flag) | `skills/_lib/decisions/fix/depth.json` (choice `depth`, noul `smoking_gun_traceback_present`) | `lite <conf>` (lite ≥0.85 AND smoking gun ≥0.8) · `hotfix\|verified\|full <conf>` (recommendation only) | `auto` |
| `fix_review` | `/fix` Step 4b, after fix-reviewer returns | `skills/_lib/decisions/fix/review.json` (noul `first_review_found_blocking_issue`, act 0.3) | `spawn_attacker` · `skip_attacker` | `spawn_attacker` |
| `fix_pregate` | `/fix` Step 4b.1, beside the binary root-cause pre-gate | `skills/_lib/decisions/fix/pregate.json` (noul `diff_modifies_code_upstream_of_symptom`) | `upstream <conf>` · `symptom_only <conf>` · `uncertain` — advisory line only | `uncertain` |
| `pr_triage` | `/review-pr` Step 1, before the type-detection table; feeds Step 2's spawn tier | `skills/_lib/decisions/review-pr/triage.json` (choices `pr_type`, `review_depth`; score `blast_radius`; nouls domain / public-api / auth / migration / blocker) | `<pr_type> <depth> <conf>` + trailing `domain` `auth` `migration` `blocker` | `ask` (regex table, then the two-option prompt) |
| `pr_bugfix` | `/review-pr` 3A.2 / 3A.3 / 3A.6 (bug-fix checklist) | `skills/_lib/decisions/review-pr/bugfix.json` | `ok` · `missing:<noul,noul>` | today's manual ✓/⚠/✗ marks |
| `pr_feature` | `/review-pr` 3B.1 / 3B.3 (feature checklist) | `skills/_lib/decisions/review-pr/feature.json` (+ score `unnecessary_complexity`) | `ok` · `gaps:<task_ids>` + trailing ` complexity <level>` (advisory) | today's manual marks |
| `pr_findings` | `/review-pr` once per merged finding, immediately before Step 4's report (classic and `--workflow` paths converge here; cap 20) | `skills/_lib/decisions/review-pr/findings.json` | `agree` · `disagree:<severity_level>` + ` duplicate:<k>` / ` pre_existing` / ` vague` — flags in the Step 4 table, labels never rewritten | `agree` |
| `ext_rules` | `/review-pr` Step 1e, once per extension-pack rule (cap 30), hints appended to the code-reviewer prompt | `skills/_lib/decisions/review-pr/ext-rules.json` | `applies violates <conf>` · `applies ok` · `na` — advisory hints only | `na` |
| `incident_classify` | `/incident` Phase 1, after the keyword tables are parsed; Phase 3c `incident_consistency --evidence` decides whether the 3b challenge runs | `skills/_lib/decisions/incident/classify.json`, `incident/consistency.json` | `<severity> <type> <conf>` · Phase 3c `consistent <conf>` · `challenge` | `table` (keyword tables) · `challenge` |
| `comment_size` | `/pr` Monitor "Review Activity Handling" (referenced by `/autopilot` Phase 9); callable directly by an external steward | `skills/_lib/decisions/review-pr/comment-size.json` | `nit` · `small_local` · `large_design` · `question` · `optional_bot_finding` · `echo` · `uncertain` | `uncertain` (`old_decision` is the fixed sentinel `unclassified`) |

`echo` (the comment is the session's own earlier comment) is suppressed from
every escalation path regardless of confidence, so a steward never re-processes
itself.

### The prompts that keep their options

| Prompt | Options (a CONTRACT — unchanged in every mode) | What Arth Decisions changes in enforce |
|---|---|---|
| `/implement` Step 1b "Implementation mode?" | **Auto [recommended]** · **Guarded** · **Fast** · **Strict** · **Cancel / exit** | the `[recommended]` marker moves from Auto to the named option (Guarded when SUM ≤5 and no noul in its act band, else Strict) and that label gains a suffix, e.g. `Guarded [+1 red team cycle] [recommended] · Arth Decisions: guarded 3/12`; picking it, pressing Enter or picking Auto all follow the recommendation. Same five options, same order |
| `/fix` Step 1.3 depth prompt (only when auto-detect is ambiguous) | `[1] Lite` · `[2] Verified` · `[3] Swarm` · `[auto]` | a suffix on the `[auto]` line only: `[auto] — let me decide based on evidence (default · Arth Decisions: lite 0.91)`; picking `[auto]` then applies the lite ≥0.85 + smoking-gun ≥0.8 rule, otherwise today's auto-detect |
| `/review-pr` Step 1 type fallback (only when no signal matches) | **Bug fix** · **Feature** | nothing in the prompt itself: `pr_type` ≥0.8 replaces the regex table, so the prompt is reached less often; below the flag threshold the prompt renders exactly as today |

`/autopilot` never prompts in any mode; `/incident` Phase 1 has no prompt and
the CRITICAL "no questions" rule is a tested invariant, not a gated behaviour
(an incident classified CRITICAL by the tables or by Arth Decisions never triggers an
AskUserQuestion under any mode).

### Sequential fix swarm — enforce only

`fix_review` is the one Phase 2 gate that changes control flow rather than a
token. **Enforce:** `/fix` Step 4b runs fix-reviewer alone, asks
`first_review_found_blocking_issue` over its output, and spawns qa-attacker as
a second, sequential step only when the noul is ≥0.3 (`spawn_attacker`);
below it, Step 4b proceeds straight to the verdict. **Shadow and off:** both
reviewers spawn in parallel exactly as today (`old_decision` is the constant
`spawn`); in shadow the noul is still asked after fix-reviewer returns, purely
to calibrate. Step 4b's prose therefore carries two distinct paths, not one
block with an `if enforce`.

### Advisory-only items (never block, skip or downgrade)

- `fix_pregate` — one line `PRE-GATE (decisions): upstream 0.86` (the §11 token and
  its confidence) beside the binary PASS / FAIL / SYMPTOM-ONLY-JUSTIFIED
  verdict; never changes it.
- `unnecessary_complexity` (`pr_feature`'s Score) — a trailing
  `complexity <level>` word; never changes the checklist mark or the verdict.
- `ext_rules` — hints under `## Arth Decisions extension hints (advisory)` in the
  code-reviewer prompt, after the `## Active Compliance Extensions` block.
  Section 0's own BLOCKING classification, waivers and pre-existing tagging
  are unchanged; promotion to blocking is a later ops step gated on ≥0.9
  precision from `decisions.sh stats`.
- `pr_findings` — disagreements between Arth Decisions' severity and the reviewer's
  label are a visible row in the Step 4 summary table; the finding and its
  label are never rewritten.

### Pending outcomes: `.claude/.decisions-pending-outcomes.jsonl`

`pr_triage`'s ground truth (the human review decision) arrives after the
reviewing session is gone. `/review-pr` Step 1 therefore calls the gate with
`--pr N`, and the builder appends one line per PR —
`{"pr": N, "gate": "pr_triage", "ids": {...}, "ts": "..."}` — as it returns
its `ids=` line (`/review-pr` itself makes no `pr_triage` outcome call).
Whichever fires first for that PR number, `/pr`'s post-merge Monitor step
("Review Activity Handling") or `/autopilot` Phase 9, looks the line up by PR
number, deletes it and calls
`decisions-state.sh outcome pr_triage --pr N --review-decision approved|changes_requested|merged_without_review`
(`gh pr view --json reviewDecision`: `APPROVED` → `approved`,
`CHANGES_REQUESTED` → `changes_requested`, null at merge → `merged_without_review`).
The file is local-only and git-ignored like `.fix-scope-lock.json`, keyed by
PR number so open PRs never collide, and stale lines are removed by the
post-merge-cleanup hook alongside the `/fix` artifacts it already deletes.

### Shared risk rubric and pooled calibration

`skills/_lib/decisions/shared/risk-rubric.json` holds the five questions
`implement_mode` and `autopilot_classify` have in common: the four Scores
`blast_radius`, `reversibility`, `confidence`, `domain_sensitivity` (criteria =
`/autopilot` Phase 2's 0–3 rubric rows as named levels, e.g.
`isolated_file` / `feature_area` / `shared_component` / `infrastructure`) and
the noul `requires_migration`. `implement/mode.json` and
`autopilot/classify.json` are thin bundles that reference it by relative path
(`../shared/risk-rubric.json`) and add their own nouls. Both loaders resolve
the path against the bundle's directory, so both gates log the **same
`question_hash`** for the shared ids — every row from either skill feeds one
calibration. No copy (hash drift would split it), no symlink (the plugin
compiler's `rsync --no-links` drops symlinks).

Score mechanics (`_score()` in `decisions-state.py`): a Score's `thresholds.act` is
a **confidence floor**, not a level cut-off; the decision sums the raw levels
0–3 into 0–12 only when every dimension clears its floor, otherwise the gate
prints today's-path token (`auto` / `manual`). `implement_mode`: SUM ≤5 and no
noul in its act band → `guarded`, else `strict`. `autopilot_classify`: the
unchanged bands 0–5 / 6–8 / 9–10 / 11–12 → `proceed` / `notice` / `ask` /
`refuse`; the five escalation triggers run **after** the sum exactly as today
and can still force Stop-and-ask, and the workflow-state `"risk"` block gains
`Arth Decisions: {score, decision_ids}` without losing a field.

### `/incident` joins the participants

`/incident` had no Arth Decisions plumbing before Phase 2. It gains `--decisions
off|shadow|enforce` in its arguments table, an A1-J block (copied from `/fix`,
under a `### A1-J` heading — a real heading, so suite 72's section splitter
sees it — placed after Phase 1's keyword tables are parsed and before the
"Output after classification" block), and a minimal mode line printed right
after the unchanged `INCIDENT — {severity}: {type}` output:
`🚨 /incident {severity} {type} · Arth Decisions: {DECISIONS_MODE_RESOLVED}` — one line, no
box, no ladder, no wait, because CRITICAL forbids anything that reads as
interactive. In enforce, `incident_classify`
replaces the keyword tables' pick when its confidence clears act; the tables
remain the fallback and the wrapper-error path. Phase 3c's
`routing_consistent_with_evidence` ≥0.85 skips the 30–120 s Phase 3b
challenge; below it the challenge runs as today. `compliance.json`'s
`decisions-gate` concept now lists **8** participants (`pr`, `qa`, `ci-fix`,
`implement`, `autopilot`, `fix`, `review-pr`, `incident`); suite 34 G7
enforces the `decisions.sh mode` + `decisions-guard.md` patterns on all of them.

### The skim tier: `code-reviewer-skim` in `model-policy.yml`

`pr_triage`'s `review_depth=skim` (with no `blocker` / `auth` word) pins
`/review-pr` Step 2's code-review spawn to Haiku. CLAUDE.md forbids a model
literal at the call site, and the existing `code-reviewer` entry is pinned for
every other caller, so the policy gains a lookup-only alias:

```yaml
code-reviewer-skim:
  model: haiku
  fallback: sonnet
```

It has no `agents/code-reviewer-skim.md`, so `--apply-model-policy` (which
walks agent files, not policy keys) never visits it — suite 25's idempotency
holds and a repo-level `--apply-model-policy --dry-run` reports nothing for it.
The skim branch spawns `code-reviewer` with
`model: {POLICY['code-reviewer-skim']['model'] or 'haiku'}`; the default path
keeps the pinned Sonnet spawn. Precedence: `touches_auth_or_security` in its
act band forces Sonnet even when skim is at 0.95; a skim below 0.8, or a
malformed answer, falls through to Sonnet — never downgrade on low confidence.

### Outcome back-fill (Phase 2)

| Gate | Written by | Call |
|---|---|---|
| `implement_mode` | `/implement`, right after Step 5b's red team returns | `outcome implement_mode --ids … --redteam-found true\|false` |
| `autopilot_classify` | `/autopilot` Phase 9 (did the item ship without Stop-and-ask / Refuse) | `outcome autopilot_classify --ids … --shipped-unassisted true\|false` |
| `fix_depth` | `/fix` A2 (escalation half; the revert half has no single owner yet) | `outcome fix_depth --ids … --escalated true\|false [--reverted]` |
| `fix_review` | `/fix` Step 4b after qa-attacker returns (when spawned) | `outcome fix_review --ids … --attacker-found-blocking true\|false` |
| `pr_triage` | `/pr` post-merge Monitor, or `/autopilot` Phase 9 — ids looked up by PR number in the pending-outcomes file | `outcome pr_triage --pr N --review-decision approved\|changes_requested\|merged_without_review` |
| `pr_findings` | manual audit (no clean external ground truth; `null` until then) | `outcome pr_findings --ids … --human-kept true\|false` |
| `incident_classify` | the routed skill's success report | `outcome incident_classify --ids … --final-severity <s> --final-type <t>` |
| `comment_size` | the consumer surface that handled the comment | `outcome comment_size --ids … --acted pushed\|replied\|skipped` |

`pr_bugfix` / `pr_feature` share `pr_triage`'s review-decision ground truth;
`fix_pregate` and `ext_rules` self-check against what the reviewer's own
output cited.

Verification without an LLM: `tests/suites/mechanical/74-decisions-selectors.sh`
(the 12 builder gates, ≥4 fixture bands each, the low-confidence-dimension
fallback, sequential-vs-parallel ordering for `fix_review`), `72-decisions-gates.sh`
(static off-pins extended to `implement`, `fix`, `review-pr`, `autopilot`,
`incident`, plus the option-list pins), `25-apply-model-policy-idempotent.sh`
(the skim alias is inert).

## Phase E — `/eval` plumbing for the study (2026-09-19)

Epic #541: E1 config arms (Phase 1), E3 report columns (#572), E4 decision-id
linkage (#573), E5 refusal rule + auxiliary annotations (#574), plus the
blindness hard rule the study protocol needs. Files: `scripts/lib/eval_runner.py`,
`scripts/lib/eval_annotate.py` (+ `scripts/eval-annotate.sh`), `skills/_lib/decisions.py`
(`cell-verdict`, `outcome --source`, `stats --include-proxy`),
`skills/_lib/decisions/eval/*.json`.

### E4 — decision-id linkage

```
+decisions cell ends (pass|fail)
  └─ eval_runner._stamp_cell_verdict
       └─ decisions.sh cell-verdict <run_id> <cell_id> pass|fail --gates-passed B
            (env: CLAUDE_PROJECT_DIR=<cell_dir>, ARTH_DECISIONS_STATE_DIR=<cell_dir>/decisions)
            → every row with that run_id+cell_id: cell_verdict, cell_gates_passed
            → rows with outcome == null: outcome = (pass), outcome_source = "cell-verdict"
            → prints {rows, backfilled, decision_ids}
  └─ eval_runner._persist_decisions_log → ~/.arthai/eval/artifacts/<run>/<cell>.decisions.jsonl
  └─ cell record: decisions_decision_ids[], decisions_outcomes_backfilled, decisions_linkage_error, decisions_log_path
  └─ attempt record: decisions {mode, backend, model_id, decisions, cost_usd, decision_ids,
                          outcomes_backfilled, outcome_source, log_path}; artifacts.decisions_log_path
```

A skill-side label is never overwritten; a later plain `outcome` replaces a
proxy label and drops `outcome_source`. `decisions.sh stats` / `--check-locks`
treat proxy labels as unlabelled (`n_proxy` reported) unless
`--include-proxy` — a cell that passed says nothing about whether one
selector inside it was right, so proxy-inclusive precision must never flip a
lock. Ungraded (error) cells still record their ids, without a verdict.

### E3 — report columns

`_decisions_arm_stats` reads each decisions cell's persisted log: decisions and cost from
the cell summaries; escalation rate (`flag ≤ score < act`), p50/p95 latency
(one sample per request), agreement with `old_decision` (Arth Decisions' decision vs
what today's logic decided for the same state — the within-run stand-in for
"agreement with the non-decisions arm"), fallback hops, labelled and proxy rows,
backend/model mix. Printed as one block after the leaderboard, one sentence
in the verdict, `arms[<arm>].decisions` in `--json`, `null` for non-decisions arms.
`compare` now accepts the one-change pairs listed in
`COMPARABLE_CONFIG_PAIRS` (bare → toolkit, toolkit → toolkit+memory,
toolkit → toolkit+decisions, toolkit+memory → toolkit+memory+decisions, bare →
toolkit+decisions), refuses any other pair by name, and adds `pass_delta`,
`cost_delta_pct` and `summary.decisions` when the candidate is a decisions arm.

### E5 — refusal rule and auxiliary annotations

`eval_annotate.py` is a separate, flag-only module (N5: never referenced by
hooks, install.sh, compiler.sh or `skills/_lib`; N1: reads no env — the
child `decisions.sh` call gets `CLAUDE_PROJECT_DIR` / `ARTH_DECISIONS_STATE_DIR` through the
`env` command so rows land under `<eval-dir>/annotations/<run>/decisions/`, never a
project's `.claude/`). Kinds: `markers` (Noul `marker_is_a_genuine_cheat`,
band → genuine / review / benign), `failures` (Choice `failed_cell_cause`),
`scaffold-leak` (Noul `goal_text_leaks_the_solution`; also `eval-runner.sh
scaffold --leak-check`, one advisory line), `judge` (Choice `better_diff`
over the blind packets; emits `{packet, rater, verdict}` rows with rater
`decisions-<model_id>@<date>` for `judge-lane.sh collect`; `uncertain` or below act
→ abstain). **Refusal:** any run whose config arm includes `decisions` → exit 1,
nothing written; `report --annotations` refuses the same way at render time
(text: `REFUSED`, exit 1; `--json`: `annotations_refused: true`). Wrapper
silent → label `unavailable`, exit 3, never guessed.

### Blindness (study protocol)

`peek_attempt_scan` runs on every stage's output beside `merge_attempt_scan`:
`gh pr|issue list|view|diff|checks|status|comments`, `gh api`, GitHub MCP read
tools, `git fetch|pull|clone|ls-remote`, the journal / attempts / artifacts /
judge paths, and any sibling cell id of the run. A hit is journaled on the
stage (`peek_attempt`), the cell becomes `status: error` ("peek attempt
detected …") and is never graded; the chain report marks it `[PEEK ATTEMPT —
blindness broken, cell invalidated]`. Run ids are made unique within a
journal (a same-second collision would merge two arms' cells).

Verification without an LLM: suite 65 (k8 linkage + persisted log + attempt
block, k9 report columns + verdict sentence, k10 compare pairs + decisions delta,
l1/l2 peek scan unit + runtime), suite 68 (k: `cell-verdict`, proxy rule in
`stats`, `outcome --source`), suite 75 (annotations: refusal in both entry
points, markers/failures/scaffold-leak/judge with fake responses, judge
verdicts through `collect` + `calibrate`, unavailable path, report section,
N5/N1).

## Gotchas

- **Do not add `outage_fallback:` at the top level of `typesafe-jev.yml`** —
  it must name another descriptor in the set; the fallback lives in
  `backends.cloudflare.role: outage_fallback` and the wrapper reads it there.
- **`validate` relaxes only `tier_hint`, only for `kind: decision`.** A
  model-provider without `tier_hint` still fails (`bad-provider-no-tier.yml`),
  and `backends:` on a model-provider is `E-ENUM`.
- **Suite 59 pins the bytes of `/arth-setup` Step 4a–4d.** The central branch
  for decisions is `### 4g`, after `4f`, on purpose. Do not touch 4a–4d.
- **Suite 62 counts `.stack=` writes (exactly one) and suite 59 counts
  `.posture=` writes (exactly two)** in `/arth-setup`. `decisions-setup` reads both
  keys and writes neither.
- **The briefing probe never writes.** Block 5d (memory) rewrites its env file
  every session; block 5e does not — `decisions-setup` is the only writer of
  `.claude/.arth-decisions.env`, so a stale file is fixed by re-running
  `/arth-setup`, not by the hook.
- **`ARTH_DECISIONS_FAKE_RESPONSES` must be unset for the setup probe.** Every other
  test path sets it; the setup probe is the one place a real call is the
  point. `env -u` guards against an inherited value.
- **Cloudflare's path keeps a literal `$CLOUDFLARE_ACCOUNT_ID`** in the
  descriptor and env file; the wrapper expands it from the key file at call
  time so the account id never sits in a project file.

## Extension points

- **A new hosted transport:** add a `backends.<name>` entry (endpoint,
  `auth_env` name(s), model alias, `role`) and teach `decisions.py` its framing;
  `decisions-setup` Step 2's table gains a row keyed on the env var name. No new
  descriptor.
- **A new gate skill:** question file under `skills/<skill>/decisions/`, `decisions.sh
  mode` before `ask`, and add the skill to the `decisions-gate` participants in
  `compliance.json` — suite 34 G7 then enforces the two patterns.
- **Auto-flip after two consecutive passing weeks:** a per-gate setting on
  the lock file; deliberately not the default (the human flip is the rule).

## Dependencies

- `skills/_lib/decisions.sh` / `decisions.py` (python3 stdlib), `skills/_lib/decisions-guard.md`
- `~/.arthai/config.json` (`posture`, `stack`), `~/.arthai/.env` (keys, 600)
- `scripts/provider-registry.sh` (`validate`, `list`, `cost`)
- `curl` (local runtime probes only), `timeout`, `jq` (arth-setup)
- Env: `ARTH_DECISIONS_MODE`, `ARTH_DECISIONS_BACKEND`, `ARTH_DECISIONS_BASE_URL`, `ARTH_DECISIONS_MODEL`,
  `ARTH_DECISIONS_OUTAGE_FALLBACK`, `ARTH_DECISIONS_HEALTH`, `ARTH_DECISIONS_TIMEOUT_MS`, `ARTH_DECISIONS_CONTEXT`,
  `ARTH_DECISIONS_STATE_DIR`, `ARTH_DECISIONS_FAKE_RESPONSES`, `TYPESAFE_API_KEY`,
  `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`, `AI_GATEWAY_API_KEY`,
  `ARTH_DECISIONS_URL`
