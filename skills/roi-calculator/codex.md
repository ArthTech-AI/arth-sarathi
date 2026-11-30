# AI initiative ROI calculator — Codex workflow

Build a transparent, deterministic ROI model for a client initiative. The
calculator is an estimate, not financial advice. Keep every input and assumption
visible so a client can check the result.

## Prerequisites and scope

Resolve the repository root with `git rev-parse --show-toplevel`. Work only in
that repository's `clients/<client>/` tree. Before modeling,
check for the discovery profile, intake, opportunity matrix, and roadmap:

```text
clients/<client>/profile.md
clients/<client>/discovery/intake.md
clients/<client>/assessment/opportunity-matrix.md
clients/<client>/assessment/roadmap.md
```

If a prerequisite is missing, report the exact paths and offer `$client-discovery`
or `$opportunity-map`. Do not invent client facts or proceed as though discovery
were complete. Use a requested initiative by name. Without one, select the top
three by the opportunity matrix's weighted score and model them together.
If that ranking is absent or ambiguous, ask which initiative to model.

Read relevant client inputs and shared project instructions. Keep client data in
this project's shared client workspace; do not use a home directory, a second
model-specific copy, or an organization-wide knowledge store for client outputs.

## Gather inputs

Ask once for the complete set below, in one conversational message. Accept
answers in prose, then restate your normalized numbers, units, and unknowns for
the client to correct before calculating. A missing answer remains **Unknown**;
it is never zero, a silent industry average, or a guessed estimate. The user may
explicitly provide zero. If an essential input is unknown, ask for it. If the
client asks to proceed without it, give a narrative partial model with the
missing fields marked Unknown; do not run the numeric helper or claim ROI/NPV/IRR.

- Company annual revenue and gross and operating margin.
- Fully loaded annual FTE cost, current FTEs, hours per week per FTE on this
  process, and expected AI automation rate.
- Annual process volume, current error/rework rate, expected AI error rate, and
  cost per error.
- For revenue impact: current metric, expected absolute improvement in that
  metric, annual volume, revenue per unit, and operating margin. Calculate
  incremental revenue as `annual volume × improvement × revenue per unit`.
- For risk reduction: annual expected loss and the expected reduction rate.
- Low and high one-time implementation cost; low and high monthly infrastructure
  cost; one-time training; annual ongoing training; annual maintenance.
- For the report's component tables, gather low/high estimates by category:
  solution design, data preparation, model/API setup, integration/testing,
  user training/change management, project management, 15% contingency; compute,
  storage/transfer, licenses, API, monitoring; end-user training, technical
  upskilling, documentation, change management (one-time and annual); and
  retraining, bug fixes, pipeline, security/compliance, vendor management.
  Keep itemized ranges consistent with aggregate ranges. Omit unavailable line
  items so their report values remain Unknown; never enter zero to complete a subtotal.
- Discount rate. Use the original workflow's 10% only when the user accepts it
  as an explicit modeling assumption; otherwise leave it unknown and ask.
- Known infrastructure constraints and the top assumptions, likelihoods,
  impacts, and mitigations.

For each initiative, distinguish sourced client facts from estimates. Preserve
the source for each value in the output. Keep currency in USD, with no cents.
Validate percentages as 0–100%, hours/week as 0–168, costs/volumes as
nonnegative, low costs no greater than high costs, and AI error rate no greater
than the current error rate. Correct unit or range mistakes with the user before
continuing.

## Calculate

Use the skill-local deterministic calculator. Pass a JSON object on stdin (the
argument `-`); do not save raw client inputs in a general temp file. For one
initiative, use this shape (all listed values are required; zero means explicitly
confirmed zero):

```json
{
  "client": "client-folder",
  "initiative": "Initiative name",
  "discount_rate": 0.10,
  "business": {"annual_revenue": 10000000, "gross_margin": 0.60},
  "costs": {
    "implementation": {"low": 80000, "high": 120000},
    "infrastructure_monthly": {"low": 2000, "high": 4000},
    "training_one_time": {"low": 8000, "high": 12000},
    "training_annual": {"low": 4000, "high": 6000},
    "maintenance_annual": {"low": 10000, "high": 14000}
  },
  "benefits": {
    "time": {"fte": 4, "hours_per_week": 20, "automation_rate": 0.50, "fte_cost": 85000},
    "error": {"annual_volume": 100000, "current_rate": 0.05, "ai_rate": 0.02, "cost_per_error": 25},
    "revenue": {"current_metric": 0.02, "expected_improvement": 0.005, "revenue_per_unit": 500, "annual_volume": 10000, "operating_margin": 0.15},
    "risk": {"expected_annual_loss": 30000, "reduction_rate": 0.25}
  },
  "assumptions_risks": [
    {"assumption": "Example", "impact": "Example", "likelihood": "Medium", "mitigation": "Pilot"}
  ]
}
```

When component estimates are available, also include `cost_components` keyed by
`implementation`, `infrastructure_monthly`, `training_one_time`,
`training_annual`, and `maintenance_annual`. Each group maps the exact display
category to `{"low": number, "high": number}`. Omit unknown rows; the generated
report prints **Unknown** for them.

Run:

```sh
python3 <this-skill>/roi_calculator.py -
```

For no named initiative, send `{"client":"...","initiatives":[<one to three full initiative objects>]}`. The calculator refuses incomplete or out-of-bounds required inputs rather than substituting zero. Use the deterministic output as the numeric source of truth; independently check the reported formula and a sample result before presenting it.

The helper applies these disclosed conventions:

- Base time savings assumes 50% of saved time becomes direct cost reduction;
  describe redeployment as an additional upside only when the client supports it.
- Base implementation and monthly infrastructure use the midpoint of the
  client-provided range. Training and maintenance use the provided values.
- Spread implementation over Months 1–3, infrastructure over every month,
  one-time training over Months 1–2, and annual recurring costs monthly.
- Benefit ramp is 0% in Months 1–2, 25% in Month 3, 50% in Months 4–6, 75% in
  Months 7–9, then 100% in Months 10–12. Years 2–3 hold steady-state benefits.
- Monthly NPV discounts each of 36 cash flows at annual discount rate / 12.
  IRR is solved from those same monthly flows; report unavailable if no finite
  rate root is found. Payback is the first month cumulative cash flow reaches
  zero. The 3-year ROI is (undiscounted benefits − costs) / costs.
- Sensitivity grid uses best / expected / worst cost cases crossed with
  optimistic / base / pessimistic benefits. Best is implementation −20% and
  infrastructure −30%; worst is implementation +40%, infrastructure +50%, and
  a two-month delay. Optimistic benefits are +30% with a two-month faster ramp;
  pessimistic benefits are −40% with a three-month slower ramp.

The helper returns the 12-month base cash flow, 3-year TCO, NPV, IRR, ROI,
payback, base/downside/upside cases, 3×3 sensitivity matrix, and breakeven
benefit percentage. Clearly state when a metric is unavailable, negative, or
outside the 12-month payback horizon. Flag negative IRR or payback over 24 months
as high risk. Keep intangible benefits qualitative and unpriced.

## Present and save

Present the inputs, formulas, ranges, base cash flow, three key cases,
sensitivity matrix, breakeven and up to five key assumptions/risks. Include
conservative, balanced, and aggressive interpretations of downside, base, and
upside results. Label estimates and identify which inputs are unknown. Include
the 3-year summary metrics from the calculation. Do not claim the values are
forecasts or guaranteed savings.

Do not write files by default. After the user explicitly requests saving and
authorizes the report contents, use the helper's guarded writer:

```sh
python3 <this-skill>/roi_calculator.py - --write --project-root <resolved-repository-root>
```

It writes `assessment/roi-model.md` and
`assessment/sensitivity-analysis.md` only under the existing shared client
assessment directory. It rejects symlinks, path escapes, absent client folders,
and either existing report; it never overwrites. If it refuses, report the exact
reason and ask the user what to do. Do not remove or replace existing reports.

After a successful write, report the base case and exact paths. To use the
numbers in a proposal, offer `$pitch-generator <client> --format proposal` only
if that workflow is installed in this session.
