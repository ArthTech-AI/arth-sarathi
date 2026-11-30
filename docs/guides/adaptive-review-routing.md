# Adaptive PR-review routing pilot

This pilot tests whether centralized budget, capacity and model policy improve on
PR #612's existing Arth Decisions reviewer choice. That choice (including Haiku skim) is the
baseline. Another Arth Decisions call is neither required nor made. It implements the router
feature-consumer boundary in the merged cross-repo design (#614).

The initial scope is the classic `/review-pr` toolkit code-reviewer spawn. Workflow
fan-out, substituted agents and explicit model overrides stay outside this pilot.
Default: off. Nothing is deployed or switched on by installing this change.

## Configuration

Install a router exposing `review-routing-v1` and this toolkit branch. Existing
Arth Decisions setup remains unchanged. Set in the toolkit process:

```sh
export ARTH_ROUTER_REVIEW_MODE=shadow
export ARTH_ROUTER_URL=http://localhost:8600
export ARTH_ROUTER_REVIEW_MODELS='{"haiku":"claude-haiku-4-5","sonnet":"claude-sonnet-5","opus":"claude-opus-4-8"}'
```

The example IDs must match the router catalog AND versions available to the
executor. Set `ARTH_ROUTER_REVIEW_PLATFORM` to the actual Claude Code execution
platform in that catalog; don't guess between a subscription seat and metered API.
Use the existing `ARTH_ROUTER_TOKEN` / `ARTH_PLATFORM_TOKEN` and `ARTH_ORG` setup.
Never place keys in the request or evidence file.

Resolve `/review-pr` Step 2-J first. Its chosen alias maps through
`ARTH_ROUTER_REVIEW_MODELS` to the baseline catalog ID. Pass only models that the
executor can actually run, and the actual platform, to `review-route`. The skill
contains the full call sequence. The existing Arth Decisions gate must already act; this
pilot never overrides its calibration lock or reinterprets shadow output.

The bridge sends a small structured request (no diff): baseline model, resolved
depth, gate decision IDs, flags, repo/PR/head review key, allowed models and pinned
Claude Code harness/platform. The router persists the request with its decision.
It imposes a catalog-quality floor at least as high as the baseline and preserves
normal tier, budget, context and caller constraints. Standard reviews also have a
0.85 catalog-prior floor; auth/blocker marks high risk, deep marks high complexity.
Catalog quality is a policy prior, not a measured probability of detecting defects.
A cheaper eligible choice is possible, not guaranteed; spend is not necessarily
lower than #612's existing baseline. In a catalog restricted to one Haiku,
one Sonnet and one Opus version on the same platform, the preserved baseline
floor typically permits the same model or an upgrade, not a cheaper tier. This
pilot therefore tests incremental policy/capacity value; cost reduction requires
additional eligible cheaper choices or independent evidence supporting a different
quality threshold. Do not roll it out merely because the integration works.

Responses acknowledge `review-routing-v1`; older servers are never trusted to
honor a field they silently ignored. The bridge validates candidate, harness,
platform and effort. An explicit denial stops an enforce spawn. Unavailable
service or incompatible response uses the existing local path; this pilot is not
a mandatory centralized governance boundary. Shadow only records the suggestion.
The bridge never switches provider accounts or assumes a model alias is a version
pin: if the executor cannot honor the version, don't activate enforce.

## Evidence and decision to proceed

The project-local `.claude/qa-knowledge/review-routing.jsonl` contains route,
execution, and later independent assessment events joined by `attempt_id`.
`review_key` identifies the same repo/PR/head across attempts. Record actual model,
platform and measured review costs (including retries), plus the attributed Arth Decisions
cost once. Unknown amounts stay null. Recording a completed review does not label
it successful or adequate. `review-assess` can attach a later human/held-out
assessment without rewriting the execution record. Repeated execution submissions
with the same ID are ignored (single-writer pilot log).

```sh
bash skills/_lib/arth-router.sh review-report --evidence .claude/qa-knowledge/review-routing.jsonl
```

The report separates shadow/enforce, suggestions/executions, known/unknown costs,
and assessed/unassessed quality. Cost per adequate review is shown only when every
execution in the cohort has costs and an assessment. It never computes a savings
claim from unmatched observations. These rows do not post `/outcome`: charging or
training against a suggested model in shadow would corrupt the router's ledger.
A later ingestion path must distinguish actual execution from policy suggestions.

Before enabling enforce, compare matched baseline and candidate reviews on frozen
PR heads with independent labels. Include auth/migrations and difficult defects,
record all retries and escalations, and agree a missed-blocker tolerance before
examining results. Reject the rollout if it misses that quality bound, frequently
falls back, cannot honor the selected model, or adds latency without useful choices.
Arth Decisions' own enforce requirements still apply; this pilot does not bypass them.

## Validation

Execution records optionally accept `--input-tokens`, `--output-tokens`,
`--cache-read-tokens`, and `--cache-write-tokens`. Supply `--telemetry-source`
identifying the execution receipt whenever any counter is provided. Separate
uncached input from cache counters; omit unknown counts rather than recording
zero. Counts must belong to the stated actual model/platform, not the shadow
suggestion. For mixed-model retries, omit aggregate counters until each model's
usage can be recorded separately. Reports show observed sums and observation
counts per counter, not complete account utilization. No `/outcome` call is made.

`python3 -m unittest discover -s tests/unit -p test_review_routing.py` runs the
no-network bridge tests; mechanical suite 76 includes them. Router-side tests
cover baseline floors, pins, denials, provenance and the no-extra-provider-call
contract. Live agent execution and independently assessed savings remain unproven.


## Pilot evidence (2026-09-19)

The offline screen exercised 72 synthetic combinations of grant, budget state,
review depth and flags using the current three Claude catalog models on one
metered platform. 32 were allowed and retained #612's baseline model; 40 were
denied; zero cheaper suggestions. This is a no-go for a default-on cost-saving
rollout with that candidate set, not evidence of review quality or actual savings.
The router repository includes `scripts/review_routing_screen.py` to reproduce it.

Two live synthetic inputs went through the existing toolkit wrapper in shadow:
a README typo produced `docs skim` (429ms provider latency), and a tenant-access
fix produced `bug deep ... auth` (298ms). Both returned the same pinned model version; prospective
enforce requirements derived locally from those answers yielded Haiku/medium
and Sonnet/high in isolated router stores, respectively. Decision IDs persisted.
Total wrapper-estimated Arth Decisions cost was $0.000112224 across two requests. No reviewer
model executed, no human quality label was collected, and no production mode was
changed. No credentials or raw provider logs are included in this PR.
