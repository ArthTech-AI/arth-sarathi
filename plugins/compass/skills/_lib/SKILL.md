---
name: _lib
description: "Infrastructure skill: shared helpers used by other skills. Provides usage-counter.sh (per-skill invocation counter for mode-line decay), mode-line.md (canonical UX spec), arth-router.sh / arth-memory.sh clients, decisions.sh + decisions-guard.md (the Arth Decisions wrapper and its contract), decisions-state.sh (the gate call-site command), extensions-context.sh (extension-pack emitters) and the shared decisions/ question files. Not user-invocable."
user-invocable: false
---

# _lib — Shared Skill Infrastructure

This is NOT a slash command. It is a set of shared helpers that other skills
call. There is no user-facing entry point.

## Contents

| File | Purpose |
|------|---------|
| `usage-counter.sh` | Per-skill invocation counter at `.claude/.skill-usage.json`. Drives the mode-line "show keystroke hint?" decay rule. |
| `mode-line.md` | Canonical spec for the mode-line UX surface (format, decay rule, discovery prompt). |
| `workflow-prefs.sh` | Dynamic-workflow opt-in preference (`.claude/settings.json → workflow-preferences`) + capability signals: `get-default`/`set-default`, `filecount`, `version-ok`, `disabled-how`, `enable-in`. Fails open to `auto`. |
| `workflow-guard.md` | Canonical spec for the workflow-vs-classic opt-in gate: preflight (version/enabled/model), offer-to-enable flow, recommendation heuristic, the per-skill EST table, and user-facing copy. |
| `arth-router.sh` | Fail-open arth-router client (`route` / `outcome` / `hint-outcome`). Gated on `ARTH_ROUTER_URL`; 2s timeout; silent on any failure; maps catalog model ids to spawn tiers. `hint-outcome` is R3's Arth Decisions → router label (no success claim, idempotency key `decisions-route:<id>`); `outcome` also mirrors its evidence onto the linked Arth Decisions row. |
| `decisions.sh` | The ONLY caller of the Arth Decisions decision API (`status` / `mode` / `ask` / `outcome` / `router-link` / `row` / `router-outcome` / `cell-verdict` / `stats` / `compare` / `validate-question`). Fail-open: any error ⇒ one stderr line, no stdout, exit 1; `status` and `mode` exit 0 always. Reads `.claude/.arth-decisions.env` (written by `skills/decisions-setup`) and the switch ladder. |
| `decisions.py` | `decisions.sh`'s implementation (python3 stdlib only): redaction, relevance trimming, per-backend request framing (direct / cloudflare / vercel / local / proxy) normalised to the direct shape, answer validation, append-only log rows, stats/threshold fitting. |
| `decisions-guard.md` | Canonical contract for every Arth Decisions caller: env keys, mode ladder, latency budget, request pipeline, question-file schema, log row, stats/auto-revert, offline harness, hook rules (§9), gate call sites (§10). Sibling of `workflow-guard.md`. |
| `decisions-state.sh` | The ONE command every Phase 1 gate call site runs (`decisions-guard.md` §10): `decisions-state.sh <gate> --mode $DECISIONS_MODE_RESOLVED --skill S --step T <inputs…>` → exactly `decision=<token>` + `ids=<json>`, exit 0 always; `--mode off` runs nothing (no python3); python3 or `decisions-state.py` missing → `decision=off`. `outcome <gate> --ids …` back-fills. |
| `decisions-state.py` | `decisions-state.sh`'s implementation (python3 stdlib only) and the only caller of `decisions.sh` for gates: builds each gate's state JSON from argv-named files (never stdin), computes today's `old_decision` in code, runs `decisions.sh mode --gate` then `decisions.sh ask`, applies the question file's thresholds (act/flag/clear) and prints the decision token; `decision=fallback` on any wrapper failure. Phase 1 gates: `verifier_qa verifier_pr pbt review_depth triage strategy a2 kb_dedupe`. Phase 2 selectors (`decisions-guard.md` §11): `implement_mode implement_delegation autopilot_classify fix_depth fix_review fix_pregate pr_triage pr_bugfix pr_feature pr_findings ext_rules incident_classify incident_consistency comment_size spawn_lane` — `_score()` reads Score answers (act/flag are confidence floors; sum bands use level indexes 0–3); `autopilot_classify` prints a third line `overrides=<json>`; `pr_findings`/`ext_rules` fan out with `--index N` (caps 20/30, `--count` prints the integer, third line `finding=`/`rule=`); `pr_triage --pr N` persists its ids in `.claude/.decisions-pending-outcomes.jsonl` for `outcome pr_triage --pr N --review-decision …`. |
| `extensions-context.sh` | Sourced helper for the extensions framework: `emit_extensions_context <skill>` (Markdown block for spawned-agent prompts, code-reviewer Section 0) and `emit_extensions_rules_json <skill>` (JSON array `{pack_id, rule_id, title, rule_text, remediation, applies_to_globs}` from the same pack markdown, waived rules excluded — the `--rules` input of the `ext_rules` gate). Zero overhead when `.claude/extensions/.enabled.json` is absent. |
| `decisions/verifier.json` | Shared verifier question bundle (5 nouls, act 0.85 / flag 0.15) for `/qa` Step 11 (`verifier_qa`) and `/pr` Completion Verification (`verifier_pr`). Lives here, not per skill: symlinks are dropped by the plugin compiler's `rsync --no-links`, and a copy would split calibration by `question_hash`. |
| `decisions/triage.json` | Shared test-failure triage bundle (Choice `cause` + Noul `matches_known_flaky`, act 0.8 / flag 0.5) for `hooks/post-test-summary.sh` (`ARTH_DECISIONS_CONTEXT=hook`), `/ci-fix` Step 5 and `/qa` Step 10 — gate `triage`. |
| `decisions/shared/` | Phase 2 shared risk rubric: `risk-rubric.json` (index bundle) over five single-question files `blast-radius.json`, `reversibility.json`, `confidence.json`, `domain-sensitivity.json` (Scores, /autopilot 0–3 rows as named levels, act 0.7 / flag 0.5 as CONFIDENCE floors) and `requires-migration.json` (Noul). `implement/mode.json` and `autopilot/classify.json` list the same five files by relative path → one `question_hash` per id, pooled calibration. One file per question because the loader does not nest bundles. |
| `decisions/shared/spawn-lane.json` | `spawn_lane` bundle (shared by `/implement` Step 5 and `/fix` Step 4.2-J): Choices `model_tier` (haiku / sonnet / opus / uncertain) and `effort` (low / medium / high / uncertain), act 0.8 / flag 0.6, plus the floor Nouls `shared/requires-migration.json` and `shared/touches-auth-or-payment.json` (the latter moved out of `implement/mode.json` byte-for-byte — same `question_hash`, pooled calibration). Router hints ride the same ask: shared Scores `blast-radius.json`, `domain-sensitivity.json` and Choices `tool_use_reliability_needed`, `latency_sensitivity`. One ask per worker (`/implement` Step 5, `/fix` Step 4.2-J, `/qa` G5 — test workers only, never a reviewer, red-team or verifier spawn); `old_decision` = the static `POLICY[agent_key]` lane. Ladder router → decisions → policy: **Arth Decisions JUDGES, the router DECIDES** — on EVERY enforce ask with `ARTH_ROUTER_URL` set (not only when Arth Decisions moved the lane) `decisions-state.py` consults the router once through `arth-router.sh` and the floors apply again to its answer; the outcome is forwarded to the router once. Floors in code: reviewer pins print `pinned` with no ask, a protected path is never lowered, `uncertain` → `policy`. A chosen effort is only REAL when the generated `<agent>-effort-<level>` definition exists AND the tier supports effort (Claude Code reads sub-agent effort from frontmatter only; Haiku has no effort setting at all) — the gate then prints `agent=<name>`. Every other case is recorded as `effort_status` (`not_applicable` / `env_override` / `advisory`) and left unlabelled. `options.llms` is built from the ROUTER's catalog, never from `model-policy.yml`, whose pins drift. Outcome `--result ok_first_try\|retried\|escalated\|failed --model … --effort … [--gates-passed …] [--rework-cycles N] [--failure-cause plan\|implementation\|unknown]` (a `plan` cause labels nothing, locally or at the router). |
| `decisions/implement/mode.json` | `implement_mode` bundle: shared rubric + Noul `touches_auth_or_payment` (`../shared/touches-auth-or-payment.json`). `/implement` Step 1b (recommended option + `Arth Decisions: <sum>/12` fragment only). |
| `decisions/implement/delegation.json` | `implement_delegation`: one Choice (inline / single / team / uncertain). `/implement` Step 5, before any spawn: staffing shape in enforce, today's per-layer table otherwise; outcome from Step 6d's completion verdict. |
| `decisions/autopilot/classify.json` | `autopilot_classify` bundle: shared rubric + Nouls `touches_auth_or_payment_webhook`, `requirements_vague` (printed on the `overrides=` line). `/autopilot` Phase 2 CLASSIFY; never prompts. |
| `decisions/fix/{depth,review,pregate}.json` | `fix_depth` (Choice `depth` act 0.85 + Noul `smoking_gun_traceback_present` act 0.8), `fix_review` (Noul `first_review_found_blocking_issue` act 0.3 — sequential attacker spawn in enforce), `fix_pregate` (Noul `diff_modifies_code_upstream_of_symptom`, ADVISORY line only). `/fix` Steps 1.3 / 4b / 4b.1. |
| `decisions/review-pr/{triage,bugfix,feature,findings,ext-rules,comment-size}.json` | `pr_triage` (Choices `pr_type`, `review_depth`, Score `blast_radius`, five Nouls; §10.2 PR-triage state), `pr_bugfix` (3A.2/3A.3/3A.6 Nouls), `pr_feature` (3B.1/3B.3 Nouls + advisory Score `unnecessary_complexity`), `pr_findings` (per finding: Score `severity` + three Nouls, flags only), `ext_rules` (per rule: two Nouls, advisory hints), `comment_size` (Choice `ask`, callable standalone by an external PR steward). `/review-pr` Steps 1–4, `/pr` Monitor + `/autopilot` Phase 9. |
| `decisions/incident/{classify,consistency}.json` | `incident_classify` (Choices `severity`, `type`; keyword tables are the fallback) and `incident_consistency` (Noul `routing_consistent_with_evidence` act 0.85 — enforce skips the Phase 3b challenge). `/incident` Phase 1 / 3c. |
| `decisions/eval/{cheat-marker,failed-cell,scaffold-leak,judge-pair}.json` | Phase E auxiliary annotations for `/eval` (E5): Noul `marker_is_a_genuine_cheat`, Choice `failed_cell_cause`, Noul `goal_text_leaks_the_solution`, Choice `better_diff` (Arth Decisions as one blind judge lane rater). Asked only by the eval annotation script under `scripts/lib/` (flag-only, N5) and REFUSED for any run whose config arm includes `decisions`; never part of pass/fail. |
| `review-routing.py` | Opt-in centralized PR-review routing pilot, resolved Arth Decisions token input, local execution and assessment evidence; invoked through `arth-router.sh`. No provider calls. |

## Used by

- `skills/review-pr/SKILL.md` — `review-routing.py`: opt-in `/review-pr` classic-path pilot via `arth-router.sh review-route|review-record|review-assess|review-report`; consumes resolved Arth Decisions evidence without calling the provider. Local JSONL joins suggested and executed models, measured cost, and independently assessed review quality.

- `skills/planning/SKILL.md` — Phase 0 mode line after Q1-Q4 resolve
- `skills/implement/SKILL.md` — Phase 0 mode line after redteam mode resolves
- `skills/fix/SKILL.md` — Step 1.3 mode line after investigation depth resolves
- `skills/qa/SKILL.md` — Mode line on every invocation; empty-diff picker
- `skills/tech-debt/SKILL.md` — Step 2.5 workflow-vs-classic gate (`workflow-prefs.sh` + `workflow-guard.md`)
- `skills/implement/SKILL.md` — Step 3g-r router resolution + Step 7 per-lane outcomes (`arth-router.sh`)
- `skills/goal/SKILL.md` — Phase 4 per-spawn routing + lane outcome reporting (`arth-router.sh`)
- `skills/qa/SKILL.md` — Phase 1 gates via `decisions-state.sh`: Step 3 `strategy` (per changed file, `skills/_lib/decisions/qa/strategy.json`) and `review_depth` (code-review Haiku/Sonnet, `skills/_lib/decisions/qa/review-depth.json`); Step 4b `pbt` (`--count` then one `--index N` per function, `skills/_lib/decisions/qa/pbt.json`); Step 10 `kb_dedupe` (`skills/_lib/decisions/qa/kb-dedupe.json`) and the `triage` flaky note (`decisions/triage.json`); Step 11 `verifier_qa` (`decisions/verifier.json`); A2 `a2` (`skills/_lib/decisions/qa/a2.json`). Shadow first.
- `skills/pr/SKILL.md` — Completion Verification `verifier_pr` gate via `decisions-state.sh` (`decisions/verifier.json`, shared with `/qa` Step 11) + PR-type selector (`decisions.sh`)
- `skills/review-pr/SKILL.md` — Phase 2 gates via `decisions-state.sh`: Step 1 `pr_triage` (`decisions/review-pr/triage.json`, `--pr N` → pending-outcomes line), Step 1e `emit_extensions_rules_json` + per-rule `ext_rules --index N` (`decisions/review-pr/ext-rules.json`, advisory hints), 3A `pr_bugfix` (`decisions/review-pr/bugfix.json`), 3B `pr_feature` (`decisions/review-pr/feature.json`), pre-Step-4 per-finding `pr_findings --index N` (`decisions/review-pr/findings.json`)
- `skills/implement/SKILL.md` — Step 1b `implement_mode` gate via `decisions-state.sh` (`decisions/implement/mode.json` + `decisions/shared/`); back-fills `outcome implement_mode --redteam-found` after Step 5b; Step 5 `implement_delegation` gate (`decisions/implement/delegation.json`), back-fills `outcome implement_delegation --completion` after Step 6d; both gates run headless (the red-team flag is the fallback, not a bypass); Step 5 per-worker `spawn_lane` gate (`decisions/shared/spawn-lane.json`) overrides `POLICY[...]['model']` / `['effort']` for that spawn only, back-fills `outcome spawn_lane --result` in Step 7
- `skills/fix/SKILL.md` — Step 1.3 `fix_depth`, Step 4b `fix_review` (sequential attacker spawn in enforce), Step 4b.1 `fix_pregate` advisory line via `decisions-state.sh` (`decisions/fix/*.json`); back-fills `outcome fix_depth --escalated` / `outcome fix_review --attacker-found-blocking`; Step 4.2-J `spawn_lane` gate (the implementation worker only — the swarms keep the reviewer pin), back-fills `outcome spawn_lane --result` after 4.4
- `skills/autopilot/SKILL.md` — Phase 2 CLASSIFY `autopilot_classify` via `decisions-state.sh` (`decisions/autopilot/classify.json` + `decisions/shared/`; third line `overrides=`); Phase 9 `outcome autopilot_classify --shipped-unassisted`, `outcome pr_triage --pr N --review-decision …` and the shared `comment_size` block
- `skills/incident/SKILL.md` — Phase 1 `incident_classify` (`decisions/incident/classify.json`, keyword tables as fallback) and Phase 3c `incident_consistency` (`decisions/incident/consistency.json`) via `decisions-state.sh`
- `skills/pr/SKILL.md` — post-merge Monitor: `outcome pr_triage --pr N --review-decision …` (consumes `.claude/.decisions-pending-outcomes.jsonl`) and the "Review Activity Handling" `comment_size` block (`decisions/review-pr/comment-size.json`, also callable by an external steward)
- `skills/ci-fix/SKILL.md` — Step 5 `triage` gate via `decisions-state.sh` (`decisions/triage.json`): flaky-shaped cause ≥ act → one rerun first; `real_regression` ≥ act → investigate; back-fills `outcome triage --rerun`
- `hooks/post-test-summary.sh` — `triage` gate via `decisions-state.sh triage …` under `ARTH_DECISIONS_CONTEXT=hook` (3 s deadline, `|| true`), only when `failed>0`; enforce appends one `TEST TRIAGE (decisions): <cause> <conf>` line
- `hooks/triage-router.sh` — intent Choice with `ARTH_DECISIONS_CONTEXT=hook` (3 s deadline, no fallback; `decisions.sh`)
- `hooks/session-bootstrap.sh` — block 5e briefing token `decisions: ✓ (<mode>, <backend>)` (`decisions.sh status`, read-only)
- `skills/decisions-setup/SKILL.md` — probe-on-key-entry via one `decisions.sh ask` against `skills/decisions-setup/decisions/probe.json`; the only writer of `.claude/.arth-decisions.env`
- `skills/qa-learn/SKILL.md` — "Arth Decisions decisions" stats row (`decisions.sh stats`)

## Calling from a skill

```bash
# Increment counter (returns new count)
COUNT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/usage-counter.sh" increment <skill-name>)

# Should the verbose keystroke hint be shown? ("yes" / "no")
SHOW_HINT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/usage-counter.sh" should-show-hint <skill-name>)

# Read raw counter state (count last_used)
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/usage-counter.sh" get <skill-name>
```

## Concurrency

Not thread-safe. The counter is advisory (UX hint decay only) — a lost
increment under concurrent skill invocations from `/autopilot` just delays
decay by one invocation. If concurrency hardening is needed, switch to
`flock(1)` on `.claude/.skill-usage.json`.

## Failure modes

Every error path **fails open** — the helper never blocks the calling skill:
- `jq` missing → `increment` returns "1", `should-show-hint` returns "yes"
- `last_used` unparseable on either BSD or GNU date → forces `should-show-hint=yes`
- `.skill-usage.json` missing or corrupt → `ensure_counter_file` resets to `{}`

## See also

- `docs/toolkit-cost-audit-2026-05-06.md` — the audit that motivated A1
- `mode-line.md` (this dir) — the canonical UX spec
