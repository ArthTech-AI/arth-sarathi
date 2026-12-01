---
name: arth-setup
description: "Set up Arth in one command. Open edition: Arth Intelligence (/otel-setup, local Docker) plus Arth Decisions (off by default); memory and model routing are built in. `/arth-setup local` does the whole local setup with defaults and no questions. Pro edition adds memory (/memory-setup), router (/router-setup) and the Central posture. Also handles `switch <local|cloud|off>` (plus `switch <shadow|enforce> decisions`) and `uninstall`. Usage: /arth-setup, /arth-setup local, /arth-setup switch <local|cloud|off> <product|all>, /arth-setup switch <off|shadow|enforce> decisions, /arth-setup uninstall <product|all> --purge-data"
user-invocable: true
arguments: "<local|switch|uninstall> <local|cloud|off|shadow|enforce> <intelligence|memory|router|decisions|models|all> <--purge-data>"
priority: 50
trigger: "arth setup|setup arth|set up arth|arth stack|install arth stack|setup the whole arth stack|arth-setup|switch arth|uninstall arth"
---

# Arth Setup (umbrella)

**Edition first.** The open edition ships **intelligence** and **decisions**
only. Memory and routing are built into the toolkit (the `.claude/knowledge`
knowledge base with the knowledge-graph scripts; the triage ladder,
`model-policy.yml` and the model router) and need no setup. The open edition
never offers, delegates to or installs `/memory-setup` or `/router-setup`,
and has no Central posture. Every edition check below uses:

```bash
STATE_SH=""
for c in "${CLAUDE_PLUGIN_ROOT}/commands/arth-setup-state.sh" \
         "${CLAUDE_PLUGIN_ROOT}/skills/arth-setup/arth-setup-state.sh" \
         "$HOME/.claude-agents/skills/arth-setup/arth-setup-state.sh" \
         "$(git rev-parse --show-toplevel 2>/dev/null)/skills/arth-setup/arth-setup-state.sh"; do
  [ -f "$c" ] && { STATE_SH="$c"; break; }
done
EDITION=$([ -n "$STATE_SH" ] && bash "$STATE_SH" edition || echo open)   # open | pro
# open = BOTH skills/memory-setup and skills/router-setup are absent (the open
# build drops them via pro.manifest); either one installed = pro.
```

The tables and steps marked **(pro)** apply only when `EDITION=pro`.

The Arth products:

| Product | What it is | Underlying skill |
|---|---|---|
| **intelligence** | performance record — runs, outcomes, dashboard (engine :4319) | `/otel-setup` |
| **decisions** (Arth Decisions) | typed, calibrated gates for `/qa`, `/pr`, `/review-pr`, `/ci-fix`. **Off by default**; Online or Local can be turned on later | `decisions-setup` (internal) |
| **memory** (pro) | rationale record — Decisions / Constraints / Facts (FalkorDB + API) | `/memory-setup` |
| **router** (pro) | decision layer — plan/credit-aware model/harness routing (:8600) | `/router-setup` |

This skill is **thin by design**: it asks two questions — posture (*local or
cloud?*), then *where should AI models run?* — and **delegates to the existing
per-product setup skills**. It never reimplements their steps — the bundle is
composition, exactly like the services themselves. There is no third install
path to maintain. **Two questions is the ceiling** (simplicity contract,
build-plan §3-W3): no setup flow reachable from here may ask a third
stack-shaping question — `/provider-setup`, `/otel-setup`'s Explain-LLM
prompt, and `/memory-setup`'s tier default all read the `stack` answer and
skip their own question when it is present. **decisions adds no
stack-shaping question**: its Step 3a checkbox is the consent, and
`decisions-setup` reads `posture` + `stack` from `~/.arthai/config.json` to pick
the backend (decisions-guard.md §0). It does ask two human checkpoints of its own:
*Done / Skip* after sending the user to a terminal for key entry (the key
never passes through the chat — `scripts/arth-keys.sh`), and *How should
Arth Decisions decide?* (enforce, the default / shadow / off) — a mode choice, not a
stack choice.

**Fail-open contract (applies to every step):** memory, intelligence, and the
router are enrichments, never dependencies. Every probe has a short timeout
(≤5s), every absent/unhealthy service degrades to today's stock-toolkit
behavior, and setting up / switching / uninstalling ONE product never breaks
the others. Nothing in this skill may block a session on a network call.

**Identity ladder (hard rule):**
- **Local** = **no login, ever.** Services bind localhost / the compose network
  and trust the machine boundary. Zero accounts, zero friction.
- **Cloud** = **SSO once** — Google OAuth or email magic-link against the Arth
  Cloud identity service, which issues one Arth JWT that every service in the
  deployment validates. No product ever grows its own user store.
- Local and cloud never mix credentials; switching postures swaps env files,
  not accounts.

## Step 0: Parse arguments and dispatch

```bash
ARGS="$*"
case "$ARGS" in
  local)        MODE=local ;;         # non-interactive local setup (Step 7)
  switch\ *)    MODE=switch ;;
  uninstall*)   MODE=uninstall ;;
  "")           MODE=interactive ;;
  *)            MODE=interactive ;;   # unknown args → interactive with a note
esac
```

- `MODE=local` → jump to **Step 7** (no questions).
- `MODE=switch` → jump to **Step 5**.
- `MODE=uninstall` → jump to **Step 6**.
- `MODE=interactive` → continue with Step 1.

## Step 1: Detect current state (all four, fail-open)

Probe each product independently — each touchpoint owns its own env/probe file
(F6 namespacing), so a missing or broken one never hides the others. Every
probe times out fast and treats failure as "absent", never as an error.

```bash
REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"

# intelligence — the CONFIGURED endpoint (never a hard-coded localhost:4319),
# probed for {"ok": true} AND identified as this HOME's Arth stack (compose
# labels of the container on that port point at ~/.arthai/docker-compose.yml).
# Status: up | down | foreign (something else answers there) | unconfigured.
INTEL_LINE=$([ -n "$STATE_SH" ] && bash "$STATE_SH" intelligence || echo "unconfigured endpoint=none reason=state helper not found")
INTEL_HEALTH=${INTEL_LINE%% *}
INTEL_ENV=$([ -f "$REPO_ROOT/.claude/.arth-otel.env" ] && echo present || echo absent)

# decisions — env file + the wrapper's resolved mode (off | shadow | enforce; exit 0 always)
DECISIONS_LIB="$(r="${CLAUDE_PLUGIN_ROOT}"; echo "${r:-$HOME/.claude-agents}")/skills/_lib/decisions.sh"
[ -f "$DECISIONS_LIB" ] || DECISIONS_LIB="$REPO_ROOT/skills/_lib/decisions.sh"
DECISIONS_ENV=$([ -f "$REPO_ROOT/.claude/.arth-decisions.env" ] || [ -f "$REPO_ROOT/.claude/.arth-jev.env" ] && echo present || echo absent)   # legacy alias
DECISIONS_MODE_NOW=$([ -f "$DECISIONS_LIB" ] && bash "$DECISIONS_LIB" status 2>/dev/null || echo off)   # local ladder resolution, no network, exit 0 always

echo "intelligence:   $INTEL_LINE"
echo "Arth Decisions: mode=${DECISIONS_MODE_NOW:-off} env=$DECISIONS_ENV"

if [ "$EDITION" = pro ]; then
  # memory — marker + env file
  MEM_MARKER=$([ -f "$HOME/.arthai/memory-configured" ] && cat "$HOME/.arthai/memory-configured" || echo none)
  MEM_ENV=$([ -f "$REPO_ROOT/.claude/.arth-memory.env" ] && echo present || echo absent)
  # router — only the CONFIGURED ARTH_ROUTER_URL is probed
  ROUTER_LINE=$(bash "$STATE_SH" router)
  echo "memory:         marker=$MEM_MARKER env=$MEM_ENV"
  echo "router:         $ROUTER_LINE"
else
  echo "memory + routing: built in (knowledge base + model routing; nothing to set up)"
fi
```

Show the user this state summary. `foreign` means a service answers on the
configured port but it is not the Arth stack this HOME set up. Say so plainly
and never report it as set up. If everything they might want is already
configured and healthy, say so and offer to stop (nothing here re-runs setup
behind the user's back). Otherwise continue to Step 2.

## Step 2: Local or cloud? (AskUserQuestion — CONTRACT)

**Open edition:** there is no Central posture in this release, so do not ask.
Set `POSTURE=local`, print `Posture: local (single user, this machine)`, and
continue with Step 2b.

**Pro edition: this prompt is a CONTRACT.** Ask it with AskUserQuestion even
in Auto Mode. Never infer the posture from context, and never skip it:

Central needs an existing deployment: `ARTH_CLOUD_URL` (the SSO identity
service, pre-GA) plus three per-service URLs — `ARTH_INGEST_URL`,
`ARTH_MEMORY_API_URL`, `ARTH_ROUTER_URL`. Host-based routing: ask your org
admin for the three hostnames. Without them, pick Local for now.

> **How do you want to run the Arth stack?**
>
> 1. **Local — just you, on this machine.** No login, no accounts. Pick any
>    subset of the four products.
> 2. **Central — your team's deployed services**, or your own setup across
>    several machines. One sign-in; all four products together.

Record the answer as `POSTURE` (`local` | `cloud`). The user-facing label
"Central" maps to the internal `cloud` token (Step 4 / `switch cloud` grammar
unchanged) and to `posture: "central"` in `~/.arthai/config.json`. Continue
to Step 2b, then Local → Step 3, Cloud → Step 4.

## Step 2b: Where should AI models run? (AskUserQuestion — CONTRACT)

The second and **last** setup question. Ask it immediately after posture,
with exactly three presets — no free-form, no fourth preset:

> **Where should AI models run?**
>
> 1. **Claude only** (default) — today's behavior. Nothing else to set up.
> 2. **Claude + one cloud provider** — Claude plans and reviews; one API
>    provider (DeepSeek, Qwen, Kimi, GLM via their vendors or Fireworks)
>    takes the execution lane. Needs one API key (~2 min, guided).
> 3. **Claude + one local runtime** — Claude plans and reviews; one local
>    runtime (Ollama or LM Studio) takes the execution lane. Zero keys,
>    RAM-gated.

Record it additively as `STACK` (`claude-only` | `claude-plus-cloud` |
`claude-plus-local`) — beside `posture`, never colliding with the
memory-tier `mode` key:

```bash
cfg="$HOME/.arthai/config.json"; mkdir -p "$HOME/.arthai"; [ -f "$cfg" ] || echo '{}' > "$cfg"
if command -v jq >/dev/null 2>&1; then tmp="$(mktemp)" && jq --arg s "$STACK" '.stack=$s' "$cfg" > "$tmp" && mv "$tmp" "$cfg"; fi
# `stack` is additive; absent → every downstream skill asks exactly as it does today (N1).
```

**The stack answer drives provider setup silently.** The user never types a
second setup command and is never asked another stack question:
- `claude-only` → nothing runs (N4: off is today).
- `claude-plus-cloud` / `claude-plus-local` → invoke the internal
  **`provider-setup`** skill after the per-product delegation finishes
  (end of Step 3b locally; after Step 4e centrally). It reads `stack`, skips
  its own question, and runs the picker / guided key collection / local
  detect-first flow. Its probes surface as a single `✓ tool-use verified` or
  `✗ one-shot only` line — verdict tables are builder artifacts, never
  setup output.
- **One local runtime, ever:** the local preset means the same runtime
  serves execution, Explain, and memory extraction — a local memory tier
  implies Ollama specifically. Embedding models stay pinned per memory store
  and are exempt from `stack`. Coherence is a default, not a lockout —
  cross-layer mixing stays a config edit, never a setup question.

Re-running `/arth-setup` is the single door for changing this answer later.

## Step 3: Local — pick a subset, then delegate

### 3a: Which products? (AskUserQuestion, multiSelect — CONTRACT)

Ask with AskUserQuestion using **multiSelect** so the user can pick any
subset. This prompt is also a CONTRACT: do not preselect for the user.

**Open edition** (two options; memory and routing are built in and are not
listed):

> **What do you want to set up locally? (memory and model routing are built in)**
>
> - [ ] **intelligence** — session telemetry + local dashboard (`/otel-setup`, Docker)
> - [ ] **Arth Decisions** — calibrated gates for `/qa`, `/pr`, `/review-pr`, `/ci-fix`. Off by default: leave this unticked to keep it off. Ticked, it uses your local runtime (Local) or a key you enter in your own terminal (Online).

**Pro edition** (four options):

> **Which Arth products do you want locally?** (pick any subset)
>
> - [ ] **intelligence** — session telemetry + dashboard (`/otel-setup`)
> - [ ] **memory** — the org decision/memory layer (`/memory-setup`)
> - [ ] **router** — plan/credit-aware routing decisions (`/router-setup`)
> - [ ] **Arth Decisions** — calibrated gates for `/qa`, `/pr`, `/review-pr`, `/ci-fix`. Online: sends trimmed diffs and log tails to the hosted Arth Decisions service (no screenshots, no secrets). Local preset: uses your local runtime instead, shadow-only.

The **Arth Decisions** checkbox text *is* the disclosure and ticking it *is*
the consent (decisions-guard.md §0). No extra prompt follows, and it is never
preselected. Unticked, Arth Decisions stays **Off**: nothing is written and
no key is asked for. Which backend it gets is decided by the Step 2b stack
answer, never asked again, with one exception: a user with **no** hosted
backend key whose machine has a verified local runtime gets one "Which backend
should Arth Decisions use?" question (hosted first, then "Local: your model").
A user with a hosted key keeps today's flow; they pick Local by re-running
`/arth-setup` and choosing the local stack.

If a product from Step 1 is already configured and healthy, say so next to its
option ("already set up — selecting it re-runs its setup, which is idempotent").

**Empty selection** (nothing ticked) is a valid answer: set up nothing, skip
3b and 3c, record the posture (3d), and print exactly this line:
`Toolkit only: skills and hooks need no Docker; /otel-setup adds Intelligence later.`
The launch docs (install-and-first-fix, Step 5) promise that nothing is
installed in this case.

### 3b: Run each chosen product's setup skill, in sequence

**Delegate — do not reimplement.** For each selected product, invoke its
existing skill and let IT run its own steps, prompts, and confirmations
(their confirm-before-mutate checkpoints are contracts too):

1. **intelligence** → invoke the **`/otel-setup`** skill. When it asks
   Cloud/Local/Custom, the answer here is **Local** (we're in the local
   posture); everything else — depth, scope, verification — is that skill's
   own flow.
2. **memory** (pro only) → invoke the **`/memory-setup`** skill. Posture context: the
   user chose local; `/memory-setup`'s own Local option (Docker FalkorDB +
   native Ollama) is the matching choice — but its prompts are its contract,
   so let it ask.
3. **router** (pro only) → invoke the **`/router-setup`** skill. It detects state,
   installs, generates the pool config, and wires `ARTH_ROUTER_URL` — with its
   own confirm steps.
In the open edition steps 2 and 3 never run: there is no memory or router
option to select, and `/memory-setup` / `/router-setup` are not invoked
even if the user asks for them by name here (say they are not part of this
edition).

4. **Arth Decisions** (only if ticked) → invoke the internal **`decisions-setup`** skill. It reads
   `posture` + `stack`, asks nothing stack-shaping, offers only backends whose
   key already exists (direct `TYPESAFE_API_KEY`; Cloudflare pair as outage
   fallback; Vercel only when keyed). A missing key is entered **in the
   user's own terminal**: the skill prints
   `bash ~/.claude-agents/scripts/arth-keys.sh set TYPESAFE_API_KEY` (or the
   `$CLAUDE_PLUGIN_ROOT/scripts/` form), asks one *Done / Skip for now*
   question, detects the key by name in `~/.arthai/.env` (600) and probes it
   (one `decisions.sh ask` against a fixture question, silent on success, one line
   on failure) — the value never passes through the chat. It then asks
   **How should Arth Decisions decide?** (enforce — the recommended default,
   `off` on Local — / shadow / off; a human checkpoint asked in every mode) and writes `.claude/.arth-decisions.env`
   (`ARTH_DECISIONS_MODE=<choice>`, `ARTH_DECISIONS_BACKEND`, `ARTH_DECISIONS_BASE_URL`, `ARTH_DECISIONS_MODEL=jev-latest`,
   `ARTH_DECISIONS_OUTAGE_FALLBACK`, `ARTH_DECISIONS_HEALTH`) — no other project files. Only when
   Local is chosen does it also write per-user state in `~/.arthai/decisions/`: the
   verified runtime cache (`decisions-local-runtime.json`) and, after an explicit
   `detect-local --test-call`, the floor timings (`decisions-local-measurements.json`).
   They live in the user's home, not the project, because a committed project
   file must not be able to forge measurements or the engine version. A hosted
   setup (including the silent local probe) writes nothing there. When `STACK` is
   `claude-plus-local` it runs **after** `provider-setup` below, so the local
   runtime it shares is already up (System One adapter; `enforce` is never
   resolved for it, whatever was chosen).

Run them **in the order above** (intelligence first so memory's and the
router's OTEL exporters have a live :4319 to point at — but a missing
intelligence never blocks the others; F8).

**No login anywhere in this branch.** If any sub-skill's cloud path would ask
for a token or account, you took a wrong turn — local means the sub-skills'
local/self-hosted options only.

If one sub-skill fails or the user cancels it, report that product as skipped
and **continue with the remaining selections** — partial success is a valid
outcome (fail-open), and the user can re-run `/arth-setup` any time.

**Then, if `STACK` is `claude-plus-cloud` or `claude-plus-local`:** invoke
the internal **`provider-setup`** skill (Step 2b's contract — it reads
`stack` and asks no stack question of its own). A failure or cancel there
degrades to all-Claude and never blocks the products configured above.

### 3c: Combined health line

Finish with one briefing-style line per configured service — same style the
session bootstrap uses — probing each fresh (≤3s timeouts, ✗ is informational,
never an error):

```bash
# intelligence: the configured endpoint, identified as this HOME's stack (Step 1)
INTEL_LINE=$([ -n "$STATE_SH" ] && bash "$STATE_SH" intelligence || echo "unconfigured endpoint=none")
INTEL_EP=$(printf '%s\n' "$INTEL_LINE" | sed -n 's/.* endpoint=\([^ ]*\).*/\1/p')
case "${INTEL_LINE%% *}" in
  up)      i="✓ ($INTEL_EP)" ;;
  foreign) i="✗ (another service answers on $INTEL_EP; not this setup's Arth stack)" ;;
  *)       i="✗ (fallback: no telemetry)" ;;
esac
d_mode=$([ -f "$DECISIONS_LIB" ] && bash "$DECISIONS_LIB" status 2>/dev/null || echo off)
d_env="$REPO_ROOT/.claude/.arth-decisions.env"                       # the file the wrapper reads
[ -e "$d_env" ] || d_env="$REPO_ROOT/.claude/.arth-jev.env"              # legacy alias
d_backend=$(grep -E '^(ARTH_DECISIONS_BACKEND|JEV_BACKEND)=' "$d_env" 2>/dev/null | sort | head -1 | cut -d= -f2-)   # legacy alias
d_health=$(grep -E '^(ARTH_DECISIONS_HEALTH|JEV_HEALTH)=' "$d_env" 2>/dev/null | sort | head -1 | cut -d= -f2-)      # legacy alias
if [ "$d_mode" = off ]; then d="off"
elif [ "${d_health:-down}" = "ok" ]; then d="✓ ($d_mode, ${d_backend:-direct})"
else d="✗ (fallback: heuristics)"; fi
if [ "$EDITION" = pro ]; then
  m_mode=$(cat "$HOME/.arthai/memory-configured" 2>/dev/null || echo off)
  m=$([ "$m_mode" != "off" ] && [ -n "$m_mode" ] && echo "✓ ($m_mode)" || echo "✗ (fallback: local kg)")
  ROUTER_LINE=$(bash "$STATE_SH" router); ROUTER_EP=$(printf '%s\n' "$ROUTER_LINE" | sed -n 's/.* endpoint=\([^ ]*\).*/\1/p')
  r=$([ "${ROUTER_LINE%% *}" = up ] && echo "✓ ($ROUTER_EP)" || echo "✗ (fallback: static ladder)")
  echo "intelligence: $i · memory: $m · router: $r · Arth Decisions: $d"
else
  echo "intelligence: $i · Arth Decisions: $d · memory + routing: built in"
fi

# models — only when provider-setup applied the model-router settings for THIS project
# (~/.arthai/proxy/active.json). Same line the session briefing prints; ≤1 s, local only.
PX="$HOME/.arthai/proxy/active.json"
if [ -f "$PX" ] && grep -qF "\"project\": \"$(cd "$REPO_ROOT" && pwd -P)\"" "$PX"; then
  px_port=$(grep -E '^  "port": ' "$PX" | tr -dc '0-9'); px_prov=$(grep -E '^  "provider": ' "$PX" | sed -E 's/.*: "//; s/",?$//')
  px_sh=$(grep -E '^  "script": ' "$PX" | sed -E 's/.*: "//; s/",?$//'); [ -f "$px_sh" ] || px_sh="$HOME/.claude-agents/scripts/arth-proxy.sh"
  px=$(curl -fsS --max-time 1 "http://127.0.0.1:${px_port:-4000}/health/line?provider=$px_prov" 2>/dev/null || echo down)
  case "$px" in
    ok)      echo "models: proxy ✓ ($px_prov)" ;;
    warn\ *) echo "models: proxy ✓ ($px_prov) — ${px#warn }" ;;
    fail\ *) echo "models: proxy ✗ — ${px#fail }" ;;
    *)       echo "models: proxy ✗ — router not answering on 127.0.0.1:${px_port:-4000}; run: bash \"$px_sh\" start — or route back to Claude: bash \"$px_sh\" settings remove" ;;
  esac
fi
```

The `models:` line is about the **model router** (`scripts/arth-proxy.sh`,
open models for execution sub-agents) — a different thing from the Arth
Router product on `:8600`, which only makes routing *decisions*.

Only print lines for products the user selected (absent product = no line, no
noise). Remind the user: env vars load in **new** sessions.

### 3c-ii: Links to open

Right after the health line, print **one clickable link per configured
product** so the user can open what they just set up — only for products
selected in 3a, only URLs that answered a probe above (a ✗ product gets its
fallback note instead of a dead link):

```bash
echo "Open these:"
# The dashboard is published by the same container as the engine, so it is
# printed only when Step 1 identified the engine as this HOME's stack, at the
# host port Docker maps for it (never a hard-coded :3100 — a stack moved off the
# defaults, e.g. engine 4329 / dashboard 3110, prints its real URL).
INTEL_DASH=$([ -n "$STATE_SH" ] && bash "$STATE_SH" dashboard)
[ "$i" != "${i#✓}" ] && echo "  intelligence dashboard  ${INTEL_DASH:-(port not detected; see docker ps)}        (engine health: $INTEL_EP/api/health)"
if [ "$EDITION" = pro ]; then
  [ "$r" != "${r#✓}" ] && echo "  router                  $ROUTER_EP/health  (pools: $ROUTER_EP/policy/pools)"
  m_url=$(grep -E '^ARTH_MEMORY_API_URL=' "$REPO_ROOT/.claude/.arth-memory.env" 2>/dev/null | head -1 | cut -d= -f2- | tr -d '"')
  [ "$m" != "${m#✓}" ] && { [ -n "$m_url" ] && echo "  memory dashboard        ${m_url%/}/dashboard" || echo "  memory                  local store (FalkorDB) — /memory-setup prints the knowledge-base path; no browser UI locally"; }
fi
[ "$d" != "${d#✓}" ] && echo "  Arth Decisions          no browser UI — per-question stats: bash \"$DECISIONS_LIB\" stats"
```

End every local setup (any selection, including none) with one line pointing
at the docs:
`Docs: /arth-help <question> answers from the bundled docs; to undo this setup, see /arth-help how do I uninstall?`

When **Arth Decisions** was selected, `decisions-setup` has already printed its
*"Where you will see Arth Decisions act"* walkthrough (its Step 5b: triage router on
the next message, then `/qa`, `/pr`, `/ci-fix`, `/implement`, `/fix`,
`/review-pr`, `/autopilot`, `/incident`). Do not repeat it here; end with
the links and the new-session reminder.

The cloud path prints the same block with the per-service URLs from 4c
(`${ARTH_INGEST_URL}`, `${ARTH_MEMORY_API_URL%/}/dashboard`,
`${ARTH_ROUTER_URL}/health`) plus the dashboard UI
(`https://app.getarth.ai` for the reference deployment — substitute the
org's own).

### 3d: Record the posture

Additive only — this does not gate or change anything above. It exists so a
future generator (W1+) can decide apply-locally vs propose-centrally without
re-asking; absent, the behavior is exactly today's.

```bash
cfg="$HOME/.arthai/config.json"; mkdir -p "$HOME/.arthai"; [ -f "$cfg" ] || echo '{}' > "$cfg"
if command -v jq >/dev/null 2>&1; then tmp="$(mktemp)" && jq '.posture="single"' "$cfg" > "$tmp" && mv "$tmp" "$cfg"; fi
# `posture` is additive and read by nothing shipped today; `mode` (the memory tier) is never touched.
```

### 3e: Next step — offer /calibrate (every edition, last step)

The last step of every successful interactive setup (this local path, and
the cloud path after 4g). `/calibrate` reads the project once and writes
`.claude/project-profile.md` and `.claude/knowledge/`, which `/planning`,
`/implement`, `/fix` and the other work skills read. New users should run it
before those skills. This step works the same in the open and pro editions:
it is a deterministic file check plus one human checkpoint, never a gate.

```bash
REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
if [ -f "$REPO_ROOT/.claude/project-profile.md" ]; then
  echo "Project already calibrated (.claude/project-profile.md). Run /calibrate rescan after big changes."
elif [ "${CLAUDE_AUTOPILOT:-}" = "1" ] || [ "${CI:-}" = "true" ]; then
  echo "Next: run /calibrate"
else
  echo "CALIBRATE_ASK"
fi
```

The block decides; do not re-derive it. Print the line it prints, verbatim,
and end the setup there — unless it printed `CALIBRATE_ASK`:

- `Project already calibrated …` or `Next: run /calibrate` → that line is the
  last thing setup prints. Do not ask, do not offer to run /calibrate, in chat
  or otherwise (`Next: run /calibrate` is the non-interactive path:
  `CLAUDE_AUTOPILOT=1` or `CI=true`).
- `CALIBRATE_ASK` (not calibrated, interactive) → ask with AskUserQuestion (**CONTRACT** — ask
  it even in Auto Mode; it is a human checkpoint, not a stack-shaping
  question, so it does not count against the two-question ceiling):

  > **Run /calibrate now?** It reads your project once so `/planning`,
  > `/implement` and `/fix` follow your conventions.
  > 1. **Run /calibrate now (Recommended)**
  > 2. **Skip for now**

  - **Run /calibrate now** → invoke the `/calibrate` skill (no arguments:
    full calibration). Its own questions and checkpoints apply.
  - **Skip for now** → print `Next: run /calibrate` and end.

A failed or skipped calibration never changes the setup result above
(fail-open).

## Step 4: Cloud — one integrated product, SSO once

Cloud is **not à-la-carte**: it connects all three services + orchestrate as
one per-org product. No subset question. Explain this to the user before doing
anything:

> Cloud connects **intelligence + memory + router + orchestrate together** as
> one hosted product for your org. You sign in **once** — Google OAuth or an
> email magic-link in the browser — and receive one Arth JWT that every
> service validates (roles: owner/admin/member/viewer, carried in the token).
> No per-service accounts, ever.

### 4a: Detect the Arth Cloud deployment

The cloud posture needs the Arth Cloud identity service, which ships at cloud
GA. Detect its absence FIRST so the user gets a clear message instead of a
cryptic failure:

```bash
if [ -z "${ARTH_CLOUD_URL:-}" ]; then
  echo "cloud posture requires an Arth Cloud deployment — coming at cloud GA; use local for now"
  echo "(When your org has one, set ARTH_CLOUD_URL and re-run /arth-setup → cloud.)"
  # Offer to fall back: "Want to set up locally instead? Re-runs Step 2 → local."
  exit 0
fi
```

If unset, stop here cleanly (optionally offer the local path). Do NOT probe
random endpoints or invent a URL.

### 4b: SSO sign-in (browser flow)

With `ARTH_CLOUD_URL` set:

```bash
# Placeholder for the GA browser flow — the identity service issues the JWT;
# this skill only consumes it. Open the browser to the SSO entry point:
open "${ARTH_CLOUD_URL%/}/auth/login?flow=cli" 2>/dev/null || xdg-open "${ARTH_CLOUD_URL%/}/auth/login?flow=cli" 2>/dev/null \
  || echo "Open this URL in your browser: ${ARTH_CLOUD_URL%/}/auth/login?flow=cli"
```

The user completes Google OAuth or the email magic-link in the browser; the
flow hands back **one Arth JWT** (`sub` + `arth_role` + `arth_group_ids` +
`arth_scope_keys` — the dialect every service already validates). Capture it
as `ARTH_JWT`. Never write it anywhere except the namespaced env files below,
and never echo it in full.

### 4c: Write remote URLs + the one JWT into the namespaced env files

**Per-service URLs, not one base URL.** The deployed ALB routes by HOST
header: each service has its **own hostname** (memory answers on the
listener default; engine/ingest and router each have their own). A single
base URL with path prefixes (`$BASE/ingest`, `$BASE/memory`, `$BASE/router`)
does NOT reach the services. Collect the three per-service URLs from the
deployment (your org admin / the Arth Cloud console prints them). Example —
a reference deployment's per-service hostnames (substitute your
own deployment's):

```bash
export ARTH_MEMORY_API_URL="https://memory.getarth.ai"   # memory
export ARTH_INGEST_URL="https://ingest.getarth.ai"       # intelligence engine
export ARTH_ROUTER_URL="https://router.getarth.ai"       # router
# (dashboard UI lives at https://app.getarth.ai — not one of the three API vars)
```

```bash
# Var names match what the consumers read: _lib/arth-memory.sh and
# session-bootstrap.sh read ARTH_MEMORY_API_URL; _lib/route-task.sh and
# hooks/triage-router.sh read ARTH_ROUTER_URL; the OTEL exporter endpoint
# is written from ARTH_INGEST_URL.
for v in ARTH_INGEST_URL ARTH_MEMORY_API_URL ARTH_ROUTER_URL; do
  eval "val=\${$v:-}"
  if [ -z "$val" ]; then
    echo "$v is not set — cloud needs the per-service URL for each service"
    echo "(host-based routing: ask your org admin for the three hostnames, set the vars, re-run)"
    exit 0
  fi
done
```

Each product keeps its own namespaced env file — cloud config swaps file
contents, nothing else:

```bash
mkdir -p "$REPO_ROOT/.claude"

# Single source of truth: write the one JWT to ~/.arthai/.env ONCE as
# ARTH_PLATFORM_TOKEN. Every Arth service (otel export, memory REST, router)
# falls back to this value, so the team pastes the token in exactly one place.
# The namespaced files below still carry an explicit copy (they take precedence),
# but a plain `/router-setup` or `/memory-setup` run in a fresh repo now works off
# this shared token with no re-paste. chmod 600 — it is a bearer credential.
mkdir -p "$HOME/.arthai"
if [ -f "$HOME/.arthai/.env" ] && grep -q '^ARTH_PLATFORM_TOKEN=' "$HOME/.arthai/.env"; then
  # read-merge-write: replace the existing line, never duplicate it
  grep -v '^ARTH_PLATFORM_TOKEN=' "$HOME/.arthai/.env" > "$HOME/.arthai/.env.tmp"
  printf 'ARTH_PLATFORM_TOKEN=%s\n' "$ARTH_JWT" >> "$HOME/.arthai/.env.tmp"
  mv "$HOME/.arthai/.env.tmp" "$HOME/.arthai/.env"
else
  printf 'ARTH_PLATFORM_TOKEN=%s\n' "$ARTH_JWT" >> "$HOME/.arthai/.env"
fi
chmod 600 "$HOME/.arthai/.env"

cat > "$REPO_ROOT/.claude/.arth-otel.env" <<EOF
# Written by /arth-setup (cloud). Re-run /arth-setup to change.
OTEL_EXPORTER_OTLP_ENDPOINT="${ARTH_INGEST_URL%/}"
OTEL_EXPORTER_OTLP_PROTOCOL="http/json"
OTEL_EXPORTER_OTLP_HEADERS="Authorization=Bearer $ARTH_JWT"
EOF

cat > "$REPO_ROOT/.claude/.arth-memory.env" <<EOF
# Written by /arth-setup (cloud). Re-run /arth-setup to change.
# Key names match the consumers: session-bootstrap.sh sources ARTH_MEMORY_MODE /
# ARTH_MEMORY_API_URL / ARTH_MEMORY_API_TOKEN, and _lib/arth-memory.sh reads
# ARTH_MEMORY_API_URL + ARTH_MEMORY_API_TOKEN (sent as Authorization: Bearer).
ARTH_MEMORY_MODE="cloud"
ARTH_MEMORY_API_URL="${ARTH_MEMORY_API_URL%/}"
ARTH_MEMORY_API_TOKEN="$ARTH_JWT"
EOF
# The lib resolves the tier from ~/.arthai — record cloud mode there too so
# `arth-memory.sh mode` (and every skill gated on it) sees the cloud posture:
mkdir -p "$HOME/.arthai" && printf 'cloud\n' > "$HOME/.arthai/memory-configured"

# Router env: merge (read-merge-write, never clobber) into ~/.claude/settings.json.
# ARTH_ROUTER_API_TOKEN authenticates router calls (_lib/route-task.sh sends it
# as Authorization: Bearer, falling back to ARTH_MEMORY_API_TOKEN — the one
# platform JWT works for both services). The deployed router is fail-closed.
jq --arg url "${ARTH_ROUTER_URL%/}" --arg tok "$ARTH_JWT" \
  '.env = (.env // {}) + {"ARTH_ROUTER_URL": $url, "ARTH_ROUTER_API_TOKEN": $tok}' \
  "$HOME/.claude/settings.json" > "$HOME/.claude/settings.json.tmp" \
  && mv "$HOME/.claude/settings.json.tmp" "$HOME/.claude/settings.json"
```

Show the user what will be written and **confirm before writing** (these are
the same confirm-before-mutate checkpoints the per-product skills use).

### 4d: Verify all healths in one pass

```bash
for svc in "intelligence ${ARTH_INGEST_URL%/}/api/health" "memory ${ARTH_MEMORY_API_URL%/}/health" "router ${ARTH_ROUTER_URL%/}/health"; do
  set -- $svc
  curl -fsS --max-time 5 -H "Authorization: Bearer $ARTH_JWT" "$2" >/dev/null 2>&1 \
    && echo "$1: arth ✓ (cloud)" || echo "$1: arth ✗ (cloud endpoint unreachable — sessions fall back to stock behavior)"
done
```

A ✗ here is a warning, not a failure — F8 holds in the cloud too. Finish with
the combined health line and the "open a new session" reminder.

### 4e: Record the posture

Additive only — this does not gate or change anything above. It exists so a
future generator (W1+) can decide apply-locally vs propose-centrally without
re-asking; absent, the behavior is exactly today's.

```bash
cfg="$HOME/.arthai/config.json"; mkdir -p "$HOME/.arthai"; [ -f "$cfg" ] || echo '{}' > "$cfg"
if command -v jq >/dev/null 2>&1; then tmp="$(mktemp)" && jq '.posture="central"' "$cfg" > "$tmp" && mv "$tmp" "$cfg"; fi
# `posture` is additive and read by nothing shipped today; `mode` (the memory tier) is never touched.
```

### 4f: Models (from the stack answer)

If `STACK` is `claude-plus-cloud` or `claude-plus-local`, invoke the
internal **`provider-setup`** skill (Step 2b's contract). Under the central
posture its writes are proposals, never central mutations; keys stay
personal-machine secrets and members missing one are pointed at their org
admin (fail-open to Claude-only until it lands).

### 4g: Decisions (central)

Cloud is the integrated product, so **decisions** is included — but under
the central posture the online decision key is a **tenant secret held by the
central deployment**, never a per-user key. Invoke the internal
**`decisions-setup`** skill: it reads `posture: central`, collects and probes no
key, and writes `.claude/.arth-decisions.env` with `ARTH_DECISIONS_BACKEND=proxy` and
`ARTH_DECISIONS_BASE_URL=$ARTH_DECISIONS_URL` (the central Arth Decisions proxy hostname — a fourth
per-service URL, host-based routing like the three in 4c). `ARTH_DECISIONS_URL`
unset ⇒ one clear line, decisions stays off, nothing else changes
(fail-open). The mode comes from `decisions-setup`'s **How should Arth Decisions decide?**
question (enforce by default, `off` on Local); `/arth-setup switch <off|shadow|enforce>
decisions` changes it later without re-asking.

### 4h: Next step

End with **Step 3e** (offer `/calibrate`).

## Step 5: `switch <local|cloud|off> [intelligence|memory|router|decisions|all]` · `switch <shadow|enforce> decisions`

Switching **rewrites only the namespaced env files and re-probes**. It never
migrates or deletes data, never touches containers/volumes, and never touches
services it wasn't asked about. Local and cloud stacks are mutually
independent — the other posture's data sits untouched until you switch back.

In the open edition the products are `intelligence`, `decisions` and
`models`; `memory` / `router` answer `not part of this edition — memory and
routing are built in` and change nothing, and `cloud` answers `Central is
not part of this edition`.

Parse the target (`local` | `cloud` | `off`, or the Arth Decisions modes `shadow` |
`enforce`) and the product list (`all` = the default when no product is
given). `shadow` and `enforce` are **decisions-only** targets: with any other
product (or `all`) say `shadow/enforce apply to decisions only —
/arth-setup switch <mode> decisions` and change nothing. Then, per selected
product:

| Product | Its env surface (the ONLY thing switch touches) |
|---|---|
| intelligence | `.claude/.arth-otel.env` (+ the native OTEL block in `~/.claude/settings.json`, managed by `/otel-setup`) |
| memory (pro) | `.claude/.arth-memory.env` (+ `~/.arthai/memory-configured` marker / `~/.arthai/config.json` mode, managed by `/memory-setup`) |
| router (pro) | the `ARTH_ROUTER_URL`, `ARTH_ROUTER_API_TOKEN` (and `ARTH_ORG`) keys in the `env` block of `~/.claude/settings.json` |
| decisions | `.claude/.arth-decisions.env` (managed by `decisions-setup`; keys in `~/.arthai/.env` are never touched) |
| models (the stack answer — `off` only) | `ANTHROPIC_BASE_URL` + `ANTHROPIC_DEFAULT_SONNET_MODEL` in the `env` block of `.claude/settings.local.json`, `model-policy.override.yml`, `~/.arthai/proxy/config.{yaml,json}` and the model-router process — all managed by `provider-setup` |

- **`switch local <products>`** → rewrite each product's env surface to the
  local endpoints (`http://localhost:4319`, local memory config, `http://localhost:8600`),
  removing any cloud URL/JWT lines. If a product was never set up locally,
  say so and point at the per-product skill (or `/arth-setup` → local) instead
  of guessing config.
- **`switch cloud <products>`** → requires `ARTH_CLOUD_URL` + a valid JWT
  (Step 4a/4b — same GA gate and message apply) **and the per-service URLs**
  (`ARTH_INGEST_URL` / `ARTH_MEMORY_API_URL` / `ARTH_ROUTER_URL` — Step 4c's
  host-based-routing check). Rewrite the env surfaces to the per-service URLs
  + the JWT, exactly as Step 4c.
- **`switch off <products>`** → **remove** the env files / keys:

```bash
# per selected product; confirm the list with the user first
rm -f "$REPO_ROOT/.claude/.arth-otel.env"      # intelligence
rm -f "$REPO_ROOT/.claude/.arth-memory.env"    # memory
jq 'if .env then .env |= (del(.ARTH_ROUTER_URL) | del(.ARTH_ROUTER_API_TOKEN) | del(.ARTH_ORG)) else . end' \
  "$HOME/.claude/settings.json" > "$HOME/.claude/settings.json.tmp" \
  && mv "$HOME/.claude/settings.json.tmp" "$HOME/.claude/settings.json"   # router
# decisions → invoke `decisions-setup off`: sets ARTH_DECISIONS_MODE=off in .claude/.arth-decisions.env (file kept, keys untouched)
# models    → invoke `provider-setup off`: removes exactly the two settings keys it added (prior values
#             restored), THEN stops the model router, then deletes the override + proxy config (keys untouched)
```

  `switch off models` is accepted on its own, and `switch off all` includes
  it whenever `~/.arthai/proxy/active.json` or `~/.arthai/proxy/config.yaml`
  exists — a session must never be left pointing at a stopped router.
  `local` / `cloud` have no meaning for models: changing the model lane is
  re-running `/arth-setup` and answering the stack question.

  The next session is the stock toolkit for those products (default-mode row:
  markdown KB, `kg-query`, static routing ladder, heuristic gates). Containers
  keep running and data stays put — `off` is a config change, not an
  uninstall. `switch local decisions` / `switch cloud decisions` re-run
  `decisions-setup` under the target posture (hosted or local backend from the
  stack answer; `proxy` centrally) — same rule, env file only.
- **`switch <off|shadow|enforce> decisions`** → invoke `decisions-setup <mode>`:
  it rewrites the `ARTH_DECISIONS_MODE=` line of `.claude/.arth-decisions.env` and **asks
  nothing else** — no posture, no stack, no key, no mode question. If the
  env file is absent (decisions never set up here) it says so and stops;
  run `/arth-setup` → decisions first. `enforce` on a local backend is
  written as asked but resolves to `shadow` (the wrapper's lock). The
  report line shows the resolved mode: `Arth Decisions: ✓ (<mode>, <backend>)`.

After any switch, **re-probe** (the Step 3c health line, only for the touched
products) and report the new posture per product. Show the exact files/keys
you are about to rewrite and confirm before writing.

## Step 6: `uninstall [intelligence|memory|router|decisions|all] [--purge-data]`

Uninstall removes **exactly what the setup skills created**: running
services, env files, the keys setup added to `~/.claude/settings.json`, and
MCP registrations. Uninstalling one product leaves the others fully working;
uninstalling all returns the toolkit to stock.

The mechanical parts run through `arth-uninstall.sh` next to this skill:

```bash
UNINST=""
for c in "${CLAUDE_PLUGIN_ROOT}/commands/arth-uninstall.sh" \
         "${CLAUDE_PLUGIN_ROOT}/skills/arth-setup/arth-uninstall.sh" \
         "$HOME/.claude-agents/skills/arth-setup/arth-uninstall.sh" \
         "$REPO_ROOT/skills/arth-setup/arth-uninstall.sh"; do
  [ -f "$c" ] && { UNINST="$c"; break; }
done
```

**Confirm the product list with the user before removing anything** (show
exactly which services stop and which files and keys will go). Then, per
product, **in this order**:

1. **Stop the service first** (data is kept; never `down -v`). Files are
   deleted only after this, so nothing keeps running against removed config:

   | Product | Stop (keeps data) |
   |---|---|
   | intelligence | `bash "$UNINST" down` — the same as `docker compose -f ~/.arthai/docker-compose.yml down` (plus `--project-directory ~/.arthai` and the override file when present); data survives in the stack's volume |
   | memory | `docker stop arth-memory-falkordb && docker rm arth-memory-falkordb` (data survives in the `arth-memory-data` volume) |
   | router | `docker rm -f arth-router` (Docker) or stop the venv process; config/DB survive in `~/.arthai/arth-router/` |
   | decisions | nothing to stop — no container, no process; the decision log survives in `.claude/qa-knowledge/decisions.jsonl` |
   | models | `provider-setup off` (step 2) stops the model router itself. Nothing was ever installed to auto-start; the session-start hook only restarts the router for a project `active.json` still names, and `settings remove` deletes that marker first. Keys, descriptors, conformance records, `~/.arthai/proxy/proxy.log` and the cost ledger survive |

   A stop that fails (Docker not running, container already gone) is
   reported in one line and the uninstall continues.
2. **Remove the env surface** — same table as Step 5 (`switch off` semantics).
3. **Remove the keys setup added to the global `~/.claude/settings.json`**
   with `bash "$UNINST" settings <product>` (`intelligence`, `router`,
   `memory`, or `all`). It backs the file up first
   (`settings.json.bak-arth-uninstall-<timestamp>`, never overwriting one)
   and removes only keys we added:
   - intelligence: `OTEL_EXPORTER_OTLP_ENDPOINT` only when it is our
     endpoint (loopback `:4319`, or the endpoint in `.claude/.arth-otel.env`),
     and then `CLAUDE_CODE_ENABLE_TELEMETRY`, `OTEL_EXPORTER_OTLP_PROTOCOL`,
     `OTEL_METRICS_EXPORTER`, `OTEL_LOGS_EXPORTER`, `OTEL_TRACES_EXPORTER`
     only while they still hold the values `/otel-setup` writes, plus an
     `Authorization=Bearer…` `OTEL_EXPORTER_OTLP_HEADERS`. A user's own
     endpoint and every other key are kept. Without this, Claude Code keeps
     exporting to a stopped `:4319` in every folder.
   - router: `ARTH_ROUTER_URL`, `ARTH_ROUTER_API_TOKEN`, `ARTH_ORG`.
   - memory: `FALKORDB_PORT`.

   Show its `backup:` / `removed:` lines to the user. If `/otel-setup`
   wrote the legacy `# --- arth-otel-begin ---` block to a shell profile,
   say so and print the `sed` line that removes it; do not edit the profile
   yourself.
4. **Remove MCP registrations** — ONLY entries the setup skills created:
   - memory: the `.mcpServers["arth-memory"]` block in
     `.claude/settings.local.json` (if present):
     ```bash
     jq 'if .mcpServers then del(.mcpServers["arth-memory"]) else . end' \
       "$REPO_ROOT/.claude/settings.local.json" > tmp.$$ && mv tmp.$$ "$REPO_ROOT/.claude/settings.local.json"
     ```
   - intelligence / router / decisions / models: no MCP entries today —
     nothing to remove. For models, step 2 is `provider-setup off`. For decisions, invoke `decisions-setup uninstall` (removes
     `.claude/.arth-decisions.env`; keys, decision log and locks stay).
   - Never touch any other `mcpServers` entry, hook, or settings key —
     if you can't prove setup created it, leave it.
5. **Also remove the memory marker** (`~/.arthai/memory-configured`) and set
   `mode=off` in `~/.arthai/config.json` — the same revert `/memory-setup off`
   performs (store preserved).

### Data volumes — the `--purge-data` gate (typed confirmation REQUIRED)

Data volumes are **NEVER** removed unless BOTH of these hold:

1. The user passed `--purge-data` explicitly on the command line, AND
2. The user completes a **typed confirmation**: use AskUserQuestion to present
   exactly what would be destroyed (volume names, what's in them, that this is
   irreversible), with the options **"Cancel — keep my data" (default)** and
   **"I understand — I will type the confirmation phrase"**. If they choose the
   second, require them to type, verbatim in chat,
   `purge <product>` (e.g. `purge memory`) — and proceed ONLY on an exact
   match. Anything else = cancel, data untouched.

The volume names shown in that prompt are the **real** ones. Compose
prefixes a declared volume with its project name, so the stack's
`arthai_data` is really `arthai_arthai_data`. List them with:

```bash
bash "$UNINST" volumes     # volumes labelled com.docker.compose.project=<the ~/.arthai project>
```

Only after both gates pass, print-and-run (with the user watching) the
destructive commands for the confirmed products only. Each one checks that
the volume is really gone and says so:

```bash
bash "$UNINST" purge-volumes   # intelligence — all telemetry/sessions; prints "removed: <name>" or "NOT removed: <name>"
docker volume rm arth-memory-data && ! docker volume inspect arth-memory-data >/dev/null 2>&1 && echo "removed: arth-memory-data"   # memory — the whole org store
rm -rf ~/.arthai/arth-router        # router — catalog, policy, decision DB, audit log
rm -f .claude/qa-knowledge/*decisions.jsonl .claude/qa-knowledge/*-locks.json   # decisions — the shadow/enforce calibration rows and locks (current and pre-rename file names)
```

A `NOT removed` line is reported as a failure (usually a container still
holds the volume; step 1 stops it), never as done.

Without `--purge-data`, do not even offer these commands beyond mentioning the
flag exists.

Finish by re-running the state detection (Step 1) and showing the after
picture: remaining products still healthy, uninstalled ones showing the stock
fallback — the proof that removal was surgical.

## Cost

Negligible for the umbrella itself — inline bash (curl/jq) + AskUserQuestion.
The delegated per-product skills carry their own (also negligible) costs;
`decisions-setup` adds its Done / Skip key checkpoint and its mode question.
`/arth-setup local` asks nothing. No agent spawns.

## Step 7: `/arth-setup local` — non-interactive local setup

One command, no questions. Typing `/arth-setup local` **is** the user's
answer to every question this flow would ask, so Steps 2, 2b and 3a are not
asked; the defaults below are the answers. It installs exactly:

| Part | What runs | Default answers used |
|---|---|---|
| Posture + stack | run the Step 2b stack write with `STACK=claude-only` and the Step 3d posture write (`~/.arthai/config.json`; other keys kept) | Local, Claude only |
| Intelligence | invoke **`/otel-setup`** and answer its questions with: **Local** (Docker, through its loopback start gate), depth **Full**, scope **Global**, auto-tagging **No** | as listed |
| Arth Decisions | nothing is written; it stays **Off** (no key). Print `Arth Decisions: off (turn on later: /arth-setup → Arth Decisions, Online or Local)` | Off |
| Memory (built in) | `mkdir -p .claude/knowledge/shared`, then run `kg-ingest.sh` from the knowledge-graph skill if it is installed (builds `.claude/knowledge/graph/graph.jsonl`; an empty KB is fine) | — |
| Routing (built in) | nothing to install: the triage ladder and `model-policy.yml` ship with the toolkit; the model router stays off (Claude only) | — |

It never invokes `/memory-setup`, `/router-setup`, `provider-setup` or
`decisions-setup`, in any edition. `/otel-setup`'s own safety steps still run as
written (LAN-exposure migration, compose backup, start gate); only its
*questions* are pre-answered. If Docker is missing or the stack fails to
start, report `intelligence: ✗ (<reason>)`, still do the built-in parts,
and exit normally (fail-open).

Order: Step 2b's write (`STACK=claude-only`), `/otel-setup` with the
answers above, Step 3d's write, then the built-in parts:

```bash
REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
mkdir -p "$REPO_ROOT/.claude/knowledge/shared"
KG=""; for c in "$REPO_ROOT/.claude/skills/knowledge-graph/kg-ingest.sh" \
    "${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/kg-ingest.sh" \
    "$HOME/.claude-agents/skills/knowledge-graph/kg-ingest.sh"; do [ -f "$c" ] && { KG="$c"; break; }; done
[ -n "$KG" ] && (cd "$REPO_ROOT" && bash "$KG" >/dev/null 2>&1) || true
```

Finish with the Step 3c health line (it uses the configured endpoint and
reports `foreign` for a service that is not this setup's), the Step 3c-ii
links and its `Docs: /arth-help …` line, the new-session reminder, and then
the Step 3e next step **without its question**: print
`Next: run /calibrate` when `.claude/project-profile.md` is missing, or the
already-calibrated line when it exists. `/arth-setup local` never asks.
Expected open-edition line:

```
intelligence: ✓ (http://localhost:4319) · Arth Decisions: off · memory + routing: built in
```
