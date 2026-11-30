#!/usr/bin/env bash
# kg-query.sh — Query the knowledge graph by keyword overlap scoring
# Usage: kg-query.sh "<context string>" [--top N] [--threshold F] [--type TYPE] [--debug]
# Exit 0 = success (fresh or empty results)
# Exit 1 = fatal error
# Exit 3 = results returned but graph is stale (any KB file newer than graph.jsonl)

set -euo pipefail

KB_DIR=".claude/knowledge/shared"
GRAPH_DIR=".claude/knowledge/graph"
GRAPH_FILE="${GRAPH_DIR}/graph.jsonl"

DEFAULT_TOP=10
DEFAULT_THRESHOLD="0.25"
CHARS_PER_TOKEN=4
MAX_TOKENS=2000

STOPWORDS="a an the is are was were be been being have has had do does did will would could should may might shall can not no nor and or but if in on at to for of with by from as into through during after before above below between out off over under again further then once here there when where why how all any both each few more most other some such only own same so than too very just because about which while use used using also"

QUERY=""
TOP_N="$DEFAULT_TOP"
THRESHOLD="$DEFAULT_THRESHOLD"
FILTER_TYPE=""
DEBUG=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        --top)    TOP_N="$2";       shift 2 ;;
        --threshold) THRESHOLD="$2"; shift 2 ;;
        --type)   FILTER_TYPE="$2"; shift 2 ;;
        --debug)  DEBUG=1;          shift   ;;
        --help|-h)
            echo "Usage: kg-query.sh \"<context string>\" [--top N] [--threshold F] [--type TYPE] [--debug]"
            echo "Exit codes: 0=fresh, 1=error, 3=stale"
            exit 0
            ;;
        -*) echo "Unknown option: $1" >&2; exit 1 ;;
        *)  QUERY="$1"; shift ;;
    esac
done

if ! command -v jq &>/dev/null; then
    echo "Error: jq is required" >&2; exit 1
fi
if ! command -v python3 &>/dev/null; then
    echo "Error: python3 is required" >&2; exit 1
fi

# ── Backend dispatch: files (default) | arth-memory semantic retrieval ───────
# Tier resolution delegates to skills/_lib/arth-memory.sh — the SAME source of
# truth memory-setup, /arth-setup, and /calibrate use (env ARTH_MEMORY
# override > ~/.arthai/config.json; "off" when never configured). When the
# tier is not off, retrieval upgrades to arth-memory's semantic
# compile_context via the arth-memory-query CLI, serving the same contract
# (markdown blocks on stdout, exit 0). ANY failure — lib or CLI missing,
# tier off, store down, empty result — falls through to the lexical path
# below, so callers and existing installs see no behavior change.
# CLAUDE_PLUGIN_ROOT is set only for hook processes, never in the Bash tool, so
# also look next to this script (<root>/skills/knowledge-graph → <root>/skills/_lib).
_MEM_LIB="${ARTH_MEMORY_LIB:-${CLAUDE_PLUGIN_ROOT:-.claude}/skills/_lib/arth-memory.sh}"
if [ -z "${ARTH_MEMORY_LIB:-}" ] && [ ! -f "$_MEM_LIB" ]; then
    _MEM_LIB="$(cd "$(dirname "${BASH_SOURCE[0]}")/../_lib" 2>/dev/null && pwd)/arth-memory.sh"
fi
if [[ -n "$QUERY" && -f "$_MEM_LIB" ]]; then
    _mem_mode=$(bash "$_MEM_LIB" mode 2>/dev/null || echo off)
    _mem_bin="${ARTH_MEMORY_QUERY_BIN:-arth-memory-query}"
    if [[ "$_mem_mode" != "off" ]] && command -v "$_mem_bin" &>/dev/null; then
        _mem_scope="${ARTH_MEMORY_SCOPE_KEY:-$(bash "$_MEM_LIB" scope-key 2>/dev/null || echo "")}"
        _mem_group=$(bash "$_MEM_LIB" group-id 2>/dev/null || echo "")
        _mem_json=""
        # FALKORDB_HOST defaults to the compose-internal hostname "falkordb";
        # from the host side localhost is the only sensible default.
        # FALKORDB_PORT (local tier): exported value, else the port saved by
        # memory-setup, else the store container's published port; see
        # `arth-memory.sh store-port --resolve`. Another Redis may own the
        # default port, so never hardcode one here. Unresolved → left unset.
        _mem_port="$(bash "$_MEM_LIB" store-port --resolve 2>/dev/null || true)"
        if _mem_json=$(env ARTH_GROUP_ID="${ARTH_GROUP_ID:-${_mem_group}}" \
                FALKORDB_HOST="${FALKORDB_HOST:-localhost}" \
                ${_mem_port:+FALKORDB_PORT="$_mem_port"} "$_mem_bin" "$QUERY" \
                ${_mem_scope:+--scope-key "$_mem_scope"} \
                --budget "$MAX_TOKENS" 2>/dev/null) \
            && [[ -n "$_mem_json" ]] \
            && [[ "$(printf '%s' "$_mem_json" | jq -r '.no_memory // false')" != "true" ]] \
            && [[ "$(printf '%s' "$_mem_json" | jq -r '.items | length' 2>/dev/null || echo 0)" -gt 0 ]]; then
            if [[ "$DEBUG" -eq 1 ]]; then
                echo "kg-query: backend=memory (tier=${_mem_mode}), $(printf '%s' "$_mem_json" | jq -r '.items | length') items" >&2
            fi
            printf '%s' "$_mem_json" | jq -r '.items[] | "## \(.type // "memory")\(if (.file // "") != "" then " — \(.file)" else "" end)\n\(.statement)\n"'
            exit 0
        fi
        if [[ "$DEBUG" -eq 1 ]]; then
            echo "kg-query: memory tier=${_mem_mode} but unavailable or empty — falling back to files" >&2
        fi
    elif [[ "$DEBUG" -eq 1 && "$_mem_mode" != "off" ]]; then
        echo "kg-query: memory tier=${_mem_mode} but ${_mem_bin} not on PATH — falling back to files" >&2
    fi
fi

if [[ ! -f "$GRAPH_FILE" ]]; then
    echo "Warning: graph.jsonl not found. Run kg-ingest.sh to build the knowledge graph." >&2
    exit 0
fi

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

# Staleness check (M5c)
STALE=0
if [[ -d "$KB_DIR" ]]; then
    graph_mtime=$(get_mtime_epoch "$GRAPH_FILE")
    shopt -s nullglob
    kb_files=("${KB_DIR}"/*.md)
    shopt -u nullglob
    for kb_file in ${kb_files[@]+"${kb_files[@]}"}; do
        kb_mtime=$(get_mtime_epoch "$kb_file")
        if [[ "$kb_mtime" -gt "$graph_mtime" ]]; then
            STALE=1
            break
        fi
    done
fi
if [[ "$STALE" -eq 1 ]]; then
    echo "Warning: Knowledge graph may be stale. Run kg-ingest.sh to refresh." >&2
fi

if [[ -z "$QUERY" ]]; then
    exit 0
fi

python3 - "$GRAPH_FILE" "$QUERY" "$TOP_N" "$THRESHOLD" "$FILTER_TYPE" "$DEBUG" "$MAX_TOKENS" "$CHARS_PER_TOKEN" "$STOPWORDS" <<'PYEOF'
import sys, json, re

graph_file      = sys.argv[1]
query           = sys.argv[2]
top_n           = int(sys.argv[3])
threshold       = float(sys.argv[4])
filter_type     = sys.argv[5]
debug           = sys.argv[6] == "1"
max_tokens      = int(sys.argv[7])
chars_per_token = int(sys.argv[8])
stopwords       = set(sys.argv[9].split())

def tokenize(text):
    words = re.split(r'[^a-z0-9]+', text.lower())
    return set(w for w in words if len(w) >= 3 and w not in stopwords)

query_tokens = tokenize(query)
if not query_tokens:
    sys.exit(0)

if debug:
    print(f"Query tokens ({len(query_tokens)}): {sorted(query_tokens)}", file=sys.stderr)

nodes = []
try:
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
                continue
            nodes.append(obj)
except (OSError, IOError) as e:
    print(f"Warning: Could not read graph.jsonl: {e}", file=sys.stderr)
    sys.exit(0)

if not nodes:
    sys.exit(0)

if filter_type:
    nodes = [n for n in nodes if n.get('type') == filter_type]

scored = []
for node in nodes:
    node_keywords = set(node.get('keywords', []))
    if not node_keywords:
        node_keywords = tokenize(node.get('heading', '') + ' ' + node.get('body', ''))
    matched = query_tokens & node_keywords
    score = (len(matched) / len(query_tokens)) * float(node.get('weight', 1.0)) if matched else 0.0
    if debug:
        print(f"  {node['id']} [{node['type']}] '{node['heading']}': score={score:.3f} matched={sorted(matched)}", file=sys.stderr)
    if score >= threshold:
        scored.append((score, node))

scored.sort(key=lambda x: x[0], reverse=True)
if not scored:
    sys.exit(0)

def estimate_tokens(n_nodes):
    total_chars = sum(len(scored[i][1].get('heading','')) + len(scored[i][1].get('body','')) for i in range(n_nodes))
    return max(1, total_chars // chars_per_token)

n = min(top_n, len(scored))
while n > 1 and estimate_tokens(n) > max_tokens:
    n -= 1

if debug:
    print(f"Returning {n}/{len(scored)} nodes, ~{estimate_tokens(n)} tokens", file=sys.stderr)

parts = []
for i in range(n):
    _, node = scored[i]
    parts.append(f"## {node.get('heading','')}\n{node.get('body','')}")
print('\n\n'.join(parts))
PYEOF

QUERY_EXIT=$?
if [[ "$STALE" -eq 1 ]]; then
    exit 3
fi
exit "${QUERY_EXIT:-0}"
