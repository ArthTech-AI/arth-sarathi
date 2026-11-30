# Knowledge Graph

The knowledge graph indexes your project's shared KB files (`.claude/knowledge/shared/`) into a
queryable node store. Instead of loading every KB file on every workflow invocation, skills can
ask "what's most relevant to this task?" and get back only the highest-signal nodes.

It ships as part of the `development` category and consists of three shell scripts —
`kg-ingest.sh`, `kg-query.sh`, `kg-write.sh` — with no external dependencies beyond `bash`,
`jq`, and `python3`.

---

## How it works

### Lifecycle

```
KB files (.md)  →  kg-ingest.sh  →  graph.jsonl
                                         ↓
                              kg-query.sh "task context"
                                         ↓
                           Ranked node summaries (stdout)
                                         ↓
                              kg-write.sh (write-back)
                                         ↓
                           Reinforced weights in graph.jsonl
```

### Ingest

`kg-ingest.sh` reads every `.md` file in `.claude/knowledge/shared/` and splits on `###`
headings (code-block-aware). Each `###` section becomes one node. `##` headings are treated as
section containers and stored as metadata, not nodes. Files with no `###` headings (e.g.
`vocabulary.md`) fall back to `##`-level splitting.

Keywords are extracted at ingest time: lowercase, split on non-alphanumeric characters, stopwords
removed, deduped. Node hashes (SHA-256 of type+heading+body) enable write-back dedup.

### Query

`kg-query.sh` tokenizes the query string the same way, then scores each node:

```
score = (matched_keywords / query_keywords) * node_weight
```

Type-based weights: `convention`/`pattern` = 1.2, `domain`/`decision` = 1.0,
`vocabulary` = 0.8, `otel` = 0.5. Default threshold: 0.25. Nodes below the threshold are
excluded. Output is capped at ~2,000 tokens by reducing N if needed.

### Write-back

`kg-write.sh` appends new learnings captured during a workflow. If the same content is written
twice (same SHA-256), it reinforces the existing node (weight +0.1) instead of creating a
duplicate.

### Storage format

`graph.jsonl` — one JSON object per line:

```jsonl
{"_schema":1,"_ingested":"2026-04-12T10:00:00Z","_source_count":6,"_node_count":33}
{"id":"conv-001","type":"convention","source":"conventions.md","parent_section":"Source: /calibrate deep scan","heading":"Bash (primary language)","body":"...","keywords":["bash","script","pipefail"],"weight":1.2,"hash":"a1b2c3...","last_seen":"2026-04-12T10:00:00Z"}
```

The graph directory `.claude/knowledge/graph/` is gitignored — it is derived from KB files and
does not belong in version control.

---

## Getting started

### 1. Install

The knowledge-graph skill is part of the `development` category:

```bash
# Add to an existing install
install.sh --categories development .

# Or during first-time setup
install.sh --setup .
# Select "development" in the category picker
```

### 2. Build the graph

Run from your project root (the directory containing `.claude/`):

```bash
.claude/skills/knowledge-graph/kg-ingest.sh
```

This scans `.claude/knowledge/shared/*.md` and writes `.claude/knowledge/graph/graph.jsonl`.
If KB files don't exist yet, run `/calibrate` first to populate them.

If the install ran against an existing KB, `install.sh` does this automatically as a post-install
step and prints a smoke-test result.

### 3. Test a query

```bash
.claude/skills/knowledge-graph/kg-query.sh "bash script conventions"
```

Expected output — top nodes matching "bash", "script", "conventions":

```
## Bash (primary language)
- Every script starts with `#!/bin/bash` and `set -euo pipefail`
- Variables: `snake_case`, constants: `SCREAMING_CASE`
...

## Hook Pattern
#!/bin/bash
# {Event} hook: {description}
...
```

### 4. Rebuild after KB changes

Whenever you edit a file in `.claude/knowledge/shared/`, rebuild:

```bash
.claude/skills/knowledge-graph/kg-ingest.sh --rebuild
```

`kg-query.sh` detects staleness automatically: if any KB file is newer than `graph.jsonl`, it
emits a warning to stderr and exits with code 3.

---

## CLI reference

### kg-ingest.sh

```
Usage: kg-ingest.sh [--rebuild]

Options:
  --rebuild   Delete graph.jsonl before writing (fresh build, not incremental)

Exit codes:
  0   Success
  1   Fatal error (KB dir missing, jq/python3 not found)
```

Idempotent: running twice on unchanged KB files produces byte-identical `graph.jsonl`.

### kg-query.sh

```
Usage: kg-query.sh "<context string>" [options]

Options:
  --top N         Max nodes to return (default: 10)
  --threshold F   Min relevance score 0.0–1.0 (default: 0.25)
  --type TYPE     Filter by node type: convention|pattern|domain|decision|vocabulary|otel
  --debug         Write per-node scoring details to stderr

Exit codes:
  0   Success — fresh results (or empty, which is also valid)
  1   Fatal error
  3   Results returned but graph is stale (any KB file newer than graph.jsonl)

Output format (stdout):
  ## {heading}
  {full body text}

  ## {heading}
  {full body text}
```

### kg-write.sh

```
Usage: kg-write.sh <node_type> "<summary>" "<source_file>"

node_type:  convention | pattern | domain | decision | vocabulary | otel

Exit codes:
  0   Success (node added or reinforced)
  1   graph.jsonl not found — run kg-ingest.sh first
  2   Invalid arguments

Output (stdout):
  Added node conv-007: <summary>
  Reinforced node conv-007: <summary>   (if same content written before)
```

---

## Integration guide

### The supplemental pattern

Never replace existing KB file reads. Add the graph query as a pre-step that provides
additional ranked context:

```bash
# In your SKILL.md, BEFORE reading KB files:

# Knowledge Graph Context (supplemental)
kg_script=".claude/skills/knowledge-graph/kg-query.sh"
if [ -f "$kg_script" ]; then
    kg_result=$("$kg_script" "<extract 3-5 keywords from task description>" 2>/dev/null)
    kg_exit=$?
    # kg_exit=0 + non-empty: prepend as supplemental context
    # kg_exit=3 (stale), kg_exit=1 (error), or empty: skip graph entirely
fi
# ALWAYS proceed with existing KB reads regardless of graph output
```

Rules:
1. If `kg-query.sh` doesn't exist → skip silently, proceed normally
2. If exit 0 and output non-empty → prepend graph output as supplemental context BEFORE manual KB reads
3. If exit 3 (stale), exit 1 (error), or empty → skip graph output, use full KB reads only
4. Never replace Tier 0-1 KB reads — the graph is always supplemental in P0

### Example: /fix integration

```markdown
**Knowledge Graph Context (supplemental — run before Tier 0-1 KB reads):**
```bash
kg_result=$(.claude/skills/knowledge-graph/kg-query.sh "<bug keywords>" 2>/dev/null)
kg_exit=$?
# Exit 0 + non-empty → prepend as context; exit 3/1/empty → skip
```
Rules:
- If kg-query.sh not found: skip silently
- If exit 0 + non-empty: prepend BEFORE Tier 1 reads
- If exit 3 (stale) or exit 1 (error) or empty: skip, proceed with manual reads
- ALWAYS proceed with existing Tier 0-1 KB reads
```

### Adding write-back to a skill

After a workflow completes and a new decision is made:

```bash
.claude/skills/knowledge-graph/kg-write.sh decision \
    "Auth middleware rewrite driven by legal compliance — not tech-debt" \
    "domain.md"
```

Write-back is best-effort. If `kg-write.sh` fails, the workflow should not fail — log the error
and continue.

---

## How it improves workflows

### /fix — bug fix context

**Before:** /fix reads `domain.md` and `conventions.md` in full (~3,500 tokens)

**After:** kg-query.sh "auth middleware bug" returns the 2-3 most relevant nodes (~400 tokens)
as supplemental context before the full reads. The fix agent sees ranked context first.

```bash
.claude/skills/knowledge-graph/kg-query.sh "auth middleware session token bug"
```

Returns (example):
```
## Entity Registration (CRITICAL)
Adding a new agent or skill requires updating 5 files...

## Symlink Behavior
Symlinks always target ~/.claude-agents/ (canonical install path)...
```

### /implement — feature context

```bash
.claude/skills/knowledge-graph/kg-query.sh "add new skill distribution" --type domain
```

Returns domain nodes ranked by relevance — entity registration rules, distribution channels,
category definitions — giving the implement agent the most relevant domain constraints first.

### /planning — architecture context

```bash
.claude/skills/knowledge-graph/kg-query.sh "hook system triage router architecture" --top 5
```

Returns the Hook System, Advisor Mode, and Monitor System domain nodes alongside the Hook Pattern
and Advisor Mode Pattern nodes — the exact context needed for planning a hooks-related feature.

---

## FAQ

### Why not TF-IDF or embeddings?

The KB corpus is ~33 nodes / 15KB. TF-IDF requires a document corpus large enough for
inverse-document-frequency to be statistically meaningful (typically 100+ documents). Embeddings
require an external model call. Keyword overlap is fast, deterministic, and produces correct
results for a corpus this size. If the KB grows to 200+ nodes, the scoring algorithm can be
upgraded without changing the interface.

### Where is the data stored?

All graph data lives in `.claude/knowledge/graph/graph.jsonl` — a plain JSONL file in your
project directory. It is gitignored by default (added by `install.sh`). The source of truth is
always the KB markdown files in `.claude/knowledge/shared/`; the graph is a derived artifact.

### How do I refresh the graph after editing KB files?

```bash
.claude/skills/knowledge-graph/kg-ingest.sh --rebuild
```

Or without `--rebuild` for an incremental update (preserves `last_seen` timestamps for unchanged
nodes). The staleness detection in `kg-query.sh` will warn you (stderr + exit 3) if you forget.

### What if my KB is empty?

`kg-ingest.sh` exits cleanly with a message if no KB files exist. `kg-query.sh` exits 0 with
empty stdout if `graph.jsonl` is missing. All skills that use the graph fall back to their
existing full-file KB reads — no behavioral change until the graph is populated.

Run `/calibrate` to populate the KB from your project's source code, then rebuild:

```bash
# In Claude Code
/calibrate

# Then rebuild the graph
.claude/skills/knowledge-graph/kg-ingest.sh
```

### How do I debug low-relevance results?

Use `--debug` to see per-node scoring:

```bash
.claude/skills/knowledge-graph/kg-query.sh "your query" --debug 2>&1 | head -30
```

This prints query tokens, per-node match details, and the final N/token budget to stderr while
keeping stdout clean for consumption by calling scripts.

### Can I add custom node types?

Not in v1. The supported types are `convention`, `pattern`, `domain`, `decision`, `vocabulary`,
and `otel`. Custom types would require updates to `kg-ingest.sh` (FILE_TYPES map),
`kg-write.sh` (validation), and weight assignments. This is a planned extension for a future
version.
