---
name: market-research
description: "Research industry AI adoption, competitors, and trends. Usage: /market-research <client-name> <--focus industry|competitors|trends>"
user-invocable: true
arguments: "<client-name> <--focus industry|competitors|trends>"
priority: 50
---

# Market Research Skill

Conducts targeted AI market research for consulting engagements. Gathers industry intelligence, competitive analysis, and trend data to inform strategic recommendations.

## Trigger

When the user invokes `/market-research <client-name>` with an optional `--focus` flag.

## Prerequisites

- Client profile exists at `clients/<client-name>/profile.json`
- WebSearch tool available for live research
- Discovery output directory writable

## Focus Modes

| Mode | Purpose | Output |
|------|---------|--------|
| `industry` | AI adoption rates, use cases, case studies, ROI benchmarks | `discovery/market-research.md` |
| `competitors` | Competitor AI capabilities, gaps, opportunities | `discovery/competitive-landscape.md` |
| `trends` | Emerging AI tech, regulatory changes, market shifts | `discovery/industry-trends.md` |

If no `--focus` is provided, run all three modes sequentially.

## Steps

### 1. Load Client Profile

Read `clients/<client-name>/profile.json` to extract:
- `industry` — the client's primary industry vertical
- `company_name` — for competitive positioning
- `competitors` — list of known competitors (if available)
- `geography` — primary markets for regional analysis
- `current_ai_maturity` — baseline for gap analysis

Validate that the profile exists and contains at minimum `industry` and `company_name`. If missing, prompt the user to run `/client-discovery <client-name>` first.

### 2. Execute Research Queries

Run WebSearch queries based on the selected focus mode. Use the current year (2026) in all queries for freshness.

#### Industry Focus Queries

```
1. "[industry] AI adoption rate 2026"
2. "[industry] artificial intelligence use cases enterprise"
3. "[industry] AI ROI case study results"
4. "[industry] AI implementation challenges lessons learned"
5. "[industry] machine learning automation benchmarks"
6. "[industry] generative AI impact [geography] 2026"
7. "Gartner Forrester [industry] AI maturity model 2026"
8. "[industry] AI budget spending trends 2026"
```

Collect from each result:
- Adoption percentages with source attribution
- Named case studies with company, use case, and quantified outcomes
- ROI benchmarks (cost reduction %, revenue increase %, time savings)
- Common implementation barriers and how they were overcome

#### Competitors Focus Queries

```
1. "[competitor] artificial intelligence strategy"
2. "[competitor] AI product features capabilities"
3. "[competitor] machine learning patent filings"
4. "[competitor] AI hiring data scientist engineer"
5. "[competitor] AI partnership acquisition 2025 2026"
6. "[industry] AI leaders laggards competitive analysis"
7. "[competitor] generative AI announcement"
8. "[company_name] vs [competitor] AI capabilities"
```

For each competitor, build a profile:
- Known AI capabilities and products
- Recent AI investments/acquisitions
- AI team size indicators (job postings, LinkedIn data)
- Public statements on AI strategy
- Gaps relative to market leaders

#### Trends Focus Queries

```
1. "AI technology trends [industry] 2026 2027"
2. "AI regulation [industry] [geography] 2026"
3. "emerging AI capabilities enterprise [industry]"
4. "AI agent autonomous workflow [industry]"
5. "generative AI enterprise adoption trends 2026"
6. "AI governance ethics framework [industry]"
7. "AI vendor landscape [industry] Gartner Magic Quadrant 2026"
8. "open source AI models enterprise [industry] 2026"
```

Categorize findings into:
- **Near-term (0-12 months)**: Technologies ready for adoption now
- **Mid-term (1-2 years)**: Emerging capabilities to plan for
- **Long-term (3-5 years)**: Transformative shifts to monitor

### 3. Porter's Five Forces for AI Analysis

Build an AI-specific competitive forces analysis. Render as ASCII canvas:

```
                    ┌─────────────────────────────────┐
                    │   THREAT OF AI-POWERED           │
                    │   NEW ENTRANTS                   │
                    │                                  │
                    │ - AI lowers barriers to entry    │
                    │ - Digital-native competitors     │
                    │ - AI-first startups in [industry]│
                    │ Rating: [HIGH/MED/LOW]           │
                    └────────────┬────────────────────┘
                                 │
                                 ▼
┌──────────────────┐    ┌────────────────┐    ┌──────────────────┐
│ BARGAINING POWER │    │                │    │ BARGAINING POWER │
│ OF AI VENDORS    │───▶│  AI-DRIVEN     │◀───│ OF AI-ENABLED    │
│                  │    │  COMPETITIVE   │    │ CUSTOMERS        │
│ - Model provider │    │  RIVALRY       │    │                  │
│   concentration  │    │                │    │ - AI-informed    │
│ - Switching costs│    │ - Speed of AI  │    │   buying choices │
│ - Data lock-in   │    │   adoption     │    │ - Self-service   │
│ Rating: [RATING] │    │ - Innovation   │    │   AI alternatives│
└──────────────────┘    │   pace         │    │ Rating: [RATING] │
                        │ Rating: [RATE] │    └──────────────────┘
                        └───────┬────────┘
                                │
                                ▼
                    ┌─────────────────────────────────┐
                    │   THREAT OF AI SUBSTITUTES       │
                    │                                  │
                    │ - AI automating core services    │
                    │ - New AI-powered business models │
                    │ - Disintermediation risk         │
                    │ Rating: [HIGH/MED/LOW]           │
                    └─────────────────────────────────┘
```

For each force, provide:
- 3-5 specific observations based on research findings
- Rating: HIGH / MEDIUM / LOW with justification
- Strategic implication for the client

### 4. Synthesize Findings

Consolidate all research into actionable insights:

**For each finding, include:**
- The insight (1-2 sentences)
- Supporting evidence with source citation
- Relevance to the client (why it matters for `[company_name]`)
- Recommended action (what the client should consider doing)

**Cross-reference findings** to identify:
- Convergent signals (multiple sources pointing to same conclusion)
- Contradictions requiring further investigation
- White spaces (opportunities no competitor is addressing)
- Urgent threats (competitors moving fast, regulation incoming)

**Confidence ratings for each insight:**
- HIGH: Multiple credible sources, quantified data
- MEDIUM: 1-2 sources, qualitative indicators
- LOW: Single source, anecdotal, requires validation

### 5. Generate Output Files

Create output files in `clients/<client-name>/discovery/`:

#### `discovery/market-research.md` (Industry Focus)

```markdown
# Market Research: [Company Name]
**Date:** [YYYY-MM-DD]
**Industry:** [Industry]
**Analyst:** AI Consultant Agent

## Executive Summary
[3-5 sentence overview of key findings]

## AI Adoption Landscape
### Industry Adoption Rate
[Current adoption %, year-over-year trend]

### Leading Use Cases
| Rank | Use Case | Adoption Rate | Avg ROI | Example Company |
|------|----------|---------------|---------|-----------------|
| 1    |          |               |         |                 |

### Case Studies
#### [Company A] — [Use Case]
- **Challenge:** [what they faced]
- **Solution:** [what they implemented]
- **Results:** [quantified outcomes]
- **Timeline:** [implementation duration]

### ROI Benchmarks
| Metric | Industry Avg | Top Quartile | Source |
|--------|-------------|--------------|--------|
| Cost Reduction | | | |
| Revenue Impact | | | |
| Time Savings | | | |

## Porter's Five Forces — AI Analysis
[ASCII canvas from Step 3]

## Strategic Implications for [Company Name]
1. [Implication + recommended action]
2. [Implication + recommended action]
3. [Implication + recommended action]

## Sources
[Numbered list of all sources cited]
```

#### `discovery/competitive-landscape.md` (Competitors Focus)

```markdown
# Competitive Landscape: [Company Name]
**Date:** [YYYY-MM-DD]

## Competitor AI Capability Matrix
| Competitor | AI Maturity | Key AI Products | AI Investment Level | Threat Level |
|-----------|-------------|-----------------|--------------------:|-------------|
|           |             |                 |                     |             |

## Detailed Competitor Profiles
### [Competitor A]
- **AI Strategy:** [summary]
- **Key Capabilities:** [list]
- **Recent Moves:** [investments, acquisitions, launches]
- **Strengths:** [relative to client]
- **Weaknesses:** [gaps and vulnerabilities]

## Competitive Gap Analysis
| Capability | [Client] | [Comp A] | [Comp B] | [Comp C] |
|-----------|----------|----------|----------|----------|
|           |          |          |          |          |

## Opportunities
[Where the client can differentiate through AI]

## Threats
[Where competitors have significant AI advantages]

## Sources
[Numbered list]
```

#### `discovery/industry-trends.md` (Trends Focus)

```markdown
# Industry Trends: [Industry]
**Date:** [YYYY-MM-DD]

## Trend Timeline
### Near-Term (0-12 months)
| Trend | Impact | Readiness | Action Required |
|-------|--------|-----------|-----------------|
|       |        |           |                 |

### Mid-Term (1-2 years)
| Trend | Impact | Readiness | Action Required |
|-------|--------|-----------|-----------------|
|       |        |           |                 |

### Long-Term (3-5 years)
| Trend | Impact | Readiness | Action Required |
|-------|--------|-----------|-----------------|
|       |        |           |                 |

## Regulatory Landscape
[Key regulations affecting AI in the industry]

## Technology Watch List
[Emerging technologies to monitor]

## Strategic Recommendations
1. [Recommendation with rationale]

## Sources
[Numbered list]
```

## Quality Checklist

Before finalizing output:
- [ ] All claims have source citations
- [ ] ROI numbers include source and date
- [ ] Competitor data is current (within 12 months)
- [ ] Porter's Five Forces ratings are justified
- [ ] Recommendations are specific and actionable (not generic)
- [ ] Confidence ratings assigned to key findings
- [ ] No speculative claims presented as facts

## Cost

~15-25 units per invocation (WebSearch-dependent).

**Spawn ladder:** 0-1 Haiku for synthesis (optional).
**WebSearch API:** 8 queries per focus mode × number of modes (industry / competitors / trends).
**KB writes:** clients/{name}/discovery/market-research.md, competitive-landscape.md, industry-trends.md.

Tier weights: Haiku=1, Sonnet=7, Opus=50.
