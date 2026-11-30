# Create a consulting pitch deliverable

Generate one client-specific proposal, executive summary, or 9-slide deck outline
from the shared client record. Keep the source skill's sections and presentation
layout. Work in the actual project root. Never claim that an agent, consultant,
benchmark lookup, ROI calculator, or external system ran unless you actually used it;
this Codex workflow is one in-session authoring pass.

## Parse and validate

Accept a client name and optional `--format proposal|exec-summary|deck-outline`.
Default to `proposal`. Accept only those three formats. The client name must be a
lowercase slug of letters and digits with internal hyphens; reject traversal, path
separators, dot segments, or other characters. Do not guess a similarly named
directory.

Before drafting, inspect these files if present:

- `clients/<client>/profile.md`
- `clients/<client>/discovery/current-state.md`
- `clients/<client>/discovery/maturity-assessment.md`
- `clients/<client>/assessment/opportunity-matrix.md`
- `clients/<client>/assessment/roadmap.md`
- `clients/<client>/assessment/department-recommendations.md`
- `clients/<client>/assessment/roi-model.md` and `sensitivity-analysis.md`, when present

Also read other relevant files under this client's directory only when their names
and content clearly relate to the selected pitch. Refuse symlinks and paths outside
the project root. Do not read credentials or unrelated client directories. If any of
the five required profile/discovery/opportunity files is missing, list the missing
paths and stop; recommend the client-discovery or opportunity-map workflow that can
produce them. Do not generate a partial pitch or run another skill automatically.

## Ground every claim

Build a compact evidence ledger as you read: claim or number, exact file and heading
(or user-provided statement), and whether it is verified, estimated, or unknown.
Attribute material client facts in the output, for example `[Source: clients/acme/
discovery/current-state.md, “Technology”]`. Every ROI amount, percentage, duration,
score, investment, and payback figure must trace to an explicit client file or user
input; retain its assumptions and formulas. A source-free number becomes
`[DATA NEEDED: ...]` or `[TO BE VALIDATED]`, never a guessed point estimate or
industry benchmark. Do not present unsupported “cost of doing nothing” amounts.
Separate observed fact, recommendation, and hypothesis. Identify missing or
contradictory information in `[DATA NEEDED: ...]` markers and in “What We Need to
Explore Together”; do not silently resolve conflicts. Keep all dates and wave names
consistent with the actual roadmap. If a plan has durations but no start date, use
relative durations rather than inventing calendar dates.

For any client-facing statement about Arth's products, agents, skills, or deployment,
verify names and capabilities in local `agents/`, `skills/`, and catalog files. In a
deck, describe only the locally evidenced capability map and label client
availability, licensing, deployment, and staffing as unconfirmed unless client
evidence establishes them. Do not reuse the sample claim of “20 agents + 30 skills”
without current local evidence. Do not claim prior deployments or production results.

## Preserve the requested deliverable layout

**proposal**: produce a 5–8 page equivalent Markdown proposal with all ten source
sections: (1) cover page; (2) executive summary under 400 words; (3) current state
assessment including a Mermaid diagram from supplied state and the supplied maturity
scorecard; (4) opportunities including the supplied 2x2 matrix and top 3–5 ranked
initiatives; (5) recommended three-wave approach, governance and method; (6) proposed
architecture diagram customized only to evidenced systems and initiatives; (7)
roadmap Mermaid Gantt, using real roadmap dates/durations or relative durations; (8)
investment table and ROI, with unsupported values marked as data needed; (9) team and
engagement model, labeling proposed roles as recommendations; (10) next steps. Keep
`[Your Firm Name]`, contact details and any unsupplied proposed date as explicit
placeholders. Include a sourced “What We Need to Explore Together” section.

**exec-summary**: produce the source's one-page opportunity brief, about 500 words
maximum, with the exact sections THE PROBLEM, THE OPPORTUNITY, OUR APPROACH, EXPECTED
ROI, INVESTMENT, TIMELINE, and NEXT STEP. Use source-backed values or data-needed
markers; don't force a quantified claim when none is supported.

**deck-outline**: produce exactly nine numbered slides, each with concise slide
content and speaker notes:

1. **Title:** “Arth AI x [Client Name]”, a client-specific engagement thesis, date,
   confidentiality note and opening hook tied to a sourced pain point.
2. **Strategic Context:** 2–3 synthesized dimensions of the client's stated vision,
   their interdependencies, and the evidenced prerequisite that should come first.
   Notes should show the synthesis and its source.
3. **The Arth AI Agent Ecosystem:** a high-level capability map with six categories:
   Software Engineering (`architect`, `code-reviewer`, `frontend`, `python-backend`),
   Quality Assurance (`qa` and verified QA agents), Product & Design
   (`product-manager`, verified `design-studio-*` agents), Infrastructure & Ops
   (`sre`, `ops`), GTM & Sales (`gtm-expert`), Strategy & Consulting (`ai-consultant`).
   For each list only agents/skills whose local definitions exist and whose described
   capabilities match those definitions. Present these as toolkit capabilities,
   never as already deployed for this client. Do not claim a total agent or skill
   count. Notes explain the verified capability map and its client-specific limits.
4. **Department × Agent Mapping:** a table with Department, Their Ask (from
   discovery), Arth AI Agents & Skills (verified local names), and Example Use (a
   sourced client scenario); include one in-practice example per evidenced
   department. Notes walk through each supported row. Mark absent department inputs
   as `[DATA NEEDED: ...]` rather than inventing departments.
5. **Phase 1 — Deploy & Discover (Weeks 1–4):** table of proposed deployments,
   client outcomes and departments, plus the client-discovery deliverables. Use names
   such as `code-reviewer` and `qa` only if locally verified. Label delivery and
   timing as a proposal, not a commitment.
6. **Phase 2 — Build & Innovate (Weeks 5–10):** show the proposed product workflow
   `product-manager` → `design-studio-think` → `design-studio-create` → `architect` →
   `frontend`/`python-backend` → `code-reviewer` → `qa`, after verifying each local
   definition. Include `/planning` and `/implement` only if those skills exist.
   Explain how client staff participate; don't imply code was built during this pitch.
7. **Phase 3 — GTM & Scale (Weeks 11–16):** proposed use of `gtm-expert`,
   `/deliverable-builder` and `/market-research` for positioning, sales enablement,
   collateral and methodology transfer, verifying each local definition first.
   Label phase timings and outcomes as proposals.
8. **What We Need to Explore Together:** table of Category, What We Need and Why It
   Matters, containing unresolved discovery inputs that affect a costed SOW.
9. **Next Steps:** three actions with proposed owners, the commitment “Build
   capability, not dependency”, and contact placeholders. Speaker notes end with the
   autonomy principle, without implying a signed engagement.

Retain a capability map and department table and provide speaker notes for every
slide. Ground all local product references in current definitions. Mark deployment
and timelines as proposals unless client evidence confirms them. Do not imply agents
ran or that a client has them.

## Quality review and save authorization

Before presenting a draft, check factual sources and attribution, number/formula
consistency, pain-point coverage, all three-wave names and dates, Mermaid syntax,
requested length/slide count, CTA, tone, assumptions, and open questions. Remove
unsupported statistics and generic claims; keep unresolved specifics visibly
bracketed. Show the complete draft in chat first and ask whether the user approves
saving that exact content to the specified path. A skill invocation alone is not
save authorization.

The only output targets are:

| Format | Shared client output path |
|---|---|
| `proposal` | `clients/<client>/proposals/full-proposal.md` |
| `exec-summary` | `clients/<client>/proposals/executive-summary.md` |
| `deck-outline` | `clients/<client>/proposals/deck-outline.md` |

After direct approval, read-only-check whether that exact target already exists. For
a new file, use `scripts/write-deliverable.py` with `--authorize-create` and the
reviewed content. The helper refuses an existing file. If the target exists, show
its current contents or a useful diff and ask for separate explicit overwrite
authorization for this reviewed replacement. Recheck the file's SHA256 after that
approval and use `--authorize-overwrite --expected-sha256 <observed-hash>` with the
helper. If it changed, stop and show the new state for review. Never write elsewhere,
stage, commit, or publish. If saving was not approved, leave the complete draft in
chat and make no filesystem changes.

The shared output directory is `clients/<client>/proposals/`; the helper creates it
only after create authorization and writes only the selected fixed filename. Report
the path and format after a successful save. Other formats require separate user
requests and approvals.
