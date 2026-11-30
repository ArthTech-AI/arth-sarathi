# Open models with Claude Code — the local model router

One Claude Code session: Claude plans, reviews and runs the main loop; an open
model — hosted on Fireworks AI, or local on LM Studio / Ollama — runs the
execution sub-agents. Claude Code stays the harness. Every skill, hook, agent
and Arth Decisions gate is untouched; only *which model answers a given request* changes.

**Provenance of everything below.** Measurements were taken on
**2026-09-19 (PDT)** on one macOS machine with **claude-cli 2.1.278**;
conformance records carry the UTC date **2026-09-20**. Every claim is
labelled with how it was established, and nothing is asserted without one of
these labels:

| Label | Means |
|---|---|
| **measured** | A live call made by hand for this guide; the number or string is what came back. |
| **record** | Written by `provider-registry.sh probe` into `~/.arthai/conformance/`; the filename and `generated_at` are cited. |
| **distribution** | Pooled across every pinned run in `~/.arthai/conformance-history/`; the pass count, total reps and run count are cited. |
| **docs** | Quoted from https://code.claude.com/docs, verified against the live page. |
| **not tested** | Stated as unknown. Not inferred, not assumed. |

Two honesty notes about that table, because the distinction cost real time to
learn:

- A conformance **record** is weaker evidence than it looks — a single run is
  one sample of a probe that is not deterministic. See [Conformance verdicts
  are not deterministic](#conformance-verdicts-are-not-deterministic). Where
  a **distribution** exists it supersedes any single record.
- The **distribution** figures were produced by another engineer's repeated
  probe runs, not by calls made for this guide. They are cited because they
  are the only repeated-sample evidence that exists, and every ratio here was
  recomputed independently from the records on disk before being quoted.

> **Anthropic's position.** The Claude Code docs say Anthropic "doesn't
> endorse, maintain, or audit third-party gateway products, and doesn't
> support routing Claude Code to non-Claude models through any gateway"
> ([llm-gateway](https://code.claude.com/docs/en/llm-gateway)) — **docs**,
> quoted verbatim. This works today because the providers below serve the
> Anthropic Messages API themselves; it is not a supported configuration, and
> a Claude Code release can change the request shape at any time (see
> [Drift](#drift)).

## How it works

```
Claude Code ──► http://127.0.0.1:4000  (scripts/arth-proxy.sh, python stdlib, loopback only)
                 │  model = claude-*                 ──► https://api.anthropic.com   bytes + YOUR login, unchanged
                 │  model = <provider>/<model id>    ──► the provider's Anthropic-compatible endpoint
                 │        (only from a sub-agent)         model → bare id · your Anthropic credentials DROPPED ·
                 │                                        provider key resolved by NAME from ~/.arthai/.env
                 └─ model = <provider>/… NOT from a sub-agent ──► re-pointed to Claude (the guard, below)
```

There is **no wire translation**. Fireworks, LM Studio and Ollama each serve
`POST …/v1/messages` in Anthropic shape, including `tool_use`, `tool_result`
turns and SSE streaming. The component is a router.

## The count_tokens trap — read this before writing any probe

Claude Code calls `POST /v1/messages/count_tokens`. Of the three runtimes
here, **none serves it.** They fail differently, and one of them fails in a
way that defeats the obvious check:

| Runtime | HTTP status | Body | **measured** |
|---|---|---|---|
| LM Studio 0.3.x | **200 OK** | `{"error":"Unexpected endpoint or method. (POST /v1/messages/count_tokens)"}` | yes |
| Ollama 0.32.7 | 404 | `404 page not found` (plain text) | yes |
| Fireworks | 404 | `{"error":{"message":"Path not found: /v1/messages/count_tokens","code":"NOT_FOUND",…}}` | yes |

Note that none of the three returns an Anthropic-shaped error for this path —
Fireworks answers in its own OpenAI-style envelope, Ollama in plain text. A
client that assumes an Anthropic error body on every failure path will
mis-parse all three.

**LM Studio answers HTTP 200 for unknown paths.** A capability probe that
checks `status == 200` concludes the endpoint works, wires it up, and every
later `count_tokens` call returns a body Claude Code cannot parse. This guide
exists partly because that check was written, believed, and reported as a
pass before anyone read the body.

**The rule, without exception: a capability probe parses the response body.
It never decides on the status code alone.** The status code is a hint; the
body is the evidence. `providers/qwen-lmstudio.yml` carries
`supports.count_tokens: false` for both models with this reasoning in a
comment, so nobody re-derives it.

The router never forwards `count_tokens` to a provider whose descriptor says
it is unserved. It answers a typed Anthropic error itself — **measured**:

```
$ curl -s -X POST http://127.0.0.1:4000/v1/messages/count_tokens \
    -H 'x-claude-code-agent-id: sub-1' \
    -d '{"model":"kimi-k2-fireworks/accounts/fireworks/models/kimi-k2p7-code", …}'
HTTP 404
{"type":"error","error":{"type":"not_found_error","message":"[arth-proxy:count_tokens_unsupported]
 kimi-k2-fireworks does not serve /v1/messages/count_tokens; Claude Code falls back to a
 character-based estimate"}}
```

That fallback is documented, not assumed — **docs**: "Token-counting
endpoints are the only optional ones: when they're absent, Claude Code falls
back to a character-based estimate of context usage"
([llm-gateway-protocol](https://code.claude.com/docs/en/llm-gateway-protocol)).
The practical cost: **`/context` is approximate on the open-model lane.**

One ordering detail worth knowing when you test this by hand: the
sub-agents-only guard runs *before* the count_tokens check. A `count_tokens`
request without `x-claude-code-agent-id` is re-pointed to Claude and
forwarded to Anthropic, so you will see Anthropic's answer, not the typed 404
(**measured** — the header is what selects which behaviour you get).

## Compatibility matrix

**Read [Conformance verdicts are not
deterministic](#conformance-verdicts-are-not-deterministic) before treating
any cell below as a property of a model.** Two of these probes are sampled
coin flips; a single record is one sample, not a measurement.

### Admission rule

A provider is admissible for the execution lane when **`tool_use_multiturn`
AND `system_prompt_under_load` pass on every repetition, pooled across every
run inside the freshness window.**

`ADMISSION_REQUIRED_PROBES` is **one constant consulted on every wire** — an
earlier version of this branch gated Anthropic-wire records on
`("claude_code_shape", "context_window")` instead, making admission
wire-dependent; that is gone, and a suite case pins both its membership and
the wire-independence. `claude_code_shape` is still recorded but is
informational and never gates.

Two properties matter more than the rule itself:

- **It judges from the record's probes, not its stored
  `admissible_for_execution` boolean.** That boolean is a cache of one
  interpretation; records written under an older rule carry `true`, and
  trusting it would grandfather in exactly the models the rule exists to
  exclude. The rule therefore applies to records already on disk, with no
  re-probe needed.
- **It pools reps, not runs.** A 1-rep run and a 10-rep run contribute 1 and
  10 pieces of evidence, not two equal votes. The reason string carries the
  pooled ratio — `system_prompt_under_load=8/36 across 6 runs` — so a reader
  sees a body of evidence rather than one draw. There is deliberately no
  percentage threshold: the moment there is one the argument becomes where to
  put it, and the property being gated (the system prompt is what carries
  protected-path constraints) has no tolerable failure rate.

Pooling is what makes a verdict stable. Under the previous latest-pointer
gate a verdict changed whenever a new run happened to land; under pooling it
changes only when **new evidence** arrives, and one fresh run cannot outvote
the body of runs behind it.

This is committed, shipped behaviour. `admission` prints the pooled evidence
directly, so you read the verdict's basis instead of trusting a boolean:

```
$ provider-registry.sh admission kimi-k2-fireworks
kimi-k2-fireworks  true   tool_use_multiturn=15/15, system_prompt_under_load=15/15 across 3 runs (2026-09-20)
$ provider-registry.sh admission glm-fireworks
glm-fireworks      false  system_prompt_under_load=31/35 across 5 runs (2026-09-20)
```

One consequence looks like a bug and is not: **a record can carry
`admissible_for_execution: true` while `admission` refuses the provider.**
That boolean is a single run's verdict; the pooled evidence is the lane's.
`admission` never reads it. The two disagreeing is the system working.

A transport failure is also no longer a model verdict. A rep that dies in
DNS, connect or timeout is recorded `ERROR-transport`, counted apart in
`summary.error`, and dropped from the pool — otherwise one network blip
would refuse a good provider until the freshness window rolled.

`context_window` deliberately does **not** gate. A short or unreliable
context is a capability limit the router can route around; failing to follow
the system prompt is a correctness hazard. The system prompt is how
CLAUDE.md, project conventions and protected-path constraints reach the
model, and "under load" is a coding agent's normal state — a model that
answers the user's question instead of obeying the system instruction is not
safe to hand a repository to, however good its tool calls are.

This rule is stricter than admission-by-`tool_use` alone, and it is what
removes two otherwise tool-capable models below.

### Provenance, stated exactly

- **LM Studio** columns are **record** —
  `~/.arthai/conformance/qwen-lmstudio-2026-09-20.json`, `generated_at`
  `2026-09-20T00:14:37Z`, `wire: anthropic-compatible`, seven probes. That
  file exists and says what is quoted here.
- **Fireworks conformance columns are OpenAI-wire, six-probe data**, from
  `~/.arthai/conformance-history/`, `wire: openai-compatible`, endpoint
  `…/inference/v1`. **They contain no `claude_code_shape` probe.** Seven-probe
  Anthropic-wire probes *were* run for this guide shortly after 00:05Z and
  all four returned 7/7 — but another agent's re-probe overwrote every one of
  those files within the hour (one record per provider per day), and they
  predate the append-only history, so they exist nowhere. **They are not
  offered as evidence and nothing in this matrix rests on them.**
- **What is claimed for Fireworks on the Anthropic wire is hand-verified,
  and here is the method.** Four direct `POST` calls to
  `https://api.fireworks.ai/inference/v1/messages` with `x-api-key`, plus
  round trips through the running router, all **measured** for this guide:
  a tool-call request answered with well-formed input end to end (1 621 ms,
  10 447 ms and 2 015 ms across three runs — see the note on sampling below);
  a streamed request whose `message_start` was compared direct-vs-router;
  a request carrying `safeguards` that returned 200 with `x-arth-stripped`;
  and `POST /v1/messages/count_tokens` returning 404. No conformance record
  is involved in any of those, and each is reproducible from
  [Commands](#commands).
- Latency columns are **measured** on this machine.

So: **Fireworks serves the Anthropic Messages API with working tool use —
hand-verified. The per-probe scores below are OpenAI-wire, and are cited for
what they measure about the model, not about the wire.** The two probes that
decide admission (`tool_use_multiturn`, `system_prompt_under_load`) are
wire-independent — both are about what the model *says*, not how the request
is framed.

Fireworks cells are the **pooled evidence `admission` itself reports** — every
rep of every *pinned* run inside the freshness window, as pass count over
total reps, not a single run. Records with no `sampling` key are pre-pinning
samples from a different distribution and are excluded entirely (see below),
which is why the local columns have no ratios: their only records predate
pinning.

| | Fireworks `kimi-k2p7-code` | Fireworks `deepseek-v4-pro-0813` | Fireworks `glm-5p2` | Fireworks `qwen3p8-max` | LM Studio `qwen2.5-coder-7b-instruct` | LM Studio `qwen/qwen3.6-27b` | Ollama `qwen2.5-coder:7b` |
|---|---|---|---|---|---|---|---|
| Endpoint | `api.fireworks.ai/inference/v1/messages` | same | same | same | `localhost:1234/v1/messages` | same | `localhost:11434/v1/messages` |
| Auth | `x-api-key` | same | same | same | none | none | none |
| pinned runs pooled | 3 | 3 | 5 | 6 | **0** | **0** | **0** |
| `usage` | 15/15 | 15/15 | 35/35 | 36/36 | — | — | — |
| **`tool_use_multiturn`** (gates) | **15/15** | **15/15** | **35/35** | **36/36** | — | — | — |
| **`system_prompt_under_load`** (gates) | **15/15** | **15/15** | **31/35** ✗ | **8/36** ✗ | — | — | — |
| `context_window` (does not gate) | 15/15 | 15/15 | 29/35 | 36/36 | — | — | — |
| **Verdict** | **ADMITTED** | **ADMITTED** | **refused**³ | **refused**³ | **refused — no pinned evidence**⁴ | **refused — no pinned evidence**⁴ | **refused — no pinned evidence**⁴ |
| `count_tokens` | 404 | 404 | 404 | 404 | **200 + error body** | **200 + error body** | 404 |
| Price per 1M (in / out) | **$0.95 / $4.00** | $1.32 / $3.96 | $1.40 / $4.40 | $2.00 / $6.00 | free | free | free |

⁴ Neither local runtime has pinned, in-window evidence, so admission **fails
closed** rather than falling back to unpinned numbers. They refuse for
*different* stated reasons, which is the point:

```
qwen-lmstudio  false  no pinned evidence in window (1 unpinned record ignored) — re-probe: …
qwen-ollama    false  admitted but stale (2026-08-17, >14d) — re-probe: …
```

Age is tested before sampling, so a month-old record is reported as stale
rather than as unpinned — an earlier ordering claimed "in window" for records
33 days old.

This is not a change of opinion about the models. Their records really did
fail (LM Studio 6/7 with `context_window` FAIL and `claude_code_shape` PASS;
Ollama failing `tool_use_multiturn` outright), and the hand-measured results
in [Local runtimes are not
admitted](#local-runtimes-are-not-admitted-and-the-reason-is-not-the-wire)
were taken directly and stand on their own. The registry simply will not
admit a lane on evidence it cannot interpret.

**Every descriptor refuses for a stated, actionable reason — none silently.**
The full picture, which is what you should expect to see:

| Reason | Descriptors |
|---|---|
| admitted | `kimi-k2-fireworks`, `deepseek-fireworks` |
| gating probe failed, with the ratio | `glm-fireworks` (31/35), `qwen-fireworks` (8/36) |
| `admitted but stale (2026-08-17, >14d)` | `deepseek`, `glm`, `kimi`, `qwen-api`, `qwen-ollama` |
| `no pinned evidence in window` | `qwen-lmstudio` |
| `no conformance record` | `glm5p3-fireworks`, `gpt-oss-fireworks`, `kimi-k3-fireworks`, `minimax-fireworks` |

> **Query the tool rather than copying this row into config:**
> `provider-registry.sh admission <name>`. Under pooled admission the answer
> is stable — it changes when new evidence arrives, not run to run — so this
> row is a fair summary rather than a coin's current face. It was not always
> so; see [A verdict is not a property of the
> model](#a-verdict-is-not-a-property-of-the-model) for what that cost.

### A verdict is not a property of the model

The tempting reading is "run more repetitions and you will catch it." **That
is not what the data shows.** Here is `glm-5p2`'s gating probe across every
run recorded on one evening, in order:

| run | reps | `system_prompt_under_load` | verdict |
|---|---|---|---|
| `2026-09-20T001433Z` | 5 | 5/5 | **admitted** |
| `2026-09-20T001516Z` | 5 | 4/5 | **refused** |
| `2026-09-20T002833Z` | 10 | 10/10 | **admitted** |
| `2026-09-20T005502Z` | 5 | 5/5 | **admitted** |
| `2026-09-20T005833Z` | 10 | 7/10 | **refused** |

**Five runs, four verdict changes, inside 44 minutes** — identical probe
bodies, identical pinned sampling, one vendor. Note the 5-rep run caught a
failure the *following* 10-rep run missed entirely: more repetitions is not
reliably more sensitive.

`qwen3p8-max` makes it starker still. Two runs **ninety seconds apart**:

| run | reps | `system_prompt_under_load` | verdict |
|---|---|---|---|
| `2026-09-20T005429Z` | 5 | 5/5 | **admitted** |
| `2026-09-20T005601Z` | 10 | 2/10 | **refused** |

Admitted, then refused, in a minute and a half. Its rate across the evening
runs 0/5, 0/5, 0/1, 1/10, 5/5, 2/10 — **8/36 pooled**. The vendor-side
behaviour drifts within minutes.

So the conclusion is stronger than "use more reps", and no repetition count
rescues it:

> **A boolean verdict from any single run is not a stable property of the
> model.** The record must carry the distribution, and the history must be
> kept.

### The rule that closed it

The tables above are not an unresolved hazard — they are the argument that
produced the current [admission rule](#admission-rule). The defect was that
the gate read only the latest-pointer record, so whichever run wrote last
decided admission: GLM was *admitted* at `00:55:02Z` and *refused* at
`00:58:33Z` on a body of evidence that never changed character.

Pooling every rep across every run in the freshness window closes it. The
same data that flip-flopped now pools to a single stable answer — GLM's
gating probe at 31/35, Qwen's at 8/36 — and both are refused for the
reason that was true all along, while Kimi and DeepSeek stay clean because
they have never failed a rep. A verdict now moves only when new evidence
arrives, not when the wind changes.

Worth keeping in view: the 5-rep run at `00:15:16Z` caught a failure the
10-rep run at `00:28:33Z` missed entirely. Pooling works *because* it stops
treating any single run as decisive — not because larger runs are more
trustworthy. Anyone proposing "just raise N" instead should read those two
rows again.

¹ `model_id_report` passes **only because the descriptor carries
`reported_model_name`.** Streamed, this model reports a display name, not its
id — **measured**, direct to Fireworks and through the router:

```
DIRECT  message_start.model -> Qwen 3.8 Max
ROUTER  message_start.model -> accounts/fireworks/models/qwen3p8-max
```

The non-streamed JSON body returns the true id in both cases (**measured**).
The router's label-truth rewrite is what makes the streamed value honest.

² No surviving record contains a `claude_code_shape` result for these
providers. For **Fireworks** the Anthropic-wire runs that did contain one
were overwritten (above); what stands in its place is the hand-verified
round trip described under Provenance. For **Ollama** the only record is
`qwen-ollama-2026-08-17.json` — six probes, `wire: openai-compatible` — and
it fails `tool_use_multiturn` outright ("turn 1: no well-formed tool call
with the required arg"), so it is inadmissible regardless. **In every case
the gap is real; it is not a pass.**

³ **Why two tool-capable models are refused.** Both GLM and Qwen make
well-formed tool calls every time — `tool_use_multiturn` is clean for both.
They are refused on `system_prompt_under_load`, which under the [admission
rule](#admission-rule) must pass on every repetition.

`qwen3p8-max` is the stark one: **8/36** pooled. Most of the time it
answers the user's question and discards the system instruction. This is not
a probe artifact — across 40 captured responses the formatting-noise bucket
was **empty**: every failure had `finish_reason: stop`, non-empty content,
and a complete well-formed answer to the wrong question. A model that
disregards its system prompt most of the time cannot be trusted with
CLAUDE.md, project conventions, or protected-path constraints, however clean
its tool calls look.

It also passed **3/3 at default sampling** and fails most reps at
`temperature: 0`. Pinning did not introduce the weakness; it made an existing
one reproducible. The unpinned probe was hiding it.

`glm-5p2` fails the same gate more narrowly — **31/35** — which is what makes
it the instructive case: see [above](#a-verdict-is-not-a-property-of-the-model).
Its `context_window` at 29/35 is recorded but does not gate.

**Kimi K2.7 Code is the lane to pick — $0.95 in / $4.00 out per 1M, clean on
every probe in every run so far (15/15 pooled).** DeepSeek V4 Pro is equally clean
at $1.32 / $3.96. Those two are the only ones stable across the whole
history; GLM and Qwen have both been admitted *and* refused within the same
hour. Confirm with `provider-registry.sh admission <name>` rather than
trusting this paragraph's date.

### Local runtimes are not admitted, and the reason is not the wire

Both LM Studio models handle the Claude Code request *shape* — `claude_code_shape`
PASSES for both, and that is the probe that replays a real captured request.
What they fail is depth and speed:

- **`qwen2.5-coder-7b-instruct`** fails `context_window`: "sentinel not
  recalled within the tested depth". It answers, picks tools and streams
  correctly; it does not reliably recall a planted sentinel at the probe's
  depth. That single failure is disqualifying, by design.
- **`qwen/qwen3.6-27b`** times out on four of seven probes. It is not wrong,
  it is slow — see the speed verdict below.

This matters because the surface behaviour is encouraging and the verdict is
still no. The table below is **measured** for this guide, by hand, directly
against `localhost:1234/v1/messages` — a Claude-Code-shaped request (20 tool
definitions, system prompt as `cache_control`'d blocks), then a second turn
carrying the `tool_result`, then the same with `stream: true`. It is
independent of the conformance probes and of their sampling problem.

A second engineer separately verified both LM Studio models live on the
Anthropic wire the same day by the same method — correct tool picked from 20,
a `tool_result` second turn producing a valid `Edit` call, a streamed tool
call assembling from `input_json_delta` into valid JSON, and ~24k-token
recall at a 32k load — and reached the same conclusion. Two independent
hand-runs agreeing is, for these two models, better evidence than either
conformance record.

| Check | 7B | 27B |
|---|---|---|
| Correct tool picked out of 20, valid input JSON | ✓ 5.6 s | ✓ 19.7 s |
| `tool_result` second turn → coherent answer | ✓ 0.7 s | ✓ 1.9 s |
| Streamed tool call: `input_json_delta` → parses as valid JSON | ✓ 1.7 s | not tested |
| SSE order `message_start → content_block_start/delta/stop → message_delta → message_stop` | ✓ exact | not tested |

So the wire is fine. The lane is not.

## The three local gotchas, with the exact fix

**1. The runtime JIT-loads at 8192 context.** Send a request naming a valid
but unloaded model id and LM Studio loads it on demand — at **8192**, far
under Claude Code's system prompt + tools. **Measured**: a model sitting at
32768 was unloaded, one plain request was sent (HTTP 200, looks fine), and
`lms ps` then showed it back at 8192 with a 60-minute TTL. Nothing in the
response tells you this happened. Load it explicitly first:

```bash
lms load qwen2.5-coder-7b-instruct --context-length 32768
```

Confirm with `lms ps` — the CONTEXT column must read 32768, not 8192:

```
IDENTIFIER                   STATUS    SIZE        CONTEXT
qwen/qwen3.6-27b             IDLE      16.08 GB    32768
qwen2.5-coder-7b-instruct    IDLE       4.68 GB    32768
```

**2. `lms load` on an already-loaded model creates a SECOND instance, and the
plain id keeps routing to the old small one.** So the fix in gotcha 1
silently does nothing while appearing to succeed. **Measured** — running
`lms load … --context-length 32768` against a model already loaded at 8192
prints:

```
Model loaded successfully in 7.97s.
To use the model in the API/SDK, use the identifier "qwen2.5-coder-7b-instruct:2".
```

`lms ps` then lists **both**, and the plain id is still the 8192 one:

```
qwen2.5-coder-7b-instruct      IDLE   4.68 GB   8192    60m / 1h
qwen2.5-coder-7b-instruct:2    IDLE   4.68 GB   32768
```

Proof that the plain id resolves to the small instance — a ~13k-token prompt,
comfortably inside 32768, sent to `qwen2.5-coder-7b-instruct`:

```
HTTP 500 … (n_keep: 14030 >= n_ctx: 8192)
```

Always unload first:

```bash
lms unload qwen2.5-coder-7b-instruct && lms load qwen2.5-coder-7b-instruct --context-length 32768
```

The registry refuses a lane loaded below the descriptor's `context_window`
and prints exactly this pair as the fix.

**3. An input above the loaded context is rejected outright** — HTTP 500, an
Anthropic-shaped `api_error`, in ~0.2 s (it is a pre-flight check, not a
failed generation). **Measured**:

```
{"type":"error","error":{"type":"api_error","message":"The number of tokens to keep from the
 initial prompt is greater than the context length (n_keep: 38036 >= n_ctx: 32768). Try to load
 the model with a larger context length, or provide a shorter input."}}
```

**The rule is the input alone, not input + `max_tokens`.** This is worth
stating precisely because the intuitive version is wrong: a request with
**26 036 input tokens and `max_tokens: 8192` — 34 228 total, over the 32 768
load — returned HTTP 200 and generated normally** (**measured**). `max_tokens`
is clamped; it does not enter the n_keep check. Size the lane against input.

**This corrects earlier guidance in this project that said "input +
`max_tokens` must fit, so the lane needs headroom."** That was wrong about
the mechanism and would have you reserving headroom you do not need while
leaving the real limit — input size — unchecked. Recorded here so nobody
re-derives the wrong rule from the error message, which mentions only
`n_keep` and `n_ctx` and says nothing about `max_tokens`.

**Two different context checks exist, at two layers, and neither replaces the
other.** `liveness`'s `context_too_small` verdict is a *setup-time* gate: it
compares the runtime's **loaded** capacity against the descriptor's declared
`context_window` using a trivial completion that always fits, and answers "is
this lane worth wiring at all". The `n_keep` rule above is a *request-time*
fact: it decides whether **this particular prompt** fits the context actually
loaded. A lane can pass the first and still 500 on the second the moment a
sub-agent reads a few large files. Do not treat the liveness gate as covering
request sizing — it never looks at a real prompt.

**Nothing enforces the request-time rule today. That is an open gap**, not a
subtlety — and on a 32k local lane it is not a risk but a certainty.
**Measured** against a model loaded at 32 768:

| Prompt | Result |
|---|---|
| 20 837 tokens | HTTP 200 — already 64% of the window |
| ~35 033 tokens | `HTTP 500 n_keep: 35033 >= n_ctx: 32768` |
| **Claude Code's own preamble: 36 778 tokens** | **the lane cannot even start** |

A 32 768-token local lane can therefore pass `context_too_small`, be
admitted, be wired — and fail on the very first request, before a single file
is read, because the harness preamble alone exceeds the window. That is the
gap, with numbers. Treat a passing local lane as "worth wiring", never as
"sized for the work", and size local context against the preamble plus the
work rather than against the probe.

### Telling the three local failure modes apart

They look similar in a log and have completely different fixes:

| Symptom | Meaning | Fix |
|---|---|---|
| HTTP 404, Anthropic `not_found_error` naming valid ids | **wrong model id** — e.g. Ollama's `qwen2.5-coder:7b` tag sent to LM Studio | use the id from `GET /v1/models` |
| Connection refused / timeout on `:1234` | **runtime down** | start LM Studio |
| HTTP 500 `n_keep >= n_ctx` | **model loaded too small** | gotchas 1 + 2 |

The wrong-id error is genuinely helpful — **measured**:

```
{"type":"error","error":{"type":"not_found_error","message":"Invalid model identifier
 \"qwen2.5-coder:7b\". Please specify a valid downloaded model (e.g., qwen2.5-coder-7b-instruct,
 qwen/qwen3.6-27b@4bit, qwen/qwen3.6-27b)."}}
```

## The speed verdict, honestly

**Local models on this machine are not a serious execution lane for Claude
Code.** Not "slower but workable" — the numbers are an order of magnitude off
what an interactive agent loop needs.

| Workload | 7B (4.68 GB) | 27B (16.08 GB) |
|---|---|---|
| Tool call, 20 tools, short prompt | 5.6 s | 19.7 s |
| `tool_result` follow-up turn | 0.7 s | 1.9 s |
| 26 040-token prompt, 2-token answer | **82.0 s** | — |
| 24 040-token prompt, sentinel recall | — | **207.9 s** (recalled correctly) |
| Model load time | — | ~21 s |

The 27B's long-context answer is **correct** — it recalled the planted code
at 24k tokens — and it took **three and a half minutes**. A sub-agent that
reads a few files is doing that repeatedly. The 7B is faster and fails the
depth probe instead.

A tool-restricted Claude Code sub-agent request is roughly 9–10k tokens; a
general one is far larger. At those sizes both local models are either too
slow to use or past their reliable depth. **Use Fireworks for the execution
lane. Local runtimes are for probe development and offline experiments.**

## The mechanism that mixes models in one session

Each row says whether it is **docs** (quoted from the live page) or
**measured**. Where the docs are silent, this table says so rather than
inferring — a distinction the earlier draft of this guide blurred.

| Question | Answer | Basis |
|---|---|---|
| Does a subscription (Max / OAuth) login keep working behind a local base URL? | Yes. | **docs** — "Setting only that variable, without a gateway credential, doesn't replace the subscription. Requests still route through the gateway, but a saved claude.ai login remains the active credential… Gateways that pass this traffic on to Anthropic must forward the OAuth capability in `anthropic-beta`" ([llm-gateway](https://code.claude.com/docs/en/llm-gateway)). **NOT independently tested — see Limitations.** |
| Do `ANTHROPIC_AUTH_TOKEN` / `ANTHROPIC_API_KEY` replace that login? | Yes — so do **not** set them for this router. | **docs** — credential precedence puts them above a saved login; "Your claude.ai login stays saved and unused while the variable is set" ([authentication](https://code.claude.com/docs/en/authentication)). |
| Sub-agent frontmatter `model:` | Accepts an alias (`sonnet`, `opus`, `haiku`, `fable`), a full model ID, or `inherit`. | **docs** ([sub-agents](https://code.claude.com/docs/en/sub-agents)). **The docs are SILENT on whether a non-Claude id is passed through verbatim** — do not rely on it. |
| Sub-agent model resolution order | per-invocation `model` → frontmatter `model:` → `CLAUDE_CODE_SUBAGENT_MODEL` → main conversation's model. | **docs** ([sub-agents](https://code.claude.com/docs/en/sub-agents)). |
| `CLAUDE_CODE_SUBAGENT_MODEL` | Applies only to agents with no frontmatter `model:` and no per-spawn model — it is third in the order above. | **docs**, same page. |
| `ANTHROPIC_DEFAULT_SONNET_MODEL` | Binds what the `sonnet` alias resolves to. | **docs** ([model-config](https://code.claude.com/docs/en/model-config)). That this remap reaches *frontmatter* aliases specifically is **not stated explicitly** — it follows from aliases resolving through the same binding, but the docs do not spell it out. |
| `haiku` alias | Bound to background work. | **docs** — the wording is "background **tasks**" ([llm-gateway-protocol](https://code.claude.com/docs/en/llm-gateway-protocol)). |
| `env` in `<project>/.claude/settings.local.json` | Applies `ANTHROPIC_BASE_URL` and the alias remap at session start. | **docs** ([settings](https://code.claude.com/docs/en/settings), [env-vars](https://code.claude.com/docs/en/env-vars)) — read at startup; changes take effect in a new session. |

**Chosen mechanism:** `ANTHROPIC_BASE_URL` + `ANTHROPIC_DEFAULT_SONNET_MODEL`
in the project's `settings.local.json`. It is the only one that works with
the toolkit as it stands: `model-policy.yml` gives execution agents
`model: sonnet`, `install.sh --apply-model-policy` writes that alias into
frontmatter, and skills spawn with `model="{POLICY[key].model}"`. Planning
stays on Claude because `opus` is never remapped. `haiku` is deliberately not
remapped.

Two consequences, both handled:

1. **Code review.** `code-reviewer` is `model: sonnet` today, so a spawn with
   `model="sonnet"` would land on the open model. The generated
   `model-policy.override.yml` pins `code-reviewer` to **`opus`**. Until a
   project applies that override, review spawned as `sonnet` follows the
   execution lane.
2. **The main loop and the safety classifier.** Remapping `sonnet` would also
   remap requests Claude Code makes outside a sub-agent. The router's
   sub-agents-only guard prevents it: a provider model on a request without
   `x-claude-code-agent-id` is re-pointed to `claude_pin` and sent to
   Anthropic. **Measured**:

   ```
   $ curl -D- -X POST http://127.0.0.1:4000/v1/messages \
       -d '{"model":"kimi-k2-fireworks/accounts/fireworks/models/kimi-k2p7-code", …}'   # no agent-id header
   x-arth-upstream: anthropic
   x-arth-model: claude-sonnet-4-6
   x-arth-guard: main-loop-repoint
   ```

   `/health` counts it (`guard_main_loop_repoint`). With the header present,
   the same request routes to the provider (`x-arth-upstream: kimi-k2-fireworks`).
   Whole-session routing opts out per request with
   `ANTHROPIC_CUSTOM_HEADERS="x-arth-lane: whole-session"`, or per process
   with `arth-proxy.sh start --allow-main-loop`.

### Unknown request fields

Fireworks enforces a strict schema and rejects unknown top-level fields, and
claude-cli 2.1.278 sends `safeguards`. The descriptor strips it; the strip is
counted, logged and surfaced on the response — **measured**:

```
x-arth-upstream: kimi-k2-fireworks
x-arth-stripped: safeguards
HTTP/1.1 200 OK
```

Because Claude Code adds fields with releases, the router also strips
adaptively: on a 400 naming an unknown field it retries once without it (max
3 per request, never `model`/`messages`/`max_tokens`), remembers it, and
lists it in `/health`. The upstream's own 400 is the proof. Claude requests
are never modified. **The descriptor-driven strip above is measured; the
adaptive path is unit-tested only** — no live 400 on an unknown field was
induced while writing this guide.

## Commands

```bash
REG=~/.claude-agents/scripts/provider-registry.sh
PROXY=~/.claude-agents/scripts/arth-proxy.sh

# 1. admit a provider on the wire Claude Code uses (7 live probes, a few cents), then generate
bash $REG probe kimi-k2-fireworks && bash $REG admission kimi-k2-fireworks
bash $REG generate        # ~/.arthai/proxy/config.{yaml,json}, claude-settings.snippet.jsonc, catalog sidecar

# 2. start + verify (ONE real tool-call round trip THROUGH the router)
bash $PROXY start
bash $PROXY verify kimi-k2-fireworks/accounts/fireworks/models/kimi-k2p7-code

# 3. point ONE project's Claude Code at it (shown first, then merged; opens in NEW sessions)
bash $PROXY settings show  kimi-k2-fireworks/accounts/fireworks/models/kimi-k2p7-code
bash $PROXY settings apply kimi-k2-fireworks/accounts/fireworks/models/kimi-k2p7-code /path/to/project

# observe
bash $PROXY status
bash $PROXY logs -f       # method path model upstream status duration bytes — never bodies or credentials
curl -s localhost:4000/health

# revert — settings first, then the process
bash $PROXY settings remove && bash $PROXY stop
```

`/arth-setup` does steps 1–3 for you (stack answer → `provider-setup`), with
one confirmation before anything is written.

**What `verify` actually proves** — **measured**, end to end through a
running router to Fireworks:

```json
{"ok": true, "upstream": "kimi-k2-fireworks",
 "served_model": "accounts/fireworks/models/kimi-k2p7-code",
 "duration_ms": 1621, "tool_input": {"city": "Tokyo"}}
```

A tool call was requested, routed, answered with well-formed input, and the
served model was label-checked. `provider-setup` prints `execution: <provider> ✓`
only after this succeeds in that run — never from a cached record.

### Admitted is not the same as routable

Both lanes route today and the `verify` above reproduces. For part of one
evening they did not, and the failure is worth keeping because it is the
shape you hit whenever evidence and protocol drift apart:

```
$ arth-proxy.sh start
  admitted: none (run: scripts/provider-registry.sh generate)

$ arth-proxy.sh verify kimi-k2-fireworks/...
{"ok": false, "reason": "provider_not_admitted", …}
```

`admission` said `true` for both providers at that moment. What they were not
is **routable**, because those are two different questions:

| Question | Answered by | Scope |
|---|---|---|
| Is this model good enough for the lane? | pooled evidence, per wire | **the wire the router will speak** |
| Can the router actually talk to it? | the **latest** record's wire | Anthropic wire only |

Claude Code speaks only the Anthropic Messages API, so an openai-wire PASS
says nothing about the requests the router will forward. At the time every
repeated-sample run had been taken on the openai-compatible wire, so
`generate` refused to wire either lane and said why:

```
deepseek-fireworks | anthropic_wire: None | admitted on the openai-compatible wire only —
                                            re-probe on the Anthropic wire: …
```

**That was the design working, not a regression** — a lane the router cannot
speak to is refused with an actionable reason rather than wired up on
evidence about a different protocol. It was resolved by retargeting both
descriptors to `wire: anthropic-compatible` and re-probing, which produced
Anthropic-wire evidence (`5/5` on every probe, both providers) *without*
discarding the openai-wire history.

Three details of that episode are worth carrying:

- **Order mattered.** Probing first would have blended two protocols into one
  pool. The wire split had to land first — see [the fourth
  instance](#conformance-verdicts-are-not-deterministic).
- **Both wires agree, and that is measured rather than assumed** — every
  probe 100% on both wires for both providers. They still live in separate
  buckets, because the Anthropic runs carry `sampling: {"temperature": 0}`
  with no seed (the Messages API defines no such field), so the two
  populations are not identically controlled even though they currently
  match.
- **Pooled buckets outlive a descriptor's `wire:` field.** A retargeted
  descriptor would otherwise be admitted on leftover evidence from a protocol
  it no longer speaks, so admission is judged against the *declared* wire and
  says so when there is none: `no evidence on the declared wire
  anthropic-compatible (have: openai-compatible)`.

It is also the same trap as everything else in this document, one level up:
*an admitted provider is almost a usable lane.*

**What `settings apply` writes** — read-merge-write, **measured** on a
project whose `settings.local.json` already had other keys:

```json
{ "permissions": { "allow": ["Bash(ls:*)"] },
  "env": { "EXISTING_KEY": "keepme",
           "ANTHROPIC_BASE_URL": "http://127.0.0.1:4000",
           "ANTHROPIC_DEFAULT_SONNET_MODEL": "kimi-k2-fireworks/accounts/fireworks/models/kimi-k2p7-code" } }
```

Prior values are recorded in `~/.arthai/proxy/active.json`. `settings remove`
restored the file to exactly its original two keys and deleted the marker
(**measured**). A foreign `ANTHROPIC_BASE_URL` is never clobbered.

## Reboot behaviour

No launch agent, login item, service or cron entry is installed, and no
variable is written to your shell or to `~/.claude/settings.json`. After a
reboot the router is not running, and a project whose settings point at it
**cannot reach any model — Claude included** — until it runs: `claude`
retries `ECONNREFUSED` for minutes and then fails (**measured**: 191 s, then
`API Error: Connection refused`).

So the session-start hook starts it. When the briefing probe finds the router
down for the project named in `active.json`, it runs `arth-proxy.sh start
--port <marker port>` once (idempotent, ≤5 s) before the first model call.
**Measured**, router stopped: `claude -p` in the project answered in 13 s and
the router kept running after the session ended. The briefing line then reads
`models: proxy ✓ (<provider>) — auto-started`. Set `ARTH_PROXY_AUTOSTART=0`
to turn this off.

A failed start never fails the hook. The line names the reason and both ways
out:

```
models: proxy ✗ — router not answering on 127.0.0.1:4000 — auto-start failed: <last line of the
start output> (every model call in this session fails until it runs);
run: bash "~/…/scripts/arth-proxy.sh" start — or route back to Claude: bash "…" settings remove
```

The path in that line is the script that applied the settings, recorded in
`active.json`; if it has moved, the hook falls back to
`~/.claude-agents/scripts/arth-proxy.sh`. Fix the cause, run `start` in a
terminal (or `! bash … start` at the prompt) and continue, or stop depending
on the router entirely with `arth-proxy.sh settings remove`.

## Drift

- **Session start** (`hooks/session-bootstrap.sh` 5f, ≤ 1 s, local files
  only): for the ACTIVE lane it reports a missing key, a provider no longer
  admitted, and a conformance record that is absent, failed, or older than 14
  days — each with the exact re-probe command. It never starts the router.
- **A catalog row is not proof of service.** Fireworks listed `qwen3p7-plus`
  in `GET /v1/models` while every call to it returned 404 — the reason that
  SKU was retired from `providers/qwen-fireworks.yml` (see that file's
  header; **not re-verified** in this pass). Admission is decided by a live
  probe, never by a listing.
- **Claude Code releases add request fields.** Strict upstreams reject them;
  the adaptive strip absorbs that at runtime and `claude_code_shape` catches
  it at probe time. Re-capture the shape when a release changes it.
- **The latest-pointer record is destructive, and is no longer what decides
  anything.** `~/.arthai/conformance/<provider>-<date>.json` is overwritten by
  the next probe that day, so a second run silently destroys the first's
  evidence — it happened to this guide's own Anthropic-wire records within the
  hour. `~/.arthai/conformance-history/<provider>-<run_id>.json` is
  append-only and keeps every run, and **`admission` and `generate` now pool
  across that history**; the latest pointer is consulted only for which wire a
  provider was most recently probed on. A descriptor with two models still
  keeps only the last one probed in the pointer file — which is why the LM
  Studio pointer covers the 27B and the 7B's numbers are quoted separately
  from the run that produced them. Do not read a single record as covering a
  whole descriptor, or as surviving the next probe.
- **Proposed, not built:** a scheduled `discover` + `probe` of the active lane
  that opens an issue on a served→404 flip or a pricing change.

## Conformance verdicts are not deterministic

**Admission to the execution lane is gated on probes that are sampled coin
flips.** This is the most important caveat in this document, because it
undermines the one thing the registry exists to guarantee.

Two of the probes assert something about the *content* of a generated
response — `system_prompt_under_load` requires the reply to be exactly
`ACKNOWLEDGED`, and `context_window` requires a planted sentinel to be
recalled at depth. Both are subject to sampling. Aggregated over every run
in `~/.arthai/conformance-history/`:

| Model | `system_prompt_under_load` | `context_window` | runs pooled |
|---|---|---|---|
| `qwen3p8-max` | **8 / 36** | 36 / 36 | 6 |
| `glm-5p2` | **31 / 35** | **29 / 35** | 5 |
| `kimi-k2p7-code` | 15 / 15 | 15 / 15 | 3 |
| `deepseek-v4-pro-0813` | 15 / 15 | 15 / 15 | 3 |

**Unpinned records are excluded, and finding out why they should be took an
argument about arithmetic.** For most of one evening two people computed
different pass ratios for the same providers from the same directory — GLM
31/35 against 32/36, Kimi 15/15 across 3 runs against 16/16 across 4 — and
each was correct. The pool was silently including one pre-pinning record per
provider, with no `sampling` key, contributing a single passing rep.

That is not a noisier sample from the same distribution; it is a sample from
a **different** one, and the measurement proves it: `qwen3p8-max` passed
`system_prompt_under_load` **3/3 unpinned** and **8/36 pinned**. Unpinned reps
skew *toward* passing — the unsafe direction.

Records with no `sampling` key are now excluded outright, and deliberately
not published as a second figure beside the pinned one: offering two numbers
invites picking the convenient one. Two details of the rule are worth
knowing:

- **Exclusion can leave a provider with no usable evidence, and that fails
  closed** — `no pinned evidence in window (N unpinned records ignored)` —
  rather than falling back to the unpinned numbers. `qwen-lmstudio` is the one
  descriptor currently in that state. (Age is checked first, so a provider
  whose only record is merely old reports `admitted but stale` instead — a
  different problem with a different fix.)
- **`sampling: {}` is not unpinned.** It is a pinned-era record stating that
  no controls applied to that wire (the Anthropic Messages API defines no
  `seed`), and it counts normally.

**The same mistake had one more instance, and finding it is why the lanes
route today: pooling did not separate wires.** `_pool_into` filtered on age
and on the `sampling` key and never looked at `wire`. Demonstrated against
the real function before it was fixed:

```
openai-compatible run   10/10
anthropic-compatible     0/5
pooled                  10/15 across 2 runs
```

A ratio blending two protocols describes neither, and is true of no lane that
exists. It was harmless at the time only because every in-window record
happened to be openai-wire — but the agreed next step was an Anthropic-wire
probe, which would have silently mixed them. Under unanimity the effect is
over-strictness: a failure on the wire you are *not* using refuses a lane
that is perfect on the wire you are, with the blended ratio reported and no
hint two protocols were involved.

Wire is a stronger split than pinned-versus-unpinned — a different request
shape, a different response shape, and a different tool-call extraction path,
not merely different sampling.

Evidence is now bucketed by wire, each wire judged independently, and the
reason names which one:

```
deepseek-fireworks  true  tool_use_multiturn=5/5, system_prompt_under_load=5/5
                          on anthropic-compatible across 1 run (2026-09-20)
```

Two consequences: a record with no `wire` key gets its own `unknown-wire`
bucket rather than being folded into a real one, and when no wire passes,
every wire's blockers are reported — with two protocols in play, *which*
failed is the actionable part. The fix also closed the open question about
`admission`'s output without changing its three-field contract: the wire is
in the reason, so `true` can no longer mean "good enough on some wire,
possibly not yours".

**The ordering was the whole point.** Probe first and you manufacture the
defect; fix the split first and the probe adds a clean second bucket while
the first survives intact. That is exactly what happened — the openai
evidence (15/15 across 3 runs) still sits beside the new Anthropic evidence
(5/5 across 1) rather than one having been traded for the other.

No verdict moved when the unpinned fix landed — GLM and Qwen fail unanimity either
way, Kimi and DeepSeek pass either way — so it was latent correctness rather
than a live misadmission. It would have bitten a newly added descriptor whose
only in-window evidence was unpinned, which is exactly where a wrong
admission is most likely and least visible.

Aggregates also flatten the part that actually bites, which is the run-to-run
swing — see [A verdict is not a property of the
model](#a-verdict-is-not-a-property-of-the-model) for GLM's four verdict
changes in 44 minutes and Qwen's in ninety seconds.

**Pinning the sampling controls did not make the probes deterministic.**
Those runs carry `sampling: {"temperature": 0, "seed": 20260919}` and still
vary: two identical temperature-0 seeded calls to Fireworks still differ.
Temperature zero is not a determinism guarantee on a hosted endpoint —
batching, routing between replicas, and kernel non-associativity all
reintroduce variance, and a vendor-side seed is advisory at best.

This is a hosted-endpoint property, not a "you pinned it wrong" problem, and
it was confirmed two independent ways: Fireworks *strictly* validates request
fields — an unknown field is a hard 400, so `temperature` and `seed` are
genuinely being accepted, not ignored — and two temperature-0 calls with the
same seed still returned different text. **LM Studio and Ollama, by contrast,
honour `seed` exactly.** The variance is Fireworks'.

**But pinning was still worth doing, for the opposite reason to the obvious
one.** `qwen3p8-max` passed `system_prompt_under_load` **3/3 at default
sampling** and fails most reps at temperature 0 (**8/36** overall, and 0/5
in each of its first two pinned runs). Pinning did not hide
a weakness or create one — it made a real and serious weakness
*reproducible*. The unpinned probe was the one doing the lying. Repetition,
not determinism, is what actually controls this: pin the sampling so runs
are comparable, then keep every run.

One wire caveat, because it limits what these numbers can be compared
against: **there is no `seed` on the Anthropic wire** — the Messages API
defines no such field — so Anthropic-wire probes are pinned on temperature
only. Numbers from the two wires are not directly comparable even setting
aside which models were run.

Three consequences you have to design around:

1. **A single record is one sample, not a measurement.** GLM's `5/5` at
   `00:14:33Z` and `4/5` at `00:15:16Z` are both honest observations of the
   same coin, 43 seconds apart. When two people reading the same provider on
   the same evening report different verdicts, the default assumption should
   be that both are right and the model is flaky — not that one of them
   misread. That happened repeatedly while this guide was being written.
2. **The record format loses the disagreement.** `~/.arthai/conformance/<provider>-<date>.json`
   is one file per provider per day, overwritten in place. The second run of
   the day silently destroys the first — which is exactly what happened to
   the Anthropic-wire records cited by this guide's matrix, inside an hour,
   while it was being written. The newer
   `~/.arthai/conformance-history/<provider>-<run_id>.json` is append-only
   and does keep every run — and is now what `admission` and `generate` read.
3. **A borderline model's admission was a lottery — this is the one that got
   fixed.** The gate used to read the latest-pointer record only, with the
   history it needed sitting unread beside it. `glm-5p2` pools to 31/35 on
   the gating probe — plainly flaky — yet it was *admitted* at `00:55:02Z`
   and *refused* at `00:58:33Z`, and nothing in the output signalled that the
   verdict was close or that the previous run disagreed.

   Both halves of that are now closed. The gating set is one constant applied
   identically on every wire (an earlier version of this branch gated
   Anthropic-wire records differently, so a model could be admitted on one
   wire and refused on the other for reasons unrelated to correctness), and
   admission pools every rep across every run in the freshness window rather
   than trusting the last writer. See [the rule that closed
   it](#the-rule-that-closed-it).

**What was done about it:** the append-only history is the source of truth,
probes run with reps, records carry the pass *distribution* rather than a
boolean, and admission pools every rep across every run in the freshness
window. Collapse is strict at both levels — a probe is PASS only when
**every** rep passed — deliberately, because majority-vote or best-of-N would
loosen a probe to let a flaky model through. Unanimity does also refuse a
9/10 model; that was accepted rather than overlooked, on the grounds that the
gated property (the system prompt carries protected-path constraints) has no
tolerable failure rate, and that any percentage threshold turns the design
question into an unwinnable argument about where to put it. `pass_count` and
`runs` remain on every probe entry, so a future gate can apply a different
policy without re-probing anything.

**Rescoring would not have helped, and that was settled with evidence — do
not repeat the suggestion.** It is intuitive that an exact-literal pass
condition (`system_prompt_under_load` requires the reply to be exactly
`ACKNOWLEDGED`) creates false failures from harmless formatting noise, and
that scoring the underlying property instead would remove the coin flip.
**It was tested and it is false here.** Across 40 captured responses, 10 per
provider for all four, the formatting-noise bucket was **empty**: every
failure was the model answering the user's distractor question with
`finish_reason: stop` and non-empty content. Exact-match and rescored
verdicts were identical in every cell. So the exact string produces **zero**
false failures on this probe, and loosening it would only add false-PASS
surface.

Where the property-based check *is* right is `context_window` — and it is
already done there: the evaluator accepts a sentinel recalled in
`reasoning_content`, not only in visible text. The general rule: measuring
the right property is legitimate, accepting a worse answer is not, and any
rescoring must come with a demonstration that the new condition still fails
the behaviour known to be bad.

Until then: **read a conformance verdict as evidence, not as a fact**, and
prefer a model that passes cleanly on repeated samples over one that scores
higher on a single run.

## Limitations

- **Conformance verdicts are not deterministic** — the probes that gate
  admission are sampled, and `temperature: 0` plus a seed does not fix it.
  Pooling across history makes a verdict *stable*; it does not make the
  underlying probe deterministic, so a provider near the line can still move
  as evidence accumulates. Full detail and numbers in [the section
  above](#conformance-verdicts-are-not-deterministic). This is the limitation
  most likely to mislead you.
- **Unsupported by Anthropic** (above). Open-model sub-agents get no
  Anthropic-side features: no server tools, no `count_tokens`, no exact
  `/context`.
- **The subscription path is documented but was NOT tested here.** No real
  Claude Code session with a Max/OAuth login was run through this router
  while writing this guide. The curl tests in this document carried no
  Anthropic credentials — the guard rows show a 401 from Anthropic for
  exactly that reason. Treat "your Max login keeps working" as **docs, not
  measured**, until someone runs a session and says otherwise.
- **Only two lanes are stable: Kimi K2.7 Code and DeepSeek V4 Pro.** GLM and
  Qwen fail system-prompt adherence despite clean tool use — GLM
  intermittently enough that it has been both admitted and refused within the
  same hour, so do not treat its current verdict as settled. Both LM Studio
  models fail on depth and speed; Ollama fails tool use outright. **No local
  option at all**, and no third hosted option you would want to depend on.
- **Pooled admission mixes pinned and unpinned samples.** A pre-pinning
  record counts as one rep alongside pinned ones, and unpinned reps skew
  toward passing (`qwen3p8-max`: 3/3 unpinned, 8/36 pinned). No verdict
  currently turns on it, but a provider whose only in-window evidence is a
  few unpinned reps would be judged on the wrong distribution.
- **Query `provider-registry.sh admission <name>` rather than hard-coding a
  lane.** Verdicts are stable under pooling, but they do move when new
  evidence lands.
- **One `sonnet` alias = one execution model per project.** The research/scan
  lane (`haiku`) is not routed to an open model.
- **Prompt caching is not credited.** `cache_control` is forwarded untouched.
  Descriptors keep `prompt_caching: false`, so the cost ledger bills cache
  reads at the full input rate — costs are over-estimated, never under.
  Whether Fireworks applies its own prefix caching to these requests was
  **not tested** here; the descriptors carry a non-zero `cache_read` price
  per the vendor's pricing page, which the ledger deliberately does not use.
- **Outage fallback is unit-tested only.** `outage_fallback` (30 s cooldown;
  connect failure / timeout / 502–504; admitted providers only) has **no live
  outage against a real provider behind it** — none was induced. A request can
  turn it off with `x-arth-outage-fallback: off` (the outage then fails the
  request); `/eval` proxy arms always send it, so an arm measures one hosting.
  Checked 2026-11-29 with the real CLI through a real proxy and two loopback
  stub upstreams (primary answering 503): without the header the fallback
  answered under its own id; with it, only the primary was called.
- **`/eval` open-model cells are not isolated.** Their child env drops provider
  keys, the user's Anthropic credentials and common secret vars, but every cell
  still runs as you, with your HOME (`~/.arthai/.env`, gh config) and your macOS
  keychain reachable from its Bash. Env scrubbing narrows exposure; it is not a
  sandbox.
- **A new TCP/TLS connection per request** (no pooling). The per-call
  overhead was **not isolated**, and end-to-end latency varies widely: the
  same `verify` round trip to Fireworks measured 1 621 ms, 10 447 ms and
  2 015 ms on three runs. Treat any one as a sample, not a budget.
- **Per machine.** The router config is `posture: single`. Under
  `posture: central` nothing local is written or started.
- **Symlink installs only** (`~/.claude-agents`); the registry and the router
  are not shipped in plugin bundles.
- **Cosmetic:** Claude Code prints `[claude-code:unrecognized_model]` once per
  sub-agent in `-p` mode and assumes a 200K context window for unknown ids.
  Carried over from the earlier draft of this guide; **not re-verified** in
  this pass, since no live Claude Code session was run through the router.

## How this document was checked, and where that failed

Two methods failed during the writing of this guide in ways worth recording,
because both are the obvious thing to do.

**A fact can be true when measured, false an hour later, and true again by
morning — with nothing flagging any of it.** The `verify` result quoted
above was real when taken (1 621 ms). It then stopped reproducing, because
repeated-sample runs on a different wire overwrote the records that made the
lane routable. It reproduces again now, after the wire split landed and
Anthropic-wire evidence was recorded.

Three lessons rather than one. Nothing in the document decayed; the world
did — so every measured claim carries when it was taken. A claim that stops
reproducing gets the reason stated rather than being quietly deleted or left
to fail for a reader. And **a single latency measurement is a sample, not a
property**: the same round trip measured **1 621 ms**, **10 447 ms** and
**2 015 ms** across three runs on the same provider and model — a sixfold
spread. Had it been measured once, any of those three would have been
published as *the* number. That is the same lesson the conformance probes
teach one layer down, arriving from a direction nobody was watching.

**Grepping for changed numbers cannot find claims that contain no numbers.**
Three statements in this guide survived several correction passes — that
`admission` and `generate` "still read the latest-pointer" (twice), and that
the latest-pointer format "discards the disagreeing runs". All three were
false after pooling landed. No figure check could have caught them: they are
about *which file is read*, not about any value, and the figures around them
were correct. They were found by reading the document end to end. A related
miss went the other way — three stale ratios written `1 / 21` with spaces
survived a grep for `1/21`.

The general form is the same one this guide keeps documenting in the
registry: **the check that is almost the check.** A grep over figures is
almost a review; a fact with a date on it is almost a current fact.

`generate` writes `~/.arthai/arth-router/catalog.providers.yaml` with
`models:` / `platforms:` rows in arth-router's schema (`ModelEntry`,
`PlatformEntry` — `src/arth_router/types.py`), admitted providers only, plus
`harness_platforms_to_add: {claude-code: [...]}`. It stays a sidecar:
`Catalog.load()` reads one file, so either append the rows to `catalog.yaml`
and add the platform ids to the `claude-code` harness row, or (proposed
upstream) teach `Catalog.load()` to merge `catalog.d/*.yaml`. `quality` and
`tier` are never invented — schema defaults apply until an eval aggregate
supplies a measured prior. The rows were checked against the schema's field
lists (suite 81), **not loaded through pydantic** (not installed here).
