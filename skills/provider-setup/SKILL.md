---
name: provider-setup
description: "Internal plumbing: per-tier provider selection for mixed execution (W2). Entered from /arth-setup's stack answer — users never type this command; re-running /arth-setup is the single door for changing anything. Picks the execution-lane model from probe-passing options, sends the user to a terminal-side helper (scripts/arth-keys.sh) for key entry — the key never passes through the chat — with probe-on-key-entry (silent on success), handles the detect-first local path with the mechanical RAM-headroom rule, and writes posture-gated outputs via scripts/provider-registry.sh. `off` removes the settings keys it added, stops the model router, deletes the override + proxy config, never touches keys."
user-invocable: false
arguments: "<off>"
---

# Provider Setup (internal — the mixed-execution setup step)

**This is not a user-facing slash command.** The user-facing surface is
`/arth-setup`'s two questions (posture, then stack); the stack answer drives
this skill silently (simplicity contract, build-plan §3-W3). It is also
invocable by other skills and re-runnable any time — re-running is how added
keys upgrade choices in place (§10.5 re-entrancy).

**Fail-open contract:** every probe has a bounded timeout — short for a
cloud call (≤5s, `hosting: api`'s `liveness`), longer for a local one
(≤30s, `hosting: local`'s `liveness` — a cold JIT-load needs real time an
already-running API vendor never does); an absent runtime, missing key, or
failed probe degrades to today's all-Claude behavior — never an error,
never a block. Nothing here is a dependency (N5).

**Division of responsibility:** this skill is the one installer and one
validator for providers (W3's `/eval` preflight validates but never installs).
All writes go through `scripts/provider-registry.sh` — this skill never
hand-writes proxy config or catalog rows.

## Step 0: Arguments, stack, and posture

`off` → jump to **Step 6**.

```bash
CFG="$HOME/.arthai/config.json"
STACK=$(python3 -c "import json;print(json.load(open('$CFG')).get('stack',''))" 2>/dev/null || echo "")
POSTURE=$(python3 -c "import json;print(json.load(open('$CFG')).get('posture',''))" 2>/dev/null || echo "")
```

- `STACK` present → **skip the stack question entirely** (it was answered in
  `/arth-setup`; asking again violates the two-question ceiling).
- `STACK` absent (standalone invocation, e.g. from another skill) → ask the
  same three-preset question `/arth-setup` asks (AskUserQuestion — CONTRACT,
  same wording, see `/arth-setup` Step 2b) and record it additively:
  ```bash
  mkdir -p "$HOME/.arthai"; [ -f "$CFG" ] || echo '{}' > "$CFG"
  tmp="$(mktemp)" && jq --arg s "$STACK" '.stack=$s' "$CFG" > "$tmp" && mv "$tmp" "$CFG"
  # `stack` is additive beside `posture`; the memory-tier `mode` key is never touched.
  ```
- `STACK=claude-only` → report "all-Claude stack — nothing to set up; re-run
  /arth-setup to change" and stop. (N4: off is today.)
- `claude-plus-cloud` → Step 2. `claude-plus-local` → Step 3.

## Step 1: Detection pass (always runs, fail-open, nothing user-visible)

Detection is silent machinery — its output feeds the picker options, it is
never printed as a table to the user.

```bash
REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
PRV="${CLAUDE_PLUGIN_ROOT}/scripts/provider-registry.sh"
[ -x "$PRV" ] || PRV="$HOME/.claude-agents/scripts/provider-registry.sh"
[ -x "$PRV" ] || PRV="$REPO_ROOT/scripts/provider-registry.sh"
# The terminal-side key helper — the user runs it, this skill only prints the command.
KEYS_SH="${CLAUDE_PLUGIN_ROOT}/scripts/arth-keys.sh"
[ -f "$KEYS_SH" ] || KEYS_SH="$HOME/.claude-agents/scripts/arth-keys.sh"
[ -f "$KEYS_SH" ] || KEYS_SH="$REPO_ROOT/scripts/arth-keys.sh"

# 1. Local runtimes — detect-first: probe BEFORE offering anything (≤3s).
OLLAMA_UP=$(curl -fsS --max-time 3 http://localhost:11434/v1/models >/dev/null 2>&1 && echo up || echo down)
LMSTUDIO_UP=$(curl -fsS --max-time 3 http://localhost:1234/v1/models >/dev/null 2>&1 && echo up || echo down)

# 2. Keys — presence by NAME only. The value is never read into a variable
#    here, never echoed, never logged, never passed through an LLM prompt.
key_present() {  # $1 = env var NAME from the descriptor's auth_env
  [ -n "$(printenv "$1" 2>/dev/null)" ] && return 0
  [ -f "$HOME/.arthai/.env" ] && grep -qE "^(export +)?$1=" "$HOME/.arthai/.env"
}

# 3. Conformance verdicts — a verdict counts only when the record is FRESH
#    (<=14 days). A catalog row (GET /v1/models listing a model) is not
#    proof the model is still SERVED — only a live call is: Fireworks
#    still LISTED qwen3p7-plus on 2026-09-19, but every chat call to it had
#    been returning HTTP 404 since the model was pulled off serverless
#    weeks earlier (see providers/qwen-fireworks.yml header). `admission`
#    is the single source of truth for "fresh PASS" — the same
#    CONFORMANCE_FRESH_DAYS rule `generate` uses to admit a provider into
#    the proxy config (scripts/lib/provider_registry.py).
fresh_verdict() {  # $1 = provider name → "true"/"false" \t reason (tab-separated)
  bash "$PRV" admission "$1" 2>/dev/null
}

# A stale or missing record for a provider whose KEY IS PRESENT is
# re-probed here, silently — machinery, never a user ritual — so the
# picker (Step 2) never has to ask "should I re-probe?" It only ever
# surfaces as the picker's one-line verdict.
refresh_if_stale() {  # $1 = provider name, $2 = descriptor's auth_env NAME
  key_present "$2" || return 0
  ADMITTED=$(fresh_verdict "$1" | cut -f2)
  [ "$ADMITTED" = "true" ] && return 0     # already a fresh PASS on record
  bash "$PRV" probe "$1" >/dev/null 2>&1   # stale / missing / failed — re-probe now
}
# Run refresh_if_stale for every hosting: api descriptor (its name + its
# auth_env) BEFORE building the picker in Step 2 — detection must never
# hand the picker a stale green check.

# 4. RAM (local path) — total and the mechanical headroom ceiling.
if [ "$(uname)" = "Darwin" ]; then TOTAL_GB=$(( $(sysctl -n hw.memsize) / 1073741824 ))
else TOTAL_GB=$(( $(awk '/MemTotal/{print $2}' /proc/meminfo) / 1048576 )); fi
HEADROOM_GB=$(( TOTAL_GB - 12 ))   # a local model may claim at most total RAM − 12 GB
```

## Step 2: Cloud path — the execution-lane picker (AskUserQuestion — CONTRACT)

Build the option list from `providers/*.yml` descriptors with
`hosting: api`, then ask **one single-select question** for the execution
lane. This prompt is a CONTRACT — ask it even in Auto Mode:

> **Which model should take the execution lane?** (Claude keeps planning,
> review, and protected paths regardless of this choice.)

Option construction rules (§10.5):

- **Only probe-passing options are selectable, and only if the pass is
  FRESH.** An option is selectable when its key is present AND
  `bash "$PRV" admission <name>` returns `true` (fresh PASS within
  `CONFORMANCE_FRESH_DAYS`, currently 14 days — refresh_if_stale in Step 1
  already re-probed anything stale, so this is reading, not deciding).
  `✓ tool-use verified` may only be shown for a probe that ran within that
  freshness window — say the date, e.g.
  `DeepSeek V4 Pro via Fireworks — ✓ tool-use verified 2026-09-19 · $1.74 in / $3.48 out per 1M (no caching — effective cost shown at pick time)`.
  A model that is merely LISTED in a vendor's catalog is not proof it is
  served — only a live call is (Fireworks pulled qwen3p7-plus off
  serverless but kept listing it in `GET /v1/models`; every chat call 404'd
  — caught only because `admission` checks freshness, never catalog
  presence).
- **Recommended default first:** the cheapest probe-passing option by
  *effective* cost (use `scripts/provider-registry.sh cost <name> --input
  1000000 --output 200000 --cache-read 2000000` to compare like for like —
  descriptor pricing, never the harness's native cost).
- **Vendors without a key are listed, never hidden** — marked
  `needs a key (~2 min)`. Picking one triggers Step 2a.
- **Same model in two hostings is shown once** with two choices — *one
  model, two ways to run it* — each with its own effective-cost line (e.g.
  DeepSeek direct $0.27/$1.10 with caching vs Fireworks V4 Pro $1.74/$3.48
  without; measured 2026-08-17).
- A model whose probe **failed** tool-use is shown as *one-shot only* and is
  not selectable for the execution lane.

### Step 2a: Guided key collection — in the user's terminal, never in the chat

Key collection is a setup responsibility, not a user precondition —
`~/.arthai/.env` is an implementation detail the user never hand-edits or
needs to know exists: the helper writes it (umask 177, `chmod 600`,
replace-by-name).

**The key never passes through the chat.** Inside Claude Code's Bash tool
there is no TTY, so a `read -rs` here never runs and the value would end up
as a chat message — in the transcript, the logs and every later LLM prompt.
The paste happens in the user's own terminal, where the helper prompts with
a non-echoing `read -rs`:

1. Print where to create the key (the vendor console URL from the
   descriptor's provenance comment) and what it costs (the descriptor's
   pricing block).
2. Print the **exact command for the user to run in a separate terminal
   window**, with the descriptor's `auth_env` NAME (e.g. `FIREWORKS_API_KEY`
   for every Fireworks-hosted model, `DEEPSEEK_API_KEY` for DeepSeek direct)
   — both install paths, the one matching this install first:
   ```bash
   echo "In a separate terminal, run (input is hidden there):"
   echo "  bash \"$KEYS_SH\" set $AUTH_ENV"
   echo "  # symlink install: bash ~/.claude-agents/scripts/arth-keys.sh set $AUTH_ENV"
   echo "  # plugin install:  bash \"${CLAUDE_PLUGIN_ROOT}/scripts/arth-keys.sh\" set $AUTH_ENV"
   echo "  # several keys at once: bash \"$KEYS_SH\" wizard $AUTH_ENV"
   ```
3. Ask **one** question and wait (a CONTRACT — ask it as written, in every
   mode; a human checkpoint, never an Arth Decisions gate):
   ```
   AskUserQuestion:
     "Run that in a terminal, then pick:"
     options:
       - "Done" — the key is stored; setup detects it by name and continues
       - "Skip for now" — stay all-Claude for this lane; re-run /arth-setup any time
   ```
   - **Skip for now** → back to the picker without this vendor (clean stop
     for that option; everything else is untouched, N5).
   - **Done** → detect **by name** (`key_present "$AUTH_ENV"`, Step 1).
     Still missing → say so once (`$AUTH_ENV is not in ~/.arthai/.env yet —
     the command above stores it`) and ask the same two options **once
     more**. A second miss is a clean stop for that vendor, never an error.
4. **Liveness-check before wiring anything.** Run the conformance probe —
   the registry reads `~/.arthai/.env` by name itself, so no value is put in
   the process env or in this transcript:
   ```bash
   bash "$PRV" probe "$PROVIDER" >/dev/null 2>&1
   VERDICT=$(fresh_verdict "$PROVIDER" | cut -f2)   # "true"/"false" — the probe above just ran, so a PASS here is fresh by construction
   ```
5. Verdict handling — **probing is not a user ritual**; it surfaces as one
   line only:
   - `true` (fresh PASS — the probe just above ran live) → print
     `✓ tool-use verified <today's date>`, continue into the picker with the
     new option selectable.
   - Probe ran but tool-use failed → the key is live and stays stored; print
     `✗ one-shot only` and keep the model out of the execution lane.
   - Liveness failed (auth error / endpoint dead) → print the one-line
     reason and wire **nothing**. Offer once to replace the value (same
     `set` command — the helper replaces the line — same Done / Skip
     question) and re-probe; a second failure is a clean stop for that
     vendor. Mention that `arth-keys.sh unset $AUTH_ENV` removes a dead
     value; never leave the user thinking a dead key is in use.

   The key is stored under the descriptor's `auth_env` NAME; every other
   surface (descriptors, proxy config, catalog rows, this skill's output,
   this transcript) references the name only. Never ask the user to paste a
   key into the chat, never `cat`/`grep` a value, never read one into a
   variable.

### Step 2b: Re-entrancy — adding a key later upgrades choices in place

Nothing watches `~/.arthai/.env` in the background; detection happens only
when this step runs. Re-running the skill re-runs detection, so the day a
second vendor's key lands, the existing model entry gains a second hosting
choice with both effective-cost lines shown (Step 2's two-hosting rule).

**Two-hosting upgrade never disturbs the first descriptor.** If the chosen
model + hosting combination has no descriptor yet, scaffold a NEW
`providers/<model>-<hosting>.yml` (copy the sibling descriptor's shape;
change `hosting`, `endpoint`, `auth_env`, pricing) and validate it with
`bash "$PRV" validate`. The first hosting's file is never edited, renamed,
or merged into — same model, two hostings = two files (§3a).

### Step 2c: Liveness gate — ONE live call, every run, before wiring anything

A fresh `admission` verdict (Step 1) proves the vendor answered N days ago
— never that it answers *now*. A key can be revoked, a network path can
break, or a vendor can stop serving a model between probes, and none of
that shows up in a 14-day freshness window. (This is exactly how
qwen3p7-plus's picker entry stayed green for weeks after Fireworks pulled
the model off serverless — freshness alone never catches it.) So: whatever
the picker resolved to — whether it just went through Step 2a's key entry
or was already admissible from an earlier run — make one more live call to
it, right here, before Step 4 writes anything:

```bash
LIVE=$(bash "$PRV" liveness "$PROVIDER" 2>/dev/null)
LIVE_VERDICT=$(printf '%s' "$LIVE" | cut -f2)
LIVE_REASON=$(printf '%s' "$LIVE" | cut -f3)
```

This call is small (a single tiny completion; ≤5s for `hosting: api`, ≤30s
for `hosting: local` where a cold JIT-load needs real time an
already-running API vendor never does) and **always runs** — never skipped
because Step 2a already probed this session, never skipped because
`admission` already said `true`. It answers a different question than
`admission`: not "was this fresh as of a probe" but "does this work right
now".

Verdict handling — never a question, one honest line, then proceed or stop
(fail-open, N4: any non-`ok` verdict is a clean stop for THIS lane, never
an error):

| `LIVE_VERDICT` | Meaning | What to do |
|---|---|---|
| `ok` | The live call succeeded | Proceed to Step 4 — Step 5's `✓` is now earned |
| `auth` | Key missing, revoked, or rejected (401/403) | Print the reason; send the user back through Step 2a's guided key entry (same `set` command); wire **nothing** |
| `not_served` | HTTP 404 — the model is gone from serverless, even if still LISTED in the vendor's catalog (catalog drift, same shape as qwen3p7-plus) | Print the reason; keep the lane on all-Claude; say the descriptor likely needs updating (see `providers/qwen-fireworks.yml`'s header for the shape of that fix) and offer another option |
| `rate_limited` | HTTP 429 | Print the reason; keep the lane on all-Claude for this run; suggest trying again shortly |
| `upstream_error` | HTTP 5xx, or a malformed 2xx body | Print the reason; keep the lane on all-Claude; suggest retrying shortly, and checking the vendor's status page if it persists |
| `network` | DNS / connect / timeout reaching the vendor, or a local runtime that is not listening at all | Print the reason; keep the lane on all-Claude; suggest retrying once the network path is back (locally: once the runtime is started) |

`hosting: local` shares `ok` / `not_served` / `upstream_error` / `network`
above (`auth` and `rate_limited` cannot apply — no key, no vendor quota)
and adds three of its own. All three are ordinary non-`ok` verdicts: one
honest line, keep the lane on all-Claude, never an error.

| `LIVE_VERDICT` (local only) | Meaning | What to do |
|---|---|---|
| `not_loaded` | The completion never came back AND the runtime does not report the model resident — a slow or failed load | Print the reason; it already names the exact load command for this runtime (`lms load …` / the Ollama equivalent) — tell the user to run it and re-run setup |
| `too_slow` | The completion never came back but the runtime DOES report the model loaded: it is serving, just too slow to be an execution lane | Print the reason; do **not** suggest re-loading (it is already loaded) — suggest a smaller model from the same menu. Verified live: LM Studio holds `qwen/qwen3.6-27b` at `state: loaded` and streams reasoning deltas, yet returns nothing to a 16-token request in 120s — on a reasoning model `max_tokens` bounds the visible answer, not the thinking |
| `context_too_small` | The completion succeeded, but the runtime's LOADED context is smaller than the descriptor's `context_window` | Print the reason; it already names the exact fix (`lms load <id> --context-length <N>`, or Ollama's `OLLAMA_CONTEXT_LENGTH`) — a lane whose real context is under Claude Code's system prompt + tool list is not usable, so wire nothing until it is re-loaded |

A model that is merely LISTED in a vendor's catalog (`GET /v1/models`) is
never proof it is served — only this live call is. Locally the same trap
sits one level deeper: **listed ≠ loaded ≠ serving ≠ fast enough**, and
`state: loaded` is not proof of service either.

## Step 3: Local path — detect-first, mechanically RAM-gated

Never present a runtime that has not been seen answering (Step 1 probes).

**THE CONTEXT FLOOR IS 98304, AND IT IS NOT ADVISORY.** Claude Code's own
system prompt plus tool schemas measure **~36,778 tokens before any user
content** (measured 2026-09-20 against a live LM Studio instance). A model
loaded at 32768 therefore cannot even START — every request dies with:

```
500 {"n_keep": 36778 >= n_ctx: 32768}
```

This step previously told users `≥ 32768`, which is the one value guaranteed
to fail. The widely-repeated "32k floor / 64k sweet spot" advice assumes a
6–10k preamble and is stale; 64k leaves ~27k of working room — one large
file read. Measured boundary on a 32768 load: 30,033 input tokens answers,
35,033 returns the 500 above.

- **Ollama up** → offer the model menu (Step 3a), with `num_ctx` **98304**.
  Ollama silently truncates from the beginning when the conversation exceeds
  `num_ctx` — nothing errors and nothing warns, so the agent quietly loses
  the top of its own instructions rather than failing loudly.
- **LM Studio up** → instruct-and-detect only: it is a GUI app; print the
  loading instructions (which model to load, **context slider ≥ 98304**),
  re-probe `:1234/v1/models`, and continue when the model appears. Never
  claim to automate it. CLI equivalent for the printed instructions:
  ```bash
  lms unload <id> && lms load <id> --context-length 98304
  ```
  **The unload is required, not tidiness.** `lms load` on an already-resident
  model creates a SECOND instance `<id>:2` while the plain id — the one the
  API resolves — keeps serving the OLD small context. The load prints
  "Model loaded successfully" and the lane stays broken. Verify with
  `lms ps`, which reports the **actually loaded** context: a JIT load comes
  up at 8192 whatever any descriptor claims.
- **Neither up** → offer to install Ollama, only after explicit confirmation
  (AskUserQuestion — CONTRACT), with the download size stated up front:
  `brew install ollama` (macOS) / the official install script (Linux).
  Declining is a clean stop back to all-Claude (fail-open). LM Studio is
  mentioned as the manual alternative, never installed by this skill.

### Step 3a: The RAM-headroom menu (mechanical, not advisory)

Two gates, and **RAM is the second one**. A model must first be of a
generation that can drive an agentic harness at all; only then does size
decide whether it fits.

**GENERATION, NOT PARAMETER COUNT.** The whole **qwen2.5 family — including
`qwen2.5-coder` — fails agentic edits** and must never be offered. It
produces *correct* tool-call JSON and then emits it as **plain text**
instead of routing it through the tool-call channel, so Claude Code answers
"DONE" having changed nothing. Reproduced here 2026-09-20 (qwen2.5-coder-7b
at 98304 ctx: replied DONE, made no edit, file unchanged) and independently
in a published 7-model agent test where the whole family failed 4/4 while
**qwen3:8b passed at half the size, not even the coder variant**. There is no
parameter floor; going bigger inside qwen2.5 does not fix it. This skill
previously recommended `qwen2.5-coder:7b` as the 16 GB default.

Of the models that clear the generation gate, show **only** those whose
resident size fits `HEADROOM_GB` — one that does not fit is never offered,
not offered-with-a-warning. Sizes are weights only: **add the KV cache**
(below), which at 98304 is several GB more.

| Model | Resident (approx) | Shown when | Note |
|---|---|---|---|
| `gpt-oss-20b` | ~13 GB | `HEADROOM_GB >= 20` | reliable baseline, 128k native |
| `gemma4:26b-a4b` | ~15 GB | `HEADROOM_GB >= 22` | MoE ~3.9B active; tool use trained in |
| `devstral-small-2:24b` | ~14 GB | `HEADROOM_GB >= 21` | passes the edit test |
| `qwen3.6:27b` | ~16 GB | `HEADROOM_GB >= 23` | **verified end to end here** |
| `qwen3.6:35b-a3b` | ~20 GB | `HEADROOM_GB >= 27` | MoE ~3B active; best local agentic coder |

Recommended default: the largest that fits — 32 GB → `qwen3.6:27b`;
48 GB+ → `qwen3.6:35b-a3b`. Pulls are size-confirmed: state the download
size and confirm before `ollama pull`.

**Budget the KV cache separately, and do not assume MoE makes it cheap.**
It scales with layers × KV heads, *not* active parameters, so a 3B-active
MoE costs the same cache as its dense size class. At 98304 that is roughly
**12 GB fp16 / 6 GB at `q8_0`** for an 8B-class model. `q8_0` needs flash
attention ON — without it llama.cpp dequantizes the cache on every attention
op and can be slower than not quantizing at all. On a Mac this competes
directly with the weights for unified memory:
`lms load --estimate-only <model> --context-length 98304`.

**Serial residency:** one local model resident at a time — switching models
unloads the previous one first; two local models never compete for headroom.

### Step 3b: The conformance probe is the final gate

Whatever the menu offered, the probe decides the lane:

```bash
bash "$PRV" probe qwen-ollama     # or qwen-lmstudio — per the detected runtime
```

`tool_use=PASS` → `✓ tool-use verified`, the model takes the execution lane.
Anything else → `✗ one-shot only` — the runtime stays available for one-shot
use but is never wired into an execution lane. (Measured 2026-08-17: the
same qwen2.5-coder-7b passes under LM Studio and fails turn-1 tool calls
under Ollama — the probe measures the runtime+model pair, so never assume.)

**A PASS here is necessary and NOT sufficient, and the generation gate above
exists because of it.** This probe speaks to the API directly; Claude Code
speaks through its harness, and the two are not the same code path. Measured
2026-09-20 on one machine, one runtime, one model — qwen2.5-coder-7b:

```
raw probe   tool_use ✓  multi-turn Edit ✓  streamed input_json_delta ✓   (3/5)
harness     replied "DONE", zero tool calls, file unchanged
```

Four of the five documented causes of that divergence live in the **runtime
or the harness** — tool JSON emitted as text rather than a `tool_use` block,
streaming tool-call assembly, chat-template/parser mismatch, server-side
tools swallowing the agent's — and a raw probe is structurally blind to all
four. So the probe may never be cited as evidence that a lane *works*; it is
only evidence that a lane whose model already cleared the generation gate is
not broken at the API layer.

**Pin the runtime version too.** LM Studio **0.4.19 Build 2** broke Qwen tool
calling through the Anthropic endpoint — the model "stops after ~50-60
tokens with a single sentence instead of tool calls" on complex agentic
prompts (upstream bug open, no fix; 0.4.18 works). A runtime upgrade can
take the lane out from under a model that was verified yesterday, which is
one more reason the verdict is re-probed rather than remembered.

## Step 4: Writes — posture-gated, all through the registry (N2)

**Gate:** run this step for the cloud path only when Step 2c's
`LIVE_VERDICT` was `ok`; for the local path only when Step 3b's probe was
`tool_use=PASS`. Any other outcome is a clean stop for that lane (Step 2c's
table) — skip straight to Step 5's honest report, never write config for a
lane that just failed its live check.

```bash
bash "$PRV" generate    # winner-configured: only probe-passing providers land in the proxy config
```

- `posture` absent or `"single"` → `~/.arthai/proxy/config.yaml` +
  `~/.arthai/arth-router/catalog.providers.yaml` are written locally.
- `posture: "central"` → **nothing central is mutated**; the same content is
  emitted as unified-diff proposals under `~/.arthai/proposals/` for the
  org's policy-review path. Central members missing a key are directed to
  their org admin for a key on the org's vendor account (keys stay
  personal-machine secrets in `~/.arthai/.env`, never in any proposal); their
  lanes fall back to Claude-only until the key lands (fail-open).

Then place the task-division default beside CLAUDE.md:

```bash
ARM="$REPO_ROOT/tests/eval/arms/$PROVIDER/model-policy.override.yml"   # generated above
TARGET="$REPO_ROOT/model-policy.override.yml"
if [ -f "$TARGET" ]; then
  diff -u "$TARGET" "$ARM" || true   # show the diff; overwriting a hand-edit needs explicit confirmation
fi
```

If `TARGET` exists and differs, **confirm before overwriting** (hand-edits
are supported; only a deliberate re-generate replaces them). This is the
skill's one confirm-before-mutate checkpoint. Under the single posture ask
it **once, at the end of Step 4b** — after the end-to-end check passed — so
the same confirmation covers the override file and the two Claude Code
settings keys (show both: the override diff, if any, and the settings
JSON). Write `TARGET` only after that confirmation. The generated
override encodes the fixed division of labor: Claude always plans and always
reviews (`code-reviewer` pinned via `model-policy.yml`, never `inherit`);
the provider takes execution + scan; protected paths (migrations, billing,
auth) are never delegated; two consecutive failures escalate back to Claude.

**Outage fallback ≠ deprecation fallback.** The proxy config's
`outage_fallback` is a transient route-around applied at runtime (retry,
then route to the fallback hosting until the primary answers again).
`model-policy.yml`'s `fallback:` is for permanent model deprecation (tier
swap per policy). Never wire one mechanism to the other's trigger.

## Step 4b: Start the model router and prove the lane end to end

Config on disk routes nothing. Claude Code reaches the chosen model only
through the local model router (`scripts/arth-proxy.sh`), which serves
`http://127.0.0.1:4000`, forwards every `claude-*` request to Anthropic
untouched with your own login, and sends `<provider>/<model id>` requests to
the provider. Single posture only — under `posture: central` skip this step
(nothing local is wired; the proposal is the output).

```bash
PROXY_SH="${CLAUDE_PLUGIN_ROOT}/scripts/arth-proxy.sh"
[ -f "$PROXY_SH" ] || PROXY_SH="$HOME/.claude-agents/scripts/arth-proxy.sh"
[ -f "$PROXY_SH" ] || PROXY_SH="$REPO_ROOT/scripts/arth-proxy.sh"
LANE_MODEL="$PROVIDER/$MODEL_ID"          # e.g. kimi-k2-fireworks/accounts/fireworks/models/kimi-k2p7-code

bash "$PROXY_SH" start                     # plain background process; idempotent; waits for /health
E2E=$(bash "$PROXY_SH" verify "$LANE_MODEL")   # ONE real request THROUGH the router: tool call + tool_result turn
E2E_OK=$(printf '%s' "$E2E" | python3 -c 'import json,sys; r=json.load(sys.stdin); print("yes" if r["ok"] else "no:" + str(r.get("reason")))')
```

- `E2E_OK` is not `yes` → the lane is **not wired**. Print one honest line
  with the typed reason (`provider_not_admitted`, `provider_credential_missing`,
  `upstream_http_404`, `no_tool_use_block`, `label_truth_violated`,
  `router_unreachable:…`), run `bash "$PROXY_SH" stop` if this step started
  it, apply **no** settings, and stay all-Claude (fail-open). A provider that
  passed its probe but is `not admitted` here was probed on another wire or
  failed the Claude Code shape / context probes — `bash "$PRV" admission
  "$PROVIDER"` names the blocker (for LM Studio it carries the exact
  `lms load <id> --context-length <n>` fix).
- `E2E_OK=yes` → show the **exact** settings this would add, then apply them
  only behind Step 4's confirm-before-mutate checkpoint (one confirmation
  covers the override file and these two keys — never a second question):

```bash
bash "$PROXY_SH" settings show "$LANE_MODEL"            # prints the JSON; writes nothing
# after the user confirmed:
bash "$PROXY_SH" settings apply "$LANE_MODEL" "$REPO_ROOT"
```

`settings apply` is read-merge-write on `$REPO_ROOT/.claude/settings.local.json`
(per-user, never committed): it adds `ANTHROPIC_BASE_URL` and
`ANTHROPIC_DEFAULT_SONNET_MODEL` to the `env` block, keeps every other key,
records the prior values in `~/.arthai/proxy/active.json`, and refuses to
replace an `ANTHROPIC_BASE_URL` that points anywhere other than this router.
It never touches `~/.claude/settings.json` or a shell profile. Declined →
the router keeps running but nothing points at it; say so and offer
`bash "$PROXY_SH" stop`.

**Say the dependency out loud when applying:** sessions in this project now
go through a local process. No launch agent or service is installed; instead
the session-start hook (`session-bootstrap.sh` block 5f) starts the router
when it finds it down, so a reboot no longer leaves this project unable to
reach any model. If that start fails, the briefing prints
`models: proxy ✗ — … auto-start failed: <reason> …; run: bash "<path>/arth-proxy.sh" start — or route back to Claude: … settings remove`
and every model call fails until one of those is run. `ARTH_PROXY_AUTOSTART=0`
turns the auto-start off.

## Step 5: Report

One line per configured lane, nothing else (machinery stays invisible).

**The `execution: <provider> ✓` line is only printed when Step 4b's
end-to-end request THROUGH the router succeeded in THIS run** (under
`posture: central`, where Step 4b is skipped: when the chosen provider
passed a live call in THIS run) — Step 2c's `liveness` gate for
the cloud path, or Step 3b's live probe for the local path — **never from a
cached conformance record, however fresh.** A record `admission` calls
fresh only proves the vendor answered N days ago; it is never, on its own,
grounds for a checkmark (this is the exact escape that let qwen3p7-plus's
entry stay green for weeks — closed by making Step 2c mandatory, every
run). If the live call's verdict was anything but `ok` / `tool_use=PASS`,
say that plainly instead of printing a checkmark:

```
execution: deepseek-fireworks ✓ tool-use verified 2026-09-19 · effective $X.XX/1M blended
planning/review: Claude (pinned)
```

or, honestly, using Step 2c's typed reason when the live call did not
succeed:

```
execution: deepseek-fireworks — NOT wired (live check: not_served — HTTP 404; the model may have been pulled from serverless — pick another option or update providers/deepseek-fireworks.yml)
planning/review: Claude (pinned)
```

**State exactly what is live.** One of three, never blurred:

```
execution: kimi-k2-fireworks ✓ routed end to end (tool call through the router, 2026-09-19) · settings applied — open a NEW session
execution: kimi-k2-fireworks ✓ routed end to end · settings NOT applied (declined) — nothing points at the router yet
execution: kimi-k2-fireworks — NOT wired (router check: upstream_http_404) — staying all-Claude
```

Under `posture: central` Step 4 only wrote a proposal: no router was started
and no traffic is routed — say that instead.

Remind: env vars load in **new** sessions.

## Step 6: `off` — reversible, surgical

```bash
PROXY_SH="${CLAUDE_PLUGIN_ROOT}/scripts/arth-proxy.sh"
[ -f "$PROXY_SH" ] || PROXY_SH="$HOME/.claude-agents/scripts/arth-proxy.sh"
[ -f "$PROXY_SH" ] || PROXY_SH="$(git rev-parse --show-toplevel 2>/dev/null || pwd)/scripts/arth-proxy.sh"
bash "$PROXY_SH" settings remove    # takes out EXACTLY the two env keys it added, restoring prior values; a key
                                    # the user changed since is left alone and reported. Never clobbers the file.
bash "$PROXY_SH" stop               # the router process; no-op when it is not running
rm -f "$HOME/.arthai/proxy/config.yaml" "$HOME/.arthai/proxy/config.json" "$HOME/.arthai/proxy/claude-settings.snippet.jsonc"
rm -f "$REPO_ROOT/model-policy.override.yml"   # only if it is registry-generated — check the header first
```

Order matters: settings first, then the process — a session must never be
left pointing at a router that was just stopped.

Confirm the file list before deleting. Back to today's all-Claude behavior
(N4). **Never touches keys** — `~/.arthai/.env` survives `off` untouched, so
re-enabling later is detection + picker, no re-paste. Never touches
descriptors, conformance records, or the cost ledger.

## Cost

Negligible: inline bash + AskUserQuestion (the execution-lane picker, and
one Done / Skip checkpoint per terminal-side key entry); conformance probes
are a handful of short completions (cents). No agent spawns.
