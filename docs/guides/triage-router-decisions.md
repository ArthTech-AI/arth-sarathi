# triage-router × Arth Decisions — semantic routing behind the regex ladder

`hooks/triage-router.sh` fires on every `UserPromptSubmit`. Since P5b
(issue #610) it can ask Arth Decisions *which route the message calls
for* and, once calibrated, inject only the matching routing row instead of
relying on the regex ladder alone. This guide is the one place that documents
the integration; it replaces the six markdown files from
`feat/decisions-routing`.

Contract: `skills/_lib/decisions-guard.md`. Design: `docs/proposals/decisions-integration-build-plan.md`
("Coordination — triage-router"), `docs/proposals/decisions-platform-integration.md` §6
("Injection selection"). Question doctrine: `docs/research/decisions/03-gates-hooks-calibration.md` §2.

## Files

| Path | Role |
|---|---|
| `hooks/triage-router.sh` | the hook. `route_text` (single source of routing text), `regex_route` (today's ladder, side-effect free), the Arth Decisions step |
| `hooks/lib/decisions-routing.py` | thin caller: builds the state, runs `decisions.sh ask`, prints one line or nothing. Stdlib only, no network of its own |
| `hooks/decisions/route.json` | the question (`question_id: route`, Choice over 16 options, `state_keys`, thresholds) |
| `hooks/decisions/route-router.json` | R1/R2 bundle asked instead of `route.json` when `ARTH_ROUTER_URL` is set: `route.json` + the six judgment files below, in ONE request |
| `hooks/decisions/route-risk.json`, `route-complexity.json` | R1 Scores `route_risk` / `route_complexity` over `low \| medium \| high` |
| `hooks/decisions/route-blast-radius.json` | R2 Score `route_blast_radius` over the shared rubric's own four levels (`isolated_file` … `infrastructure`), verbatim |
| `hooks/decisions/route-tool-reliability.json`, `route-latency.json` | R2 Scores `route_tool_reliability` / `route_latency` over `low \| medium \| high` |
| `hooks/decisions/route-protected-path.json` | R2 noul `route_protected_path` — auth, payments, secrets, prod DB, CI/CD, infra |
| `skills/_lib/decisions.sh` / `decisions.py` | the ONLY caller of the API (redaction, trimming, deadline, validation, log row) |
| `.claude/qa-knowledge/decisions.jsonl` | decision log — one row per call, `question_id: route` |
| `tests/suites/mechanical/70-triage-router-decisions.sh` | the contract tests (see Testing) |

## Where the step sits

```
autopilot / goal intercepts
conversational filter, non-engineer welcome, Arth Router fast path
full table (first message of a session) ─────────────────────────► unchanged
compact routing:
  PRIORITY 0  explicit slash commands (/goal …)        ← always win
  DECISIONS STEP    off → skipped entirely
              shadow → ask (with --old-decision), ignore, emit regex result
              enforce → act on a route at/above `act`, else regex result
  regex ladder result (route_text <key>)
  registry fallback, compact SPEED reminder
```

The regex ladder always runs first, silently, in every mode: its result is
the `old_decision` Arth Decisions' row is compared against (shadow *and* enforce) and the
fallback whenever Arth Decisions does not act. Emission order is Arth Decisions-then-regex; the
`off` path is byte-identical to the hook before P5b (suite 70 pins it against
`origin/main`).

## Arth Router hint (R1) — one classification

With `ARTH_ROUTER_URL` set, two services used to classify every message
independently: the Arth Router's keyword classifier (task type, risk,
complexity → model, harness, platform, **effort**) and Arth Decisions' route. Since R1
(build plan, Phase R) Arth Decisions' judgment is what the router decides on; the
router's classifier is the fallback and the recorded old value.

```
decisions_route_resolve → decisions_route_ask_start router   (background; ONE request, 7 questions)
  off      no process · router request byte-identical to before R1
  shadow   router call overlaps the ask · NO hint sent · join · decisions_route_hint (what would have been sent)
  enforce  join FIRST · decisions_route_hint · router request carries the hint (route ≥ act only)
→ decisions_route_link   router's pick + the hint onto the route row (decisions.sh router-link)
→ router block printed · enforce + confident: Arth Decisions' route line after it
router unreachable / denied → today's ladder, reusing the answer (never a second ask)
```

**What is asked.** `hooks/decisions/route-router.json` lists `route.json` by path
(same `question_hash`, same calibration on both paths) plus six judgments the
router cannot compute from keywords — all in that one request:

| question | type | levels |
|---|---|---|
| `route_risk` (R1) | score | `low` `medium` `high` |
| `route_complexity` (R1) | score | `low` `medium` `high` |
| `route_blast_radius` (R2) | score | `isolated_file` `feature_area` `shared_component` `infrastructure` |
| `route_tool_reliability` (R2) | score | `low` `medium` `high` |
| `route_latency` (R2) | score | `low` `medium` `high` |
| `route_protected_path` (R2) | noul | probability of the claim |

`route_risk` and `route_complexity` collapse the shared rubric's wording
(`skills/_lib/decisions/shared/blast-radius.json`, `reversibility.json`,
`domain-sensitivity.json`, `confidence.json`) to the router's three bands;
`route_blast_radius` keeps that rubric's four level names and descriptions
**verbatim**, because the router's pass-through table is written against
them. They are separate FILES from the shared rubric because the hook's state
is the message, not a plan or a file list — different state, different
`question_hash`, its own calibration pool. Per the Score convention their
`act` (0.7) is a confidence floor: a level below it is left out of the hint.
The noul's `act` / `flag` are thresholds on the claim itself: ≥ 0.7 sends
`true`, ≤ 0.3 sends `false`, in between sends nothing.

**Mapping table** (`router_task_type` in the hook — route option → the
router's `TaskType`; the router's taxonomy is the kind of model work that
follows, not the skill):

| Arth Decisions route | `task.type_hint` | why |
|---|---|---|
| `bug-fix` | `bug_fix` | |
| `feature-planning`, `architecture` | `planning` | both are design work; the router's planning patterns already include architect / system design |
| `implementation`, `code-change` | `implementation` | |
| `code-review` | `code_review` | |
| `qa-testing` | `testing` | |
| `research` | `research` | |
| `codebase-search` | `lookup` | |
| `incident` | `bug_fix` | an incident's work is diagnosis — read the evidence, find what broke, fix it. `ops` is the router's *mechanical* band and its effort rule gives ops the lowest effort unless complexity is high: the wrong lane for a live incident. (The guard floors are the structural backstop; the type should still name the work.) |
| `ci-fix`, `sre-ops`, `restart` | `ops` | deploy / logs / CI / infra / restart are the router's ops patterns |
| `pr-creation` | `ops` | `/pr` is git + gh mechanics and the router's classifier already files commit / push / merge under ops; `general` would discard the judgment |
| `none`, `uncertain`, anything else | — | NO hint: the router's classifier decides |

**Request body in enforce** (route ≥ act; each judgment present only when its
own confidence ≥ 0.7 — for the `protected_path` noul, its probability ≥ 0.7
for `true` or ≤ 0.3 for `false`):

```json
{"task": {"description": "fix the login bug in the auth handler",
          "context": {"repo": "proj", "risk": "high", "complexity": "medium",
                      "blast_radius": "shared_component",
                      "tool_use_reliability_needed": "high",
                      "latency_sensitivity": "medium",
                      "protected_path": true,
                      "hint_source": "arth-decisions", "hint_confidence": 0.93},
          "type_hint": "bug_fix"},
 "principal": {"org": "default", "project": "proj"}}
```

Everything else — off, shadow, below `act`, `none` / `uncertain`, an Arth Decisions
failure, timeout or open circuit — sends today's body:
`{"task": {"description": …, "context": {"repo": …}}, "principal": {…}}`.
The router honours the hint, keeps its own classifier's value beside it
(`classification.classifier_task_type` / `classifier_risk` /
`classifier_complexity` on the response, the stored decision and the audit
line) and says so in `why[0]`: `task type bug_fix from caller hint (decisions,
0.93); classifier said implementation`. A router that predates the hint
ignores the extra context keys and already honours `type_hint`.

**What is logged.** Seven rows per message (one `request_id`): `route`,
`route_risk`, `route_complexity`, `route_blast_radius`,
`route_tool_reliability`, `route_latency`, `route_protected_path`; only the
`route` row carries `old_decision` (the regex key). The `route` row then
gains `router` (decisions-guard §6) through `decisions.sh router-link` — never written by
the hook:

```json
"router": {"decision_id": "rd_a03abbc17b", "model": "claude-haiku-4-5", "harness": "claude-code",
           "platform": "claude-max-seat", "effort": "high", "task_type": "bug_fix",
           "hint": {"type_hint": "bug_fix", "risk": "high", "complexity": "high",
                    "blast_radius": "shared_component", "tool_use_reliability_needed": "high",
                    "latency_sensitivity": "medium", "protected_path": "true",
                    "confidence": 0.97},
           "hint_sent": true, "hint_reason": "sent"}
```

On the row every hint value is short plain text (`protected_path` stays the
word `"true"`): the row records what was judged, and the wire body is where
it becomes a JSON bool.

`hint_reason` is `sent | shadow | below-act | no-route | no-answer`. In shadow
`router.task_type` is the router's own classification, so
`router.hint.type_hint` vs `router.task_type` is the agreement measure before
any flip; in enforce the router records both sides itself. The router's
`decision_id` on the Arth Decisions row is the join key R3's shared labels need. Old
values for `route_risk` / `route_complexity` live router-side only (the hook
cannot know them before the call); their outcome label is R3's.

**Budget.** The hook has 5 s. Shadow keeps the overlap from #619. Enforce is
sequential by necessity (the answer shapes the request): the ask keeps its
3 s deadline (helper kill at 3.5 s) and the router's 2 s timeout shrinks
with what the ask used (1.5 s after 2 s elapsed, 0.8 s after 3 s), so the
pair never crosses the hook's limit; an open circuit refuses in ~0 ms. A
router that does not answer in time falls through to today's ladder, which
reuses the answer already in hand — one ask per hook run, always.

## Arth Router hint contract (R1–R3) — the one place both repos cite

Every caller that consults the Arth Router with Arth Decisions' judgment — this hook,
the per-sub-task `spawn_lane` gate, any later lane — sends the SAME keys.
Router side: arth-router `docs/integration.md` "Caller hints".

| `POST /route` field | values | who sends it today | what the router does |
|---|---|---|---|
| `task.type_hint` | `planning` `implementation` `refactoring` `bug_fix` `testing` `code_review` `research` `lookup` `ops` `transform` `general` | hook (mapping table above) | replaces the keyword task type; its own value kept as `classification.classifier_task_type` |
| `task.context.risk` | `low` `medium` `high` | hook (`route_risk`) | replaces the text-derived risk (→ effort, quality need, cascade start); old value `classifier_risk` |
| `task.context.complexity` | `low` `medium` `high` | hook (`route_complexity`) | replaces the structural complexity (→ effort, quality need, the calibration bucket); old value `classifier_complexity` |
| `task.context.blast_radius` | the shared rubric's `isolated_file` / `feature_area` / `shared_component` / `infrastructure` (the router also takes plain `low` `medium` `high`) | hook (`route_blast_radius`) | passes through the router's table (→ low / medium / high / high); `high` ⇒ guard floors |
| `task.context.protected_path` | JSON `true` / `false` | hook (`route_protected_path`, a noul) | `true` ⇒ guard floors; `false` is recorded and changes nothing |
| `task.context.tool_use_reliability_needed` | `low` `medium` `high` | hook (`route_tool_reliability`) | `high` ⇒ non-`agentic` models and models with a poor labelled success rate on the task type are eliminated |
| `task.context.latency_sensitivity` | `low` `medium` `high` | hook (`route_latency`) | feeds the latency signal (`high`: interactive wanted, a miss scores 0; `low`: every class matches) |
| `task.context.hint_source` | short plain label — `decisions` | every caller | named in `why[0]` |
| `task.context.hint_confidence` | 0..1 | every caller | named in `why[0]`; caps, never raises, the hinted type's confidence |

All six judgments come out of the ONE bundled ask
(`hooks/decisions/route-router.json`, seven questions, the hook's 3 s deadline).
Blast radius reuses `skills/_lib/decisions/shared/blast-radius.json`'s level names
and descriptions verbatim, so `/implement`, `/autopilot` and this hook score
blast radius against one rubric; the state differs (a message, not a plan and
a file list), so the `question_hash` — and the calibration pool — is this
hook's own. The other three judgments are their own rubrics: tool-use
reliability is how long the model must hold a tool loop (not how far a change
reaches), latency sensitivity is who is blocked (not what it costs), and the
protected-path list is the one `route-risk.json`'s `high` row and the shared
`domain-sensitivity.json` already name.

**`tool_use_reliability_needed: high` excludes Haiku.** In the shipped
catalog `claude-haiku-4-5`'s capabilities are `[classification, lookup,
extraction]` — no `agentic` — so the rule drops it by name, before any
success-rate evidence is consulted. That is the intended meaning of the hint
(a long unattended tool loop is not Haiku's job), but callers should know
that sending it turns the cheapest lane off: a gate that sends `high`
whenever Arth Decisions clears `act` can never route a long edit-run-fix sub-task to
Haiku. The escape is the rubric, not an exception — `high` is for unattended
loops where a wrong tool call compounds; a handful of steps someone reads is
`medium`, which excludes nothing. The one exception is structural: a rule
that would remove EVERY candidate removes none, so a Haiku-only option set
still routes to Haiku and says so in `why[]`.

**Build `options.llms` from the catalog, never from `model-policy.yml`.**
This is normative for every caller that restricts the lane (`spawn_lane`, any
later one). Read `GET /catalog/models` (reader role) at call time and send
what the deployment actually holds; if the tiers you need are absent, skip
the router rung and take Arth Decisions' lane.

*Why it is not "simpler" to read the policy file.* An **empty**
`options.llms` means "anything in the catalog", but a non-empty list whose
every entry fails to resolve means **nothing** — the request is **denied**.
Unknown names are dropped silently, with no `why[]` line naming them, so a
caller on stale ids fails **closed** on every request with nothing pointing
at the cause. The drift is not hypothetical. Observed 2026-09-19 against a
stock-seeded router:

| `model-policy.yml` alias | pinned id | in the router's catalog |
|---|---|---|
| `opus` | `claude-opus-4-7` | ✗ — catalog has `claude-opus-4-8` |
| `sonnet` | `claude-sonnet-4-6` | ✗ — catalog has `claude-sonnet-5` |
| `haiku` | `claude-haiku-4-5` | ✓ |

Two of three resolve to nothing, so a ladder built from the pins would deny
on most spawns. (The pins are separately stale — both are older than the
current Claude 5 family — but `model-policy.yml` governs every agent spawn in
the toolkit, so re-pinning it is its own change with its own blast radius and
is being decided separately. Nothing here depends on that decision.)

When you do send names, **tier aliases** (`opus` / `sonnet` / `haiku`) are
accepted wherever a catalog id is — both `resolve_migrations` and
`expand_candidates` go through `Catalog.resolve_model`, which checks ids first
and then the alias map — and an alias is the version-proof way to say "these
tiers". Aliases are catalog DATA, not a router guarantee: the seed declares
them, and after first boot the store is the truth, so a rebuilt catalog may
have none. That is the other half of why the catalog read is the answer.

**One name per model.** An alias and the id it resolves to are the same
model; the router de-duplicates after resolution (arth-router `a707f85`), so
sending both is harmless against a current router and a silent bug against an
older one — the identical (llm, harness, platform) triple is built twice,
`ranked[1]` becomes `ranked[0]`, and the exploration canary routes the winner
while reporting "routing the runner-up to gather comparative evidence". Send
one form.

Rules, identical for every caller:

- **Precedence.** A valid hint wins over the router's classifier; the
  classifier's value is recorded beside it. An invalid value is ignored —
  the classifier / default decides — and is never a 4xx. **Guard floors** are
  structural: a caller-hinted `risk: high`, `blast_radius: high` or
  `protected_path: true` puts model quality ≥ 0.85 and effort ≥ `medium`
  under the decision **whatever the task type**, beating price, pace,
  exploration and learned effort. (That is the backstop behind `incident →
  bug_fix`: the router's `ops` band is its cheapest, and no type mapping can
  tell a restart from a live incident.) Only a *hinted* risk raises the floor
  — the router's own keyword `high` feeds its effort rule as before, so
  un-hinted traffic is unchanged. Every guard fails open and every effect is
  a `why[]` line ending "(caller judgment)".
- **Modes.** `off` ⇒ no hint key is sent (request byte-identical to before).
  `shadow` ⇒ Arth Decisions is asked and logged, nothing is sent. `enforce` ⇒ a value is
  sent only when its own Arth Decisions confidence ≥ that question's `act` (for the
  `protected_path` noul: its probability ≥ `act` 0.7 ⇒ `true`, ≤ `flag` 0.3 ⇒
  `false`, in between ⇒ not sent); the type hint gates the rest. Any Arth Decisions
  failure ⇒ no hint.
- **Deterministic router.** No model call inside the router, ever. Arth Decisions is
  asked by the caller, once, and the answer travels as data.
- **What the router records.** `classification` on the response / stored
  decision / audit line (sources, classifier values, the four judgments,
  `hint_source`, `hint_confidence`); the decision row's effort + risk +
  complexity bands, which outcomes are joined to. An unrecognized
  `type_hint` is dropped, named in the rationale and counted
  (`arth_router_hint_type_dropped_total`), never a 4xx.
- **Partial installs.** The hook uses the bundle only when EVERY file it
  lists sits beside the hook; one missing file falls back to `route.json`
  alone (type hint only, no judgments) rather than losing the ask.

**Model and effort from past labels.** The router's effort is
outcome-calibrated per (model, task type, complexity band): the LOWEST
effort whose trusted success rate meets `effort_target_success` (0.9) among
efforts with ≥ `calibration_min_runs` (5) labelled runs in
`calibration_days` (30); trust ramps to full at `calibration_full_runs` (30),
adverse evidence three times faster; a level below the fixed rule's pick
starts `effort_step_down_margin` (0.1) under the target, so stepping down
takes evidence and a failing effort steps up; no labels ⇒ the fixed rule.
Model quality is calibrated on the same buckets. Knobs (all `ARTH_ROUTER_*`
env): `effort_learning`, `effort_target_success`, `effort_step_down_margin`,
`effort_exploration_ratio`, `calibration_*`, `label_weight_strong` (2.0) /
`label_weight_weak` (1.0), `guard_quality_floor`, `guard_effort_floor`,
`tool_reliability_min_success`.

**Label strength** (one order, router-side `arth_router/labels.py`, first
match wins): `overridden` ⇒ no label · `reverted` ⇒ failure · review
`rejected` / `rework_required` or `rework_cycles` > 0 ⇒ failure (first-try
success) · `gates_passed: false` ⇒ failure · `success: false` ⇒ weak failure
· `gates_passed: true` / review `accepted` ⇒ strong success · bare `success:
true` ⇒ weak success · anything else ⇒ no label. One outcome per
`idempotency_key`: retries never double count.

**One label set (R3).** Labels flow both ways over the link R1 put on the
route row (`router.decision_id`):

- *Arth Decisions → router.* When the skill-start back-fill labels the route row
  (`hooks/decisions-route-outcome.sh`), the helper reads the row through
  `decisions.sh row`, and — only with `ARTH_ROUTER_URL` set and a linked row —
  calls `arth-router.sh hint-outcome`: `POST /outcome {decision_id,
  idempotency_key: "decisions-route:<decisions decision id>", hint_labels: {route,
  hinted_route, route_matched, hinted_task_type}[, evaluation_id]}`. No
  success claim: it says whether the HINT was right, never moves a model's
  success rate, and a retry is a no-op. Fail-open, bounded (≤ 4 s inside the
  PreToolUse hook's 5 s), never blocks the skill.
- *Router → Arth Decisions.* `arth-router.sh outcome <router decision id> …` mirrors the
  evidence it reports (success, overridden, gates_passed, review_status,
  evaluation_id) onto the linked row as `router.outcome` through
  `decisions.sh router-outcome`; an unlinked id writes nothing.
- *Ground truth next (Phase O).* `evaluation_id` = the 64-hex attempt id in
  `<project>/.arthai-eval-attempt` whenever that file exists (one line,
  validated, never inferred), so router outcomes join the Intelligence
  attempt ledger — merged / rework required / reverted / abandoned — with no
  new plumbing; those delivery outcomes are the label both sides back-fill
  from next.

## Modes and how to set them

Resolution follows the decisions-guard §3 ladder — most specific wins:

| Rung | Where | Example |
|---|---|---|
| session | `ARTH_DECISIONS_MODE=shadow` in the environment | `ARTH_DECISIONS_MODE=enforce claude` |
| per gate | `.claude/qa-config.json` → `decisions.gates.route.mode` | `{"decisions": {"gates": {"route": {"mode": "enforce"}}}}` |
| project | `.claude/qa-config.json` → `decisions.mode` | `{"decisions": {"mode": "shadow"}}` |
| project env | `.claude/.arth-decisions.env` → `ARTH_DECISIONS_MODE` (written by `/arth-setup` → decisions) | `ARTH_DECISIONS_MODE=shadow` |
| global | `~/.arthai/config.json` → `decisions.mode` | `{"decisions": {"mode": "shadow"}}` |
| default | — | `off` |

What each mode does in this hook:

- **off** — nothing is invoked. The hook checks, in order: the kill switch,
  `ARTH_DECISIONS_MODE=off`, then whether *anything that could enable Arth Decisions exists*
  (`ARTH_DECISIONS_MODE` set, `.claude/.arth-decisions.env`, a `"decisions"` key in
  `.claude/qa-config.json` or `~/.arthai/config.json`). If nothing does, no
  wrapper, no python, no file beyond those tests. Otherwise one
  `decisions.sh mode --gate route` call resolves the ladder.
- **shadow** — the wrapper is asked with `--old-decision <regex result>`; the
  answer is ignored; the regex result is emitted, byte-identical to `off`. Each
  prompt writes one log row. This is the calibration phase: run it until
  `decisions.sh stats route` says `ready to enforce`.
- **enforce** — the wrapper is asked first. On a known route with
  `confidence ≥ thresholds.act` (0.8) the hook emits **only that route's
  text** via `route_text` and exits; `none`, `uncertain`, an unknown option,
  a lower confidence or any failure fall through to the regex result. With
  the Arth Router on, the same confident answer is also sent to the router
  as the task hint (see "Arth Router hint (R1)").

Opt-in is the **decisions** product in `/arth-setup`; selecting it writes
`.claude/.arth-decisions.env` with `ARTH_DECISIONS_MODE=shadow`. Shadow before enforce, always.

### Kill switch

`ARTH_DECISIONS_MODE=off` is the canonical switch. `ARTH_DECISIONS_ROUTE=0` — the earlier
routing kill switch — is kept as a legacy alias: it beats every rung
of the ladder, including `ARTH_DECISIONS_MODE=enforce`, and costs nothing (checked before
any file test).

## What is sent

The state is exactly the question's `state_keys`:

| Key | Source | Note |
|---|---|---|
| `user_message` | `CLAUDE_USER_PROMPT` | redacted and trimmed by the wrapper (decisions-guard §4) |
| `has_active_goal` | `.claude/.goals/current.json` status == active | a `/goal` loop is running |
| `has_active_autopilot` | `.claude/.workflow-state.json` mode == autopilot and fresh | an autopilot loop is running |
| `project` | `basename "$CLAUDE_PROJECT_DIR"` | repo name only |
| `org` | `ARTH_ORG` (default `default`) | |

Per call the helper also passes `--gate route --skill triage-router
--step compact-routing --old-decision <canonicalised regex key>` and sets
`ARTH_DECISIONS_CONTEXT=hook`, `ARTH_DECISIONS_TIMEOUT_MS=3000`.

`old_decision` canonicalisation: the ladder's variants collapse to their
option (`incident-prod`/`incident-perf` → `incident`, `bug-fix-issue` →
`bug-fix`, `frontend`/`backend` → `code-change`); no match → `none`; routes
the question does not know yet (`git-ops`, `ops`, `goal`, `autopilot`,
`calibrate`, `advisor`) are passed verbatim so `decisions.sh compare route` shows
the real disagreement instead of hiding it — a recurring disagreement there
means the option set should grow (new question version, new calibration).

## What is never sent

- Anything when the mode is `off` — no process is even started.
- A prompt that looks like a credential paste (`api_key=…`, `token: …`,
  AWS/GitHub/Slack/OpenAI/Anthropic key shapes, JWTs, private-key blocks) or
  exceeds 8,000 characters — the helper skips the call before the wrapper's
  redactor ever sees it, and the regex result stands.
- Transcript, tool output, file contents, diffs, cookies, the routing table,
  the project's config — the state is the five keys above and nothing else.
- Keys: the hook never reads `~/.arthai/.env`; only the wrapper does.

## Thresholds and calibration

`hooks/decisions/route.json` carries `thresholds: {act: 0.8, flag: 0.5}` — the
shadow-period defaults (the branch used a single 0.7; the plan requires two
fitted thresholds so a middle band exists). The hook acts only at or above
`act`; the `flag` band is reported by `decisions.sh stats` as the escalation rate
and is where a future "suggest, don't act" injection would live.

Calibrate the decisions-guard §7 way: `decisions.sh stats route` once ≥100 rows exist
(fit on odd rows, verify on even, lowest threshold meeting the 0.8 precision
target for triage with ≥30 supporting rows, Wilson lower bound), flip
`decisions.gates.route.mode` to `enforce` in `.claude/qa-config.json`, which locks
the question hash + backend + model id; `decisions.sh stats --check-locks` (weekly
and in CI) reverts to shadow on drift or a precision week below target. A
route whose AUROC is below 0.55 is dropped, not tuned. Any edit to
`route.json` changes `question_hash` and is a new calibration.

Outcome back-fill is wired (PR #619): `hooks/decisions-route-outcome.sh` fires on
`PreToolUse:Skill`, maps the skill that actually started back to a route
option and writes `decisions.sh outcome <decision_id> <route> --source skill-start`
on the newest pending route row. Every labelled row is a free calibration
example, so the ≥100 rows above accumulate on their own. R3 sends that same
label on to the linked Arth Router decision — see "One label set (R3)" above.

## Deadline and failure posture

`hook-defs.json` gives the hook 5 s. The Arth Decisions step never uses more than 3 s:
`ARTH_DECISIONS_CONTEXT=hook` + `ARTH_DECISIONS_TIMEOUT_MS=3000` (zero retries, no fallback hop, per
decisions-guard §0/§9), and the helper kills a wedged wrapper at 3.5 s as a belt and
braces. Every failure — wrapper missing, python3 missing, non-zero exit,
malformed answer, timeout — ends in the regex result and exit 0. Nothing is
ever printed to stderr from the Arth Decisions step in normal operation.

Shadow adds the wrapper's latency to every routed prompt (typically well
under a second on the direct backend; at most 3 s). That is the cost of
calibration data; turn it off with the kill switch if it is felt.

## Single source of routing text

Every routing string the compact ladder can emit lives in `route_text`
(`hooks/triage-router.sh`). The regex branches set a key and the Arth Decisions path
selects a key; both print through `route_text`. The helper carries no
routing text. Suite 70 asserts each string appears exactly once in the hook,
that `route_text <option>` equals the string `origin/main`'s ladder printed,
and that the helper contains none of them. Add a route: one `route_text`
case, one ladder branch (if a regex exists), one criterion in `route.json`
(new version → new calibration).

The one Arth Decisions-only key is `code-change`: the ladder resolves frontend/backend
itself, so the enforce path emits the branch's neutral "determine frontend or
backend" line.

## What changed in the regex ladder

Kept from `feat/decisions-routing`: **implementation is checked before feature
planning**. The planning regex's `implement.*(a|the|new)` used to swallow
"implement the plan"; now it routes to `/implement`. Suite 09 test 11 pins
it.

Not applied: the branch's regex broadening (bare `research`, `architect`,
`versus`, `should.we.use`, the wider implement/planning alternations). It
changes the `off` path, widens false positives (any prompt mentioning
"research" or "architect" would be routed) and the branch's own doc reported
12/13 on suite 09 with it. Semantic recall is what Arth Decisions is for; the regexes
stay the deterministic floor.

## Testing

```bash
bash tests/run.sh --mechanical --scenario a --suite 09,70
bash tests/suites/mechanical/70-triage-router-decisions.sh      # standalone, same assertions
```

Suite 70 runs (a)–(h) against a stub wrapper in a temp plugin root — the
hook's contract independent of the wrapper's internals — and (i) against the
real `skills/_lib/decisions.sh` with `ARTH_DECISIONS_FAKE_RESPONSES` when it is present
(`TRIAGE_DECISIONS_SKIP_REAL=1` skips that pass). No test ever needs a key or the
network. What it pins: byte-identity with `origin/main` over 26 prompts when
off; shadow byte-identity plus the log row (`question_id`, `old_decision`,
mode, context, skill, step, the five state keys); enforce act / below-act /
uncertain / none; slash commands beating Arth Decisions; route_text == ladder text for
13 options; single-source greps; a symlinked install
(`.claude/hooks/triage-router.sh` → toolkit) still finding the helper;
fail-open on missing/failing/malformed wrapper and missing python3; zero invocations when off, on `ARTH_DECISIONS_MODE=off`,
and under the kill switch; dead-port and wedged-wrapper completion under 4 s;
credential and >8k prompts never reaching the wrapper; the §5 schema of
`route.json`; and (m), R1/R2, against a recording fake router on 127.0.0.1
with the real wrapper: the off request body byte-identical to `origin/main`'s,
shadow sending no hint while the row records all six judgments, the exact
enforce body (`protected_path` a JSON bool, `blast_radius` the rubric's own
level name), below-act / `uncertain` / `none` / timeout / wedged Arth Decisions sending
today's body, every judgment below its own floor left out (Scores under `act`,
the noul between `flag` and `act`) while `complexity` survives, an
unambiguous `protected_path: false`, the no-bundle fallback, one ask when the
router is unreachable, the 16-option mapping table (`incident` → `bug_fix`),
the six judgment files — including `route-blast-radius.json`'s criteria being
the shared rubric's byte for byte — and the compiler shipping all eight.
`_run_70` unsets `ARTH_ROUTER_URL` /
`ARTH_ROUTER_TOKEN` / `ARTH_PLATFORM_TOKEN`, so an exported live router is
never reached. Section (n), R3: the exact `/outcome` body the router
receives at skill start (idempotency key, `hint_labels`, no success claim,
`evaluation_id` from `.arthai-eval-attempt`, a malformed id dropped), nothing
posted without a router URL or a linked row, fail-open on a dead router, and
`arth-router.sh outcome` mirroring evidence onto the linked row. Suite 68
(k2) pins `decisions.sh router-link`, `row` and `router-outcome`.

Manual smoke against a fake answer (no network):

```bash
cat > /tmp/fake.json <<'EOF'
{"model":"jev-latest","answers":{"route":{"type":"choice","choice":"bug-fix","confidence":0.93,
 "probabilities":{"bug-fix":0.965,"incident":0.0023,"ci-fix":0.0023,"pr-creation":0.0023,
 "feature-planning":0.0023,"implementation":0.0023,"qa-testing":0.0023,"code-review":0.0023,
 "research":0.0023,"sre-ops":0.0023,"restart":0.0023,"codebase-search":0.0023,"code-change":0.0023,
 "architecture":0.0023,"none":0.0023,"uncertain":0.0025}}},"usage":{"input_tokens":120,"output_tokens":0}}
EOF
ARTH_DECISIONS_MODE=enforce ARTH_DECISIONS_FAKE_RESPONSES=/tmp/fake.json CLAUDE_PLUGIN_ROOT=$PWD \
  CLAUDE_USER_PROMPT="tell me a joke" bash hooks/triage-router.sh
# → BUG FIX. Use the Skill tool to invoke the "fix" skill with the user's description.
```

## Credits

The 14-option set and their one-line descriptions, the placement of the step
(after slash commands, before the ladder), the empty-output-means-fall-through
convention, the `ARTH_DECISIONS_ROUTE` switch and the implementation-before-
planning reorder come from `feat/decisions-routing` (2026-09-18). P5b reshaped
them to the decisions-guard contract: wrapper instead of the SDK, 3 s hook deadline,
off/shadow/enforce with opt-in, decision log, `none`/`uncertain`, act/flag
thresholds, question file, redaction and size cap, single-source routing
text, tests, and this one guide in place of six.
