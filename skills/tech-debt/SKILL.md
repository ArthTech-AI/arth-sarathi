---
name: tech-debt
description: "Holistic tech-debt audit — DRY violations, dead code, design smells, coupling, deprecated patterns. File-cited findings with severity tiers. Usage: /tech-debt <scope> <--audit-only> <--workflow|--classic> <--invoked-by VALUE>"
user-invocable: true
arguments: "<scope> <--audit-only> <--workflow|--classic> <--invoked-by VALUE>"
priority: 48
verifier-hints: '{"input":["scope"],"output":[".claude/knowledge/shared/tech-debt-baseline.md"],"checks":["file-exists-recent"]}'
trigger: "tech.debt|dead.code|code.smell|dry.violation|duplication|code.rot|technical.debt|refactor.audit|cleanup.audit"
---

# /tech-debt — Holistic Tech-Debt Audit

Scans the codebase for accumulated technical debt: DRY violations, dead code,
design pattern decay, code smells, and deprecated patterns. Produces a
file-cited, severity-tiered report and writes a stable baseline to
`.claude/knowledge/shared/` for trend tracking.

**Why this exists**: AI-generated code accumulates debt fast — incremental builds
cause pattern drift, duplication, dead code, and decaying abstractions. Other
toolkit skills (code-reviewer, /qa, /perf, /review-pr) are scoped to diffs or
correctness. /tech-debt is the only holistic cruft audit.

**Position vs issue #241** (AI-agent-ready codebase comprehensibility): separate,
complementary. #241 = "can agents understand this?". /tech-debt = "what cruft
has accumulated?". Both write to `.claude/knowledge/shared/` but are independent.

**Attribution**: Inspired by [`ksimback/tech-debt-skill`](https://github.com/ksimback/tech-debt-skill)
by Kevin Simback ([@KSimback](https://twitter.com/KSimback)) — original idea,
problem framing, and the insight that AI-generated code accumulates debt fast
because it's incrementally built. This implementation adapts the concept to the
claude-agents toolkit with phased output, severity caps, cross-skill conditional
hooks (/calibrate, /autopilot, /pr, /implement, /onboard), and OTEL Stop-span
enrichment for trend tracking. Related prior art:
[`fastruby/tech-debt-skill`](https://github.com/fastruby/tech-debt-skill).

## Argument Parsing

- `scope`: Optional. Target for the audit.
  - File path: `src/api/routes/users.ts` — audit a specific file
  - Directory: `backend/services/` — audit a module
  - Feature name: `auth` — audit auth-related code
  - `all` — full codebase audit (default)
- `--audit-only`: Report findings only, no interactive prompts. Useful for hooks.
- `--workflow` / `--classic`: Force the execution path (Step 2.5). `--workflow` runs the
  deep audit as a dynamic Workflow (parallel isolated auditors); `--classic` runs the
  legacy parallel-Task path. Omit to let the gate decide by scale (default). `--workflow=auto`
  is the explicit form of "let the gate decide".
- `--invoked-by VALUE`: Caller identity for telemetry. Set automatically by cross-skill hooks. Allowed values: `direct` (default), `calibrate_rescan`, `autopilot`, `pr`, `implement`, `onboard`. Reject unknown values with a warning and fall back to `direct`. Stored as `invoked_by` in the baseline JSON and emitted as `tech_debt.invoked_by` on the OTEL Stop span.

If no scope is provided, default to `all`. If `--invoked-by` is absent, default to `direct`.
If neither `--workflow` nor `--classic` is given, the execution path is decided in Step 2.5.

## Configuration File (Optional)

If `.claude/tech-debt-config.json` exists, read it:

```json
{
  "severity_caps": {
    "critical": 25,
    "important": 50,
    "suggestion": null
  },
  "triggers": {
    "pr": "enabled",
    "implement": "enabled",
    "onboard": "enabled",
    "autopilot": "enabled",
    "calibrate_rescan": "enabled"
  },
  "ignore_paths": [],
  "ignore_patterns": []
}
```

Defaults if file is absent: caps = critical 25 / important 50 / suggestion unlimited.
All triggers default to `enabled` if the key is absent.

## Execution Steps

### Step 1: Load Context

Read in this order:

**Tier 0:**
1. `CLAUDE.md` — tech stack, directory structure
2. `.claude/project-profile.md` — architecture, patterns (if /calibrate has run)

**Tier 1 — KB files:**
3. `.claude/knowledge/shared/conventions.md` — coding rules (helps detect violations)
4. `.claude/knowledge/shared/patterns.md` — established patterns (helps detect decay)
5. `.claude/knowledge/shared/tech-debt-baseline.md` — prior baseline (for delta)

Load `.claude/tech-debt-config.json` if it exists. Extract:
- `SEVERITY_CAPS`: {critical: N, important: N, suggestion: N_or_null}
- `TRIGGER_CONFIG`: per-trigger mute flags
- `IGNORE_PATHS`: paths to skip
- `IGNORE_PATTERNS`: code patterns to skip (project-specific false-positive suppressions)
- `PRIOR_BASELINE`: contents of existing tech-debt-baseline.md (for delta calculation)

Store `PRIOR_BASELINE_EXISTS = true/false`.

### Step 2: Quick Scan (explore-light, cost: 1x Haiku)

Run a fast structural scan to discover the shape of the codebase and identify
hotspots before the deep audit:

```
subagent_type: "explore-light"
prompt: "Scan the codebase to map tech-debt hotspots. Scope: {SCOPE}

Return:
1. File/directory structure — which areas are largest, most complex
2. Code pattern signals:
   - Duplicate code blocks (>10 lines appearing 2+ times)
   - Large files (>500 lines) that suggest God objects
   - TODO/FIXME/HACK/XXX comments (count per file)
   - Commented-out code blocks
   - Import graphs — files imported by many others (coupling hotspots)
   - Dead files — files with no imports or references
   - Deprecated dependency usage (known legacy patterns for {TECH_STACK})
3. Test coverage gaps — source files with no corresponding test file
4. Directory structure drift — inconsistent naming across similar modules

Ignore paths: {IGNORE_PATHS}
Return: file paths, line numbers, pattern type, estimated severity."
```

Store results as `SCAN_RESULTS`. If scope is a single file, skip the full scan and
proceed directly to Phase 2 with that file.

### Step 2.5: Execution-Mode Decision (workflow vs classic)

/tech-debt is a **workflow-capable** skill. Before spawning auditors, decide the
execution path via the shared gate. Full spec: `skills/_lib/workflow-guard.md`.

```
PREFS="$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/workflow-prefs.sh"
```

1. **Resolve mode** —
   `flag` = `--workflow`→on · `--classic`→off · `--workflow=auto`→auto · (none)→""
   `PREF` = `bash "$PREFS" get-default`  (auto|on|off)
   `EXECUTION_MODE` = flag ▸ PREF ▸ "auto".
   If `EXECUTION_MODE="off"` → `PATH=classic`, go to **Step 3A**.

2. **Version gate (hard)** — `[ "$(bash "$PREFS" version-ok)" = "yes" ]`; if `no`,
   tell the user once `Dynamic workflows need Claude Code ≥ 2.1.154 — run: claude update`,
   set `PATH=classic`, go to **Step 3A**.

3. **Enabled gate** — `HOW=$(bash "$PREFS" disabled-how)`:
   - `none` → continue.
   - `settings:<path>` → **AskUserQuestion** (enable prompt, workflow-guard §2):
     *Enable* → `bash "$PREFS" enable-in <path>`; continue ·
     *Enable for next session* → `enable-in <path>`; `PATH=classic` → Step 3A ·
     *Classic* → `PATH=classic` → Step 3A.
   - `env` → inform `Workflows off via CLAUDE_CODE_DISABLE_WORKFLOWS=1 — unset to enable`;
     `PATH=classic` → Step 3A.

4. **Heuristic** — `FILES=$(bash "$PREFS" filecount)`:
   - single-file scope → `PATH=classic` (no fan-out benefit).
   - `EXECUTION_MODE="on"` → `PATH=workflow` (override scale).
   - else (auto): `FILES ≥ 500` → workflow · `FILES < 200` → classic ·
     `200 ≤ FILES < 500` → workflow if `scope="all"`, else classic.

5. **Notice** — if `PATH=workflow` was chosen under `auto`, emit the inline notice
   (`Est: classic ~160-240k → workflow ~112-185k · ~3-4× faster · --classic to force`).
   Flashy/dim via `bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/usage-counter.sh" should-show-ladder tech-debt`.

6. **Route** — `PATH=workflow` → **Step 3B** (wrapped in try/catch; on Workflow error,
   warn and fall back to **Step 3A**). `PATH=classic` → **Step 3A**.

### Step 3A: Deep Audit — Classic path (parallel Task agents)

Run when `PATH=classic`. Spawn three specialist agents in parallel. Each focuses on
one dimension family.

**Before spawning**, build the shared context block:

```
## Project Context
{PROJECT_NAME} — {TECH_STACK}
Stage: {STAGE}
Scope: {SCOPE}

## Scan Results
{SCAN_RESULTS}

## Prior Baseline
{PRIOR_BASELINE or "No prior baseline — this is the first audit."}

## Established Patterns (from knowledge base)
{KNOWLEDGE_CONTEXT — patterns and conventions to detect violations against}

## Severity Caps
Critical: {SEVERITY_CAPS.critical} max findings
Important: {SEVERITY_CAPS.important} max findings
Suggestion: {SEVERITY_CAPS.suggestion or "unlimited"}

## Ignore Configuration
Paths to skip: {IGNORE_PATHS or "none"}
Patterns to skip: {IGNORE_PATTERNS or "none"}

## Your Role
You are a tech-debt auditor. Output file-cited findings only.
Format each finding as:
  [{SEVERITY}] {title} — {file}:{line} — {1-line description}

Severity scale:
  CRITICAL  — significant structural problem, actively harms development velocity or correctness
  IMPORTANT — real debt that should be addressed in next 1-2 sprints
  SUGGESTION — minor improvement opportunity, low urgency

Do NOT suggest auto-fixes. Do NOT modify any user code.
Focus on findings a senior engineer would agree are real debt — avoid false positives.
Be specific: cite exact file and line. Vague findings ("this module is complex") are not acceptable.
```

**agent-dry-dead** (subagent_type="code-reviewer", model="sonnet", name="agent-dry-dead"):

```
{SHARED_CONTEXT}

## Your Audit Dimensions

### 1. DRY Violations
Find substantial code duplication — NOT trivial 1-2 line repetition, but logic
that was copy-pasted and should be extracted.

Look for:
- Identical or near-identical function bodies (>10 lines) in multiple files
- Repeated conditional logic (same if/switch tree in multiple places)
- Repeated data transformation pipelines
- Duplicated test fixture setup across multiple test files
- Copy-pasted configuration or constants

For each finding, cite BOTH locations:
[CRITICAL/IMPORTANT/SUGGESTION] DRY: {description}
  Location A: {file}:{line}
  Location B: {file}:{line}
  Lines: ~{N}
  Impact: {what risk does this duplication create}

### 2. Dead Code
Find code that is defined but unreachable or never called.

Look for:
- Exported functions/classes/constants with no usages anywhere in the repo
- Feature flag branches that are never `true` (hardcoded false conditions)
- Commented-out code blocks (>5 lines)
- Test files for code that no longer exists
- Orphaned route handlers (defined but not mounted)
- Unused imports (non-trivial — side-effect-only imports are intentional)

Exclude: test utilities that may be invoked by dynamic test runners,
main entry-point functions (main, handler), and externally-exported public APIs.

After completing your audit, send your findings to team-lead via SendMessage
with subject "AUDIT: DRY + DEAD CODE".
```

**agent-smells-coupling** (subagent_type="code-reviewer", model="sonnet", name="agent-smells-coupling"):

```
{SHARED_CONTEXT}

## Your Audit Dimensions

### 3. Code Smells
Find structural problems that indicate future maintenance pain.

Look for:
- God objects/modules: single file >500 lines with multiple unrelated responsibilities
- Feature envy: function that accesses another module's internals more than its own
- Long parameter lists (>5 params without a config object)
- Deeply nested logic (>4 levels of nesting)
- Magic numbers and strings (non-self-documenting literals)
- Inconsistent error handling patterns (some throw, some return error objects, some silently fail)
- Missing null/undefined guards in paths that receive external data

### 4. Design Pattern Decay
Find places where established patterns in this codebase are not followed.

Use the "Established Patterns" section to identify what patterns exist, then find
violations — NOT your personal preference for patterns, but deviations from
what the ACTUAL codebase does.

Look for:
- Service/repository pattern violations (DB queries outside the expected layer)
- Auth middleware missing on routes that touch user data
- Missing validation at API boundaries (compare against endpoints that DO validate)
- Inconsistent response shapes (some routes return {data:...}, others return flat objects)
- Direct coupling where the rest of the codebase uses dependency injection

After completing your audit, send your findings to team-lead via SendMessage
with subject "AUDIT: SMELLS + COUPLING".
```

**agent-deprecated-patterns** (subagent_type="explore-light", model="haiku", name="agent-deprecated-patterns"):

```
{SHARED_CONTEXT}

## Your Audit Dimension: Deprecated and Outdated Patterns

Scan for patterns that are technically functional but represent outdated practice
for the project's stack ({TECH_STACK}).

Look for:
- Framework-deprecated API usage (check the scan results for any deprecation signals)
- Old-style async patterns (callbacks where the codebase uses async/await elsewhere)
- Polyfills for features now built into the runtime/language
- Dependencies imported but with newer native equivalents in use elsewhere
- Configuration syntax that was valid in an older version of the framework
- Test patterns that the project's own newer tests have moved away from
- Manual implementations of things a library already in package.json provides

Be conservative: only flag something as deprecated if you can point to
WHERE THE SAME CODEBASE does it the modern way. Don't import global knowledge
about "best practices" — only flag inconsistencies visible within the repo.

After completing your audit, send your findings to team-lead via SendMessage
with subject "AUDIT: DEPRECATED PATTERNS".
```

### Step 3B: Deep Audit — Workflow path (dynamic fan-out)

Run when `PATH=workflow` (Step 2.5). Same three dimensions as Step 3A, but spawned as
a **dynamic Workflow**: isolated auditors in parallel (one per dimension, ×module on
large repos), each scoped to only its slice — no Opus main-loop re-read, no per-agent
`SHARED_CONTEXT` duplication, structured findings returned directly (replacing Step 4's
SendMessage collection). Dedupe is plain code in the script.

Build `SHARED_CONTEXT` and `SCAN_RESULTS` exactly as in Step 3A, then call the
**Workflow tool** with this script. For repos with `FILES ≥ 500`, pass the top-level
modules from `SCAN_RESULTS` as `args.modules` to fan out dimension×module; otherwise
`args.modules = ["all"]`.

```js
export const meta = {
  name: 'tech-debt-audit',
  description: 'Parallel tech-debt audit: DRY/dead, smells/coupling, deprecated — deduped',
  phases: [{ title: 'Audit' }, { title: 'Dedupe' }],
}

const SHARED  = `{SHARED_CONTEXT}`     // built once, in Step 3A format
const SCAN    = `{SCAN_RESULTS}`
const MODULES = (args && args.modules) || ['all']   // top-level buckets for >=500-file repos

// Same dimensions/tiers as Step 3A. Each brief = that agent's "Your Audit Dimensions" text.
const DIMENSIONS = [
  { key: 'dry-dead',        agentType: 'code-reviewer', model: 'sonnet', brief: `{DRY + DEAD CODE dimensions}` },
  { key: 'smells-coupling', agentType: 'code-reviewer', model: 'sonnet', brief: `{CODE SMELLS + PATTERN DECAY dimensions}` },
  { key: 'deprecated',      agentType: 'explore-light', model: 'haiku',  brief: `{DEPRECATED PATTERNS dimension}` },
]

const FINDINGS = {
  type: 'object', additionalProperties: false, required: ['findings'],
  properties: { findings: { type: 'array', items: {
    type: 'object', additionalProperties: false,
    required: ['severity','dimension','title','file','line','description'],
    properties: {
      severity:   { type: 'string', enum: ['CRITICAL','IMPORTANT','SUGGESTION'] },
      dimension:  { type: 'string' },
      title:      { type: 'string' },
      file:       { type: 'string' },
      line:       { type: ['integer','string'] },
      description:{ type: 'string' },
      locationB:  { type: 'string', description: 'Second site for DRY findings' },
    } } } },
}

phase('Audit')
const tasks = []
for (const m of MODULES) for (const d of DIMENSIONS) {
  tasks.push(() => agent(
    SHARED + '\n\n## Scan Results\n' + SCAN +
    '\n\n## Module scope: ' + m +
    '\n\n## Your Audit Dimensions\n' + d.brief +
    '\n\nReturn file-cited findings ONLY for scope "' + m + '". Do NOT modify code or suggest auto-fixes.',
    { label: 'audit:' + m + ':' + d.key, phase: 'Audit', schema: FINDINGS, model: d.model, agentType: d.agentType }
  ))
}
const audited = (await parallel(tasks)).filter(Boolean).flatMap(r => r.findings)

phase('Dedupe')
const seen = new Set(); const deduped = []
for (const f of audited) {
  const k = f.dimension + '|' + f.file + '|' + f.line
  if (!seen.has(k)) { seen.add(k); deduped.push(f) }
}
return { findings: deduped }
```

Wrap the Workflow call in try/catch: on any Workflow error (tool unavailable due to
plan gating, etc.), warn `Workflow unavailable — running classic tech-debt audit.` and
fall back to **Step 3A**. The returned `findings` array is the input to Step 4 (treat
it exactly like the gathered classic outputs).

### Step 4: Collect + Deduplicate + Prioritize

**Classic path (3A):** after all three agents complete, gather their SendMessage outputs.
**Workflow path (3B):** the `findings` array returned by the Workflow IS the gathered set
(already deduped by `file:line`) — skip straight to the cross-tool dedup and severity caps below.

**Deduplication against other toolkit outputs:**

Before finalizing, check for findings already surfaced by other tools:
```bash
# Check for overlap with existing QA knowledge
grep -r "FINDING\|BUG\|ISSUE" .claude/qa-knowledge/incidents/ 2>/dev/null | head -20
```

If a finding matches a known open issue or recent code-reviewer finding, mark it
`[ALREADY TRACKED]` and exclude it from the new findings count. Mention the
overlap count in the summary ("N findings already tracked — deduplicated").

**Apply severity caps:**

Sort all findings by severity. If `SEVERITY_CAPS.critical` is set and critical
findings exceed the cap, truncate and note: "Showing top N critical findings —
{M} additional findings omitted per severity cap."

**Delta vs prior baseline:**

If `PRIOR_BASELINE_EXISTS`:
- Compare finding locations against prior baseline
- Tag new findings as `[NEW]`
- Tag findings in prior baseline not present now as `[RESOLVED]`
- Compute delta: `{new_count} new, {resolved_count} resolved`

### Step 5: Build Report

Produce the tech-debt report:

```markdown
# Tech-Debt Audit: {scope}
Date: {date}
Dimensions: DRY, dead code, code smells, coupling, deprecated patterns
{if PRIOR_BASELINE_EXISTS: "Delta vs baseline ({baseline_date}): {new_count} new findings, {resolved_count} resolved"}

## Critical Findings ({N} total{if capped: ", capped at {cap}"})

{for each critical finding:}
- [{NEW?}] **{title}** — `{file}:{line}` — {description}
  {if DRY: "Also at: `{file2}:{line2}`"}

## Important Findings ({N} total)

{for each important finding}
- [{NEW?}] **{title}** — `{file}:{line}` — {description}

## Suggestions ({N} total)

{for each suggestion, condensed}
- {title} — `{file}:{line}`

## Already Tracked Elsewhere
{N} findings match existing QA incidents or issues — deduplicated.

## Summary
| Dimension       | Critical | Important | Suggestions |
|-----------------|----------|-----------|-------------|
| DRY violations  | N        | N         | N           |
| Dead code       | N        | N         | N           |
| Code smells     | N        | N         | N           |
| Pattern decay   | N        | N         | N           |
| Deprecated      | N        | N         | N           |
| **Total**       | **N**    | **N**     | **N**       |
```

### Step 6: Write Baseline to Knowledge Base

Write two files:

**`.claude/knowledge/shared/tech-debt-baseline.md`** (human-readable):

```markdown
# Tech-Debt Baseline
Last updated: {date}
Scope: {scope}
Run by: /tech-debt invoked via {invoked_by}

## Summary
Critical: {N} | Important: {N} | Suggestions: {N}
Dimensions: DRY, dead code, smells, coupling, deprecated

## Critical Findings
{list of critical finding locations — file:line — title}

## Important Findings
{list of important finding locations}

## Suggestions
{list of suggestion locations}
```

**`.claude/knowledge/shared/tech-debt-baseline.json`** (machine-readable, for OTEL and tooling):

```json
{
  "timestamp": "{ISO timestamp}",
  "scope": "{scope}",
  "invoked_by": "{calibrate_rescan|autopilot|pr|implement|onboard|direct}",
  "dimensions_run": ["dry", "dead_code", "smells", "coupling", "deprecated"],
  "findings": {
    "critical": N,
    "important": N,
    "suggestion": N
  },
  "delta_vs_baseline": {
    "new": N,
    "resolved": N
  },
  "baseline_existed": true_or_false
}
```

Write these files using the Write tool directly (not via agents).

Also append to `.claude/knowledge/agents/tech-debt.md`:
```
### {date}
Scope: {scope} | Critical: {N} | Important: {N} | Suggestions: {N}
Delta: {new} new / {resolved} resolved
Top findings: {top 2-3 critical finding titles}
```

### Step 7: Present Report

Present the full markdown report from Step 5 to the user.

Then show:

```
Tech-debt audit complete.
Baseline written to .claude/knowledge/shared/tech-debt-baseline.{md,json}

What's next?
  [1] Address critical findings — start with /planning tech-debt-critical
  [2] Track as issues — /issue for each critical finding
  [3] Review in PR — findings are now in knowledge base for /review-pr to surface
  [4] Done for now
```

If `--audit-only` flag was set, or if the skill was invoked by a cross-skill hook
(calibrate rescan, autopilot), skip this prompt and just present the report.

## Completion Verification

After Step 7, spawn the completion-verifier agent (subagent_type="completion-verifier", model="sonnet"):

```
SKILL_NAME: tech-debt
FEATURE_NAME: {scope-slug}
PLAN_PATH: (none — audit skill, no plan file)
SPEC_PATH: (none)
FAILURE_LOG: .claude/knowledge/shared/completion-failures.jsonl
AUTO_FIX: false
```

Wait for output. Display verbatim — PASS, GAPS FOUND, or INCONCLUSIVE.
Do NOT block on gaps. User decides whether to rerun.

## Cost Optimization

| Role                   | Model  | Rationale                                      |
|------------------------|--------|------------------------------------------------|
| explore-light (scan)   | haiku  | Cheap structural scan, 60x savings             |
| agent-dry-dead         | sonnet | Needs depth for duplication analysis           |
| agent-smells-coupling  | sonnet | Architecture reasoning requires depth          |
| agent-deprecated-patterns | haiku | Pattern matching, no deep reasoning needed  |

Approximate cost: ~20x (audit-only scope) to ~35x (full codebase).

**Workflow path (Step 3B)** runs the same tiers but with isolated, scoped contexts and
no Opus main-loop re-read: ~**−20-30% tokens** (160-240k → 112-185k) and ~**3-4× faster**
for the same coverage. Chosen automatically for repos with `FILES ≥ 500` (Step 2.5).

## Context Hygiene

After the report is presented, print this block **verbatim**:

```
─────────────────────────────────────────────
💡 Context tip — /tech-debt scans large amounts of code and accumulates
   audit findings from 3 parallel agents. Heavy after a full codebase run.

   Findings baseline saved to .claude/knowledge/shared/tech-debt-baseline.md
   Future /pr and /implement runs will reference this baseline automatically.

   Planning to address findings now?
     /compact focus on tech-debt findings — {scope} audit complete
     Then /planning tech-debt-critical to plan the fix work.

   Audit only, addressing later?
     /clear — the baseline is in files, context is not needed.
     Run /tech-debt again anytime for a fresh delta comparison.
─────────────────────────────────────────────
```

## Non-Goals

- Auto-fixing any findings
- IDE integration or real-time monitoring
- Security auditing (use code-reviewer for that)
- Performance optimization (use /perf for that)
- Test coverage (use /qa for that)
- Comprehensibility for AI agents (see issue #241 — separate skill)
