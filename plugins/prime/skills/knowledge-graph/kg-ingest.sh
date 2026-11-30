#!/usr/bin/env bash
# kg-ingest.sh — Build knowledge graph from KB markdown files
# Reads .claude/knowledge/shared/*.md, extracts nodes by ### headings,
# writes .claude/knowledge/graph/graph.jsonl (one compact JSON object per line)
# Exit 0 = success, Exit 1 = fatal error
# Idempotent: same input → byte-identical output (timestamps derived from KB file mtimes)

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

KB_DIR=".claude/knowledge/shared"
GRAPH_DIR=".claude/knowledge/graph"
GRAPH_FILE="${GRAPH_DIR}/graph.jsonl"
REBUILD=0

# Stopwords filtered at keyword extraction
STOPWORDS="a an the is are was were be been being have has had do does did will would could should may might shall can not no nor and or but if in on at to for of with by from as into through during after before above below between out off over under again further then once here there when where why how all any both each few more most other some such only own same so than too very just because about which while use used using also"

# node type → weight


# filename → node type


# node type → ID prefix


# ============================================================================
# Argument Parsing
# ============================================================================

for arg in "$@"; do
    case "$arg" in
        --rebuild) REBUILD=1 ;;
        --help|-h)
            echo "Usage: kg-ingest.sh [--rebuild]"
            echo "  --rebuild  Atomically replace the graph from current KB sources"
            exit 0
            ;;
    esac
done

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

extract_keywords() {
    local text="$1"
    local stop_pattern
    stop_pattern=$(echo "$STOPWORDS" | tr ' ' '|')
    echo "$text" \
        | tr '[:upper:]' '[:lower:]' \
        | tr -cs 'a-z0-9' '\n' \
        | awk -v stop="$stop_pattern" '
            length($0) >= 3 && !($0 ~ "^(" stop ")$")
        ' \
        | sort -u
}

keywords_to_json_array() {
    local text="$1"
    local keywords
    keywords=$(extract_keywords "$text")
    if [[ -z "$keywords" ]]; then
        echo "[]"
        return
    fi
    echo "$keywords" | jq -Rs 'split("\n") | map(select(length > 0))'
}

# Extract sections from a KB markdown file (python3 for reliable multiline handling)
# Outputs JSON lines: {"_parent":"...","_heading":"...","_body":"..."}
extract_file_sections() {
    local filepath="$1"
    python3 - "$filepath" <<'PYEOF'
import sys, json

filepath = sys.argv[1]
with open(filepath, 'r', encoding='utf-8') as f:
    content = f.read()

lines = content.splitlines()
in_fence = False
current_parent = ""
current_heading = None
current_body_lines = []
sections = []

for line in lines:
    stripped = line.strip()
    # Track fenced code blocks
    if stripped.startswith('```') or stripped.startswith('~~~'):
        in_fence = not in_fence
        if current_heading is not None:
            current_body_lines.append(line)
        continue

    if not in_fence and line.startswith('## ') and not line.startswith('### '):
        # Section container — flush current node
        if current_heading is not None:
            body = '\n'.join(current_body_lines).strip()
            if body:
                sections.append((current_parent, current_heading, body))
        current_parent = line[3:].strip()
        current_heading = None
        current_body_lines = []
        continue

    if not in_fence and line.startswith('### '):
        # Node heading — flush previous node
        if current_heading is not None:
            body = '\n'.join(current_body_lines).strip()
            if body:
                sections.append((current_parent, current_heading, body))
        current_heading = line[4:].strip()
        current_body_lines = []
        continue

    if current_heading is not None:
        current_body_lines.append(line)

# Flush last node
if current_heading is not None:
    body = '\n'.join(current_body_lines).strip()
    if body:
        sections.append((current_parent, current_heading, body))

# Fallback: if no ### found, split on ## headings
if not sections:
    in_fence = False
    current_heading = None
    current_body_lines = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith('```') or stripped.startswith('~~~'):
            in_fence = not in_fence
            if current_heading is not None:
                current_body_lines.append(line)
            continue
        if not in_fence and line.startswith('## '):
            if current_heading is not None:
                body = '\n'.join(current_body_lines).strip()
                if body:
                    sections.append((current_heading, current_heading, body))
            current_heading = line[3:].strip()
            current_body_lines = []
            continue
        if current_heading is not None:
            current_body_lines.append(line)
    if current_heading is not None:
        body = '\n'.join(current_body_lines).strip()
        if body:
            sections.append((current_heading, current_heading, body))

for parent, heading, body in sections:
    print(json.dumps({'_parent': parent, '_heading': heading, '_body': body}))
PYEOF
}

# Get file mtime as epoch seconds (macOS + Linux compatible)
get_mtime_epoch() {
    local filepath="$1" m
    # GNU/Linux stat first (the cloud sandbox + CI are Linux), then BSD/macOS.
    # CRITICAL: on Linux `stat -f "%m"` means --file-system and prints non-numeric
    # output yet exits 0, so it must NOT be tried first — otherwise the `||` fallback
    # never fires and the caller's arithmetic `[[ "$x" -gt … ]]` aborts under set -u
    # ("File: unbound variable"). Validate numeric and default to 0.
    m=$(stat -c "%Y" "$filepath" 2>/dev/null) \
        || m=$(stat -f "%m" "$filepath" 2>/dev/null) \
        || m="0"
    case "$m" in ''|*[!0-9]*) m="0" ;; esac
    printf '%s\n' "$m"
}

# Convert epoch seconds to ISO 8601 UTC (macOS + Linux)
epoch_to_iso() {
    local epoch="$1"
    date -u -r "$epoch" +"%Y-%m-%dT%H:%M:%SZ" 2>/dev/null \
        || date -u -d "@${epoch}" +"%Y-%m-%dT%H:%M:%SZ" 2>/dev/null \
        || date -u +"%Y-%m-%dT%H:%M:%SZ"
}

# ============================================================================
# Main
# ============================================================================

if [[ ! -d "$KB_DIR" ]]; then
    echo "Error: KB directory not found: ${KB_DIR}" >&2
    echo "Run from the project root directory (where .claude/ lives)" >&2
    exit 1
fi

shopt -s nullglob
kb_files=("${KB_DIR}"/*.md)
shopt -u nullglob

if [[ ${#kb_files[@]} -eq 0 ]]; then
    echo "No KB files found in ${KB_DIR}" >&2
    # A removed final source must not remain retrievable from a stale derived graph.
    # Leave a never-initialized project alone; replace an existing graph atomically.
    if [[ -f "$GRAPH_FILE" ]]; then
        empty_graph=$(mktemp "${GRAPH_DIR}/.empty.XXXXXX")
        trap 'rm -f "$empty_graph"' EXIT
        printf '%s\n' '{"_schema":1,"_ingested":"1970-01-01T00:00:00Z","_source_count":0,"_node_count":0}' > "$empty_graph"
        mv "$empty_graph" "$GRAPH_FILE"
    fi
    exit 0
fi

mkdir -p "$GRAPH_DIR"

# Keep the old graph until the atomic replacement succeeds.

TMP_NODES="${GRAPH_DIR}/.nodes.tmp.$$"
TMP_GRAPH="${GRAPH_DIR}/.graph.tmp.$$"
trap 'rm -f "${TMP_NODES}" "${TMP_GRAPH}"' EXIT

# Derive ingest timestamp from most-recently modified KB file (deterministic)
# Same input (unchanged KB files) → same timestamp → byte-identical output
max_mtime=0
for kb_file in "${kb_files[@]}"; do
    file_epoch=$(get_mtime_epoch "$kb_file")
    if [[ "$file_epoch" -gt "$max_mtime" ]]; then
        max_mtime="$file_epoch"
    fi
done
NOW=$(epoch_to_iso "$max_mtime")

# Per-type sequential counters for node IDs
type_counters=(0 0 0 0 0 0)

source_count=0
total_nodes=0

for kb_file in "${kb_files[@]}"; do
    filename=$(basename "$kb_file")
    node_type="$(file_type "$filename")"
    base_weight="$(type_weight "$node_type")"
    id_prefix="$(type_prefix "$node_type")"

    counter_index=$(type_index "$node_type")
    source_count=$(( source_count + 1 ))

    while IFS= read -r section_json; do
        [[ -z "$section_json" ]] && continue

        parent=$(echo "$section_json" | jq -r '._parent')
        heading=$(echo "$section_json" | jq -r '._heading')
        body=$(echo "$section_json" | jq -r '._body')

        [[ -z "$heading" || -z "$body" ]] && continue

        # Increment per-type counter for sequential IDs
        type_counters[$counter_index]=$(( type_counters[$counter_index] + 1 ))
        local_count="${type_counters[$counter_index]}"
        node_id="${id_prefix}-$(printf '%03d' "$local_count")"

        # SHA-256 of type+heading+body for dedup
        hash=$(get_sha256 "${node_type}${heading}${body}")

        # Keywords from heading + body
        keywords_json=$(keywords_to_json_array "${heading} ${body}")

        # Write compact JSON node line
        jq -cn \
            --arg id "$node_id" \
            --arg type "$node_type" \
            --arg source "$filename" \
            --arg parent_section "$parent" \
            --arg heading "$heading" \
            --arg body "$body" \
            --argjson keywords "$keywords_json" \
            --argjson weight "$base_weight" \
            --arg hash "$hash" \
            --arg last_seen "$NOW" \
            '{id:$id,type:$type,source:$source,parent_section:$parent_section,heading:$heading,body:$body,keywords:$keywords,weight:$weight,hash:$hash,last_seen:$last_seen}' \
            >> "$TMP_NODES"

        total_nodes=$(( total_nodes + 1 ))

    done < <(extract_file_sections "$kb_file")
done

# Write header line
jq -cn \
    --argjson schema 1 \
    --arg ingested "$NOW" \
    --argjson source_count "$source_count" \
    --argjson node_count "$total_nodes" \
    '{"_schema":$schema,"_ingested":$ingested,"_source_count":$source_count,"_node_count":$node_count}' \
    > "$TMP_GRAPH"

if [[ -f "$TMP_NODES" && -s "$TMP_NODES" ]]; then
    cat "$TMP_NODES" >> "$TMP_GRAPH"
fi

# Atomic move
mv "$TMP_GRAPH" "$GRAPH_FILE"

echo "Knowledge graph built: ${total_nodes} nodes from ${source_count} files → ${GRAPH_FILE}"
