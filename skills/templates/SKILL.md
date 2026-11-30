---
name: templates
description: "Generate structured deliverables from templates. Usage: /templates <type> <topic>"
user-invocable: true
arguments: "<type> <topic>"
priority: 50
---

Provides structured templates for common non-engineering deliverables. Each template
produces a professional, outcome-focused document by bringing in the right specialist.

## Argument Parsing

| Input | Action |
|---|---|
| `/templates` | Show selection menu |
| `/templates product-brief` | Ask for topic, then generate product brief |
| `/templates product-brief notifications` | Generate product brief for "notifications" |
| `/templates launch-plan` | Ask for topic, then generate launch plan |
| `/templates launch-plan dark-mode` | Generate launch plan for "dark-mode" |
| `/templates status-report` | Generate status report immediately (reads project data automatically) |
| `/templates design-critique` | Ask what to critique, then generate critique |
| `/templates design-critique login-page` | Generate design critique for "login-page" |
| `/templates meeting-briefing` | Ask for meeting topic, then generate pre-meeting briefing |
| `/templates meeting-briefing sprint-planning` | Generate briefing for "sprint-planning" meeting |
| `/templates blog-post` | Ask for topic, then generate blog post |
| `/templates blog-post launch-announcement` | Generate blog post about "launch-announcement" |
| `/templates user-persona` | Ask for research data source, then generate persona |
| `/templates user-persona pm-users` | Generate persona for "pm-users" from available data |

## Selection Menu

If no type is provided, present this menu using AskUserQuestion:

```
What would you like to create?
  1. Product brief — Define a feature or product for your team
  2. Launch plan — Plan how to bring something to market
  3. Status report — Summarize project progress for stakeholders
  4. Design critique — Evaluate a design against proven principles
  5. Meeting briefing — Prepare for an upcoming meeting with project context
  6. Blog post — Write a blog post grounded in your product's real capabilities
  7. User persona — Generate behavior-based personas from research data

Just type a number or the template name.
```

## Template Definitions

### 1. Product Brief

**Purpose:** Define a feature or product so the team understands what to build and why.

**Execution:** Spawn the `product-manager` agent with this prompt:

> Write a product brief for: {topic}
>
> Read the project's CLAUDE.md for context. Structure the brief with these sections:
> - **Problem statement** — What pain point does this solve? Who feels it?
> - **Target user** — Who specifically benefits? Be concrete.
> - **Desired outcome** — What does success look like from the user's perspective?
> - **Success metrics** — How will we measure if this worked? (2-3 metrics)
> - **Scope** — What is included and what is explicitly excluded?
> - **Open questions** — What do we still need to figure out?
>
> Write in plain language. No jargon. Focus on outcomes, not implementation details.
> Keep it under 500 words.

### 2. Launch Plan

**Purpose:** Plan how to bring a feature or product to market.

**Execution:** Spawn the `gtm-expert` agent with this prompt:

> Write a launch plan for: {topic}
>
> Read the project's CLAUDE.md for context. Structure the plan with these sections:
> - **What is launching** — One-paragraph summary
> - **Who it is for** — Target audience with specifics
> - **Positioning** — One sentence: "For [who] who [need], [product] is [category] that [benefit]"
> - **Channels** — Where and how to reach the audience (3-5 channels, prioritized)
> - **Timeline** — Week-by-week plan for the first 4 weeks
> - **Success metrics** — How we know the launch worked (2-3 metrics)
> - **Risks** — What could go wrong and how to mitigate (2-3 risks)
>
> Write in plain language. Be specific and actionable, not generic.
> Keep it under 600 words.

### 3. Status Report

**Purpose:** Summarize project progress for stakeholders who don't read code.

**Execution:** Spawn the `stakeholder-reporter` agent with this prompt:

> Generate a project status report.
>
> Read git history, open PRs, merged PRs, and open issues to produce
> a plain-English summary of project health. Follow your report format exactly.
> If a topic or scope was specified, focus on: {topic}

This template requires no input from the user — the agent reads project data automatically.

### 4. Design Critique

**Purpose:** Evaluate a design against proven principles and provide actionable feedback.

**Execution:** Ask the user what to critique if not provided (URL, screenshot path, or description).
Then spawn the `design-studio-critique` agent with this prompt:

> Critique this design: {topic/input}
>
> Structure your critique with these sections:
> - **Design intent** — What is this design trying to accomplish?
> - **First impressions** — What works well at first glance?
> - **Principles evaluation** — Evaluate against Dieter Rams' 10 principles for good design
> - **Accessibility notes** — Any concerns for users with different abilities?
> - **Recommendations** — Specific, actionable improvements (prioritized, top 3-5)
>
> Write for a non-technical audience. Explain design concepts in plain language.
> Be constructive — lead with what works before suggesting changes.

### 5. Meeting Briefing

**Purpose:** Prepare for an upcoming meeting with relevant project context and suggested talking points.

**Execution:** Spawn the `meeting-prep` agent with this prompt:

> Generate a pre-meeting briefing for: {topic}
>
> Read git history, open PRs, merged PRs, and open issues to gather relevant project context.
> Classify the meeting type (daily check-in, weekly tactical, monthly strategic, 1:1, or decision meeting).
> Structure the briefing with: What You Need to Know, What Shipped Recently, What's In Progress,
> Open Questions for This Meeting, and Suggested Talking Points.
> Keep it under 500 words. Write in plain language — no engineering jargon.

### 6. Blog Post

**Purpose:** Create a compelling blog post grounded in the product's real capabilities and codebase context.

**Execution:** Spawn the `content-strategist` agent with this prompt:

> Write a blog post about: {topic}
>
> Read the project's CLAUDE.md, README.md, and recent git history for context.
> Ground all claims in real product capabilities — read the actual code if needed.
> Structure with these sections:
> - **Headline** — Specific promise, not generic ("How We Cut Deploy Times by 37%" not "Improving Deployments")
> - **Hook** — Opening that earns the reader's next 30 seconds
> - **Body** — 3-5 key points with specific examples and data
> - **Takeaway** — What the reader should do with this information
> - **CTA** — One clear next step
>
> Write for a non-technical audience unless the topic is explicitly technical.
> Aim for 800-1200 words. Use the PAS or AIDA framework as appropriate.

### 7. User Persona

**Purpose:** Generate behavior-based personas from research data (interview notes, support tickets, survey responses, or product analytics).

**Execution:** Ask the user for research data source if not provided (file path, paste notes, or description of users).
Then spawn the `user-researcher` agent with this prompt:

> Generate behavior-based user personas from: {topic/input}
>
> If research data is provided, synthesize it into personas. If a user segment is described,
> use available project context (issues, PRs, README) to infer behavioral patterns.
> Structure each persona with:
> - **Persona name** — Descriptive verb phrase (e.g., "The Rapid Prototyper"), not a demographic label
> - **Behavior pattern** — What they do, how often, what tools they use
> - **Motivation** — Functional, emotional, and social jobs (JTBD)
> - **Current pain** — Top frustration, workaround, cost
> - **Trigger** — What prompts them to act
> - **Success looks like** — Desired outcome in their words
>
> Generate 3-5 personas max. Every claim must be grounded in observed behavior, not assumptions.

## Post-Template Flow

After every template output, always present these next steps:

```
What next?
  - "share this" to format for your team
  - "revise [section]" to change something
  - "try another template" to create a different deliverable
```

## Rules

- Never show agent names, model names, or cost tiers to the user
- Say "bringing in a specialist" if you need to explain what is happening, not "spawning the product-manager agent"
- All output must be jargon-free — translate engineering terms to plain language
- If the user provides a topic inline, skip the question and go straight to generation
- Always offer "share this" as a next step (enables the /share skill viral loop)
- If an agent is unavailable, explain what happened in plain English and suggest an alternative

## Cost

~5-12 units per invocation (template-dependent).

**Spawn ladder:** 0-1 Haiku (optional, for synthesis when user context sparse).
**Inline:** Deterministic markdown generation from template + user inputs.
**KB reads:** CLAUDE.md (product context), optional project-profile.md.

Tier weights: Haiku=1, Sonnet=7, Opus=50.
