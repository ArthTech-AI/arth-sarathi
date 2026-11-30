# Superpowers Plugin vs claude-agents Toolkit — Comparison

The `superpowers@claude-plugins-official` plugin is an official Claude Code plugin that provides
development workflow skills. Our toolkit covers all the same ground with more depth.

**Recommendation: Disable superpowers when using claude-agents.** They conflict on SessionStart —
superpowers hijacks the session with `EXTREMELY_IMPORTANT` context that overrides our triage router
and `/onboard` routing.

## Feature Comparison

| Superpowers Skill | claude-agents Equivalent | Advantage |
|---|---|---|
| brainstorming | `/planning` (spawns PM + architect team) | Toolkit — team debate, not solo brainstorm |
| systematic-debugging | `/fix` Step 1 (program slicing + root cause) | Toolkit — adds scope lock, behavior contract, mutation testing, differential testing |
| test-driven-development | `/fix` Step 4 (regression test required) + `/qa` | Toolkit — differential testing, behavior contract verification |
| requesting-code-review | `/review-pr` | Toolkit — bug vs feature review, scope compliance, knowledge base lookup |
| receiving-code-review | `code-reviewer` agent | Comparable |
| executing-plans | `/implement` (spawns backend + frontend + qa team) | Toolkit — multi-agent parallel execution with file ownership |
| writing-plans | `/planning` | Toolkit — team-based planning with PM, architect, design, GTM agents |
| dispatching-parallel-agents | `/implement` + agent teams | Toolkit — orchestrated teams with coordination |
| subagent-driven-development | `/implement` | Same concept |
| finishing-a-development-branch | `/pr` (QA → commit → push → PR → merge → cleanup) | Toolkit — full pipeline with QA gates |
| using-git-worktrees | Desktop app handles natively | N/A |
| verification-before-completion | `/qa` + post-test-summary hook | Toolkit — automated verification on every test run |
| writing-skills | No direct equivalent | Superpowers — meta-skill for creating new skills |

## Why They Conflict

Superpowers has a SessionStart hook (`session-start.sh`) that injects the entire `using-superpowers`
skill content wrapped in `<EXTREMELY_IMPORTANT>` tags as structured JSON. This:

1. Tells Claude to check superpowers skills **before any response** — conflicts with our triage router SPEED scoring
2. Hijacks greeting routing — "hey" triggers superpowers skill matching instead of our `/onboard`
3. Adds ~1500 tokens of aggressive instructions to every session start

Our triage router fires on UserPromptSubmit and routes based on message content + SPEED scoring.
Both systems try to control Claude's first action — they can't coexist cleanly.

## How to Disable

Remove or set to false in `.claude/settings.json`:
```json
{
  "enabledPlugins": {
    "superpowers@claude-plugins-official": false
  }
}
```

## What You Lose

Only one skill has no toolkit equivalent: `writing-skills` (meta-skill for creating new skills).
This is a minor loss — creating skills is just writing a SKILL.md file with frontmatter.
