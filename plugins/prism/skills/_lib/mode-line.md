# Mode Line — Shared Spec for Skill UX (v4 ladder)

Skills that have multiple modes (lite/fast/full, redteam-once/per-step,
commit/full/staging, etc.) print a "mode line" at the start of each invocation.
The mode line tells the user **what mode fired, why we picked it, what the
alternatives are, and how to switch.**

This file is the canonical spec. Every skill that emits a mode line follows it.

## Three rendering states

The mode line has three distinct visual forms, chosen by `should-show-ladder`
in `usage-counter.sh`:

| State | When | Form |
|-------|------|------|
| **flashy** | First 3 invocations on this project, OR last_used > 30 days ago | Boxed multi-line ladder |
| **dim** | Steady-state (count > 3, last_used < 30 days), default mode picked | Single dim line with `[?] modes` escape hatch |
| **escalation** | Auto-escalation fired (A2), regardless of counter | Boxed with path-through-ladder |

Plus two trivial forms:
- **explicit-flag** — user passed a mode flag — single line, no hint, no ladder
- **project-preference** — A3 has learned a project preference — dim line with `your preference (smooth on N runs)` annotation

## Flashy state (first encounters)

Boxed ladder. Three blocks: **Why picked**, **Modes ladder**, **Switch
keystrokes**. Add-ons (orthogonal flags) are listed separately so users don't
confuse them with mode choice.

```
╭─ 🪶 /planning · lite mode picked ─────────────────────────────────
│  Why picked: 8-word brief, no risk keywords (auth/pay/migration)
│
│  Modes:  → lite   PM + Arch, checklist         ~421× (picked)
│            fast   + Devil's Advocate, 2 rds    ~431×
│            full   3 debate rounds              ~641×
│
│  Add-ons: --design  --gtm  (orthogonal, stack with any mode)
│  Switch:  Ctrl-C, ↑, append flag(s), Enter
╰───────────────────────────────────────────────────────────────────
```

### Required blocks

- **Header** — `{icon} /{skill} · {mode} mode picked` (icon: 🪶 default-class, 🔍 /fix, 🧪 /qa, ⚙️ setup-class)
- **Why picked:** — plain-English signal that triggered the default. Examples:
  - `8-word brief, no risk keywords (auth/pay/migration)`
  - `traceback points to single line, low-risk area`
  - `3 files in diff, all backend`
  - `4-task plan, no auth/payments/migrations`
- **Modes:** ladder — every mode the skill supports, with:
  - `→` arrow on the picked one + `(picked)` marker
  - one-line description of what each mode does
  - cost annotation (from the skill's `## Cost` section, backfilled in #351)
  - relative cost gradient visible (~Nx for cheap, ~M× for full)
- **Add-ons:** — orthogonal flags that stack with any mode (only if the skill has them, e.g., `/planning` has `--no-design`, `--gtm`; `/fix` has `--hotfix`; otherwise omit this line)
- **Switch:** — exact keystroke sequence: `Ctrl-C, ↑, append flag(s), Enter`

### Overflow rule (for skills with > 4 modes, e.g., /qa)

Show top 3 modes (default first, then 2 closest neighbors by cost), then `[?]`
overflow line listing the remaining mode names. Keeps the box compact while
still surfacing names so users know what's behind the `?`.

```
╭─ 🧪 /qa · commit mode picked ─────────────────────────────────────
│  Why picked: 3 files in diff, all backend
│
│  Modes:  → commit   diff-targeted        ~28u  (picked)
│            full     entire suite         ~53u
│            staging  health + smoke       ~15u
│            [?]      4 more: e2e-gen, visual, ios, qa-domain-shop
│
│  Switch:  Ctrl-C, ↑, append mode flag, Enter (or [?] to list all)
╰───────────────────────────────────────────────────────────────────
```

## Dim state (steady-state)

After 3 successful invocations with the default mode, decay to a single dim line.
Persistent `[?] modes` escape hatch — the user can always type `?` to re-summon
the ladder if they forgot what's available.

```
🪶 /planning lite · 8w brief · [?] modes
🔍 /fix lite · single-line traceback · [?] modes
🧪 /qa commit · 3 backend files · [?] modes
⚙️ /implement redteam-once · 4 tasks, no risk · [?] modes
```

Format: `{icon} /{skill} {mode} · {short why} · [?] modes`

## Escalation state (always boxed, regardless of counter)

When A2 fires (auto-escalation on low-confidence cheap-path verdict), show a
boxed mode line with the **path through the ladder** — what was picked, what
was skipped, where we landed, and the trigger. Plus the `*-strict` opt-out flag
to force the original cheap path next time.

```
╭─ 🔍 /fix · lite → escalating to full ─────────────────────────────
│  Trigger: 3 hypotheses tied, low confidence
│  Was:     lite     (1 round, 2 agents — couldn't resolve tie)
│  Skipped: verified (also wouldn't resolve a tie)
│  Now:     swarm    (3 agents, 3 rounds, debate — catches what lite missed)
│
│  Force lite anyway: Ctrl-C, ↑, append --lite-strict, Enter
╰───────────────────────────────────────────────────────────────────
```

Other escalation triggers per skill:

```
╭─ 🪶 /planning · lite → escalating to full ────────────────────────
│  Trigger: DA flagged 2 HIGH-risk must-haves
│  Was:     lite (PM + Arch + checklist)
│  Skipped: fast (DA round wouldn't catch HIGH-risk infeasibility)
│  Now:     full (3 debate rounds + DA defense)
│
│  Force lite anyway: Ctrl-C, ↑, append --lite-strict, Enter
╰───────────────────────────────────────────────────────────────────

╭─ 🪶 /implement · redteam-once → BLOCK_ON_HIGH ────────────────────
│  Trigger: 3 HIGH findings, payments code touched
│  Was:     redteam-once (1 redteam after build, advisory)
│  Now:     redteam-once + BLOCK_ON_HIGH (HIGH findings now block merge)
│
│  Force advisory: Ctrl-C, ↑, append --redteam-once-strict, Enter
╰───────────────────────────────────────────────────────────────────

╭─ 🧪 /qa · commit → spawning qa-domain ────────────────────────────
│  Trigger: verifier flagged state machine inconsistency
│  Was:     commit (diff-targeted)
│  Now:     commit + qa-domain (domain-logic validation pass)
│
│  Skip qa-domain: Ctrl-C, ↑, append --commit-strict, Enter
╰───────────────────────────────────────────────────────────────────
```

A2 escalations:
- Always render as boxed (decay rule does NOT apply)
- Always suggest the per-skill `*-strict` flag as opt-out
- Are bounded: each skill escalates at most once per invocation, never an infinite loop

## Explicit-flag state (user passed a mode)

If the user typed the mode flag explicitly, no hint, no ladder. They already
know what they want.

```
🪶 /planning full · --full from your input
🔍 /fix swarm · --swarm from your input
```

## Project-preference state (after A3 learns)

Once A3 (separate PR, deferred) has observed N smooth runs without override or
escalation on a non-default mode, the dim line evolves to acknowledge the
learned preference:

```
🪶 /planning fast · your preference (smooth on last 5 runs) · [?] modes
🧪 /qa full · your preference (smooth on last 8 runs) · [?] modes
```

This is the friction-signal-scoring outcome from A3 (see audit doc) — not
override-counting. Smooth acceptance + no override = strong positive signal.

## Decay rule

The single source of truth: **flashy fires for the first 3 invocations
(count ≤ 3) or after a 30-day gap; dim fires once count > 3 and the user
has used the skill within the last 30 days.** Escalation and explicit-flag
are separate tiers, not flashy variants — they short-circuit the count check.

`should-show-ladder` returns `flashy` when:
- Per-skill usage counter ≤ 3 (still teaching — first 3 invocations), OR
- Per-skill last-used timestamp > 30 days ago (re-onboarding)

Returns `dim` when:
- Counter > 3 AND last-used < 30 days AND no escalation AND default mode picked

Skills handle these tiers in their own emit code (the helper does not return them):

- `escalation` — A2 escalation fired this invocation. Skill renders the boxed
  path-through-ladder form regardless of counter.
- `explicit-flag` — User passed a mode flag inline. Skill renders a single
  line, no ladder, regardless of counter.

## Usage counter

The counter lives at `.claude/.skill-usage.json`:

```json
{
  "planning": { "count": 12, "last_used": "2026-05-06T21:30:00Z" },
  "qa":       { "count": 47, "last_used": "2026-05-06T21:35:00Z" },
  "fix":      { "count": 3,  "last_used": "2026-04-01T10:00:00Z" }
}
```

Skills increment via `.claude/skills/_lib/usage-counter.sh` at Phase 0:

```bash
COUNT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/usage-counter.sh" increment "$SKILL_NAME")
TIER=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/usage-counter.sh" should-show-ladder "$SKILL_NAME")
# TIER ∈ {flashy, dim, escalation, explicit-flag}
```

The script handles read, increment, write, and tier resolution all in one
place. Skills don't reimplement this logic.

For escalation rendering, the skill passes `--escalation` explicitly to force
the boxed-with-path form regardless of counter.

## Discovery prompt (empty-state opt-in)

When a skill has nothing obvious to do (e.g., `/qa` with empty diff), it
prints a single-line picker — not a multi-line menu — with three escapes:

```
🧪 /qa — diff is empty. [Enter] for full audit · [?] more options · [c] cancel
```

Three keystrokes available, one default action on Enter. The full menu
appears only when the user types `?`.

The full menu (only shown on `?`) is numbered + cost-annotated:

```
🧪 /qa modes:
  [1] commit  · diff-targeted        (~28u, default with diff)
  [2] full    · entire suite         (~53u)
  [3] staging · health + smoke       (~15u)
  [4] prod    · health + smoke       (~15u)
  [5] e2e-gen · gen tests from diff  (~25u)
  [6] visual  · screenshot regress   (~30u)
  [7] ios     · iOS simulator        (~35u)

  Project-specific (from /calibrate):
  [8] qa-domain-shop  · billing invariants  (~10u)
  [9] qa-perf-railway   · latency budgets     (~8u)

  [Enter→2] · [c]ancel
```

Cost annotations come from each skill's `## Cost` section (backfilled in #351).
Project-specific entries are discovered by scanning `.claude/agents/qa-*.md`
(or whatever pattern matches the skill's domain) and reading their
frontmatter `description:`.

## Why this exists (frictionless-first framing)

The mode line is the **user-facing surface** of the toolkit's defaults system.
The framing is **frictionless-first**, not cost-first — cost is a downstream
byproduct of picking the smoothest path:

- New defaults feel transparent (Why picked is always visible)
- Alternatives are visible (full ladder, not single alt)
- Override is one keystroke sequence (Ctrl-C, ↑, append flag, Enter)
- Discovery is opt-in (`[?] modes` escape hatch always present in dim form)
- Decay ensures the UX gets out of the user's way once learned

When a default doesn't fit, the user sees exactly what alternatives exist and
what each costs/delivers — no guessing, no spelunking through skill docs.

The decay + tier logic ensures the UX pays the discoverability cost ONCE
(first 3 invocations), not on every call. After that: a single dim line,
unless an escalation fires.

## Skills currently emitting mode lines

| Skill | Tier | Modes |
|-------|------|-------|
| `/planning` | 1 | lite, fast, full + `--no-design` `--gtm` add-ons |
| `/implement` | 1 | redteam-once, redteam-per-step |
| `/fix` | 1 | lite, verified, swarm + `--hotfix` add-on |
| `/qa` | 1 | commit, full, staging, prod, e2e-gen, visual, ios + project-specific (uses `[?]` overflow) |
| `/calibrate` | 1 | full, rescan, recommend, status, best-practices |
| `/pr` | 2 | with-qa, no-qa, commit-qa *(deferred to PR B)* |
| `/review-pr` | 2 | auto, `--type bug`, `--type feature` *(deferred to PR B)* |
| `/explore` | 2 | quick, medium, very-thorough *(deferred to PR B)* |
| `/share` | 2 | slack, notion, markdown, pdf *(deferred to PR B)* |
| `/autopilot` | 2 | P0-only, full-backlog, dry-run *(deferred to PR B)* |
| `/goal` | 2 | with-clarify, fast-loop *(deferred to PR B)* |

Tier 3 skills (`/restart`, `/scan`, `/sync`, `/precheck`, `/onboard`, `/welcome`,
`/issue`, all consulting skills, etc.) intentionally do NOT emit mode lines —
they have a single dominant flow, and a mode line would be noise.
