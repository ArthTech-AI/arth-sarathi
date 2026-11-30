# Architecture: Monitor-Tweet Pipeline

## Overview

The monitor-tweet pipeline is an event-driven system that converts relevant tweets
into toolkit or backend changes with minimal human intervention. It uses Claude Code's
**Monitor** tool to avoid polling, three specialized subagents to handle distinct
pipeline stages, and the existing `/pr` skill to open the final pull request.

## Triggering from Cowork Dispatch (Discord)

The simplest way to trigger the pipeline is from Discord `#claude-ops`. The existing
Discord ChatOps bot (`~/discord-mcp/`) executes Claude Code commands from authorized
team members:

```
# In #claude-ops, any team member types:
process tweet "I wish Claude Code had auto-triage for GitHub issues by label"

# Bot executes:
claude -p "/monitor-tweet 'I wish Claude Code had...'"

# Pipeline result is posted back to #claude-ops:
Tweet Triage: HIGH relevance → toolkit
Proposed: Add github-issue-triage skill
Approve? Reply yes/no
```

**Approval flow from phone:**
1. See tweet on Twitter/X
2. Open Discord → `#claude-ops`
3. `process tweet <tweet text>`
4. Verdict appears in channel (takes ~10s)
5. If high relevance: reply `yes` to proceed — builder runs (~2-3 min), PR link posted

**For medium-relevance / auto-approve:**
```
process tweet --auto-approve "some tweet text"
```

**Dry-run (triage only, no build):**
```
triage tweet "some tweet text"
```

**Who can trigger:** Any Discord user ID in `DISCORD_AUTHORIZED_USER_IDS` in
`~/discord-mcp/.env`. Add teammates there to give them pipeline access.

---

## Why Monitor (Not Polling)

Claude Code's Monitor tool registers background scripts that **fire on external events**
rather than running on a schedule. For a social feed this matters:

| Approach | Latency | Cost | Complexity |
|----------|---------|------|------------|
| Cron (every 5m) | 0–5 min | Always-on API calls | State management for dedup |
| Webhook + Monitor | <1s | Zero when idle | Stateless — each event is independent |

The Monitor watches a Cowork Dispatch webhook endpoint. When a tweet matching the
configured filter arrives, the pipeline wakes up exactly once.

## Pipeline Stages

```
[Twitter/X]
     │  (keyword filter: "Claude Code", "claude-agents", "toolkit")
     ▼
[Cowork Dispatch]
     │  POST /webhook/tweet  { text, author, url, timestamp }
     ▼
[Monitor — wakes pipeline]
     │
     ├─► [tweet-triage agent]
     │       • Reads tweet
     │       • Searches toolkit + arth repos for existing coverage
     │       • Produces JSON verdict: {summary, relevance, target, rationale, risks, proposed_change}
     │       • relevance=none → STOP (pipeline exits cleanly)
     │
     ├─► [Human approval gate]  ← only for relevance=high; medium may be auto-approved by policy
     │
     ├─► [builder agent]
     │       • Reads verdict + approval
     │       • Explores codebase for patterns
     │       • Writes design doc → docs/architecture/<slug>.md
     │       • Implements change (agents/, skills/, hooks/, or arth package)
     │       • Writes tests (3+ cases)
     │       • Self-reviews diff
     │       • Produces handoff summary
     │
     ├─► [reviewer agent]
     │       • Reads every changed file
     │       • Runs QA checklist (correctness, scope, security, tests)
     │       • Runs test suite
     │       • Checks registration in portable.manifest + install.sh
     │       • Returns: APPROVED | APPROVED WITH NOTES | BLOCKED
     │
     └─► [/pr skill]  (only if reviewer says APPROVED or APPROVED WITH NOTES)
             • Creates branch, commits, opens GitHub PR
             • Notifies via Discord
```

## Agent Responsibilities

### tweet-triage
- **Input**: raw tweet text or Cowork Dispatch JSON
- **Output**: structured JSON verdict
- **Key decision**: `target` field — toolkit vs arth-backend vs both
- **Routing rule**: if both, toolkit first (reusable > domain-specific)
- **Stop condition**: `relevance: none` — downstream agents never run

### builder
- **Input**: approved triage verdict
- **Output**: files on disk + handoff summary
- **Phases**: Explore → Design doc → Implement → Tests → Self-review
- **Constraints**: minimum file footprint, match existing patterns, no new deps without justification

### reviewer
- **Input**: builder's handoff summary + files on disk
- **Output**: APPROVED / APPROVED WITH NOTES / BLOCKED
- **Hard blocks**: failing tests, security issues, registration gaps, scope violations
- **Soft notes**: style improvements, non-blocking suggestions

## Target Routing

```
Tweet describes reusable capability?
  YES → target: toolkit
        Files: agents/, skills/, hooks/, templates/
        Registration: portable.manifest + install.sh required

Tweet describes ArthAI product feature?
  YES → target: arth-backend
        Files: ~/ArthAI/arth/packages/<relevant-package>/

Both YES → target: both → toolkit first, arth follow-up issue filed
```

## Failure Modes and Mitigations

| Failure | Mitigation |
|---------|-----------|
| Triage returns noise as high-relevance | Human approval gate for all high-relevance verdicts |
| Builder scope-creeps | Reviewer's scope compliance checklist hard-blocks |
| Tests fail silently | Reviewer runs tests and blocks PR on failure |
| Agent not registered in install.sh | Reviewer checks portable.manifest + install.sh |
| Duplicate of existing capability | Triage step searches toolkit before producing verdict |
| Webhook spam | Monitor fires per-event; triage returns none quickly with no downstream cost |

## Setup (Internal — Arth Employees Only)

This pipeline is **not distributed to customers**. Files live in `internal/monitor-tweet/`
and are only used by the Arth team when building the toolkit.

To use it, copy the agents and skill into your local `.claude/` directory:

```bash
# From the claude-agents repo root
cp internal/monitor-tweet/agents/*.md .claude/agents/
cp -r internal/monitor-tweet/monitor-tweet .claude/skills/monitor-tweet
```

Then trigger manually or via Discord (see Dispatch trigger section above):

```
/monitor-tweet "I wish Claude Code had auto-triage for GitHub issues"
/monitor-tweet "that tweet text" --dry-run     # triage only, no build
/monitor-tweet "that tweet text" --auto-approve # skip human gate
```

## Toolkit Integration

The pipeline fits into the standard workflow at the idea intake stage:

```
External idea source (tweet, Slack, GitHub issue)
     ↓
/monitor-tweet  ← new intake point (parallel to /planning)
     ↓
builder creates design doc + implementation
     ↓
reviewer gates
     ↓
/pr → CI → merge
     ↓
/qa (post-merge regression)
```

Unlike `/planning` (which starts from your own spec), `/monitor-tweet` starts from
an external signal and performs relevance filtering before any implementation work begins.

## Files

| File | Role |
|------|------|
| `internal/monitor-tweet/agents/tweet-triage.md` | Stage 1: triage subagent |
| `internal/monitor-tweet/agents/builder.md` | Stage 2: builder subagent |
| `internal/monitor-tweet/agents/reviewer.md` | Stage 3: reviewer subagent |
| `internal/monitor-tweet/monitor-tweet/SKILL.md` | Orchestrating skill (`/monitor-tweet`) |
| `docs/proposals/monitor-tweet-pipeline.md` | Original proposal |
| `docs/architecture/monitor-tweet-pipeline.md` | This document |

## Future Extensions

- **Auto-approval policy**: low-risk changes (doc-only, new agent with no hook changes)
  could skip the human gate
- **Discord integration**: triage verdict posted to `#toolkit-ideas` for async team review
- **Feedback loop**: reviewer BLOCKED verdicts logged to `.claude/knowledge/` to improve
  builder patterns over time
- **Multi-source**: same pipeline can ingest GitHub issues, Slack threads, or Notion pages
  by swapping the Monitor trigger
