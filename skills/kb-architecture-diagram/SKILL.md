---
name: kb-architecture-diagram
description: "Render the project knowledge base as an architecture diagram (Mermaid or DOT/SVG) from graph.jsonl, with optional push to connected diagramming MCPs."
user-invocable: true
arguments: "[--format=mermaid|dot] [--output=PATH] [--no-ingest] [--push <adapter>|auto] [--help]"
trigger: "kb-diagram|architecture diagram|kb architecture|knowledge diagram|diagram knowledge"
cost: "1x"
priority: 50
---

# /kb-diagram — Knowledge Base Architecture Diagram

Renders your project's `.claude/knowledge/shared/` KB files as an architecture diagram.

## Usage

```
/kb-diagram                          # Mermaid output (default) → .mmd
/kb-diagram --format=dot             # DOT source → .dot; SVG if `dot` installed
/kb-diagram --format=mermaid         # Explicit Mermaid (same as default)
/kb-diagram --output=<path>          # Override output file basename
/kb-diagram --no-ingest              # Skip kg-ingest, use existing graph.jsonl
/kb-diagram --push pencil            # Push diagram to Pencil (MCP required)
/kb-diagram --push auto              # Auto-detect first connected diagramming MCP
/kb-diagram --help                   # Show this help
```

## Output Files

| Path | When |
|------|------|
| `.claude/knowledge/diagrams/kb-architecture.mmd` | `--format=mermaid` (default) |
| `.claude/knowledge/diagrams/kb-architecture.dot` | `--format=dot` |
| `.claude/knowledge/diagrams/kb-architecture.svg` | `--format=dot` AND `dot` on PATH |

## Exit Codes

| Code | Meaning |
|------|---------|
| 0 | Success (sparse KB with missing files is exit 0; legend marks them ✗) |
| 2 | KB directory `.claude/knowledge/shared/` not found |
| 3 | Knowledge graph has 0 nodes (add ## / ### headings to KB files) |
| 4 | Required dependency missing (`jq` or `python3`) |

## Known Limitations (v1)

- `--filter` and `--depth` flags for large KBs (> 40 nodes) are not yet implemented.
  Type-based clustering keeps the diagram readable for typical KBs (< 25 nodes).
- `--push` prepares operations; it does not execute MCP calls. Discover configured servers through the active host, then verify actual callable tools and invoke them to publish. Claude reads `~/.claude.json`/`.mcp.json`; `ARTH_HARNESS=codex-cli` reads Codex configuration.
  Available adapters depend on connected MCPs; run `--push auto` to see what's detected.

## Auto-Refresh

A PostToolUse hook (`kb-diagram-refresh.sh`) fires automatically when you save any
`.claude/knowledge/shared/*.md` file and re-renders the diagram in the background.
No `--watch` flag needed.

## Cost

Negligible — inline tools only (kg-ingest.sh, jq, optional graphviz). No agent spawns.
