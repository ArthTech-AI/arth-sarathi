#!/usr/bin/env bash
# kg-token-savings.sh — Quantify the context-token savings of kg-query vs raw KB reads.
#
# Roadmap Horizon 3.8 ("measure token savings pre/post and publish the numbers").
#
# The "pre" path: a kg-unaware skill reads the project knowledge base wholesale —
# every .claude/knowledge/shared/*.md file, in full, on every run.
# The "post" path: kg-query returns a ranked, threshold-filtered slice capped at a
# fixed token budget (~2,000 tokens).
#
# This script measures both for the CURRENT project and prints the delta. With a
# real graph present it measures kg-query's ACTUAL output; otherwise it uses the
# documented cap. Token estimate: ~4 chars/token (standard rough heuristic).
#
# Usage:
#   skills/knowledge-graph/kg-token-savings.sh [project-dir] [--query "<context>"] [--json]
#
# Exit 0 always (measurement tool, never blocks).

set -uo pipefail

PROJECT_DIR="."
QUERY="conventions patterns domain rules"
JSON=0
while [ $# -gt 0 ]; do
    case "$1" in
        --query) QUERY="$2"; shift 2 ;;
        --json)  JSON=1; shift ;;
        -h|--help) grep '^#' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        -*) echo "Unknown flag: $1" >&2; exit 0 ;;
        *)  PROJECT_DIR="$1"; shift ;;
    esac
done

KB_DIR="$PROJECT_DIR/.claude/knowledge/shared"
KG_QUERY="$PROJECT_DIR/.claude/skills/knowledge-graph/kg-query.sh"
[ -f "$KG_QUERY" ] || KG_QUERY="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/kg-query.sh"
GRAPH="$PROJECT_DIR/.claude/knowledge/graph.jsonl"
KG_CAP_TOKENS=2000   # documented kg-query output cap (README "Token budget")

# bytes → estimated tokens (~4 chars/token)
_tokens() { echo $(( ${1:-0} / 4 )); }

# ---------------------------------------------------------------------------
# PRE: raw KB read footprint — sum of every shared/*.md a skill would read
# ---------------------------------------------------------------------------
raw_bytes=0
file_count=0
if [ -d "$KB_DIR" ]; then
    for f in "$KB_DIR"/*.md; do
        [ -f "$f" ] || continue
        sz=$(wc -c < "$f" 2>/dev/null | tr -d ' ')
        raw_bytes=$(( raw_bytes + sz ))
        file_count=$(( file_count + 1 ))
    done
fi
raw_tokens=$(_tokens "$raw_bytes")

# ---------------------------------------------------------------------------
# POST: kg-query footprint — actual output if a graph exists, else the cap
# ---------------------------------------------------------------------------
kg_measured="estimate"
kg_tokens="$KG_CAP_TOKENS"
if [ -f "$GRAPH" ] && [ -f "$KG_QUERY" ]; then
    out=$(bash "$KG_QUERY" "$QUERY" --top 10 --threshold 0.3 2>/dev/null || true)
    if [ -n "$out" ]; then
        out_bytes=$(printf '%s' "$out" | wc -c | tr -d ' ')
        kg_tokens=$(_tokens "$out_bytes")
        kg_measured="actual"
    fi
fi

# ---------------------------------------------------------------------------
# Delta
# ---------------------------------------------------------------------------
if [ "$raw_tokens" -gt "$kg_tokens" ]; then
    saved=$(( raw_tokens - kg_tokens ))
    pct=$(( saved * 100 / (raw_tokens > 0 ? raw_tokens : 1) ))
else
    saved=0
    pct=0
fi

if [ "$JSON" = 1 ]; then
    printf '{"kb_files":%d,"raw_tokens":%d,"kg_tokens":%d,"kg_source":"%s","saved_tokens":%d,"saved_pct":%d}\n' \
        "$file_count" "$raw_tokens" "$kg_tokens" "$kg_measured" "$saved" "$pct"
    exit 0
fi

echo "Knowledge-graph token savings — $PROJECT_DIR"
echo "─────────────────────────────────────────────"
if [ "$file_count" -eq 0 ]; then
    echo "No knowledge base found ($KB_DIR). Run /calibrate to build one."
    exit 0
fi
printf "  Raw KB read (pre):   %6d tokens  (%d files, %d bytes — read in full every run)\n" \
    "$raw_tokens" "$file_count" "$raw_bytes"
printf "  kg-query (post):     %6d tokens  (%s — ranked, threshold-filtered, capped)\n" \
    "$kg_tokens" "$kg_measured"
printf "  ── Saved per query:  %6d tokens  (%d%%)\n" "$saved" "$pct"
echo ""
echo "  10 kg-wired skills (planning, implement, fix, qa, pr, review-pr, perf,"
echo "  ci-fix, implementation-plan, goal) pull context this way instead of"
echo "  reading the whole KB — the saving compounds across every invocation."
