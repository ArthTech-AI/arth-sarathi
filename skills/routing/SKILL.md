---
name: routing
description: "Re-show the triage routing table and SPEED scoring rubric on demand — decide toolkit vs built-in for the task at hand. Usage: /routing <task description>"
user-invocable: true
arguments: "<task description>"
priority: 50
---

# Routing

Re-display the triage routing guidance. The triage-router hook injects the full
routing table once per session and compact reminders afterward; `/routing` brings
the full rubric back on demand — and, if the user describes a task, scores it.

## Usage

```
/routing                          # show the SPEED rubric + routing rules
/routing fix the auth bug         # score a specific task and recommend a route
```

## What it does

1. Print the **SPEED scoring** rubric (below) verbatim.
2. List the installed skills/agents by running `/skills` (the live catalog) so the
   routing targets shown are the ones actually installed in this project.
3. If the user passed a task description, score it 0–5 on SPEED, state the score
   breakdown, and recommend a concrete route (skill, agent, or built-in tool).

## SPEED scoring rubric

Score the task on five axes, 1 point each:

| Axis | Question | +1 when |
|------|----------|---------|
| **S** — Scope | How many files/steps? | 3+ files or steps |
| **P** — Project | Needs CLAUDE.md / project context? | Yes |
| **E** — Expertise | Domain-specific (QA/SRE/design/architecture)? | Yes |
| **E** — Effort | Multi-turn workflow (PR/deploy/planning)? | Yes |
| **D** — Dollars | Would a cheaper model (Haiku/Sonnet) suffice? | Yes |

**Decision:**
- **0–1** → Claude Code built-in tools (Read / Grep / Glob / Edit / Bash).
- **2+** → a toolkit skill (multi-step workflow) or agent (domain expertise + project context).
- **3+ and multi-layer** → `/planning` → `/implement` (team orchestration).
- **3+ and risky/sensitive** → architect (Opus) brief → executor agent (Sonnet).

## How it works

Run `/skills` to enumerate installed routing targets (drift-free, from the
manifest), then apply the rubric above. Do not invent skills that are not in that
catalog. If the user gave a task, end with a one-line recommendation:
`→ route: <skill/agent/tool> (SPEED=<n>)`.

## Related

- `/skills` — the full installed catalog this rubric routes to
- `/onboard` — project briefing and prioritized next steps
- The triage-router hook (`hooks/triage-router.sh`) is what injects this table
  automatically; `/routing` is the manual re-show.
