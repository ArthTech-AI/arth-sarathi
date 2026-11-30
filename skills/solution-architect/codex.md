# Architect a client AI solution

Design client-specific architecture, technology options, implementation plans and
cost models. Use approved client inputs and verifiable local project evidence only.
Label recommendations and assumptions as proposed or unverified; expose gaps
instead of inventing details. Never claim vendor features, prices, performance,
compliance, deployment, integration or benchmarks without an opened source. This is
one Codex pass; don't claim another agent or system ran.

## Validate and load evidence

Accept `<client-name>` and optional `--initiative <name>`. Reject extra arguments,
traversal, separators, dot segments, and client names outside lowercase letters,
digits and internal hyphens. Work only in `clients/<client>/` and relevant local
project files; refuse symlinks. Don't read secrets, `.env`, credentials or unrelated
clients.

Require `clients/<client>/profile.json` plus substantive inputs under both
`discovery/` and `assessment/`. If missing, list paths and stop; don't run
discovery/opportunity map automatically. Read relevant records when present: profile; market research,
competitive landscape and trends; current state, readiness, stakeholders and
opportunity matrix; existing architecture; relevant tracking. If the current repo is
the client's codebase, inspect relevant source/manifests/configuration; a dependency
declaration doesn't prove a service is running or a production capability exists.

With `--initiative`, verify that exact name in an opportunity record or user-approved
scope. Otherwise select the top three by the source matrix's weighted score. If the
ranking is missing, ask the user to choose instead of guessing. Record each selected
initiative's objective, success measures, data requirements/availability,
integrations, constraints, timeline and budget with exact source references.

Maintain an evidence ledger: claim, source path and heading/JSON key, and class as
**client fact**, **local project fact**, **recommendation**, **assumption**, or
**unknown**. Cite inline, e.g. `[Source: clients/acme/assessment/opportunity-matrix.md,
“Ranked Priority Table”]`. Mark gaps `[DATA NEEDED: ...]` and contradictions
`[CONFLICT: ...]`; keep them open. Don't turn an assumption into an approved
requirement. No browsing, contact, or legal/compliance inference. Ask for approved
requirements when sensitivity, hosting, scale, reliability, budget, schedule, access
or ownership is unclear. Flag legal review without giving legal conclusions.

## Technology selection and build vs buy

For each relevant component preserve this matrix:

| Component | Option A | Option B | Option C | Recommendation |
|---|---|---|---|---|
| LLM Provider — capability | | | | |
| LLM Provider — cost/month | | | | |
| LLM Provider — hosting (Cloud/On-prem/Hybrid) | | | | |
| LLM Provider — data privacy (Level 1–4) | | | | |
| LLM Provider — integration effort | | | | |
| LLM Provider — vendor lock-in risk | | | | |
| Vector Database — capability | | | | |
| Vector Database — cost/month | | | | |
| Vector Database — hosting | | | | |
| Vector Database — data privacy | | | | |
| Vector Database — integration effort | | | | |
| Vector Database — vendor lock-in risk | | | | |
| Orchestration | | | | |
| Data pipeline | | | | |
| Monitoring | | | | |
| Frontend/UX | | | | |

Score 1–5 for functional fit, total cost, team skills, scalability and ecosystem
support only when evidence supports comparison. Preserve source privacy levels:
Level 1 public data/cloud OK; Level 2 internal/SOC 2; Level 3 PII/sensitive and
encryption; Level 4 regulated/private or on-prem. Apply only to sourced data classes
and obligations. This is a design prompt, not legal advice.

Include Build vs Buy for major components: Build Custom, SaaS and Open Source, with
upfront/monthly costs, deploy time, customizability, maintenance, data control, vendor
risk and skills. Give client-tied pros/cons and recommendation. Missing features or
prices become `[UNVERIFIED OPTION]` or `[DATA NEEDED: ...]`, never model-memory facts.

## `solution-design.md`

Write `clients/<client>/architecture/solution-design.md` with system architecture,
integration points, security/privacy and Mermaid diagrams. Preserve:

- System flowchart for users, gateway, AI core, data, operations; distinguish current
  systems from proposed components.
- Data-pipeline sequence diagram for source, ingestion, processing, storage, serving,
  monitoring; use only evidenced flows.
- Integration table: Integration Point, System, Protocol, Direction, Auth, Data
  Volume, SLA. Mark unknowns; never expose secrets.
- Security Architecture: Authentication & Authorization, Data Protection,
  Compliance, AI-Specific Security. Distinguish current controls and proposals.

Select and customize a source pattern only when use case/evidence fits: RAG/document
Q&A, ML prediction, document processing, chatbot/agent or analytics dashboard. Never
copy example vendors, volumes, SLAs or technologies as client facts.

## `technology-selection.md`

Write `clients/<client>/architecture/technology-selection.md` with the matrix,
evidence for options and scores, build-vs-buy analysis and vendor comparisons. Show
rationale, trade-offs, assumptions and verification questions. Leave recommendations
unselected if evidence is inadequate.

## `implementation-plan.md`

Write `clients/<client>/architecture/implementation-plan.md` with:

- **Sequenced Build Plan:** Mermaid Gantt, Foundation / Core Build / Testing & Launch,
  tasks/dependencies. Use calendar dates only if approved/sourced. Otherwise give
  relative durations and `[DATA NEEDED: approved start date]`; don't invent dates.
- **Resource Requirements:** Role, Headcount, Duration, Skills Required,
  Internal/External. Use approved capacity only; mark unknown staffing.
- **Risk Register:** top five risks with #, Risk, Probability, Impact, Mitigation,
  Owner, Status. Source risks or label as design assessment. Don't mark Open or assign an owner unless
  confirmed.
- **Testing Strategy:** Unit, Integration, AI-specific (golden set, hallucination,
  prompt robustness, latency/cost), and UAT criteria. Source thresholds; example
  coverage/latency isn't a default.

## `cost-model.md`

Write `clients/<client>/architecture/cost-model.md` with three-year TCO (Year 1
build/initial operations, Year 2 scale/optimize, Year 3 steady state), monthly/annual
cloud, AI/LLM, vector DB, SaaS, personnel, consulting and training. Include
break-even table (Year 1 investment, monthly benefit, break-even month, 3-year net
benefit and ROI) and scale table (Pilot, Department, Enterprise, Full Scale: users,
queries/day, monthly cost and cost/query).

Use only approved prices, licenses, volumes, usage assumptions, team costs and
benefits. Show formulas and cite every numeric input. Missing values become
`[DATA NEEDED: ...]`; don't invent vendor prices, growth rates, user/query counts,
ROI or break-even dates. Label estimates/assumptions and distinguish TCO from
benefits. A forecast is not approved because it was calculated.

## Quality gate

Validate Mermaid syntax, selection criteria/trade-offs, formulas, schedule
dependencies, resources, risks, security/privacy and integrations. Cross-check all
four documents for initiative, scope, components, dates and costs. Cite every
client/local fact; mark unverified options. Don't claim scale, security, performance
or compliance without evidence. Surface manual procurement/security/legal review.

## Preview and save

Show all four complete drafts first and name these exact paths:

- `clients/<client>/architecture/solution-design.md`
- `clients/<client>/architecture/technology-selection.md`
- `clients/<client>/architecture/implementation-plan.md`
- `clients/<client>/architecture/cost-model.md`

Ask for direct approval to save this reviewed set; invoking the workflow alone is
not write authorization. If absent, leave drafts in chat. Inspect targets after
approval. For new files run `scripts/write-deliverable.py --authorize-create`;
exclusive create prevents clobber. If a target exists, show its content or diff and
get separate explicit approval for that replacement. Recheck SHA256 and run
`--authorize-overwrite --expected-sha256 <approved-hash>`; if changed, stop and
request review. The helper writes only the four fixed client paths and refuses
symlinks/hardlinks. Never stage, commit, publish, provision, purchase or contact
anyone. Report exactly which paths were created/replaced and remaining review items.
