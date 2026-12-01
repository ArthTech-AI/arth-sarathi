---
name: perf
description: "Run a performance optimization pass with a cross-functional team. Usage: /perf <scope> <--backend-only> <--frontend-only> <--audit-only> <--deep>"
user-invocable: true
arguments: "<scope> <--backend-only> <--frontend-only> <--audit-only> <--deep>"
priority: 50
verifier-hints: '{"input":["scope"],"output":[".claude/qa-knowledge/"],"checks":["perf-report-exists"]}'
trigger: "performance|slow|latency|optimize|speed up|bundle size"
---

# Performance Optimization Skill

Orchestrates a cross-functional performance team — performance engineer, architect,
backend, frontend, and QA — to audit, optimize, and validate performance improvements.

Applies practices from Google (Web Vitals, SRE), Netflix (resilience, streaming),
Meta (rendering, perceived perf), Shopify (scalability), and Cloudflare (edge, caching).

## Argument Parsing

- `scope`: Optional. Target area to optimize. Examples:
  - File path: `src/api/routes/users.ts` — optimize a specific file
  - Directory: `backend/services/` — optimize a module
  - Feature: `search` — optimize search-related code paths
  - Endpoint: `GET /api/products` — optimize a specific endpoint
  - `all` — full codebase audit (default if omitted)
- `--backend-only`: Limit to backend optimizations.
- `--frontend-only`: Limit to frontend optimizations.
- `--audit-only`: Report findings without making changes. Read-only mode.
- `--deep`: Enable deep profiling (run benchmarks, load tests if configured). Slower but more thorough.

If no scope is provided, default to `all` (full codebase audit).

## Execution Steps

### 1. Gather Context

Read project configuration to understand the stack, scale, and existing performance setup:

```
Tier 0:
1. Read CLAUDE.md — tech stack, infrastructure, services, ports
2. Read .claude/project-profile.md — architecture, scale, conventions (if /calibrate has run)

Tier 0.5 — Compiled Memory Context (arth-memory — if configured): the first
rung of the 3-rung ladder (full contract: `skills/_lib/arth-memory-tier05.md`).
Attempted ONLY when both bash gates below pass — each line is a single
trivial command (a compound block trips the Bash guard — keep each command
trivial):
   bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-memory.sh" status                            # must print "configured" — anything else → skip to Knowledge Graph (fallback) below
   grep -m1 '^ARTH_MEMORY_HEALTH=' .claude/.arth-memory.env 2>/dev/null   # must be ARTH_MEMORY_HEALTH=ok — anything else (or missing file) → skip to Knowledge Graph (fallback) below
   bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-memory.sh" scope-key                          # → owner/repo; becomes the compile_context scope_key arg
   # If both gates pass, call mcp__arth-memory__compile_context with:
   #   scope_key = the scope-key output above
   #   task      = the same "performance {scope keywords}" string the kg-query call below uses
   #   budget    = 2000
   # If unavailable/errors/empty: inject nothing, fall through to Knowledge Graph (fallback) below.
   # On success: prepend under `## Compiled Memory Context (arth-memory)`, [mem:…] citation
   # tokens preserved verbatim, store as KG_CONTEXT.

Tier 0.5 — Knowledge Graph (fallback rung — fires when arth-memory is absent, unhealthy, or returned nothing above):
   KG_SCRIPT="${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/kg-query.sh"   # plugin install: Claude Code substitutes the root at load
   [ -f "$KG_SCRIPT" ] || KG_SCRIPT=".claude/skills/knowledge-graph/kg-query.sh"   # symlink install
   if [ -f "$KG_SCRIPT" ]; then
       kg_result=$("$KG_SCRIPT" "performance {scope keywords}" --top 10 --threshold 0.3 2>/dev/null)
       # Surfaces: past perf decisions, architecture patterns, known bottlenecks
   fi

Tier 1 — KB files (always read, KG supplements):
3. Read .claude/knowledge/agents/performance.md — past performance findings
4. Read .claude/knowledge/shared/patterns.md — architecture patterns
5. Read .claude/knowledge/shared/decisions.md — past performance-related ADRs

Tier 2 — Selective:
6. Grep .claude/qa-knowledge/incidents/ for "perf|slow|timeout|latency|memory" — past perf incidents
```

Extract and store:
- `PROJECT_NAME`, `TECH_STACK`, `STAGE` (Early/Growth/Scale)
- `FRONTEND_FRAMEWORK`, `BACKEND_FRAMEWORK`, `DATABASE`, `CACHE_LAYER`
- `BUILD_TOOL`, `DEPLOY_PLATFORM`
- `EXISTING_PERF_TOOLS` (lighthouse, k6, locust, artillery, etc.)
- `PAST_FINDINGS` (from KG + knowledge base — KG results ranked first)
- `KG_CONTEXT` (from Tier 0.5 — decisions and patterns relevant to perf scope)

### 2. Scan with explore-light (cost: 1x Haiku)

Before spawning the full team, do a cheap codebase scan to focus the audit:

```
subagent_type: "explore-light"
prompt: "Scan the codebase to find performance-relevant code:

1. Database queries — find all ORM calls, raw SQL, query builders. Flag:
   - Queries inside loops (N+1)
   - SELECT * without column selection
   - Queries without LIMIT/pagination
   - Missing indexes (check migration files for CREATE INDEX)

2. API endpoints — find all route handlers. Flag:
   - Endpoints that make multiple sequential external calls
   - Endpoints that load large datasets without pagination
   - Missing response caching headers
   - Synchronous blocking calls in async handlers

3. Frontend bundles — check build config and imports. Flag:
   - Large dependency imports (moment, lodash full, etc.)
   - Missing code splitting on route boundaries
   - Images without optimization (next/image, srcset, lazy loading)
   - Missing font optimization (font-display, preload)

4. Infrastructure — check for:
   - Connection pooling configuration
   - Compression middleware (gzip/brotli)
   - CDN or edge caching configuration
   - Rate limiting setup

Scope: {SCOPE}
Return: file paths, line numbers, and specific findings."
```

Store results as `SCAN_RESULTS`.

### 3. Mode Selection

Present via AskUserQuestion:

```
Performance optimization mode:

  [1] Audit     — analyze and report only, no code changes (~15x cost)
  [2] Targeted  — fix critical/high issues, report the rest (~30x cost)
  [3] Deep      — full optimization pass with benchmarks (~50x cost)
  [auto]        — decide based on scope and findings

Your pick? [auto]
```

**If `--audit-only` was passed**, skip this prompt and use Audit mode.
**If `--deep` was passed**, skip this prompt and use Deep mode.

**Auto-detection logic:**

| Condition | Auto Mode |
|-----------|-----------|
| Scope is a single file or endpoint | Targeted |
| Scope is a directory or feature | Targeted |
| Scope is `all` AND scan found < 5 issues | Audit |
| Scope is `all` AND scan found 5+ issues | Targeted |
| `--deep` flag OR load test config exists | Deep |

Store as `PERF_MODE`.

### 4. Create Team + Tasks

Create team: `perf-{scope-slug}`

Create tasks based on mode and scope:

**Always create:**
- Task: "Performance audit — backend" → owner: performance
- Task: "Performance audit — frontend" → owner: performance
- Task: "Architecture review for scalability" → owner: architect

**If PERF_MODE is Targeted or Deep:**
- Task: "Apply backend optimizations" → owner: backend (blocked by audit)
- Task: "Apply frontend optimizations" → owner: frontend (blocked by audit)

**If PERF_MODE is Deep:**
- Task: "Run load tests / benchmarks" → owner: performance
- Task: "Validate optimizations under load" → owner: qa

**Always create (last):**
- Task: "Validate no regressions" → owner: qa (blocked by all optimization tasks)

### 5. Build Shared Context Block

```markdown
## Project Context
{PROJECT_NAME} — {TECH_STACK}
Stage: {STAGE}
Database: {DATABASE}
Cache: {CACHE_LAYER or "none configured"}
CDN: {CDN or "none configured"}
Build tool: {BUILD_TOOL}

## Performance Scope
Target: {SCOPE}
Mode: {PERF_MODE}
Past findings: {PAST_FINDINGS or "first audit"}

## Scan Results (from explore-light)
{SCAN_RESULTS}

## Your Team
You are on team "perf-{scope-slug}". Use SendMessage to collaborate.
Teammates: performance, architect, backend, frontend, qa

## Coordination Rules
- Performance agent leads — produces the audit report first
- Architect reviews scalability implications of any proposed changes
- Backend and frontend agents implement optimizations from the audit
- QA validates that optimizations don't break existing tests
- All agents: READ the performance audit before starting your work

## Knowledge Base (MANDATORY — follow your agent's KB Integration protocol)
Write back discoveries during work:
- Performance finding → `.claude/knowledge/agents/performance.md`
- Architecture pattern → `.claude/knowledge/shared/patterns.md`
- Performance decision → `.claude/knowledge/shared/decisions.md`
```

### 5b. Composition Loading (Registry Lookup)

Read `.claude/registry.json` and build three maps from `source == "project"` entries:

```
AGENT_SUBSTITUTIONS: composition == "replace" entries with replaces_subagent_type
AGENT_AUGMENTS: composition == "augment" and integrates_with == "perf"
SKILL_EXTENSIONS: composition == "extend" and integrates_with == "perf"
```

If no registry exists, all maps are empty — generic perf team runs unchanged.

**Load model policy**: read `model-policy.yml` (resolve `${CLAUDE_PLUGIN_ROOT}/model-policy.yml` first, then `~/.claude-agents/model-policy.yml`, then `.claude/model-policy.yml`) and build
`POLICY[agent_key] = { "model", "effort", "fallback" }`. Every spawn below uses
`{POLICY['<key>']['model']}` — single source of truth. If unreadable, the hardcoded
default in each spawn stands.

**Deprecation fallback**: if a spawn errors with model sunset/deprecation, retry
with `POLICY[agent_key]['fallback']` and emit `⚠ <model> deprecated for <agent_key>;
retrying with <fallback>`. If the fallback also fails, hard-fail the skill and point
the operator at `model-policy.yml`.

Spawn `AGENT_AUGMENTS` alongside the performance team — they add project-specific
perf knowledge (e.g., "this ORM query pattern is known-slow in our stack").
Augmented agents focus on project-specific perf concerns only — they don't redo the
generic team's standard audit. Give them: "Focus on performance patterns specific to
this project's stack and past incidents. Don't duplicate the generic audit."
Run `SKILL_EXTENSIONS` at their phase:
- `pre-baseline`: before audit (e.g., capture baseline metrics)
- `post-baseline`: after audit, before optimization
- `post-main`: after optimization, as validation gate (e.g., benchmark comparison)

### 6. Spawn Team (ALL IN ONE MESSAGE — parallel)

**Apply `AGENT_SUBSTITUTIONS` from Step 5b** — before spawning each agent, check if its
`subagent_type` has a replacement in the map. If yes, use the custom agent instead.

#### Phase A: Audit (always runs)

**performance-lead** (subagent_type="{AGENT_SUBSTITUTIONS['performance'] or 'performance'}", model="{POLICY['performance']['model'] or 'sonnet'}", name="performance-lead"):

```
{SHARED_CONTEXT}

You are the Performance Lead. Run a full performance audit on the target scope.

## Your Tasks
1. Analyze the scan results and dig deeper into each finding
2. Profile the critical path — identify the top 5 bottlenecks by impact
3. For each finding, classify severity: CRITICAL / HIGH / MEDIUM / LOW
4. For each finding, estimate: effort (S/M/L) and impact (latency reduction, scalability gain)
5. Produce a prioritized audit report

## Audit Scope
{SCOPE}

## What to Check

### Backend
- N+1 queries and missing eager loading
- Missing database indexes (check schema + migration files)
- Unbounded queries (no LIMIT/pagination)
- Missing connection pooling
- Synchronous blocking in async code
- Missing response compression
- Missing HTTP cache headers
- External call timeouts and retry configuration
- Serialization waste (returning full objects when subset needed)
- Missing background job offloading (email, reports in request handler)

### Frontend
- Bundle size and tree-shaking effectiveness
- Code splitting on routes and heavy components
- Image optimization (format, sizing, lazy loading)
- Font loading strategy
- Render-blocking resources
- Component re-render frequency (missing memoization)
- List virtualization for large datasets
- Loading states and skeleton screens (perceived performance)
- Third-party script impact
- Core Web Vitals alignment (LCP, INP, CLS)

### Infrastructure
- Compression at proxy/framework level
- CDN configuration for static assets
- Connection pooling configuration
- Rate limiting on public endpoints
- Caching strategy (application-level, HTTP, CDN)

## Output Format
Produce the audit as:

```
## Performance Audit: {scope}

### Critical (fix now — production impact)
- **{issue}** | {file:line} | Impact: {description} | Fix: {specific change} | Effort: {S/M/L}

### High (fix before next release)
- ...

### Medium (plan for)
- ...

### Optimization Opportunities
- ...

### Architecture Recommendations
- ...

### Already Good
- ...
```

Send the full audit report to team-lead via SendMessage with subject "PERF AUDIT".
If mode is Targeted or Deep, also send specific fix instructions to backend and frontend
agents via SendMessage with subject "PERF FIX: {area}".
```

**arch-reviewer** (subagent_type="{AGENT_SUBSTITUTIONS['architect'] or 'architect'}", model="{POLICY['architect']['model'] or 'sonnet'}", name="arch-reviewer"):

```
{SHARED_CONTEXT}

You are the Architect reviewing for scalability. Your job:

1. Review the scan results for architectural performance issues
2. Identify scaling bottlenecks that code-level fixes won't solve
3. Assess whether the current architecture supports 10x growth
4. Recommend architectural changes ONLY if justified by the project stage

## Focus Areas
- Stateless vs stateful services (can they scale horizontally?)
- Database access patterns (read-heavy? write-heavy? mixed?)
- Caching strategy (is there one? is it appropriate for the stage?)
- External service dependencies (single points of failure?)
- Data flow efficiency (are we moving data unnecessarily?)
- Queue/async patterns (is work that should be async actually async?)

## Stage-Appropriate Advice
Project stage: {STAGE}

- Early: Only flag architectural issues that will be painful to fix later.
  Don't recommend distributed systems, sharding, or event-driven architecture.
- Growth: Recommend targeted improvements. Read replicas, application caching,
  background jobs, connection pooling.
- Scale: Full architectural analysis. Consider CQRS, sharding, edge computing,
  event-driven patterns where data supports it.

## Output
Produce a scalability assessment:

```
## Scalability Assessment

### Current Architecture
{description of what exists}

### Bottlenecks at 10x Scale
1. {bottleneck} — {why it breaks} — {recommendation}

### Recommended Changes (stage-appropriate)
1. {change} — {effort} — {impact} — {when to do it}

### No-Change Needed
- {things that already scale well}
```

Send your assessment to team-lead via SendMessage with subject "SCALABILITY ASSESSMENT".
```

#### Phase B: Optimize (if PERF_MODE is Targeted or Deep)

Wait for the performance audit to complete before spawning optimization agents.
Parse the audit report and extract specific fix instructions per layer.

**backend-optimizer** (subagent_type="{AGENT_SUBSTITUTIONS['backend'] or 'backend'}", model="{POLICY['python-backend']['model'] or 'sonnet'}", name="backend-optimizer"):

```
{SHARED_CONTEXT}

You are the Backend engineer implementing performance optimizations.

## Your Task
Implement the backend fixes identified in the performance audit.
Wait for the performance-lead to send you specific fix instructions via SendMessage.

## Rules
- Only implement fixes classified as CRITICAL or HIGH (unless mode is Deep)
- Run the project's test suite after each change to verify no regressions
- Run linters and type checkers before marking tasks done
- Measure the optimization if possible (add timing logs, check query plans)
- Don't refactor code that isn't in the performance audit
- Don't add new dependencies without checking if the framework has a built-in solution
- Don't add caching libraries to early-stage projects — use HTTP cache headers first

## When Done
Report what you changed and the expected impact to team-lead via SendMessage.
Mark your tasks as completed.
```

**frontend-optimizer** (subagent_type="{AGENT_SUBSTITUTIONS['frontend'] or 'frontend'}", model="{POLICY['frontend']['model'] or 'sonnet'}", name="frontend-optimizer"):

```
{SHARED_CONTEXT}

You are the Frontend engineer implementing performance optimizations.

## Your Task
Implement the frontend fixes identified in the performance audit.
Wait for the performance-lead to send you specific fix instructions via SendMessage.

## Rules
- Only implement fixes classified as CRITICAL or HIGH (unless mode is Deep)
- Run the project's build, lint, and type check after each change
- Verify bundle size impact of your changes (build and check output size)
- Don't refactor code that isn't in the performance audit
- Don't add new dependencies for optimizations the framework already supports
- Prefer framework-level solutions (next/image, React.lazy, etc.) over manual implementations
- Test loading states and skeleton screens visually if you add them

## When Done
Report what you changed and the expected impact to team-lead via SendMessage.
Mark your tasks as completed.
```

#### Phase C: Validate (always runs after optimization)

**qa-validator** (subagent_type="{AGENT_SUBSTITUTIONS['qa'] or 'qa'}", model="{POLICY['qa']['model'] or 'sonnet'}", name="qa-validator"):

```
{SHARED_CONTEXT}

You are QA validating that performance optimizations didn't break anything.

## Your Task
1. Wait for backend-optimizer and frontend-optimizer to complete
2. Run the full test suite (backend tests, frontend tests, lint, type check)
3. If load tests exist ({EXISTING_PERF_TOOLS}), run them and compare to baseline
4. Verify no new test failures were introduced
5. Check that no functionality was removed or degraded
6. If mode is Deep: run build and report final bundle size

## Validation Checklist
- [ ] Backend tests pass
- [ ] Frontend tests pass
- [ ] Lint passes (no new warnings)
- [ ] Type check passes
- [ ] Build succeeds
- [ ] No new console errors/warnings
- [ ] Load test results (if applicable): {baseline} vs {after}

## Output
Produce a validation report:

```
## Performance Validation Report

### Test Results
- Backend: {pass/fail} ({N} tests)
- Frontend: {pass/fail} ({N} tests)
- Lint: {pass/fail}
- Type check: {pass/fail}
- Build: {pass/fail}

### Load Test Comparison (if applicable)
| Metric | Before | After | Delta |
|--------|--------|-------|-------|
| p50 latency | | | |
| p99 latency | | | |
| Throughput (RPS) | | | |
| Error rate | | | |

### Bundle Size (if applicable)
| Bundle | Before | After | Delta |
|--------|--------|-------|-------|
| Main | | | |
| Vendor | | | |
| Total | | | |

### Regressions Found
- {list or "none"}
```

Send your report to team-lead via SendMessage with subject "PERF VALIDATION".
```

### 7. Collect Results + Produce Report

After all agents complete, aggregate results into the final report:

```markdown
# Performance Optimization Report: {scope}

## Mode: {PERF_MODE} | Stage: {STAGE} | Scope: {SCOPE}

## Audit Summary
{from performance-lead}

## Scalability Assessment
{from arch-reviewer}

## Optimizations Applied
### Backend
{from backend-optimizer or "audit-only — no changes"}

### Frontend
{from frontend-optimizer or "audit-only — no changes"}

## Validation
{from qa-validator}

## Recommendations (not yet implemented)
{remaining MEDIUM/LOW items from audit}

## Next Steps
1. {prioritized action items}
```

### 8. Cleanup + Knowledge Base + KG Update (dual write)

1. Send shutdown_request to all teammates
2. TeamDelete after all confirm
3. Append findings to `.claude/knowledge/agents/performance.md`
   + `kg-write.sh domain "perf finding: {summary}" "perf"`
4. If architectural decisions were made → append to `.claude/knowledge/shared/decisions.md`
   + `kg-write.sh decision "perf decision: {summary}" "perf"`
5. If new patterns identified → append to `.claude/knowledge/shared/patterns.md`
   + `kg-write.sh pattern "perf pattern: {summary}" "perf"`

```bash
KG_WRITE="${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/kg-write.sh"   # plugin install: Claude Code substitutes the root at load
[ -f "$KG_WRITE" ] || KG_WRITE=".claude/skills/knowledge-graph/kg-write.sh"   # symlink install
[ -f "$KG_WRITE" ] && "$KG_WRITE" "{type}" "{one-line summary}" "perf"
```

If KG nodes from Step 1 informed the audit (e.g., a past decision constrained the
optimization approach), reinforce those nodes.

### 9. Continuation

After presenting the report:

```
Performance optimization complete.

What's next?
  [1] Fix remaining items — pick specific findings to address
  [2] Run /qa commit — validate all changes
  [3] Create PR — /pr
  [4] Run deeper analysis — /perf {scope} --deep
  [5] Done for now
```

If autopilot is active, skip this prompt and continue the autopilot loop.

## Completion Verification

After Step 9 (Continuation), spawn the completion-verifier agent (subagent_type="completion-verifier", model="sonnet"):

```
SKILL_NAME: perf
FEATURE_NAME: {scope-slug}
PLAN_PATH: .claude/plans/{feature-name}.md (if applicable)
SPEC_PATH: .claude/specs/{feature-name}.md (if applicable)
FAILURE_LOG: .claude/knowledge/shared/completion-failures.jsonl
AUTO_FIX: false
```

Wait for output. Display verbatim — PASS, GAPS FOUND, or INCONCLUSIVE.
Do NOT block on gaps. User decides whether to rerun.

## Cost Optimization

| Role | Model | Rationale |
|------|-------|-----------|
| explore-light (scan) | haiku | Cheap codebase scan, 60x savings vs Sonnet |
| performance-lead | sonnet | Needs depth for profiling analysis |
| arch-reviewer | sonnet | Architecture reasoning |
| backend-optimizer | sonnet | Code generation, bounded scope |
| frontend-optimizer | sonnet | Code generation, bounded scope |
| qa-validator | sonnet | Test execution and validation |

### Mode Cost Estimates

| Mode | Agents | Approx. Cost |
|------|--------|-------------|
| Audit | explore-light + performance + architect | ~15x |
| Targeted | + backend + frontend + qa | ~30x |
| Deep | + load tests + benchmarks | ~50x |

## Common Patterns

### Audit a specific endpoint
```
/perf GET /api/products --backend-only
```
Spawns: performance + architect. Focuses on that endpoint's query patterns, caching, serialization.

### Frontend performance pass
```
/perf --frontend-only
```
Spawns: performance + frontend + qa. Bundle analysis, code splitting, image optimization, Web Vitals.

### Full optimization before launch
```
/perf --deep
```
Spawns: full team. Audit + implement + load test + validate. Most thorough.

### Quick audit for PR review
```
/perf src/api/routes/ --audit-only
```
Read-only analysis. No code changes. Fast and cheap.

---

## Context Hygiene

After the performance report and any code changes are complete, print this block **verbatim**:

```
─────────────────────────────────────────────
💡 Context tip — /perf accumulates profiling output, benchmark data, and
   optimization proposals from multiple agents. Heavy after a --deep or
   full-codebase run.

   Changes implemented → going to PR?
     /compact focus on perf improvements — {scope} optimized, ready to PR
     (Keeps the what-changed summary alive for the PR body.)

   Audit only (--audit-only), no changes made?
     Low context pressure — continue directly to planning the fixes.
     Or /clear + new session with "Implement perf fixes from audit: {key findings}"

   Multiple optimization passes planned?
     New session per pass. Perf context from pass 1 biases judgment in pass 2 —
     you'll see the old bottlenecks as fixed when they might not be.
─────────────────────────────────────────────
```
