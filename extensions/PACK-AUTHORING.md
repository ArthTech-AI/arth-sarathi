# Pack Authoring Contract

How to add a new extension pack to the claude-agents toolkit. New packs are picked up by the compiler with **zero edits to compiler.sh, skills, or agents** — only `portable.manifest` and the target bundle JSON need entries.

## File Layout

A pack lives at `extensions/{domain}/{name}/` with these required files:

```
extensions/<domain>/<name>/
├── <name>.opt-in.md          # Lightweight prompt + frontmatter (loaded at session start)
└── <name>.md                  # Full rules (loaded only when opted in)
```

- `<domain>` is one of: `security`, `testing`, `compliance` (PCI, SOC2, HIPAA, etc.), or other user-facing categories. Avoid `internal` (reserved for toolkit-internal protocols at the repo-root `compliance.json`).
- `<name>` is the pack's short identifier (kebab-case): `baseline`, `property-based`, `soc2`, `hipaa`, `pci-dss`, `fedramp-moderate`, etc.

## Frontmatter Schema

Both `.opt-in.md` and `<name>.md` MUST begin with YAML frontmatter:

```yaml
---
pack_id: <domain>/<name>          # REQUIRED. Must match directory path. Globally unique.
version: 1.0.0                    # REQUIRED. Semver. Bump on rule changes.
source: original                  # REQUIRED. Always "original" for first-party packs.
license: MIT-0                    # REQUIRED. License of the rule content.
restrictiveness: 1-5              # REQUIRED. Used for conflict resolution (LD-3, higher wins).
applies_to:                       # REQUIRED. Which skills/agents see this pack.
  skills: [planning, implementation-plan, implement, review-pr, pr, calibrate]
  agents: [code-reviewer, calibrate-scanner]
enforced_at:                      # REQUIRED. Lifecycle stages where rules apply.
  - code-reviewer.section-0       # The only enforcement point in MVP (LD-1 advisory model).
detection_vocabulary:             # REQUIRED for calibrate-scanner auto-recommendation.
  - <term-1>                      # Used to detect when this pack is likely applicable.
  - <term-2>                      # Should be high-signal: prefer "phi" over "patient".
summary: "<one-line description>" # REQUIRED. Shown in /extensions list output.
---
```

### `restrictiveness` scale

| Value | Meaning |
|-------|---------|
| 1 | Advisory / lint-level. Lower-priority opinions, often style. |
| 2 | Soft constraint. Frequently waived for good reason. |
| 3 | Standard production guardrail. Default for most security/testing rules. |
| 4 | High-stakes constraint. Waivers require senior sign-off. |
| 5 | Hard constraint. Waivers are exceptional and need a written rationale. |

When two enabled packs conflict on the same `rule_id` or overlapping subject area, the higher `restrictiveness` wins. Conflict + resolution is logged to `.claude/extensions/{pack}/conflict-log.md`.

## Rule ID Convention

Inside `<name>.md`, every rule MUST have a unique stable identifier:

```
## Rule {PACK_PREFIX}-NN: <Title>
```

Where `{PACK_PREFIX}` is a short uppercase token (`SECURITY`, `PBT`, `SOC2`, `HIPAA`, `PCI`, etc.) and `NN` is a zero-padded sequence (`01`, `02`, …, `99`). Once published, rule IDs MUST NOT be renumbered — they appear in evidence reports as audit trail.

Each rule MUST contain:
- A **Rule** section describing the constraint
- A **Verification** section with concrete, testable checks the code-reviewer can evaluate

## Detection Vocabulary Guidance

`detection_vocabulary` terms are matched against the codebase by `calibrate-scanner`. They drive the auto-recommendation flow (US-1, US-8). Best practices:

- **Prefer high-signal terms** — `phi`, `cardholder`, `tokenization` beat `patient`, `customer`, `account` (those are too generic).
- **Avoid `extensions/` matches** — the scanner excludes the `extensions/` directory itself, so the pack's own rule files don't trigger self-detection.
- **Pair-confidence beats single-term** — calibrate scores higher when 2+ terms co-occur in the same file (`phi` + `access_log` in `backend/handlers/`).
- **Keep the list short** — 5-15 terms is the sweet spot. More than 25 dilutes precision.

## Versioning

- **Patch (1.0.0 → 1.0.1)**: typo fix, clarification, non-semantic edit.
- **Minor (1.0.0 → 1.1.0)**: new rule added (next free rule ID).
- **Major (1.0.0 → 2.0.0)**: existing rule reworded in a way that could change PR approval outcomes, or a rule removed.

`.claude/extensions/.enabled.json` records the version a project opted into. On a major-version bump, the session-start hook prompts the user to review changes before upgrading.

## Forbidden in packs

To preserve the advisory-only enforcement model (LD-1), packs MUST NOT contain:

- Executable scripts (`.sh`, `.py`, `.js`) — packs are markdown only
- `PreToolUse` or `PostToolUse` hook entries — enforcement happens via code-reviewer prompt injection, not runtime hooks
- Hardcoded paths to project-specific files — rules are codebase-agnostic
- Telemetry, network calls, or secrets

A mechanical test rejects packs containing any of these (Phase 6 task 6.3).

## Registering a New Pack

1. Create `extensions/<domain>/<name>/` with the 2 files above.
2. Append to `portable.manifest`:
   ```
   extension-dir extensions/<domain>/<name>
   ```
3. Add `<domain>/<name>` to the target bundle's `extensions` array (default home: `bundles/shield.json`).
4. Run `./compiler.sh --bundle shield` to verify the pack copies into the bundle output.
5. Run `tests/suites/mechanical/14-extensions-frontmatter.sh` to verify the schema.

That's it — no compiler edits, no skill edits, no agent edits.
