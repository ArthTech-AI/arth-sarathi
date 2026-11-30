---
name: docs
description: "Audit and generate documentation for skills, agents, and hooks — including full per-skill customer doc pages. Usage: /docs <audit|write|check> <skill-name>"
user-invocable: true
arguments: "<audit|write|check> <skill-name>"
trigger: "docs|documentation|readme|getting.started|undocumented|doc.gap|missing.docs|skill page"
cost: "1x-10x"
priority: 45
---

# /docs — Documentation Lifecycle

Audit documentation coverage, generate missing entries, and write full per-skill
customer doc pages. Works WITH `generate-docs.sh` (which owns the reference tables) —
this skill owns everything that needs judgment: per-skill pages, README/guide mentions,
and quality auditing.

## The documentation bar (what "documented" means)

Every **user-invocable** skill must have, at minimum:

| Layer | Artifact | Produced by |
|-------|----------|-------------|
| Reference | row in skills-reference.md, catalog, site card, counts | `generate-docs.sh` / `generate-site.sh` — automatic |
| **Per-skill page** | `customer-docs/docs/skills/<name>.md` with all sections from `customer-docs/skills-page-required-sections.txt` | `/docs write <name>` + human review |
| **Task discoverability** | referenced from ≥1 task surface: README "What do you want to do?" / Workflows (in generate-docs.sh template), workflow-comparison.md, or a guide | `/docs write` proposes; human places |
| Mentions | README.md + GETTING-STARTED.md name mentions | `/docs write` |

Opt-out from task discoverability only: `discoverability: standalone` in the page
frontmatter — a reviewed decision for genuinely standalone utilities, never a default.

Enforced for every NEW skill by `hooks/pre-pr-docs-check.sh` (advisory from `/pr`,
`--strict` in CI). Existing skills predating this bar are grandfathered until backfilled
(see `.claude/plans/docs-phase3-4.md`).

## Mode Detection

Parse from arguments:
- `audit` or no argument → **Audit mode** — report gaps + quality issues, no writes
- `write [skill-name]` → **Write mode** — generate missing docs; with a skill name, generate that skill's full page
- `check` → **Check mode** — exit 0 if complete, exit 1 if gaps (for hooks/CI)

## What generate-docs.sh owns (never duplicate)

`customer-docs/README.md`, `docs/skills-reference.md`, `docs/agents-reference.md`,
`docs/hooks-reference.md`, `docs/plugin-catalog.md`, `docs/qa-guide.md`, `site/index.html`.
If a fact is wrong there, fix the SOURCE (frontmatter, bundles/*.json, the generator
template) and re-run the generators.

## Execution Steps

### Step 1: Detect Scope

**Check mode (from pre-PR hook / CI):** `git diff main...HEAD --name-only --diff-filter=A`
filtered to `skills/`, `agents/`, `hooks/`. None → exit 0.

**Audit/write mode:** every user-invocable item in `portable.manifest`
(skip `user-invocable: false` and anything in `internal.manifest`).

### Step 2: Check each item

For each in-scope skill, verify ALL of:

1. **Page exists**: `customer-docs/docs/skills/<name>.md`
2. **Required sections** (from `customer-docs/skills-page-required-sections.txt`):
   `grep -E "^## .*<section>"` for each
3. **One-liner matches frontmatter**: the page's `>` blockquote vs SKILL.md `description`
   (before "Usage:") — flag drift
4. **Synopsis matches usage**: page Synopsis code block vs frontmatter usage string
5. **Task surface**: `/name` appears in workflow-comparison.md, the generate-docs.sh
   README template, or `customer-docs/docs/guides/` — OR page has
   `discoverability: standalone`
6. **Links resolve**: every relative `[x](y.md#z)` in the page points at an existing
   file + heading
7. **Mentions**: name in README.md; name in GETTING-STARTED.md

For agents/hooks: README mention (as before) + a non-empty, customer-readable
frontmatter description (generators sanitize but can't invent).

### Step 3: Report (audit mode)

```
Documentation Audit Report
==========================
✓ Full bar (N): precheck, qa, ...
◐ Grandfathered, page missing (M): <names>          ← backfill queue
✗ Quality issues (K):
  planning: Synopsis drifts from frontmatter usage ("--fast" not a real flag)
  fix: page missing '## Troubleshooting'
Summary + next action per item.
```

### Step 4: Generate (write mode)

**`/docs write <skill-name>` — generate the full page:**

1. Read `skills/<name>/SKILL.md` in full (frontmatter + body) and
   `customer-docs/docs/skills/_TEMPLATE.md`.
2. Build the page:
   - H1 `/name`, one-liner = frontmatter description (pre-"Usage:")
   - **Synopsis** = frontmatter usage string
   - **Arguments & flags** = parsed from the usage string + flag handling in the body
     (omit section if none)
   - **When to use it / Examples / What it does / Output & artifacts / Troubleshooting**:
     summarize FROM THE SKILL BODY — phases become the numbered "What it does" list
     (mark any AskUserQuestion/confirmation step as a **user-confirmation checkpoint**),
     artifacts from what the body writes, troubleshooting from error paths the body
     handles. Realistic examples, not placeholders.
   - **Agents spawned** = any Task/agent spawns in the body, with model tier from
     model-policy.yml (omit if none)
   - **Related** = sibling skills the body references + the guide/workflow surface
   - Mark inferred prose with `<!-- draft: review -->` at the top of the page.
3. Propose the task-surface placement: name the exact routing-table row or
   workflow-comparison entry to add, and add it (matching surrounding format).
4. Run `./generate-docs.sh && ./generate-site.sh` so the reference table links the page
   and the site renders it. Verify zero WARN lines.

**`/docs write` (no name) — sweep:** README/GETTING-STARTED mention gaps (one-line
entries, matching surrounding format) + list which skills still need pages (do NOT
mass-generate pages unattended — pages need review; do them one at a time or via the
backfill plan).

### Step 5: Check mode output

Gaps for items changed in this PR → exit 1:
```
✗ 1 new skill below the documentation bar: <name>
  - no customer-docs/docs/skills/<name>.md (run: /docs write <name>)
  - not on any task surface
```
No gaps → exit 0, silent.

## Rules

- **Never overwrite existing content** — pages are append/patch only; regenerate only
  sections marked `<!-- draft: review -->` if asked
- **Fix sources, not generated files** — wrong reference row = fix frontmatter/generator
- **Copy-pasteable commands only** — no unresolved placeholders inside runnable blocks
- **Match the template exactly** — section order and headings from _TEMPLATE.md
- **Idempotent** — second run produces no changes
- **Page quality > page existence** — a page that parrots the one-liner into every
  section fails audit

## Cost

- audit/check: 1x — grep + file reads, no agent spawns
- write <skill>: up to 10x — reads the full SKILL.md and drafts prose (single inline pass,
  no agent spawns required; spawn explore-light only if the skill body exceeds ~1500 lines)
