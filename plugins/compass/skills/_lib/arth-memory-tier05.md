# arth-memory Tier 0.5 — Canonical Semantics Contract (D2′)

Consumer skills (`fix`, `planning`, `implement`, `implementation-plan`, `perf`,
`qa`, `incident`, `sre`, `review-pr`) each have their own Tier 0.5 knowledge-graph
lookup, in 7+ distinct shapes. This file is the **spec they adapt**, not a
verbatim block to paste — `fix` is the reference implementation
(`skills/fix/SKILL.md`, the `Compiled Memory Context` / `Knowledge Graph
Context` blocks above Tier 1).

## The 3-rung ladder

**Rung 1 — `mcp__arth-memory__compile_context` (only when configured + healthy)**

Attempted **only** when both bash gates pass:
- `bash skills/_lib/arth-memory.sh status` prints `configured` (plugin-root
  fallback: `${CLAUDE_PLUGIN_ROOT}/skills/_lib/arth-memory.sh` when the
  repo-local path doesn't exist — marketplace installs)
- `.claude/.arth-memory.env` has `ARTH_MEMORY_HEALTH=ok`

Call args:
- `scope_key` — from `bash skills/_lib/arth-memory.sh scope-key` (owner/repo)
- `task` — the same 3–5 keywords the skill already extracts for its kg-query
  call below; do not derive a second keyword set
- `budget: 2000`

Confirmed tool signature (T0 lookup against the arth-memory source):
`compile_context(task, scope_level="project", scope_key, budget)` —
`scope_level` defaults to `"project"` (repo-scoped, matches Phase 1); team
scope via `scope_level="team"` is deferred (US-5).

On success, prepend the result under a `## Compiled Memory Context
(arth-memory)` heading, `[mem:…]` citation tokens preserved verbatim.

**Rung 2 — the skill's existing kg-query call, unchanged**

Runs when Rung 1 was skipped (not configured / unhealthy) or returned
empty/error. This is the skill's current Tier 0.5 behavior — shape and
invocation unchanged, only its role shifts to "fallback rung."

**Rung 3 — nothing**

Today's behavior when neither rung produces context. No section injected.

## The four invariants (verbatim in every adaptation)

1. **Bash status-gate before any MCP attempt.** The decision to call
   `compile_context` is made in bash (`status` + `ARTH_MEMORY_HEALTH`), never
   inferred from whether the MCP tool merely exists.
2. **Empty/error result → fall to the next rung, never inject an empty
   section.** A `compile_context` call that returns nothing behaves exactly
   like it was never attempted — Rung 2 (or Rung 3) runs untouched.
3. **`[mem:…]` citation tokens preserved verbatim** under the `## Compiled
   Memory Context (arth-memory)` heading — never paraphrased or stripped.
4. **Off/unconfigured reaches no MCP call.** `ARTH_MEMORY=off` (or no
   configuration) resolves at the bash gate; the skill body never reaches the
   `compile_context` instruction. This is what the mechanical fail-open test
   pins (SC-4).

## D3′ — OKF suppression (fix, planning, implement ONLY)

In the three skills that also carry the OKF org-memory file-read block
("Consult the org memory KB"), a **successful** `compile_context` call
suppresses that OKF read — it's the same org memory, and the compiled +
cited form is strictly better than the raw file-read. On Rung 1 absence or
failure, the OKF read + kg-query run exactly as today, unchanged.

This suppression does **not** apply outside those three skills — no other
consumer skill has an OKF block, and `calibrate` (a producer, not a consumer)
is explicitly excluded per the plan.
