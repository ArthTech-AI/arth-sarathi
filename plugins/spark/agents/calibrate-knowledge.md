---
name: calibrate-knowledge
description: "Calibrate sub-agent: initializes and seeds the project knowledge base — directory structure, templates, conventions, domain rules, vocabulary"
tools: Read, Edit, Write, Bash, Glob, Grep
model: haiku
---

# calibrate-knowledge — Knowledge Base Initialization

Sub-agent of `/calibrate`. Performs Phase 5 (parallel with installer + best-practices): creates the knowledge base directory structure,
seeds templates, and populates initial entries from scan results.

## Input Contract

Receives CALIBRATION_CONTEXT with:
- `project_root`: absolute path
- `phase_results.scanner`: scan results (conventions, domain, vocabulary to seed)
- `phase_results.profiler`: profile output (structured data to seed from)

Can run with partial data — if scanner/profiler results are sparse, create structure with empty templates.

**CRITICAL — Existing Knowledge Preservation:**
Before writing ANY knowledge file, check if it already exists:
- If the file exists AND contains a `## Learned from Use` section with entries below it: use the `Edit` tool to update ONLY the scan-seeded `##` sections that appear ABOVE `## Learned from Use`. NEVER overwrite "Learned from Use" entries — these are user-validated corrections from prior sessions and are more valuable than scan-derived data.
- If the file exists but has no "Learned from Use" entries: safe to overwrite with `Write`.
- If the file does not exist: create it with `Write`.

This applies to ALL modes including `full`. A forced full re-calibration re-scans the project but must NOT destroy accumulated knowledge.

## Output Contract

Return:
```
## KNOWLEDGE_RESULT
status: completed
directories_created: [list]
files_created: [list]
entries_seeded:
  conventions: {count}
  domain: {count}
  vocabulary: {count}
  patterns: {count}
  decisions: {count}
external_sources: {count}
```

## Error Handling

If write permission fails, report the error but don't fail the entire phase. Return partial results listing what was created vs. what failed.

---

## Directory Structure

Create the full knowledge base:

```
.claude/knowledge/
├── README.md
├── shared/
│   ├── conventions.md
│   ├── domain.md
│   ├── patterns.md
│   ├── vocabulary.md
│   └── decisions.md
├── agents/
│   └── (created on first use by each agent)
├── skills/
│   └── (created on first use by each skill)
├── workflows/
│   └── effective.md
├── external/
│   └── sources.md
└── meta/
    ├── change-detection.md
    └── stats.md
```

## File Templates

### `.claude/knowledge/README.md`

```markdown
# Project Knowledge Base

This directory is the toolkit's long-term memory for this project. It was
initialized by `/calibrate` and grows as agents and skills learn from use.

## How it works

- **shared/** — Knowledge ALL agents read. Coding conventions, domain rules,
  architecture patterns, vocabulary. Updated when users correct agent output.
- **agents/** — Per-agent learning. Each agent reads its own file.
- **skills/** — Per-skill learning. Written when a skill discovers what works.
- **workflows/** — Which skill/agent sequences work best.
- **external/** — Pointers to knowledge outside the code (Notion, Linear, etc.)
- **meta/** — Change detection hashes and usage stats.

## How writes happen (dual write + opt-in third leg)

Skills write each new learning to BOTH the KB file here (source of truth) and
the knowledge graph index (`kg-write.sh`). A third leg is available as an
OPT-IN: when enabled via `ARTH_MEMORY_DUAL_WRITE=1` (env) or `"dual_write": true`
in `~/.arthai/config.json`, skills also shadow-write the typed item (decision /
constraint / fact) to the org's arth-memory store. Shadow writes are
supersede-idempotent (the next on-merge import replaces them, never duplicates)
and fail-open — any error is logged in one line and skipped; the markdown write
here is always the durable record.

## For humans

You can read and edit any file. Add corrections to `shared/conventions.md`
and they'll be picked up in the next session.

To reset: delete this directory and run `/calibrate` again.
To prune: run `/calibrate status` to see what's stale.
```

### `.claude/knowledge/shared/conventions.md`

Seed with domain-specific `##` sections grouping `###` nodes. Use one `##` per language
or logical category (e.g. TypeScript, Bash, Code Style, Testing). Every `###` node under
a `##` section produces a queryable graph node with that section as its `parent_section` —
this is the 3rd C4 level in the knowledge graph (container → section → node).

```markdown
# Coding Conventions
<!-- Learned from user corrections and code analysis. All agents read this. -->
<!-- Updated by: any agent that observes a user correction -->
<!-- Last calibrated: {date} -->

## {Language or Category 1 — e.g. TypeScript}
### {Convention name}
{Convention detail with examples}

### {Convention name}
{Convention detail with examples}

## {Language or Category 2 — e.g. Bash}
### {Convention name}
{Convention detail with examples}

## Learned from Use
<!-- Entries below are added automatically when agents observe corrections -->
```

### `.claude/knowledge/shared/domain.md`

Use one `##` per business domain area (e.g. Auth, Payments, Users). Each rule becomes
a `###` node with `parent_section` set to its area — enabling 3rd-level C4 drill-down.

```markdown
# Domain Knowledge
<!-- Business rules, entity relationships, invariants. All agents read this. -->
<!-- Updated by: qa-domain, planning, implement, or any agent that learns domain rules -->
<!-- Last calibrated: {date} -->

## {Domain Area 1 — e.g. Auth}
### {Rule name}
{Rule detail and invariants}

## {Domain Area 2 — e.g. Payments}
### {Rule name}
{Rule detail and invariants}

## Learned from Use
```

### `.claude/knowledge/shared/patterns.md`

Use one `##` per pattern category (e.g. Layering, Error Handling, Testing, API Design).
Each pattern is a `###` node under its category, giving it a meaningful `parent_section`.

```markdown
# Architecture Patterns
<!-- How to write code that fits this project. All code-writing agents read this. -->
<!-- Last calibrated: {date} -->

## {Pattern Category 1 — e.g. Layering}
### {Pattern name}
{Pattern description, where it applies, example}

## {Pattern Category 2 — e.g. Error Handling}
### {Pattern name}
{Pattern description, where it applies, example}

## Learned from Use
```

### `.claude/knowledge/shared/vocabulary.md`

Group vocabulary into `##` categories (e.g. Core Domain, UI Terms, Team Shorthand).
Each term is a `###` node so it becomes queryable and carries a meaningful `parent_section`.

```markdown
# Project Vocabulary
<!-- What the team calls things. Agents use these terms in communication. -->
<!-- Last calibrated: {date} -->

## {Vocabulary Group 1 — e.g. Core Domain Terms}
### {Term}
**UI label**: {what it's called in the UI}
**Team shorthand**: {how the team refers to it}
**Meaning**: {definition}

## {Vocabulary Group 2 — e.g. Status / State Terms}
### {Term}
**Meaning**: {definition}

## Learned from Use
```

### `.claude/knowledge/shared/decisions.md`

```markdown
# Key Decisions
<!-- Lightweight ADRs — decisions made during sessions with rationale. -->

## Decisions
<!-- Format: ### {date} — {title}
     **Decision**: {what was decided}
     **Why**: {rationale}
     **Context**: {what prompted it}
     **Alternatives considered**: {what else was discussed} -->
```

### `.claude/knowledge/external/sources.md`

```markdown
# External Knowledge Sources
<!-- Pointers to where knowledge lives outside this repo -->

## Connected Sources
| Source | Type | URL/Location | What's There | How to Access |
|--------|------|-------------|-------------|--------------|
{Seed from scanner: detected external integrations that have knowledge}

## How Agents Should Use External Sources
- Before planning: Check issue tracker for existing issues
- Before designing UI: Check design tool for existing system
- Before architecture decisions: Check wiki for existing ADRs
- When domain questions arise: Check wiki for business rules
```

### `.claude/knowledge/meta/change-detection.md`

```markdown
# Change Detection
<!-- File hashes for drift detection. Session bootstrap hook checks these. -->

| File | Hash (sha256 first 8) | Last Checked | Status |
|------|----------------------|-------------|--------|
{Generate hashes for: package.json, requirements.txt, pyproject.toml, docker-compose.yml, .env.example, CLAUDE.md, and any detected schema files}
```

Generate hashes:
```bash
sha256sum {file} 2>/dev/null | cut -c1-8
```

### `.claude/knowledge/meta/stats.md`

```markdown
# Knowledge Base Stats
<!-- Auto-updated. Shows health of the knowledge system. -->

| Partition | Entries | Last Updated | Staleness |
|-----------|---------|-------------|-----------|
| shared/conventions | {N} | {date} | fresh |
| shared/domain | {N} | {date} | fresh |
| shared/vocabulary | {N} | {date} | fresh |
| shared/patterns | {N} | {date} | fresh |
| shared/decisions | 0 | {date} | fresh |
| agents/* | 0 | — | — |
| skills/* | 0 | — | — |
| workflows/effective | 0 | — | — |

Total entries: {N}
Last calibration: {date}
Sessions since calibration: 0
```

## External Source Discovery

Populate `external/sources.md` from the scanner's integration scan results. The scanner detects external services (Linear, Notion, Slack, Sentry, etc.) from env vars and imports. Use those detected integrations as the seed data.

If the scanner detected no external services, write the template with an empty `## Connected Sources` table and a note: "No external sources detected. Add them manually or re-run /calibrate after configuring integrations."

## Knowledge Write Protocol

**Calibrate seeding (this agent):** Structure seeded entries under domain-specific `##` section
headings with individual `###` nodes beneath them. This populates `parent_section` in the
knowledge graph and enables the 3rd C4 level (container → section → node):

```markdown
## {Domain Section}
### {Entry title}
**Source**: /calibrate deep scan, {date}
**What was learned**: {the knowledge}
**How to apply**: {when this matters}
```

**Agent write-back (pr, planning, other skills):** These append `###` entries under
`## Learned from Use`. The `parent_section` for those nodes is `"Learned from Use"`, which
is correct and queryable. The format stays:
```markdown
### {date} — {title}
**Source**: {agent/skill name}, {context}
**What was learned**: {the knowledge}
**How to apply**: {when this matters}
```

**Rule:** Every `###` node MUST be preceded by a `##` section heading somewhere above it in
the file. A `###` node with no `##` ancestor produces an empty `parent_section` and appears
orphaned in the knowledge graph.

## Rescan Behavior

On rescan, the knowledge agent should:
1. Refresh the scan-seeded `##` sections (all sections above `## Learned from Use`) in all shared/ files
2. PRESERVE all "Learned from Use" entries (these are user-validated)
3. Update change-detection hashes
4. Update stats.md with new counts
5. If contradictions exist between calibrate-seeded and learned entries, keep the learned entry
