# Knowledge Graph — Usage Guide

Practical guide for using the knowledge-graph feature. No prior knowledge of the
implementation is required.

For the full technical architecture, see [knowledge-graph-architecture.md](knowledge-graph-architecture.md).

---

## 1. What Is the Knowledge Graph?

The knowledge graph is an index that helps your AI assistant find the most relevant
project knowledge for each task — automatically, without you having to tell it where
to look.

Think of it like a search engine built specifically for your project's coding rules
and patterns. When you run `/fix` on a bug, instead of the assistant reading every
knowledge file from top to bottom, it can ask "what's most relevant to this
authentication bug?" and get back only the 2-3 sections that actually matter.

The knowledge graph reads from `.claude/knowledge/shared/` — the files that
`/calibrate` creates and that agents update over time (your conventions, domain
rules, architecture patterns). It does not replace those files. It indexes them so
agents can search them faster.

---

## 2. How It Helps You Code Better

### Surfaces rules you didn't know existed

Your KB accumulates coding rules, past bug fixes, and architecture decisions over
time. You don't need to read all of them. The graph surfaces the ones relevant to
whatever the agent is working on right now.

### Prevents repeating past mistakes

When a bug fix is written to the KB, it becomes searchable context for future
similar bugs. An agent fixing an authentication issue today will automatically see
the note that says "auth middleware rewrite was driven by legal compliance, not
tech-debt" — and won't re-propose the tech-debt version.

### Keeps new code consistent with existing patterns

When an agent implements a new feature, it queries the graph for architecture
patterns. Instead of guessing how the project structures services or names files,
it gets the actual patterns extracted from your codebase.

### Works without you reading the KB files

The graph is passive — you don't interact with it directly. Skills query it
automatically before they do their work. The benefit accrues without any extra
steps from you.

---

## 3. Getting Started

### Step 1: Install

The knowledge-graph skill is part of the `development` category:

```bash
# Add to an existing install
~/.claude-agents/install.sh --categories development .

# Or during first-time interactive setup
~/.claude-agents/install.sh --setup .
# Select "development" in the category picker
```

If you install via the plugin marketplace, it is included in the `forge` bundle:

```
/plugin install forge@arthai
```

### Step 2: Populate the KB first

The graph reads from `.claude/knowledge/shared/`. If you have not run `/calibrate`,
those files do not exist yet. Run calibration first:

```
/calibrate
```

This scans your codebase and creates the KB files that the graph will index.

### Step 3: Build the graph

```bash
.claude/skills/knowledge-graph/kg-ingest.sh
```

If the install ran against an existing KB, this step was done automatically as part
of installation. You can verify with a test query (see below).

### Step 4: Test a query

Run a query using keywords from your project:

```bash
# Find conventions about bash scripts
.claude/skills/knowledge-graph/kg-query.sh "bash script conventions"

# Find domain rules about authentication
.claude/skills/knowledge-graph/kg-query.sh "auth middleware session token"

# Find architecture patterns for adding a new skill
.claude/skills/knowledge-graph/kg-query.sh "add skill registration manifest install"
```

Expected output: one or more `## Heading / body` blocks from your KB files, ranked
by relevance. If the KB is fresh and populated, you will see results within a second.

### Step 5: Rebuild after editing KB files

Any time you edit a file in `.claude/knowledge/shared/`, rebuild the graph:

```bash
.claude/skills/knowledge-graph/kg-ingest.sh --rebuild
```

The `--rebuild` flag deletes the old graph before writing the new one (clean slate).
Without it, the ingest is incremental but equivalent — the output is the same either
way because the graph is fully regenerated from the KB files each time.

---

## 4. Everyday Usage

You do not run the graph commands directly in normal use. Skills call them
automatically.

### /fix — bug fixes

When you run `/fix #42`, the skill queries the graph with keywords from the bug
description before it starts reading files. The fix agent sees the most relevant
conventions and domain rules first.

```
/fix #42 --severity high
  → kg-query.sh "auth session token middleware" (automatic)
  → ranked KB context injected into fix agent context
  → agent reads full KB files as backup
  → fix proceeds with better-targeted context
```

### /implement — feature builds

When `/implement` is planned for future integration, it will query the graph for
architecture patterns and domain rules relevant to the feature being built.

### /planning — architecture work

The planning skill can query the graph for existing patterns before proposing new
architecture — preventing proposals that conflict with established decisions.

### The pattern across all skills

Any skill that reads KB context can be extended with the graph. The integration is
a 5-line block at the start of the skill's knowledge-loading phase. As more skills
adopt it, you get better context quality across more workflows automatically.

---

## 5. How It Works With Your Existing Knowledge Base

### The graph reads, not writes, the KB files

The ingest step (`kg-ingest.sh`) reads `.claude/knowledge/shared/*.md` and builds
an index. It never modifies those files. The KB files remain the source of truth.

### File-to-node-type mapping

Each KB file maps to a node type with a relevance weight:

| KB File | Node Type | Weight |
|---------|-----------|--------|
| `conventions.md` | convention | 1.2 (highest) |
| `patterns.md` | pattern | 1.2 (highest) |
| `domain.md` | domain | 1.0 |
| `decisions.md` | decision | 1.0 |
| `vocabulary.md` | vocabulary | 0.8 |
| `otel-test-results.md` | otel | 0.5 |

Conventions and patterns rank highest because they are the most directly
actionable for code generation tasks.

### The graph index is gitignored

The graph lives at `.claude/knowledge/graph/graph.jsonl` and is gitignored by
default. You do not need to commit it. It is a derived artifact — rebuild it any
time with `kg-ingest.sh`.

### Editing KB files → rebuild graph

If you edit `conventions.md` to add a new rule, that rule is not in the graph
until you rebuild. The staleness check in `kg-query.sh` detects this automatically:
if any KB file is newer than the graph, it warns and the calling skill falls back
to reading the files directly. No data loss, but no graph speedup until you rebuild.

### The graph never replaces direct KB reads

Even when the graph returns results, skills always read the full KB files afterward
as a backup. The graph provides a ranked pre-filter; it is never the only source
of knowledge.

---

## 6. Troubleshooting

### "Warning: Knowledge graph may be stale. Run kg-ingest.sh to refresh."

A KB file was edited after the last ingest. Run:

```bash
.claude/skills/knowledge-graph/kg-ingest.sh --rebuild
```

### "No results" from kg-query.sh

Three possible causes:

1. **KB is empty** — run `/calibrate` to populate `.claude/knowledge/shared/`
2. **Graph is empty** — run `kg-ingest.sh` to build it
3. **Query tokens don't match KB content** — try different keywords, or use
   `--debug` to see scoring details (see below)

### Want to see why a query returned what it did

```bash
.claude/skills/knowledge-graph/kg-query.sh "your query" --debug 2>&1 | head -40
```

The `--debug` flag writes per-node scoring to stderr while keeping stdout clean.
You will see: query tokens, each node's match set, individual scores, and the
final N selected.

### Filter results to a specific knowledge type

```bash
# Only conventions (coding rules)
.claude/skills/knowledge-graph/kg-query.sh "bash pipefail" --type convention

# Only domain rules
.claude/skills/knowledge-graph/kg-query.sh "auth session" --type domain

# Only architecture patterns
.claude/skills/knowledge-graph/kg-query.sh "hook system" --type pattern
```

Valid types: `convention`, `pattern`, `domain`, `decision`, `vocabulary`, `otel`

### Want to start completely fresh

```bash
.claude/skills/knowledge-graph/kg-ingest.sh --rebuild
```

This deletes the existing graph and rebuilds from the current KB files.

### The graph is missing entirely

```bash
ls .claude/knowledge/graph/graph.jsonl
```

If missing, run:

```bash
.claude/skills/knowledge-graph/kg-ingest.sh
```

If the skill directory is missing, re-run `install.sh --categories development .`
to restore the symlinks.

### Adjusting scoring sensitivity

By default, nodes need a relevance score of at least 0.25 to appear in results.
If you are getting too many results, raise the threshold:

```bash
.claude/skills/knowledge-graph/kg-query.sh "your query" --threshold 0.4
```

If you are getting too few, lower it:

```bash
.claude/skills/knowledge-graph/kg-query.sh "your query" --threshold 0.1
```

For skills, the threshold is set in the integration block and can be tuned per
use case.
