---
pack_id: testing/property-based
version: 1.0.0
source: original
license: MIT-0
restrictiveness: 3
applies_to:
  skills:
    - planning
    - implementation-plan
    - implement
    - review-pr
    - pr
  agents:
    - code-reviewer
enforced_at:
  - code-reviewer.section-0
detection_vocabulary:
  - serialize
  - deserialize
  - parse
  - encode
  - decode
  - hypothesis
  - fast-check
  - jqwik
  - proptest
  - quickcheck
  - state-machine
  - workflow-engine
  - cache
  - dedup
  - normalize
summary: "Property-based testing rules — 10 rules covering property identification, round-trip, invariant, idempotence, oracle, stateful PBT, generator quality, shrinking, framework selection, and complementary test strategy."
---

# Property-Based Testing — Opt-In

**Pack**: `testing/property-based` v1.0.0
**Rules**: 10 (PBT-01 through PBT-10)
**Restrictiveness**: 3 (standard production guardrail)

## What this pack does

Injects 10 property-based testing rules into the planning + review context. The `code-reviewer` agent flags any project unit with identifiable properties that lacks corresponding PBT.

PBT defines invariants that must hold for all valid inputs, then uses a framework to generate random inputs and search for counterexamples. When a failure is found, the framework shrinks the input to a minimal reproducing case. This catches edge cases that example-based tests routinely miss.

Rules cover:
- **Property identification** during design — every business-logic unit analyzed for which property category applies (PBT-01)
- **Round-trip** properties for any function with an inverse — serialize/parse/encode (PBT-02)
- **Invariant** properties — size/element/ordering/range/type preservation (PBT-03)
- **Idempotence** — `f(f(x)) = f(x)` for documented-idempotent operations (PBT-04)
- **Oracle** testing — comparing optimized vs reference implementations (PBT-05)
- **Stateful PBT** — random command sequences against state machines, caches, workflows (PBT-06)
- **Generator quality** — domain-specific generators, not just primitives (PBT-07)
- **Shrinking + reproducibility** — seed logging, no flaky-test suppression (PBT-08)
- **Framework selection** — Hypothesis (Py), fast-check (TS), jqwik (Java), proptest (Rust), etc. (PBT-09)
- **Complementary strategy** — PBT alongside example-based tests, not replacing them (PBT-10)

## Enforcement modes

This pack supports three opt-in modes (selected at `/extensions enable testing/property-based`):

| Mode | Rules enforced | When to choose |
|------|----------------|----------------|
| **Full** | All 10 rules | Codebases with significant business logic, data transformations, or stateful components |
| **Partial** | PBT-02, PBT-03, PBT-07, PBT-08, PBT-09 only | Codebases with limited algorithmic complexity (CRUD-heavy + thin transformations) |
| **None** | (skip — don't enable) | Simple CRUD apps, UI-only projects, thin integration layers |

## When to enable Full

- APIs with data serialization, encoding, parsing, encryption
- Business logic with documented invariants (order totals, account balances)
- State machines, workflow engines, queue/cache implementations
- Custom algorithms (sort, search, graph, optimization) replacing brute-force versions
- Domain types with non-trivial constraints (validation, normalization)

## When to enable Partial

- API with serialization/deserialization but no algorithmic complexity
- Simple CRUD with light business logic
- Codebases starting their testing maturity ramp — Partial is a stepping stone to Full

## Opt-in prompt

```
Property-based testing candidates detected (matched: {N} terms in {M} files).
Enable testing/property-based pack? [full/partial/skip/details]

[full]    Enforce all 10 PBT rules as BLOCKING findings
[partial] Enforce 5 core rules (PBT-02, 03, 07, 08, 09) — recommended for first adoption
[skip]    Do not enable; you'll be re-prompted only on version bump
[details] Show this file before deciding
```
