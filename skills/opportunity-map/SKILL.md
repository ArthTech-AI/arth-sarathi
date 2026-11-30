---
name: opportunity-map
description: "Map AI opportunities by ROI and effort, recommend target orgs. Usage: /opportunity-map <client-name>"
user-invocable: true
arguments: "<client-name>"
priority: 50
---

# AI Opportunity Mapping

Analyze a client's discovery data to identify, score, and prioritize AI opportunities. Produces a weighted priority matrix, phased roadmap, and department-level recommendations.

## Prerequisites

This skill requires completed discovery data. Check for files at:
```
clients/<client-name>/discovery/intake.md
clients/<client-name>/discovery/current-state.md
clients/<client-name>/discovery/maturity-assessment.md
```

If any of these files are missing, inform the user:
```
Discovery data not found for <client-name>. Run /client-discovery <client-name> first to complete the intake process.
```
Then stop execution.

## Step 1 — Load Discovery Data

1. Read all files in `clients/<client-name>/discovery/`
2. Read `clients/<client-name>/profile.md`
3. Extract and summarize:
   - Top 3 pain points
   - Business goals for AI
   - Current tech stack and data readiness scores
   - AI maturity composite score and readiness level
   - Team capabilities and gaps
   - Budget range and timeline expectations
   - Industry and competitive landscape findings

## Step 2 — Generate AI Initiatives

Using the Jobs-to-Be-Done (JTBD) framework combined with the client's pain points, generate 8-15 AI initiative candidates. For each initiative, define:

| Field | Description |
|---|---|
| **Name** | Short, descriptive name (e.g., "Intelligent Document Processing") |
| **Description** | 2-3 sentence description of what the AI system does |
| **Department** | Primary department affected (e.g., Operations, Sales, Finance, Customer Success, Engineering, HR, Marketing) |
| **Type** | One of: `Automation` (replacing manual work), `Insight` (analytics/BI enhancement), `Generation` (content/code creation), `Prediction` (forecasting/classification) |
| **Pain Point Addressed** | Which client pain point this directly addresses |
| **JTBD** | The job the client is hiring this AI to do (format: "When [situation], I want to [motivation], so I can [outcome]") |
| **Data Requirements** | What data is needed and whether the client likely has it |
| **Tech Prerequisites** | What infrastructure/tools are needed |

### Initiative Generation Guidelines

- At least 2 initiatives per pain point mentioned by the client
- Mix of types: aim for at least 2 Automation, 2 Insight, 1 Generation, 1 Prediction
- Include at least 2 "quick wins" (low effort, fast time-to-value)
- Include at least 1 "moonshot" (high impact, higher effort)
- Consider the client's maturity level — lower maturity clients need simpler initiatives
- Each initiative must be actionable with current or near-term AI capabilities (no speculative sci-fi)

## Step 3 — Score Initiatives

Score each initiative on 6 weighted factors using the following formula:

### Scoring Factors

| Factor | Weight | Scale | Description |
|---|---|---|---|
| Revenue Impact | 25% | 1-5 | Potential to increase revenue or market share |
| Cost Savings | 20% | 1-5 | Potential to reduce operational costs |
| Feasibility | 20% | 1-5 | Technical feasibility given current stack, data, and team |
| Time to Value | 15% | 1-5 | Speed to first measurable results (5 = <1 month, 1 = >12 months) |
| Strategic Alignment | 10% | 1-5 | Alignment with stated business goals and AI strategy |
| Risk (inverse) | 10% | 1-5 | Low risk of failure or negative outcomes (5 = very low risk, 1 = very high risk) |

### Weighted Score Formula

```
Weighted Score = (Revenue Impact × 0.25) + (Cost Savings × 0.20) + (Feasibility × 0.20)
                + (Time to Value × 0.15) + (Strategic Alignment × 0.10) + (Risk Inverse × 0.10)

Range: 1.00 to 5.00
```

### Score Interpretation

| Score Range | Classification |
|---|---|
| 4.00 - 5.00 | Must-Do — prioritize immediately |
| 3.00 - 3.99 | Should-Do — strong candidates for the roadmap |
| 2.00 - 2.99 | Could-Do — consider if resources allow |
| 1.00 - 1.99 | Defer — revisit in future cycles |

Provide a brief justification (1-2 sentences) for each score.

## Step 4 — Priority Matrix

### 4a. ASCII 2x2 Impact/Effort Matrix

Map each initiative onto a 2x2 matrix. Impact = (Revenue Impact + Cost Savings) / 2. Effort = inverse of (Feasibility + Time to Value) / 2.

```
                        HIGH IMPACT
                            |
         Strategic Bets     |     Quick Wins
         (High effort,      |     (Low effort,
          high impact)       |      high impact)
                            |
    ────────────────────────+────────────────────────
                            |
         Money Pits         |     Fill-Ins
         (High effort,      |     (Low effort,
          low impact)        |      low impact)
                            |
                        LOW IMPACT

    HIGH EFFORT ◄───────────┼───────────► LOW EFFORT
```

Place each initiative by number/abbreviation in the appropriate quadrant.

### 4b. Ranked Priority Table

| Rank | Initiative | Type | Dept | Weighted Score | Quadrant | Wave |
|---|---|---|---|---|---|---|
| 1 | [Name] | [Type] | [Dept] | [X.XX] | Quick Win | 1 |
| 2 | [Name] | [Type] | [Dept] | [X.XX] | Quick Win | 1 |
| ... | ... | ... | ... | ... | ... | ... |

Sort by weighted score descending.

## Step 5 — Three-Wave Roadmap

Assign each initiative to a wave based on its quadrant placement, dependencies, and the client's readiness level.

### Wave 1: Quick Wins (Month 1-2)

**Goal**: Build momentum and demonstrate ROI fast.

Selection criteria:
- Weighted score >= 3.50
- Feasibility score >= 4
- Time to Value score >= 4
- Falls in "Quick Wins" quadrant
- Minimal data preparation needed
- Can use existing infrastructure

For each Wave 1 initiative, provide:
- Specific deliverables and milestones
- Resource requirements (people, tools, data)
- Expected measurable outcome within 60 days
- Success metrics and KPIs

### Wave 2: Foundation Building (Month 3-4)

**Goal**: Establish infrastructure and capabilities for scaled AI.

Selection criteria:
- Weighted score >= 3.00
- May require data pipeline work or new tooling
- Falls in "Quick Wins" or "Strategic Bets" quadrant
- Builds on Wave 1 learnings

For each Wave 2 initiative, provide:
- Dependencies on Wave 1 outcomes
- Infrastructure investments needed
- Team upskilling requirements
- Expected outcomes by end of Month 4

### Wave 3: Strategic Bets (Month 5-6)

**Goal**: Deploy differentiated AI capabilities for competitive advantage.

Selection criteria:
- High revenue impact (>= 4) even if lower feasibility
- Falls in "Strategic Bets" quadrant
- Requires Wave 1-2 infrastructure
- Longer time-to-value but high strategic importance

For each Wave 3 initiative, provide:
- Prerequisites from Waves 1-2
- Investment required (budget estimate range)
- Risk mitigation strategies
- Long-term competitive advantage created

### Roadmap Visualization

```
Month 1         Month 2         Month 3         Month 4         Month 5         Month 6
├───────────────┼───────────────┼───────────────┼───────────────┼───────────────┤
│◄──── Wave 1: Quick Wins ────►│                                               │
│  [Initiative 1]               │                                               │
│  [Initiative 2]               │                                               │
│                               │◄──── Wave 2: Foundation ─────►│               │
│                               │  [Initiative 3]                │               │
│                               │  [Initiative 4]                │               │
│                               │                                │◄── Wave 3 ──►│
│                               │                                │  [Init 5]     │
│                               │                                │  [Init 6]     │
└───────────────────────────────┴────────────────────────────────┴───────────────┘
```

## Step 6 — Capability Mapping: Arth AI Agent Ecosystem → Client

This is the differentiator. Map Arth AI's actual agent ecosystem to the client's departments and initiatives. Do NOT use generic descriptions — reference specific agents and skills by name.

### Arth AI Agent Ecosystem Reference

| Category | Agents | Skills | What They Do |
|---|---|---|---|
| **Software Engineering** | `architect`, `code-reviewer`, `frontend`, `python-backend` | `/implement`, `/ci-fix`, `/pr`, `/scan` | System design, AI-assisted code review, full-stack development, CI/CD automation |
| **Quality Assurance** | `qa`, `qa-challenger`, `qa-baseline-updater`, `qa-domain`, `qa-e2e`, `qa-test-promoter` | `/qa`, `/qa-incident`, `/qa-learn` | Test strategy, automated test generation, quality gates, incident analysis |
| **Product & Design** | `product-manager`, `design-studio-create`, `design-studio-critique`, `design-studio-think` | `/planning`, `/implement` | Product ideation, design iteration, UX critique, roadmap planning, feature buildout |
| **Infrastructure & Ops** | `sre`, `ops` | `/sre`, `/deploy`, `/restart`, `/custom-domain` | Reliability engineering, deployment automation, incident response, infrastructure management |
| **GTM & Sales** | `gtm-expert` | `/pitch-generator`, `/deliverable-builder`, `/market-research` | Market positioning, sales collateral, competitive analysis, case study creation |
| **Strategy & Consulting** | `ai-consultant` | `/consulting`, `/client-discovery`, `/opportunity-map`, `/roi-calculator`, `/engagement-tracker` | Full consulting lifecycle — discovery to delivery |
| **Onboarding & Setup** | `setup`, `explore-light` | `/setup`, `/onboard`, `/welcome`, `/explore` | Environment provisioning, team onboarding, codebase exploration |

### Mapping Instructions

For each client department, create a **Capability Mapping** that answers:

1. **Which agents deploy to this department?** — Name the specific agents and what role they play
2. **Which skills does the team use daily?** — Name the specific skills and what workflow they enable
3. **What does this look like in practice?** — One concrete example scenario showing an agent in action (e.g., "Engineering lead asks the `architect` agent to design a recommendation engine. The agent produces a Mermaid architecture diagram, technology selection matrix, and implementation plan. The `code-reviewer` agent then reviews the first PR against the architecture.")
4. **What's the quick win?** — One agent/skill the department can use within the first week

### Department Brief Template

```
## [Department Name]

### Current State
- Current processes and workflows relevant to AI
- Key pain points (from discovery)

### Arth AI Agents & Skills Deployed
| Agent/Skill | Role in This Department | Example Use |
|---|---|---|
| `agent-name` | [What it does for them] | [One-line concrete example] |
| `/skill-name` | [What it does for them] | [One-line concrete example] |

### What This Looks Like in Practice
[2-3 sentence scenario showing how agents work together for this department. Be specific — name the agent, the input, and the output.]

### New Capabilities Unlocked
- [Capability 1 — tied to a specific agent/skill]
- [Capability 2 — tied to a specific agent/skill]
- [Capability 3 — tied to a specific agent/skill]

### Quick Win (Week 1)
- Deploy [specific agent/skill]
- Input: [what the team provides]
- Output: [what they get back]
- Time: [hours, not weeks]
```

Generate a department brief for each unique department represented in the initiative list.

### Cross-Department Synergies

Identify where agents serve multiple departments:
- Which agents create shared infrastructure?
- Where does one department's output feed another's agent workflow?
- What's the compounding effect of deploying the full ecosystem vs. individual agents?

## Step 7 — Output Files

Create the following files in `clients/<client-name>/`:

### 7a. `assessment/opportunity-matrix.md`

Contains:
- Initiative catalog (Step 2) — full table of all 8-15 initiatives
- Scoring breakdown (Step 3) — individual factor scores and weighted totals
- Priority matrix ASCII diagram (Step 4a)
- Ranked priority table (Step 4b)
- Score justifications

### 7b. `assessment/roadmap.md`

Contains:
- Three-wave roadmap with all initiative assignments (Step 5)
- Timeline visualization
- Dependencies and prerequisites
- Resource and budget summary per wave
- Success metrics and KPIs per wave
- Risk register (top 3 risks per wave with mitigations)

### 7c. `assessment/department-recommendations.md`

Contains:
- Department briefs (Step 6) for each affected department
- Cross-department synergies and shared infrastructure
- Organizational change management recommendations
- Suggested governance model for AI initiatives

## Notes

- All scores must be justified with evidence from discovery data — no arbitrary numbers
- If the client's maturity score is below 10, bias toward simpler, lower-risk initiatives
- If budget is <$50K, focus exclusively on quick wins using existing tools and APIs
- Flag any initiatives that require data the client may not have — these need data acquisition plans
- Revisit opportunity map quarterly as the client's maturity evolves

## Cost

~10-15 units per invocation.

**Spawn ladder:** 0-1 Haiku (optional, for initiative generation if client data sparse).
**Inline:** Scoring formula, priority matrix, Porter analysis (deterministic).
**KB reads:** clients/{name}/discovery/*, profile.md.

Tier weights: Haiku=1, Sonnet=7, Opus=50.
