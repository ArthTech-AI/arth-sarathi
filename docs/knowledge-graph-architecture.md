# Knowledge Graph — Architecture Guide

Technical reference for the knowledge-graph subsystem. Covers data flow, scoring
algorithm, schema, integration patterns, and design decisions.

For a plain-English usage guide, see [knowledge-graph-usage.md](knowledge-graph-usage.md).

---

## 1. System Overview

The knowledge graph is a **derived index** over the project's shared knowledge base
(KB) files in `.claude/knowledge/shared/`. It does not replace those files — it
provides a ranked, keyword-scored view of their contents so that skills can surface
the most relevant sections without reading every file in full.

The canonical data lives in the KB markdown files. The graph is always reconstructable
from them and is gitignored by default.

```
┌────────────────────────────────────────────────────────────────────────────┐
│ Knowledge Sources                                                          │
│                                                                            │
│  /calibrate ──┐                                                            │
│  Agents ──────┼──► .claude/knowledge/shared/*.md  (source of truth)       │
│  Humans ──────┘         conventions.md                                    │
│                         domain.md                                         │
│                         patterns.md                                       │
│                         decisions.md                                      │
│                         vocabulary.md                                     │
└──────────────────────────────┬─────────────────────────────────────────────┘
                               │
                        kg-ingest.sh
                               │
                               ▼
                  .claude/knowledge/graph/graph.jsonl
                  (derived index — gitignored)
                               │
                        kg-query.sh "task context"
                               │
                               ▼
                  Ranked node summaries → skills
                               │
                        kg-write.sh (write-back)
                               │
                               ▼
                  Reinforced weights in graph.jsonl
```

**Key property:** If the graph is missing or stale, every skill falls back to
reading KB files directly. The graph is a performance optimization, not a
correctness requirement.

---

## 2. Data Flow Architecture

### 2.1 Ingest Flow

```
KB markdown files
       │
       ▼
  Per-file loop (kg-ingest.sh)
       │
       ├── filename → node type (FILE_TYPES map)
       │   conventions.md  → convention (weight 1.2)
       │   patterns.md     → pattern    (weight 1.2)
       │   domain.md       → domain     (weight 1.0)
       │   decisions.md    → decision   (weight 1.0)
       │   vocabulary.md   → vocabulary (weight 0.8)
       │   otel-*.md       → otel       (weight 0.5)
       │
       ├── python3 parser: heading-split (code-block-aware)
       │   • ### headings → nodes
       │   • ## headings  → parent_section metadata (not nodes)
       │   • Fallback: ## splitting if no ### found (vocabulary.md)
       │   • Code fences tracked to avoid splitting inside blocks
       │
       ├── per-node:
       │   • node_id  = {prefix}-{NNN}  (sequential per type)
       │   • hash     = SHA-256(type + heading + body)
       │   • keywords = lowercase(heading + body) | split on non-alnum
       │                | filter stopwords | filter len<3 | dedup | sort
       │   • weight   = base type weight (1.2 / 1.0 / 0.8 / 0.5)
       │
       └── atomic write: tmp file → mv → graph.jsonl
           • tmp files cleaned via EXIT trap
           • timestamp derived from KB file max mtime (idempotent)
```

Idempotency: running `kg-ingest.sh` twice on unchanged KB files produces
byte-identical `graph.jsonl` because the ingest timestamp is derived from the
most-recently modified KB file's mtime rather than wall-clock time.

### 2.2 Query Flow

```
Task description string
       │
       ▼
  Tokenize: lowercase → split on [^a-z0-9] → filter stopwords/len<3
       │
       ├── query_tokens (set)
       │
       ├── per-node scoring:
       │   matched   = query_tokens ∩ node.keywords
       │   score     = (|matched| / |query_tokens|) * node.weight
       │   → discard if score < threshold (default 0.25)
       │
       ├── sort descending by score
       │
       ├── token budget loop:
       │   n = min(TOP_N, len(scored))
       │   while n > 1 and estimate_tokens(n) > MAX_TOKENS (2000):
       │       n -= 1
       │
       └── output: "## {heading}\n{body}" blocks (stdout)
                   per-node debug info (stderr, --debug only)
```

The token estimate uses `chars_per_token = 4` (conservative average for
English+code mixed text). The budget loop reduces `n` until the output fits
within the 2,000-token ceiling.

### 2.3 Write-Back Flow

```
Agent/skill discovers new learning
       │
       ▼
  kg-write.sh <type> "<summary>" "<source_file>"
       │
       ├── compute hash = SHA-256(type + summary)
       │
       ├── load graph.jsonl into memory
       │
       ├── check for duplicate by hash:
       │   FOUND:   weight += 0.1, last_seen = now   (reinforce)
       │   NOT FOUND: append new node               (add)
       │
       └── atomic rewrite: tmp file → mv → graph.jsonl
```

Write-back is **best-effort** — if `graph.jsonl` is missing or `kg-write.sh`
errors, the calling skill must not fail. The write is supplemental to the
markdown write-back in the KB files.

### 2.4 Staleness Flow

```
kg-query.sh called
       │
       ├── stat(graph.jsonl) → graph_mtime
       │
       ├── for each .claude/knowledge/shared/*.md:
       │       stat(kb_file) → kb_mtime
       │       if kb_mtime > graph_mtime → STALE=1, break
       │
       ├── STALE=1:
       │   • print warning to stderr
       │   • complete query (results are still returned)
       │   • exit 3 after python3 returns
       │
       └── Calling skill: exit 3 → skip graph output, fall back to full KB reads
```

Exit code 3 was chosen over stderr-only signaling because it is detectable
by callers without parsing text output, and it does not conflict with the
POSIX exit code conventions for success (0) and error (1).

---

## 3. Scoring Algorithm

### Formula

```
score = (matched_keywords / query_keywords) * node_weight
```

Where:
- `matched_keywords` = count of tokens shared between query and node
- `query_keywords` = total tokens in query (after stopword removal)
- `node_weight` = type-based weight from the table below

### Weight Tiers

| Node Type | Weight | Rationale |
|-----------|--------|-----------|
| `convention` | 1.2 | Coding rules — highest actionability |
| `pattern` | 1.2 | Architecture patterns — high actionability |
| `domain` | 1.0 | Business rules — important but broader |
| `decision` | 1.0 | ADRs — important but historical |
| `vocabulary` | 0.8 | Term definitions — useful but narrow |
| `otel` | 0.5 | Observability test results — rarely query-relevant |

### Threshold

Default: `0.25`. A node scoring below threshold is excluded from results.
This removes nodes with only incidental keyword overlap (e.g., a node about
"bash scripts" matching a query for "bash profile path" on the single word
"bash").

Callers can override: `--threshold 0.4` for stricter filtering.

### Token Budget

After scoring and sorting, the output is trimmed to fit within 2,000 tokens:

```
n = min(TOP_N, len(scored_nodes))
while n > 1:
    estimated = sum(len(heading) + len(body) for top-n nodes) / 4
    if estimated <= 2000: break
    n -= 1
```

The floor is `n = 1` — at minimum one node is always returned if it passes
threshold, regardless of its size.

---

## 4. graph.jsonl Schema (v1)

The graph is a JSONL file (one JSON object per line). Line 1 is always the
header; subsequent lines are node records.

### Header Line

```json
{"_schema":1,"_ingested":"2026-04-12T10:00:00Z","_source_count":6,"_node_count":33}
```

| Field | Type | Description |
|-------|------|-------------|
| `_schema` | integer | Schema version. Currently 1. |
| `_ingested` | ISO 8601 string | Timestamp of last ingest (derived from KB file max mtime) |
| `_source_count` | integer | Number of KB files processed |
| `_node_count` | integer | Total number of node lines |

### Node Line

```json
{
  "id":             "conv-001",
  "type":           "convention",
  "source":         "conventions.md",
  "parent_section": "Bash (primary language)",
  "heading":        "Script Structure",
  "body":           "Every script starts with #!/bin/bash and set -euo pipefail...",
  "keywords":       ["bash","euo","pipefail","script","set","starts"],
  "weight":         1.2,
  "hash":           "a1b2c3d4e5f6...",
  "last_seen":      "2026-04-12T10:00:00Z"
}
```

| Field | Type | Description |
|-------|------|-------------|
| `id` | string | Sequential ID within type (`conv-001`, `pat-003`, `dom-007`, etc.) |
| `type` | string | One of: `convention`, `pattern`, `domain`, `decision`, `vocabulary`, `otel` |
| `source` | string | Basename of the KB file this node was extracted from |
| `parent_section` | string | Text of the `##` heading above this node (empty if none) |
| `heading` | string | Text of the `###` heading (the node title) |
| `body` | string | Full text of the section below the `###` heading |
| `keywords` | string[] | Lowercase tokens extracted from heading + body, stopwords removed |
| `weight` | float | Type-based base weight (boosted by write-back reinforcement) |
| `hash` | string | SHA-256 of `type + heading + body` — used for write-back dedup |
| `last_seen` | ISO 8601 string | Set at ingest; updated on write-back reinforcement |

### Example Nodes

```jsonl
{"_schema":1,"_ingested":"2026-04-12T10:00:00Z","_source_count":5,"_node_count":27}
{"id":"conv-001","type":"convention","source":"conventions.md","parent_section":"Bash (primary language)","heading":"Script Structure","body":"Every script starts with `#!/bin/bash` and `set -euo pipefail`.\n- Variables: `snake_case`, constants: `SCREAMING_CASE`\n- Functions: `snake_case`, files: `kebab-case.sh`","keywords":["bash","case","constants","files","functions","kebab","screaming","script","snake","starts","structure","variables"],"weight":1.2,"hash":"a1b2c3...","last_seen":"2026-04-12T10:00:00Z"}
{"id":"dom-001","type":"domain","source":"domain.md","parent_section":"Entity Registration","heading":"Registration Requirements (CRITICAL)","body":"Adding a new agent or skill requires updating 5 files:\n1. portable.manifest\n2. install.sh → get_category_items()\n3. install.sh → get_category_label()\n4. install.sh → get_category_desc()\n5. install.sh → --help text","keywords":["adding","agent","category","desc","files","get","help","install","items","label","manifest","portable","registration","requires","skill","text","updating"],"weight":1.0,"hash":"b2c3d4...","last_seen":"2026-04-12T10:00:00Z"}
```

---

## 5. Integration Architecture

### The Supplemental Pattern

The knowledge graph must never replace existing KB file reads. It is always
additive — it provides ranked context before the full-file reads, which remain
the source of truth.

```bash
# In a SKILL.md, BEFORE reading KB files directly:

# --- Knowledge Graph Context (supplemental) ---
KG_SCRIPT=".claude/skills/knowledge-graph/kg-query.sh"
if [[ -f "$KG_SCRIPT" ]]; then
    kg_result=$("$KG_SCRIPT" "<3-5 task keywords>" 2>/dev/null)
    kg_exit=$?
fi

# Rules:
# kg_exit=0 + non-empty → prepend as supplemental context BEFORE Tier 1 reads
# kg_exit=3 (stale)     → skip graph; use full KB reads only
# kg_exit=1 (error)     → skip graph; use full KB reads only
# empty output          → skip graph; use full KB reads only
# script missing        → skip silently; use full KB reads only

# ALWAYS proceed with existing Tier 0-1 KB reads regardless of graph output
```

### Exit Code Contract

| Exit Code | Meaning | Caller Action |
|-----------|---------|---------------|
| 0 | Fresh graph, query completed | Use output if non-empty |
| 1 | Fatal error (jq/python3 missing, unreadable file) | Skip graph, proceed normally |
| 3 | Results returned but graph is stale | Skip graph, proceed normally |

Exit 0 with empty stdout is valid — it means the query found no nodes above
threshold. The calling skill should proceed directly to Tier 0-1 reads.

### P0 (Supplemental) vs N3 (Short-Circuit) Modes

Currently the knowledge graph operates in **P0 supplemental mode** only:

- **P0 supplemental**: Graph output prepends before full KB reads. Skills always
  read all Tier 0-1 KB files regardless of graph output. This is the safe default
  because the graph may be stale, empty, or unavailable.

- **N3 short-circuit** (not yet implemented): Graph output replaces full KB reads
  when the graph is fresh and returns high-confidence results. This would reduce
  Tier 1 token cost but requires confidence scoring beyond the current v1 algorithm.

P0 is the correct mode for v1: the graph provides a ranked pre-filter, but the
full KB files remain the authoritative context source.

### Write-Back Dual-Write Pattern

When a skill discovers a new learning that should persist, it writes to both the
markdown KB file AND the graph:

```bash
# 1. Write to KB markdown (append-only, source of truth)
cat >> .claude/knowledge/shared/domain.md <<EOF

### $(date +%Y-%m-%d) — skill-name (context)
Auth middleware rewrite driven by legal compliance, not tech-debt.
EOF

# 2. Write to graph (best-effort, reinforces matching queries)
kg_write_script=".claude/skills/knowledge-graph/kg-write.sh"
if [[ -f "$kg_write_script" ]]; then
    "$kg_write_script" decision \
        "Auth middleware rewrite driven by legal compliance — not tech-debt" \
        "domain.md" || true   # best-effort: never fail the workflow
fi
```

The graph write is always `|| true` because write-back failure must not abort
the workflow. The markdown write is the authoritative record.

---

## 6. Dependency Graph

### T1→T2→T5a Critical Path

The three scripts form a strict dependency chain:

```
kg-ingest.sh ──► graph.jsonl ──► kg-query.sh
                      │
                      └──────► kg-write.sh (read+rewrite)
```

- `kg-query.sh` and `kg-write.sh` both fail gracefully if `graph.jsonl` is absent
- `kg-ingest.sh` can run on an empty KB (exits 0 with informational message)
- No script calls another — they are independent tools with a shared data file

### External Dependencies

```
bash 3.2+      — set -euo pipefail, declare -A, process substitution
jq             — JSON construction in kg-ingest.sh, kg-query.sh
python3        — multiline markdown parsing in kg-ingest.sh; scoring in kg-query.sh
shasum / sha256sum — hash computation (macOS uses shasum, Linux uses sha256sum)
stat           — file mtime (-f flag on macOS, -c on Linux)
date           — ISO 8601 timestamp output (-r on macOS, -d on Linux)
```

No network calls. No external services. No package manager. The entire system
runs offline from a shell prompt.

### install.sh Integration

When `install.sh` installs the `development` category, it:
1. Symlinks `skills/knowledge-graph/` into `.claude/skills/knowledge-graph/`
2. Adds `.claude/knowledge/graph/` to `.gitignore`
3. If `.claude/knowledge/shared/` exists and contains `.md` files, runs
   `kg-ingest.sh` as a post-install step and prints a smoke-test query result

---

## 7. Design Decisions

### ADR-01: Keyword Overlap, Not TF-IDF

**Decision:** Use keyword intersection scoring (`matched / total * weight`) rather
than TF-IDF or BM25.

**Rationale:** TF-IDF requires inverse document frequency to be statistically
meaningful, which requires a corpus of 100+ documents. The KB corpus has ~33 nodes
across 5-6 files — IDF values would be dominated by noise. Keyword overlap is
deterministic, produces correct results at this corpus size, and requires no
training data or state beyond the node's keyword list.

**Future path:** If the KB grows to 200+ nodes, the scoring function in
`kg-query.sh` can be upgraded (IDF, BM25, or embedding similarity) without
changing the interface. The exit code contract and graph.jsonl format are
designed to accommodate a scoring upgrade transparently.

### ADR-02: No PageRank or Edge Weighting

**Decision:** graph.jsonl contains no edges between nodes.

**Rationale:** The KB files do not cross-reference each other. There are no
hyperlinks, `see also` references, or structural relationships between nodes that
would provide edge data. Without edges, PageRank-style link analysis would assign
uniform rank to all nodes and add no signal. Edges are a planned v2 extension if
KB authors add cross-references.

### ADR-03: No Edges in v1

**Decision:** The schema has no `edges` field and no relationship data.

**Rationale:** Related to ADR-02. Adding edges in v1 would require either manual
curation (high maintenance burden) or heuristic link detection (unreliable at this
corpus size). The v1 schema reserves schema version `_schema: 1` precisely so that
a future schema with edges can increment to `_schema: 2` while the query tool
handles both formats.

### ADR-04: Supplemental Not Replacement in P0

**Decision:** Skills always read Tier 0-1 KB files regardless of graph output.

**Rationale:** The graph can be stale, empty, or have been built from an older
version of the KB. Relying on it as the sole context source would silently degrade
agent quality when the graph falls behind. The supplemental pattern ensures the
worst-case is "graph adds nothing" rather than "graph provides wrong context." When
graph quality is proven over time, N3 short-circuit mode can be enabled selectively
per skill.

### ADR-05: Exit Code 3 for Staleness

**Decision:** `kg-query.sh` exits 3 when the graph is stale, not 0 with a stderr
warning.

**Rationale:** Callers cannot reliably detect a stderr message when they use
`2>/dev/null` (the common pattern for suppressing noise). A distinct exit code (3)
is detectable via `$?` without parsing text, is orthogonal to success (0) and fatal
error (1), and follows the convention used by diff tools (exit 1 = differences
found; exit 2 = error) of using non-zero non-one codes for special conditions.

### ADR-06: development Category, Not core

**Decision:** The knowledge-graph skill is in the `development` category, not `core`.

**Rationale:** The graph is an optimization layer that requires a populated KB to
provide value. Projects that have not run `/calibrate` have no KB files, so the
ingest step would produce an empty graph. Installing it in `core` would mean every
project gets the scripts but the scripts do nothing until calibration runs. Placing
it in `development` ensures it is only installed alongside the tools that populate
the KB (`/calibrate`, `/implement`, `/fix`).
