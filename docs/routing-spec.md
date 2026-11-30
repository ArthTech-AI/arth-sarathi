# Routing Spec — the contract behind triage-router.sh and /routing

**Status:** formal spec (roadmap 3.10). This is the single source of truth for how
requests are routed. `hooks/triage-router.sh` (automatic, once-per-session table)
and the `/routing` skill (manual re-show) both implement it. Any future refactor of
`triage-router.sh` into modular functions must preserve the behavior described here.

## SPEED scoring

Every incoming request is scored on five axes, 1 point each:

| Axis | Question | +1 when |
|------|----------|---------|
| **S** — Scope | How many files/steps? | 3+ files or steps |
| **P** — Project | Needs CLAUDE.md / project context? | Yes |
| **E** — Expertise | Domain-specific (QA/SRE/design/architecture)? | Yes |
| **E** — Effort | Multi-turn workflow (PR/deploy/planning)? | Yes |
| **D** — Dollars | Would a cheaper model (Haiku/Sonnet) suffice? | Yes |

## Decision table

| Score | Route |
|-------|-------|
| 0–1 | Claude Code built-in tools (Read / Grep / Glob / Edit / Bash) |
| 2+ | A toolkit skill (multi-step workflow) or agent (domain expertise + project context) |
| 3+ and multi-layer | `/planning` → `/implement` (team orchestration) |
| 3+ and risky/sensitive | architect (Opus) brief → executor agent (Sonnet) |

## Invariants (must hold across any refactor)

1. **Inject the full table at most once per session.** First message gets the full
   routing table; every later message gets only a compact reminder (~30 tokens).
   The marker file `.claude/.triage-full-emitted` gates this.
2. **Active-workflow interception runs first.** If `.claude/.workflow-state.json`
   shows `mode: autopilot` (and not stale), or `.claude/.goals/current.json` shows
   an active goal, follow-up messages route back into that workflow before any
   SPEED scoring.
3. **Corrupt state never strands the user.** A malformed state file is treated as
   absent (and quarantined by the auto-continue hooks — see roadmap 3.10), so
   routing falls through to normal SPEED scoring rather than looping.
4. **Conversational filter.** Short follow-up/greeting messages skip routing.
5. **Config-aware.** When `.claude/.claude-agents.conf` lists installed agents, the
   table is built from it; otherwise a hardcoded fallback table is emitted.

## Token budget

The routing table is the dominant per-session injection — see
`scripts/token-budget.sh` for the measured figure (~1,700 tokens once, then
~30/turn). Keeping the steady-state low is the reason for invariant #1.

## Refactor target (open)

`triage-router.sh` is ~900 lines of bash with embedded Python. The roadmap 3.10
goal is to extract it into modular, individually-testable functions
(score, build-table, intercept-workflow, filter-conversational) with a full
routing-table test, without changing any invariant above. Tracked as future work —
this spec is the acceptance contract for that refactor.
