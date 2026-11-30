---
name: decisions-setup
description: "Internal plumbing: sets up Arth Decisions (the `decisions` product) behind /arth-setup. Entered from /arth-setup's product checkbox — users never type this command; re-running /arth-setup is the single door for changing anything. Reads posture + stack from ~/.arthai/config.json and asks NO stack-shaping question; offers only backends whose key is already present, sends the user to a terminal-side helper (scripts/arth-keys.sh) for key entry — the key never passes through the chat — with probe-on-key-entry (one `decisions.sh ask` against a fixture question, silent on success), asks one mode question (enforce — the recommended default — / shadow / off), and writes .claude/.arth-decisions.env. `off|shadow|enforce` sets ARTH_DECISIONS_MODE in that file without re-asking, `uninstall` removes the env file; keys are never touched."
user-invocable: false
arguments: "<off|shadow|enforce|uninstall>"
---

# Arth Decisions Setup (internal — the `decisions` product step)

**This is not a user-facing slash command.** The user-facing surface is
`/arth-setup`: its two questions (posture, then stack) plus the **decisions**
checkbox in Step 3a. Ticking that checkbox is the consent and the only
stack-shaping input this skill needs — it asks **no** stack-shaping question
of its own (the two-question ceiling, build-plan §3-W3 / Arth Decisions plan item 0.5).
It does ask two **human checkpoints** of its own kind: *Done / Skip* after
sending the user to a terminal for key entry (Step 2a), and *How should Arth
Decisions decide?* (Step 4b; enforce is the recommended default, `off` on Local)
— a mode choice, not a stack choice, and never an Arth Decisions gate. On Local it adds two
more: which runtime (when both are up) and which model (Step 3a).
It is also invocable by other skills and re-runnable any time: re-running is
how an added key upgrades the backend in place.

**The key never passes through the chat.** Inside Claude Code's Bash tool
there is no TTY, so a `read -rs` here never runs; the only safe place for a
paste is the user's own terminal. Every key step below prints the exact
`scripts/arth-keys.sh set <NAME>` command for the user to run there, waits
on one Done / Skip question, then detects the key **by name** in
`~/.arthai/.env`. Never ask the user to paste a key into the chat, never
`cat`/`grep` a value, never read one into a variable.

**Fail-open contract:** every probe has a short timeout (≤5 s); an absent
key, dead endpoint, missing local runtime or failed probe degrades to today's
behaviour (`ARTH_DECISIONS_MODE=off` ⇒ callers never invoke `ask`) — never an error,
never a block. Nothing here is a dependency.

**Division of responsibility:** `skills/_lib/decisions.sh` is the ONLY caller of
the API (decisions-guard.md §1). This skill never POSTs anywhere; its one liveness
check *is* a `decisions.sh ask`. Contract: `skills/_lib/decisions-guard.md` (env keys,
mode ladder, backends, decisions §0).

## Step 0: Arguments, posture, stack

`off` / `shadow` / `enforce` → jump to **Step 6** (set the mode, nothing
else). `uninstall` → jump to **Step 7**.

```bash
CFG="$HOME/.arthai/config.json"
POSTURE=$(python3 -c "import json;print(json.load(open('$CFG')).get('posture',''))" 2>/dev/null || echo "")
STACK=$(python3 -c "import json;print(json.load(open('$CFG')).get('stack',''))" 2>/dev/null || echo "")
REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
DECISIONS="$(r="${CLAUDE_PLUGIN_ROOT}"; echo "${r:-$HOME/.claude-agents}")/skills/_lib/decisions.sh"
[ -f "$DECISIONS" ] || DECISIONS="$REPO_ROOT/skills/_lib/decisions.sh"
# The env file the wrapper READS: the new name when it exists (it then wins as a
# whole file), else the legacy one. Every write and switch targets that file.
ENV_FILE="$REPO_ROOT/.claude/.arth-decisions.env"
LEGACY_ENV_FILE="$REPO_ROOT/.claude/.arth-jev.env"                     # legacy alias
[ -e "$ENV_FILE" ] || [ ! -e "$LEGACY_ENV_FILE" ] || ENV_FILE="$LEGACY_ENV_FILE"
# The terminal-side key helper — same two install paths as the wrapper.
KEYS_SH="$(r="${CLAUDE_PLUGIN_ROOT}"; echo "${r:-$HOME/.claude-agents}")/scripts/arth-keys.sh"
[ -f "$KEYS_SH" ] || KEYS_SH="$REPO_ROOT/scripts/arth-keys.sh"
```

- `STACK` absent → treat as `claude-only` (N1: absent config is today's
  behaviour). **Never ask** — the stack question belongs to `/arth-setup`.
- `POSTURE=central` → **Step 4** (no per-user key; the central proxy holds
  the tenant secret).
- `STACK=claude-plus-local` → **Step 3** (local System One adapter,
  shadow-only).
- `claude-only` / `claude-plus-cloud` → **Step 1** then **Step 2** (hosted).
- **Every other STACK** runs Step 1 (key detection by name) first.
  - **A hosted backend key is present** (`HAS_DIRECT`, `HAS_CF` or
    `HAS_VERCEL` is `yes`) → today's hosted flow, unchanged: no local probe,
    no backend question, nothing written under `~/.arthai/decisions`. A hosted user
    who wants Local picks it by re-running `/arth-setup` and choosing the
    local stack (`claude-plus-local`).
  - **No hosted backend key** → run Step 3's block as a **probe only** (silent,
    ≤3 s per runtime, fail-open): it sets and writes nothing, and Step 3a's
    `detect-local --json` runs **without `--save`**, so the probe writes no
    cache. No runtime ready → the hosted flow below runs exactly as before. A
    runtime ready (a runtime counts as ready only once Step 3a's `detect-local`
    has verified it) → ask one AskUserQuestion,
    "Which backend should Arth Decisions use?", with exactly two options in
    this order: (1) the hosted backend Step 2 would pick, labelled as Step 2
    labels it, then (2) "Local: your model". Picking (1) continues the hosted
    flow unchanged (Step 2a key entry); picking (2) moves to Step 3's write
    path. Phase 6 may refine the wording; it must keep this order and these
    two outcomes.

Note the asymmetry with `provider-setup`: `claude-only` still gets hosted
Arth Decisions — the decision layer is not an execution lane, so "all-Claude" says
nothing about it. Only the *checkbox* opts in.

## Step 1: Detection pass (silent, fail-open)

Keys are detected by **NAME only** — the value is never read into a
variable, echoed, logged, or passed through an LLM prompt.

```bash
key_present() {  # $1 = env var NAME
  [ -n "$(printenv "$1" 2>/dev/null)" ] && return 0
  [ -f "$HOME/.arthai/.env" ] && grep -qE "^(export +)?$1=" "$HOME/.arthai/.env"
}
HAS_DIRECT=$(key_present TYPESAFE_API_KEY && echo yes || echo no)
HAS_CF=$(key_present CLOUDFLARE_API_TOKEN && key_present CLOUDFLARE_ACCOUNT_ID && echo yes || echo no)
HAS_VERCEL=$(key_present AI_GATEWAY_API_KEY && echo yes || echo no)
```

Backend facts come from `providers/typesafe-jev.yml` (`backends:` map —
endpoints, env names, model aliases). This skill never hard-codes a URL
that the descriptor already carries. `decisions.sh` is stdlib-only (no YAML) and
does not read the descriptor itself: it takes the endpoint from the
`ARTH_DECISIONS_BASE_URL` this skill writes (Step 5) and falls back to the same §0
defaults compiled into `decisions.py`. Keep the two in step when editing either.

## Step 2: Hosted path — backend from the keys present, no picker

Selection is mechanical (decisions-guard §0), so there is nothing to ask:

| Keys present | `ARTH_DECISIONS_BACKEND` | `ARTH_DECISIONS_OUTAGE_FALLBACK` |
|---|---|---|
| `TYPESAFE_API_KEY` | `direct` | `cloudflare` when `HAS_CF=yes`, else empty |
| no direct key, but Cloudflare pair | `cloudflare` | empty |
| only `AI_GATEWAY_API_KEY` | `vercel` | empty |
| none | → **Step 2a** guided entry for `TYPESAFE_API_KEY` (direct is the primary) | — |

`vercel` is offered only when its key exists — never suggested as the key to
go and create. Cloudflare and Vercel do not share the direct wire format;
`decisions.sh` normalises every answer to the direct shape before validation and
logging, and `stats` are kept per backend, so a fallback answer never
inherits the primary's thresholds.

### Step 2a: Guided key collection — in the user's terminal, never in the chat

Key collection is a setup responsibility, not a user precondition —
`~/.arthai/.env` is an implementation detail the user never hand-edits: the
helper writes it (umask 177, mode 600, replace-by-name).

1. Print where to create the key (`https://typesafe.ai` → API keys) and what
   it costs: **$0.042 per 1M input tokens, output free** (descriptor pricing;
   a gate question is ~1–8k tokens ⇒ well under a cent per decision).
2. Print the **exact command for the user to run in a separate terminal
   window** — both install paths, the one matching this install first. The
   helper prompts there with a non-echoing `read -rs`, so the value never
   touches the chat, the transcript, or shell history:
   ```bash
   echo "In a separate terminal, run (input is hidden there):"
   echo "  bash \"$KEYS_SH\" set TYPESAFE_API_KEY"
   echo "  # symlink install: bash ~/.claude-agents/scripts/arth-keys.sh set TYPESAFE_API_KEY"
   echo "  # plugin install:  bash \"${CLAUDE_PLUGIN_ROOT}/scripts/arth-keys.sh\" set TYPESAFE_API_KEY"
   echo "  # all keys at once (online decisions, Cloudflare pair, Vercel, Fireworks): bash \"$KEYS_SH\" wizard"
   ```
   The `wizard` form walks every known name with Enter-to-skip, so a user
   who already has several keys enters them in one sitting; detection below
   is by name either way.
3. Ask **one** question and wait (a CONTRACT — ask it as written, in every
   mode; it is a human checkpoint, never an Arth Decisions gate):
   ```
   AskUserQuestion:
     "Run that in a terminal, then pick:"
     options:
       - "Done" — the key is stored; setup detects it by name and continues
       - "Skip for now" — leave decisions off; re-run /arth-setup → decisions any time
   ```
   - **Skip for now** → clean stop for this product: nothing is written,
     everything else `/arth-setup` configured is untouched.
   - **Done** → detect **by name** (`key_present TYPESAFE_API_KEY`, Step 1).
     Still missing → say so once (`TYPESAFE_API_KEY is not in ~/.arthai/.env
     yet — the command above stores it`) and ask the same two options **once
     more**. A second miss is a clean stop for this product, never an error.
4. **Liveness-check before writing the env file** — one `ask` against the
   fixture question with `ARTH_DECISIONS_FAKE_RESPONSES` **unset** (this must reach the
   real backend) and the mode forced to `shadow` for the probe process only
   (the ladder's top rung is the env var, and `ask` refuses `off`). The
   wrapper reads `~/.arthai/.env` itself: no key value in the process env,
   no value in this transcript.
   ```bash
   PROBE_Q="$(r="${CLAUDE_PLUGIN_ROOT}"; echo "${r:-$HOME/.claude-agents}")/skills/decisions-setup/decisions/probe.json"
   [ -f "$PROBE_Q" ] || PROBE_Q="$REPO_ROOT/skills/decisions-setup/decisions/probe.json"
   PROBE_STATE="$(mktemp)"
   printf '{"probe":"ok","source":"decisions-setup"}\n' > "$PROBE_STATE"
   env -u ARTH_DECISIONS_FAKE_RESPONSES ARTH_DECISIONS_MODE=shadow ARTH_DECISIONS_BACKEND=direct ARTH_DECISIONS_TIMEOUT_MS=5000 ARTH_DECISIONS_STATE_DIR="$(mktemp -d)" bash "$DECISIONS" ask "$PROBE_STATE" "$PROBE_Q" --skill decisions-setup --step probe >/dev/null 2>"$PROBE_STATE.err"
   PROBE_RC=$?
   rm -f "$PROBE_STATE"
   ```
   `ARTH_DECISIONS_STATE_DIR` points at a throwaway dir so the probe's log row never
   lands in the project's `decisions.jsonl` (it is not a gate decision).
5. Verdict — **probing is not a user ritual**; it surfaces as at most one line:
   - `PROBE_RC=0` → print nothing, continue (the env file is written in
     Step 5).
   - `PROBE_RC≠0` → print the wrapper's one stderr line
     (`Arth Decisions: <reason>`, e.g. `Arth Decisions: 401 unauthorized`) and **do not write the
     env file** — decisions is never enabled on a dead key. Offer once to
     replace it: print the same `set TYPESAFE_API_KEY` command (the helper
     replaces the line), ask the same Done / Skip question, re-probe. A
     second failure is a clean stop (`decisions` stays off, everything else
     `/arth-setup` configured is untouched); mention that
     `arth-keys.sh unset TYPESAFE_API_KEY` removes the dead value.

   The key is stored under the descriptor's `auth_env` NAME; every other
   surface (env file, briefing line, decision log, this transcript)
   references the name only.

### Step 2a.5: Backup backend for outages (one question, optional)

Runs only on the hosted path when `ARTH_DECISIONS_BACKEND=direct` and **no** fallback
key is present (`HAS_CF=no` and `HAS_VERCEL=no`). When a Cloudflare pair or
a Vercel key already exists, the fallback is derived from it (Step 2) and
nothing is asked. This is a contract prompt: ask it as written, in every
mode.

```
AskUserQuestion:
  "Add a backup backend for outages? When the online endpoint times out or
   fails three times in a row, the toolkit stops asking it for five minutes;
   with a backup it asks the backup instead of falling back to today's
   heuristics. Both backups reach the same Arth Decisions model through a gateway."
  options:
    - "Skip for now (Recommended)" — falls back to today's path on outages; add one later by re-running /arth-setup → decisions
    - "Cloudflare Workers AI" — needs CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID (Workers AI enabled); envelope implemented from the docs, verified by the probe below
    - "Vercel AI Gateway" — needs AI_GATEWAY_API_KEY; envelope implemented from the docs, verified by the probe below
```

On **Skip** continue to Step 2b. Otherwise collect the key(s) exactly like
Step 2a — print the terminal command(s), **one Done / Skip question**, then
detect by name (one `set` per name; the Cloudflare pair is two commands
behind one question):

```bash
# Cloudflare Workers AI (two names). Where they come from: the account id is the
# 32-hex string after dash.cloudflare.com/ in any dashboard URL (also "Account ID"
# in the Workers & Pages overview sidebar); the token is created at My Profile →
# API Tokens → Create Token → "Workers AI" template (Account · Workers AI · Read).
echo "In a separate terminal, run (input is hidden there):"
echo "  bash \"$KEYS_SH\" set CLOUDFLARE_API_TOKEN"
echo "  bash \"$KEYS_SH\" set CLOUDFLARE_ACCOUNT_ID"
# Vercel AI Gateway (one name): vercel.com → your team → AI Gateway → API keys
echo "  bash \"$KEYS_SH\" set AI_GATEWAY_API_KEY"
# or every known name in one sitting:
echo "  bash \"$KEYS_SH\" wizard"
```

Same rule as Step 2a: after **Done**, a name still missing is said once
(both names for Cloudflare) and the two options are offered once more; a
second miss continues **without a backup** (the primary is unaffected). Then
probe the **backup** backend by forcing it for the probe process only — the
wrapper reads the key(s) from `~/.arthai/.env` by name:

```bash
# Cloudflare
env -u ARTH_DECISIONS_FAKE_RESPONSES ARTH_DECISIONS_MODE=shadow ARTH_DECISIONS_BACKEND=cloudflare ARTH_DECISIONS_TIMEOUT_MS=5000 ARTH_DECISIONS_STATE_DIR="$(mktemp -d)" bash "$DECISIONS" ask "$PROBE_STATE" "$PROBE_Q" --skill decisions-setup --step probe-backup >/dev/null 2>"$PROBE_STATE.err"
# Vercel
env -u ARTH_DECISIONS_FAKE_RESPONSES ARTH_DECISIONS_MODE=shadow ARTH_DECISIONS_BACKEND=vercel ARTH_DECISIONS_TIMEOUT_MS=5000 ARTH_DECISIONS_STATE_DIR="$(mktemp -d)" bash "$DECISIONS" ask "$PROBE_STATE" "$PROBE_Q" --skill decisions-setup --step probe-backup >/dev/null 2>"$PROBE_STATE.err"
```

- `PROBE_RC=0` → set `ARTH_DECISIONS_OUTAGE_FALLBACK=cloudflare|vercel` for Step 5,
  print one line `decisions: backup <backend> ✓`.
- `PROBE_RC≠0` → print the wrapper's one stderr line, set **no** fallback,
  and continue without a backup (the primary is unaffected). Offer one
  retry (same command, same question). A dead backup is never wired in;
  `arth-keys.sh unset <NAME>` removes the value.

The backup is only ever used the way `decisions-guard.md` §0 says: one hop in skill
context after a primary outage, and directly while the circuit is open;
hooks never hop. Its answers are logged with `backend=<backup>` and
calibrate per backend, so a backup answer never inherits the primary's
thresholds.

### Step 2b: Probe the chosen backend when its key was already present

A key that was present before this run is probed the same way (Step 2a
item 4 with the resolved `ARTH_DECISIONS_BACKEND` — the wrapper reads `~/.arthai/.env`
itself). `PROBE_RC=0` ⇒ `ARTH_DECISIONS_HEALTH=ok`;
otherwise `ARTH_DECISIONS_HEALTH=down` with the one-line reason — the env file is still
written in shadow so the next session's briefing shows
`decisions: ✗ (fallback: heuristics)` instead of silently forgetting the
product. Nothing is deleted; re-running `/arth-setup` re-probes.

### Step 2c: Re-entrancy — adding a key later upgrades in place

Nothing watches `~/.arthai/.env`; detection happens only when this step runs.
The day the Cloudflare pair (or the Vercel key) lands in `~/.arthai/.env`,
re-running `/arth-setup` → decisions adds `ARTH_DECISIONS_OUTAGE_FALLBACK=<backend>` to
the env file without re-asking anything; Step 2a.5 is skipped whenever a
fallback key is already present, and a backup added there is written once
and never re-asked.

## Step 3: Local path — the System One adapter on the runtime already chosen

"One local runtime, ever": the local preset means the runtime `provider-setup`
chose for execution also answers Arth Decisions questions, through the System One
adapter (`docs/proposals/decisions-platform-integration.md` §6). This backend is
**uncalibrated** (emulated distribution) so its mode is **locked to
`shadow`** — `decisions.sh mode` never resolves `enforce` for `ARTH_DECISIONS_BACKEND=local`,
whatever the switch ladder says; the lock is enforced in the wrapper, not
here.

```bash
# Detect-first (≤3 s each). Literal 127.0.0.1 only — never `localhost`, which a
# resolver may map to a LAN or IPv6 address. A runtime is offered only when it
# answers on loopback AND its US-1 probe outcome (tests/manual/decisions-local-probe.py)
# is A or B; outcome C, "pending" or no record means "not offered".
OUTCOMES="$(r="${CLAUDE_PLUGIN_ROOT}"; echo "${r:-$HOME/.claude-agents}")/skills/_lib/decisions/local-probe-outcome.json"
[ -f "$OUTCOMES" ] || OUTCOMES="$REPO_ROOT/skills/_lib/decisions/local-probe-outcome.json"
# Test suites only: ARTH_DECISIONS_LOCAL_OUTCOMES is honoured solely together with ARTH_DECISIONS_TEST=1.
[ "${ARTH_DECISIONS_TEST:-}" = 1 ] && [ -n "${ARTH_DECISIONS_LOCAL_OUTCOMES:-}" ] && OUTCOMES="$ARTH_DECISIONS_LOCAL_OUTCOMES"
probe_outcome() { python3 -c "import json,sys;print(json.load(open(sys.argv[1])).get(sys.argv[2],'C'))" "$OUTCOMES" "$1" 2>/dev/null || echo C; }
local_state() {  # $1 = runtime name, $2 = loopback port → ready | no_model | unverified | not_responding
  case "$(probe_outcome "$1")" in A|B) ;; *) echo unverified; return ;; esac
  # No proxy (a proxy env var must never route the probe). A 2xx alone is not enough:
  # the body must be JSON listing at least one model, else the runtime is up with "no model".
  BODY=$(curl -fsS --noproxy '*' --max-time 3 "http://127.0.0.1:$2/v1/models" 2>/dev/null) || { echo not_responding; return; }
  printf '%s' "$BODY" | python3 -c "import json,sys;d=json.load(sys.stdin).get('data');sys.exit(0 if isinstance(d,list) and d else 1)" 2>/dev/null \
    && echo ready || echo no_model
}
local_msg() {  # $1 = lmstudio|ollama, $2 = state: the one user-facing line for a runtime that is not ready
  case "$1" in lmstudio) NAME="LM Studio"; PORT=1234 ;; *) NAME="Ollama"; PORT=11434 ;; esac
  case "$2" in
    unverified) echo "Local isn't available for $NAME yet (not verified)" ;;
    not_responding) echo "$NAME not responding on 127.0.0.1:$PORT" ;;
    no_model) echo "$NAME is running on 127.0.0.1:$PORT but has no model loaded" ;;
  esac
}
OLLAMA_STATE=$(local_state ollama 11434)
LMSTUDIO_STATE=$(local_state lmstudio 1234)
OLLAMA_READY=$([ "$OLLAMA_STATE" = ready ] && echo yes || echo no)
LMSTUDIO_READY=$([ "$LMSTUDIO_STATE" = ready ] && echo yes || echo no)
# Candidate only. Nothing below sets ARTH_DECISIONS_BACKEND/ARTH_DECISIONS_BASE_URL or writes a file.
LOCAL_CHOICE=""; LOCAL_URL=""
if [ "$OLLAMA_READY" = yes ] && [ "$LMSTUDIO_READY" = yes ]; then LOCAL_CHOICE=ask
elif [ "$OLLAMA_READY" = yes ]; then LOCAL_URL=http://127.0.0.1:11434
elif [ "$LMSTUDIO_READY" = yes ]; then LOCAL_URL=http://127.0.0.1:1234
fi
```

**Which path runs.** `STACK=claude-plus-local` → the write path below. Any
other STACK → probe only: the block above has changed nothing, and nothing is
written until the user picks "Local: your model".

- exactly one runtime ready → `LOCAL_URL` is set. On the write path (or after
  the pick) set `ARTH_DECISIONS_BACKEND=local` and write
  `ARTH_DECISIONS_BASE_URL=http://127.0.0.1:<port>` (`ARTH_DECISIONS_BASE_URL=http://127.0.0.1:11434`
  Ollama, `ARTH_DECISIONS_BASE_URL=http://127.0.0.1:1234` LM Studio).
  **No `/v1` suffix:** the wrapper appends `/v1/chat/completions` itself. Never write
  `localhost`.
- both ready (`LOCAL_CHOICE=ask`, `LOCAL_URL` empty) → run **Step 3a** first;
  when `detect-local` confirms BOTH runtimes `ready`, ask one
  AskUserQuestion (EC-5), "Which local runtime should Arth Decisions use?", options
  in this order: "LM Studio (127.0.0.1:1234)", "Ollama (127.0.0.1:11434)". No
  silent pick ("else Ollama" is never the rule). The pick sets `LOCAL_URL` to
  that runtime's URL. If `detect-local` confirms only one, that one is used and
  no question is asked. Phase 6 may refine the wording, not the order or the
  outcomes.

**Carry the result forward.** The block's shell variables do not survive into
later Bash calls. Remember the chosen URL and write it explicitly in the Step 5
env block as `ARTH_DECISIONS_BACKEND=local` and `ARTH_DECISIONS_BASE_URL=<that URL>`; do not rely on
`LOCAL_URL` still being set.
- none ready:
  - probe-only STACK → say nothing, run the hosted flow unchanged;
  - `claude-plus-local` → **do not install anything** (that is
    `provider-setup`'s decision, taken with its own confirmation). Write
    nothing; report one `local_msg` line per runtime: "not responding" is a
    runtime that is down, "has no model loaded" is a runtime that answers
    with an empty model list, "not verified" is a runtime whose probe outcome
    is pending or C — three different problems, never merged. Then
    stop (fail-open, `off` stays today).

Probe exactly as Step 2a item 4 with `ARTH_DECISIONS_BACKEND=local` and the resolved
`ARTH_DECISIONS_BASE_URL` (no key). `ARTH_DECISIONS_HEALTH` from the result. No egress: trimmed
diffs and log tails stay on this machine.

### Step 3a: Verify the runtime, show the floor, choose the model (`detect-local`)

The block above is only a cheap loopback pre-check. Before Local is offered
anywhere (probe-only STACKs included, silently), verify it with the one probe
that checks what is really answering and what fits this machine. It calls no
model, only talks to 127.0.0.1, and takes about 3 s per runtime:

```bash
# One line per runtime, then the models to offer: the recommended one first, the rest in detect-local
# order, at most four. Every shown model prints its floor word and reason, even when it is the only one;
# a below-floor or reasoning model also prints the warning. The JSON is the contract in decisions-guard.md section 12.
# --save (write ~/.arthai/decisions/decisions-local-runtime.json) only on the write path; a probe-only check writes nothing.
DL_SAVE=""; [ "${STACK:-}" = claude-plus-local ] && DL_SAVE=--save
DL="${DL_JSON:-$(bash "$DECISIONS" detect-local --json $DL_SAVE 2>/dev/null)}"
printf '%s' "$DL" | python3 -c '
import json, sys
d = json.load(sys.stdin)
hw = d["hardware"]
print("RAM %s GB, floor %s GB" % (hw["ram_gb"], hw["floor_ram_gb"]))
for r in d["runtimes"]:
    print(r["name"], r["status"], r["endpoint"], r["cause"] or "")
    for m in sorted(r["models"], key=lambda m: not m["recommended"])[:4]:   # sorted is stable: the rest keep their order
        print("  ", "*" if m["recommended"] else "-", m["id"], m["quant"] or "-", m["floor"], m["floor_reason"])
        if m["floor"] == "below" or m["reasoning_model"]:
            print("     warning: below the floor, it will often fall back to today\x27s logic:", m["floor_reason"])
' 2>/dev/null || true
```

- **Offered** = `status: ready` only. A responder that is not LM Studio / Ollama,
  a runtime with no chat model, and a runtime whose probe outcome is not A or B
  all drop out, each with its own plain `cause` line (never merged, never
  response-body text). An empty or failed `detect-local` means Local is not
  offered: hosted flow unchanged, or on `claude-plus-local` stop as in the
  none-ready bullet above.
- **Model.** Take the models of the chosen runtime in the order the block prints
  them (the recommended model first, then `detect-local` order, at most four).
  Always print each shown model's floor word and reason, and the below-floor or
  reasoning warning whenever it applies, **also when only one model is listed**.
  Exactly one model → say which and move on. More than one → ask
  one AskUserQuestion, "Which model should Arth Decisions use?", one option per
  model in that order ("Other" takes a listed id typed exactly):
  - label = the model id, plus ` (Recommended)` ONLY on the model whose
    `recommended` is `true` (never two, never a `below` or `reasoning_model`
    model: EC-17, EC-7);
  - description = the `floor` word and its `floor_reason` (for example
    `meets: fits in RAM minus 12 GB; ...` or `below: needs 41 GB; the floor is
    RAM minus 12 GB = 36 GB`), so the verdict and the reason are always on screen.
  Nothing is recommended when no model is measured: say so in one line.
- **Not measured yet** (`floor: unmeasured`): say the model has not been timed
  on this machine, and print the explicit command to time it: `bash "$DECISIONS"
  detect-local --test-call <model id>` (it sends a few real requests to that
  model). Setup never runs it for you: loading a model is the user's action.
  First calls after a model loads may fall back.
- **Below the floor** is selectable but never recommended; after the pick print
  `<id> is below the floor: <floor_reason>. It will often fall back to today's
  logic.` once.
- Remember the pick for Step 5: `ARTH_DECISIONS_BACKEND=local`, `ARTH_DECISIONS_BASE_URL=<endpoint>`
  and `DECISIONS_MODEL_ID=<the real model id>`. The real id is written as
  `ARTH_DECISIONS_MODEL`, never `jev-latest`.
- **What Local writes outside the project, and why.** Once Local is chosen,
  `detect-local --save` writes `~/.arthai/decisions/decisions-local-runtime.json` (the
  verified runtime, engine version and floor; the mode resolver reads the
  engine version from it), and an explicit `detect-local --test-call` writes
  `~/.arthai/decisions/decisions-local-measurements.json` (warm / cold / under-load
  timings). Both live in the user's own home, never in the project: a
  committed project file could otherwise forge measurements or the engine
  version and talk the floor into "meets". A probe-only STACK that picked
  "Local: your model" runs `bash "$DECISIONS" detect-local --save >/dev/null 2>&1 || true`
  once after the pick; a probe that ends on the hosted path writes nothing
  there.

Then continue to **Step 4b**. The mode question is asked on this path too.

## Step 4: Central posture — the key is a tenant secret

Under `posture: central` the decision calls go through the org's central
proxy, which holds the online decision key. No per-user key is collected, probed or
written:

```bash
# The org proxy URL: ARTH_DECISIONS_URL, then the legacy alias (until 1.2.0).
DECISIONS_URL="${ARTH_DECISIONS_URL:-}"; DECISIONS_URL_OLD="${ARTH_JEV_URL:-}"   # legacy alias
if [ -n "$DECISIONS_URL" ] && [ -n "$DECISIONS_URL_OLD" ] && [ "$DECISIONS_URL" != "$DECISIONS_URL_OLD" ]; then
  echo "Arth Decisions: ARTH_DECISIONS_URL=$DECISIONS_URL overrides ARTH_JEV_URL=$DECISIONS_URL_OLD" >&2   # legacy alias
fi
DECISIONS_URL="${DECISIONS_URL:-$DECISIONS_URL_OLD}"
if [ -z "$DECISIONS_URL" ]; then
  echo "decisions (central) needs ARTH_DECISIONS_URL — the central Arth Decisions proxy hostname; ask your org admin, set it, re-run /arth-setup"
  exit 0   # clean stop: decisions stays off; nothing else changes
fi
ARTH_DECISIONS_BACKEND=proxy
ARTH_DECISIONS_BASE_URL="${DECISIONS_URL%/}"
```

Probe as in Step 2a item 4 with `ARTH_DECISIONS_BACKEND=proxy` (the wrapper sends the
platform JWT it already uses for memory/router, never a vendor key).
Members whose org has no proxy yet fall back to heuristics until it lands.

## Step 4b: How should Arth Decisions decide? (AskUserQuestion — CONTRACT)

Asked on **every** path (hosted, local, central) whenever `decisions` is set
up or re-run, right before the env file is written. It is a **human
checkpoint**, not an Arth Decisions gate (CLAUDE.md "Decisions Go Through Arth Decisions": human
checkpoints are never removed, and a question about which mode Arth Decisions runs in
cannot be answered by Arth Decisions). Ask it as written, options in this order, in
every mode — never infer it, never preselect anything but the marker:

```
AskUserQuestion:
  "How should Arth Decisions decide?"
  options:
    - "enforce (Recommended)" — its answer is used wherever it is confident; today's logic runs when it is not. The default for setup users; per-gate thresholds keep being calibrated on your own rows.
    - "shadow" — it is asked and logged, today's logic still decides. Nothing changes; use it to compare before acting.
    - "off" — no calls.
```

**Local: your model.** The three options and their order do not change; only
the recommended marker moves. With `ARTH_DECISIONS_BACKEND=local` the label of the first
option is `"enforce"` (no marker) and the label of the last is
`"off (Recommended)"`: a local model has no measured track record yet. This is
a fixed per-backend label, not a judgment. A missing answer on Local is `off`,
never `enforce`.

Record the answer as `DECISIONS_MODE_CHOICE` (`enforce` | `shadow` | `off`).
**`enforce` is the default** for hosted backends (the recommended marker and the
fallback when the answer is missing); `off` is the default for Local. The
question is still asked every time — a default is not a reason to skip a human
checkpoint. `enforce` reaches every gate that reads the ladder, the triage
router's routing step included (hook context, 3 s deadline, regex fallback when
Arth Decisions is not confident).

- `off` still writes the env file (backend, base URL, health) so the product
  is remembered: `/arth-setup switch shadow decisions` turns it on later
  without re-probing.
- `enforce` with `ARTH_DECISIONS_BACKEND=local` is recorded as chosen, but the wrapper
  resolves it to `shadow` — a local model's answers are uncalibrated and
  `decisions.sh mode` never resolves `enforce` for it (the lock lives in the
  wrapper, Step 3). **List the shadow-capped questions before anything is
  written** (Step 5, first item); the briefing shows the resolved mode.
- The env file is one rung of the ladder (decisions-guard.md §3): a project
  `.claude/qa-config.json` `decisions.mode` or a `ARTH_DECISIONS_MODE` in the shell still
  wins. If such a rung is set, say which one the resolved mode comes from.

## Step 5: Write `.claude/.arth-decisions.env` — the only file this skill writes

**Order (nothing is written until the last item).**

1. **Local + `enforce` picked:** list what will really run as shadow, BEFORE
   the file is shown or written, from the `locks[]` of `detect-local --json`
   for the chosen model. With no `locked` entry: `On Local, enforce runs these
   questions in shadow only (logged, never acted on): <question_id, ...>. No
   Local lock ships yet, so today's logic still decides.` With one or more
   `locked` entries those are listed too, apart from the ones still in shadow.
2. **Local model switch:** only when the old env file is a regular file (never a
   symlink, FIFO or device), its `ARTH_DECISIONS_BACKEND` is `local` and its `ARTH_DECISIONS_MODEL`
   differs from the new one, print: `Switching the local model from <old> to
   <new>: floor measurements and any locks for <old> don't carry over to
   <new>.` Hosted → Local and first-time setups print nothing. The old value
   goes through the same allowlist as the new id; if it fails, `a previous
   model` is printed and the raw text never is. The file is read as text with
   grep, never sourced.

```bash
# Steps 1 and 2: read-only, prints only. Nothing here writes a file.
export LC_ALL=C
safe_id() { case "$1" in ""|-*|*..*|*[!A-Za-z0-9._:/@+-]*) return 1 ;; esac; [ "${#1}" -le 128 ]; }
if [ "${ARTH_DECISIONS_BACKEND:-}" = local ] && [ "${DECISIONS_MODE_CHOICE:-}" = enforce ]; then
  DL="${DL_JSON:-$(bash "$DECISIONS" detect-local --json 2>/dev/null)}"
  DL_IN="$DL" python3 - <<'PY'
import json, os
try:
    d = json.loads(os.environ["DL_IN"])
except ValueError:
    d = {}
mine = [l for l in (d.get("locks") or []) if l.get("model_id") == os.environ.get("DECISIONS_MODEL_ID")]
locked = [l["question_id"] for l in mine if l.get("status") == "locked"]
shadow = [l["question_id"] for l in mine if l.get("status") != "locked"]
if locked:
    print("On Local, locked for this model: %s. Still shadow only (logged, never acted on): %s." % (", ".join(locked), ", ".join(shadow) or "none"))
else:
    print("On Local, enforce runs these questions in shadow only (logged, never acted on): %s. No Local lock ships yet, so today's logic still decides." % (", ".join(shadow) or "every question"))
PY
fi
OLD_BACKEND=""; OLD_MODEL=""
if [ -f "$ENV_FILE" ] && [ ! -L "$ENV_FILE" ]; then   # a FIFO, device or symlink is never opened
  OLD_BACKEND=$(grep -m1 '^ARTH_DECISIONS_BACKEND=' "$ENV_FILE" 2>/dev/null | cut -d= -f2-)
  OLD_MODEL=$(grep -m1 '^ARTH_DECISIONS_MODEL=' "$ENV_FILE" 2>/dev/null | cut -d= -f2-)
fi
if [ "${ARTH_DECISIONS_BACKEND:-}" = local ] && [ "$OLD_BACKEND" = local ] && [ -n "$OLD_MODEL" ] && [ "$OLD_MODEL" != jev-latest ] && [ "$OLD_MODEL" != "${DECISIONS_MODEL_ID:-}" ]; then
  safe_id "$OLD_MODEL" || OLD_MODEL="a previous model"
  echo "Switching the local model from $OLD_MODEL to ${DECISIONS_MODEL_ID:-}: floor measurements and any locks for $OLD_MODEL don't carry over to ${DECISIONS_MODEL_ID:-}."
fi
```

3. Show the file contents and **confirm** (below).
4. Write the file.

```bash
export LC_ALL=C
safe_id() { case "$1" in ""|-*|*..*|*[!A-Za-z0-9._:/@+-]*) return 1 ;; esac; [ "${#1}" -le 128 ]; }
# Validate BEFORE touching anything: a refused path changes no file (the env file and a symlink at its path stay as they were).
if [ "${ARTH_DECISIONS_BACKEND:-}" = local ] && [ -z "${DECISIONS_MODEL_ID:-}" ]; then
  echo "decisions: no local model was chosen; nothing was written"
  exit 0   # clean stop, same as Step 4: nothing else changes
fi
if [ -n "${DECISIONS_MODEL_ID:-}" ] && ! safe_id "$DECISIONS_MODEL_ID"; then   # the id came from a local responder: plain characters only
  echo "decisions: that model name is not usable; nothing was written"
  exit 0
fi
mkdir -p "$REPO_ROOT/.claude"
# A committed symlink at this path would have its TARGET clobbered by the
# redirect below — remove it first so we always write a fresh regular file.
if [ -L "$ENV_FILE" ]; then rm -f "$ENV_FILE"; fi
# Local: a missing mode answer is off, never enforce. The real model id is written, never jev-latest.
if [ "${ARTH_DECISIONS_BACKEND}" = local ]; then DECISIONS_MODE_CHOICE="${DECISIONS_MODE_CHOICE:-off}"; fi
cat > "$ENV_FILE" <<EOT
# Written by /arth-setup (decisions). Re-run /arth-setup to change; keys live in ~/.arthai/.env, never here.
ARTH_DECISIONS_MODE=${DECISIONS_MODE_CHOICE:-enforce}
ARTH_DECISIONS_BACKEND=${ARTH_DECISIONS_BACKEND}
ARTH_DECISIONS_BASE_URL=${ARTH_DECISIONS_BASE_URL}
ARTH_DECISIONS_MODEL=${DECISIONS_MODEL_ID:-jev-latest}
ARTH_DECISIONS_OUTAGE_FALLBACK=${ARTH_DECISIONS_OUTAGE_FALLBACK:-}
ARTH_DECISIONS_HEALTH=${ARTH_DECISIONS_HEALTH:-ok}
EOT
# .gitignore: add a missing final newline first, never write through a symlink, report a failed write.
GI="$REPO_ROOT/.gitignore"
gi_add() {
  if [ -L "$GI" ]; then echo "decisions: .gitignore is a symlink, so it was not changed; add $1 yourself"; return 1; fi
  grep -qxF "$1" "$GI" 2>/dev/null && return 0
  { [ ! -s "$GI" ] || [ -z "$(tail -c1 "$GI")" ] || printf '\n'; printf '%s\n' "$1"; } >> "$GI" 2>/dev/null \
    || { echo "decisions: could not update .gitignore; add $1 yourself"; return 1; }
}
gi_add '.claude/.arth-decisions.env'
gi_add '.claude/.arth-decisions.env'
if [ "${ARTH_DECISIONS_BACKEND}" = local ]; then   # the circuit file is per machine: never committed (timings and the runtime cache live in ~/.arthai/decisions, outside the project)
  gi_add '.claude/qa-knowledge/decisions-circuit-local.json'
fi
```

- `ARTH_DECISIONS_BASE_URL` for hosted backends is the descriptor's endpoint for the
  chosen backend (`providers/typesafe-jev.yml` `backends.<name>.endpoint`);
  the Cloudflare path keeps the literal `$CLOUDFLARE_ACCOUNT_ID` — the
  wrapper expands it from the key file at call time so the account id never
  sits in a project file.
- `ARTH_DECISIONS_MODEL=jev-latest` is written for the hosted backends (`DECISIONS_MODEL_ID`
  empty); the wrapper maps the alias per backend (`typesafe/jev`,
  `typesafe-ai/jev`) and logs the *answered* model id on every row (§6), which
  is what `stats` keys on. On Local `ARTH_DECISIONS_MODEL` is the **real model id** chosen
  in Step 3a (`DECISIONS_MODEL_ID`), never `jev-latest`.
- **`ARTH_DECISIONS_MODE` is the Step 4b answer**, `enforce` by default (`off` on Local). Per-gate
  overrides still go through the switch ladder (`.claude/qa-config.json`
  `decisions.mode` / `decisions.gates.<id>.mode`, or the global `~/.arthai/config.json`
  `decisions.mode`) — e.g. the weekly calibration review demoting one gate to
  `shadow`; `/arth-setup switch <off|shadow|enforce> decisions` changes this
  file's rung later without re-asking anything (Step 6). No other file is
  written: no locks, no log rows, no `qa-config.json`.

Show the file contents before writing and **confirm** (same
confirm-before-mutate checkpoint the other products use; it is not a stack
question). On Local the shadow list and the model-switch warning above come
first; the confirm is the checkpoint that lets the user back out of both.

Then report one line, nothing else (machinery stays invisible). The mode in
it is the **resolved** one (`bash "$DECISIONS" status` after the write — the same
call the session briefing makes), so the line reflects the Step 4b choice,
the local cap, and any higher rung:

```
decisions: Arth Decisions ✓ (enforce, direct)   # or (shadow, direct) / (enforce, direct → cloudflare) / (shadow, local: your model) / (off, local: your model) / (enforce, proxy)
```

With `off` chosen the line is `decisions: off (env file written; /arth-setup
switch shadow decisions turns it on)`. Remind: env vars load in **new**
sessions; `decisions.sh status` reports the chosen mode from the next session on.
In `enforce` a confident answer is acted on within each gate's own bands and
today's path still runs when it is not — the first visible sign is the
triage router's route line on the next message, then `(decisions, n=…)` lines in
`/qa` and `/pr`; in `shadow` every gate keeps taking today's path while it
logs both decisions.

### Step 5b: Where you will see Arth Decisions act (printed after the report line)

Setup ends with a short **walkthrough** of where the decision layer shows up
next, so the user knows what to look for instead of wondering whether
anything happened. Print it after the report line, tailored to the mode:

```
Where you will see Arth Decisions act (mode: enforce):
  1. Your next message — the triage router routes it through Arth Decisions when confident
     (routing trace shows `decisions`), keyword ladder otherwise. 3 s deadline, never blocks.
  2. /qa           — file→surface mapping, review depth (skim = Haiku instead of Sonnet),
                     property-test agent only with candidates,
                     `COMPLETION CHECK: PASS (decisions, n=5)` instead of the Sonnet verifier.
  3. /pr           — the same completion check; review comments sized before anything acts.
  4. /ci-fix, test-summary hook — `TEST TRIAGE (decisions): flaky_timing 0.82` → one rerun first.
  5. /implement    — the [recommended] mode marker moves (`· Arth Decisions: guarded 3/12`).
  6. /fix          — depth auto-picked when confident; second reviewer only when needed.
  7. /review-pr    — triage, checklist marks, finding severity, extension-rule hints.
  8. /autopilot, /incident — risk classification and severity come from Arth Decisions.
  Every decision is one row in .claude/qa-knowledge/decisions.jsonl (outcome back-filled);
  bash "$DECISIONS" stats shows the per-question table; /qa-learn reads the same rows.
  Cost: fractions of a cent per decision. Savings land in the spawn-or-skip gates (/qa, /pr, /fix, /review-pr).
```

In `shadow` print the same list prefixed with *"logged only — today's logic
still decides; `decisions.sh compare` shows where they disagree"*; in `off` print
one line: *"no calls; `/arth-setup switch enforce decisions` turns it on"*.

**Local: your model.** Print this instead of the block above. Nothing on Local is
acted on, so it says what runs, what does not, and where to look; it never lists
enforce effects:

```
Local runs in shadow only, on skill steps. It never changes what runs.
Not on Local: your next message's routing and the test-summary hook. They run in hooks, and Local does not serve hooks.
What Arth Decisions would have picked on the skill steps is logged; `decisions.sh stats` shows the table and `decisions.sh compare` where it differs from today's logic.
First calls after a model loads may fall back.
```

With `off` chosen on Local print only this instead (it must not suggest that
enforce turns anything on):

```
no calls; `/arth-setup switch shadow decisions` logs what Arth Decisions would have done
```

No other claim about where data goes is made here: this walkthrough says what
runs and what does not. Keep it to these blocks — no extra machinery is shown.

## Step 6: `off` | `shadow` | `enforce` — set the mode, reversible, surgical

`/arth-setup switch <off|shadow|enforce> decisions` lands here. It rewrites
**one line** of the env file and asks nothing else — no posture, no stack,
no key, no Step 4b question:

```bash
MODE="$1"   # off | shadow | enforce — anything else: usage line, exit 0
case "$MODE" in off|shadow|enforce) ;; *) echo "usage: decisions-setup <off|shadow|enforce|uninstall>"; exit 0 ;; esac
if [ -f "$ENV_FILE" ] && [ ! -L "$ENV_FILE" ]; then
  # Rewrite the mode under BOTH key names (the file may carry either), so the
  # value the wrapper reads is always the one just chosen.
  sed -i.bak -e "s/^ARTH_DECISIONS_MODE=.*/ARTH_DECISIONS_MODE=${MODE}/" -e "s/^JEV_MODE=.*/JEV_MODE=${MODE}/" "$ENV_FILE" && rm -f "$ENV_FILE.bak"   # legacy alias
  grep -qE '^(ARTH_DECISIONS_MODE|JEV_MODE)=' "$ENV_FILE" || printf 'ARTH_DECISIONS_MODE=%s\n' "$MODE" >> "$ENV_FILE"
else
  echo "decisions: not set up in this project — run /arth-setup → decisions first"
  exit 0   # clean stop: nothing to switch, nothing written
fi
```

Then report the **resolved** mode, exactly as Step 5 does:
`decisions: Arth Decisions ✓ (<bash "$DECISIONS" status>, <ARTH_DECISIONS_BACKEND>)`.

- `off` at the env-file rung means every caller's `decisions.sh status` returns
  `off` and `ask` is never invoked — byte-identical to today.
- `enforce` with `ARTH_DECISIONS_BACKEND=local` is written as asked but resolves to
  `shadow` (the wrapper's lock, Step 3) — say so in one line.
- Rung order (decisions-guard §3): a project `qa-config.json` `decisions.mode` or a
  shell `ARTH_DECISIONS_MODE` would still win, so the report names that rung if it is
  set and offers to clear it.
- **Never touches keys** — `~/.arthai/.env` survives untouched, so
  re-enabling later is detection + probe, no re-entry. Never touches the
  decision log, locks, or descriptors.

## Step 7: `uninstall` — remove exactly what setup wrote

```bash
rm -f "$REPO_ROOT/.claude/.arth-decisions.env" "$LEGACY_ENV_FILE"   # both names (the legacy one until 1.2.0)
```

Confirm before deleting. The decision log
(`.claude/qa-knowledge/decisions.jsonl`) and locks
(`decisions-locks.json`) are **data** and stay put — `/arth-setup uninstall
decisions --purge-data` is the only path that removes them, behind its typed
confirmation. Keys are never touched.

## Cost

Negligible: inline bash + one `decisions.sh ask` per probe (~40 input tokens at
$0.042/M — modeled from the descriptor pricing, well under a cent). No agent
spawns. AskUserQuestions: Done / Skip after each terminal-side key entry
(Step 2a, and Step 2a.5 when a backup is chosen), the optional backup
question (Step 2a.5, hosted path when no fallback key exists), and the mode
question (Step 4b, every path). `off|shadow|enforce` and `uninstall` ask
nothing beyond their confirm.
