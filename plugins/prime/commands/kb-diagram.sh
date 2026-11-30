#!/usr/bin/env bash
# kb-diagram.sh — Render KB architecture diagram
# Reads .claude/knowledge/graph/graph.jsonl (built by kg-ingest.sh),
# emits Mermaid or DOT source; SVG best-effort via system `dot`.
# Exit codes:
#   0  success (sparse KB is OK — legend flags missing files)
#   2  KB dir missing
#   3  graph has 0 nodes
#   4  required dependency missing (jq or python3)

set -euo pipefail

# ============================================================================
# Constants
# ============================================================================

KB_DIR=".claude/knowledge/shared"
GRAPH_DIR=".claude/knowledge/graph"
GRAPH_FILE="${GRAPH_DIR}/graph.jsonl"
DIAGRAM_DIR=".claude/knowledge/diagrams"

SKILL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RENDER_PY="${SKILL_DIR}/render.py"
KG_INGEST="${SKILL_DIR}/../knowledge-graph/kg-ingest.sh"

FORMAT="mermaid"
OUTPUT_BASE=""
NO_INGEST=0
PUSH_ADAPTER=""

# ============================================================================
# Argument Parsing
# ============================================================================

while [[ $# -gt 0 ]]; do
    case "$1" in
        --format=*)
            FORMAT="${1#--format=}"
            shift
            ;;
        --format)
            FORMAT="${2:-mermaid}"
            shift 2
            ;;
        --output=*)
            OUTPUT_BASE="${1#--output=}"
            shift
            ;;
        --output)
            OUTPUT_BASE="${2:-}"
            shift 2
            ;;
        --no-ingest)
            NO_INGEST=1
            shift
            ;;
        --push=*)
            PUSH_ADAPTER="${1#--push=}"
            shift
            ;;
        --push)
            PUSH_ADAPTER="${2:-}"
            shift 2
            ;;
        --help|-h)
            cat <<'HELP'
Usage: kb-diagram.sh [--format=mermaid|dot] [--output=PATH] [--no-ingest] [--push <adapter>|auto] [--help]

Options:
  --format=mermaid|dot   Output format (default: mermaid)
  --output=PATH          Output file basename (without extension)
  --no-ingest            Skip kg-ingest.sh; use existing graph.jsonl
  --push <adapter>|auto  Push diagram to a connected diagramming MCP adapter
  --help                 Show this help

Output files:
  .claude/knowledge/diagrams/kb-architecture.mmd   (format=mermaid)
  .claude/knowledge/diagrams/kb-architecture.dot   (format=dot)
  .claude/knowledge/diagrams/kb-architecture.svg   (format=dot AND dot installed)

Exit codes:
  0  Success
  2  .claude/knowledge/shared/ directory not found
  3  Knowledge graph has 0 nodes
  4  Required dependency missing (jq or python3)

Known limitations (v1):
  --filter and --depth for large KBs (>40 nodes) not yet implemented.
  Type-based clustering keeps typical KBs (<25 nodes) readable.
HELP
            exit 0
            ;;
        *)
            echo "Unknown option: $1" >&2
            echo "Run with --help for usage." >&2
            exit 1
            ;;
    esac
done

# ============================================================================
# Validate format
# ============================================================================

if [[ "$FORMAT" != "mermaid" && "$FORMAT" != "dot" ]]; then
    echo "Error: --format must be 'mermaid' or 'dot', got '${FORMAT}'" >&2
    exit 1
fi

# ============================================================================
# Dependency Checks
# ============================================================================

if ! command -v python3 &>/dev/null; then
    echo "Error: python3 required. Install: brew install python3 / apt install python3" >&2
    exit 4
fi

if ! command -v jq &>/dev/null; then
    echo "Error: jq required. Install: brew install jq / apt install jq" >&2
    exit 4
fi

# ============================================================================
# KB dir check
# ============================================================================

if [[ ! -d "$KB_DIR" ]]; then
    echo "Error: KB dir not found. Fix: run /calibrate or create the directory." >&2
    exit 2
fi

# ============================================================================
# Run kg-ingest unless --no-ingest
# ============================================================================

if [[ "$NO_INGEST" -eq 0 ]]; then
    if [[ ! -x "$KG_INGEST" ]]; then
        echo "Error: kg-ingest.sh not found or not executable at ${KG_INGEST}" >&2
        exit 1
    fi
    # The shared graph engine supports the stock macOS Bash 3.2 runtime.

fi

if [[ "$NO_INGEST" -eq 0 ]]; then
    # Run from project root so kg-ingest picks up .claude/knowledge/shared/
    if ! "$KG_INGEST" >/dev/null 2>&1; then
        echo "Error: kg-ingest.sh failed. See above for details." >&2
        "$KG_INGEST" >&2 2>&1 || true
        exit 1
    fi
fi

# ============================================================================
# Check graph file has nodes
# ============================================================================

if [[ ! -f "$GRAPH_FILE" ]]; then
    echo "Error: graph.jsonl not found at ${GRAPH_FILE}. Run kg-ingest.sh first." >&2
    exit 3
fi

# Count data lines (skip header line with _schema)
NODE_COUNT=$(python3 -c "
import json, sys
count = 0
with open('${GRAPH_FILE}') as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if '_schema' not in obj and 'id' in obj:
            count += 1
print(count)
" 2>/dev/null || echo 0)

if [[ "$NODE_COUNT" -eq 0 ]]; then
    echo "Error: knowledge graph has 0 nodes. Fix: add ## / ### headings to files in .claude/knowledge/shared/." >&2
    exit 3
fi

# ============================================================================
# Prepare output paths
# ============================================================================

mkdir -p "$DIAGRAM_DIR"

if [[ -n "$OUTPUT_BASE" ]]; then
    OUT_BASE="$OUTPUT_BASE"
else
    OUT_BASE="${DIAGRAM_DIR}/kb-architecture"
fi

OUT_MMD="${OUT_BASE}.mmd"
OUT_DOT="${OUT_BASE}.dot"
OUT_SVG="${OUT_BASE}.svg"

# ============================================================================
# Render
# ============================================================================

if [[ "$FORMAT" == "mermaid" ]]; then
    python3 "$RENDER_PY" mermaid < "$GRAPH_FILE" > "$OUT_MMD"
    echo "Diagram written: ${OUT_MMD} (${NODE_COUNT} nodes)"
else
    python3 "$RENDER_PY" dot < "$GRAPH_FILE" > "$OUT_DOT"
    echo "Diagram written: ${OUT_DOT} (${NODE_COUNT} nodes)"
    # Best-effort SVG via system `dot`
    if command -v dot &>/dev/null; then
        dot -Tsvg "$OUT_DOT" -o "$OUT_SVG" 2>/dev/null && echo "SVG written:     ${OUT_SVG}" || true
    else
        echo "Warning: graphviz 'dot' not found. Wrote DOT source only. Fix: brew install graphviz / apt install graphviz" >&2
    fi
fi

# ============================================================================
# Push adapter (NTH-A)
# ============================================================================

if [[ -n "$PUSH_ADAPTER" ]]; then
    ADAPTER_REGISTRY="${SKILL_DIR}/adapters/registry.py"
    if [[ ! -f "$ADAPTER_REGISTRY" ]]; then
        echo "Error: adapter registry not found at ${ADAPTER_REGISTRY}" >&2
        exit 1
    fi
    python3 - "$PUSH_ADAPTER" "$GRAPH_FILE" "$SKILL_DIR" <<'PYEOF'
import sys, os, json

adapter_name = sys.argv[1]
graph_file   = sys.argv[2]
skill_dir    = sys.argv[3]

# Add skill_dir to path so 'adapters' is importable as a package
sys.path.insert(0, skill_dir)

try:
    from adapters import registry as reg
    from adapters.base import AdapterError
except ImportError as e:
    print(f"Error: could not load adapter registry: {e}", file=sys.stderr)
    sys.exit(1)

try:
    adapter = reg.get_adapter(adapter_name)
except reg.AdapterNotAvailable as e:
    print(str(e), file=sys.stderr)
    sys.exit(8)
except Exception as e:
    print(f"Error loading adapter '{adapter_name}': {e}", file=sys.stderr)
    sys.exit(1)

nodes = []
with open(graph_file) as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if "_schema" not in obj and "id" in obj:
            nodes.append(obj)

try:
    result = adapter.push({"nodes": nodes}, target=None)
except AdapterError as e:
    print(f"Error: {e}", file=sys.stderr)
    sys.exit(1)

print(f"Prepared {result.nodes_pushed} node operations via {adapter_name}; no MCP call or publication performed.")
if getattr(result, "pen_path", None):
    print(f"File: {result.pen_path}")
PYEOF
fi

exit 0
