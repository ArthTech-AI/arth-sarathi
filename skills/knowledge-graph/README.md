# knowledge-graph

Shell interface for querying the shared KB knowledge graph. Three scripts,
no external dependencies beyond `bash`, `jq`, and `python3`.

## Scripts

### kg-ingest.sh

Builds `graph.jsonl` from `.claude/knowledge/shared/*.md`.

```bash
# Build graph (idempotent — same KB files = byte-identical output)
.claude/skills/knowledge-graph/kg-ingest.sh

# Force full rebuild
.claude/skills/knowledge-graph/kg-ingest.sh --rebuild
```

**Output:** `.claude/knowledge/graph/graph.jsonl`

### kg-query.sh

Queries the graph by keyword overlap scoring.

```bash
# Basic query
.claude/skills/knowledge-graph/kg-query.sh "bash script conventions"

# With options
.claude/skills/knowledge-graph/kg-query.sh "entity registration" \
    --top 5 \
    --threshold 0.3 \
    --type domain \
    --debug
```

**Options:**

| Flag | Default | Description |
|------|---------|-------------|
| `--top N` | 10 | Max nodes to return |
| `--threshold F` | 0.25 | Min score (0.0-1.0) |
| `--type TYPE` | (all) | Filter by node type |
| `--debug` | off | Scoring details to stderr |

**Exit codes:** `0` = fresh success, `1` = error, `3` = stale graph

**Output format:**
```
## {heading}
{full body text}

## {heading}
{full body text}
```

### kg-write.sh

Appends a new node or reinforces an existing one (weight +0.1).

```bash
.claude/skills/knowledge-graph/kg-write.sh convention \
    "Always use set -euo pipefail in bash scripts" \
    "conventions.md"
```

**Exit codes:** `0` = success, `1` = missing graph, `2` = invalid args
(valid types: `convention pattern domain decision vocabulary otel` — anything else
exits 2 and writes nothing).

> **Durability — dual-write or it's ephemeral.** `kg-ingest.sh --rebuild` (run on
> every `/calibrate` and rescan) **deletes `graph.jsonl` and regenerates it solely
> from `.claude/knowledge/shared/*.md`**. A node added via `kg-write.sh` alone — and
> every `+0.1` reinforcement — is therefore **wiped on the next rebuild**. For a fact
> to survive, a skill must ALSO append it to the matching `shared/*.md` file **as a
> `### ` heading** (ingest only extracts `### `-headed sections as nodes; a flat
> bullet is absorbed into the previous node's body). The pattern every kg-writing
> skill follows: `printf '\n### %s — %s\n' "$(date +%F)" "$FACT" >> shared/<file>.md`
> first, then `kg-write.sh <type> "$FACT" "<source>"` for the fast-retrieval copy.

## Scoring Algorithm

```
score = (matched_keywords / query_keywords) * node_weight
```

Nodes below `--threshold` are excluded. Token budget caps output at ~2,000 tokens
by reducing N if needed.

## graph.jsonl Format

```
Line 1: {"_schema":1,"_ingested":"...","_source_count":6,"_node_count":33}
Line 2+: {"id":"conv-001","type":"convention","source":"conventions.md",...}
```

The graph directory is gitignored — it is derived from KB files and should not
be committed. Rebuild with `kg-ingest.sh` after any KB file changes.


## Token savings

`kg-token-savings.sh` quantifies the win versus reading the KB wholesale:

```
skills/knowledge-graph/kg-token-savings.sh .          # human-readable
skills/knowledge-graph/kg-token-savings.sh . --json   # machine-readable
```

The "pre" path is a kg-unaware skill reading every `.claude/knowledge/shared/*.md`
file in full on every run; the "post" path is `kg-query`'s ranked, threshold-filtered
output, capped at ~2,000 tokens. On this repo's own KB the measured delta is **~7,600
tokens saved per query (≈79%)**, and it compounds across the 10 kg-wired skills
(planning, implement, fix, qa, pr, review-pr, perf, ci-fix, implementation-plan, goal),
each of which now pulls ranked context instead of the whole knowledge base.
