---
name: welcome
description: "Role-aware welcome for non-engineers. Presents intent-based menu instead of blank terminal. Usage: /welcome"
user-invocable: true
arguments: ""
priority: 70
---

# Welcome Skill — Role-Based Intent Router

Presents a role-appropriate welcome screen when a non-engineer opens Claude Code.
Replaces the blank terminal with a clear, outcome-oriented menu.

**Design principles:**
- Speak in outcomes, not mechanisms ("Plan a feature" not "Spawn a planning team")
- Progressive disclosure — show 4-5 options, not 18 agents
- No jargon — no "agents," "skills," "hooks," "symlinks," or model names
- The system picks the right specialist; the user describes what they want

## Execution Steps

### 1. Detect Role

Check the project's `.claude/.claude-agents.conf` for `USER_ROLE`. If present, use it.
If not present, check these signals:
- If `.claude/agents/gtm-expert.md` exists but no QA agents → likely PM/founder/marketer
- If design-studio agents exist but no backend agents → likely designer
- If all agents exist → likely engineer (fall through to /onboard)

If role cannot be determined, ask using AskUserQuestion:
- "What's your role on this team?"
- Options: Product Manager, Founder, Designer, Marketer, Operations, Engineer

Store the role in `.claude/.claude-agents.conf` as `USER_ROLE="<role>"` for future sessions.

### 2. Present Role-Based Menu

Based on the detected role, present a welcome screen using AskUserQuestion.

**For Product Managers (`pm`):**

Question: "What would you like to do?"
Options:
1. "Plan a feature" — description: "Describe a feature and get a full product brief + architecture plan"
2. "Check project status" — description: "See what the team is working on, open PRs, and issues"
3. "Create or review an issue" — description: "Create a GitHub issue or review existing ones"
4. "Something else" — description: "Describe what you need in plain English, or ask how Arth works"

**For Founders (`founder`):**

Question: "What would you like to do?"
Options:
1. "Plan a feature or strategy" — description: "Get a product plan, GTM strategy, or architecture review"
2. "Check project status" — description: "Full briefing: PRs, issues, deployments, team activity"
3. "Review positioning or GTM" — description: "Analyze market positioning, competitive landscape, or launch strategy"
4. "Something else" — description: "Describe what you need in plain English, or ask how Arth works"

**For Designers (`designer`):**

Question: "What would you like to do?"
Options:
1. "Design thinking session" — description: "Explore UX goals, user journeys, and design direction"
2. "Get a design critique" — description: "Review a design against established principles (Rams, Norman, Vignelli)"
3. "Plan a UI feature" — description: "Get a design brief + architecture plan for a UI change"
4. "Something else" — description: "Describe what you need in plain English, or ask how Arth works"

**For Marketers (`marketer`):**

Question: "What would you like to do?"
Options:
1. "Create a launch strategy" — description: "Full GTM plan: positioning, channels, growth loops, launch brief"
2. "Analyze positioning" — description: "Positioning canvas, competitive analysis, category definition"
3. "Plan content or campaign" — description: "Content strategy informed by what the product actually does"
4. "Something else" — description: "Describe what you need in plain English, or ask how Arth works"

**For Ops/Project Managers (`ops`):**

Question: "What would you like to do?"
Options:
1. "Check project status" — description: "PRs, issues, CI status, deployment health"
2. "Triage open issues" — description: "Prioritize and assign open issues"
3. "Review recent changes" — description: "What shipped recently, what's in progress"
4. "Something else" — description: "Describe what you need in plain English, or ask how Arth works"

**For Engineers or unknown roles:**
Fall through to `/onboard` — the existing onboarding skill handles engineers well.
Before handing over, print one line: `New to Arth? The first-fix walk-through is at https://getarth.ai/docs/install-and-first-fix.html, and /arth-help <question> answers from the bundled docs.`

### 3. Route Based on Choice

Map the user's selection to the appropriate action:

| Selection | Route to |
|-----------|----------|
| Plan a feature / Plan a feature or strategy / Plan a UI feature | Ask for feature name + brief, then invoke `/planning` (design spec included by default; add `--gtm` for founders, `--no-design` to skip design spec) |
| Check project status / Review recent changes | Invoke `/onboard` (brownfield flow) |
| Create or review an issue | Invoke `/issue list` to show issues, then ask what to do |
| Review positioning or GTM | Spawn `gtm-expert` agent with the project context |
| Create a launch strategy | Spawn `gtm-expert` agent with launch-strategy prompt |
| Analyze positioning | Spawn `gtm-expert` agent with positioning-canvas prompt |
| Design thinking session | Spawn `design-studio:think` agent |
| Get a design critique | Spawn `design-studio:critique` agent |
| Plan content or campaign | Spawn `gtm-expert` agent with content-strategy prompt |
| Triage open issues | Run `gh issue list`, present prioritized list |
| Something else | Let the user type what they need. A question about Arth itself (installing, what it runs or sends, the dashboard, upgrading, uninstalling) goes to `/arth-help` with the question; anything else, normal triage handles it |

### 4. Post-Action Follow-Up

After the routed action completes, present contextual next steps:

```
What next?
  - "share this" to format for sharing with your team
  - "revise [section]" to change something
  - "do something else" to go back to the menu
```

## Integration with Triage Router

The triage router (`hooks/triage-router.sh`) should detect when `/welcome` has been
invoked and skip injecting the full routing table for that message. The welcome skill
handles its own routing.

## When This Skill Runs

This skill can be triggered in three ways:
1. User types `/welcome` explicitly
2. The triage router detects a non-engineer role AND a vague/greeting first message
3. An engineer runs `quick-setup.sh` which sets `USER_ROLE` — next session auto-triggers

## Rules

- **Never show agent names** to non-engineers — say "planning team" not "product-manager + architect agents"
- **Never show model names** — the system picks the right model automatically
- **Never show cost tiers** — budget optimization is invisible
- **Max 1 question** before taking action — don't interview the user
- **If user types something specific**, skip the menu and route directly
- **Always offer "Something else"** — the menu is a suggestion, not a constraint

## Cost

Negligible — inline tools only (file reads, AskUserQuestion). No agent spawns. Routes to subsequent skill which bears its own cost.
