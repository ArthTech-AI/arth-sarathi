# Operate the actual Arth Router from Codex

Read `references/arth-source.md` and `references/codex-runtime.md`. Preserve status,
summary, pools, calibrate and outcome operations, while using actual Codex routing
contracts and existing project registration. Do not run Claude to execute Codex tasks.

For observed administration run:

```text
python3 <this-skill>/scripts/router-operations.py --project <root> status
python3 <this-skill>/scripts/router-operations.py --project <root> summary
python3 <this-skill>/scripts/router-operations.py --project <root> pools
python3 <this-skill>/scripts/router-operations.py --project <root> catalog
```

The helper consumes `.arth/setup/router.json` registration with explicit environment
priority and shared token resolution. It reports actual service responses, not inferred
availability or capacity. Preserve authentication failures and unavailable endpoints as
such; do not report the static Claude ladder as a successful Codex fallback. Keep token
values out of output/files. Router status is not proof of an eligible executable model.

Summary preserves the source's override-rate and estimate-bias thresholds and explains
which observed pools/platforms they cover. Do not attribute aggregate Claude/API spend
to Codex seat usage. Catalog/pool entries must establish their actual supported harness,
platform and per-principal scope before suggesting a Codex route. Missing fields are
unknown. ChatGPT login is not proof of model access, quota, capacity or a dollar limit.

For calibrate, identify the actual Codex platform and user/pool first; compare observed
Codex rate-limit events with that pool's utilization. Do not ask about Claude limits
or apply Claude plan/capacity defaults. Seat accounting is a capacity proxy with zero
configured marginal cost; unknown utilization is not zero. Propose concrete policy
changes from observed evidence and retain the user's authorized scope; no speculative
capacity edits or automatic service restarts.

When routing/execution is explicitly requested, use the toolkit's actual `arthai codex
route` contract (inspect its help) with explicit eligible Codex model IDs and selected
chatgpt-seat/openai-api platform/principal. Read the installed `$router-setup` contract.
Never send the Claude-only arth-router.sh defaults, use sonnet/haiku/opus aliases, run
GLM through `claude -p`, guess a model, or fall back from a denied seat to API billing.
A non-Codex decision is incompatible, not permission to change harness.

For `/router outcome <id>`, submit observed actuals as JSON on stdin to `router-operations.py
outcome`. Required fields: decision_id, success boolean, tokens.input and tokens.output;
optional actual_cost_usd and overridden boolean. Obtain usage and result from the real
completed execution/verification. Unknown usage or cost is not a zero-valued measurement;
omit unknown optional cost, and leave outcome pending if required evidence is absent.
A CLI completed event alone is not task success. Submit once, record the acknowledged
response, and inspect state before retrying an ambiguous transport failure. Do not
claim per-spawn routing happened unless its actual decision and outcome were observed.
