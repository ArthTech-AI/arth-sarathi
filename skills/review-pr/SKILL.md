---
name: review-pr
description: "Differentiated PR review — bug fix vs feature. Scope compliance, regression tests, behavior contract, knowledge base lookup. Uses the toolkit's code-reviewer agent + project-specific checks. Usage: /review-pr <#N|branch> <--type bug|feature> <--workflow|--classic> <--decisions off|shadow|enforce>"
user-invocable: true
arguments: "<#N|branch> <--type bug|feature> <--workflow|--classic> <--decisions off|shadow|enforce>"
priority: 55
verifier-hints: '{"input":["PR"],"output":["review-comment"],"checks":["manual"]}'
trigger: "review.*pr|review pull|code review|check my pr|look at.*pr|review my code"
---

# /review-pr — Differentiated PR Review

PR review that understands the difference between a bug fix and a feature.
Uses the toolkit's `code-reviewer` agent as the foundation, then layers
project-specific checks on top.

**vs the built-in `/code-review` skill**: the built-in reviews the current diff
generically, with effort levels (low→ultra cloud review), inline PR comments
(`--comment`), and auto-apply (`--fix`). What it can't carry is the project layer —
extension-pack enforcement (Section 0 BLOCKING findings), knowledge-graph context,
agent substitutions, and KB write-back. This skill provides that layer; Step 5 can
optionally *deliver* findings as inline comments via the built-in `--comment`.

**For bug fix PRs**: Scope compliance, regression test proof, behavior contract,
root cause documentation, knowledge base lookup for similar past bugs.

**For feature PRs**: Plan completeness, over-engineering check, test coverage
for new functionality, domain logic validation.

## Argument Parsing

| Input | Action |
|-------|--------|
| `/review-pr` | Review the current branch's PR (auto-detect from `gh pr view`) |
| `/review-pr #88` | Review specific PR by number |
| `/review-pr feature/auth` | Review PR for a specific branch |
| `/review-pr --type bug` | Force bug fix review mode |
| `/review-pr --type feature` | Force feature review mode |
| `/review-pr --workflow` | Force the dynamic-Workflow review fan-out (Step 1f) |
| `/review-pr --classic` | Force the sequential classic path (Step 1f) — the default |
| `/review-pr --decisions off\|shadow\|enforce` (legacy `--jev`) | Per-invocation override of the Arth Decisions mode (ladder: flag → `ARTH_DECISIONS_MODE` env → project `.claude/qa-config.json` → `.claude/.arth-decisions.env` → global `~/.arthai/config.json`; see `skills/_lib/decisions-guard.md` §3). Resolved once in A1-J via `decisions.sh mode`. `off` is byte-identical to today. Unknown value → warn and treat as unset. |

If `--type` is not provided, auto-detect from PR context (Step 1).
If neither `--workflow` nor `--classic` is given, the execution path is decided in Step 1f
(**classic is the default**).

## A1-J Arth Decisions mode — resolve once, before the mode line

Resolve the Arth Decisions mode after the mode/arguments above are parsed and before the A1 mode line prints (ladder + semantics: `skills/_lib/decisions-guard.md` §3). `DECISIONS_FLAG` is the value of `--decisions` (empty when absent):

```bash
DECISIONS_MODE_RESOLVED=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions.sh" mode --decisions "${DECISIONS_FLAG:-}" 2>/dev/null || echo off)
```

This is the only Arth Decisions call in Phase 0 (a missing wrapper resolves to `off`); the gates arrive in later phases and must read `DECISIONS_MODE_RESOLVED` rather than re-resolving. The A1 mode line prints `· Arth Decisions: {DECISIONS_MODE_RESOLVED}` on every variant, and the routing trace's `Why:` line carries `Arth Decisions: {DECISIONS_MODE_RESOLVED}` whenever it is not `off`.

## A1 Mode line — print after type is resolved

After the PR type is resolved (auto-detected from labels/title/file artifacts
in Step 1, or set by `--type`), increment usage and print the mode line per
`skills/_lib/mode-line.md` v4 ladder spec.

```bash
COUNT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/usage-counter.sh" increment review-pr)
TIER=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/usage-counter.sh" should-show-ladder review-pr)
```

**Case 1 — User passed `--type bug` or `--type feature`:**
```
🔍 /review-pr {TYPE} · --type {TYPE} from your input · Arth Decisions: {DECISIONS_MODE_RESOLVED}
```
Single line — explicit choice.

**Case 2 — Auto-detection fired AND `TIER=flashy`** (first 3 uses or after 30 days):
Render the boxed ladder showing the auto/bug/feature mode space:
```
╭─ 🔍 /review-pr · {TYPE} mode picked ─────────────────────────────
│  Why picked: {auto-detect signal — e.g. "title starts with fix:", "labels: bug,regression", ".claude/.fix-scope-lock.json present"} · Arth Decisions: {DECISIONS_MODE_RESOLVED}
│
│  Modes:  → {TYPE}     {bug-fix-checks | feature-checks}    ~18u (picked)
│            {OTHER}    {alt checklist}                      ~18u
│            auto       re-detect from PR context (default)  ~18u
│
│  Switch:  Ctrl-C, ↑, append --type {bug|feature}, Enter
╰──────────────────────────────────────────────────────────────────
```
Where `{TYPE}` is the picked mode (bug or feature) and `{OTHER}` is the alt.
Bug-fix-checks: `scope lock + regression test + mutation check + RCA`.
Feature-checks: `plan completeness + over-engineering + test coverage`.

**Case 3 — Auto-detection fired AND `TIER=dim`** (steady-state):
```
🔍 /review-pr {TYPE} · {short why} · Arth Decisions: {DECISIONS_MODE_RESOLVED} · [?] modes
```

## Execution Steps

### Step 1: Load PR Context

```bash
# Get PR details
gh pr view {N} --json number,title,body,labels,files,commits,additions,deletions,headRefName,baseRefName,reviewDecision

# Get the diff
gh pr diff {N}

# Get commit messages
gh pr view {N} --json commits --jq '.commits[].messageHeadline'
```

**1-J: Arth Decisions PR triage — `pr_triage`.** If `DECISIONS_MODE_RESOLVED` is `off`, skip this block entirely — today's behaviour (the label/title table below, then the AskUserQuestion fallback; no Arth Decisions command runs, no scratch file is written). Also skip it when `--type` was passed (explicit flags bypass every selector). Otherwise, before the table, write the inputs and ask ONE command (contract: `skills/_lib/decisions-guard.md` §11; question file `skills/_lib/decisions/review-pr/triage.json` — choice `pr_type`, choice `review_depth`, score `blast_radius`, nouls `touches_domain_logic`, `touches_public_api_or_response_shape`, `touches_auth_or_security`, `requires_migration`, `merge_blocker_likely`), parsing its two-line stdout with the shared idiom:

```bash
DECISIONS_TMP=${DECISIONS_TMP:-$(mktemp -d)}
PR_TITLE=$(gh pr view {N} --json title --jq '.title')
gh pr view {N} --json body --jq '.body' > "$DECISIONS_TMP/pr-body.md"
gh pr view {N} --json labels --jq '[.labels[].name]' > "$DECISIONS_TMP/pr-labels.json"
gh pr view {N} --json commits --jq '.commits[].messageHeadline' > "$DECISIONS_TMP/pr-commits.txt"
gh pr diff {N} > "$DECISIONS_TMP/pr.diff"
gh pr view {N} --json statusCheckRollup --jq '[.statusCheckRollup[] | (.conclusion // .state)] | if any(. == "FAILURE") then "failing" elif all(. == "SUCCESS") then "passing" else "pending" end' > "$DECISIONS_TMP/pr-ci.txt"
DECISIONS_OUT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" pr_triage --mode "$DECISIONS_MODE_RESOLVED" --skill review-pr --step 1 --pr {N} --title "$PR_TITLE" --body "$DECISIONS_TMP/pr-body.md" --labels "$(cat "$DECISIONS_TMP/pr-labels.json")" --commits "$DECISIONS_TMP/pr-commits.txt" --files "$(cat "$DECISIONS_TMP/pr-files.json")" --diff "$DECISIONS_TMP/pr.diff" --ci "$(cat "$DECISIONS_TMP/pr-ci.txt")")
DECISION=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^decision=//p')
PR_TRIAGE_IDS=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^ids=//p')
printf '%s\n' "$DECISIONS_OUT" > "$DECISIONS_TMP/router-pr-triage.txt"
```

`$DECISIONS_TMP/pr-files.json` is written (Write tool) before the call, exactly as `/qa` G3 does: one object per changed file from the `gh pr view --json files` output, `{"path","additions","deletions","kind"}`, `kind` ∈ `source|test|migration|lockfile|config|docs` by path. `--pr {N}` makes the builder persist the decision ids to `.claude/.decisions-pending-outcomes.jsonl` (one line per PR) — the outcome is owned by `/pr`'s Monitor "Review Activity Handling" (and `/autopilot` Phase 9 for its own PRs), which look the line up by PR number; **this skill makes no `pr_triage` outcome call**.

- `decision=<pr_type> <review_depth> <conf>` (enforce, e.g. `decision=bug standard 0.91`) with conf ≥0.8 → `pr_type` **replaces the label/title table below outright**: `bug` → Bug fix checklist; `feature` → Feature checklist; `refactor` · `docs` · `chore` · `dependency` → Feature checklist (today's non-bug path), the type recorded verbatim in the A1 mode line's why. Conf below 0.8, or `pr_type=uncertain` → the table decides as today.
- `decision=table <review_depth> <conf>` (pr_type between the flag and act bands, 0.6–0.8) → the label/title table below decides the TYPE exactly as today, while `<review_depth>` and the trailing words still drive Step 2's tier and the Step 3 spawns (they come from their own questions, not from `pr_type`).
- `decision=ask` (pr_type below the flag band, <0.6) → the table below; if it finds nothing, the AskUserQuestion fallback — **CONTRACT: its two options (Bug fix / Feature) and their descriptions are unchanged**.
- Trailing words (each appears only when its noul is in the act band): `auth` → Step 2's spawn is forced to the `code-reviewer` policy tier (Sonnet) whatever `<review_depth>` said; `blocker` → never skim; `domain` → also spawn `qa-domain` in Step 3 (3-J); `migration` → 3A.7's rollback assessment adds `⚠ migration present (decisions)`. Keep `PR_TRIAGE_DEPTH=<review_depth>` and `PR_TRIAGE_FLAGS="<trailing words>"` for Step 2-J.
- `decision=shadow` · `decision=fallback` · `decision=off` → today's table + prompt; Step 2 spawns at today's tier. In shadow the row is logged with the table's own pick (or `ambiguous`) as `old_decision`.

**Auto-detect PR type:**

| Signal | Type |
|--------|------|
| Labels contain `bug`, `fix`, `hotfix`, `regression` | Bug fix |
| Title starts with `fix:`, `hotfix:`, `bugfix:` | Bug fix |
| `.claude/.fix-scope-lock.json` exists locally | Bug fix (created by `/fix`) |
| `.claude/.fix-behavior-contract.md` exists locally | Bug fix (created by `/fix`) |
| Labels contain `feature`, `enhancement`, `feat` | Feature |
| Title starts with `feat:`, `feature:`, `add:` | Feature |
| `.claude/plans/{name}.md` referenced in commits | Feature |
| None of the above | Structured ask (below) |

The `/fix` artifacts exist **locally only** — written by `/fix` on this machine and deleted
by the post-merge-cleanup hook. For cross-machine reviews or after merge they are absent,
and 3A.1 falls back to manual scope analysis.

**If no signal matches**, present an AskUserQuestion with the two checklists previewed:
- **Bug fix** — scope compliance + regression test + mutation check + root-cause checks
- **Feature** — plan completeness + over-engineering + test-coverage checks

In **non-interactive contexts only**, default to feature and print a notice:
`⚠ PR type ambiguous — defaulting to feature checklist (non-interactive). Force with --type bug.`

### Step 1b: Compiled Memory Context + Knowledge Graph Query (prior context — fastest)

Before scanning, query prior decisions, conventions, and past incidents related to
the changed files. `CHANGED_FILES` and `PR_TITLE` are shared across both rungs:

```bash
CHANGED_FILES=$(gh pr view {N} --json files --jq '.files[].path' | tr '\n' ' ')
```

**Compiled Memory Context (arth-memory Tier 0.5 — if configured):** the first
rung of the 3-rung ladder (full contract: `skills/_lib/arth-memory-tier05.md`).
Attempted ONLY when both bash gates below pass — each line is a single
trivial command (a compound block trips the Bash guard):
```bash
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-memory.sh" status                            # must print "configured" — anything else → skip to the Knowledge Graph query below
grep -m1 '^ARTH_MEMORY_HEALTH=' .claude/.arth-memory.env 2>/dev/null   # must be ARTH_MEMORY_HEALTH=ok — anything else (or missing file) → skip to the Knowledge Graph query below
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-memory.sh" scope-key                          # → owner/repo; becomes the compile_context scope_key arg
```
If both gates pass, call `mcp__arth-memory__compile_context` with:
- `scope_key` — the `scope-key` output above
- `task` — the same 3-5 keywords (`{PR_TITLE} ${CHANGED_FILES}`) that the
  kg-query call below uses (extract once, reuse for both — do not derive a
  second keyword set)
- `budget: 2000`

If the tool is unavailable, errors, or returns empty: inject nothing and fall
through to the kg-query call below, unchanged.

On success: prepend the result under `## Compiled Memory Context
(arth-memory)`, `[mem:…]` citation tokens preserved verbatim, and fold it into
`KG_CONTEXT` alongside the fallback rung's output.

**Knowledge Graph query (fallback rung — fires when arth-memory is absent,
unhealthy, or returned nothing above):**

```bash
KG_SCRIPT="${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/kg-query.sh"   # plugin install: Claude Code substitutes the root at load
[ -f "$KG_SCRIPT" ] || KG_SCRIPT=".claude/skills/knowledge-graph/kg-query.sh"   # symlink install
if [ -f "$KG_SCRIPT" ]; then
    kg_result=$("$KG_SCRIPT" \
        "{PR_TITLE} ${CHANGED_FILES}" \
        --top 10 --threshold 0.3 2>/dev/null)
    kg_exit=$?
fi
```

**Parse KG results by type:**

| Node type | How it informs the review |
|-----------|--------------------------|
| `convention` | Verify PR follows coding rules (naming, patterns, error handling) |
| `pattern` | Check if new code matches established architecture patterns |
| `domain` | Validate business rules aren't violated by the change |
| `decision` | Flag if PR contradicts a prior architecture decision |
| `vocabulary` | Check naming consistency in new code |

Store as `KG_CONTEXT` — inject into code-reviewer and type-specific review prompts.

If KG is unavailable (exit 1/3 or not installed), skip gracefully — the explore-light
scan and direct KB reads in later steps provide fallback coverage.

### Step 1c-scan: Codebase Scan with explore-light (cost: 1x Haiku)

Understand what the changed code connects to — **targeted by KG results if available**:

```
subagent_type: "explore-light"
prompt: "For each of these changed files, find:
1. What imports/calls them (callers — who depends on this code?)
2. What they import/call (dependencies — what does this code depend on?)
3. Related test files (do tests exist for these files?)
4. Similar patterns elsewhere in the codebase (is this consistent?)
{If KG_CONTEXT has pattern/convention nodes:}
5. Verify these KG-referenced patterns still apply: {pattern summaries from KG}

Changed files: {list from PR diff}
Return file paths and brief descriptions."
```

This gives the code-reviewer context about blast radius — what else could break if
these files are wrong. 60x cheaper than having Opus do the exploration.

### Step 1d: Composition Loading (Registry Lookup)

Read `.claude/registry.json` and build:
```
AGENT_SUBSTITUTIONS: composition == "replace" entries with replaces_subagent_type
AGENT_AUGMENTS: composition == "augment" and integrates_with == "review-pr"
SKILL_EXTENSIONS: composition == "extend" and integrates_with == "review-pr"
```

If no registry exists, all maps are empty — generic review runs unchanged.

Apply `AGENT_SUBSTITUTIONS` to the code-reviewer spawn in Step 2.
Spawn `AGENT_AUGMENTS` in Step 2 alongside the generic reviewer — they add
project-specific review checks (e.g., auth-pattern compliance, domain rule validation).

### Step 1e: Load Extension Context (opt-in compliance packs)

If this project has opted into compliance/security/testing extension packs, inject the active rules into `code-reviewer`'s prompt. Zero overhead if no packs are enabled.

```bash
source "$(pwd)/skills/_lib/extensions-context.sh" 2>/dev/null || \
  source "${CLAUDE_PLUGIN_ROOT}/skills/_lib/extensions-context.sh" 2>/dev/null || true
EXT_CONTEXT=$(emit_extensions_context "review-pr" 2>/dev/null || echo "")
```

If `$EXT_CONTEXT` is non-empty, prepend it to the code-reviewer agent's prompt in Step 2 (and to any AGENT_AUGMENTS) as the leading section. The reviewer's Section 0 instructions explain how to consume the block (see `agents/code-reviewer.md`).

If empty, omit — don't add an empty `## Active Compliance Extensions` header to the prompt.

**1e-J: Arth Decisions extension-rule hints — `ext_rules` (advisory only).** If `DECISIONS_MODE_RESOLVED` is `off`, skip this block entirely — today's behaviour (Section 0 consumes the raw `EXT_CONTEXT` block unchanged; no Arth Decisions command runs, no scratch file is written). Also skip it when no pack is enabled (`EXT_CONTEXT` empty). Otherwise the JSON emitter — `emit_extensions_rules_json`, sibling of the markdown emitter in the same `extensions-context.sh` already sourced above, same enabled-file guard and pack filter — supplies the rule list, and the gate is asked once per rule, cap 30 (question file `skills/_lib/decisions/review-pr/ext-rules.json`, nouls `rule_applicable_to_this_diff`, `diff_violates_rule`):

```bash
DECISIONS_TMP=${DECISIONS_TMP:-$(mktemp -d)}
emit_extensions_rules_json "review-pr" > "$DECISIONS_TMP/ext-rules.json"
gh pr diff {N} > "$DECISIONS_TMP/pr.diff"
```

```bash
N=$(jq '[length, 30] | min' "$DECISIONS_TMP/ext-rules.json")
for i in $(seq 0 $((N - 1))); do
  RULE_ID=$(jq -r ".[$i].rule_id" "$DECISIONS_TMP/ext-rules.json")
  DECISIONS_OUT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" ext_rules --mode "$DECISIONS_MODE_RESOLVED" --skill review-pr --step 1e --rules "$(cat "$DECISIONS_TMP/ext-rules.json")" --diff "$DECISIONS_TMP/pr.diff" --index "$i")
  DECISION=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^decision=//p')
done
```

Per rule: `decision=applies violates <conf>` → hint line `- {RULE_ID}: likely violated ({conf}) — verify`; `decision=applies ok` → `- {RULE_ID}: applies, no violation seen`; `decision=na` → no line; `decision=shadow` · `decision=fallback` · `decision=off` → no line. When at least one hint line exists, append them to the code-reviewer prompt (Step 2, the Step 2-W `extensions` task brief, and any `AGENT_AUGMENTS`) **after** the `## Active Compliance Extensions` block, under the header `## Arth Decisions extension hints (advisory)` — `agents/code-reviewer.md` treats them as hints to verify, never as findings. This gate ships strictly advisory in Phase 2: it never blocks, never skips a spawn, never changes a verdict, and never sees the waiver list (a waived rule may produce an ignorable hint; Section 0's own waiver step still suppresses it). No outcome call in Phase 2.
Run `SKILL_EXTENSIONS` at their phase:
- `pre-baseline`: before review starts (e.g., load additional context)
- `post-baseline`: after standard review, before type-specific review
- `post-main`: after all reviews complete, as final gate (e.g., compliance check)

### Step 1f: Execution-Mode Decision (workflow vs classic)

The review fan-out (Steps 2+3 finding GENERATION) is **workflow-capable**: it can run
either as today's sequential agent spawns (classic) or as one dynamic Workflow of parallel
isolated review dimensions returning structured findings (workflow). Decide the path here,
ONCE. Full gate spec: `skills/_lib/workflow-guard.md`. The mutation check (3A.4) and
Step 5 always run OUTSIDE the workflow and are identical in both paths — only the source
of findings changes; Step 4's report shape and the verdict vocabulary never do.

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
     (`Workflows disabled in <path> — running classic review.`), `PATH=classic`, gate done.
   - `env` → inform `Workflows off via CLAUDE_CODE_DISABLE_WORKFLOWS=1 — unset to enable`;
     `PATH=classic`, gate done.

4. **Default resolution** — `EXECUTION_MODE="on"` → `PATH=workflow`. Otherwise
   (`EXECUTION_MODE="auto"`: no flag and no/auto pref) → `PATH=classic`. **Classic is the
   default** — a deliberate deviation from workflow-guard's tier default ("on" for
   review-pr, §4.1) until the workflow review path is validated; recorded in the
   workflow-guard EST table note.

5. **Route** — `PATH=workflow` → Steps 2+3 run as the Workflow variant in **Step 2-W**,
   wrapped in try/catch: on ANY Workflow failure, fall back to the classic Steps 2+3
   silently with one log line — `Workflow unavailable — running classic review.` —
   (workflow-guard §6: classic is always the floor). `PATH=classic` → Steps 2+3 as written,
   with the `REVIEW-SUMMARY:` trailer required from the code-reviewer (Step 2).

### Step 2: Standard Review (ALL PRs)

Spawn the code-reviewer agent (apply `AGENT_SUBSTITUTIONS['code-reviewer']` if a custom reviewer exists, otherwise use default `code-reviewer`).

**2-J: Tier.** `POLICY` is `model-policy.yml`, read once here (CLAUDE.md spawn-call contract). The spawn's `model:` is one of exactly two lines:

```
model: "{POLICY['code-reviewer']['model'] or 'sonnet'}"          # default — today's pinned tier; also forced by a trailing `auth` word from 1-J
model: "{POLICY['code-reviewer-skim']['model'] or 'haiku'}"     # ONLY when 1-J decided `<type> skim <conf>` with conf ≥0.8 AND `PR_TRIAGE_FLAGS` carries neither `auth` nor `blocker`
```

**Never downgrade on low confidence**: the skim line is taken only for `review_depth=skim` at confidence ≥0.8 with `merge_blocker_likely` and `touches_auth_or_security` outside their act bands (`skills/_lib/decisions/review-pr/triage.json`); everything else — `standard`, `deep`, `uncertain`, a low-confidence `skim`, missing or invalid probabilities, `shadow`, `fallback`, `off`, `--type` passed — keeps the default line. The skim tier changes only the model, never the prompt or the scope, and applies only when the resolved `subagent_type` is the toolkit's `code-reviewer` (an `AGENT_SUBSTITUTIONS` reviewer keeps its own frontmatter tier). The Step 2-W Workflow tasks have no per-task model option and always run at the default tier.

**2-R: Optional centralized routing pilot (classic, toolkit code-reviewer only).**
Default `ARTH_ROUTER_REVIEW_MODE=off` makes no router call. `shadow` observes a
suggestion and runs the exact Step 2-J baseline; `enforce` may use a validated
router response. Skip for Workflow, agent substitutions, explicit model overrides,
and Arth Decisions off/shadow/fallback/ask tokens. Do not ask Arth Decisions again. This pilot tests
whether account policy/capacity adds value beyond the existing Arth Decisions skim decision.

Resolve Step 2-J's baseline FIRST. Map that alias to its exact catalog ID using
`ARTH_ROUTER_REVIEW_MODELS` (JSON map with `haiku`, `sonnet`, `opus` keys); absent
mapping means skip, never guess a version. `ARTH_ROUTER_REVIEW_PLATFORM` must name
the platform actually executing this Claude Code session; absent means skip.
The allowed LLM list contains only configured models this session can execute.
Use `$DECISIONS_TMP/router-pr-triage.txt`, saved in Step 1-J before later gates overwrite
`DECISIONS_OUT`. If it is absent, skip the pilot. Use a fresh head SHA; the review key is
`repo#PR@SHA`.

```bash
REVIEW_ROUTE=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-router.sh" review-route --gate-output "$DECISIONS_TMP/router-pr-triage.txt" --baseline "$REVIEW_BASELINE_LLM" --llms "$REVIEW_ALLOWED_LLMS_JSON" --platform "$ARTH_ROUTER_REVIEW_PLATFORM" --repo "$REPO_SLUG" --review-key "$REVIEW_KEY" --evidence ".claude/qa-knowledge/review-routing.jsonl")
```

Parse JSON; never eval its text. `action=observe` or `baseline`: use Step 2-J's
model unchanged. `action=execute`: use `model_alias` and `decision.effort` for
this spawn, retaining `attempt_id` and `decision_id`; if the executor cannot
honor the exact model/platform, do not treat it as executed. `action=denied`:
stop this spawn and explain the policy refusal; never bypass it with a local
fallback. These constraints do not change review prompts, checklists, or findings.
The router preserves at least the baseline catalog quality; that prior is not a
measured defect-detection guarantee. Missing capability/version in a response
falls back locally, allowing toolkit/server upgrades in either order.

After the reviewer returns, record the ACTUAL catalog model and platform, and
whether it completed. Keep costs absent unless attributed by execution telemetry;
never substitute the router estimate. Include all retries/escalations in the
measured review cost and final actual model, recording the attempt chain in the
assessment source when independently assessed. Do not infer adequate review from
an APPROVE verdict, passing tests, or zero findings. A later independent human or
held-out evaluation uses `review-assess --attempt-id ID --evidence PATH
--adequate yes|no --missed-blockers N --assessment-source SOURCE`; until then
quality stays unknown. Record each attempt once,
after collecting available evidence (the same attempt ID is idempotent).

```bash
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-router.sh" review-record --attempt-id "$REVIEW_ATTEMPT_ID" --actual-llm "$ACTUAL_REVIEW_LLM" --platform "$ACTUAL_REVIEW_PLATFORM" --completed true --evidence ".claude/qa-knowledge/review-routing.jsonl"
```

Only call record when route returned an `attempt_id`. Optional `--input-tokens`,
`--output-tokens`, `--cache-read-tokens`, and `--cache-write-tokens` require
`--telemetry-source` identifying the actual execution receipt. Input tokens
exclude the separately reported cache counters. Use only attributed counts for
the actual model/platform; leave unavailable counters absent rather than zero.
Do not aggregate retries across different models under one model's counters.
These records do not establish complete account capacity coverage.
This local execution record
is separate from Arth Decisions' PR-verdict labels and from `/outcome`: shadow suggestions
must not charge or train the suggested model as though it ran. Retry the routing
step for a new review run; the review key stays the same for paired comparisons.


Also spawn any `AGENT_AUGMENTS` where `integrates_with == "review-pr"` — these run alongside the generic reviewer, adding project-specific checks. Give them the same context plus: "Focus on project-specific conventions and domain rules the generic reviewer may miss. Don't duplicate standard code quality checks."

Provide the PR diff, project context, AND explore-light findings:

```
Agent prompt:
- PR diff: {diff}
- PR description: {body}
- Project profile: {.claude/project-profile.md if exists}
- Coding conventions: {.claude/knowledge/shared/conventions.md if exists}
- Prior knowledge: {KG_CONTEXT — decisions, patterns, conventions from knowledge graph}

Review for:
1. Code quality — naming, formatting, error handling per project conventions
2. Security — OWASP top 10, auth checks, input validation, SQL injection
3. Test coverage — new code has tests, existing tests still relevant
4. Architecture — SOLID, separation of concerns, no unnecessary coupling
5. Consistency with prior decisions — does this PR contradict any architecture
   decisions or patterns from the knowledge graph? If so, flag it.

End your review with exactly one machine-countable summary line:
REVIEW-SUMMARY: critical=N high=M blocking_ext=K
```

Collect the standard review output. The `REVIEW-SUMMARY:` trailer feeds Step 4's summary
table and verdict without prose parsing (classic-path analogue of the workflow schema).

### Step 2-W: Review Fan-out — Workflow path

Runs INSTEAD of the sequential Steps 2+3 review spawns when `PATH=workflow` (Step 1f).
`KG_CONTEXT` (1b), explore-light findings (1c), `AGENT_SUBSTITUTIONS`/`AGENT_AUGMENTS`
(1d), and `EXT_CONTEXT` (1e) are computed once, BEFORE the Workflow, and injected into the
tasks — the workflow injects, never reinterprets, EXT_CONTEXT. The mutation check (3A.4)
stays outside the workflow (it mutates a checkout — workflow agents are read-only fan-out).

```js
export const meta = {
  name: 'review-pr-fanout',
  description: 'Parallel PR review: quality/architecture, security/coverage, type-specific, domain, extensions',
  phases: [{ title: 'Review' }, { title: 'Merge' }],
}

// Built once in Steps 1-1e: diff, PR body, project profile, conventions, KG_CONTEXT, explore-light findings
const CONTEXT = `{shared review context}`
const EXT     = `{EXT_CONTEXT — empty string if no packs enabled}`

const FINDINGS = {
  type: 'object', additionalProperties: false, required: ['findings'],
  properties: { findings: { type: 'array', items: {
    type: 'object', additionalProperties: false,
    required: ['severity','axis','file','line','risk','fix'],
    properties: {
      severity: { type: 'string', enum: ['CRITICAL','HIGH','MEDIUM','LOW'] },
      axis:     { type: 'string' },   // quality | security | type-specific | domain | extension
      file:     { type: 'string' },
      line:     { type: ['integer','string'] },
      risk:     { type: 'string' },
      fix:      { type: 'string' },
      ext_rule: { type: ['string','null'] },  // "[EXT:pack/rule]" id when axis=extension, else null
    } } } },
}

// Apply AGENT_SUBSTITUTIONS to agentType exactly as in classic Step 2.
const REVIEWER = '{AGENT_SUBSTITUTIONS["code-reviewer"] or "code-reviewer"}'
const DIMENSIONS = [
  { key: 'standard', agentType: REVIEWER, brief: `{Step 2 axes 1+4+5: quality, architecture, prior-decision consistency}` },
  { key: 'security', agentType: REVIEWER, brief: `{Step 2 axes 2+3: OWASP/auth/input validation/SQL injection + test coverage}` },
  { key: 'type',     agentType: REVIEWER, brief: `{bug: 3A.1-3A.3 + 3A.5-3A.7 criteria verbatim | feature: 3B.1-3B.3 criteria verbatim}` },
]
// Feature PR touching domain code → push { key: 'domain', agentType: 'qa-domain', brief: `{3B.4 criteria}` }
// EXT non-empty → push { key: 'extensions', agentType: REVIEWER, brief: EXT + `{Section 0 consumption rules}` }
// Each AGENT_AUGMENTS entry → one extra task with its registered prompt focus

phase('Review')
const results = await parallel(DIMENSIONS.map(d => () => agent(
  CONTEXT + '\n\n## Your review dimension\n' + d.brief + '\n\nReturn file-cited findings only. Do NOT modify code.',
  { label: 'review:' + d.key, phase: 'Review', schema: FINDINGS, agentType: d.agentType }
)))

phase('Merge')
const seen = new Set(); const merged = []
for (const f of results.filter(Boolean).flatMap(r => r.findings)) {
  const k = f.axis + '|' + f.file + '|' + f.line
  if (!seen.has(k)) { seen.add(k); merged.push(f) }
}
return { findings: merged }
```

The returned `findings` array is the input to Step 4 — treat it exactly like the gathered
classic outputs (axis maps to the report sections; `ext_rule` entries keep their BLOCKING
semantics). On any Workflow error, warn `Workflow unavailable — running classic review.`
and fall back to the classic Steps 2+3.

### Step 3: Type-Specific Review

**3-J: `domain` word from 1-J.** When the `pr_triage` decision carried a trailing `domain` word (`touches_domain_logic` in its act band), spawn `qa-domain` for this PR whatever its type — 3B.4's spawn and prompt, a NEW spawn beside the Step 2 reviewer, never a substitution. `decision=shadow` · `decision=fallback` · `decision=off` (or no `domain` word) → 3B.4's own trigger decides as today.

#### 3A: Bug Fix Review

If PR type is `bug`:

**3A.1: Scope compliance**

If `.claude/.fix-scope-lock.json` exists (created by `/fix` Step 2.3, schema below):

```json
{
  "fix_zone": ["{file1}", "{file2}", "{test_file}"],
  "watch_zone": ["{file3}", "{file4}"],
  "frozen_zone_patterns": ["migrations/*", "frontend/*", "*.lock"]
}
```

**Zone semantics**: `fix_zone` and `watch_zone` are **exact file-path lists**;
`frozen_zone_patterns` are **globs** documenting known-frozen areas. Classification per
changed file: in `fix_zone` → allowed; in `watch_zone` → needs justification; **anything
else is frozen** — whether or not it matches a `frozen_zone_patterns` glob.

```bash
LOCK=.claude/.fix-scope-lock.json

# Get files changed in PR
CHANGED_FILES=$(gh pr view {N} --json files --jq '.files[].path')

# Check each file against zones (exact-path membership)
for file in $CHANGED_FILES; do
  if jq -e --arg f "$file" '.fix_zone | index($f)' "$LOCK" >/dev/null; then
    echo "✓ $file — Fix Zone (allowed)"
  elif jq -e --arg f "$file" '.watch_zone | index($f)' "$LOCK" >/dev/null; then
    echo "⚠ $file — Watch Zone (needs justification)"
  else
    echo "✗ $file — FROZEN ZONE VIOLATION"
  fi
done
```

If scope lock doesn't exist (fix was done without `/fix`), analyze the diff manually:
- Is the change minimal? (fewer files = better for bug fixes)
- Are unrelated files modified? Flag them.
- Are migration files modified? Flag as high risk.

**3A-J: Arth Decisions bug-fix checklist — `pr_bugfix` (feeds 3A.2, 3A.3, 3A.6).** If `DECISIONS_MODE_RESOLVED` is `off`, skip this block entirely — today's behaviour (the manual ✓/✗ checks in 3A.2, 3A.3 and 3A.6 decide alone; no Arth Decisions command runs, no scratch file is written). Otherwise ONE ask over the PR body, the candidate test hunks and the diff (question file `skills/_lib/decisions/review-pr/bugfix.json`: body nouls `root_cause_described`, `location_specified`, `trigger_condition_documented`, `explains_why_tests_missed`, plus `hunk_is_a_real_test` and `changes_response_shape`):

```bash
DECISIONS_TMP=${DECISIONS_TMP:-$(mktemp -d)}
gh pr view {N} --json body --jq '.body' > "$DECISIONS_TMP/pr-body.md"
gh pr diff {N} > "$DECISIONS_TMP/pr.diff"
grep -B3 -A20 -E '^\+.*(def test_|it\(|test\(|@test|func Test|\.test\.)' "$DECISIONS_TMP/pr.diff" > "$DECISIONS_TMP/pr-test-hunks.txt"
DECISIONS_OUT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" pr_bugfix --mode "$DECISIONS_MODE_RESOLVED" --skill review-pr --step 3A --body "$DECISIONS_TMP/pr-body.md" --test-hunks "$DECISIONS_TMP/pr-test-hunks.txt" --diff "$DECISIONS_TMP/pr.diff")
DECISION=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^decision=//p')
```

- `decision=ok` → nothing changes; the manual checks still print their own marks.
- `decision=missing:<noul,noul>` → each named noul becomes an added ✗ row suffixed `(decisions)`: the four body nouls map onto the four 3A.2 lines in order (Root cause described / Location specified / Trigger condition documented / Why existing tests missed it); `hunk_is_a_real_test` → 3A.3's `✗ CRITICAL: No regression test found` line (the grep matches were not real tests). A trailing ` response_shape` word (printed when `changes_response_shape` is in its act band — it is never listed inside `missing:`) → 3A.6's `⚠ Breaking change detected` block. Rows are ADDED beside the reviewer's own findings — Arth Decisions labels never rewrite, suppress or re-grade anything the code-reviewer agent or the manual checks produced.
- `decision=shadow` · `decision=fallback` · `decision=off` → nothing printed changes.
- No outcome call here: the checklist shares `pr_triage`'s review-decision ground truth, back-filled once by `/pr` (Decision d).

**3A.2: Root cause documentation**

Check the PR body for root cause:
```
Required in PR body for bug fixes:
✓/✗ Root cause described (not just "fixed X" but "X happened because Y")
✓/✗ Location specified (file:line)
✓/✗ Trigger condition documented (when does the bug occur?)
✓/✗ Why existing tests missed it
```

If any are missing, flag as review comment.

**3A.3: Regression test verification**

```bash
# Find new test files/functions in the diff — patterns cover pytest, jest/mocha,
# bash (bats @test + this repo's tests/suites/*.sh), and Go
NEW_TESTS=$(gh pr diff {N} | grep -E '^\+.*(def test_|it\(|test\(|@test|func Test|\.test\.)' | head -10)

# Also count new files under test directories (bash regression tests are whole files)
NEW_TEST_FILES=$(gh pr diff {N} | grep '^+++ b/' | grep -E 'tests?/|spec/|__tests?__/' | head -10)

# Verify each match is actually a test, not a string literal or comment — read the
# surrounding diff hunk before concluding.

# Check: do new tests exist?
if [ -z "$NEW_TESTS" ] && [ -z "$NEW_TEST_FILES" ]; then
  echo "✗ CRITICAL: No regression test found. Bug fixes MUST include a regression test."
fi
```

If `.claude/.fix-behavior-contract.md` exists, check that:
- Every "MUST CHANGE" row has a corresponding new test
- Every "MUST NOT CHANGE" row has an existing test that still passes

**3A.4: Mutation test check**

If the regression test exists, verify it actually catches the bug — the test must FAIL
without the fix and PASS with it. This proves the test is meaningful, not just a green
checkbox. The PR's fix is **committed** on its branch, so it cannot be un-applied with
`git stash` — instead, revert the fix files to their merge-base state inside an isolated
worktree.

**Rule: NEVER stash, checkout, or otherwise modify the user's working tree for this
check.** All mutation happens in a throwaway worktree.

Preconditions (all required — otherwise skip with a reason):
1. A regression test was identified in 3A.3
2. The project's test runner is known — resolve the command from CLAUDE.md's **Test
   Commands** table (e.g., `pytest tests/`, `npm test`, `bash tests/run.sh --suite NN`,
   `go test ./...`). Do NOT assume pytest. If no table entry covers the test file, ask
   the user for the command (interactive) or skip with a note.

Procedure:

```bash
# 1. Isolated checkout — EnterWorktree if available, else plain git worktree
EnterWorktree                          # fallback: git worktree add ../review-pr-mutation-{N} && cd into it
gh pr checkout {N}                     # needs network + gh auth
HEAD_SHA=$(git rev-parse HEAD)
BASE=$(gh pr view {N} --json baseRefName --jq '.baseRefName')

# 2. Un-apply the fix: restore the fix files to their merge-base state.
#    Use the scope lock's fix_zone list if present; otherwise all changed
#    non-test files. The new regression test file stays at PR state.
git checkout "$(git merge-base HEAD "origin/$BASE")" -- {fix_zone files (excluding the test file)}

# 3. Run the test — should FAIL without the fix
{test command} {new_test_file}
RESULT_WITHOUT=$?

# 4. Restore the PR state
git checkout "$HEAD_SHA" -- .

# 5. Run the test — should PASS with the fix
{test command} {new_test_file}
RESULT_WITH=$?

ExitWorktree                           # fallback: git worktree remove the throwaway checkout
```

Interpretation:

```bash
if [ $RESULT_WITHOUT -eq 0 ]; then
  echo "✗ CRITICAL: Regression test PASSES without the fix — test doesn't catch the bug"
elif [ $RESULT_WITH -ne 0 ]; then
  echo "✗ CRITICAL: Regression test FAILS with the fix — fix is broken"
else
  echo "✓ Regression test: fails without fix, passes with fix (mutation check passed)"
fi
```

If any precondition fails, or the worktree can't be created (non-git context, no network
or `gh` auth for the checkout): do NOT improvise with `git stash` or `git checkout` in the
user's tree — record `⚠ Mutation check skipped: {reason}` in the Step 4 summary table and
continue.

**3A.5: Knowledge base lookup** (KG first, then grep fallback)

```bash
# FIRST: Check knowledge graph for prior incidents and bug patterns
# Intentionally stays on the local bug-pattern KG only — arth-memory's compile_context
# ladder covers conventions/decisions context at the primary site (Step 1b, KG_CONTEXT);
# this site is a separate, narrower bug-pattern query and is not part of the Tier 0.5 ladder.
KG_SCRIPT="${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/kg-query.sh"   # plugin install: Claude Code substitutes the root at load
[ -f "$KG_SCRIPT" ] || KG_SCRIPT=".claude/skills/knowledge-graph/kg-query.sh"   # symlink install
if [ -f "$KG_SCRIPT" ]; then
    # Query specifically for domain rules and past decisions about these files
    kg_bugs=$("$KG_SCRIPT" \
        "bug fix ${CHANGED_FILES} ${root_cause_keywords}" \
        --top 5 --type domain --threshold 0.3 2>/dev/null)
fi

# THEN: Search QA knowledge for similar past bugs (Tier 2 — grep-then-read)
for file in $CHANGED_FILES; do
  grep -rl "$file" .claude/qa-knowledge/incidents/ 2>/dev/null
done

# Search for similar root cause patterns
grep -i "{root_cause_keywords}" .claude/qa-knowledge/bug-patterns.md 2>/dev/null

# Search topic wikis for domain context on changed code areas
for idx in .claude/wikis/*/wiki/index.md; do
  grep -li "{domain_keywords_from_changed_files}" "$idx" 2>/dev/null
done
# If matches found, read matching wiki pages for domain constraints
```

If similar past bugs found:
```
⚠ This area has had bugs before:
  • 2026-03-15: token expiry timezone issue (same file)
  • 2026-02-28: null session crash (same module)
  Consider: is this a recurring pattern? Should we add a broader fix?
```

**3A.6: Breaking change assessment**

If the fix modifies API endpoints, response formats, or public interfaces:
```
⚠ Breaking change detected:
  - POST /auth/refresh response format changed (added error_code field)
  - Consider: will existing clients handle this?
  - Consider: should this be versioned? (/api/v2/auth/refresh)
```

**3A.7: Rollback safety**

```
Rollback assessment:
  ✓ No migration changes — safe to revert commit
  ✓ No schema changes — no data impact on revert
  ✗ If migration exists: "Reverting requires a down migration"
  ✗ If data was modified: "Reverting may leave orphan records"
```

#### 3B: Feature Review

If PR type is `feature`:

**3B.1: Plan completeness**

`{feature-name}` is derived from the plan referenced in the PR's commits (the Step 1
auto-detect signal). If no plan is referenced in the commits, skip 3B.1 and note
"no plan referenced — plan completeness not assessed" in the Step 4 summary table.

If `.claude/plans/{feature-name}.md` exists:
```bash
# Read the plan
cat .claude/plans/{feature-name}.md

# Compare planned tasks vs implemented
# Check: every task in the plan has corresponding code changes
# Check: no unplanned code changes (scope creep)
```

Flag:
- ✗ Planned feature X not implemented
- ✗ Unplanned change Y added (scope creep)
- ⚠ Planned feature Z partially implemented

**3B-J: Arth Decisions feature checklist — `pr_feature` (feeds 3B.1, 3B.2 advisory, 3B.3).** If `DECISIONS_MODE_RESOLVED` is `off`, skip this block entirely — today's behaviour (3B.1's manual plan comparison and 3B.3's file-ratio check decide alone; no Arth Decisions command runs, no scratch file is written). Also skip it when no plan is referenced (the gate needs `--plan`; 3B.1 already notes "not assessed"). Otherwise ONE ask (question file `skills/_lib/decisions/review-pr/feature.json`: nouls `task_implemented_in_diff` per plan task, `has_corresponding_test` per new non-test file, score `unnecessary_complexity`). `$DECISIONS_TMP/pr-new-files.json` is written (Write tool) first: `["path", …]` — the new non-test files (`--- /dev/null` hunks, the same set 3B.3's `NEW_CODE` grep produces):

```bash
DECISIONS_TMP=${DECISIONS_TMP:-$(mktemp -d)}
gh pr diff {N} > "$DECISIONS_TMP/pr.diff"
DECISIONS_OUT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" pr_feature --mode "$DECISIONS_MODE_RESOLVED" --skill review-pr --step 3B --plan ".claude/plans/{feature-name}.md" --diff "$DECISIONS_TMP/pr.diff" --new-files "$(cat "$DECISIONS_TMP/pr-new-files.json")")
DECISION=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^decision=//p')
```

- `decision=ok` → nothing changes.
- `decision=gaps:<task_ids>` → each plan task id becomes an added ✗ row in 3B.1's flag list — `✗ Planned task <id> not implemented (decisions)`. A trailing ` untested` word (printed when `has_corresponding_test` is at or below its flag band for the new non-test files) → one ✗ row in 3B.3 — `✗ new non-test files lack a corresponding test (decisions)`. Added beside the manual rows, never replacing them.
- trailing ` complexity <level>` → ONE advisory line in 3B.2 — `⚠ decisions: unnecessary_complexity <level> — advisory` — it never blocks, never downgrades a verdict.
- `decision=shadow` · `decision=fallback` · `decision=off` → nothing printed changes. No outcome call (shares `pr_triage`'s ground truth).

**3B.2: Over-engineering check**

Look for signs of unnecessary complexity:
- Abstractions for one-time operations
- Feature flags for first-time features
- Generic frameworks where a specific solution would do
- Configuration options nobody asked for
- "Future-proofing" not in the plan

```
⚠ Possible over-engineering:
  - AbstractTokenProviderFactory — only one implementation exists
  - Consider: use a simple function instead of a class hierarchy
```

**3B.3: New functionality test coverage**

```bash
# Find new non-test files
NEW_CODE=$(gh pr diff {N} | grep "^+++ b/" | grep -v test | grep -v __test__)

# Find new test files
NEW_TESTS=$(gh pr diff {N} | grep "^+++ b/" | grep -E "test|spec|__test__")

# Check ratio: new code should have proportional new tests
```

If new endpoints/components have no tests, flag as critical.

**3B.4: Domain logic validation**

If the feature touches domain-specific code:
- Spawn `qa-domain` agent to validate business rule consistency
- Check enum/status consistency across layers
- Verify state machine transitions are valid

### Step 4: Compile Review Report

**4-J: Arth Decisions finding triage — `pr_findings` (the single convergence point for both paths).** If `DECISIONS_MODE_RESOLVED` is `off`, skip this block entirely — today's behaviour (compile the report from the gathered findings as-is; the Summary table's Arth Decisions column reads `—`; no Arth Decisions command runs, no scratch file is written). Otherwise this runs here, and only here, on the ONE findings array both paths produce: classic (Steps 2+3 outputs, parsed into the Step 2-W `FINDINGS` item shape) or workflow (Step 2-W's returned `merged` array, unchanged). One ask per finding, cap 20 (question file `skills/_lib/decisions/review-pr/findings.json`: score `severity`, nouls `is_specific_and_actionable`, `duplicate_of_finding_k`, `pre_existing_not_introduced_by_diff`). `$DECISIONS_TMP/pr-findings.json` is written (Write tool) first: `[{severity, axis, file, line, risk, fix, ext_rule}, …]` in report order.

```bash
DECISIONS_TMP=${DECISIONS_TMP:-$(mktemp -d)}
gh pr diff {N} > "$DECISIONS_TMP/pr.diff"
N=$(jq '[length, 20] | min' "$DECISIONS_TMP/pr-findings.json")
for i in $(seq 0 $((N - 1))); do
  DECISIONS_OUT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" pr_findings --mode "$DECISIONS_MODE_RESOLVED" --skill review-pr --step 4 --findings "$(cat "$DECISIONS_TMP/pr-findings.json")" --index "$i" --diff "$DECISIONS_TMP/pr.diff")
  DECISION=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^decision=//p')
done
```

Per finding (index `i`, 0-based; findings beyond the cap get `—`):
- `decision=agree` → Arth Decisions cell `—`.
- `decision=disagree:<level>` → Arth Decisions cell `disagree:<level> (#i)` — the reviewer's own severity label stays exactly as written; Arth Decisions' level is a visible flag, never a rewrite, never a suppression.
- trailing ` duplicate:<k>` / ` pre_existing` / ` vague` → appended to the same cell (`duplicate:2 (#5)`, `pre_existing (#7)`, `vague (#3)`); the finding is still reported in full.
- `decision=shadow` · `decision=fallback` · `decision=off` → the Arth Decisions column reads `—` on every row.

Flags land in the **Arth Decisions** column of the Summary table below, on the row whose check the finding belongs to (Code quality / Security / Test coverage / type-specific rows). Everything else — the report sections, every finding and its label, the verdict, and the `REVIEW-SUMMARY:` trailer — is unchanged. No outcome call: per-finding accuracy has no external ground truth in Phase 2 (`--human-kept` stays `null` pending a manual audit).

```markdown
## PR Review: #{number} — {title}

**Type**: {bug fix | feature}
**Risk**: {low | medium | high | critical}

### Standard Review
{code-reviewer agent output — quality, security, architecture}

### {Bug Fix | Feature} Specific Review

{Type-specific findings from Step 3}

### Summary

| Check | Status | Notes | Arth Decisions |
|-------|--------|-------|-----|
| Code quality | ✓/⚠/✗ | {notes} | {— or 4-J flags} |
| Security | ✓/⚠/✗ | {notes} | {— or 4-J flags} |
| Test coverage | ✓/⚠/✗ | {notes} | {— or 4-J flags} |
| Scope compliance | ✓/⚠/✗ | {notes} (bug only) | — |
| Regression test | ✓/⚠/✗ | {notes} (bug only) | {— or 4-J flags} |
| Mutation check | ✓/⚠/✗ | {notes} (bug only) | — |
| Root cause documented | ✓/⚠/✗ | {notes} (bug only) | {— or 4-J flags} |
| Plan completeness | ✓/⚠/✗ | {notes} (feature only) | {— or 4-J flags} |
| Over-engineering | ✓/⚠/✗ | {notes} (feature only) | {— or 4-J flags} |

### Verdict

{APPROVE | REQUEST CHANGES | COMMENT}

{If REQUEST CHANGES: specific list of what must change before merge}
```

### Step 5: Post Review Actions

**Order matters (#311): write what you learned, THEN post.** The GitHub post is the run's
reward — anything sequenced after it tends to get skipped. KB and KG write-back therefore
come first.

**5.1: Update knowledge base**

Append to `.claude/knowledge/skills/review-pr.md`:
```markdown
### {date} — PR #{number} ({type})
**Files**: {changed_files}
**Findings**: {key_findings_summary}
**Patterns**: {any recurring patterns noticed}
```

If reviewing a bug fix, check if the same file area has been reviewed before.
If patterns emerge (e.g., "auth.py has had 3 bug fix PRs in 2 months"),
flag it as a systemic issue.

**5.2: Reinforce knowledge graph** (if available):
```bash
# Write review findings that surface new patterns or conventions
KG_WRITE="${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/kg-write.sh"   # plugin install: Claude Code substitutes the root at load
[ -f "$KG_WRITE" ] || KG_WRITE=".claude/skills/knowledge-graph/kg-write.sh"   # symlink install
if [ -f "$KG_WRITE" ]; then
    # If a new convention was discovered during review
    "$KG_WRITE" convention \
        "{convention discovered}" "review-pr #{number}"

    # If a recurring bug pattern was identified
    "$KG_WRITE" domain \
        "{pattern}: {description}" "review-pr #{number}"
fi
```

**5.3: Own-PR check** (before offering to post):
```bash
PR_AUTHOR=$(gh pr view {N} --json author --jq '.author.login')
VIEWER=$(gh api user --jq '.login')
```
If `PR_AUTHOR` == `VIEWER`, this is the reviewer's own PR — GitHub rejects `--approve` and
`--request-changes` on your own pull request (HTTP 422); only `--comment` is allowed.
Deliver the verdict **locally** (the Step 4 report stands as the review), tell the user
why in one line, and offer only the Comment / Don't post options below. Never call
`gh pr review --approve` (or `--request-changes`) on the user's own PR.

**5.4: Post gate (AskUserQuestion — never auto-approve)**

Present an explicit AskUserQuestion. Each option's description previews the verdict
rationale and the review body about to be posted:

- **Approve** — `gh pr review {N} --approve --body "{review_body}"` *(removed on own PRs)*
- **Request changes** — `gh pr review {N} --request-changes --body "{review_body}"` *(removed on own PRs)*
- **Comment** — `gh pr review {N} --comment --body "{review_body}"`
- **Post inline comments** — only offered when the reviewed PR is the currently
  checked-out branch AND the built-in `/code-review` skill is available: invoke it via the
  Skill tool with `--comment` to post line-anchored inline comments. **Never pass
  `--fix`** — a reviewer must not mutate the tree. Omit this option if the built-in is
  unavailable.
- **Don't post** — local verdict only

**5.5: Failure path** — if `gh pr review` exits non-zero, report the exact error verbatim
(Error Reporting contract), then offer the Comment fallback or Don't post. Never silently
retry.

---

## Completion Verification

After Step 5 (Post Review Actions), spawn the completion-verifier agent (subagent_type="completion-verifier", model="sonnet"):

```
SKILL_NAME: review-pr
FEATURE_NAME: {pr-number or branch-name}
PLAN_PATH: .claude/plans/{feature-name}.md (if applicable — same {feature-name} binding as 3B.1)
SPEC_PATH: .claude/specs/{feature-name}.md (if applicable)
FAILURE_LOG: .claude/knowledge/shared/completion-failures.jsonl
AUTO_FIX: false
```

Wait for output. Display verbatim — PASS, GAPS FOUND, or INCONCLUSIVE.
Non-blocking, but NOT optional to run. User decides whether to rerun.

End the run's final message with a post-deliverable checklist so skipped tail steps are
visible:

```
Post-deliverable: KB ✓ · KG ✓ · verifier {PASS|GAPS|INCONCLUSIVE}
```

---

## Integration with Existing Skills

| Existing | How /review-pr uses it |
|----------|----------------------|
| `code-reviewer` agent | Spawned for standard review (Step 2) |
| `qa-domain` agent | Spawned for feature PRs to validate domain logic |
| `/fix` artifacts | Reads `.claude/.fix-scope-lock.json` and `.claude/.fix-behavior-contract.md` |
| `/planning` artifacts | Reads `.claude/plans/{feature}.md` for plan alignment |
| `qa-knowledge/` | Reads incidents and bug patterns for similar past issues |
| `.claude/knowledge/` | Reads conventions for code style validation |

---

## Rules

- **Always detect PR type** before reviewing — bug and feature reviews have different criteria
- **Scope compliance is mandatory for bug fixes** — any Frozen Zone violation is a blocking issue
- **Regression test is mandatory for bug fixes** — no test = no merge
- **Mutation check is mandatory** — test must fail without fix and pass with fix
- **Root cause must be documented** — "fixed it" without explanation is not acceptable
- **Knowledge base is consulted** — always check for similar past issues
- **Over-engineering check for features** — keep it simple, match the plan
- **Never auto-approve** — always present findings and let user decide
- **Post to GitHub** — review should be visible to the team, not just local (own PRs:
  GitHub forbids self-approval, so the verdict is delivered locally; Comment is offered)
- **Learn from every review** — write to knowledge base after each review

---

## Context Hygiene

After the review verdict is posted to GitHub, print this block **verbatim**:

```
─────────────────────────────────────────────
💡 Context tip — /review-pr reads a lot of code and accumulates reviewer
   agent output. Light for small PRs, heavy for large ones.

   Review approved → /pr next?
     Stay in session — /pr is lightweight and the review context is useful.

   Review requested changes → implementing the fixes?
     START A FRESH SESSION for the fix work.
     /clear + brief: "Address review on PR #{N}: {change summary}"
     Review context (all the code you read) biases the fix — you'll patch
     what you remember instead of re-reading what's actually there.

   Reviewing multiple PRs back-to-back?
     New session per PR. Context from PR #1's code bleeds into PR #2's review.
─────────────────────────────────────────────
```

## Cost

The optional centralized review pilot adds one router request (2-second network timeout), no additional Arth Decisions call, and may choose a different eligible reviewer at or above the existing baseline catalog quality. No measured savings are claimed. Shadow runs keep the existing spawn cost; actual review and Arth Decisions costs are recorded separately when known.

~18-25 units per invocation.

**Spawn ladder:** 1 Haiku (explore-light, optional pattern detection) + 1-2 Sonnet (code review + project-specific checks).
**KB reads:** CLAUDE.md, project-profile.md, .claude/knowledge/shared/conventions.md, .claude/knowledge/skills/review-pr.md.

**Caveat:** `code-reviewer` is pinned to `sonnet` (fallback `opus`) per `model-policy.yml`
(build-plan §3-W2 — the reviewer never inherits the writer's tier); the skim path explicitly
downgrades to `code-reviewer-skim` (haiku) only inside `pr_triage`'s skim band (Step 2-J). A
calibrated substitute reviewer (`AGENT_SUBSTITUTIONS`) on the `inherit` tier under an Opus
orchestrator is Opus-priced (~50/unit) — the modeled number assumes the toolkit reviewer.

**With the Phase 2 gates enforced (decisions-selectors, modeled — not measured):**
- Skim band (`pr_triage` → `skim` ≥0.8, no `auth`/`blocker`): **~8u** — the Sonnet reviewer
  (~7u) becomes Haiku (~1u); explore-light, the one-ask checklist gates (`pr_bugfix` /
  `pr_feature`), `pr_findings` (≤20 asks) and `ext_rules` (≤30 asks, each paying one
  `decisions.sh mode` round-trip) are negligible in unit terms. Modeled on ~30% of PRs.
- Opus-inherit case (substitute reviewer on the `inherit` tier, Opus caller): **~40u** — Arth Decisions never
  downgrades a substitute reviewer, so the skim band saves nothing here; the gates add only
  their own negligible calls.
- Every other PR: ~18-25u as today. Shadow mode changes nothing.

See `docs/toolkit-cost-audit-2026-05-06.md` for full per-skill modeling.

Tier weights: Haiku=1, Sonnet=7, Opus=50.
