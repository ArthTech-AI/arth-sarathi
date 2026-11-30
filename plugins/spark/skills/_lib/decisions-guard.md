# decisions-guard — Arth Decisions contract (Phase 0)

Sibling of `workflow-guard.md`. Every skill, hook and test that touches Arth Decisions
conforms to this file. The design, build plan, research, standards and PRD notes
behind it are kept privately.

## 0. Decisions folded in (2026-09-19)

- **Endpoints:** `direct` primary (`https://api.typesafe.ai/v1/systemone`,
  `TYPESAFE_API_KEY`, model `jev-latest`); `cloudflare` outage fallback
  (`https://api.cloudflare.com/client/v4/accounts/$CLOUDFLARE_ACCOUNT_ID/ai/run`
  with body `{"model":"typesafe/jev","input":{state,questions}}`; the wrapper
  expands `$CLOUDFLARE_ACCOUNT_ID` from the key file; `CLOUDFLARE_API_TOKEN` +
  `CLOUDFLARE_ACCOUNT_ID`); `vercel` only when
  `AI_GATEWAY_API_KEY` exists. Backends do not share a wire format; adapters
  normalise every response to the direct shape before validation and logging.
- **Latency budget:** hook context (`ARTH_DECISIONS_CONTEXT=hook`) → 3,000 ms hard
  deadline, zero retries, no fallback hop. Skill context (default) →
  `ARTH_DECISIONS_TIMEOUT_MS` (default 3,000) per attempt, at most one fallback attempt
  on the outage backend, total ≤ 10,000 ms. Never more.
- **Circuit breaker (latency guard):** after 3 consecutive outages on the
  primary backend (timeout, transport error, 408/429/5xx) the wrapper stops
  asking it for 5 minutes: every `ask` in that window is refused in ~0 ms with
  `Arth Decisions: circuit open (<n>s left …)` (hook context) or goes straight to the
  outage backend when its key exists (skill context). Callers already treat
  any refusal as `decision=fallback` — today's path — so an outage costs one
  deadline per gate at most three times, then nothing. One success closes it.
  State: `<state_dir>/qa-knowledge/decisions-circuit.json`; `ARTH_DECISIONS_CIRCUIT_FAILURES`,
  `ARTH_DECISIONS_CIRCUIT_OPEN_MS` (0 disables) override.
- **Cost ledger:** Arth Decisions spend is recorded (per-row `cost_usd`, summed by
  `stats`), but `providers/typesafe-jev.yml` (`kind: decision`) is excluded
  from eval arms, model-policy arms and proxy config exactly as `kind:
  harness` is.
- **Opt-in:** off until the **decisions** product is selected in
  `/arth-setup`; selecting it is the consent. Shadow before enforce.
- **Doctrine (hard rule, CLAUDE.md "Decisions Go Through Arth Decisions"):** every new
  judgment point in the toolkit or in a project that installs it is a gate
  defined here — a question file + a `decisions-state.sh` call — with today's
  logic kept as the fallback and shadow baseline. No new heuristic-only or
  decide-only model spawn is accepted; deterministic checks stay code.

## 1. Files

| Path | Role |
|---|---|
| `skills/_lib/decisions.sh` | the ONLY caller of the API; bash entry, fail-open, exit 0/1 |
| `skills/_lib/decisions.py` | implementation (python3 stdlib only) |
| `skills/<skill>/decisions/<question>.json`, `hooks/decisions/<question>.json` | question files |
| `.claude/.arth-decisions.env` | project env written by `decisions-setup` (mode, backend, base url, model, health) |
| `.claude/qa-knowledge/decisions.jsonl` | decision log (append-only) |
| `.claude/qa-knowledge/decisions-locks.json` | per-question enforce locks (question hash, backend, model id, thresholds, flipped_at) |
| `~/.arthai/.env` | keys (600); read with `set -a; . file; set +a` |
| `~/.arthai/config.json` | global `decisions.mode` |
| `.claude/qa-config.json` | project `decisions.mode`, `decisions.gates.<question_id>.mode` |

## 2. CLI

```
decisions.sh status                      → off | shadow | enforce   (exit 0 always)
decisions.sh mode  [--decisions MODE] [--gate ID]  → resolved mode after the ladder
decisions.sh ask   <state.json> <questions.json> [--gate ID] [--skill S] [--step T] [--old-decision V]
                                   → answers JSON on stdout, exit 0; on ANY error: no stdout, exit 1
decisions.sh outcome <decision_id> <value> [--source TAG]  → back-fills the row (exit 0 always);
decisions.sh annotate <id[,id…]> '<json>'  → adds gate-action fields to existing rows (whitelist
                                   ANNOTATE_KEYS, §6; never a ROW_KEYS field; exit 0 always)
                                   `--source cell-verdict` marks a PROXY label (§6/§7)
decisions.sh router-link <decision_id> [--router-file F] [--hint-sent B] [--hint-reason R]
                   [--type-hint T] [--risk L] [--complexity L] [--confidence C]
                   [--blast-radius L] [--tool-use-reliability-needed L]
                   [--latency-sensitivity L] [--protected-path true|false]
                                   → R1/R2: stamps `router` on the route row (§6) — the Arth
                                   Router's pick for the same message (F: decision_id, model,
                                   harness, platform, effort, task_type) and the hint Arth Decisions'
                                   answer produced; exit 0 always, unknown id = no write
decisions.sh row <decision_id>           → the log row as JSON (nothing when absent); the read path
                                   for callers that must not parse the log (R3)
decisions.sh router-outcome <router_decision_id> [--success B] [--overridden B] [--gates-passed B]
                   [--review-status S] [--evaluation-id E]
                                   → R3: mirrors evidence reported to the Arth Router onto the
                                   row linked to that router decision, as `router.outcome`
decisions.sh cell-verdict <run_id> <cell_id> pass|fail [--gates-passed B]
                                   → eval E4: every row of that cell (run_id + cell_id)
                                   gains cell_verdict [+ cell_gates_passed]; rows still
                                   unlabelled get outcome = (pass) with outcome_source
                                   cell-verdict; one JSON line {rows, backfilled,
                                   decision_ids}; exit 0 always
decisions.sh stats   [question_id] [--json] [--include-proxy]
                                   → per question × backend table + recommendation
decisions.sh compare [question_id] [--json]  → old-vs-Arth Decisions agreement, disagreements with state hashes
decisions.sh validate-question <file>        → exit 0 if the question file conforms to §5
```

Env: `ARTH_DECISIONS_MODE`, `ARTH_DECISIONS_BACKEND` (direct|cloudflare|vercel|local),
`ARTH_DECISIONS_BASE_URL`, `ARTH_DECISIONS_MODEL` (jev-latest), `ARTH_DECISIONS_TIMEOUT_MS` (3000),
`ARTH_DECISIONS_CONTEXT` (hook|skill), `ARTH_DECISIONS_FAKE_RESPONSES` (file or dir → no network),
`ARTH_DECISIONS_STATE_DIR` (default `.claude`), `TYPESAFE_API_KEY`,
`CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`, `AI_GATEWAY_API_KEY`,
`CLAUDE_PROJECT_DIR`, `CLAUDE_PLUGIN_ROOT`, `EVAL_RUN_ID`, `EVAL_CELL_ID`.

Call-site discipline: one trivial command per line; never a compound block.
Plugin-root idiom: `bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions.sh" …`.

## 3. Mode ladder (`decisions.sh mode`)

Most specific wins: `--decisions` flag → `ARTH_DECISIONS_MODE` env → project
`.claude/qa-config.json` `decisions.gates.<id>.mode` → project `decisions.mode` →
`.claude/.arth-decisions.env` `ARTH_DECISIONS_MODE` → global `~/.arthai/config.json`
`decisions.mode` → `off`. `off` means the caller never invokes `ask` (callers gate on
`status`/`mode` first; the wrapper also refuses `ask` when the resolved mode
is `off` unless `ARTH_DECISIONS_FAKE_RESPONSES` is set for tests). `shadow`: the caller
runs today's path, passes `--old-decision`, and ignores the answer. `enforce`:
the caller acts on the answer within its own act/flag/clear bands.

## 4. Request pipeline (`ask`)

1. Resolve mode; refuse when `off`. Resolve backend + key; missing key → exit 1.
2. Load state JSON; **redact** (patterns from `hooks/pre-bash-guard.sh` plus
   `(?i)(api[_-]?key|token|secret|password|authorization|bearer)\s*[:=]\s*\S+`,
   AWS/GitHub/Slack/OpenAI/Anthropic-style key shapes, JWTs); values replaced
   with `[REDACTED]`; keys named like credentials dropped.
3. **Trim** to `max_state_tokens` (default 30,000, ≈4 chars/token): string
   fields named `*log*|*tail*|*output*` keep the tail; `*diff*|*hunk*|*body*`
   keep the head; in-band marker `…[trimmed N chars]…`.
4. `state_sha256` over the canonical JSON after redaction/trim.
5. Check the circuit (§0): open → refuse at once (hook) or skip the primary
   and take the one hop (skill). Build the backend request; POST with the
   deadline in §0; one fallback attempt only in skill context. A primary
   outage counts toward the circuit; a primary success closes it.
6. Normalise to the direct shape; **validate** every answer: type matches;
   choice ∈ criteria keys; probability keys == criteria keys; every value
   finite in [0,1]; sum within `max(0.01, n*0.005)` of 1; chosen is argmax;
   score levels match legend; noul in [0,1] and has no confidence.
7. Append the log row (§6); print answers JSON; exit 0.
Any failure at any step → one line on stderr (`Arth Decisions: <reason>`), no stdout,
exit 1. Never raise, never retry beyond §0, never write partial rows.

## 5. Question file schema

```json
{
  "question_id": "route",
  "version": 1,
  "type": "choice | score | noul",
  "instructions": "≤60 words: definition + boundary cases",
  "criteria": { "opt": "one-line description", "...": "...", "uncertain": "…" },
  "state_keys": ["user_message", "..."],
  "thresholds": { "act": 0.8, "flag": 0.5 },
  "escape_option": "uncertain",
  "notes": "optional"
}
```
Rules: choice/score have ≥2 criteria and an `escape_option` present in
`criteria`; noul has `criteria: {}` and no escape; `state_keys` non-empty;
`question_hash` = sha256 of the canonical file; a changed hash is a new
calibration (locks reference the hash). `decisions.sh validate-question` enforces.
`ask` accepts a questions file that is either one question file or
`{"questions": [<file paths or inline objects>]}`.

## 6. Log row (one JSON line, sort_keys)

```
ts, decision_id (uuid4), skill, step, question_id, question_hash, type,
state_sha256, state_tokens, backend, model_id, mode, context,
answer (normalised answer object), probabilities, confidence (null for noul),
thresholds, old_decision (nullable), latency_ms, input_tokens, output_tokens,
cost_usd, outcome (null until back-filled), run_id, cell_id, fallback_used, error (null)
```
`cost_usd = input_tokens * 0.042 / 1e6` (output free); unknown usage → `null`, never 0.

`annotate` may add (what a gate DID with an answer — never a prompt, diff or credential):
`lane_rung` (`router|decisions|policy`), `lane_model`, `lane_effort`, `router_decision_id`,
`router_model`, `router_effort`, `router_status`, `router_request` (hints + llm ids only),
`router_outcome_sent`. Written by `spawn_lane` on its `model_tier` and `effort` rows.

Back-fill may add: `outcome_source` (absent for a skill-side label; `cell-verdict`
for the eval runner's PROXY label, E4), `cell_verdict` (`pass|fail`) and
`cell_gates_passed` on every row of a graded eval cell. A later skill-side
`outcome` (no `--source`) replaces a proxy label and drops `outcome_source`.
`router` (R1/R2, `router-link`, route rows only): `{decision_id, model,
harness, platform, effort, task_type, hint: {type_hint, risk, complexity,
blast_radius, tool_use_reliability_needed, latency_sensitivity,
protected_path, confidence} | null, hint_sent, hint_reason:
sent|shadow|below-act|no-route|no-answer}` — one
row joins Arth Decisions' judgment to the Arth Router's decision id (R3's shared
labels). Only short plain-text values are kept, so `protected_path` is the
word `"true"` / `"false"` here (the wire body is where it becomes a JSON
bool); a judgment Arth Decisions withheld is absent from `hint`. `router.outcome` (R3,
`router-outcome`): `{success, overridden, gates_passed, review_status,
evaluation_id}` as reported to the router for that decision. The route label
itself also goes to the router (`arth-router.sh hint-outcome`, idempotency key
`decisions-route:<decision_id>`, no success claim). Full hint + label contract:
`docs/guides/triage-router-decisions.md` "Arth Router hint contract".

## 7. stats / compare / auto-revert

Per (question_id, backend): n, n_with_outcome, agreement (shadow rows:
`old_decision == answer`), precision/recall at current thresholds and at the
fitted thresholds (fit on odd-indexed rows, verify on even; lowest threshold
meeting the target with ≥30 supporting rows; Wilson lower bound at 95%),
AUROC (drop recommendation when < 0.55), escalation rate (rows in the
flag band), cost sum, latency p50/p95, recommendation ∈ {`ready to enforce`,
`keep shadow: n=<x>/100`, `reverted: precision <p> < target`, `drop: AUROC <
0.55`}. Targets: 0.9 for gates that skip a spawn or downgrade a tier, 0.8 for
triage/route (per-question `target` in the lock file, default 0.8).
`decisions.sh stats --check-locks` (run weekly and in CI): an enforced question whose
question_hash/backend/model_id differs from its lock, or whose trailing-7-day
precision is below target, is set back to `shadow` in the lock file with one
log line `Arth Decisions: reverted <id>`.

Proxy labels (`outcome_source: cell-verdict`, E4) are NOT ground truth for a
question: a cell that passed says nothing about whether one selector inside it
was right. `stats` and `--check-locks` treat them as unlabelled (reported as
`n_proxy`) unless `--include-proxy` is passed for an explicit, labelled-as-such
study cut. Never flip a lock on proxy-inclusive numbers.

### Known limit: untrusted item text in `register_visibility`

`/register` sends the first 2000 characters of the item's own SKILL.md or agent file to the model. That text is
untrusted. It reaches the model only as fenced data (between `<<<ITEM_CONTENT` and `ITEM_CONTENT>>>`, with the
question text telling the model to ignore instructions inside it); control characters are stripped and any fence
marker inside the content is neutralised so it cannot close its own fence. These mitigations do not make injection
impossible. The remaining defences are the human pick in `/register` Phase 2 and the enforce threshold (p ≥ act,
0.8): a malicious item can at most move the recommended Default marker in enforce, never bypass the human pick.

## 8. Offline harness

`ARTH_DECISIONS_FAKE_RESPONSES=<file|dir>`: a file is one response; a dir is looked up by
`<question_id>.json`, then `default.json`. Fixtures live under
`tests/fixtures/decisions/{direct,cloudflare,vercel}/`. CI never sets a key.

## 9. Hook rules

Hooks call `decisions.sh` with `ARTH_DECISIONS_CONTEXT=hook`, a 3 s deadline, no retries, no
fallback; exit 0 on any wrapper failure; print only what the host expects;
block at most once per stop point.

**Route → Arth Router hint (R1).** When `ARTH_ROUTER_URL` is set the
triage-router asks `hooks/decisions/route-router.json` — `route` + the Scores
`route_risk` and `route_complexity` (low|medium|high; level rows reuse the
shared rubric's wording) — in ONE request, never a second call. `off`: no ask,
the router request is byte-identical to before. `shadow`: asked and logged, no
hint sent; the route row's `router.hint` records what would have been sent.
`enforce`: the ask is joined before the router request and the hint
(`task.type_hint`, `context.risk`, `context.complexity`, `hint_source=arth-decisions`,
`hint_confidence`) is sent only when the route's confidence ≥ its `act`; a
level below its own `act` (a confidence floor) is left out; `none`,
`uncertain`, any failure, timeout or open circuit ⇒ no hint, request as
today. The router keeps its own classifier's value beside the hint. Details:
`docs/guides/triage-router-decisions.md`.

## 10. Gate call sites — `decisions-state.sh` (Phase 1, 2026-09-19)

Gates never call `decisions.sh ask` from SKILL.md prose. They call ONE command that
builds the state, resolves the per-gate mode, asks, compares to the question
file's thresholds and prints a decision token. `skills/_lib/decisions-state.sh` is
a thin bash entry (same shape as `decisions.sh`: no python3 or missing
`decisions-state.py` → prints `decision=off` and exits 0); `skills/_lib/decisions-state.py`
is stdlib-only and is the only caller of `decisions.sh` for gates.

```
decisions-state.sh <gate> --mode <off|shadow|enforce> --skill S --step T [gate inputs…]
decisions-state.sh outcome <gate> --ids '<json qid→decision_id>' <outcome inputs…>
```

- `--mode` is the skill's `DECISIONS_MODE_RESOLVED` (A1-J). `off` → print
  `decision=off`, run nothing, exit 0. Otherwise the script calls
  `decisions.sh mode --gate <gate>` once (per-gate override / lock demotion), then
  `decisions.sh ask <state> <question-file> --gate <gate> --skill S --step T
  --old-decision '<json>'` where `old_decision` is what today's logic would
  decide, computed in code from the same inputs (deterministic, no LLM).
- **stdout** is exactly two lines, exit 0 always:
  `decision=<token>` then `ids=<json qid→decision_id>` (`ids={}` when no ask
  ran). Any wrapper failure or validation error → `decision=fallback` (today's
  path). In shadow mode the token is always `decision=shadow` (today's path;
  the row is logged with `old_decision`). Tokens per gate in enforce mode:

| gate | inputs | `decision=` tokens (enforce) | state → question file |
|---|---|---|---|
| `verifier_qa` / `verifier_pr` | `--report <file> --results <file with RESULT: lines> --commands <file> --changed <file> --required <file> [--qa-mode commit\|full]` | `pass` · `gaps:<question_id>` · `spawn` | `skills/_lib/decisions/verifier.json` |
| `pbt` | `--diff <file> --index N` (one function per call; `--count` prints ONLY the integer, no decision lines; `--index` adds a third stdout line `function=<name>`; >15 functions → every index is `fallback`) | `spawn:<hint,hint>` · `skip` · `spawn` | `skills/_lib/decisions/qa/pbt.json` |
| `review_depth` | `--diff <file> --files <json> --message <file>` | `haiku` · `sonnet` | `skills/_lib/decisions/qa/review-depth.json` |
| `triage` | `--runner R --command <str> --exit N --output <file> [--is-ci]` | `<cause> <conf>` (e.g. `flaky_timing 0.82`) · `uncertain` | `skills/_lib/decisions/triage.json` |
| `strategy` | `--diff <file> --file <path>` (one file per call) | `<surface> <conf>` · `<surface> <conf> advisory` · `table`; any of these gains a trailing ` domain` word when `touches_business_rule` is in its act band | `skills/_lib/decisions/qa/strategy.json` |
| `a2` | `--verifier-output <file>` | `escalate` · `no` | `skills/_lib/decisions/qa/a2.json` |
| `kb_dedupe` | `--candidate <file> --existing <file>` (empty existing → `append` with no ask: local fast path) | `duplicate:<id>` · `append` | `skills/_lib/decisions/qa/kb-dedupe.json` |

- Band rule (every gate): act band → the acting token; clear band → the
  skip/table token; flag band (between) → today's path token (`spawn`,
  `sonnet`, `table`, `append`, `uncertain`, `no`). `decision=fallback` on any
  error. Thresholds come only from the question file.
- **`outcome`** normalises to the tokens `decisions.sh outcome` understands
  (`true|false` for nouls, the option string for choices) — never a raw
  verdict string. Inputs: `outcome verifier_* --ids … --verdict <PASS|GAPS FOUND|INCONCLUSIVE> [--gaps <file>]`
  (PASS → all true; GAPS FOUND → nouls named in the gaps false, others true;
  INCONCLUSIVE → no write); `outcome pbt --ids … --found <json {noul:bool}>`;
  `outcome review_depth --ids … --severity <CRITICAL|HIGH|MEDIUM|LOW|NONE> --depth <skim|standard|deep>`;
  `outcome triage --ids … --rerun <passed|failed>`; `outcome a2 --ids … --confirmed <true|false>`;
  `outcome kb_dedupe --ids … --contradicted <true|false>`;
  `outcome strategy --ids … --agreed <true|false>`. `outcome` prints one line
  `outcome={"qid":"value",…}` and exits 0.
- Gate ids: `verifier_pr verifier_qa pbt review_depth triage a2 kb_dedupe strategy`.
  `--gate` is mandatory on every `ask` (bundles get no default gate).
- Question files shared by more than one skill or by a hook live under
  `skills/_lib/decisions/` (never symlinked: the plugin compiler's `rsync --no-links`
  drops symlinks; never copied: `question_hash` drift splits calibration).
- State keys for `log`/`tail`/`output` trim from the tail; `diff`/`hunk`/`body`
  from the head (decisions.py `TAIL_KEYS` / `HEAD_KEYS`).
- Enforce-flip note (risk carried from planning): the ops step that flips a
  gate must write BOTH a gate-keyed lock entry (read by the ladder's revert
  check) and per-question-id entries (read by stats). Phase 1 ships shadow only.

## 11. Phase 2 selectors — gate call sites (2026-09-19)

Same `decisions-state.sh` grammar as §10. New gate ids and tokens (enforce mode;
shadow always prints `decision=shadow`, errors `decision=fallback`, off
`decision=off`). Question files: shared rubric
`skills/_lib/decisions/shared/risk-rubric.json` (Scores `blast_radius`,
`reversibility`, `confidence`, `domain_sensitivity` on the /autopilot 0–3 rubric
as named levels; noul `requires_migration`), per-skill files under
`skills/_lib/decisions/{implement,autopilot,fix,review-pr,incident}/`.

| gate | inputs | `decision=` tokens (enforce) | question file |
|---|---|---|---|
| `implement_mode` | `--plan <file> [--spec <file>] --files <json [{path,kind}]> [--area-has-tests true\|false] [--migration-present] [--auth-paths-present]` | `guarded <sum>` · `strict <sum>` · `auto` (any dimension below its act confidence → today's table) | `implement/mode.json` (+ shared rubric; extra noul `touches_auth_or_payment`) |
| `implement_delegation` | `--plan <file> --files <json> --layers frontend,backend [--area-has-tests true\|false]` | `inline <conf>` · `single <conf>` · `team <conf>` · `auto` (below act or uncertain → today's Agent Selection table) | `implement/delegation.json` (one Choice; outcome `--completion PASS\|GAPS\|INCONCLUSIVE` after Step 6d) |
| `spawn_lane` | `--agent <policy key> --task <file: the sub-task text> --files <json> --goal <title> --policy-model <haiku\|sonnet\|opus\|…> [--policy-effort <low\|medium\|high\|xhigh>] [--area-has-tests true\|false] [--migration-present] [--auth-paths-present]` — ONE ask per spawned worker | `<model> <effort> <down\|up\|mixed>` (third stdout line `rung=router\|decisions\|policy`, fourth `router=<decision_id>` when the router answered, then `agent=<agent>-effort-<level>` when a generated effort variant carries the chosen effort; each dimension moves only when its choice is not `uncertain` and ≥ act; `<effort>` is `default` when the policy has none and Arth Decisions did not move it) · `policy` (nothing moved) · trailing ` floor` when a floor clipped the answer · `pinned` / `policy` with `ids={}` and NO ask for a pinned reviewer (`code-reviewer`, `code-reviewer-skim`, any `claude-*` policy model) or an unrankable policy model (`inherit`, a full id) | `shared/spawn-lane.json` (choices `model_tier`, `effort`; floor nouls `shared/requires-migration.json`, `shared/touches-auth-or-payment.json`; router hints: shared Scores `blast-radius.json`, `domain-sensitivity.json` + choices `tool_use_reliability_needed`, `latency_sensitivity`) |
| `autopilot_classify` | `--item <file: title/body/acceptance> [--plan-tasks <file>] --files <json> [--area-has-tests …] [--migration-present] [--auth-paths-present]` | `proceed <sum>` · `notice <sum>` · `ask <sum>` · `refuse <sum>` · `manual` (confidence gate failed → today's manual scoring); the three override nouls are printed on a third line `overrides=<json {noul:true\|false}>` | `autopilot/classify.json` (+ shared rubric; nouls `touches_auth_or_payment_webhook`, `requirements_vague`) |
| `fix_depth` | `--description <file> [--traceback <file>] [--commits <file>] [--incidents <file>]` | `lite <conf>` (lite ≥0.85 AND smoking gun ≥0.8) · `hotfix\|verified\|full <conf>` (recommendation only) · `auto` | `fix/depth.json` (choice `depth` + noul `smoking_gun_traceback_present`) |
| `fix_review` | `--review-output <file>` | `spawn_attacker` (≥0.3) · `skip_attacker` | `fix/review.json` (noul `first_review_found_blocking_issue`, act 0.3) |
| `fix_pregate` | `--diff <file> --chain <file>` | `upstream <conf>` · `symptom_only <conf>` · `uncertain` — ADVISORY line only | `fix/pregate.json` (noul `diff_modifies_code_upstream_of_symptom`) |
| `pr_triage` | `--pr N --title <str> --body <file> --labels <json> --commits <file> --files <json> --diff <file> [--ci <status>]` (`--pr` persists the ids to `.claude/.decisions-pending-outcomes.jsonl`) | `<pr_type> <depth> <conf>` e.g. `bug standard 0.91` (pr_type ≥ act) · `table <depth> <conf>` (between flag and act: today's table picks the type) · `ask` (below flag or uncertain); `<depth>` is `review_depth` only when it is ≥ 0.8, else `standard`; trailing words `domain`, `auth`, `migration`, `blocker` when those nouls are in their act band | `review-pr/triage.json` (choice `pr_type`, choice `review_depth`, score `blast_radius`, nouls `touches_domain_logic`, `touches_public_api_or_response_shape`, `touches_auth_or_security`, `requires_migration`, `merge_blocker_likely`) |
| `pr_bugfix` | `--body <file> [--test-hunks <file>] [--diff <file>]` | `ok` · `missing:<noul,noul>` (the 5 checklist nouls at or below flag) · trailing ` response_shape` when `changes_response_shape` ≥ act | `review-pr/bugfix.json` (4 body nouls + `hunk_is_a_real_test` + `changes_response_shape`) |
| `pr_feature` | `--plan <file> --diff <file> [--new-files <json>]` | `ok` · `gaps:<task_ids>` (tasks with no matching hunk) · trailing ` untested` (has_corresponding_test ≤ flag) · trailing ` complexity <level>` advisory (above `none`, ≥ act) | `review-pr/feature.json` (`task_implemented_in_diff`, `has_corresponding_test`, score `unnecessary_complexity`) |
| `pr_findings` | `--findings <json> --index N [--diff <file>]` (cap 20; `--count` prints the bare count; third stdout line `finding=<id>`) | `agree` · `disagree:<severity_level>` · trailing ` duplicate:<k>` / ` pre_existing` / ` vague` — flags only, labels never rewritten | `review-pr/findings.json` (score `severity`, nouls `is_specific_and_actionable`, `duplicate_of_finding_k`, `pre_existing_not_introduced_by_diff`) |
| `ext_rules` | `--rules <json> --diff <file> --index N` (cap 30; `--count`; third line `rule=<rule_id>`; waived rules are excluded by the emitter) | `applies violates <conf>` · `applies ok` · `na` — advisory hints only | `review-pr/ext-rules.json` (nouls `rule_applicable_to_this_diff`, `diff_violates_rule`) |
| `incident_classify` | `--description <file> [--error <file>] [--env <str>]` | `<severity> <type> <conf>` only when BOTH choices ≥ act (0.8) · `table` otherwise; Phase 3c: `incident_consistency --evidence <file> [--severity <s> --type <t>]` → `consistent <conf>` (≥0.85) · `challenge` | `incident/classify.json`, `incident/consistency.json` |
| `comment_size` | `--comment <file> [--hunk <file>] --author <human\|bot\|self>` | `nit` · `small_local` · `large_design` · `question` · `optional_bot_finding` · `echo` (always when `--author self`, or `echo_of_own_comment` ≥ flag) · `uncertain`; bad `--author` → `fallback` | `review-pr/comment-size.json` |
| `register_visibility` | `--item <skill dir or agent .md> [--item-type skill\|agent\|hook\|extension] [--references-pro <comma list>] [--candidate-bundle <name>]` — ONE ask per `/register` run, before the options print | `default` (enforce ran) plus, only when the choice is `open`/`pro`/`internal` and ≥ act, a third line `recommend=<option> <conf>` and a fourth `why=<≤90 chars>`; shadow prints `decision=shadow` plus the same `recommend=`/`why=` lines (display only); nothing else is ever printed. Outcome: `outcome register_visibility --ids … --picked <open\|pro\|internal>` (`external` = `open`; `true` when Arth Decisions' choice equals the human's pick) | `register/visibility.json` (choice `register_visibility`; target 0.8) |

- Score answers: `_score()` in decisions-state.py reads `(score, level, confidence)`; a
  Score's `thresholds.act` is a CONFIDENCE floor; the sum uses the LEVEL INDEX
  (argmax, 0–3) per dimension. `shared/risk-rubric.json` is an INDEX bundle over five
  single-question files (decisions.py does not nest bundles); `implement/mode.json` and
  `autopilot/classify.json` list them by `../shared/<q>.json`, so both gates share
  question hashes and pool calibration. `overrides=` (autopilot) is printed whenever
  an ask ran (shadow and enforce).
- `spawn_lane` floors (code, never prose): (a) policy reviewer pins are never asked about or changed; (b) either floor noul ≥ its FLAG threshold, or a migration / auth / payment path among `--files`, → the lane is never below `POLICY`'s tier or effort (raising stays allowed), and the floors are applied AGAIN to the router's answer; (c) `uncertain`, below act, shadow, fallback, off → `POLICY`; an `xhigh` policy effort is never changed; (d) a chosen effort only leaves the gate as `agent=<agent>-effort-<level>` when that generated definition exists AND the chosen tier's model supports effort at all — otherwise the row records `effort_status` (`not_applicable` on haiku, `env_override`, or `advisory`) and that dimension is never labelled. `old_decision` = the static `POLICY[agent_key]` lane. Effort `default` = the SESSION's level, which the gate cannot read: it ranks at the top of the explicit range so a floor never trades an unknown level for a lower fixed one, and an effort that RAN as `default` is never labelled. An open-model lane is a future fourth `model_tier` option — not built, and gated on more than a proxy existing: a lane may only be offered to `spawn_lane` if its provider passes system-prompt adherence under load, because CLAUDE.md, project conventions and the protected-path constraints reach a spawned worker THROUGH the system prompt. A model that discards it under a long context turns floor (b) from enforcement into a suggestion, exactly when the context is longest. Cite the admission RULE — pooled across every pinned rep in the freshness window, all must pass, unpinned records excluded — rather than today's admissible list, which moves. This is also the argument for keeping the floors in CODE, as they are, instead of in prompt text.
- `spawn_lane` effort is REAL only through an agent definition, and often not even then — the row records which (`effort_status`, one of `enforced` | `not_applicable` | `env_override` | `advisory`; ONLY `enforced` is ever labelled). Claude Code resolves a sub-agent's reasoning effort from its definition's frontmatter `effort:` and nowhere else (`code.claude.com/docs/en/sub-agents` → "Supported frontmatter fields": *"Effort level when this subagent is active. Overrides the session effort level."*); the Agent tool's per-invocation override covers `model` only, and `think` / `think hard` are ordinary prompt text (`code.claude.com/docs/en/model-config` → "Use ultrathink for one-off deep reasoning"). So `install.sh --apply-model-policy --effort-variants` GENERATES `<agent>-effort-<level>.md` from `model-policy.yml`'s `effort_variants:` block — a copy of the installed agent with `name:` / `effort:` rewritten and a `generated_by: model-policy` marker; never hand-edited, never in `portable.manifest` (written into the target project, not the toolkit), regenerated on every later `--apply-model-policy`, removed by `--uninstall`. The gate spawns one only when that marker is present. Four things defeat it, none of them silently:
  - **Haiku has no effort setting at all.** `code.claude.com/docs/en/model-config` → "Adjust effort level" lists Fable 5.1/5, Opus 5, Sonnet 5, Opus 4.8/4.7/4.6 and Sonnet 4.6, then *"Models not listed here do not support effort."* A `haiku` lane therefore gets NO variant and `effort_status: not_applicable` — a `haiku low` verdict must never be read as an enforced effort (`LANE_EFFORT_TIERS` in `decisions-state.py`).
  - **`CLAUDE_CODE_EFFORT_LEVEL` outranks every variant file** → `effort_status: env_override`. A `settings.json` `maxEffortLevel` (top level or under `modelSettings.<model>`) and an organization effort cap also still limit the level a sub-agent runs at; neither is read here, so both remain unrecorded ceilings.
  - **A level the model does not support silently degrades** to the highest supported level at or below it (`xhigh` runs as `high` on Opus 4.6), and `ultracode` is not accepted in frontmatter.
  - **Version floor:** before Claude Code v2.1.267 the default-effort hold on Fable 5 / Opus 4.8 / Opus 4.7 took precedence and frontmatter `effort:` was IGNORED while the hold was active (`code.claude.com/docs/en/model-config` → "Set the effort level").
  Verify a spawn actually carried the level with `/tasks`, which shows the effort level on the sub-agent's row (v2.1.242+) — that is the check, not the presence of the file.
- `spawn_lane` skills must NOT set frontmatter `effort:`. Precedence between a SKILL's `effort:` and a spawned sub-agent definition's `effort:` is UNDOCUMENTED (the docs' "the skill it forked from" line is about `context: fork` skills and about what `/tasks` displays, not a precedence rule), so the generated agent definition is kept as the only frontmatter source. Pinned by a test in suite 72.
- `spawn_lane` effort `default` = no `effort:` key = the session's level. The documented model default is `high` (`code.claude.com/docs/en/model-config` → "Adjust effort level", step 4: *"The model's default effort: `high` on every model that supports effort, except that Opus 4.7 defaults to `xhigh`."*) — but it is a DEFAULT, not a constant: `inherits from session` tracks whatever the session resolved to, which this gate cannot read. So `default` ranks at the top of the explicit range for floors (never traded for a lower fixed level) and an effort that RAN as `default` is never labelled. Tests pin a level explicitly rather than leaning on the implicit default.

- `spawn_lane` router rung (ladder router → decisions → policy; EVERY enforce ask, `ARTH_ROUTER_URL` set, fail-open — Arth Decisions JUDGES, the router DECIDES, so it is consulted even when Arth Decisions left the lane on `POLICY`): `decisions-state.py` sends ONE `/route` through `arth-router.sh` (2 s, zero retries; per-call env `ARTH_ROUTER_HINT_CONTEXT`, `ARTH_ROUTER_LLMS`) — description = the sub-task after decisions.py's redactor (≤2,000 chars; redactor unavailable → nothing is sent), `type_hint` (`bug_fix` under `/fix`, `testing` for qa agents, else `implementation`), hints from the ONE table `ROUTER_HINTS` (`complexity`←`effort`, `blast_radius`←level name, `risk`←`domain_sensitivity` level, `tool_use_reliability_needed`, `latency_sensitivity`; each only at confidence ≥ its act), `protected_path`, `hint_source=arth-decisions`, `hint_confidence` = lowest confidence sent, `options.llms` = one name per allowed tier at/above the floor, taken from the ROUTER'S OWN catalog (`arth-router.sh catalog` → `GET /catalog/models`, a bare JSON array in which every `ModelEntry` field is always present, `aliases` is `[]` rather than omitted, and `effective_tier` / `heq_weight` are computed per request and are NOT schema fields — so a client must IGNORE unknown keys, never reject them; role `reader`, same as `/route`, and not rate limited. Pinned by arth-router `9213094` (`test_catalog_models_response_shape_is_a_bare_array_with_every_field`) and documented in its `docs/integration.md`. Cached under `qa-knowledge/arth-router-catalog.json`, keyed BY ROUTER URL — pointing `ARTH_ROUTER_URL` at a scratch instance and back is routine and two deployments do not share a catalog — written atomically because concurrent spawns race it: ~10 min for a resolved map, ~1 min for an empty one so a down router does not cost a failed round trip on every spawn. There is no ETag or catalog version, and `/health` reports only a model COUNT, so it cannot validate the cache), declared alias preferred over the id. NEVER built from `model-policy.yml`: `options.llms` is resolved against the router's catalog and an entry that resolves to nothing is dropped silently, so a list whose entries all fail yields zero candidates and DENIES rather than widening — and the toolkit's pins drift independently (today `claude-opus-4-7` and `claude-sonnet-4-6` are both absent from the catalog). One name per tier, never an alias AND its id: against a router built before arth-router `a707f85` the duplicate builds the same candidate twice, which makes the exploration canary re-route the winner and silently stop producing comparative labels. `model-policy.yml` is still read, but only to decide which tiers this project considers Claude. No catalog ⇒ no request at all (`router_status: skipped:no_catalog_tiers`) ⇒ Arth Decisions' lane. See arth-router `docs/integration.md` "options.llms — send tier aliases, not your own pinned ids" and `docs/guides/triage-router-decisions.md`. The router's model + effort is final, then the floors apply again. No answer → Arth Decisions' lane; Arth Decisions failure → `fallback` (POLICY). Shadow never calls the router — the CATALOG read included, since fetching it is a call like any other: shadow reads the tier map from cache only, and with a cold cache the would-be request is logged with the tier keys in place of catalog names plus `catalog_unread: true`. The would-be request is stored as `router_request`. Callers run this gate before their own per-spawn `arth-router.sh route` and skip that call for every spawn this gate asked about (`pinned` / `fallback` / `off` did not ask — those still run it) — one router decision per spawn.
- Outcomes: `outcome spawn_lane --ids … --result <ok_first_try|retried|escalated|failed> [--model <tier the spawn ran with>] [--effort <effort it ran with>] [--gates-passed <true|false>] [--rework-cycles N] [--failure-cause <plan|implementation|unknown>]` (also forwards the label ONCE to the router decision on the row — `arth-router.sh outcome`, `idempotency_key=spawn-lane:<model_tier decision id>`, `rework_cycles` on `retried`, `overridden` when the lane run ≠ the router's pick, `evaluation_id` from `.arthai-eval-attempt`; nothing is sent without a router decision id; defaults: the row's `old_decision`; per dimension — first-try success labels Arth Decisions' equal answer true and a higher one false, a lower one gets no label; anything else labels an equal-or-lower answer false and a higher one true; the floor nouls get no label; `--failure-cause plan` annotates the rows and labels NOTHING, locally or at the router, the way the router drops an overridden decision — a plan gap is not the lane's fault; the effort dimension is skipped unless the row says `effort_status: enforced`, and also when the spawn ran at `default`); `outcome implement_mode --ids … --redteam-found <true|false>`; `outcome implement_delegation --ids … --completion <PASS|GAPS|INCONCLUSIVE>`;
  `outcome autopilot_classify --ids … --shipped-unassisted <true|false>`;
  `outcome fix_depth --ids … --escalated <true|false> [--reverted]`;
  `outcome fix_review --ids … --attacker-found-blocking <true|false>`;
  `outcome pr_triage --ids … --review-decision approved|changes_requested|merged_without_review`
  (ids persisted in `.claude/.decisions-pending-outcomes.jsonl` keyed by PR number);
  `outcome pr_findings --ids … --human-kept <true|false>`;
  `outcome incident_classify --ids … --final-severity <s> --final-type <t>` (`uncertain` accepted); `outcome incident_consistency --ids … --routing-held <true|false>`; `outcome fix_depth … [--reverted]` is a bare flag;
  `outcome comment_size --ids … --acted <pushed|replied|skipped>`.
- Every prompt keeps its option list; Arth Decisions only changes the recommended option
  and appends a `Arth Decisions: …` score fragment. Explicit flags bypass every selector.
- `/incident` joins the participants: `--decisions` flag, A1-J block, minimal A1 mode line.

## 12. `detect-local` JSON contract (frozen 2026-11-29, schema 2)

`decisions.sh detect-local --json` (implemented in a later phase; this section is the
contract the setup flow and docs are built against). Deterministic and
loopback-only: GETs on `127.0.0.1:1234` (LM Studio) and `127.0.0.1:11434`
(Ollama), each with a 3 s deadline, no proxy, no redirect. Exactly these paths:
`/v1/models` (both); LM Studio `/api/v0/models` and, only when that list is empty,
`/lmstudio-greeting`; Ollama `/api/version`, `/api/tags`, `/api/ps`. Nothing else,
nothing off the machine, no model is called (only `--test-call` does).

Changelog: 1 = initial freeze. 2 = `hardware.ram_gb` / `floor_ram_gb` nullable (RAM unreadable). Synthetic public examples that every
consumer must parse live in `skills/_lib/decisions/fixtures/detect-local-*.json`;
suite 99 validates them against the rules below. A change to any field name,
type or enum value is a breaking change and bumps `schema`.

```
{ "schema": 2,
  "runtimes": [ Runtime, … ],        # always both runtimes, lmstudio first, then ollama
  "hardware": Hardware,
  "locks":    [ Lock, … ],           # [] when none ship
  "ship_bar": "shadow_only" | "enforce_eligible:[<gate>,…]",
  "switch_resets_locks": true }
```

**Runtime**

| field | type | rule |
|---|---|---|
| `name` | `"lmstudio"` \| `"ollama"` | |
| `endpoint` | string | literal `http://127.0.0.1:<port>`: no `/v1`, never `localhost` (`local_url_ok`) |
| `status` | `"ready"` \| `"no_model"` \| `"not_responding"` \| `"unsupported"` | `ready` = answers and has a usable model; `no_model` = answers, nothing loadable; `not_responding` = no answer in 3 s; `unsupported` = answers but cannot be used: its US-1 probe outcome is C or still pending, or the body shape is not that runtime's (identity check failed) |
| `cause` | string \| null | one plain sentence when `status != "ready"`, else null; never response-body text |
| `engine_version` | string \| null | null when the runtime reports none; a runtime with no engine version gets no locks |
| `wire` | `"systemone"` \| `"chat-logprobs"` \| null | from the probe outcome (A → systemone, B → chat-logprobs); null when not `ready` |
| `models` | `[Model]` | `[]` unless `status` is `ready` |

**Model**

| field | type | rule |
|---|---|---|
| `id` | string | the real model id (never `jev-latest`) |
| `quant` | string \| null | null when the runtime reports none; no quant means no locks |
| `loaded` | bool | |
| `loaded_context` | int \| null | tokens; null when not loaded or unreported |
| `ram_gb` | number \| null | |
| `floor` | `"meets"` \| `"below"` \| `"unmeasured"` | the 3,000 ms floor verdict |
| `floor_reason` | string | always present; why `meets`/`below`/`unmeasured` (RAM − 12 GB, measured `local-floor.json`, `loaded_context` ≥ trim + prompt) |
| `warm_ms`, `cold_ms` | int \| null | measured test-call latency; null until measured, never estimated |
| `reasoning_model` | bool | true ⇒ never recommended, never locked (EC-7) |
| `recommended` | bool | at most one `true` per runtime; only when `floor == "meets"` and not `reasoning_model` |

**Hardware**: `{ram_gb: number | null, floor_ram_gb: number | null (= ram_gb − 12), budget_ms: 3000, skill_budget_ms: 3000, skill_total_ms: 10000}`. Both are `null` when installed RAM cannot be read; no model is then `meets`.

**Lock**: `{gate, question_id, backend: "local", model_id, status: "locked"|"shadow_only"|"collecting", labelled: int, target: number, reason: string}`. `labelled`/`target` count non-proxy outcome labels toward the 100-row bar; `reason` is always a plain sentence.

**`ship_bar`** is `shadow_only` unless a gate is `enforce_eligible` (every question in its file has ≥100 non-proxy labelled rows at its §7 target). `switch_resets_locks` is the constant `true`: switching model, quant or engine version matches no lock, and setup says so before the switch is confirmed.

**Implementation notes (Phase 3, no field changed).** `detect-local` is implemented in `decisions.py`; the output above is exactly what `--json` prints. Additions around it:
- **Cache.** Only a run with `--save` (decisions-setup, once Local is chosen) or `--test-call` writes `~/.arthai/decisions/decisions-local-runtime.json` (the user's own state dir: `$HOME`, the pwd home only when `$HOME` is unset; never the project, and a project copy is never read, because a committed project file must not be able to forge measurements or the engine version) = the `--json` output plus a `checked_at` timestamp. A plain probe, which is what a hosted setup runs silently, writes nothing. `resolve_mode` (Phase 5) reads `runtimes[].engine_version` from that path.
- **Identity.** A responder is only a runtime if its body has the runtime's own shape: LM Studio = `/v1/models` list **and** `/api/v0/models` entries with `id`, `type`, `state` (or an empty list plus `/lmstudio-greeting` `{"lmstudio": true}`); Ollama = `/api/version` `{version}` **and** `/api/tags` `{models:[{name}]}`. Anything else answering on the port is `unsupported` with a plain cause. Redirects and proxies are never followed.
- **Floor** (`floor`/`floor_reason`), fail secure, first match wins: the newest measurement says reasoning model (below); model size above RAM minus 12 GB (below); the model's maximum context, or its loaded context when known, under `max(trim + 1000, measured prompt tokens)` (below; the maximum can only ever say below); measured `warm_ms` over 3,000 ms on pr_triage or fix_review (below); otherwise `meets` only when RAM, model size, engine version and the LOADED context are all known and BOTH pr_triage and fix_review are measured at the current trim; any gap is `unmeasured` with the gap named. A measurement counts only for the same runtime, model, quant, engine version, installed RAM and machine, and only if every field has the right type and range.
- **Untrusted strings.** Model ids must match `[A-Za-z0-9._:/@+-]{1,128}` (others are dropped from the list, never echoed); quant `[A-Za-z0-9_.-]{1,32}`, Ollama version `[A-Za-z0-9._+-]{1,64}`, engine key `[A-Za-z0-9._+/@:-]{1,128}`, else `null`. Human output replaces non-printable characters.
- **Worst-case latency** against a hostile responder: each runtime may chain up to 4 GETs of 3 s, so `detect-local` can take about 9 s (both runtimes run in parallel, and the join is capped at 9 s).
- **Measurements** come from `decisions.sh detect-local --test-call MODEL` (stored in `~/.arthai/decisions/decisions-local-measurements.json`, never in the project) or from a matching `measured` entry in `skills/_lib/decisions/local-floor.json`.
- **Loaded context (verified).** On LM Studio 0.4.29, `/api/v0/models` exposes `loaded_context_length` for a loaded model (measured 2026-11-29: 8192 for a JIT-loaded 7B). `detect-local` reads exactly that field; an unloaded model, or a runtime that omits it, reports `null` and can never be `meets`.
- **Sizes.** `ram_gb` is the model file size in GiB: LM Studio's own model index (`.internal/model-index-cache.json`), Ollama's `/api/tags`. Unknown size is `null`, never estimated.
- **Engine version.** LM Studio: `scripts/lib/lmstudio_state.lmstudio_version` (port + the loaded model's format; the file ships next to `decisions.py` in every bundle, suite 50). Ollama: `/api/version`. Missing helper or untrusted state files: `null`.
- **Locks.** Until Phase 4/5 ship lock matching, every entry is `shadow_only`, `labelled: 0`, listed for the one recommended (else loaded) model of each ready runtime; `ship_bar` is `shadow_only`.
- Test-only hooks (honoured only with `ARTH_DECISIONS_TEST=1`): `DECISIONS_DETECT_PORTS`, `DECISIONS_DETECT_RAM_GB`, `DECISIONS_DETECT_USER_HOME`, `ARTH_DECISIONS_LOCAL_OUTCOMES`, `DECISIONS_LOCAL_FLOOR_FILE`.
- **`skills/_lib/decisions/local-floor.json`** (schema 1): `{schema, status: unmeasured|measured, note, entries[]}`; entry = `{machine, machine_class, ram_gb, runtime, runtime_version, engine_version, model_id, quant, trim_tokens, gate, warm_ms, cold_ms, under_load_ms, verdict: meets|below|null, reason, status: measured|unmeasured}`. `meets` iff `warm_ms` ≤ 3000. `machine` is `<platform>-<arch>` (for example `darwin-arm64`). `detect-local` only reads `measured` entries whose `machine` AND `ram_gb` equal this machine's, for the same runtime, model, quant, engine version and trim. A `below` entry (failed run, reasoning model) stands unless this machine measured the gate itself. Filled by `tests/manual/decisions-local-floor.py` (measure, assemble, validate), never by hand. **Runbook:** `assemble` prints the recommended trim per model (the largest measured trim within 3000 ms on BOTH gates, else `none`); the owner sets `DEFAULT_LOCAL_MAX_STATE_TOKENS` in `decisions.py` to that value in the same PR.
