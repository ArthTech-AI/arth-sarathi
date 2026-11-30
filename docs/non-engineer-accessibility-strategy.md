# Making Claude Agents Accessible to Non-Engineers

## Unified Strategy Document

**Date:** March 19, 2026
**Contributors:** Product Manager Agent, Design Studio Agent, GTM Expert Agent
**Status:** Strategy Recommendation

---

## Executive Summary

Claude Agents has 20 specialized AI agents that are genuinely valuable to non-engineers -- the PM agent thinks like Marty Cagan, the GTM agent channels Nikita Bier, and the design studio applies Dieter Rams' principles. The problem is **entirely one of access and packaging**. The core product is a diamond wrapped in a shell script.

Three agents independently converged on the same diagnosis: **the value exists, but the delivery mechanism (CLI + git + symlinks) creates a categorical barrier for non-engineers.** The solution is not to dumb down the product but to build progressive layers of accessibility on top of the existing architecture.

**DHM Verdict:** Delight=4/4, Hard-to-Copy=4/5, Margin-Enhancing=4/4. **Strong pursue.**

---

## Part 1: The Problem (Product + Design Analysis)

### Who Are the Non-Engineer Users?

| Persona | Jobs-to-be-Done | Relevant Agents |
|---------|-----------------|-----------------|
| **Product Manager** | Write PRDs, plan features, evaluate technical tradeoffs | product-manager, architect (read-only), gtm-expert |
| **Startup Founder** | Understand engineering output, prototype ideas, plan GTM | product-manager, gtm-expert, architect |
| **Designer** | Get design critiques, generate UI specs, review implementations | design-studio (think/critique/create) |
| **Marketer** | Plan launches, write positioning, competitive analysis | gtm-expert, product-manager |
| **Ops/Project Manager** | Track project status, triage issues, coordinate releases | stakeholder-reporter (new), ops |

### The Five Critical Barriers

1. **Terminal required** -- Non-engineers do not use terminals. Full stop.
2. **Git knowledge assumed** -- Installation requires `git clone`, daily use assumes git fluency.
3. **Jargon-heavy** -- "Symlinks," "hooks," "frontmatter," "worktree" are meaningless to non-engineers.
4. **No visual interface** -- All interaction is text-in, text-out with no dashboards or visual feedback.
5. **Installation is engineering work** -- Clone repo, store license key, run shell scripts, set env vars = 0% completion rate for non-engineers.

### Don Norman's 7 Stages -- Every Stage Fails

- **Forming the Goal:** README says "portable toolkit of agents, skills, and hooks" -- non-engineers can't connect their intent ("help me plan features") to this description
- **Forming the Intention:** Next step is `git clone` -- intention blocked by terminal requirement
- **Specifying the Action:** 11 install modes violate Hick's Law catastrophically
- **Executing the Action:** One wrong character in the terminal produces cryptic errors
- **Perceiving the State:** Only feedback is ANSI terminal output
- **Interpreting the State:** Error messages like "Symlinks are broken" assume engineering context
- **Evaluating the Outcome:** No success metrics visible to the user

---

## Part 2: The Solution (Design Strategy)

### Five Design Principles (Rams + Maeda + Krug)

**P1: Speak in outcomes, not mechanisms.**
Say "Plan a feature" not "Spawn a planning team (PM + Architect)."

**P2: Progressive disclosure, ruthlessly applied.**
Level 0: Natural language. Level 1: Slash commands. Level 2: Flags/options. Level 3: File customization.

**P3: Every error is a teaching moment.**
Template: What happened (plain English) + Why + Exactly one next step.

**P4: The system should get smarter, not the user.**
The triage router routes intelligently so the user doesn't have to choose.

**P5: Hide the machinery.**
Cost tiers, model names, agent/skill/hook distinctions, symlink architecture = invisible to non-engineers.

### Information Architecture Overhaul

**Current (organized by implementation type):** Agents / Skills / Hooks
**Proposed (organized by job-to-be-done):** Plan / Build / Review / Ship / Fix / Status

```
Top Level (visible to everyone):
  plan       -- Plan a feature, write a PRD, create a roadmap
  build      -- Implement a planned feature
  ship       -- Test, commit, push, create PR
  fix        -- Fix CI, fix bugs, debug issues
  status     -- Project health, open issues, PR status
  help       -- Contextual help

Second Level (discoverable):
  explore    -- Search the codebase
  design     -- Design briefs, critiques, UI planning
  review     -- Code review, QA review
  issue      -- Create/close/list GitHub issues

Third Level (advanced/engineers):
  /planning, /implement, /pr, /qa, /ci-fix, /sre
  (full flag syntax, agent-level control, customization)
```

### Concrete UX Improvements

#### 1. Role-Based First-Run Experience

When a non-engineer opens Claude Code with the toolkit installed:

```
Welcome to [Project Name]! I'm your AI assistant with specialized
capabilities for this project.

What would you like to do?
  1. Get a project overview
  2. Plan a new feature
  3. Check what the team is working on
  4. See everything I can help with

Just type a number or describe what you need in plain English.
```

#### 2. Conversational-First Interaction

Natural language as the primary interface. The triage router already exists -- extend it:

| Non-engineer types | System routes to |
|---|---|
| "plan the notifications feature" | /planning user-notifications |
| "create an issue for dark mode" | /issue Add dark mode support |
| "what's broken in CI?" | /ci-fix |
| "ship this code" | /pr |

#### 3. Structured Output with Next Steps

Every output ends with contextual guidance:

```
Feature Plan: User Notifications
------------------------------
[... formatted plan content ...]

What next?
  - "build this" to start implementation
  - "revise [section]" to change something
  - "share this" to copy the plan
```

#### 4. Human-Readable Error Messages

**Before:** `Authorization file missing. Re-clone the repo.`
**After:**
```
You need a license key to use Claude Agents.

What happened: No license key is configured on this machine.
How to fix it: Ask your team lead for a license key, then type:
               "set up my license key" and I'll walk you through it.
```

#### 5. Jargon Replacement Layer

| Engineering Term | Non-Engineer Term |
|---|---|
| agent | specialist / assistant |
| spawn | bring in / consult |
| symlink | (never shown) |
| hook | automation (or hidden) |
| CLAUDE.md | Project Context |
| triage router | (invisible -- "Claude picks the right specialist") |
| Haiku/Sonnet/Opus | (invisible -- "budget-conscious" / "balanced" / "maximum quality") |

---

## Part 3: Go-To-Market Strategy

### Market Sizing

- **SAM (roles adjacent to software teams):** ~5-8M people, $1.8-4.8B
- **SOM (18-month realistic):** ~50K-200K users, $18-72M
- **Per-company expansion:** 3-5x seats (from 5 engineers to 15+ across roles)

### Positioning Statement

> For **product managers and technical founders** who need cross-functional leverage without growing headcount, **Claude Agents** is an **AI agent team for product work** that delivers expert-level planning, GTM strategy, design thinking, and QA oversight through specialized agents that collaborate and remember your project. Unlike using ChatGPT or Notion AI, Claude Agents deploys **18 purpose-built specialists** that coordinate like a real team and produce production-grade deliverables, not chat responses.

### Beachhead: Product Managers at Early-Stage Startups

**Why PMs first:**

| Criteria | Score | Rationale |
|----------|-------|-----------|
| Urgency | 9/10 | Solo PMs drowning in PRDs, launch plans, architecture reviews |
| Accessibility | 8/10 | Already in Claude ecosystem, reachable via Lenny's/Twitter |
| Willingness to pay | 8/10 | Accustomed to $30-50/mo SaaS tools |
| Word-of-mouth | 9/10 | PMs are prolific tool-sharers in dense communities |
| Growth potential | 9/10 | PMs are gateway to designers, marketers, founders |

### The Key Strategic Insight

> **The product's existing engineer users are the most powerful distribution channel for non-engineer expansion.**

Every engineer using Claude Agents works alongside PMs, designers, and founders. The growth strategy is not "find non-engineers in the wild" but "activate non-engineer expansion within companies that already have engineer users." This is the Figma playbook -- PMs adopt Claude Agents because engineers produce planning artifacts that PMs want to create themselves.

### Growth Loops

**Loop 1 -- The Deliverable Loop:**
PM generates plan -> Plan includes attribution -> PM shares with team -> Team members try it -> They generate and share their own deliverables

**Loop 2 -- The Internal Champion Loop:**
Engineer at Company X uses toolkit -> PM asks "how did you make that?" -> PM installs -> PM shows GTM plan to marketing -> Seat expansion

**Loop 3 -- The "Show Your Work" Loop:**
Founder creates launch strategy -> Posts output on Twitter -> Comments ask "How?" -> New users sign up -> They create and post outputs

### Viral Mechanics

- Every output document includes attribution: *"Created with Claude Agents -- PM + Architect + GTM team"*
- Post-generation prompt: "This plan looks great. Share it?"
- One-click export to shareable URL
- Interactive web demo: "Type your product idea, watch 3 AI agents collaborate"

### Anti-Patterns to Avoid

1. **"Just Add a GUI"** -- Reduce CLI friction first; GUI is Phase 3, not Phase 1
2. **"Launch to All Non-Engineers"** -- "Non-engineers" is not a segment; pick PMs first
3. **"Feature Parity"** -- PMs use 3-5 agents, not 18; create role-specific views
4. **"Free for Everyone"** -- Freemium with usage limits; charge from day one
5. **"Competing with ChatGPT"** -- Position against "doing it alone," not against ChatGPT
6. **"Premature Paid Marketing"** -- Zero paid marketing until Sean Ellis >= 40%

---

## Part 4: Prioritized Roadmap

### Phase 1: "Make the Existing Product Accessible" (Months 1-2)

*Low cost, high learning. No new infrastructure required.*

| # | Feature | ICE Score | Description |
|---|---------|-----------|-------------|
| 1 | Non-engineer language layer | 8.3 | Rename jargon in docs, outputs, and error messages |
| 2 | Template library | 8.0 | Product brief, launch plan, status report, design critique templates |
| 3 | Stakeholder-reporter agent (Haiku) | 7.7 | Generates non-technical status reports from git/issues/PRs |
| 4 | Intent-based natural language routing | 7.3 | Extend triage router for GUI-style natural language input |
| 5 | Role-based first-run experience | 7.3 | Detect new users, present role-appropriate onboarding menu |

### Phase 2: "Add Non-Engineer Value" (Months 3-4)

*New agents for non-engineer workflows. Validates adoption and retention.*

| # | Feature | ICE Score | Description |
|---|---------|-----------|-------------|
| 6 | Meeting-prep agent (Haiku) | 7.3 | Pre-meeting briefings, post-meeting action items |
| 7 | Conversational multi-turn interaction | 7.0 | Back-and-forth with agents instead of one-shot commands |
| 8 | Content-strategist agent (Sonnet) | 7.0 | Blog posts, social copy, landing pages with codebase context |
| 9 | Visual output rendering | 6.7 | Formatted docs, exportable to PDF/Notion/Docs, diagram rendering |
| 10 | User-researcher agent (Sonnet) | 6.7 | Synthesize feedback, CPSR stack ranking, persona generation |

### Phase 3: "Build the Non-Engineer Surface" (Months 5-6+)

*Only proceed after Phase 1-2 validate demand.*

| # | Feature | ICE Score | Description |
|---|---------|-----------|-------------|
| 11 | Competitive-analyst agent (Sonnet) | 6.3 | Web search + positioning analysis + threat assessment |
| 12 | GUI settings panel | 6.0 | Toggle agents, set cost preferences, configure project context |
| 13 | Guided workflow wizards | 6.0 | Step-by-step processes replacing slash commands |
| 14 | Full dashboard (extend arth) | 6.0 | Visual project overview, agent activity feed, plan viewer |
| 15 | Web-based setup wizard | 5.7 | One-click installation for non-engineers |

### 90-Day GTM Execution Plan

| Week | Action |
|------|--------|
| 1-2 | Build PM-specific onboarding wizard; reduce install to 2 steps |
| 1-2 | Create 3 demo videos (PRD generation, launch planning, architecture review) |
| 3-4 | Seed 50 PMs from personal network and one YC batch |
| 3-4 | Add deliverable attribution + share flow to agent outputs |
| 5-6 | Launch in Lenny's Slack community with case study |
| 5-6 | Run Sean Ellis test with first 50 users; iterate based on results |
| 7-8 | Build internal champion loop (engineer-to-PM referral prompt) |
| 7-8 | Publish 5 "Before/After" PRD comparisons on Twitter/LinkedIn |
| 9-10 | Evaluate growth loops; double down on the one working |
| 11-12 | Product Hunt launch with testimonials and data |
| 12 | Evaluate: 500 WAU? 50 paid? 40% retention? Sean Ellis >= 40%? |

---

## Part 5: Success Metrics and Kill Criteria

### Sean Ellis PMF Test -- "Very Disappointed" Profiles

**PM:** "I write product briefs in half the time because the agent already knows our codebase. Going back to writing briefs in a vacuum would be painful."

**Founder:** "I finally understand what my engineering team is building without interrupting them. I went from feeling disconnected to feeling in control."

**Designer:** "The design critique agent catches things I miss through multiple design philosophy lenses. I would lose my most honest design reviewer."

**Marketer:** "The GTM agent writes positioning that is technically accurate because it reads the actual product code. My launch plans account for what was actually shipped."

### PMF Threshold

- **Target:** >= 40% "very disappointed" among non-engineer users
- **Key differentiator:** "This is not a generic AI. It knows your product because it reads your codebase."
- **Activation metric:** User completes one template task in first session
- **Retention signal:** User returns within 7 days

### Kill Criteria

If after Phase 1-2 (4 months):
- Sean Ellis < 25% after 50 real PM users --> Pause expansion, investigate
- < 20% "very disappointed" --> Double down on narrowest working use case
- Zero organic growth loops working --> Consider GUI must be pulled forward

---

## Part 6: UI Decision Analysis

**Date:** March 20, 2026
**Contributors:** Product Manager Agent, Architect Agent, GTM Expert Agent

Three agents were asked: "Should we build a UI for this workflow?" All three independently converged on the same answer.

### Consensus: Not Yet

| Agent | Verdict | Recommended Approach | When to Build |
|---|---|---|---|
| **PM** | Yes, but Phase 3 (months 5-7) | Web app after validating agent value with 50+ non-engineers via CLI | After Sean Ellis >= 30% |
| **Architect** | Build an MCP server, not a GUI | Expose toolkit via MCP protocol; Claude Desktop becomes the UI (~500-1000 LOC, weeks not months) | Never for custom GUI — Claude Desktop is the UI |
| **GTM Expert** | No UI for now | 3 lightweight changes: one-command setup, role-based intent router, shareable artifact URLs | Month 5-8, only if data demands it |

### Points of Agreement

1. **The CLI barrier is real** — it is the #1 risk to non-engineer adoption
2. **Building a UI before validating agent value is dangerous** — building a delivery truck before confirming anyone wants the package
3. **The beachhead (technical founders/PMs) gets onboarded by engineers** — an engineer champion mediates the first experience
4. **Shareable artifact URLs are the highest-leverage move** — enables viral loops without a UI
5. **Building too early is far more dangerous than building too late** — category confusion and premature scaling vs. moderate competitive pressure

### Key Disagreement: Architecture

- **Architect:** MCP server (2-3 weeks) → Claude Desktop is the UI. Never build a custom web app.
- **PM:** Hosted web app eventually, but agrees Phase 3 at earliest.
- **GTM Expert:** Even an MCP server is premature. Solve with 3 minimal changes, let data decide.

### What We're Building Instead (Phase 1)

The three agents converged on three lightweight changes that solve the CLI barrier without building a UI:

| Change | Description | Build Cost | Impact |
|---|---|---|---|
| **One-command setup** | `curl -sL <url> \| bash` with role detection — engineer runs it on PM's machine once | Days | Eliminates install barrier |
| **Role-based welcome + intent router** | Non-engineers see "What would you like to do? 1. Plan a feature 2. Check status..." instead of a blank terminal | Days | Eliminates "what do I type?" barrier |
| **Shareable artifact URLs** | Every plan/strategy gets a `/share` command that formats for sharing with attribution | 1-2 weeks | Enables viral loops without a UI |

### Decision Gate for Phase 3 (UI)

Proceed to UI only when ALL of:
- Sean Ellis >= 30% among non-engineer users
- At least one organic growth loop shows K > 0.2
- 7-day retention > 30% among non-engineers
- 50+ active non-engineer users

If these thresholds are not met after 4 months of focused outreach, the problem is the agents, not the interface.

### Architecture Decision (When UI is Warranted)

The Architect's MCP server recommendation is the default path:

1. **Phase 1 (now):** Three lightweight changes (no new infrastructure)
2. **Phase 2 (month 2-3):** MCP server with 5 read-only tools exposing toolkit to Claude Desktop
3. **Phase 3 (month 5+):** Web app MVP *only if* Sean Ellis >= 30% AND viral loop K > 0.3

The MCP server is ~500-1000 lines of code, takes 2-3 weeks, and avoids every anti-pattern the GTM strategy warns about. If a full web app is later justified, it builds on top of the MCP server's tool definitions.

---

## Strategic Recommendation

**Start with Phase 1.** It costs very little (markdown changes, one new Haiku agent, improved routing). It tests whether non-engineers find value in the agents themselves, even through the CLI (with an engineer's help during initial use). If they do, Phase 2-3 investments are justified. If not, the problem is deeper than packaging.

The recommended approach follows Shreyas Doshi's LNO classification: this is a **Leverage task**. Getting it right 3-5x the addressable market and transforms positioning from "developer tool" to "AI-powered product team." The key is to learn cheaply before building expensively.

**Phase 1 first. Learn. Then decide.**
