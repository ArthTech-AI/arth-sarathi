---
name: router
description: "Operate the Arth Router (live routing decision service): status, usage summary, pool calibration, override reporting. Usage: /router <status|summary|pools|calibrate|outcome>"
user-invocable: true
arguments: "<status|summary|pools|calibrate|outcome DECISION_ID>"
priority: 50
---

# Router

Operate the **Arth Router** — the live routing decision service that the
triage-router hook consults when `ARTH_ROUTER_URL` is set. Substantive prompts
get a routed decision (model/harness/platform + why + cost estimate) that is
plan/credit-aware and governed by budgets and tiers.

If `ARTH_ROUTER_URL` is not set or the service is unreachable, say so and point
the user at the setup steps at the bottom — do not guess numbers.

## Commands

### /router status
```bash
curl -s "$ARTH_ROUTER_URL/health"
```
Report version, catalog sizes, pool count, auth/audit flags. If unreachable,
report that the hook is falling back to the static routing ladder (by design).

### /router summary
```bash
curl -s "$ARTH_ROUTER_URL/usage/summary"
```
Present the JSON as a short readable digest. Call out the two kill-test
numbers explicitly:
- `override_rate` — **> 0.5 means the routing rules are wrong** (kill criterion)
- `mean_estimate_bias` vs `bias_slo` — **> 0.10 means the cost model needs fixing**
Plus total spend, decision/denial counts, and each pool's state + rationale.

### /router pools
```bash
curl -s "$ARTH_ROUTER_URL/policy/pools"
```
Show each capacity pool: kind, utilization, state (headroom/on_pace/tight/
exhausted), and the rationale string.

### /router calibrate
Guide the window-capacity calibration:
1. Ask whether the user recently hit a Claude rate limit.
2. Show current pool utilization (`/policy/pools`).
3. If they got rate-limited while the pool showed well under 100%, the
   `capacity_usd` estimate is too high — recommend lowering it in their policy
   file (default `~/.arthai/arth-router/policy.yaml`) and restarting the router.
   If they reach 100% without ever being limited, recommend raising it.

### /router outcome <decision_id>
Report actuals for a routed decision (closes the learning loop):
```bash
curl -s "$ARTH_ROUTER_URL/outcome" -H 'content-type: application/json' -d '{
  "decision_id": "<id>", "success": true, "actual_cost_usd": 0.0,
  "tokens": {"input": <in>, "output": <out>}, "overridden": false
}'
```
Set `"overridden": true` when the user chose differently from the router's
decision — overrides are the primary validation signal, not a failure.

### Per-spawn routing (automatic)

When `ARTH_ROUTER_URL` is set, `/goal`, `/implement`, and `/autopilot` also
consult the router automatically at agent-spawn time (via the shared
`arth-router.sh route` helper those skills ship with) and report per-lane
outcomes when lanes conclude — no manual step needed for those. `/router
outcome` remains the manual path for prompt-level decisions issued by the
triage fast path.

## GLM / zhipu-api routes

The router catalog can include GLM models served by the `zhipu-api` platform
(Z.ai's Anthropic-compatible endpoint — Claude Code drives GLM unmodified).
Execution rules when a decision says `platform: zhipu-api`:

- **One-time key setup** (personal credential, outside every repo):
  ```bash
  touch ~/.arthai/.env && chmod 600 ~/.arthai/.env
  echo 'GLM_API_KEY=<Z.ai key>' >> ~/.arthai/.env
  # optional override; defaults to https://api.z.ai/api/anthropic
  echo 'GLM_BASE_URL=<endpoint>' >> ~/.arthai/.env
  ```
- The triage-router fast path prints the exact spawn command when a GLM route
  arrives: the `ANTHROPIC_BASE_URL`/`ANTHROPIC_AUTH_TOKEN` pair is prefixed to
  **one** `claude -p` process and evaporates with it.
- **Never** set those two variables in `~/.zshrc`, `settings.json`, or any
  global scope — Z.ai answers Claude model names with GLM, so a global
  override silently mislabels every session (wrong model, corrupted outcomes).
- **Guard**: if `GLM_API_KEY` is missing, the fast path says so — execute on
  the best Claude alternative and report `"overridden": true` so the router
  learns the route was unusable.

## Setup (if not installed)

The router is a separate self-hosted service (the arth-router project; it is not
published yet) — see its `docs/usage-guide.md`.
Wiring into this toolkit = set `ARTH_ROUTER_URL` (and optionally `ARTH_ORG`)
in the environment; the triage-router hook picks it up automatically and falls
back to the static ladder whenever the service is down.
