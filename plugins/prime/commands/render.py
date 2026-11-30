#!/usr/bin/env python3
"""render.py — graph.jsonl → Mermaid or DOT diagram.

Usage:
    python3 render.py mermaid < graph.jsonl > kb-architecture.mmd
    python3 render.py dot     < graph.jsonl > kb-architecture.dot

Input: graph.jsonl produced by kg-ingest.sh (one JSON object per line).
Output: diagram source text to stdout.
Exit codes: 0 success, 1 fatal error.
"""

import hashlib
import json
import re
import sys
from typing import Dict, List, Any

# Minimum shared keyword count to draw a cross-cluster edge
EDGE_THRESHOLD = 3

# KB files whose presence/absence is shown in the legend.
# Covers the five /calibrate standard files plus otel-test-results.md
# (produced by the knowledge-graph layer).
EXPECTED_KB_FILES = ["conventions.md", "patterns.md", "decisions.md",
                     "domain.md", "vocabulary.md", "otel-test-results.md"]


def safe_id(raw_id: str) -> str:
    """Return a collision-proof identifier for Mermaid / DOT nodes.

    Strategy: keep a lowercased slug for readability, then append an 8-char
    md5 suffix of the ORIGINAL id. This guarantees foo-bar and foo_bar
    (which would both slugify to foo_bar) produce distinct node ids.
    """
    slug = re.sub(r"[^A-Za-z0-9_]", "_", raw_id).strip("_") or "n"
    digest = hashlib.md5(raw_id.encode("utf-8")).hexdigest()[:8]
    return f"{slug}_{digest}"

# Human-readable labels per node type
TYPE_LABELS: Dict[str, str] = {
    "convention": "Conventions",
    "pattern": "Patterns",
    "domain": "Domain",
    "decision": "Decisions",
    "vocabulary": "Vocabulary",
    "otel": "Observability",
}


def load_graph(stream) -> List[Dict[str, Any]]:
    """Read graph.jsonl lines, skip schema header, return node list."""
    nodes = []
    for line in stream:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        # Skip schema/header line
        if "_schema" in obj:
            continue
        if "id" in obj and "type" in obj and "heading" in obj:
            nodes.append(obj)
    return nodes


def extract_edges(nodes: List[Dict[str, Any]]) -> List[tuple]:
    """Return list of (id_a, id_b) for cross-type pairs with >= EDGE_THRESHOLD shared keywords."""
    edges = []
    for i, a in enumerate(nodes):
        for j, b in enumerate(nodes[i+1:], start=i+1):
            if a["type"] == b["type"]:
                continue
            kw_a = set(a.get("keywords", []))
            kw_b = set(b.get("keywords", []))
            if len(kw_a & kw_b) >= EDGE_THRESHOLD:
                edges.append((a["id"], b["id"]))
    return edges


def escape_mermaid(text: str) -> str:
    """Escape text for Mermaid node labels."""
    text = text.replace('"', "&quot;")
    text = text.replace("\n", " ")
    text = text.replace("\r", "")
    # Strip leading/trailing whitespace
    return text.strip()


def escape_dot(text: str) -> str:
    """Escape text for DOT labels."""
    text = text.replace("\\", "\\\\")
    text = text.replace('"', '\\"')
    text = text.replace("\n", "\\n")
    text = text.replace("\r", "")
    return text.strip()


def build_legend_mermaid(nodes: List[Dict[str, Any]]) -> str:
    """Build a Mermaid legend subgraph showing ✓/✗ for expected KB files."""
    present_sources = {n.get("source", "") for n in nodes}
    lines = ["    subgraph Legend[\"KB Files\"]", "        direction TB"]
    for kb_file in EXPECTED_KB_FILES:
        mark = "✓" if kb_file in present_sources else "✗"
        label = escape_mermaid(f"{mark} {kb_file}")
        safe_id = "leg_" + kb_file.replace(".", "_").replace("-", "_")
        lines.append(f"        {safe_id}[\"{label}\"]")
    lines.append("    end")
    return "\n".join(lines)


def build_legend_dot(nodes: List[Dict[str, Any]]) -> str:
    """Build a DOT legend cluster showing ✓/✗ for expected KB files."""
    present_sources = {n.get("source", "") for n in nodes}
    lines = ['    subgraph cluster_legend {',
             '        label="KB Files";',
             '        style=dotted;']
    for kb_file in EXPECTED_KB_FILES:
        mark = "\u2713" if kb_file in present_sources else "\u2717"
        label = escape_dot(f"{mark} {kb_file}")
        safe_id = "leg_" + kb_file.replace(".", "_").replace("-", "_")
        lines.append(f'        {safe_id} [label="{label}", shape=plaintext];')
    lines.append("    }")
    return "\n".join(lines)


def render_mermaid(nodes: List[Dict[str, Any]]) -> str:
    """Emit Mermaid flowchart with subgraphs per type and keyword-overlap edges."""
    # Group by type
    by_type: Dict[str, List[Dict]] = {}
    for node in nodes:
        t = node["type"]
        by_type.setdefault(t, []).append(node)

    lines = ["flowchart TD"]

    # Subgraphs per type
    for node_type, type_nodes in by_type.items():
        label = TYPE_LABELS.get(node_type, node_type.title())
        lines.append(f"    subgraph {node_type}[\"{label}\"]")
        lines.append("        direction LR")
        for node in type_nodes:
            node_id = safe_id(node["id"])
            heading = escape_mermaid(node["heading"])
            lines.append(f"        {node_id}[\"{heading}\"]")
        lines.append("    end")

    # Legend
    lines.append(build_legend_mermaid(nodes))

    # Edges
    edges = extract_edges(nodes)
    for id_a, id_b in edges:
        lines.append(f"    {safe_id(id_a)} -.-> {safe_id(id_b)}")

    return "\n".join(lines) + "\n"


def render_dot(nodes: List[Dict[str, Any]]) -> str:
    """Emit DOT digraph with cluster_ subgraphs per type and keyword-overlap edges."""
    # Group by type
    by_type: Dict[str, List[Dict]] = {}
    for node in nodes:
        t = node["type"]
        by_type.setdefault(t, []).append(node)

    lines = ["digraph kb_architecture {",
             "    rankdir=LR;",
             "    node [shape=box, style=rounded, fontname=Helvetica];",
             "    edge [style=dashed, arrowhead=open];"]

    cluster_idx = 0
    for node_type, type_nodes in by_type.items():
        label = TYPE_LABELS.get(node_type, node_type.title())
        lines.append(f"    subgraph cluster_{cluster_idx} {{")
        lines.append(f"        label=\"{escape_dot(label)}\";")
        lines.append("        style=filled;")
        lines.append("        fillcolor=lightyellow;")
        for node in type_nodes:
            node_id = safe_id(node["id"])
            heading = escape_dot(node["heading"])
            lines.append(f"        {node_id} [label=\"{heading}\"];")
        lines.append("    }")
        cluster_idx += 1

    # Legend cluster
    lines.append(build_legend_dot(nodes))

    # Edges
    edges = extract_edges(nodes)
    for id_a, id_b in edges:
        lines.append(f"    {safe_id(id_a)} -> {safe_id(id_b)};")

    lines.append("}")
    return "\n".join(lines) + "\n"


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("mermaid", "dot"):
        print("Usage: render.py mermaid|dot < graph.jsonl", file=sys.stderr)
        sys.exit(1)

    fmt = sys.argv[1]
    nodes = load_graph(sys.stdin)

    if not nodes:
        # Caller (kb-diagram.sh) checks for 0 nodes before calling us,
        # but guard here too.
        print("Error: 0 nodes in graph.jsonl", file=sys.stderr)
        sys.exit(1)

    if fmt == "mermaid":
        sys.stdout.write(render_mermaid(nodes))
    else:
        sys.stdout.write(render_dot(nodes))


if __name__ == "__main__":
    main()
