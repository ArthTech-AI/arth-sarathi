# workflow-guard — dynamic-workflow opt-in gate (canonical spec)

Shared spec for skills that can run on the **dynamic Workflow primitive** (the
deterministic JS orchestrator that fans out isolated subagents). A workflow-capable
skill references this file and runs the gate at its mode-resolution step, **before**
spawning any agents. The gate decides **workflow vs classic**, offers to enable
workflows if they're merely disabled in settings, and **always falls back to the
skill's existing classic path** — it never hard-fails a skill.

Helper: `skills/_lib/workflow-prefs.sh` (preference + capability signals).
This file is the prose spec; the skill executes the steps with Read/Bash/AskUserQuestion.

---

## When NOT to bother

Only the fit skills reference this gate. Single-agent / deterministic / single-item
skills (deliverable-builder, roi-calculator, deploy, repo-map, scan, docs, …) have
nothing to fan out over and must NOT call the gate.

---

## The gate (run in order)

### 0. Resolve the requested mode

```
flag  = --workflow → "on" | --classic → "off" | --workflow=auto → "auto" | (none) → ""
pref  = bash _lib/workflow-prefs.sh get-default          # auto | on | off
mode  = flag (if set)  ▸  pref  ▸  "auto"
```
`mode="off"` → run **classic**, stop here. Otherwise continue.

### 1. Version check — HARD gate (not fixable in-session)

```
bash _lib/workflow-prefs.sh version-ok        # yes | no   (min Claude Code 2.1.154)
```
`no` → run **classic**; tell the user once: `Dynamic workflows need Claude Code ≥ 2.1.154 — run: claude update`.

### 2. Enabled check — detect HOW it's off, then inform / offer to enable

```
bash _lib/workflow-prefs.sh disabled-how      # none | env | settings:<path>
```

| Result | Auto-enable? | Action |
|--------|--------------|--------|
| `none` | — | continue to step 3 |
| `settings:<path>` | **yes** | **AskUserQuestion** (the enable prompt below). On "Enable" → `enable-in <path>` then continue. On "Enable for next session" → `enable-in <path>`, run classic this run. On "Classic" → run classic. |
| `env` | no | Inform: `Workflows are off via CLAUDE_CODE_DISABLE_WORKFLOWS=1 — unset it to enable.` Run classic. |

> Enabling via `settings:<path>` may only take effect next session if the flag is
> read at startup — so after `enable-in`, still wrap the Workflow call in try/catch
> (step 6) and fall back cleanly if the tool isn't live yet.

**Enable prompt (AskUserQuestion):**
```
Dynamic workflows are available but disabled in <path> ("disableWorkflows": true).
<skill> could run <wallclock>× faster with <Δ> tokens using a workflow. Enable?
  → Enable & use workflow   (removes the flag, runs as a workflow, remembers choice)
    Enable for next session  (flips the flag, runs classic this time)
    Classic this time        (no settings change)
```

### 3. Model check — SOFT (never blocks)

The Workflow primitive has **no model gate** — orchestrator and subagents run on
Haiku/Sonnet/Opus. Model is used only to (a) pick per-agent tiers and (b) note that
`ultracode`'s *automatic* workflow selection needs Opus 4.7/4.8 — irrelevant here
because the skill invokes Workflow **explicitly**. Never run classic just because the
session model isn't Opus.

### 4. Heuristic — should this run use a workflow? (first match wins)

`mode="on"` → workflow (skip heuristic). `mode="auto"` → apply:

1. **Tier default**
   - **Always-ON savers** → workflow: `review-pr, implement, autopilot, qa, tech-debt, fix`
   - **Always-OFF** → classic (unless run in a loop): `planning`
   - **Costers** → classic unless step 4 high-stakes fires: `market-research, client-discovery, ci-fix`
   - else → continue
2. **Deep/full mode forces ON**: `qa full`, `perf --deep|--targeted`, `implement --redteam-strict`, `consulting` ≥3 phases.
3. **Scale signals** (use `filecount` and skill-specific counts):
   - `calibrate|tech-debt|perf`: `filecount ≥ 500` → ON; `< 200` → classic
   - `perf`: registry augments ≥ 2 → ON
   - `wiki-knowledge-base`: ingest sources ≥ 3 OR lint pages ≥ 30 → ON
   - `opportunity-map`: discovery files > 3 OR departments > 5 OR multi-step chain → ON
   - `incident`: volume ≥ 3/day OR latency-critical → ON
   - `autopilot`: backlog ≥ 3 items → ON
4. **Coster guardrail** (high-stakes only): `client-discovery` ON if `--deep`/acquisition/budget>$500k; `market-research` ON if live session; `ci-fix` ON if 2-3 escalations expected.
5. Fall back to the skill's `recommendDefault` (`on`/`off`/`ask`). `ask` → show the pros/cons prompt below.

### 5. Notice / prompt

- `auto` picked **workflow** → emit the inline notice (below) with the est range.
- mode resolved to **ask** → show the pros/cons AskUserQuestion; "Always for this project" → `set-default on|off`.

### 6. Invoke with a safety net

```
try   → Workflow(<skill script>)        # build with one shared context, no per-agent dup
catch → warn "Workflow unavailable (<err>); running classic <skill>." → classic path
```
Plan-level gating (Enterprise-off / Pro-not-opted-in) is invisible on disk, so this
try/catch is the final backstop. **Classic is always the floor.**

---

## EST table — token + latency model (single source of truth)

Numbers from the 2026-05 per-skill token audit. `Δ` = workflow vs classic tokens.
Drive the notice/prompt "Est" line from here; do not re-derive at runtime.

| Skill | Classic tokens | Workflow tokens | Δ | Wall-clock | Default |
|-------|----------------|-----------------|-----|-----------|---------|
| review-pr | 150–200k | 108–120k | −30/40% | ~2-3× | on² |
| implement | 180–370k | 110–219k | −30/53% | ~3× | on¹ |
| autopilot | 1.6–1.9M /5-item | ~1.15M | −30/40% | ~1.6× | on |
| qa | 450–800k | 300–600k | −25/40% | ~similar | on² |
| tech-debt | 160–240k | 112–185k | −20/30% | ~3-4× | on |
| fix | 200–400k | 150–300k | −20/30% | ~2-3× | on |
| planning | 280–420k | 220–340k | −20/25% | same | off |
| wiki-knowledge-base | 350–500k | 280–380k | −20/30% | ~3× | ask |
| consulting | 300–320k | 215–265k | −15/20% | ~2-3× | ask |
| incident | 350–1020k | 350–850k | −10/12% | ~30s | ask |
| perf | 210–700k | 200–570k | −5/18% | ~2-3× | ask |
| calibrate | 150–250k | 200–220k | ~0/+15% | ~3× | ask |
| opportunity-map | 35–95k | 45–85k | +10/20% raw, −20/30% amortized | ~1.6× | ask |
| market-research | 285k | 380k | +33/47% | ~3× | ask (off) |
| client-discovery | 150–180k | 205–240k | +35% | ~2-3× | ask (off) |
| ci-fix | 110–255k | 160–485k | +45/90% | ~flat (CI wait) | ask (off) |

¹ /implement currently defaults **classic** pending validation of its workflow red-team path — a deliberate, recorded override of this tier default (see implement Step 5b.0).
² /review-pr currently defaults **classic** pending validation of its workflow review fan-out — a deliberate, recorded override of this tier default (see review-pr Step 1f).

² /qa currently defaults **classic** for its full-mode F3 fan-out — a deliberate, recorded override of this tier default until the workflow path is validated (see qa Step F2.5). Commit mode has no workflow path yet.

**The counterintuitive point:** workflows are a *speed + correctness* feature, not a
token-savings one. Savers win via **context isolation** (the JS orchestrator replaces
an Opus main loop that re-reads the growing conversation every step). Costers lose
because **fan-out width + new verification** outweigh isolation — you pay tokens for
parallel coverage. Sort skills by `Δ` sign before defaulting.

---

## User-facing copy

**Inline notice (mode=auto picked workflow)** — flashy on first 3 uses (use
`usage-counter.sh should-show-ladder`), dim after:

```
⚙️  <skill> · workflow picked
   Why: <reason from heuristic>
   Est: ~<workflow>k tokens (vs ~<classic>k classic) · <wallclock>× faster · --classic to force sequential
```

**Pros/cons prompt (mode=ask)** — AskUserQuestion; recommended option is Workflow for
savers, Classic for costers. Pull the Est line from the table:

```
Run <skill> as a workflow?
  What: parallel isolated subagents via a deterministic orchestrator (vs one sequential pass).
  PROS  • <wallclock>× faster  • fresh-context agents  • resumable
  CONS  • <token line: saves/COSTS MORE>  • slower spin-up  • hard to interrupt mid-fan-out
  Est:  classic ~<classic> → workflow ~<workflow>  (<Δ>)
  → Workflow · Classic · Always for this project · Cancel
```

---

## Calling from a skill

```bash
PREFS="$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/workflow-prefs.sh"
[ "$(bash "$PREFS" version-ok)" = "yes" ] || USE_CLASSIC=1     # step 1
HOW=$(bash "$PREFS" disabled-how)                              # step 2
PREF=$(bash "$PREFS" get-default)                              # step 0
FILES=$(bash "$PREFS" filecount)                               # step 4 scale signal
# ...skill applies steps 2-6 with Read / AskUserQuestion / Workflow ...
```

## Failure modes (all fail open → classic)

- `workflow-prefs.sh` unavailable / jq missing → treat as `auto` + `version-ok=yes`; the
  try/catch in step 6 still protects the run.
- `version-ok=no` or `disabled-how=env` → classic with a one-line reason.
- Workflow tool throws (plan gating) → caught in step 6 → classic.
- The classic path is the guaranteed floor: a fully-broken gate degrades to today's behavior.
