# Map client AI opportunities

Analyze one client's completed discovery record and produce the opportunity matrix,
three-wave roadmap, and department recommendations described below. Treat every
score and recommendation as a reasoned estimate, never as measured ROI. Work from
local client files and direct user input only. Do not claim to have used a separate
consultant, agent, benchmark, external research source, or system unless it actually
ran. This workflow is one Codex session.

## Validate the client and load sources

Accept one client name, a lowercase slug of letters and digits with optional
internal hyphens. Reject traversal, path separators, dot segments, or other
characters; do not guess a similarly named directory. Work in the current project
root and refuse symlinks or any path resolving outside it. Read only this client's
files and the local toolkit definitions needed for the capability map.

The required discovery files are:

- `clients/<client>/discovery/intake.md`
- `clients/<client>/discovery/current-state.md`
- `clients/<client>/discovery/maturity-assessment.md`

If any is missing, list the missing paths and stop. Recommend completing discovery
with the client-discovery workflow; do not run it automatically or produce partial
outputs. When available, also read `clients/<client>/profile.md` and the other
relevant files under `clients/<client>/discovery/`. Record missing optional profile
facts as unknown. Never read credentials or unrelated client directories.

Create a source ledger while reading: every pain point, goal, score basis, budget,
timeline, capability, and competitive statement must point to an exact client file
and heading or a direct user statement. Preserve contradictions as open questions;
do not choose one version silently. Do not browse or use general industry
benchmarks. Where a fact is absent, write `[DATA NEEDED: ...]`; do not fill it from
intuition. Clearly distinguish sourced facts, scoring judgments, recommendations,
and hypotheses.

Summarize the record: top three pain points, AI goals, technology stack, data
readiness scores, maturity and readiness level, team capabilities/gaps, budget and
timeline, and supplied competitive context. Attribute source material inline, for
example `[Source: clients/acme/discovery/intake.md, “Pain Points & Goals”]`.

## Generate and score initiatives

Generate 8–15 actionable AI candidates grounded in the client's pain points and jobs
to be done. Each catalog entry must include name, 2–3 sentence description,
department, type (`Automation`, `Insight`, `Generation`, or `Prediction`), the
specific pain point addressed, a “When … I want … so I can …” JTBD statement, data
requirements and whether those data are evidenced as available, and technical
prerequisites. Label any unverified data availability as unknown.

Aim for at least two candidates per stated pain point, at least two Automation, two
Insight, one Generation and one Prediction candidate, at least two quick wins, and
one moonshot. Every candidate must be useful with current or near-term capabilities;
exclude speculative ideas. If honoring two candidates per pain point conflicts with
the 15-item maximum, explain the conflict and ask whether to cover all pains with
more than 15 entries or cap the list at 15 before continuing.

Score each initiative on the source rubric (1–5 for every factor):

| Factor | Weight | Scoring meaning |
|---|---:|---|
| Revenue Impact | 25% | Potential to increase revenue or market share |
| Cost Savings | 20% | Potential to reduce operational costs |
| Feasibility | 20% | Fit with evidenced stack, data and team |
| Time to Value | 15% | 5 means under one month; 1 means over twelve months |
| Strategic Alignment | 10% | Fit with stated business goals and AI strategy |
| Risk (inverse) | 10% | 5 means low risk; 1 means high risk |

Show every factor value, weighted calculation, total to two decimals, and a concise
1–2 sentence evidence-based justification per score. Use the formula:
`Revenue×0.25 + Savings×0.20 + Feasibility×0.20 + Time×0.15 + Alignment×0.10 + Risk×0.10`.
Totals range from 1.00 to 5.00. Classify 4.00–5.00 Must-Do, 3.00–3.99 Should-Do,
2.00–2.99 Could-Do, and 1.00–1.99 Defer. These are prioritization judgments, not
financial returns. Do not convert scores into dollar ROI.

Use the source matrix formulas: impact = (Revenue Impact + Cost Savings) / 2;
effort = inverse of (Feasibility + Time to Value) / 2. Place every initiative by
number/name in the source ASCII 2×2 matrix (Strategic Bets, Quick Wins, Money Pits,
Fill-Ins). Make the ranked table descending by weighted score and include rank,
initiative, type, department, score, quadrant and wave. Explain any tie handling.

Follow the source maturity/budget guidance only when its scale and units match the
client record. If the source maturity score's scale is incompatible with the
“below 10” rule, don't apply that numeric cutoff; use the documented readiness level
and flag the mismatch. If budget is evidenced below $50K, focus recommendations on
quick wins using existing tools. If budget is absent, do not infer a budget or claim
that this rule applies. Revisit the map quarterly as a recommendation; do not create
a reminder or scheduled task.

## Build the roadmap and capability recommendations

Assign each candidate to a wave using quadrant, dependencies, evidence and readiness.
Use the source's relative planning horizons as proposals: Wave 1 Quick Wins (Months
1–2), Wave 2 Foundation Building (Months 3–4), Wave 3 Strategic Bets (Months 5–6).
Do not invent calendar start dates. If the client's own schedule conflicts, show the
discrepancy and ask which schedule to use before finalizing. Keep all initiatives
assigned to one wave and keep wave names consistent across all three outputs.

- **Wave 1:** prioritize score ≥3.50, feasibility ≥4, time-to-value ≥4, quick-win
  quadrant, little data preparation, and existing infrastructure. For each item,
  show deliverables/milestones, people/tools/data needed, an outcome target within
  60 days and KPIs. Mark unsupported numeric targets `[DATA NEEDED: ...]`.
- **Wave 2:** prioritize score ≥3.00, pipeline/tooling needs, quick-win or strategic
  bet quadrant, and dependencies on Wave 1. Show dependencies, infrastructure,
  upskilling and end-of-month-four outcomes; identify unknown cost inputs.
- **Wave 3:** prioritize evidenced high revenue-impact initiatives and strategic
  bets that depend on Waves 1–2. Show prerequisites, any budget range only when
  supported, risk mitigations and the hypothesized advantage. Otherwise mark budget
  and validation inputs as data needed.

Create the source's six-month ASCII timeline, dependency list, resource/budget
summary, KPIs and top three risks with mitigations for each wave. Do not invent
investment, expected savings, staffing capacity, benefit, dates, or success values.

For each department present in the initiative list, create a brief with its current
state and pain points, an agent/skill role and example-use table, a 2–3 sentence
scenario, new capabilities and a Week 1 quick win with input, output and effort.
Ground client processes and scenarios in the discovery record. Verify any named Arth
agent or skill against its local definition before describing it. Present toolkit
capabilities as options, not as already deployed or included in the client's
contract. If capability definitions are not available in this project, mark them
unverified and avoid asserting what they do. Identify shared agents/infrastructure,
cross-department handoffs, and any compounding benefit as a hypothesis to validate.
Include the source's change-management recommendations and suggested governance
model, clearly labeling proposed roles and cadence.

## Exact output files

Prepare these three files under the shared client path:

1. `clients/<client>/assessment/opportunity-matrix.md`: the complete 8–15 item
   catalog, factor-by-factor score calculations and justifications, ASCII priority
   matrix, and descending ranked table.
2. `clients/<client>/assessment/roadmap.md`: the three-wave assignments, six-month
   timeline, dependencies, resources/budget summary, KPIs and top-three-per-wave
   risks with mitigations.
3. `clients/<client>/assessment/department-recommendations.md`: one source-grounded
   brief per affected department, cross-department synergies, shared infrastructure,
   organizational change management and suggested governance.

Check the full source ledger against every fact and score; verify all weighted sums,
rank order, quadrant placement, wave assignment and names across the three files.
Include source citations in each output, and surface unknowns and contradictions as
`[DATA NEEDED: ...]` and open questions. Do not invent unsupported values to fill a
table.

## Review and explicit save authorization

Draft all three complete outputs in the conversation first. Then list all three
exact target paths and ask the user for direct approval to save that reviewed set.
A request to run opportunity mapping is not by itself approval to write files. If
the user declines or does not approve, leave the drafts in chat and make no file
changes.

After approval, inspect each exact target. For a new file, create it with exclusive
create semantics (`open(..., "x")` or `O_CREAT|O_EXCL|O_NOFOLLOW`) so a newly
appeared file cannot be replaced; if exclusive creation is unavailable, stop and
leave the draft in chat. For an existing file, show its content or a focused diff
and ask for separate explicit authorization to replace that specific file with
this exact reviewed version. After approval, open it without following symlinks,
verify it is a regular file and its SHA256 still matches the reviewed version, then
write through that same open file descriptor. If the file changed after review,
stop and request a new review. If the environment cannot safely recheck the hash on
the open file, preserve it and stop. If authorization is not given, preserve the old
file and don't write a different path. Write only the three listed paths, never
stage or commit, and report precisely which files were created or replaced. Do not
schedule quarterly work or contact anyone.
