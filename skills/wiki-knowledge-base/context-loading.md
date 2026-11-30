# Context Loading Protocol

Standardized protocol for how agents and skills load knowledge into context.
All agents and skills MUST follow this protocol to keep context budgets
predictable and cost routing consistent.

## Tiered Loading Hierarchy

Load context in order. Each tier adds more but costs more. Stop when you have
enough context for the task.

### Tier 0 — Always Load (~1-2K tokens)

Read unconditionally. These are tiny and essential.

| File | What | How |
|------|------|-----|
| `CLAUDE.md` | Tech stack, test commands, architecture | Full read |
| `.claude/project-profile.md` | Architecture, conventions, domain model (from /calibrate) | Full read if exists, skip gracefully if missing |

### Tier 0.5 — Knowledge Graph Query (~0.4-0.8K tokens)

Optional fast-path that surfaces the most relevant `shared/` nodes before
loading full files. Run after Tier 0, before Tier 1.

```bash
KG_SCRIPT="${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/kg-query.sh"   # plugin install: Claude Code substitutes the root at load
[ -f "$KG_SCRIPT" ] || KG_SCRIPT=".claude/skills/knowledge-graph/kg-query.sh"   # symlink install
if [[ -f "$KG_SCRIPT" ]]; then
    kg_result=$("$KG_SCRIPT" "<3-5 task keywords>" 2>/dev/null)
    kg_exit=$?
    # Exit 0 + non-empty  → prepend as supplemental context before Tier 1
    # Exit 3 (stale)      → skip, proceed to Tier 1 directly
    # Exit 1 (error)      → skip, proceed to Tier 1 directly
    # Empty output        → skip, proceed to Tier 1 directly
fi
# Tier 0.5 never replaces Tier 1 — always proceed with full KB reads
```

| Condition | Token cost | Action |
|-----------|-----------|--------|
| Exit 0, non-empty | ~400-800 | Prepend before Tier 1 reads |
| Exit 0, empty | 0 | Skip; graph found no matches |
| Exit 3 (stale) | 0 | Skip; fall back to Tier 1 full reads |
| Exit 1 (error) | 0 | Skip; fall back to Tier 1 full reads |
| Script missing | 0 | Skip silently |

**Rule:** If the graph returns results, agents see ranked context first, then the
full KB files. If the graph fails or is empty, behavior is identical to Tier 1
alone — there is no degradation, only a missed optimization.

**Scope:** The graph indexes `shared/` files only (`conventions.md`, `domain.md`,
`patterns.md`, `decisions.md`, `vocabulary.md`). It does not index `agents/`,
`skills/`, `qa-knowledge/`, or wiki pages — those remain Tier 1-3 only.

### Tier 1 — Load If Exists (~2-4K tokens)

Small files that provide accumulated project knowledge. Full read is fine
because these files grow slowly (append-only, pruned periodically).

| File | What | Who writes it |
|------|------|---------------|
| `.claude/knowledge/shared/conventions.md` | Coding rules discovered from code | All agents |
| `.claude/knowledge/shared/domain.md` | Business rules beyond code | `/planning`, `qa-domain`, agents |
| `.claude/knowledge/shared/patterns.md` | Architecture patterns established | `/planning`, `architect` |
| `.claude/knowledge/shared/decisions.md` | ADRs with rationale | `/planning`, `architect`, `perf` |
| `.claude/knowledge/agents/{self}.md` | Agent-specific past learnings | The agent itself |
| `.claude/wikis/*/wiki/index.md` | Topic wiki catalogs (one per wiki) | `/wiki-knowledge-base` |

**Rule**: If any Tier 1 file exceeds 5KB, switch to Tier 2 grep-then-read
for that file.

### Tier 2 — Selective Loading (~2-6K tokens)

Search first, read only what matches. Used for larger or more numerous files.

| Source | Search method | Read what |
|--------|---------------|-----------|
| `.claude/qa-knowledge/incidents/` | `grep -rl "{keywords}" incidents/` | Only matching incident files |
| `.claude/qa-knowledge/bug-patterns.md` | `grep -i "{keywords}" bug-patterns.md` | Only matching lines + context |
| `.claude/knowledge/skills/{name}.md` | `grep -i "{keywords}"` | Only matching sections |
| `.claude/wikis/*/wiki/pages/` | Grep wiki index for keywords → read matching pages | 3-8 relevant pages max |

**Rule**: Never read all files in a directory without filtering first.

### Tier 3 — Subagent-Isolated (zero main context cost)

For expensive searches over large content. The subagent reads everything;
the parent agent gets a distilled summary.

| Task | Subagent | Model | When to use |
|------|----------|-------|-------------|
| Codebase search | `explore-light` | haiku | Always for code exploration |
| Pattern matching in KB | `explore-light` | haiku | KB has > 10 incident files |
| Wiki page search | `explore-light` | haiku | Wiki has > 20 pages |
| Test file discovery | `explore-light` | haiku | Finding related test files |

**Rule**: explore-light returns max 500 words. If you need more detail,
read specific files yourself after identifying them via the subagent.

## Wiki Discovery

When a skill needs domain context beyond the project KB, it discovers topic wikis:

```bash
# Find all topic wikis
ls -d .claude/wikis/*/wiki/index.md 2>/dev/null
```

For each wiki found:
1. Read `wiki/index.md` (Tier 1 — small catalog file)
2. Grep the index for keywords relevant to the current task
3. If matches found, read those specific pages (Tier 2)
4. If wiki has > 20 pages, use explore-light subagent instead (Tier 3)

**Integration point**: Skills inject wiki context into their shared context
blocks alongside project KB content. The wiki provides domain research;
the project KB provides codebase-specific patterns.

## Cost Routing Reference

Normalized model assignments for all toolkit operations. Use this as the
single source of truth for which model to assign.

### Agent Model Assignments

| Tier | Model | When | Examples |
|------|-------|------|----------|
| **Reasoning** | opus | Architecture, strategy, synthesis, planning leads | architect, product-manager, design-studio-create |
| **Execution** | sonnet | Implementation, review, QA, debugging, domain work | frontend, backend, qa, qa-challenger, code-reviewer, sre, troubleshooter, ops, performance |
| **Scanning** | haiku | Mechanical search, file discovery, metadata extraction, reporting | explore-light, qa-test-promoter, stakeholder-reporter, meeting-prep |

### Subagent Model Assignments in Skills

| Task | Model | Rationale |
|------|-------|-----------|
| Codebase exploration (explore-light) | haiku | 60x cheaper than opus — mechanical search |
| Test file discovery | haiku | File matching, no reasoning needed |
| KB/wiki search | haiku | Index scan + grep, mechanical |
| Pattern matching in incidents | haiku | Keyword matching over structured files |
| Spec generation (Phase 0 in /planning) | sonnet | Structured output, moderate reasoning |
| Debate participants (PM, Architect) | opus | Deep reasoning, synthesis, tradeoffs |
| Devils advocate / challenger | sonnet | Adversarial but structured |
| Implementation agents (frontend, backend) | sonnet | Code generation, follows plan |
| Red team / code reviewer | sonnet | Review against criteria |
| QA agents | sonnet | Test generation, coverage analysis |
| SRE investigation agents | sonnet | Diagnosis, structured response |
| Wiki lint scanning | haiku | Mechanical: dead links, orphans, index drift |

### Decision Framework

When deciding which model for a new subagent:

```
Does it require judgment, synthesis, or strategy?
  → YES: opus
  → NO: Does it generate code or structured analysis?
    → YES: sonnet
    → NO: Is it search, scan, count, or report?
      → YES: haiku
      → NO: Default to sonnet
```

## Context Budget Guidelines

| Context category | Target budget | Hard limit |
|-----------------|---------------|------------|
| Tier 0 (CLAUDE.md + profile) | ~2K tokens | 5K |
| Tier 1 (shared knowledge + wiki indexes) | ~4K tokens | 8K |
| Tier 2 (selective KB + wiki pages) | ~4K tokens | 10K |
| Total knowledge context | ~10K tokens | 20K |
| Codebase context (from explore-light) | ~2K tokens | 5K |
| **Grand total injected context** | **~12K tokens** | **25K** |

These are guidelines, not enforced limits. The goal is predictable context
usage so agents have room for their actual work.

## Write-Back Protocol (KB + KG — Dual Write)

After completing work, skills and agents write learnings to BOTH the knowledge base
files AND the knowledge graph. The KB files are the source of truth (human-readable,
git-tracked). The KG is the query index (fast lookup, keyword-ranked).

**CRITICAL: Always write to BOTH.** Writing only to KB means the graph goes stale.
Writing only to KG means the learning is lost on next `kg-ingest --rebuild`.

### Step 1: Write to KB file (source of truth)

1. **Only write when something NEW is discovered** — not every session
2. **Deduplicate** — grep the target file for similar content before appending
3. **Use consistent format**:
   ```markdown
   ### {ISO date} — {agent/skill name} ({context})
   {What was learned}
   ```
4. **Never overwrite** — append only. Pruning is done by `/qa-learn prune`
5. **File to the right place**:
   - Coding rules → `knowledge/shared/conventions.md`
   - Business rules → `knowledge/shared/domain.md`
   - Architecture patterns → `knowledge/shared/patterns.md`
   - Architecture decisions → `knowledge/shared/decisions.md`
   - Agent-specific learnings → `knowledge/agents/{agent-name}.md`
   - Skill-specific patterns → `knowledge/skills/{skill-name}.md`
   - Bug patterns → `qa-knowledge/bug-patterns.md`
   - Incidents → `qa-knowledge/incidents/{date}-{slug}.md`
   - Coverage gaps → `qa-knowledge/coverage-gaps.md`

### Step 2: Write to KG (query index)

After writing to the KB file, ALSO update the knowledge graph so the new
learning is immediately queryable by other skills without a full re-ingest.

```bash
KG_WRITE="${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/kg-write.sh"   # plugin install: Claude Code substitutes the root at load
[ -f "$KG_WRITE" ] || KG_WRITE=".claude/skills/knowledge-graph/kg-write.sh"   # symlink install
if [ -f "$KG_WRITE" ]; then
    # Map KB file → KG node type
    #   conventions.md → convention
    #   domain.md      → domain
    #   patterns.md    → pattern
    #   decisions.md   → decision
    #   vocabulary.md  → vocabulary
    #   bug-patterns   → domain (treated as domain knowledge)
    #   incidents      → domain (treated as domain knowledge)

    "$KG_WRITE" "{node_type}" "{one-line summary of learning}" "{source skill/agent}"
fi
```

**Node type mapping:**

| KB file written to | KG node type | Weight |
|--------------------|-------------|--------|
| `conventions.md` | `convention` | 1.2 |
| `patterns.md` | `pattern` | 1.2 |
| `domain.md` | `domain` | 1.0 |
| `decisions.md` | `decision` | 1.0 |
| `vocabulary.md` | `vocabulary` | 0.8 |
| `bug-patterns.md` | `domain` | 1.0 |
| `incidents/*.md` | `domain` | 1.0 |

**If `kg-write.sh` is not available** (skill not installed), skip silently.
The KB file write is the durable record — the KG is rebuilt from KB files
on next `kg-ingest.sh` run anyway.

### Step 3 — arth-memory shadow write (opt-in third leg)

An OPT-IN third leg that mirrors each new KB entry into the org's arth-memory
store as a typed item, so it is queryable via `compile_context`/`constraint_check`
before the next on-merge import. Gate it with one single command:

```bash
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-memory.sh" dual-write-enabled
```

Only if it prints `on` AND the `mcp__arth-memory__write` tool is available in
the session, call `mcp__arth-memory__write` ONCE per KB entry written in Step 1:

- **type** — mapped from the KB file:
  - `decisions.md` → `decision`
  - `conventions.md`, `bug-patterns.md`, `incidents/*.md` → `constraint` with
    `severity: "soft"` and a POPULATED `applies_to[]` (file globs/areas the rule
    covers) + `check_hint` — NEVER an empty `applies_to`
  - `patterns.md`, `domain.md`, `vocabulary.md` → `fact`
- **statement** — the entry's one-line summary (the same typed, already-extracted
  summary passed to `kg-write.sh`). NEVER paste raw prose, transcripts, or file
  bodies — raw prose is `/ingest`-only and skills do not call `/ingest` (F5).
- **scope_level** — `"project"`
- **scope_key** — from `bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-memory.sh" scope-key`
- **source_id** — `calibrate:<scope_key>:<category>:<slug>` where `<category>` is
  the KB filename stem (`conventions|patterns|domain|decisions|vocabulary`) and
  `<slug>` is the entry heading run through the importer's exact `_slug` rule:
  lowercase, every run of non-word characters (`[^a-z0-9_]`) replaced by a
  single underscore `_`, leading/trailing underscores stripped, truncated to
  80 chars. Example: heading `Use Postgres for queues!` →
  `calibrate:acme/api:decisions:use_postgres_for_queues`. Underscores, never
  hyphens — the separator must match `arth-memory-import-calibrate` byte-for-byte
  or supersession breaks. This is the SAME scheme the shipped importer uses
  (it diverges from plan F4's `kb:<rel_path>:<section_slug>` — the toolkit follows
  the importer), so the next on-merge re-import SUPERSEDES the shadow write
  instead of duplicating it.
  For KB files OUTSIDE the importer's categories (`bug-patterns.md`,
  `incidents/*.md`), use the file stem (`bug-patterns`, `incidents`) as
  `<category>`: these are shadow-write-only (no on-merge import covers them),
  so idempotency comes from the stable source_id alone — re-writing the same
  heading supersedes the earlier shadow write, and no importer collision exists.

ANY failure or `{error: ...}` response — including `offline_write_unsupported`
from a local read-replica — means: log one short line and continue. The Step 1
markdown write already secured durability; the shadow write is best-effort.

**When `dual-write-enabled` prints `off` or the `mcp__arth-memory__write` tool
is absent, Steps 1–2 alone are the complete protocol** — exactly today's
behavior, no extra output, no error.

### Step 4: Reinforce existing nodes (optional — KG only)

When a skill READS a KG node and finds it useful (informed a decision, caught
a bug, guided architecture), call `kg-write.sh` with the SAME summary to
increase its weight (+0.1 per reinforcement). This makes frequently-useful
knowledge rank higher in future queries.

```bash
# After using a KG node that proved valuable
"$KG_WRITE" "{same_type}" "{same_summary}" "{skill that benefited}"
```

This is optional but valuable. It creates a feedback loop: knowledge that
actually helps gets ranked higher, stale knowledge gradually fades.

## Unified Read + Write Reference for Skills

Every workflow skill should follow this exact pattern. Copy-paste this block
into new skills and fill in the `{keywords}` placeholder.

### Read Pattern (Tier 0 → 0.5 → 1 → 2)

```
Phase: Context Gathering
─────────────────────────
1. Read CLAUDE.md + project-profile.md                     (Tier 0 — always)
2. kg-query.sh "{task keywords}" --top 10                   (Tier 0.5 — fast index)
   → Provides: ranked prior decisions, conventions, patterns, domain rules
   → If unavailable: skip, proceed to Tier 1
3. Read shared KB files: conventions.md, domain.md,         (Tier 1 — full read)
   patterns.md, decisions.md, vocabulary.md
   → KG results SUPPLEMENT these, not replace them
   → If a Tier 1 file > 5KB: switch to grep-then-read (Tier 2)
4. Grep qa-knowledge/ and wiki indexes for task keywords    (Tier 2 — selective)
   → Only read matching files/sections
5. explore-light for codebase scan                          (Tier 3 — subagent)
   → Returns distilled summary, zero main context cost
```

### Write Pattern (KB file + KG node)

```
Phase: Knowledge Write-Back
────────────────────────────
Trigger: When the skill discovers something NEW that future sessions should know.

1. Determine what was learned:
   - New coding rule?         → conventions.md + KG type "convention"
   - New business rule?       → domain.md + KG type "domain"
   - New architecture pattern? → patterns.md + KG type "pattern"
   - Architecture decision?   → decisions.md + KG type "decision"
   - Bug pattern?             → bug-patterns.md + KG type "domain"
   - Incident?                → incidents/{date}-{slug}.md + KG type "domain"

2. Deduplicate: grep target KB file for similar content

3. If NEW:
   a. Append to KB file (format: ### {date} — {skill} ({context})\n{learning})
   b. kg-write.sh {type} "{one-line summary}" "{skill name}"

4. If KG node was used and proved useful:
   → kg-write.sh {type} "{same summary}" "{skill}" (reinforces weight)
```

### Which Skills MUST Follow This Protocol

Every skill that makes decisions informed by project context:

| Skill | Read tiers used | Write-back expected |
|-------|----------------|---------------------|
| `/planning` | 0 → 0.5 → 1 → 3 → wiki | decisions, patterns, domain |
| `/implement` | 0 → 0.5 → 1 → 3 | conventions, patterns, domain |
| `/fix` | 0 → 0.5 → 1 → 2 → wiki | bug-patterns, incidents |
| `/qa` | 0 → 0.5 → 1 → 2 | bug-patterns, coverage-gaps, flaky-tests |
| `/review-pr` | 0 → 0.5 → 1 → 2 → wiki | conventions, patterns (if new found) |
| `/perf` | 0 → 0.5 → 1 | patterns, decisions |
| `/incident` | 0 → 0.5 → 1 → 2 | incidents, bug-patterns |
| `/sre` | 0 → 0.5 → 1 | decisions (infra), conventions |
| `/autopilot` | 0 → 0.5 → 1 | patterns, conventions, bug-patterns |
| `/ci-fix` | 0 → 0.5 → 2 | bug-patterns, incidents |
| `/pr` | 0 → 1 | skills/pr.md only (lightweight) |
| `/calibrate` | 0 → 1 (full scan) | project-profile, best-practices |
| `/precheck` | 0 only | marker file only |
| `/ship` | 0 only | none |

Skills that only read Tier 0 (`/precheck`, `/ship`) don't need KG integration —
they don't make knowledge-informed decisions.
