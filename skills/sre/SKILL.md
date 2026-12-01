---
name: sre
description: "Run SRE operations. Usage: /sre <command> <--monitor-mode>. Commands: status, health, logs, deploy-check, ci, sleep, wake, debug, rebuild, watch"
user-invocable: true
arguments: "<command> <options>"
priority: 60
trigger: "deploy|health check|infra|service status|logs|uptime|railway|vercel|fly|render|kubernetes|k8s|staging health|production health"
---

# SRE Skill

Wraps the SRE agent for infrastructure operations. Reads project context from CLAUDE.md to route to the right tools.

## Project Context Discovery (Deep)

Discovery is scoped per command — platform-touching commands get the full landscape,
local-only commands read just what they need:

| Command | Discovery |
|---------|-----------|
| `status`, `health`, `logs`, `deploy-check`, `ci`, `sleep`, `wake`, `debug` | Full discovery (Steps 1-4 below) |
| `rebuild`, `watch` | Minimal — read CLAUDE.md tables only (Local Dev Services, Environments, Infrastructure); skip Steps 2-4 |

Full discovery runs for platform-touching commands to ensure context is current.
If `/calibrate` has already run, Step 2 is replaced by reading `project-profile.md`
(Step 1 still runs — the KB read is how past incidents surface during `debug`).

### Step 1: Read existing context

Read in this order (context-loading.md tiered protocol):

**Tier 0:**
1. `CLAUDE.md` — Infrastructure table, services, health endpoints
2. `.claude/project-profile.md` — Architecture, deploy platform (from /calibrate)

**Compiled Memory Context (arth-memory Tier 0.5 — if configured):** the first
rung of the 3-rung ladder (full contract: `skills/_lib/arth-memory-tier05.md`).
Attempted ONLY when both bash gates below pass — each line is a single
trivial command (a compound block trips the Bash guard):
```bash
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-memory.sh" status                            # must print "configured" — anything else → skip to Tier 0.5 Knowledge Graph below
grep -m1 '^ARTH_MEMORY_HEALTH=' .claude/.arth-memory.env 2>/dev/null   # must be ARTH_MEMORY_HEALTH=ok — anything else (or missing file) → skip to Tier 0.5 Knowledge Graph below
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-memory.sh" scope-key                          # → owner/repo; becomes the compile_context scope_key arg
```
If both gates pass, call `mcp__arth-memory__compile_context` with:
- `scope_key` — the `scope-key` output above
- `task` — the same 3-5 keywords ({sre command} {service keywords}) that the
  kg-query call below uses (extract once, reuse for both — do not derive a
  second keyword set)
- `budget: 2000`

If the tool is unavailable, errors, or returns empty: inject nothing and fall
through to the kg-query call below, unchanged.

On success: prepend the result under `## Compiled Memory Context
(arth-memory)`, `[mem:…]` citation tokens preserved verbatim.

**Tier 0.5 — Knowledge Graph (fallback rung — fires when arth-memory is
absent, unhealthy, or returned nothing above; fast, ranked):**
```bash
KG_SCRIPT="${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/kg-query.sh"   # plugin install: Claude Code substitutes the root at load
[ -f "$KG_SCRIPT" ] || KG_SCRIPT=".claude/skills/knowledge-graph/kg-query.sh"   # symlink install
if [ -f "$KG_SCRIPT" ]; then
    kg_result=$("$KG_SCRIPT" "{sre command} {service keywords}" --top 10 --threshold 0.3 2>/dev/null)
    # Surfaces: past infra decisions, incident patterns, platform conventions
fi
```

**Tier 1 — KB files (always, KG supplements):**
3. `.claude/knowledge/agents/sre.md` — Past incidents, platform patterns learned
4. `.claude/knowledge/shared/decisions.md` — Infrastructure decisions made

**Tier 2 — Selective:**
5. Grep `.claude/qa-knowledge/incidents/` for service/platform keywords

### Step 2: Detect deploy platform (if not in profile)

Scan project files to identify the FULL infrastructure stack:

**Cloud Provider Detection:**
| Signal | Provider | What to check |
|--------|----------|--------------|
| `AWS_*` env vars, `~/.aws/`, `samconfig.toml`, `cdk.json` | AWS | Regions, services, IAM roles |
| `GOOGLE_*` env vars, `app.yaml`, `cloudbuild.yaml` | GCP | Projects, regions, services |
| `AZURE_*` env vars, `azure-pipelines.yml` | Azure | Subscriptions, resource groups |

**Platform Detection:**
| Signal | Platform | CLI | MCP Available |
|--------|----------|-----|--------------|
| `railway.json`, `railway.toml`, `Procfile` | Railway | `railway` | Railway MCP |
| `vercel.json`, `.vercel/` | Vercel | `vercel` | Vercel MCP |
| `fly.toml` | Fly.io | `flyctl` | — |
| `render.yaml` | Render | `render` | — |
| `heroku.yml`, `Procfile` + Heroku remote | Heroku | `heroku` | — |
| `netlify.toml` | Netlify | `netlify` | — |
| `terraform/`, `*.tf` | Terraform (IaC) | `terraform` | AWS/GCP MCP |
| `pulumi/`, `Pulumi.yaml` | Pulumi (IaC) | `pulumi` | AWS/GCP MCP |
| `cdk/`, `cdk.json` | AWS CDK | `cdk` | AWS MCP |
| `k8s/`, `helm/`, `Chart.yaml`, `kustomize/` | Kubernetes | `kubectl`, `helm` | K8s MCP |
| `docker-compose.yml` + no platform | Docker only | `docker` | Docker MCP |
| `serverless.yml` | Serverless Framework | `sls` | AWS/GCP MCP |
| `firebase.json` | Firebase | `firebase` | Firebase MCP |
| `supabase/config.toml` | Supabase | `supabase` | Supabase MCP |

**Procfile tiebreak**: `Procfile` matches both Railway and Heroku — if a Heroku git remote
exists (`git remote -v | grep heroku`) or `heroku.yml` is present, treat as Heroku; otherwise Railway.

**Database Detection:**
| Signal | Database | Monitoring |
|--------|----------|-----------|
| `DATABASE_URL` contains `postgres` | PostgreSQL | pg_stat, connection pool health |
| `DATABASE_URL` contains `mysql` | MySQL | slow query log, connection health |
| `MONGODB_URI` | MongoDB | mongosh status, replica set health |
| `REDIS_URL` | Redis | `redis-cli info`, memory, connections |
| `ELASTICSEARCH_URL` | Elasticsearch | cluster health, index status |

**Monitoring/Observability Detection:**
| Signal | Tool | What it provides |
|--------|------|-----------------|
| `SENTRY_DSN` or `@sentry/` import | Sentry | Error tracking, performance |
| `DATADOG_*` env vars | Datadog | APM, logs, metrics |
| `NEW_RELIC_*` env vars | New Relic | APM, infrastructure |
| `GRAFANA_*` or `grafana/` | Grafana | Dashboards, alerting |
| `PROMETHEUS_*` or `prometheus/` | Prometheus | Metrics collection |
| `PAGERDUTY_*` env vars | PagerDuty | Incident management |
| `OPSGENIE_*` env vars | OpsGenie | Alert routing |

**CI/CD Detection (used by /ci-fix but discovered here for completeness):**
| Signal | CI Platform | CLI |
|--------|------------|-----|
| `.github/workflows/` | GitHub Actions | `gh run` |
| `.gitlab-ci.yml` | GitLab CI | `glab ci` |
| `Jenkinsfile` | Jenkins | Jenkins API |
| `.circleci/config.yml` | CircleCI | `circleci` CLI |
| `bitbucket-pipelines.yml` | Bitbucket Pipelines | Bitbucket API |
| `.buildkite/` | Buildkite | `buildkite-agent` |
| `azure-pipelines.yml` | Azure DevOps | `az pipelines` |
| `.travis.yml` | Travis CI | Travis API |

### Step 3: Recommend missing tools

Based on what was detected, recommend tools the project SHOULD have:

**Format:**
```
SRE Recommendations for {project}:

Platform: {detected platform}
Database: {detected databases}
Monitoring: {detected or MISSING}
CI/CD: {detected CI platform}

Missing (recommended):
  ⚠ No monitoring detected — recommend Sentry (free tier, 5K errors/mo)
    Install: pip install sentry-sdk / npm install @sentry/node
  ⚠ No Redis health monitoring — recommend redis-cli in health checks
  ⚠ No MCP server for {platform} — would enable direct platform queries
    /calibrate can install this automatically

Data sources to connect:
  • {platform} logs → available via {CLI/MCP}
  • {database} metrics → available via {query/MCP}
  • {monitoring tool} alerts → available via {API/MCP}
  • Health endpoints: {list from CLAUDE.md or recommend adding}
```

### Step 4: Write discoveries to knowledge base

After discovery, update these files (if `.claude/knowledge/` exists):
- Append to `knowledge/agents/sre.md`: platform detected, services found, health endpoints
- If first time: create the file with initial platform context

## Argument Parsing

Parse from the argument string:
- `command`: Optional. One of: `status`, `health`, `logs`, `deploy-check`, `ci`, `sleep`, `wake`, `debug`, `rebuild`, `watch`. Defaults to `status` if omitted.
- `--monitor-mode`: Optional flag for `health`. Report only on failure — no output on success. Used by scheduled checks registered via `watch` (CronCreate fallback).
- Options vary by command (see below).

## Spawn Setup (before any agent-spawning command)

### Composition Loading (Registry Lookup)

If `.claude/registry.json` does not exist, set `AGENT_SUBSTITUTIONS` empty and skip.
Otherwise read it and build from `source == "project"` entries:

```
AGENT_SUBSTITUTIONS: entries where composition == "replace" and replaces_subagent_type exists
  → when spawning, use the custom agent instead of the generic "sre"
```

If no registry exists or the JSON is malformed, the map is empty — zero regression for
uncalibrated projects.

### Load Model Policy (Single Source of Truth)

Read `model-policy.yml` — resolve from the first that exists: `${CLAUDE_PLUGIN_ROOT}/model-policy.yml` (marketplace plugin), `~/.claude-agents/model-policy.yml` (git-clone install), then `.claude/model-policy.yml` (project copy). Build:

```
POLICY['sre'] = { "model": ..., "effort": ..., "fallback": ... }
```

If `model-policy.yml` is missing or unparseable, use the hardcoded default (`"sonnet"`)
shown in each spawn — zero regression.

### Deprecation Fallback Protocol

When a spawn returns a model-sunset/deprecation error: read `POLICY['sre']['fallback']`,
emit `⚠ <model> deprecated for sre; retrying with <fallback>`, and retry the spawn once.
If the fallback also fails, hard-fail pointing to `model-policy.yml`. Never silently
drop the agent.

## Commands

### `/sre` or `/sre status`
Full system status — all services, all environments.

Spawn SRE agent:
```
subagent_type: AGENT_SUBSTITUTIONS['sre'] or "sre"
model: "{POLICY['sre']['model'] or 'sonnet'}"
prompt: "Run a full status check. Read CLAUDE.md ## Environments table. For each environment, check status using the appropriate method from the Access Methods table in project-profile.md.
1. Check deployment platform service status (Railway MCP, Vercel CLI, etc.)
2. Hit all health endpoints listed in CLAUDE.md
3. Check latest GitHub Actions: gh run list --branch main --limit 3
Report a structured pass/fail table."
```

### `/sre health`
Quick health check — just hit endpoints.

Spawn SRE agent:
```
subagent_type: AGENT_SUBSTITUTIONS['sre'] or "sre"
model: "{POLICY['sre']['model'] or 'sonnet'}"
prompt: "Quick health check. Read CLAUDE.md ## Environments table. Hit the health endpoint for every listed environment (URL + Health column). Report pass/fail per environment. Skip environments with <!-- TODO --> URLs."
```

### `/sre logs [service]`
View recent deploy logs. Default service: first service in Infrastructure table.

Spawn SRE agent:
```
subagent_type: AGENT_SUBSTITUTIONS['sre'] or "sre"
model: "{POLICY['sre']['model'] or 'sonnet'}"
prompt: "Get recent deploy logs for '{service or default}'. Read CLAUDE.md for infrastructure details. Use platform-appropriate tools (Railway MCP, Vercel CLI, etc.). Filter for errors and summarize issues found."
```

### `/sre deploy-check`
Verify latest deployment succeeded end-to-end.

Spawn SRE agent:
```
subagent_type: AGENT_SUBSTITUTIONS['sre'] or "sre"
model: "{POLICY['sre']['model'] or 'sonnet'}"
prompt: "Full deployment verification. Read CLAUDE.md for infrastructure.
1. Check recent CI runs: gh run list --branch main --limit 5
2. Check deployment platform for latest deploys
3. Hit all health endpoints
4. Compare migration state if applicable
Report structured pass/fail for each step."
```

### `/sre ci`
Check CI/CD pipeline status and diagnose failures.

Spawn SRE agent:
```
subagent_type: AGENT_SUBSTITUTIONS['sre'] or "sre"
model: "{POLICY['sre']['model'] or 'sonnet'}"
prompt: "Check CI/CD status:
1. gh run list --branch main --limit 5
2. If any failed: gh run view <id> --log-failed
3. Report which workflows passed/failed, failure details, suggested fixes."
```

### `/sre sleep`
Sleep staging to save costs (platform-specific).

Spawn SRE agent:
```
subagent_type: AGENT_SUBSTITUTIONS['sre'] or "sre"
model: "{POLICY['sre']['model'] or 'sonnet'}"
prompt: "Sleep the specified environment (default: first staging-type environment from CLAUDE.md ## Environments table). Read CLAUDE.md for environment details. Use platform-appropriate commands. Verify services scaled to 0. Report estimated savings."
```

### `/sre wake`
Wake staging environment.

Spawn SRE agent:
```
subagent_type: AGENT_SUBSTITUTIONS['sre'] or "sre"
model: "{POLICY['sre']['model'] or 'sonnet'}"
prompt: "Wake the specified environment (default: first staging-type environment from CLAUDE.md ## Environments table). Read CLAUDE.md for environment details. Use platform-appropriate commands. Wait for health checks to pass. Report status."
```

### `/sre debug [description]`
Systematic debugging of a production issue.

Spawn SRE agent:
```
subagent_type: AGENT_SUBSTITUTIONS['sre'] or "sre"
model: "{POLICY['sre']['model'] or 'sonnet'}"
prompt: "Debug this issue: '{description}'. Read CLAUDE.md for infrastructure.
Read CLAUDE.md ## Environments table. For each environment, check status using the appropriate
method from the Access Methods table in project-profile.md.

Systematic approach:
1. CONFIRM — check health endpoints + metrics for all environments in the Environments table
2. SCOPE — which service(s) and environment(s) affected?
3. DIAGNOSE — RED method (Rate/Errors/Duration) for API, USE method (Utilization/Saturation/Errors) for infra
4. Check deployment logs for errors
5. Check GitHub Actions for recent failures
6. ROOT CAUSE — what specifically caused the issue?
7. CLASSIFY FIX TYPE — determine if this is:
   a. Infra-only fix (restart, config change, scale, DNS) → fix directly, verify health
   b. Code bug → escalate to /fix (do NOT fix code directly — /fix has verification pipeline)
8. IF INFRA FIX:
   - Apply the fix (restart, config change, etc.)
   - Verify health endpoints for affected environments
   - Ask user to smoke-test if config was changed
   - Optionally send PushNotification {title: 'Infra fix verified', body: '{summary}'} for the away-from-keyboard case (Anthropic API only — attempt, degrade silently if unavailable)
   - Write incident report
9. IF CODE BUG:
   - Document findings (root cause, affected files, evidence)
   - Escalate to /fix with all context — /fix will handle QA, testing, and PR
   - Do NOT write code or create PRs from /sre debug

After root cause is identified, also write a QA incident file at
.claude/qa-knowledge/incidents/{YYYY-MM-DD}-{slug}.md with root cause, how QA missed it, and regression test recommendation."
```

**Post-debug handoff:**

After `/sre debug` completes:

| Fix type | What happens next |
|----------|------------------|
| Infra fix applied | Verify health → ask user to smoke-test → "What's next?" |
| Code bug identified | Route to `/fix {description} --severity {severity}` with all gathered evidence. `/fix` handles: root cause verification → scope lock → behavior contract → implement → QA → user test → PR |
| Inconclusive | Present findings → ask user: "Should I investigate further, or route to /fix?" |

**What's next (after infra fix):**
```
Fix applied and verified. Environments healthy.

What's next?
  [1] Monitor — /sre health in 5 min to confirm fix holds
  [2] Investigate further — check related systems
  [3] See project status — /onboard
  [4] Done for now
```

### `/sre watch [service]`
Continuous health monitoring using the Monitor tool — a background poll script wakes the
agent only on a health status change; zero tokens while healthy.

**Do NOT spawn an agent.** Run directly:

1. **Read CLAUDE.md** for health endpoints (## Environments table) and deploy platform.

2. **If the `/monitor` skill is installed** (`.claude/skills/monitor/` exists or it appears
   in the skill list): delegate — run `/monitor deploy <service> --url <health-endpoint>`
   and stop. `/monitor` is the single source of truth for persistent watchers
   (`.claude/monitors/.active`); do not create a parallel watcher here.

3. **Otherwise, check for an existing watcher**:
   ```bash
   cat .claude/monitors/.active 2>/dev/null | grep "deploy-<service>"
   ```
   If one is already registered for this service, print it and exit.

4. **Write the poll script** to `.claude/monitors/deploy-<service>.sh` (the same verified
   pattern `/monitor deploy` uses):
   ```bash
   #!/usr/bin/env bash
   # Monitor: deploy-<service> — wakes the agent on health status change
   SERVICE="<service>"
   HEALTH_URL="<health endpoint from CLAUDE.md>"
   LAST_STATUS=""
   echo "MONITOR_START: deploy-$SERVICE url=$HEALTH_URL"
   while true; do
       HTTP_CODE=$(curl -s -o /dev/null -w "%{http_code}" "$HEALTH_URL" 2>/dev/null)
       if [ "$HTTP_CODE" != "$LAST_STATUS" ] && [ -n "$LAST_STATUS" ]; then
           echo "DEPLOY_EVENT: service=$SERVICE http_code=$HTTP_CODE url=$HEALTH_URL"
       fi
       LAST_STATUS="$HTTP_CODE"
       sleep 30
   done
   ```

5. **Register the script with the Monitor tool** (skills can't invoke Monitor directly —
   ask Claude to run the script as a background watcher that wakes on `DEPLOY_EVENT:` lines).
   Record `deploy-<service> <PID> <timestamp>` in `.claude/monitors/.active` so
   `/monitor stop` can list and stop it.

6. **When the agent wakes on a DEPLOY_EVENT**: run `/sre health` for the affected
   environment; on failure, escalate to `/sre debug` (or `/ci-fix` if CI caused it).
   Optionally send `PushNotification {title: "Deploy health change", body: "<service>: <status>"}`
   (Anthropic API only — attempt, degrade silently if unavailable).

7. **Fallback when Monitor is unavailable** (Monitor is interactive-session only and not
   available on Bedrock/Vertex/Foundry): register a session-scoped scheduled check instead:
   ```
   CronCreate {prompt: "/sre health --monitor-mode", schedule: "*/5 * * * *"}
   ```
   In `--monitor-mode`, `/sre health` reports only on failure — no output on success.
   Session-scoped: lost on exit; use `/schedule` for a persistent cloud routine. If neither
   tool is available, run `/sre health` manually.

8. **Report**:
   ```
   Monitor active: deploy-<service>
     Watching: <health endpoint> (background poll script, 30s interval)
     Wakes agent on: DEPLOY_EVENT (health status change)
     While healthy: zero tokens — no agent turns between events.
     Stop: /monitor stop deploy-<service>
   ```

### `/sre rebuild`
Clean rebuild of a monorepo — nuke caches, rebuild all packages, restart services.

This is the nuclear option when turbo/next/tsc caching causes stale builds, phantom errors, or "works locally but not in dev server" issues.

Steps to execute directly (do NOT spawn an agent — run these yourself):

1. **Read CLAUDE.md** for project root, build commands, and Local Dev Services table.

2. **Stop running services** using the stop/kill commands from CLAUDE.md:
   ```bash
   # Read Local Dev Services table for ports and kill running processes
   lsof -ti:<port> | xargs kill -9 2>/dev/null
   ```

3. **Nuke all caches**:
   ```bash
   cd <project-root> && rm -rf node_modules/.cache .next .turbo packages/*/dist packages/*/.next packages/*/.turbo
   ```

4. **Rebuild from scratch** using the project's build command from CLAUDE.md:
   ```bash
   cd <project-root> && <build-command>
   ```
   For monorepos, if the top-level build fails, try building packages individually in dependency order (read `pnpm-workspace.yaml` or `package.json` workspaces to determine order).

5. **Restart services** using start commands from CLAUDE.md Local Dev Services table.

6. **Verify**:
   - Hit health endpoints from CLAUDE.md (or the ports listed in Local Dev Services table)
   - Check no build errors in output

Report success/failure with before/after comparison (which packages rebuilt, any errors).

## Knowledge Base Integration

**Protocol**: Read small files fully (Tier 1). For directories, grep first,
read only matches (Tier 2). Skip gracefully if missing. Only write back when something NEW is discovered.

### Read (on every full-discovery /sre invocation — see the per-command scoping table above):
- **Tier 1**: `knowledge/agents/sre.md` — past incidents and platform patterns
- **Tier 2**: `qa-knowledge/incidents/` — grep for service/platform keywords, read matching only
- **Tier 1**: `.claude/wikis/*/wiki/index.md` — topic wiki indexes (grep for infrastructure keywords)

### Write back (dual write — KB file + KG node):
- Incident → `qa-knowledge/incidents/{date}-{slug}.md`
  + `kg-write.sh domain "incident: {slug} — {root_cause}" "sre"`
- Append to `knowledge/agents/sre.md`:
  ```
  ### {date} — {incident title}
  **Platform**: {platform}
  **Root cause**: {what happened}
  **Fix**: {what was done}
  **Prevention**: {how to avoid next time}
  ```
  + `kg-write.sh domain "sre: {platform} — {root_cause_pattern}" "sre"`
- If infra decision made → append to `knowledge/shared/decisions.md`
  + `kg-write.sh decision "infra: {decision summary}" "sre"`

```bash
KG_WRITE="${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/kg-write.sh"   # plugin install: Claude Code substitutes the root at load
[ -f "$KG_WRITE" ] || KG_WRITE=".claude/skills/knowledge-graph/kg-write.sh"   # symlink install
[ -f "$KG_WRITE" ] && "$KG_WRITE" "{type}" "{one-line summary}" "sre"
```

If KG nodes from Step 1 helped diagnosis (past incident pattern matched), reinforce them.

### After first discovery on a project:
- Platform summary → `knowledge/agents/sre.md`
- Infrastructure details → update `project-profile.md` if incomplete
- MCP server recommendations → `/calibrate`

## /calibrate Integration

When `/calibrate` runs, it reads all agent definitions to build recommendations.
The SRE skill contributes:

1. **Platform detection results** → /calibrate uses for MCP server recommendations
2. **Missing monitoring tools** → /calibrate includes in "recommended tools"
3. **Health endpoint inventory** → /calibrate writes to project profile
4. **CI/CD platform** → /calibrate uses for ci-fix configuration

If `/calibrate` has already run, /sre reads `project-profile.md` instead of re-discovering.
If `/calibrate` hasn't run, /sre does its own discovery and recommends running `/calibrate`.

## Monitor Integration — Auto-Remediation Loop

`/sre watch` (above) registers a background health watcher. When it fires, the agent
**automatically loops through diagnose → remediate → verify**, with no polling overhead
on the agent side.

### How the auto-remediation loop works

```
[Health status change (Monitor background poll script)]
              │
              ▼
[DEPLOY_EVENT line wakes the agent]
              │
    ──────────┴──────────
    │ FAILED/UNHEALTHY  │      │ HEALTHY — no-op, watcher stays registered
    ▼                          ▼
[/sre agent wakes]
              │
              ├─► CONFIRM — hit all health endpoints
              ├─► SCOPE — which service(s) affected?
              ├─► DIAGNOSE — RED method (Rate/Errors/Duration)
              ├─► CLASSIFY — infra fix vs code bug?
              │
              ├─► INFRA FIX:
              │     Apply fix (restart, env var, scale)
              │     Verify health endpoints
              │     Discord notification (optional PushNotification — degrade silently)
              │     Watcher stays registered for the next event
              │
              └─► CODE BUG:
                    Document root cause + evidence
                    Escalate to /ci-fix with full context
                    /ci-fix handles patch → resubmit → verify loop
```

**Persistent watchers** are `/monitor`'s territory — it owns `.claude/monitors/.active`
and the watcher scripts; `/sre watch` delegates to it when installed.

**Webhook-driven dispatch** (deploy-platform webhooks POSTing to an endpoint that
dispatches skills, as sketched in the repo template `monitors/deploy-health.json`) is a
**future design — not yet executable**. There is no webhook endpoint or cron-trigger
Monitor runtime in a local Claude Code session. See
`docs/architecture/monitor-integration.md`. Do not instruct users to configure platform
webhooks.

### Availability caveats

- **Monitor tool**: interactive sessions only; not available on Bedrock/Vertex/Foundry.
- **PushNotification**: Anthropic API only; needs a logged-in / Remote Control session — attempt, degrade silently.
- **CronCreate**: available everywhere but session-scoped — lost on exit; use `/schedule` for persistence.
- If none are available: run `/sre health` manually after deploys.

### Cost comparison

| Approach | Tokens per cycle | Latency |
|----------|-----------------|---------|
| Manual `/sre health` checks | ~300 tokens/check × N checks | Manual only |
| CronCreate poll every 5 min | ~300 tokens/5 min, always-on | Up to 5 min |
| Monitor (background script, event-driven) | 0 tokens while healthy | <30s after status change |

## Cost

~10-20 units per invocation, depending on investigation depth (command-dependent).

**Spawn ladder:** `status` / `health` / `logs` / `deploy-check` / `ci` / `sleep` / `wake` /
`debug`: 1 Sonnet SRE agent (routed by detected platform: AWS / Railway / Fly.io / GCP / Vercel / etc.).
`rebuild` / `watch`: no agent — inline execution, near-zero spawn cost.
× 1.2 KB factor (project-profile.md, CLAUDE.md, .claude/knowledge/agents/sre.md).

Tier weights: Haiku=1, Sonnet=7, Opus=50.
