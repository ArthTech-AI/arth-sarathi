# W1 Conformance Probe Results — 2026-08-17 (UTC)

Fireworks-only measurement run gating W2 (build-plan §3-W2: "the W1 tool-use
probe must pass per provider before W2 builds on it"). Run locally on
2026-08-16 22:39 PT / 2026-08-17 UTC with `scripts/provider-registry.sh probe`
(harness v1, `--max-context-tokens` default 32000). Raw probe JSONs live in
`~/.arthai/conformance/<provider>-2026-08-17.json` (not committed).

**Credential scope (truthfulness):** only `FIREWORKS_API_KEY` exists in
`~/.arthai/.env`. Every non-Fireworks API provider self-reported
`SKIPPED-no-credentials` — no fake passes. Local runtimes were live-checked:
Ollama (`:11434`) and LM Studio (`:1234`) both answered, but neither serves
the descriptor's model, so both report `FAIL-model-not-loaded` (also not a
fake pass). No key value appears in any output, log, or this file.

## Catalog drift (checked live against `GET /v1/models`, 2026-08-16)

The Fireworks serverless catalog has moved since the build plan was written:

| Requested | What the catalog actually serves | Descriptor shipped |
|---|---|---|
| DeepSeek V3-class chat | No V3 SKU. Current chat flagship `deepseek-v4-pro`, dated pin `deepseek-v4-pro-0813` (also `deepseek-v4-flash-0731`) | `deepseek-fireworks.yml` → `deepseek-v4-pro-0813` (dated pin as wire id) |
| qwen3-coder | **No qwen3-coder SKU at all.** Qwen chat SKUs: `qwen3p7-plus`, `qwen3p8-max` (no published serverless pricing), `qwen3p8-2p4t-a95b` | `qwen-fireworks.yml` → `qwen3p7-plus` (only priced SKU); file deliberately **not** named `qwen3-coder-fireworks.yml` — that name would mislabel the model |
| kimi-k2 | K2 family present as `kimi-k2p6` (general) and `kimi-k2p7-code` (code-tuned); `kimi-k3` also listed | `kimi-k2-fireworks.yml` → `kimi-k2p7-code` (execution lane is coding work) |
| glm | `glm-5p2` only (no 4.x remains) | `glm-fireworks.yml` → `glm-5p2` |

Pricing in the descriptors is Fireworks' **Standard** serverless tier from
docs.fireworks.ai/serverless/pricing. `prompt_caching: false` on all four —
Fireworks publishes a cached-input price, but caching is not verified as an
explicit API feature here (recorded as `cache_read` for cost math only).

## Verdict table — provider × six probes

Live Fireworks rows first, then locals, then the SKIPPED remainder.

| Provider | model probed | usage | tool_use_multiturn | system_prompt_under_load | context_window | model_id_report | streaming | admissible_for_execution |
|---|---|---|---|---|---|---|---|---|
| **deepseek-fireworks** | `deepseek-v4-pro-0813` | PASS | **PASS** | FAIL¹ | FAIL² | **PASS** (matches dated pin) | PASS | **yes** |
| **kimi-k2-fireworks** | `kimi-k2p7-code` | PASS | **PASS** | FAIL¹ | FAIL² | **PASS** (matches key) | PASS | **yes** |
| **qwen-fireworks** | `qwen3p7-plus` | PASS | **PASS** | FAIL¹ | FAIL² | **PASS** (matches key) | PASS | **yes** |
| **glm-fireworks** | `glm-5p2` | PASS | **FAIL³** | FAIL¹ | FAIL² | **PASS** (matches key) | PASS | **no** |
| qwen-ollama | `qwen2.5-coder:7b` | PASS⁵ | FAIL⁵ | FAIL¹ | FAIL⁵ | PASS⁵ | PASS⁵ | no |
| qwen-lmstudio | `qwen2.5-coder-7b-instruct` | PASS⁵ | **PASS⁵** | FAIL¹ | FAIL⁵ | PASS⁵ | PASS⁵ | **yes⁵** |
| deepseek | `deepseek-chat` | SKIPPED-no-credentials ×6 | — | — | — | — | — | no |
| glm | `glm-4.5` | SKIPPED-no-credentials ×6 | — | — | — | — | — | no |
| kimi | `kimi-k2` | SKIPPED-no-credentials ×6 | — | — | — | — | — | no |
| qwen-api | `qwen3-coder-plus` | SKIPPED-no-credentials ×6 | — | — | — | — | — | no |

Model ids abbreviated: Fireworks wire ids are `accounts/fireworks/models/<id>`.

## The two gate probes

**tool_use_multiturn (execution-lane eligibility):** 3 of 4 Fireworks
providers complete the full loop — well-formed `get_time` tool call with the
required arg on turn 1, text response after the `tool_result` on turn 2.
**deepseek-fireworks, kimi-k2-fireworks, and qwen-fireworks are
execution-lane eligible.** glm-fireworks fails on turn 2 — see finding 3.

**model_id_report (truthful dashboard labeling):** 4 of 4 PASS. Every
Fireworks response echoes exactly the requested model id.
deepseek-fireworks is the strongest signal: it verifies against a **dated
pin** (`deepseek-v4-pro-0813`), proving no silent substitution. The other
three verify key-match; no dated variants exist in the catalog to pin
against. The dashboard can label all four truthfully.

## Root-cause findings (evidence, not guesses)

1. **`system_prompt_under_load` FAIL (HTTP 400, all 4 providers) is a
   harness defect, not a provider defect.** `_build_system_prompt_body` in
   `scripts/lib/provider_registry.py` sends the Anthropic-style top-level
   `"system"` field regardless of wire. Fireworks (strict openai-compatible)
   rejects it: `"Extra inputs are not permitted, field: 'system'"`.
   Verified manually: the same request with a `{"role":"system"}` message
   returns 200. **No openai-compatible provider can ever pass this probe as
   coded** — the probe needs a wire-aware body builder. Tracked as a
   follow-up harness fix; deliberately not bundled into this measurement PR.

2. **`context_window` FAIL (all 4 providers) is a reasoning-budget
   artifact.** These Fireworks-hosted models emit chain-of-thought in-band
   (into `content`, e.g. "Thinking Process:\n1. …") or out-of-band
   (`reasoning_content`). The probe caps `max_tokens: 32`, which the
   preamble exhausts before the sentinel can be echoed. The context depth
   itself (~8K tokens at the 32000 cap) is far below these models' 262K–1M
   windows; the FAIL measures the probe's output budget, not the window.

3. **glm-fireworks `tool_use_multiturn` FAIL is the same reasoning-budget
   interaction, measured precisely:** turn 1 completes correctly
   (`finish_reason: tool_calls`, well-formed call). Turn 2 returns
   `finish_reason: length` with 663 chars of `reasoning_content` and an
   **empty `content`** — the probe's fixed `max_tokens: 200` is consumed by
   out-of-band reasoning before any text. Under harness v1 the FAIL stands
   (the harness genuinely cannot confirm the lane), so glm-fireworks is
   **not** admissible until the harness grows a reasoning-aware budget;
   expect this verdict to flip on a re-probe after that fix.

4. **Local runtimes are reachable but not serving the pinned models.**
   Ollama serves only `nomic-embed-text:latest`; LM Studio serves
   `qwen/qwen3.6-27b` and `qwen/qwen3-4b` (different ids than the
   descriptors). `FAIL-model-not-loaded` is the correct truthful verdict —
   pull/load the pinned models and re-probe to get live rows.

5. **Re-probe addendum (local runtimes, same day):** after pulling
   `qwen2.5-coder:7b` into Ollama and loading
   `qwen2.5-coder-7b-instruct` into LM Studio (indexed from
   lmstudio-community GGUF Q4_K_M; the stock `lms get` downloader stalled at
   ~150 KB/s and timed out twice — direct fetch ran at 32 MB/s), both rows
   went live and the initial `FAIL-model-not-loaded` verdicts were replaced:
   - **qwen-lmstudio: tool_use_multiturn PASS → admissible.** usage,
     model_id_report, streaming also PASS.
   - **qwen-ollama: tool_use_multiturn FAIL at turn 1** — the same model
     class emits a well-formed tool call under LM Studio but not under
     Ollama, so this measures the runtime's tool-call handling, not just
     the model. Not admissible.
   - Both fail `system_prompt_under_load` via finding 1 (the lenient local
     servers ignore the misplaced top-level `system` field instead of
     400ing) and `context_window` via prefill limits on local hardware
     (~8K-token prompt exceeds the probe's 30s HTTP timeout; LM Studio at
     its default 4096 load context returns HTTP 400 instead — reloading
     with `--context-length 32768` converts the 400 into the same timeout).

## W2 gate verdict

> **Superseded for the Fireworks rows** — the harness defects in findings
> 1–3 are fixed and all four Fireworks providers re-probed 6/6 PASS. See
> the re-probe addendum at the end of this file.

Per build-plan §3-W2, the gate is per-provider tool-use:

- **PASS the gate:** deepseek-fireworks, kimi-k2-fireworks, qwen-fireworks,
  and (after the finding-5 re-probe) **qwen-lmstudio** — W2 mixed-execution
  work may build on these four.
- **BLOCKED:** glm-fireworks (harness budget artifact, finding 3);
  qwen-ollama (turn-1 tool call malformed under Ollama, finding 5); all
  first-party API providers (no credentials — unmeasured, not failed).

Re-run command (per provider): `bash scripts/provider-registry.sh probe <name>`.

## Re-probe addendum — 2026-08-17 ~06:09–06:15 UTC (post-harness-fix)

The two harness defects behind findings 1–3 are fixed in
`scripts/lib/provider_registry.py` (same branch as this addendum):

1. **Wire-aware system prompt** — `_build_system_prompt_body` now sends a
   `{"role": "system"}` message on `wire: openai-compatible` instead of the
   Anthropic-style top-level `"system"` field that Fireworks 400s on.
2. **Reasoning-safe budgets + extraction** — the three text-answer probes
   (`tool_use_multiturn`, `system_prompt_under_load`, `context_window`) now
   send `max_tokens: 2048` (`REASONING_SAFE_MAX_TOKENS`) instead of
   200/16/32, so reasoning bursts no longer end runs at
   `finish_reason: length` with empty content. Extraction is
   reasoning-aware: in-band `<think>…</think>` blocks are stripped from
   visible text, and a sentinel echoed only in `reasoning_content` /
   thinking blocks still counts as context-window recall (the probe
   measures the window, not answer formatting).

All four Fireworks providers were re-probed live (same key, same models,
same `--max-context-tokens 32000` ⇒ same ~8K-token test depth):

| Provider | usage | tool_use_multiturn | system_prompt_under_load | context_window | model_id_report | streaming | admissible_for_execution |
|---|---|---|---|---|---|---|---|
| **deepseek-fireworks** | PASS | PASS | PASS | PASS | PASS | PASS | **yes** |
| **kimi-k2-fireworks** | PASS | PASS | PASS | PASS | PASS | PASS | **yes** |
| **qwen-fireworks** | PASS | PASS | PASS | PASS | PASS | PASS | **yes** |
| **glm-fireworks** | PASS | **PASS** (was FAIL³) | PASS | PASS⁵ | PASS | PASS | **yes** (was no) |

⁵ glm-5p2 recalled the sentinel inside `reasoning_content` (recorded as
"sentinel recalled (in reasoning content)"); the other three echoed it in
visible text.

Every FAIL¹ (system prompt, harness wire defect) and FAIL² (context window,
budget artifact) flipped to PASS, confirming both were harness defects, not
provider defects. Finding 3's prediction held: glm-fireworks
`tool_use_multiturn` flipped to PASS under the reasoning-safe budget.

**Updated W2 gate verdict:** all four Fireworks providers —
deepseek-fireworks, kimi-k2-fireworks, qwen-fireworks, **and
glm-fireworks** — now pass the per-provider tool-use gate and are
execution-lane eligible. The local-runtime and no-credential rows are
unchanged (unmeasured, not failed).
