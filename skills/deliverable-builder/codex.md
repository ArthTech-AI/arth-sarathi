# Build a client deliverable

Create one polished client deliverable from that client's local engagement record.
Support all seven source formats and preserve their section order, tables, diagrams,
audience and page/slide targets. Use only information read from the current client's
files or provided directly by the user. Cite evidence and expose gaps; never invent
engagement progress, data, facts, dates, costs, outcomes or analyst identities.
This is one Codex authoring pass; do not claim separate agents, research or systems
ran unless they actually did.

## Validate request and load context

Accept `<client-name>` and optional `--type` with one of `final-report`,
`status-update`, `board-deck`, `implementation-guide`, `training-plan`,
`change-management`, or `data-strategy`. If the type is omitted, ask the user to
choose and explain audience and length for each type. Reject unsupported types,
extra arguments and unsafe client names. The client must be a lowercase slug of
letters/digits with internal hyphens. Do not guess similar names or follow symlinks;
read only inside `clients/<client>/` in the current project.

Require a valid `clients/<client>/profile.json`. If missing or malformed, stop and
recommend completing client discovery; do not automatically invoke another skill.
Read relevant, available client files under `profile.json`, `discovery/`,
`assessment/`, `architecture/`, `tracking/`, and prior `deliverables/`. Use the
source files actually present; do not assume the documented example files exist.
Extract company name, engagement dates, contact, initiative names and other metadata
only where explicitly supplied. Do not read unrelated clients or credentials.

For every factual sentence, metric, score, date, milestone, cost, risk, status,
stakeholder statement, product capability and outcome, keep an evidence ledger with
claim, exact source file plus heading/JSON key, and classification: sourced client
fact, recommendation/inference, or unknown. Cite client facts inline with local
paths, e.g. `[Source: clients/acme/assessment/ai-readiness.md, “Maturity”]`. Clearly
label recommendations and analysis. Mark missing/contradictory information
`[DATA NEEDED: ...]` or `[CONFLICT: ...]` and carry it into open questions. Do not
turn a gap into a generic claim. Use the current local date only when needed; never
invent report periods, due dates, owners, performance or ROI. Use Mermaid only when
supported by architecture/source information; unknown components remain labeled
unknown. Do not browse, contact people, publish, or assume external research is
available.

Keep the main content grounded in the engagement record. A prior deliverable is a
secondary copy, not stronger evidence than its source; check its cited source if
available and mark unverified copied claims. Where two sources conflict, report both
with citations and request resolution. If evidence is insufficient for a section,
keep the section and insert a concise data-needed item.

## Deliverable formats

Use the selected type's format below. Lengths are targets from the source skill;
avoid filler and say when evidence limits a requested length.

### `final-report` — comprehensive report, 15–30 pages

Title **AI Strategy & Transformation Report — [Company Name]**; prepared by (use a
supplied name/firm or `[DATA NEEDED: ...]`), date, version 1.0, classification
Confidential. Preserve these twelve sections in order:

1. **Executive Summary:** 2–3 paragraphs on context, findings, top three
   recommendations and expected impact, all supported or labeled as analysis.
2. **Engagement Overview:** objective, scope, timeline, interviewed stakeholder
   count/roles, methodology; do not infer participation.
3. **Methodology:** assessment framework, actual research approach and scoring
   methodology; never claim research or an assessment that did not occur.
4. **Current State Assessment:** AI maturity score out of five only if sourced;
   strengths, gaps and technology landscape.
5. **Market & Competitive Analysis:** industry adoption, competitive positioning
   and relevant trends only from available, cited discovery evidence.
6. **Strategic Recommendations:** at least three when evidence supports them; each
   has impact, feasibility, timeline, investment, expected ROI and description.
   Leave unsupported values visibly data needed. Include priority matrix.
7. **Solution Architecture:** use sourced `architecture/solution-design.md`
   diagrams or reconstruct only evidenced components.
8. **Implementation Roadmap:** use `architecture/implementation-plan.md` when
   present; include evidenced Gantt/phases, activities, deliverables and criteria.
9. **Investment & ROI Analysis:** use sourced cost model and transparent assumptions;
   do not manufacture a 3-year projection.
10. **Risk Management:** source-grounded risks, probability/impact only if evidenced
    or clearly labeled as assessment, plus mitigations.
11. **Next Steps:** specific action, owner and due date only when known; otherwise
    state the proposed action and mark owner/date for confirmation.
12. **Appendices:** detailed assessment scores, technology evaluation, interview
    summary and glossary; About the Firm only when supplied.

### `status-update` — periodic stakeholder report, 2–5 pages

Title **Status Update: [Company Name]**, reporting period, report date and prepared
by (supplied identity or data-needed marker). Keep these sections: Overall Status
(GREEN/YELLOW/RED); Period Summary (2–3 sentences); Accomplishments; In Progress
(include percentage and expected completion only with dated evidence); RAG Status by
Workstream (status, trend, notes); Risks & Issues (type, description, impact,
mitigation, status); Decisions Needed; Next Period Plan; Key Metrics (metric,
target, actual, status). Derive status/trend only from cited tracking evidence and
explain the rule used. Never report generic green/on-track defaults, invented
progress or unsupported percentages.

### `board-deck` — exactly 10 executive/board slides

Title **Board Presentation: AI Strategy**, company and date. Preserve the ten slides:
(1) Title; (2) Why AI, Why Now (market forces, competitor moves, cost of inaction,
key stat); (3) Where We Are Today (maturity, strengths, gaps, peer comparison); (4)
Strategic Vision (12–18 month target, corporate alignment, principles, north-star
metric); (5) Top 3 Initiatives table (impact, investment, timeline, ROI); (6) top
priority deep dive (problem, solution/architecture, outcomes, success criteria); (7)
Implementation Roadmap (three phases and gates); (8) Investment & Returns (total,
annual benefit, break-even, 3-year ROI); (9) Risks & Mitigations; (10) Ask & Next
Steps (decision, budget, start date, three actions). Every figure, peer comparison
and claimed market force requires a cited source; mark unavailable values and
comparisons data needed. Present target states and asks as proposals unless approved
by the client.

### `implementation-guide` — technical guide, 10–20 pages

Title **Implementation Guide: [Initiative] — [Company]**, version, date, audience
(Engineering/IT Ops) and Internal — Technical classification. Preserve these
sections: (1) Overview and architecture reference; (2) Prerequisites (infrastructure,
access/permissions, development environment); (3) Architecture Overview and
component inventory; (4) Step-by-Step Setup: infrastructure, data pipeline, AI/ML
service, application deployment, integrations, monitoring; (5) Configuration
Reference; (6) Testing Procedures (smoke, integration, performance); (7) Runbook
(operations, troubleshooting, escalation); (8) Rollback Procedures. Include only
commands, versions, accounts, services, configuration and deployment steps supported
by the client's actual architecture documents. Do not invent credential names,
secrets, defaults or steps; mark prerequisites to confirm.

### `training-plan` — skills development, 5–10 pages

Title **AI Training & Enablement Plan — [Company]**, date, version. Preserve: (1)
Skills Assessment (current/target-state role matrix); (2) Training Curriculum with
Track A AI Awareness, Track B AI Power Users, Track C AI Technical Team and module,
duration, format, content tables; (3) Training Timeline; (4) Resources Required
(quantity, cost, notes); (5) Success Metrics; (6) Ongoing Enablement. Tailor role
groups and curricula to sourced initiatives and skills gaps. Treat example scores,
durations, targets, seats and costs as placeholders until evidenced or explicitly
proposed; label each recommendation and never report it as a measured client state.

### `change-management` — organizational plan, 8–15 pages

Title **Change Management Plan: AI Transformation — [Company]**, date, version.
Preserve: (1) Change Overview (what, who, why, timeline, scale); (2) Stakeholder
Analysis (impact, sentiment, desired state, strategy) and Influence–Impact Matrix;
(3) Communication Plan and key messages across Awareness, Desire, Knowledge,
Ability, Reinforcement; (4) Resistance Management (evidence-based concerns,
response framework); (5) Adoption Metrics (leading and lagging indicators plus
curve); (6) Support Structure (AI champions network and support channels). Do not
assert sentiment, resistance, channels, staffing ratios, response SLAs, adoption
rates, or promised outcomes without evidence. Distinguish proposed messages/actions
from client-approved commitments.

### `data-strategy` — governance and quality plan, 10–15 pages

Title **Data Strategy for AI — [Company]**, date, version. Preserve: (1) Current
State Assessment (landscape, maturity score and pain points); (2) Target State
(architecture diagram and attributes); (3) Data Governance Framework (roles,
classification, lifecycle); (4) Data Quality Standards (dimensions, monitoring,
remediation) and Data Quality Remediation Process; (5) Data Migration Plan (scope,
approach, timeline); (6) AI-Specific
Data Requirements per initiative, vector/embedding pipeline and training-data
governance; (7) Implementation Roadmap. Only describe actual sources, volumes,
quality, owners, systems and rules when evidenced. Label target architecture, quality
thresholds and proposed policies as recommendations, not existing arrangements.

## Quality gate

Before presenting the draft:

- Confirm required sections and the selected length/slide count; include a date and
  version header, executive summary for long reports and contents for very long
  reports as the source requests.
- Check that every data point has a valid inline source, diagrams are syntactically
  valid, recommendations name what/who/when/outcome when evidence allows, and all
  numbers are traceable.
- Check heading levels, table shape, spelling, cross-references and appendices.
- Remove unfilled template placeholders; retain explicit `[DATA NEEDED: ...]` and
  `[CONFLICT: ...]` markers for real unknowns. Never “clean up” an unknown by guessing.
- State manual review items and evidence limits. Do not imply client sign-off.

## Save the one reviewed deliverable safely

The only output path is `clients/<client>/deliverables/<type>.md`. Produce the full
draft in chat first, name that exact path, and request direct approval to create it;
running this workflow is not save authorization. If the user declines or does not
approve, make no client-file changes.

After approval, use `scripts/write-deliverable.py` with `--authorize-create`; the
writer uses exclusive creation and refuses to overwrite an existing file. If a file
already exists, show its current content or a focused diff and ask for separate,
explicit approval to replace that exact file. Update the version number (for
example, 1.0 to 1.1) and add a Change Log section at the top. Then recheck its
SHA256 and use `--authorize-overwrite --expected-sha256 <reviewed-hash>`. The helper
requires a strictly higher version, a valid expected hash and a Change Log. If the
file changed, preserve it and request review again. Never write to another path,
stage, commit, publish or contact anyone. Report the final path, word count, sections
generated and any manual-review items after a successful save.
