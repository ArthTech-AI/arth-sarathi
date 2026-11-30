# Plan: Progressive Disclosure & Instruction Budget Refactor

**Source:** Tweet by @dexhorthy, Apr 23 2026 — GStack technical critique (28K views, 165 bookmarks)
**Status:** Approved for toolkit — awaiting implementation
**Branch:** claude/peaceful-golick-c2ff5a

---

## Problem Statement

Dex Horthy (HumanLoop) published a widely-shared technical critique of GStack
(YC's Claude Code toolkit) identifying four anti-patterns that apply equally to
our toolkit. An audit of claude-agents confirmed all four:

| Anti-pattern | GStack claim | claude-agents reality |
|---|---|---|
| Instruction budget | >200 instructions → limited adherence | implement=1061 lines, ci-fix=436, qa=372, pr=341 |
| Long preambles | Setup/init/upgrade in every invocation | Full "Project Context Discovery" loads every time |
| Inline bash | State management in markdown | triage-router.sh=3550 lines, inline Python JSON parsing on every message |
| No progressive disclosure | All sections load upfront | Mode-specific branches, edge cases, setup all front-loaded |

**Why this matters:** Transformers have a finite attention budget. Long preambles
dilute attention on the user's actual context. Research shows progressive disclosure
can recover ~70-82% of wasted tokens on skill invocations.

---

## Existing Foundation

`triage-router.sh` v2 already implements "full routing table cached once per session"
(~1,400 token savings per message). This plan extends that pattern to skill-level discovery.

---

## Proposed Implementation (Phase 1 — this PR)

**Scope: Markdown restructuring only — no bash logic changes, no behavior changes.**

### 1. Add `## Quick Reference` to top of the 4 largest skills

Each skill gets a ≤30-line Quick Reference at the very top:
- What the skill does (1 sentence)
- When to use it (2-3 bullet points)
- Key decision branches (e.g. "commit/full/staging/prod modes")
- Single most important output

This ensures Claude sees the most critical instructions in the first ~1,000 tokens,
before the detailed preamble consumes attention budget.

**Target files:**
- `.claude/skills/implement/SKILL.md` (1,061 lines)
- `.claude/skills/ci-fix/SKILL.md` (~436 lines)
- `.claude/skills/qa/SKILL.md` (~372 lines)
- `.claude/skills/pr/SKILL.md` (~341 lines)

### 2. Move discovery sections to the bottom as `## Reference: Discovery Details`

The long "Project Context Discovery", "Mode Detection", "Execution Steps 1-N" preambles
move AFTER the core runtime instructions. New structure per skill:

```
## Quick Reference          ← NEW (top, ≤30 lines)
## Usage                    ← existing (modes, args)
## Core Steps               ← existing (the actual work)
## Agent Spawning           ← existing (which agents get called)
## Reference: Discovery Details   ← MOVED from top
## Reference: Platform Detection  ← MOVED from top
## Reference: Convention Tables   ← MOVED from top
```

This implements progressive disclosure: Claude reads the runtime path first,
references the setup details only if needed.

### 3. Non-goals for Phase 1

- Do NOT refactor triage-router.sh (too risky, different mechanism)
- Do NOT change any bash logic
- Do NOT change agent spawning logic
- Do NOT modify hook files

---

## Phase 2 (future PR — not in scope here)

- Extract shared project discovery into a reusable `## Project Discovery Protocol`
  section that skills reference rather than repeat
- triage-router.sh: move inline Python state parsing to cached `.claude/.triage-state.json`
- Target <200 active lines per skill (deferred content not counted)
- Portable manifest update to flag skills with `progressive_disclosure: true`

---

## Feasibility Assessment

**Feasibility:** feasible-with-caveats

**Caveats:**
1. **Breaking change risk** — Low for Phase 1 (restructure only). Discovery logic stays intact, just reordered.
2. **State cache invalidation** — Not needed for Phase 1 (no caching introduced).
3. **Testing burden** — Run `/precheck` on each refactored skill before merging.
4. **Calibration conflict** — Projects trained on current full-instruction-order may see different adherence patterns. Monitor via `/qa`.

**Token savings estimate:**
- Phase 1 alone: ~30-40% reduction in "noise tokens" consumed before the user's context
- Phase 2: additional ~40% (shared discovery cache + triage-router)

---

## Risks

- Refactored skills may behave differently if instruction ordering has subtle effects on adherence
- Need to verify that moving discovery sections to bottom doesn't break skills that reference them in their execution steps
- All 4 skills must be tested individually before and after

---

## Acceptance Criteria

- [ ] Each of the 4 target skills has a `## Quick Reference` section (≤30 lines) at the top
- [ ] Discovery/detection preambles appear AFTER core runtime steps
- [ ] No bash logic, agent spawning, or mode behavior changed
- [ ] `/precheck` passes on all 4 refactored skills
- [ ] A human reads each diff and confirms the Quick Reference accurately summarizes the skill

---

## References

- Tweet: @dexhorthy, Apr 23 2026, 28K views
- Research: "Spotlight Your Instructions: Instruction-following with Dynamic Attention Steering" (arXiv 2505.12025)
- Research: "Instruction Following by Boosting Attention" (arXiv 2506.13734)
- Related: triage-router.sh v2 session-caching (already shipped)
