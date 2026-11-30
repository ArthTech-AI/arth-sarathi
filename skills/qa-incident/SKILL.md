---
name: qa-incident
description: "Manually create a QA incident from a known issue. Usage: /qa-incident <description>"
user-invocable: true
arguments: "<description>"
priority: 55
trigger: "qa incident|log incident|create incident|record incident|known issue"
---

# Create QA Incident

Manually log a production incident or known issue to the QA knowledge base, so the next `/qa` run generates a regression test for it.

## Process

1. **Parse the description** from the argument.

2. **Ask clarifying questions** (use AskUserQuestion):
   - Severity: high / medium / low
   - Affected files (if known)
   - Root cause (if known)

3. **Create incident file** at `.claude/qa-knowledge/incidents/{date}-{slug}.md`:

```markdown
---
date: {today YYYY-MM-DD}
severity: {from user}
status: uncovered
affected_files:
  - {from user, or "unknown"}
---
# {Title from description}

## Root Cause
{From user, or "To be investigated"}

## How QA Missed It
{Infer from context, or "Unknown -- needs investigation"}

## Regression Test Recommendation
{Suggest based on description and affected files}
```

4. **Confirm to user**: "Incident logged. Next `/qa` run will generate a regression test targeting this issue."

## Auto-Logging from Escalation (Circuit Breaker Resolution)

When an agent resolves a stuck situation (circuit breaker was tripped, then the issue was fixed),
the resolution should be logged automatically. This enables future agents to find the fix
without repeating the same debugging journey.

**Trigger:** Any workflow that resolves an error after the escalation guard tripped (3+ consecutive failures).

**Auto-log format** — create `.claude/qa-knowledge/incidents/{date}-escalation-{slug}.md`:

```markdown
---
date: {today YYYY-MM-DD}
severity: medium
status: covered
type: escalation-resolution
error_signature: {from .claude/.escalation-state.json}
affected_files:
  - {files that were modified to fix the issue}
---
# Escalation: {brief description of what was stuck}

## Error
{exact error message that triggered the circuit breaker}

## What Was Tried (failed)
1. {attempt 1 from escalation state} → {result}
2. {attempt 2} → {result}
3. {attempt 3} → {result}

## Root Cause
{what was actually wrong}

## Fix Applied
{what change resolved the issue}

## How to Prevent
{if applicable — what convention or check would catch this earlier}

## Search Keywords
{error message fragments, file names, command patterns — for future KB searches}
```

**Also update** `.claude/qa-knowledge/bug-patterns.md` if this represents a new pattern:
```
## {Pattern name}
- **Signature:** {error message or command pattern}
- **Root cause:** {common reason}
- **Fix:** {standard resolution}
- **First seen:** {date}
```

This closes the learning loop: stuck → escalate → fix → log → future agents find it instantly.

## If No Description Provided

Ask: "Describe the issue you want to log (e.g., 'admin page crashes when user has no sessions')"

## If Knowledge Base Doesn't Exist

Create the directory structure first:
```bash
mkdir -p .claude/qa-knowledge/incidents
```

## Cost

Negligible — inline tools only (file I/O, markdown templating, AskUserQuestion). No agent spawns.
