# Architecture: Monitor Integration Across the Toolkit

## Overview

Claude Code's **Monitor** tool registers background scripts that fire on external events
rather than running on a schedule. This document describes how Monitor is integrated
across the toolkit's skills and hooks, replacing polling loops with event-driven triggers.

## Why Monitor (Not Polling)

| Approach | Tokens while idle | Latency | Complexity |
|----------|------------------|---------|------------|
| Manual check | 0 (human waits) | Human reaction time | None |
| Cron/sleep poll | ~300 tokens/poll × N polls | Up to poll interval | State management needed |
| Webhook + Monitor | **0 tokens while idle** | **<1s after event** | One-time webhook setup |

The tweet-to-toolkit pipeline (`/monitor-tweet`) was the first skill to use Monitor.
All skills below follow the same pattern: webhook listener → event filter → skill invoked.

---

## Skills with Monitor Integration

### `/ci-fix` — CI Auto-Remediation Loop

**Pattern**: Monitor watches GitHub Actions → detects failure → spawns `/ci-fix` → fix → resubmit → watches again.

**Config**: `.claude/monitors/github-ci.json`
```json
{
  "name": "github-ci-failure-watcher",
  "trigger": "webhook",
  "endpoint": "/webhooks/github",
  "filter": "$.action == 'completed' AND $.workflow_run.conclusion == 'failure' AND $.workflow_run.head_branch != 'main'",
  "skill": "ci-fix",
  "args": "ci {{$.workflow_run.head_branch}}"
}
```

**Loop**: After each fix push, `/ci-fix` registers a single-fire verify watcher for
the new CI run. The loop terminates on green CI, Discord alert, or 3 exhausted attempts.

**CI wait upgrade**: The `sleep 90 && gh run list` step is Monitor-aware — if the
config exists, it waits for the event instead of sleeping.

---

### `/sre` — Deploy Failure Auto-Remediation Loop

**Pattern**: Monitor watches deploy webhooks → detects failure/crash → wakes `/sre debug` → diagnose → infra fix or escalate to `/ci-fix`.

**Config**: `.claude/monitors/deploy-health.json`
```json
{
  "name": "deploy-failure-watcher",
  "trigger": "webhook",
  "endpoint": "/webhooks/deploy-status",
  "filter": "$.status == 'FAILED' OR $.status == 'CRASHED' OR $.health_status == 'UNHEALTHY'",
  "skill": "sre",
  "args": "debug {{$.service_name}} — deploy event: {{$.status}}"
}
```

**Cron fallback** (no webhook): `.claude/monitors/health-cron.json` with `"trigger": "cron"`,
`"schedule": "*/5 * * * *"` — polls every 5 min but reports only on failure.

**New command**: `/sre watch [service]` — interactive setup for the Monitor watcher.

---

### `/pr` — Automatic Post-Merge Workflow

**Pattern**: After PR creation, Monitor registers a single-fire watcher for the merge event →
branch cleanup → checkout main → pull → `/onboard`.

**Config**: Registered dynamically by `/pr` after `gh pr create`:
```json
{
  "name": "pr-merge-watcher-{{pr_number}}",
  "trigger": "webhook",
  "endpoint": "/webhooks/github",
  "filter": "$.action == 'closed' AND $.pull_request.merged == true AND $.pull_request.number == {{pr_number}}",
  "skill": "pr",
  "args": "post-merge {{pr_number}}",
  "fire_once": true
}
```

**`fire_once: true`** prevents duplicate post-merge runs.

---

### `/autopilot` — Merge-Triggered Loop Continuation

**Pattern**: In the `awaiting_merge` phase, Monitor replaces manual user input.
When GitHub fires `pull_request.closed + merged=true`, the autopilot loop resumes
automatically with phase reset to `assess`.

**Depends on**: `/pr` registering the merge watcher (same config as above).

---

### `/qa` — Automated Staging/Prod QA After Deploy

**Pattern**: Monitor watches deploy completion → fires `/qa staging` or `/qa prod` automatically.

**Config**: `.claude/monitors/staging-qa.json`
```json
{
  "name": "staging-qa-watcher",
  "trigger": "webhook",
  "endpoint": "/webhooks/deploy-status",
  "filter": "$.environment == 'staging' AND $.status == 'SUCCESS'",
  "skill": "qa",
  "args": "staging"
}
```

---

## Hook with Monitor Alternative

### `post-deploy-health.sh`

Currently uses `sleep $DEPLOY_WAIT` then polls health endpoints. This is the fallback
for environments without webhook support.

**Monitor alternative**: Configure `.claude/monitors/deploy-health.json` (see `/sre` above).
When configured, the Monitor fires on the deploy completion event — no fixed sleep needed,
and the agent wakes only when the deploy actually finishes.

---

## Monitor Config Directory

### Two-path model

| Path | Purpose |
|------|---------|
| `monitors/` (repo root) | Starter templates — tracked in git, distributed with toolkit |
| `.claude/monitors/` | Runtime location — read by Claude Code Monitor, gitignored |

To activate a monitor, copy it from `monitors/` to `.claude/monitors/`:
```bash
# From the toolkit repo root
cp monitors/github-ci.json .claude/monitors/github-ci.json
# Then configure the webhook URL on your platform (see each config for setup instructions)
```

### Config schema

All Monitor configurations follow this schema:

```json
{
  "name": "string — unique watcher name",
  "description": "string — what this watcher does",
  "trigger": "webhook | cron",
  "endpoint": "string — webhook path (for webhook triggers)",
  "schedule": "string — cron expression (for cron triggers)",
  "filter": "string — JSONPath filter expression on event payload",
  "skill": "string — skill name to invoke on match",
  "args": "string — skill arguments ({{$.field}} interpolates event fields)",
  "fire_once": false
}
```

### `fire_once` semantics

- `false` (default): watcher stays registered after firing, matches every qualifying event
- `true`: watcher self-destructs after firing once (used for PR merge watchers)

---

### `/fix` — Error-Triggered Auto-Fix Loop

**Pattern**: Monitor watches error monitoring tools (Sentry/Datadog/Rollbar) → new error crosses
threshold → wakes `/fix` with full error context → root cause swarm → formal fix pipeline.

**Config**: `.claude/monitors/runtime-errors.json`
```json
{
  "name": "runtime-error-watcher",
  "trigger": "webhook",
  "endpoint": "/webhooks/errors",
  "filter": "$.level == 'error' AND $.occurrences >= 5 AND $.status == 'unresolved'",
  "skill": "fix",
  "args": "{{$.culprit}} — {{$.title}} --severity {{$.severity}}",
  "cooldown_minutes": 60,
  "dedupe_key": "{{$.fingerprint}}"
}
```

**Throttle guard**: `cooldown_minutes` and `dedupe_key` prevent error storms from
spawning duplicate `/fix` agents for the same fingerprinted error.

---

## Sample Configs Included

| File | Purpose |
|------|---------|
| `.claude/monitors/github-ci.json` | CI failure → /ci-fix auto-remediation |
| `.claude/monitors/deploy-health.json` | Deploy failure → /sre debug |
| `.claude/monitors/staging-qa.json` | Staging deploy success → /qa staging |
| `.claude/monitors/runtime-errors.json` | Runtime errors → /fix pipeline |

These are starter templates — adjust `filter` to match your platform's actual webhook payload.

---

## Comparison with tweet-to-toolkit Pipeline

The `/monitor-tweet` pipeline was the first Monitor integration. The pattern generalizes:

| Pipeline | Monitor trigger | Filter | Skill invoked |
|----------|----------------|--------|--------------|
| `monitor-tweet` | Cowork Dispatch webhook | `$.tags includes 'claude-agents'` | `monitor-tweet` |
| `github-ci` | GitHub webhook | `workflow_run.conclusion == 'failure'` | `ci-fix` |
| `deploy-health` | Platform webhook | `status == 'FAILED'` | `sre` |
| `staging-qa` | Platform webhook | `environment == 'staging' AND status == 'SUCCESS'` | `qa` |
| `pr-merge` | GitHub webhook | `pull_request.merged == true` | `pr post-merge` |
| `runtime-errors` | Sentry/Datadog webhook | `level == 'error' AND occurrences >= 5` | `fix` |

All follow the same event-driven pattern — no polling, no sleeping, zero cost while idle.
