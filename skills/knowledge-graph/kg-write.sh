#!/usr/bin/env bash
# kg-write.sh — Write-back a new node to the knowledge graph with dedup
# Usage: kg-write.sh <node_type> "<summary>" "<source_file>"
# New node: appended with default type weight
# Duplicate (same hash): weight incremented +0.1, last_seen updated
# Exit 0 = success, Exit 1 = missing graph, Exit 2 = invalid args

set -euo pipefail

# Case dispatch works on macOS Bash 3.2 as well as Bash 4+.
type_weight() {
    case "$1" in convention|pattern) echo 1.2 ;; vocabulary) echo 0.8 ;; otel) echo 0.5 ;; *) echo 1.0 ;; esac
}
type_prefix() {
    case "$1" in convention) echo conv ;; pattern) echo pat ;; domain) echo dom ;; decision) echo dec ;; vocabulary) echo voc ;; otel) echo otel ;; *) echo node ;; esac
}
file_type() {
    case "$1" in patterns.md) echo pattern ;; domain.md) echo domain ;; decisions.md) echo decision ;; vocabulary.md) echo vocabulary ;; otel-test-results.md) echo otel ;; *) echo convention ;; esac
}
type_index() {
    case "$1" in convention) echo 0 ;; pattern) echo 1 ;; domain) echo 2 ;; decision) echo 3 ;; vocabulary) echo 4 ;; otel) echo 5 ;; esac
}


# ============================================================================
# Constants
# ============================================================================

GRAPH_DIR=".claude/knowledge/graph"
GRAPH_FILE="${GRAPH_DIR}/graph.jsonl"





VALID_TYPES="convention pattern domain decision vocabulary otel"

# ============================================================================
# Argument Parsing
# ============================================================================

if [[ $# -lt 3 ]]; then
    echo "Usage: kg-write.sh <node_type> \"<summary>\" \"<source_file>\"" >&2
    echo "  node_type: convention|pattern|domain|decision|vocabulary|otel" >&2
    exit 2
fi

NODE_TYPE="$1"
SUMMARY="$2"
SOURCE_FILE="$3"

valid=0
for t in $VALID_TYPES; do
    [[ "$NODE_TYPE" == "$t" ]] && valid=1 && break
done
if [[ "$valid" -eq 0 ]]; then
    echo "Error: invalid node_type '${NODE_TYPE}'" >&2
    echo "  Valid types: ${VALID_TYPES}" >&2
    exit 2
fi

if [[ -z "$SUMMARY" ]]; then
    echo "Error: summary cannot be empty" >&2
    exit 2
fi

# ============================================================================
# Dependency Check
# ============================================================================

if ! command -v jq &>/dev/null; then
    echo "Error: jq is required but not found in PATH" >&2
    exit 1
fi

if ! command -v python3 &>/dev/null; then
    echo "Error: python3 is required but not found in PATH" >&2
    exit 1
fi

# ============================================================================
# Guard: missing graph
# ============================================================================

if [[ ! -f "$GRAPH_FILE" ]]; then
    echo "Error: graph.jsonl not found at ${GRAPH_FILE}" >&2
    echo "Run kg-ingest.sh first to build the knowledge graph." >&2
    exit 1
fi

# ============================================================================
# Functions
# ============================================================================

get_sha256() {
    local input="$1"
    if command -v shasum &>/dev/null; then
        printf '%s' "$input" | shasum -a 256 | awk '{print $1}'
    else
        printf '%s' "$input" | sha256sum | awk '{print $1}'
    fi
}

# ============================================================================
# Main
# ============================================================================

TMP_FILE="${GRAPH_DIR}/.graph.tmp.$$"
trap 'rm -f "${TMP_FILE}"' EXIT

NOW=$(date -u +"%Y-%m-%dT%H:%M:%SZ")
BASE_WEIGHT="$(type_weight "$NODE_TYPE")"
ID_PREFIX="$(type_prefix "$NODE_TYPE")"
HASH=$(get_sha256 "${NODE_TYPE}${SUMMARY}")

python3 - "$GRAPH_FILE" "$TMP_FILE" "$NODE_TYPE" "$SUMMARY" "$SOURCE_FILE" "$HASH" "$BASE_WEIGHT" "$ID_PREFIX" "$NOW" <<'PYEOF'
import sys, json, re

graph_file  = sys.argv[1]
tmp_file    = sys.argv[2]
node_type   = sys.argv[3]
summary     = sys.argv[4]
source_file = sys.argv[5]
new_hash    = sys.argv[6]
base_weight = float(sys.argv[7])
id_prefix   = sys.argv[8]
now         = sys.argv[9]

header = None
nodes = []
with open(graph_file, 'r', encoding='utf-8') as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if '_schema' in obj:
            header = obj
        else:
            nodes.append(obj)

# Check for duplicate by hash
duplicate_idx = None
for i, node in enumerate(nodes):
    if node.get('hash') == new_hash:
        duplicate_idx = i
        break

if duplicate_idx is not None:
    node = nodes[duplicate_idx]
    old_weight = float(node.get('weight', base_weight))
    node['weight'] = round(old_weight + 0.1, 10)
    node['last_seen'] = now
    nodes[duplicate_idx] = node
    action = "Reinforced"
    node_id = node['id']
else:
    # Sequential ID based on count of same-type nodes
    type_count = sum(1 for n in nodes if n.get('type') == node_type)
    new_seq = type_count + 1
    node_id = f"{id_prefix}-{new_seq:03d}"

    stopwords = {'a','an','the','is','are','was','were','be','been','have','has','had',
                 'do','does','did','will','would','could','should','may','might','shall',
                 'can','not','no','and','or','but','if','in','on','at','to','for','of',
                 'with','by','from','as','use','used','using','also'}
    words = re.split(r'[^a-z0-9]+', summary.lower())
    keywords = sorted(set(w for w in words if len(w) >= 3 and w not in stopwords))

    new_node = {
        'id': node_id,
        'type': node_type,
        'source': source_file,
        'parent_section': '',
        'heading': summary,
        'body': summary,
        'keywords': keywords,
        'weight': base_weight,
        'hash': new_hash,
        'last_seen': now,
    }
    nodes.append(new_node)
    action = "Added"

if header is None:
    header = {'_schema': 1, '_ingested': now, '_source_count': 0, '_node_count': len(nodes)}
else:
    header['_node_count'] = len(nodes)

with open(tmp_file, 'w', encoding='utf-8') as f:
    f.write(json.dumps(header, separators=(',', ':')) + '\n')
    for node in nodes:
        f.write(json.dumps(node, separators=(',', ':')) + '\n')

print(f"{action} node {node_id}: {summary[:80]}")
PYEOF

mv "$TMP_FILE" "$GRAPH_FILE"
