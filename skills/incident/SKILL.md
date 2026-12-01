---
name: incident
description: "Incident triage orchestrator — classifies severity, diagnoses in parallel, routes to /sre, /ci-fix, or /fix based on evidence. Usage: /incident <description> <--decisions off|shadow|enforce>"
user-invocable: true
arguments: "<description> <--decisions off|shadow|enforce>"
priority: 10
verifier-hints: '{"input":["incident-description"],"output":[".claude/qa-knowledge/incidents/"],"checks":["incident-report-created"]}'
trigger: "down|outage|crash|500|503|data loss|security breach|site not working|service unavailable|production error|alert firing"
---

# /incident — Incident Triage Orchestrator

The single entry point for anything going wrong. Classifies, diagnoses, and routes to
the right skill — you don't need to figure out if it's an infra issue, CI failure, or
code bug. `/incident` figures it out for you.

**Flow: Classify → Parallel Diagnosis → Correlate → Challenge → Verdict → Route → Resolve → Learn**

## When to Use

- "The site is down"
- "CI is failing"
- "There's a 500 error in production"
- "Staging deploy failed"
- "The database is slow"
- "Users are getting timeouts"
- "Fix issue #234"
- Any time something is broken and you don't know which skill to use

## Argument Parsing

| Input | Action |
|-------|--------|
| `/incident the site is down` | Free-text incident description |
| `/incident #234` | Load incident from GitHub issue |
| `/incident` (no args) | Auto-detect — check health, CI, recent deploys |
| `/incident the site is down --decisions shadow` | Per-invocation Arth Decisions mode override (`off\|shadow\|enforce`, see below) |

**Arth Decisions flag** (orthogonal to the description):
- `--decisions off|shadow|enforce` (legacy `--jev`) — per-invocation override of the Arth Decisions mode (ladder: flag → `ARTH_DECISIONS_MODE` env → project `.claude/qa-config.json` → `.claude/.arth-decisions.env` → global `~/.arthai/config.json`; see `skills/_lib/decisions-guard.md` §3). Resolved once in A1-J via `decisions.sh mode`. `off` is byte-identical to today and is the ONLY explicit bypass `/incident` has (there is no severity/type override flag). Unknown value → warn and treat as unset. The flag is stripped from the description before classification.

---

## Phase 1: Classify (instant — no agents, just pattern matching)

From the description, classify **severity** and **type** immediately.

### Severity Classification

| Keywords | Severity | Response Time |
|----------|----------|--------------|
| down, outage, crash, 500 in production, data loss, security breach | **CRITICAL** | Act immediately, no questions |
| slow, timeout, degraded, errors increasing, staging broken | **HIGH** | Act within minutes |
| failing, broken, error, not working, regression | **MEDIUM** | Investigate, then act |
| flaky, intermittent, warning, minor, cosmetic | **LOW** | Queue for next available time |

### Type Classification

| Keywords | Type | Primary Route |
|----------|------|--------------|
| CI, pipeline, build failed, lint, test fail, Actions, workflow | **CI Failure** | `/ci-fix` |
| deploy, health, down, outage, production, staging, 500, 502, 503 | **Infrastructure** | `/sre debug` |
| bug, fix, issue #, regression, broken feature, wrong behavior | **Code Bug** | `/fix` |
| slow, performance, timeout, latency, memory, CPU | **Performance** | `/sre debug` (perf focus) |
| restart, start, stop, hung, frozen, local | **Local Ops** | `/restart` or ops agent |
| database, migration, schema, data corruption | **Data Issue** | `/sre debug` (data focus) |
| auth, login, permission, 401, 403 | **Auth Issue** | Could be infra OR code — diagnose first |

### A1-J Arth Decisions mode — resolve once, before the classification line

Resolve the Arth Decisions mode after the description and the `--decisions` flag are parsed and before the classification output prints (ladder + semantics: `skills/_lib/decisions-guard.md` §3). `DECISIONS_FLAG` is the value of `--decisions` (empty when absent). This is one argument-only command: it never pauses, never prompts and fails open to `off` — nothing here waits on anything, for CRITICAL or any other severity:

```bash
DECISIONS_MODE_RESOLVED=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions.sh" mode --decisions "${DECISIONS_FLAG:-}" 2>/dev/null || echo off)
```

This is the only `decisions.sh` call in the skill (a missing wrapper resolves to `off`); the gates below read `DECISIONS_MODE_RESOLVED` rather than re-resolving. `--decisions off` beats every project/global setting, including a per-gate `decisions.gates.incident_classify` enforce entry (EC-24). Per-gate overrides and lock demotions are resolved inside `decisions-state.sh`.

### Arth Decisions classification gate (`incident_classify`)

If `DECISIONS_MODE_RESOLVED` is `off`, skip this block entirely — today's behaviour (the keyword tables above decide, no Arth Decisions command runs, no scratch file is written). Otherwise write the description, then ask ONE command — no prompt in any mode (contract `skills/_lib/decisions-guard.md` §11; question file `$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions/incident/classify.json`: Choice `severity`, Choice `type`):

```bash
DECISIONS_TMP=${DECISIONS_TMP:-$(mktemp -d)}
DECISIONS_OUT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" incident_classify --mode "$DECISIONS_MODE_RESOLVED" --skill incident --step 1 --description "$DECISIONS_TMP/description.md" $INCIDENT_ERROR_ARG $INCIDENT_ENV_ARG)
INCIDENT_DECISIONS_DECISION=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^decision=//p')
INCIDENT_DECISIONS_IDS=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^ids=//p')
```

Inputs — written with the Write tool before the call:
- `description.md` — the raw description verbatim (free text; the issue title + body for `#N`; the auto-detect summary for no-args), with the `--decisions` flag stripped.
- `INCIDENT_ERROR_ARG` — the literal `--error $DECISIONS_TMP/error.txt` when the description carries a pasted traceback/log/error block (written verbatim to `error.txt`), else empty.
- `INCIDENT_ENV_ARG` — the literal `--env production` / `--env staging` / `--env local` when the description names one, else empty.
- Anything that looks like a secret in the description is redacted by the wrapper before the state leaves the process (decisions-guard §4, EC-17).

Then branch on `INCIDENT_DECISIONS_DECISION`:
- `<severity> <type> <conf>` (enforce only, e.g. `high infrastructure 0.88` — printed only when both choices clear their act band) → REPLACES the keyword-table result. `severity ∈ critical|high|medium|low` maps to CRITICAL/HIGH/MEDIUM/LOW; `type ∈ ci_failure|infrastructure|code_bug|performance|local_ops|data_issue|auth_issue` maps to the Type table's rows (CI Failure, Infrastructure, Code Bug, Performance, Local Ops, Data Issue, Auth Issue) and their Primary Route. The severity rules below apply to an Arth Decisions-chosen severity exactly as to a keyword-chosen one — an Arth Decisions CRITICAL asks no questions either (US-14).
- `table` · `shadow` · `fallback` · `off` → the keyword tables decide, exactly as today. `shadow` logs the row with `old_decision` = the keyword tables' own pick, computed in code by decisions-state.py from the same description; nothing printed changes.
- Keep `INCIDENT_DECISIONS_IDS` for the outcome call at Phase 3c's verdict (`{}` → no outcome call).

### Output after classification:

```
INCIDENT — {severity}: {type}
Description: {user's description}
```

Don't ask questions for CRITICAL severity. Just proceed to Phase 2.
For HIGH/MEDIUM, briefly confirm the description then proceed.
For LOW, ask if they want full triage or just a quick check.

### A1 Mode line (minimal)

Print one line right after the classification output — no box, no ladder, no wait, in every mode:

```
🚨 /incident {severity} {type} · Arth Decisions: {DECISIONS_MODE_RESOLVED}
```

Nothing about this line is interactive. The routing trace's `Why:` line carries `Arth Decisions: {DECISIONS_MODE_RESOLVED}` whenever it is not `off`.

---

## Phase 1b: Composition Loading (Registry Lookup)

Read `.claude/registry.json` and build three maps from `source == "project"` entries:

```
AGENT_SUBSTITUTIONS: composition == "replace" entries with replaces_subagent_type
AGENT_AUGMENTS: composition == "augment" and integrates_with == "incident"
SKILL_EXTENSIONS: composition == "extend" and integrates_with == "incident"
```

If no registry exists, all maps are empty — generic triage runs unchanged.

Apply `AGENT_SUBSTITUTIONS` to agents in Phase 2 and Phase 3.
Spawn `AGENT_AUGMENTS` in Phase 2 alongside generic triage agents — they add
project-specific diagnostic knowledge (e.g., "check the credit transaction log when
billing incidents occur"). Augmented agents focus on project-specific diagnosis only —
they don't redo the generic triage. Give them: "The generic triage is checking standard
health/logs/CI. Focus on project-specific systems and past incidents in this area."
Run `SKILL_EXTENSIONS` at their phase during the incident workflow.

## Phase 2: Parallel Diagnosis (< 60 seconds)

Spawn 4 cheap agents IN PARALLEL to gather evidence fast. Use explore-light and ops
agents (Haiku, 1x cost) — not Sonnet/Opus. Speed and cost matter here.
**Apply `AGENT_SUBSTITUTIONS` from Phase 1b** to all agent spawns below.

### 2.1: Health Check (explore-light)

```
subagent_type: "explore-light"
name: "health-check"
prompt: "Read CLAUDE.md for health endpoints and infrastructure details.
Hit every health endpoint listed. Also check:
- Production URL: {from CLAUDE.md or project-profile.md}
- Staging URL: {if configured}
Report pass/fail for each endpoint with response time and status code."
```

### 2.2: Recent Deploys (ops agent)

```
subagent_type: AGENT_SUBSTITUTIONS['ops'] or "ops"
name: "deploy-check"
prompt: "Check recent deployment activity:
1. git log --oneline -5 main (what recently shipped)
2. gh run list --branch main --limit 5 (CI status)
3. If Railway: railway status (or platform-appropriate command)
Report: what was the last deploy, when, did CI pass, any errors."
```

### 2.3: Error Signals (ops agent)

```
subagent_type: AGENT_SUBSTITUTIONS['ops'] or "ops"
name: "error-check"
prompt: "Check for error signals:
1. If deploy platform has logs: get last 50 lines, filter for ERROR/WARN/FATAL
2. If Sentry configured (check .env or CLAUDE.md): note DSN existence
3. If Docker running: docker ps --format table, check for unhealthy/restarting containers
4. Check if any services are expected but not running (from CLAUDE.md Local Dev Services)
Report: active errors, unhealthy services, recent error patterns."
```

### 2.4: Knowledge Base + Knowledge Graph Lookup (ops agent)

```
subagent_type: AGENT_SUBSTITUTIONS['ops'] or "ops"
name: "kb-lookup"
prompt: "Search for similar past incidents using the tiered protocol:

Compiled Memory Context (arth-memory Tier 0.5 — if configured, tried before the
local Knowledge Graph; full contract: skills/_lib/arth-memory-tier05.md):
  Gate in bash first, one trivial command per line (a compound block trips the
  Bash guard):
    bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-memory.sh" status
      → must print 'configured' — anything else skips straight to the
        Knowledge Graph rung below
    grep -m1 '^ARTH_MEMORY_HEALTH=' .claude/.arth-memory.env
      → must read ARTH_MEMORY_HEALTH=ok — anything else (or missing file)
        skips to the Knowledge Graph rung below
    bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-memory.sh" scope-key
      → owner/repo, becomes the compile_context scope_key arg
  If both gates pass, call mcp__arth-memory__compile_context with:
    scope_key = the scope-key output above
    task = the same 3-5 keywords ({affected area keywords} {symptoms}) the
      kg-query call below uses — extract once, reuse for both
    budget = 2000
  If the tool is unavailable, errors, or returns empty: inject nothing and
  fall through to the Knowledge Graph rung below, unchanged.
  On success: prepend the result under '## Compiled Memory Context
  (arth-memory)', with [mem:...] citation tokens preserved verbatim, and use
  it as primary context.

Tier 0.5 — Knowledge Graph (fallback rung — fires when arth-memory is absent,
unhealthy, or returned nothing above; fast ranked results):
  Run: "$KG_SCRIPT" '{affected area keywords} {symptoms}' --top 10 --threshold 0.3
    (KG_SCRIPT="${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/kg-query.sh" on a plugin install; if that file is missing, .claude/skills/knowledge-graph/kg-query.sh)
  If available: use ranked nodes (past incidents, domain rules, patterns) as primary context
  If unavailable: skip, proceed to Tier 1-2

Tier 1-2 — KB files (always read, supplements KG):
1. Read .claude/qa-knowledge/incidents/ — any files mentioning {affected area keywords}
2. Read .claude/qa-knowledge/bug-patterns.md — any patterns matching {symptoms}
3. Read .claude/knowledge/agents/sre.md — any past resolutions for similar issues
4. Read .claude/knowledge/shared/decisions.md — any infra decisions that constrain diagnosis

Report: similar past incidents with root causes and how they were resolved.
If KG returned relevant nodes, lead with those (they're ranked by usefulness)."
```

**CRITICAL: Spawn all 4 in ONE message for maximum parallelism.**

---

## Phase 3: Correlate (analyze the evidence)

When all 4 agents report back, correlate their findings:

### Decision Matrix

| Health | Last Deploy | CI | Errors | Diagnosis | Route |
|--------|-----------|-----|--------|-----------|-------|
| DOWN | Recent (< 1hr) | Green | Deploy errors in logs | **Bad deploy** | Revert or `/fix` |
| DOWN | Recent (< 1hr) | Red | Test failures | **Broken CI shipped** | Revert, then `/ci-fix` |
| DOWN | None recent | — | Infra errors | **Infrastructure failure** | `/sre debug` |
| DOWN | None recent | — | No errors | **External dependency** | Check 3rd party status |
| UP | — | Red | CI errors | **CI broken, prod OK** | `/ci-fix` (not urgent) |
| UP | — | Green | App errors in logs | **Code bug in prod** | `/fix` with log context |
| UP | — | Green | No errors | **Intermittent/resolved** | Monitor, check if still happening |
| SLOW | Recent | — | Timeout errors | **Perf regression from deploy** | `/sre debug` + `/fix` |
| SLOW | None recent | — | DB slow queries | **Database performance** | `/sre debug` (data focus) |
| N/A | — | Red | — | **CI failure only** | `/ci-fix` |
| N/A | — | — | Local errors | **Local dev issue** | ops agent or `/restart` |

### Correlation Output

```
DIAGNOSIS:
  Severity: {CRITICAL/HIGH/MEDIUM/LOW}
  Type: {infrastructure/CI/code bug/performance/data/auth}
  Evidence:
    Health: {UP/DOWN/SLOW} — {details}
    Last deploy: {time} — {commit message}
    CI: {GREEN/RED} — {details}
    Errors: {summary}
    Similar past incident: {if found}

  Root cause hypothesis: {what we think happened based on correlation}

  Recommended action: {specific skill to invoke}

  Preliminary confidence: {HIGH (4 signals aligned) / MEDIUM (3 signals aligned) / LOW (2 or fewer signals aligned)}
  Dissenting signals: {list any signals that don't fit the primary hypothesis, or "none"}
```

Confidence is computed from how many of the 4 diagnostic signals (Health, Last Deploy, CI, Errors) align with the matched Decision Matrix row:
- 4 signals aligned = HIGH confidence
- 3 signals aligned = MEDIUM confidence
- 2 or fewer signals aligned = LOW confidence

---

## Phase 3b: Competing Hypothesis Challenge

Before routing to a resolution skill, subject the primary diagnosis to adversarial challenge. 90 seconds of verification prevents 30 minutes of wrong-path investigation.

### Mode Selection

| Severity | Confidence | Mode | Time Budget | Agents | Condition |
|----------|------------|------|-------------|--------|-----------|
| CRITICAL | HIGH | Skip | 0s | None | Unambiguous evidence — act now |
| CRITICAL | MEDIUM or LOW | Fast Challenge | 30s | 1 Haiku (qa-challenger) | Quick sanity check before committing |
| HIGH | Any | Full Challenge | 90s | 2 Haiku agents | Worth 90s to avoid 30min wrong-path |
| MEDIUM | Any | Full Challenge | 90s | 2 Haiku agents | Same as HIGH |
| LOW | Any | Full Challenge | 120s | 2 Haiku agents | Extra time, low urgency |

**Arth Decisions consistency pre-check (`incident_consistency` — Phase 3c's gate, asked here because it decides whether 3b runs at all).** If `DECISIONS_MODE_RESOLVED` is `off`, skip this block entirely — today's behaviour (the mode table above decides, no Arth Decisions command runs, no scratch file is written). Otherwise write the Phase 3 evidence, then ask ONE command (question file `$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions/incident/consistency.json`, noul `routing_consistent_with_evidence`, act 0.85):

```bash
DECISIONS_TMP=${DECISIONS_TMP:-$(mktemp -d)}
DECISIONS_OUT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" incident_consistency --mode "$DECISIONS_MODE_RESOLVED" --skill incident --step 3c --evidence "$DECISIONS_TMP/evidence.md")
INCIDENT_CONSISTENCY_DECISION=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^decision=//p')
```

`evidence.md` (Write tool) is the Phase 3 `DIAGNOSIS:` block verbatim — severity, type, the four evidence lines, the KB match, root-cause hypothesis, recommended action, preliminary confidence and dissenting signals.

Then branch on `INCIDENT_CONSISTENCY_DECISION`:
- `consistent <conf>` (enforce only; printed at or above 0.85, inclusive — EC-22) → skip Phase 3b entirely — no challenge agents, no time budget — and go straight to Phase 3c with challenge mode `skip (decisions: consistent <conf>)`. The "just fix it" urgency override and every CRITICAL rule are unaffected.
- `challenge` · `shadow` · `fallback` · `off` → the mode table above decides exactly as today (a shadow row at 0.99 still runs the challenge — US-15; `old_decision` = the table's mode).

### Fast Challenge Mode (1 agent, 30s)

Spawn a single qa-challenger subagent as devil's advocate (apply `AGENT_SUBSTITUTIONS` from Phase 1b):

```
subagent_type: AGENT_SUBSTITUTIONS['qa-challenger'] or "qa-challenger"
model: haiku
name: "devil-advocate-fast"
prompt: "You are a devil's advocate reviewing an incident diagnosis.

Incident: {original description}

Evidence gathered:
  Health: {Phase 2.1 result}
  Last deploy: {Phase 2.2 result}
  CI status: {Phase 2.2 CI result}
  Error signals: {Phase 2.3 result}
  KB matches: {Phase 2.4 result}

Primary diagnosis: {hypothesis from Phase 3}
Recommended action: {skill from Phase 3}

Your job: in 30 seconds, challenge this diagnosis.
- Is there an alternative explanation that fits the evidence better?
- Is any key evidence being ignored?
- Could this be a different failure mode?

Output exactly:
CHALLENGE: {alternative hypothesis} OR NONE — diagnosis looks correct
CONFIDENCE: HIGH / MEDIUM / LOW
KEY EVIDENCE: {the piece of evidence that drives your challenge, or n/a}"
```

Orchestrator enforces the 30-second time budget. If no response in 30s, proceed with primary hypothesis.

### Full Challenge Mode (2 agents, 90-120s)

Create an agent team for cross-domain adversarial review:

```
TeamCreate: "incident-challenge-{timestamp}"

Agent 1 — devil-advocate:
  subagent_type: AGENT_SUBSTITUTIONS['qa-challenger'] or "qa-challenger"
  model: haiku
  role: Challenges primary hypothesis, proposes alternatives

Agent 2 — alt-hypothesis:
  subagent_type: AGENT_SUBSTITUTIONS['sre'] or "sre"   (if primary routes to /fix or /ci-fix)
               OR AGENT_SUBSTITUTIONS['ops'] or "ops"  (if primary routes to /sre debug — always the OPPOSITE domain)
  model: haiku
  role: Cross-domain verification of the challenge
```

**Agent 2 domain selection rule:** always choose the domain OPPOSITE to where the primary hypothesis routes. If the primary diagnosis says "code bug → /fix", Agent 2 is an SRE (infra perspective). If the primary says "infrastructure → /sre debug", Agent 2 is an ops agent (code/config perspective).

**SendMessage flow (max 2 hops):**

Hop 1 — devil-advocate → alt-hypothesis:
```
"Challenge: Primary diagnosis says {primary hypothesis} but I want your cross-domain view.

Evidence:
  Health: {Phase 2.1 result}
  Last deploy: {Phase 2.2 result}
  CI status: {Phase 2.2 CI result}
  Error signals: {Phase 2.3 result}

My alternative hypothesis: {alternative — or 'I agree with primary if no better alternative'}

What do you see from your domain perspective?"
```

Hop 2 — alt-hypothesis → devil-advocate:
```
"Verdict: {AGREE-PRIMARY | AGREE-CHALLENGE | THIRD-HYPOTHESIS}
Reasoning: {brief — max 2 sentences}
Additional evidence: {any cross-domain signal that supports your verdict}"
```

devil-advocate → team lead (orchestrator): final positions summary:
```
CHALLENGE SUMMARY:
  devil-advocate position: {primary is correct / alternative: X}
  alt-hypothesis verdict: {AGREE-PRIMARY / AGREE-CHALLENGE / THIRD-HYPOTHESIS: X}
  Key disagreement: {what they disagreed on, or "none — consensus reached"}
```

### Urgency Override

If at any point during Phase 3b the user sends "just fix it" (or equivalent urgency signal), immediately proceed with the primary hypothesis. Skip remaining challenge steps. Document the override in the incident report.

---

## Phase 3c: Verdict Gate

Compute a confidence score from Phase 3b results. This score determines whether to proceed, merge, or escalate.

### Confidence Score Computation

Start at 1.0 and apply adjustments:

| Signal | Adjustment |
|--------|-----------|
| DA says "NONE — diagnosis looks correct" | +0.0 (stay at 1.0) |
| DA proposes alternative with HIGH confidence | -0.4 |
| DA proposes alternative with MEDIUM confidence | -0.2 |
| DA proposes alternative with LOW confidence | -0.1 |
| alt-hypothesis AGREES with challenge (not primary) | -0.3 |
| alt-hypothesis proposes THIRD hypothesis | -0.2 |
| alt-hypothesis AGREES with primary | +0.1 (cap at 1.0) |
| KB found matching past incident (Phase 2.4) | +0.1 (cap at 1.0) |
| Fast Challenge mode (only 1 agent ran) | No adjustment — use score as-is |
| Skip mode (CRITICAL + HIGH confidence) | Score = 1.0 by definition |
| Skip mode via Arth Decisions (`incident_consistency` in enforce, `consistent` ≥0.85 — Phase 3b) | Score = 1.0 by definition, same as Skip mode |

### Verdict Paths

| Score | Verdict | Action |
|-------|---------|--------|
| >= 0.8 | PROCEED | Continue with primary hypothesis unchanged |
| 0.5 – 0.79 | MERGE | Incorporate challenger insights into the fix context. Document fallback hypothesis for Phase 4 agents. Proceed with primary but stay alert for signs of the alternative. |
| < 0.5 | ESCALATE | Do not auto-route. Present competing hypotheses to user. |

**ESCALATE output format:**
```
Competing hypotheses — your call:

[A] Primary: {primary hypothesis}
    Evidence for: {supporting signals}
    Confidence: {score before challenge}

[B] Challenger: {alternative hypothesis}
    Evidence for: {challenger's key evidence}
    From: {da / alt-hypothesis / both}

[C] Investigate both — run parallel diagnosis targeting both hypotheses

Which path? (A / B / C)
```

### Verdict Output

```
VERDICT GATE:
  Challenge mode: {skip / fast / full / skip (decisions: consistent <conf>)}
  Primary hypothesis: {diagnosis}
  Challenger finding: {agreed / alternative: X / third hypothesis: X}
  Confidence score: {0.0–1.0}
  Verdict: {PROCEED / MERGE / ESCALATE}
  Fallback hypothesis: {if MERGE — what to watch for during resolution}
```

---

### Arth Decisions outcome (`incident_classify`)

If `DECISIONS_MODE_RESOLVED` is `off`, or `INCIDENT_DECISIONS_IDS` is empty or `{}`, skip this block entirely — today's behaviour. Otherwise, once the verdict is final — PROCEED or MERGE immediately; ESCALATE only after the user's A/B answer (C, "investigate both", has no final routing yet: no call) — back-fill with the severity and type Phase 4 will actually route on, shadow exactly as enforce (US-10):

```bash
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" outcome incident_classify --ids "$INCIDENT_DECISIONS_IDS" --final-severity "$INCIDENT_FINAL_SEVERITY" --final-type "$INCIDENT_FINAL_TYPE"
```

`INCIDENT_FINAL_SEVERITY` ∈ `critical|high|medium|low`; `INCIDENT_FINAL_TYPE` ∈ `ci_failure|infrastructure|code_bug|performance|local_ops|data_issue|auth_issue|uncertain` — the verdict's primary (or the user-chosen challenger) hypothesis mapped from the DIAGNOSIS type names; `uncertain` when Phase 4 routes to 4.6 (Unknown / Ambiguous).

---

## Phase 4: Route to Resolution

Based on the diagnosis, invoke the appropriate skill. **Do NOT ask the user which skill to use.** The correlation already determined it.

### 4.1: Infrastructure Issue → `/sre debug`

```
Invoke /sre debug with context:
- Description: {original description}
- Health check results: {from Phase 2.1}
- Deploy history: {from Phase 2.2}
- Error logs: {from Phase 2.3}
- Similar incidents: {from Phase 2.4}
- Challenge results: {verdict from Phase 3c — PROCEED/MERGE/ESCALATE/N·A (challenge skipped) and challenger summary}
- Fallback hypothesis: {if MERGE verdict — alternative hypothesis to watch for during investigation}
```

The SRE agent gets all the context from parallel diagnosis — doesn't need to re-discover.

### 4.2: CI Failure → `/ci-fix`

```
Invoke /ci-fix with context:
- Mode: ci (or staging/prod based on diagnosis)
- Branch: {from deploy check}
- Known patterns: {from KB lookup}
- Challenge results: {verdict from Phase 3c — PROCEED/MERGE/ESCALATE/N·A (challenge skipped) and challenger summary}
- Fallback hypothesis: {if MERGE verdict — alternative hypothesis to watch for during investigation}
```

### 4.3: Code Bug → `/fix`

```
Invoke /fix with context:
- Description: {original description + diagnosis}
- Severity: {from Phase 1}
- Error logs: {from Phase 2.3 — gives the agent a head start on root cause}
- Similar incidents: {from Phase 2.4 — may identify root cause immediately}
- Challenge results: {verdict from Phase 3c — PROCEED/MERGE/ESCALATE/N·A (challenge skipped) and challenger summary}
- Fallback hypothesis: {if MERGE verdict — alternative hypothesis to watch for during investigation}
```

If an issue number was provided (`/incident #234`), pass it: `/fix #234 --severity {classified severity}`

### 4.4: Performance Issue → `/sre debug` with perf focus

```
Invoke /sre debug with:
- Description: "Performance degradation: {description}"
- Focus: "Use RED method (Rate/Errors/Duration) for API endpoints.
  Check: database query times, connection pool, cache hit rates, memory usage."
- Challenge results: {verdict from Phase 3c — PROCEED/MERGE/ESCALATE/N·A (challenge skipped) and challenger summary}
- Fallback hypothesis: {if MERGE verdict — alternative hypothesis to watch for during investigation}
```

### 4.5: Local Ops → `/restart` or ops agent

```
For local issues (services not starting, local errors):
- Invoke /restart skill
- Or spawn ops agent for specific task
```

### 4.6: Unknown / Ambiguous → Full `/sre status` then decide

```
If correlation is inconclusive:
1. Run /sre status for complete system overview
2. Present findings to user
3. Ask: "Based on this, it looks like {hypothesis}. Should I proceed with {skill}?"
```

---

## Phase 5: Post-Resolution

After the routed skill completes its full lifecycle. **Important**: different skills have
different post-implementation flows — `/incident` must wait for the ENTIRE flow, not just
the fix itself.

### Coordination with routed skill lifecycle

| Routed to | What that skill does after fixing | When /incident Phase 5 starts |
|-----------|----------------------------------|-------------------------------|
| `/fix` | Step 6: QA → restart servers → user tests → `/pr --skip-qa` → PR created | After PR is created (Step 6.4 completes) |
| `/ci-fix` | Retries CI, may push fixes | After CI passes or exhausts retries |
| `/sre debug` | Infra fix (no code) → verify health | Immediately after health verified |
| `/sre debug` → escalates to `/fix` | Same as `/fix` row above | After `/fix`'s full lifecycle completes |
| `/restart` | Restarts services → verify health | Immediately after health verified |

**Key rule**: Do NOT duplicate QA, server restarts, or user testing that the routed skill
already handles. `/incident` Phase 5 is about **verification, reporting, and learning** — not
re-running the same checks.

### 5.1: Verify resolution

For **code bug routes** (`/fix`, `/ci-fix`): The routed skill already ran QA, restarted
servers, and got user confirmation. Phase 5.1 only re-runs health checks to confirm
the deployed fix (if auto-deployed) or that local state is clean:

```bash
# Re-run the health checks from Phase 2.1
# Compare: were the failing endpoints now passing?
# Compare: are the error signals gone?
```

For **infra routes** (`/sre debug`, `/restart`): These don't go through QA/PR.
Phase 5.1 is the primary verification — check health endpoints and error signals.
If the infra fix involved config or environment changes that could affect behavior:

```
After infra fix, quick sanity check:
1. Hit all health endpoints (from CLAUDE.md Environments table)
2. Check error signals have cleared
3. If config was changed: ask user to smoke-test manually
```

### 5.2: Write incident report

Create `.claude/qa-knowledge/incidents/{date}-{slug}.md`:

```markdown
---
status: resolved
severity: {severity}
type: {type}
affected: {services/endpoints}
duration: {time from report to resolution}
root_cause: {from the skill that fixed it}
resolved_by: {/sre, /ci-fix, /fix, /restart}
---

## Timeline
- {time}: Incident reported — "{original description}"
- {time}: Parallel diagnosis — {what was found}
- {time}: Routed to {skill} — {diagnosis}
- {time}: Resolution — {what was done}
- {time}: Verified — {health checks pass}

## Root Cause
{from the resolving skill}

## Prevention
{what would prevent this from happening again}

## Similar Past Incidents
{from Phase 2.4 KB lookup}

## Challenge Results
- Challenge mode: {skip / fast / full}
- Primary hypothesis: {diagnosis from Phase 3}
- Challenger finding: {agreed / alternative proposed: X / third hypothesis: X}
- Verdict: {PROCEED / MERGE / ESCALATE}
- Confidence score: {0.0–1.0}
```

### 5.3: Update knowledge base + knowledge graph (dual write)

- Append to `.claude/knowledge/agents/sre.md`: incident summary + resolution
  + `kg-write.sh domain "incident: {slug} — {root_cause}" "incident"`
- If new pattern discovered: append to `.claude/qa-knowledge/bug-patterns.md`
  + `kg-write.sh domain "bug pattern: {pattern} in {area}" "incident"`
- If the diagnosis was wrong (routed to wrong skill): note the misclassification
  so future triage is more accurate
  + `kg-write.sh domain "misclassification: {symptoms} → was {wrong}, actually {right}" "incident"`
- Append to `.claude/knowledge/skills/incident.md`: challenge effectiveness data —
  whether the challenger caught a real issue, whether the primary hypothesis was correct,
  and the final confidence score.

```bash
KG_WRITE="${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/kg-write.sh"   # plugin install: Claude Code substitutes the root at load
[ -f "$KG_WRITE" ] || KG_WRITE=".claude/skills/knowledge-graph/kg-write.sh"   # symlink install
[ -f "$KG_WRITE" ] && "$KG_WRITE" domain "{one-line incident summary}" "incident"
```

If a KG node from Phase 2.4 helped identify the root cause faster, reinforce it.

### 5.4: Notify team

If Discord MCP is available:
```
Send to #deployments:
  "Incident resolved — {severity} {type}
   Root cause: {summary}
   Fix: {what was done}
   Duration: {time}"
```

### 5.5: What's next

After resolution is verified and reported:

```
Incident resolved. Duration: {time}.

What's next?
  [1] Monitor — keep watching for recurrence (/sre health in 5 min)
  [2] Fix another issue — /fix #N or /incident <description>
  [3] See project status — /onboard
  [4] Done for now
```

For CRITICAL/HIGH severity, default to option 1 (monitor) and suggest running
`/sre health` after 5-10 minutes to confirm the fix holds.

---

## Completion Verification

After Phase 5 (Post-Resolution) completes, spawn the completion-verifier agent (subagent_type="completion-verifier", model="sonnet"):

```
SKILL_NAME: incident
FEATURE_NAME: {incident-slug or issue-number}
PLAN_PATH: .claude/plans/{feature-name}.md (if applicable)
SPEC_PATH: .claude/specs/{feature-name}.md (if applicable)
FAILURE_LOG: .claude/knowledge/shared/completion-failures.jsonl
AUTO_FIX: false
```

Wait for output. Display verbatim — PASS, GAPS FOUND, or INCONCLUSIVE.
Do NOT block on gaps. User decides whether to rerun.

---

## Auto-Detect Mode (`/incident` with no args)

When invoked without a description, run Phase 2 checks proactively:

1. Hit all health endpoints
2. Check CI status
3. Check recent deploys
4. Check for error signals

If everything is green:
```
All systems healthy:
  ✓ Health endpoints: all responding
  ✓ CI: last 3 runs green
  ✓ Deploy: last deploy {time ago}, healthy
  ✓ No error signals detected

Nothing to triage. What prompted the check?
```

If something is wrong, proceed to Phase 3 correlation, Phase 3b challenge, Phase 3c verdict, and Phase 4 routing automatically.

---

## Escalation Rules

| Condition | Escalation |
|-----------|-----------|
| /sre debug finds a code bug | → Escalate to `/fix` with SRE's findings as context |
| /ci-fix exhausts 3 attempts | → Escalate to `/fix` (deeper investigation needed) |
| /fix finds an infra issue (not code) | → Escalate back to `/sre debug` |
| Any skill fails to resolve in 15 min | → Alert on Discord, present options to user |
| CRITICAL severity not resolved in 30 min | → Suggest revert: `git revert HEAD && git push` |

---

## Integration with Existing Skills

| Skill | How /incident uses it |
|-------|----------------------|
| `/sre debug` | Routed to for infrastructure issues, gets pre-gathered context |
| `/ci-fix` | Routed to for CI failures, gets branch and pattern context |
| `/fix` | Routed to for code bugs, gets error logs and similar incidents |
| `/restart` | Routed to for local ops issues |
| `/qa` | Run after resolution to verify no regressions |
| explore-light | Phase 2 health checks (1x cost) |
| ops agent | Phase 2 deploy/error/KB checks (1x cost) |
| `/review-pr` | After /fix creates a PR, review it before merge |

---

## Cost Model

### By Phase

| Phase | Agents | Cost |
|-------|--------|------|
| Phase 1: Classify | None (pattern matching) | 0 |
| Phase 1: Arth Decisions classify (`incident_classify`, `DECISIONS_MODE_RESOLVED` shadow/enforce; off = zero calls) | None — one `decisions-state.sh` call | ≈$0.00004 per ask (modeled) |
| Phase 2: Diagnose | 4 Haiku agents in parallel | 4x |
| Phase 3: Correlate | None (analysis) | 0 |
| Phase 3b: Challenge (skip) | None | 0 |
| Phase 3b: Challenge skipped by Arth Decisions (`incident_consistency`, enforce, `consistent` ≥0.85) | None | saves ~2 units + 60–90 s on clear cases (modeled) |
| Phase 3b: Challenge (fast) | 1 Haiku agent | 1x |
| Phase 3b: Challenge (full) | 2 Haiku agents | 2x |
| Phase 4: Route | 1 Sonnet agent (SRE/fix/ci-fix) | 10x |
| Phase 5: Verify | 1 Haiku agent (health check) | 1x |

### By Severity (total cost including challenge)

| Severity | Challenge Mode | Total Cost | Notes |
|----------|---------------|------------|-------|
| CRITICAL + HIGH confidence | Skip | ~15x | No challenge overhead |
| CRITICAL + med/low confidence | Fast (1 Haiku) | ~16x | +1x for 30s sanity check |
| HIGH | Full (2 Haiku) | ~17x | +2x for 90s full challenge |
| MEDIUM | Full (2 Haiku) | ~17x | Same as HIGH |
| LOW | Full (2 Haiku) | ~17x | 120s budget, same agent cost |

**Break-even analysis:** Full challenge adds ~2x cost (2 Haiku agents). A single wrong routing — running `/sre debug` when the issue is a code bug — wastes a full Sonnet invocation (10x) plus the time to re-diagnose and re-route. Challenge pays for itself if it catches one misrouting in every 5 incidents. At typical incident rates, that's almost always worth it.

---

## Rules

- **CRITICAL = no questions.** Diagnose and act immediately. This holds whichever classifier picked CRITICAL — keyword table or Arth Decisions — and `--decisions` never adds a prompt in any mode.
- **Parallel diagnosis is mandatory.** Never diagnose sequentially — 4 agents at once.
- **Evidence before routing.** Don't guess which skill to use — correlate first.
- **Challenge before routing (unless CRITICAL + HIGH confidence).** 90 seconds of verification prevents 30 minutes of wrong-path investigation.
- **Challenge uses Haiku. Never escalate challenge agents to Sonnet/Opus.** Speed and cost matter — Haiku is sufficient for adversarial review.
- **Escalation is automatic.** If `/sre` finds a code bug, it routes to `/fix` without asking.
- **Every incident gets a report.** Even if resolved in 30 seconds.
- **Knowledge base is always checked.** Similar past incidents save diagnosis time.
- **Verification after resolution.** Re-run health checks to confirm the fix worked.
- **Notify stakeholders.** Communication channels are checked and used at every phase.

---

## Stakeholder Communication

Incidents don't happen in a vacuum. Stakeholders need updates throughout — not just at the end.

### Communication Channels (auto-detect from project)

Check these sources to find configured channels:

| Signal | Channel | How to use |
|--------|---------|-----------|
| Discord MCP in `.claude/settings.json` | Discord | `mcp__discord-mcp__send-message(channel, message)` |
| `slack@claude-plugins-official` enabled | Slack | Slack plugin send message |
| `SLACK_WEBHOOK_URL` in env | Slack webhook | `curl -X POST -d '{"text":"..."}' $SLACK_WEBHOOK_URL` |
| `DISCORD_WEBHOOK_URL` in env | Discord webhook | `curl -X POST -d '{"content":"..."}' $DISCORD_WEBHOOK_URL` |
| `PAGERDUTY_*` in env | PagerDuty | PagerDuty API for escalation |
| `OPSGENIE_*` in env | OpsGenie | OpsGenie API for alerting |
| GitHub issue exists for the incident | GitHub | Comment on the issue with updates |
| `TEAMS_WEBHOOK_URL` in env | Microsoft Teams | Teams webhook API |
| Notion MCP configured | Notion | Create/update incident page |
| Linear MCP configured | Linear | Create/update incident issue |

**On first run, detect which channels are available and store in knowledge base.**

### Communication Protocol

| Phase | Who to notify | What to say | Channel |
|-------|-------------|------------|---------|
| Phase 1 (Classify) | On-call / team | "Incident detected: {severity} — {description}. Investigating." | Discord/Slack #incidents |
| Phase 3 (Correlate) | On-call / team | "Diagnosis: {type} — {hypothesis}. Routing to {skill}." | Discord/Slack #incidents |
| Phase 4 (mid-fix) | Stakeholders if CRITICAL | "Update: root cause identified — {cause}. Fix in progress. ETA: {estimate}." | Discord/Slack #incidents + PagerDuty |
| Phase 5 (Resolved) | Everyone | "Resolved: {root cause}. Fix: {what was done}. Duration: {time}." | Discord/Slack #incidents + GitHub issue |
| Post-incident | Team lead | Full incident report with timeline, root cause, prevention | Knowledge base + Notion/Linear |

### Stakeholder Input During Incident

If the user (or a stakeholder via Discord/Slack) provides additional context during
the incident, incorporate it:

```
User: "actually it only affects users in EU"
  → Update scope: EU region only
  → Check: is there a regional configuration difference?
  → Update diagnosis with this context

User: "we just deployed a config change 10 minutes ago"
  → Highest suspect: the config change
  → Check the config diff
  → Skip broad diagnosis, focus on config

User: "don't revert, we need that deploy"
  → Respect the constraint
  → Find a forward fix instead of revert
  → Update incident notes with the constraint
```

---

## Data Source Integration

### Automatic Data Sources (always available)

| Source | What it provides | How to access |
|--------|-----------------|--------------|
| Git history | Recent commits, who changed what | `git log`, `git blame` |
| GitHub/GitLab | CI status, PRs, issues, deployments | `gh` CLI |
| CLAUDE.md | Health endpoints, service topology | Read tool |
| Docker | Container health, resource usage | `docker ps`, `docker stats` |
| Project logs | Application errors, access logs | Platform-specific CLI |

### MCP-Connected Data Sources (if configured)

| MCP Server | What it unlocks |
|-----------|----------------|
| Postgres MCP | Direct DB queries — check connection count, slow queries, table sizes |
| Redis MCP | Cache hit rates, memory usage, connected clients |
| MongoDB MCP | Collection stats, slow operations, replica set health |
| Sentry MCP | Error rates, affected users, stack traces, release health |
| Datadog MCP | APM traces, infrastructure metrics, log patterns |
| AWS MCP | CloudWatch metrics, ECS task health, RDS stats, Lambda errors |
| GCP MCP | Cloud Monitoring, Error Reporting, Trace |
| Cloudflare MCP | Edge analytics, WAF events, origin health |
| PagerDuty MCP | Active incidents, on-call schedule |

### Recommending Data Sources

If diagnosis is limited by missing data sources:

```
Incident triage limited — missing data sources:

⚠ No monitoring connected — can't check error rates or performance metrics
  Recommend: Sentry MCP (free tier) or Datadog MCP
  /calibrate can install this automatically

⚠ No database MCP — can't check query performance or connection health
  Recommend: Postgres MCP / Redis MCP based on your stack
  /calibrate can install this automatically

⚠ No alerting configured — team won't be notified of future incidents
  Recommend: PagerDuty or OpsGenie integration
```

These recommendations feed back to `/calibrate` — next time it runs, it includes
incident-driven recommendations alongside the standard ones.

---

## Adaptive Learning

### Learn from every incident

After resolution, analyze the incident for patterns:

```python
# What to learn:
1. Classification accuracy — did we route to the right skill?
   If /sre was invoked but it turned out to be a code bug → improve type classification

2. Diagnosis speed — which of the 4 parallel checks found the answer?
   If KB lookup found a matching past incident → that was the fastest path
   If health check was the key signal → health checks are working well

3. Resolution effectiveness — did the routed skill fix it?
   If /fix resolved it → code bug pattern, add to bug-patterns.md
   If /sre resolved it → infra pattern, add to sre knowledge
   If manual intervention was needed → gap in automation

4. Time to resolution — how long from report to verified fix?
   Track per severity and type for trending
```

### Write learning to knowledge base

After every incident, append to `.claude/knowledge/skills/incident.md`:

```markdown
### {date} — {title} ({severity}, {type})
**Classified as**: {type} — {was this correct? yes/no}
**Routed to**: {skill}
**Root cause**: {summary}
**Resolution time**: {duration}
**Key signal**: {which Phase 2 check found the answer}
**Knowledge gap**: {what we didn't know that slowed us down}
**New pattern**: {if this is a new type of incident, describe it}
**Similar past**: {count of similar incidents — is this recurring?}
```

### Pattern Detection

After 5+ incidents are logged, check for patterns:

```
Incident patterns detected:
  ⚠ 3 incidents in backend/app/services/auth.py in last 30 days
    → Consider: comprehensive auth service refactor
  ⚠ 2 CI failures from dependency updates in last 2 weeks
    → Consider: pin dependencies, add lockfile check
  ⚠ Database slow query incidents increasing
    → Consider: add query monitoring, review indexes
```

Surface these in `/onboard` briefing so the team sees systemic issues, not just
individual incidents.

### Improve classification over time

Read `.claude/knowledge/skills/incident.md` at the start of every incident. If past
incidents show that certain keywords were misclassified:

```
# From knowledge base:
# "auth timeout" was classified as INFRA but was actually CODE BUG (3 times)
# → Override: "auth.*timeout" → CODE BUG, not INFRA
```

The classification tables in Phase 1 are defaults. Knowledge base corrections
override them for this specific project.

---

## /calibrate Integration

### What /calibrate contributes to /incident

When `/calibrate` runs, it discovers:
- Deploy platform → /incident knows where to check logs
- Monitoring tools → /incident knows which MCP servers to query
- CI platform → /incident knows how to check CI status
- Health endpoints → /incident knows what to hit first
- Communication channels → /incident knows where to send alerts

### What /incident contributes to /calibrate

After incidents, /incident recommends:
- Missing monitoring → "add Sentry MCP"
- Missing alerting → "add PagerDuty integration"
- Missing health endpoints → "add /health to service X"
- Missing data sources → "add Postgres MCP for query diagnostics"

These get included in `/calibrate`'s recommendations next time it runs.

### Project Profile Usage

If `.claude/project-profile.md` exists:
- Read infrastructure section → skip platform detection
- Read external integrations → know which MCP servers are available
- Read domain model → understand which services are critical vs auxiliary

If it doesn't exist:
- Do full discovery (Phase 2 handles this)
- Recommend running `/calibrate`

---

## Workflow: Full Incident Lifecycle

```
Something is wrong
    │
    ▼
/incident "{description}"
    │
    ├── Phase 1: CLASSIFY (instant)
    │   Severity: CRITICAL / HIGH / MEDIUM / LOW
    │   Type: infra / CI / code bug / perf / data / auth
    │   → Notify team: "Incident detected, investigating"
    │
    ├── Phase 2: PARALLEL DIAGNOSIS (4 agents, < 60s)
    │   ├── Health endpoints (explore-light, 1x)
    │   ├── Recent deploys + CI (ops, 1x)
    │   ├── Error signals + logs (ops, 1x)
    │   └── Knowledge base lookup (ops, 1x)
    │   → Notify team: "Diagnosis complete, routing"
    │
    ├── Phase 3: CORRELATE
    │   Health × Deploy × CI × Errors = Diagnosis
    │   → Hypothesis + preliminary confidence (HIGH/MEDIUM/LOW)
    │
    ├── Phase 3b: CHALLENGE (adversarial swarm)
    │   ├── CRITICAL + HIGH conf → Skip (0s)
    │   ├── CRITICAL + med/low  → Fast: 1 Haiku devil's advocate (30s)
    │   └── HIGH/MEDIUM/LOW     → Full: 2 Haiku agents, 2-hop debate (90-120s)
    │       ├── devil-advocate: challenges primary hypothesis
    │       └── alt-hypothesis: cross-domain verification
    │
    ├── Phase 3c: VERDICT GATE
    │   Confidence score → PROCEED / MERGE / ESCALATE
    │   → If ESCALATE: present options [A] primary [B] challenger [C] both
    │
    ├── Phase 4: ROUTE + RESOLVE
    │   ├── Infra → /sre debug (with all Phase 2 context)
    │   ├── CI → /ci-fix (with branch + patterns)
    │   ├── Code bug → /fix (with error logs + similar incidents)
    │   ├── Perf → /sre debug (perf focus)
    │   └── Local → /restart or ops agent
    │   → Notify team: "Root cause: {X}. Fix in progress."
    │   → Accept stakeholder input: constraints, context, steering
    │
    ├── Phase 5: VERIFY + REPORT
    │   ├── Re-run health checks
    │   ├── Write incident report
    │   ├── Update knowledge base
    │   └── Notify team: "Resolved. Duration: {X}."
    │
    └── LEARN
        ├── Was classification correct?
        ├── Which diagnosis signal was key?
        ├── Is this a recurring pattern?
        └── What data sources were missing?
```

---

## Context Hygiene

After Phase 5 (incident resolved, report written, KB updated), print this block **verbatim**:

```
─────────────────────────────────────────────
💡 Context tip — incident response accumulates parallel diagnosis output,
   correlation rounds, challenge debates, and remediation logs. The incident
   context also biases future reasoning — you're primed to see the same root
   cause everywhere, which is dangerous for unrelated work.

   Incident resolved?
     START A FRESH SESSION. This is mandatory, not optional.
     /clear — the incident is logged in qa-knowledge/incidents/. That's the
     persistent record. The session context is noise.

   Incident still active (waiting on a fix PR or deploy)?
     /compact focus on {incident-slug} — root cause: {X}, fix PR #{N} pending
     Then close this session and monitor via /sre.

   Next task is unrelated to this incident?
     Never start it from this session. Incident context bleeds into everything.
─────────────────────────────────────────────
```
