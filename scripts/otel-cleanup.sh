#!/usr/bin/env bash
# otel-cleanup.sh — prune stale OTEL session dirs
#
# The hook normally removes /tmp/claude-agents-otel/<session>/ after a successful
# SessionEnd batch flush. If the flush failed (collector down, network partition)
# the session dir is kept with spans.jsonl renamed to spans.jsonl.retry so a
# backfill job can replay it.
#
# This script:
#   1. Retries spans.jsonl.retry files if --retry flag is given
#   2. Deletes session dirs older than $RETAIN_DAYS (default 7)
#
# Usage:
#   scripts/otel-cleanup.sh                 # prune dirs > 7 days old
#   scripts/otel-cleanup.sh --retry         # attempt to re-flush all .retry files
#   scripts/otel-cleanup.sh --retain 3      # prune dirs > 3 days old
#   scripts/otel-cleanup.sh --dry-run
#
# Exit codes:
#   0 — success
#   1 — usage error
#   2 — OTEL_DIR missing

set -euo pipefail

OTEL_DIR="${OTEL_DIR:-/tmp/claude-agents-otel}"
ENDPOINT="${OTEL_EXPORTER_OTLP_ENDPOINT:-http://localhost:4319}"
RETAIN_DAYS=7
RETRY=0
DRY_RUN=0

# --- Colors ---
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[0;33m'
CYAN='\033[0;36m'; BOLD='\033[1m'; NC='\033[0m'

while [ $# -gt 0 ]; do
    case "$1" in
        --retry)        RETRY=1; shift ;;
        --retain)       RETAIN_DAYS="$2"; shift 2 ;;
        --retain=*)     RETAIN_DAYS="${1#*=}"; shift ;;
        --endpoint)     ENDPOINT="$2"; shift 2 ;;
        --endpoint=*)   ENDPOINT="${1#*=}"; shift ;;
        --dry-run)      DRY_RUN=1; shift ;;
        -h|--help)
            sed -n '2,23p' "$0" | sed 's/^# \{0,1\}//'
            exit 0
            ;;
        *)
            echo "unknown arg: $1" >&2
            exit 1
            ;;
    esac
done

if [ ! -d "$OTEL_DIR" ]; then
    echo "OTEL_DIR does not exist: $OTEL_DIR (nothing to clean)"
    exit 0
fi

printf "${BOLD}OTEL cleanup${NC}\n"
printf "  dir:         %s\n" "$OTEL_DIR"
printf "  retain:      %s days\n" "$RETAIN_DAYS"
printf "  retry:       %s\n" "$([ $RETRY -eq 1 ] && echo yes || echo no)"
printf "  dry-run:     %s\n" "$([ $DRY_RUN -eq 1 ] && echo yes || echo no)"
printf "  endpoint:    %s\n" "$ENDPOINT"
printf "\n"

# --- Step 1: Retry failed flushes ---
if [ $RETRY -eq 1 ]; then
    printf "${BOLD}==> Retry .retry files${NC}\n"
    retry_count=0
    retry_ok=0
    retry_fail=0
    while IFS= read -r -d '' retry_file; do
        retry_count=$((retry_count + 1))
        session_dir="$(dirname "$retry_file")"
        printf "  ${CYAN}→${NC} %s\n" "$(basename "$session_dir")"

        if [ $DRY_RUN -eq 1 ]; then
            printf "    (dry-run: would re-flush)\n"
            continue
        fi

        # Use the same flush logic the hook uses on SessionEnd
        if python3 - "$retry_file" "$ENDPOINT" <<'PYEOF' 2>/dev/null
import json, sys, urllib.request
spans_file, ep = sys.argv[1], sys.argv[2]
try:
    with open(spans_file) as f:
        lines = [l.strip() for l in f if l.strip()]
except Exception:
    sys.exit(2)
if not lines:
    sys.exit(0)
otlp = []
for l in lines:
    try: r = json.loads(l)
    except: continue
    attrs = r.get('attrs',{}) or {}
    oa = []
    for k,v in attrs.items():
        if k == 'workflow.round':
            try: oa.append({"key":k,"value":{"intValue":int(v)}}); continue
            except: pass
        oa.append({"key":k,"value":{"stringValue":str(v)}})
    otlp.append({
        "traceId": r.get('trace_id',''), "spanId": r.get('span_id',''),
        "name": r.get('name',''), "kind": 1,
        "startTimeUnixNano": str(r.get('start_ns',0)),
        "endTimeUnixNano":   str(r.get('end_ns', r.get('start_ns',0))),
        "attributes": oa, "status": {"code": 1},
    })
if not otlp:
    sys.exit(0)
any_failed = False
for i in range(0, len(otlp), 200):
    batch = otlp[i:i+200]
    payload = {"resourceSpans":[{
        "resource":{"attributes":[
            {"key":"service.name","value":{"stringValue":"claude-agents"}},
            {"key":"batch.source","value":{"stringValue":"retry-flush"}},
        ]},
        "scopeSpans":[{"scope":{"name":"claude-agents.hooks"},"spans":batch}]
    }]}
    try:
        req = urllib.request.Request(ep + "/v1/traces",
            data=json.dumps(payload).encode(),
            headers={"Content-Type":"application/json"}, method="POST")
        resp = urllib.request.urlopen(req, timeout=10)
        if resp.status < 200 or resp.status >= 300: any_failed = True
    except Exception:
        any_failed = True
sys.exit(1 if any_failed else 0)
PYEOF
        then
            printf "    ${GREEN}✓${NC} flushed, deleting session dir\n"
            rm -rf "$session_dir" 2>/dev/null || true
            retry_ok=$((retry_ok + 1))
        else
            printf "    ${YELLOW}!${NC} still failing — leaving on disk\n"
            retry_fail=$((retry_fail + 1))
        fi
    done < <(find "$OTEL_DIR" -type f -name 'spans.jsonl.retry' -print0 2>/dev/null)

    if [ $retry_count -eq 0 ]; then
        printf "  ${GREEN}✓${NC} no .retry files found\n"
    else
        printf "  ${BOLD}retried: %d total, %d succeeded, %d still failing${NC}\n" "$retry_count" "$retry_ok" "$retry_fail"
    fi
    printf "\n"
fi

# --- Step 2: Prune old session dirs ---
printf "${BOLD}==> Prune dirs older than %s days${NC}\n" "$RETAIN_DAYS"
pruned=0
while IFS= read -r -d '' d; do
    printf "  ${YELLOW}pruning${NC} %s\n" "$(basename "$d")"
    if [ $DRY_RUN -eq 0 ]; then
        rm -rf "$d" 2>/dev/null || true
    fi
    pruned=$((pruned + 1))
done < <(find "$OTEL_DIR" -mindepth 1 -maxdepth 1 -type d -mtime "+$RETAIN_DAYS" -print0 2>/dev/null)

if [ $pruned -eq 0 ]; then
    printf "  ${GREEN}✓${NC} nothing to prune\n"
else
    printf "  ${BOLD}pruned %d session dir(s)${NC}\n" "$pruned"
fi

# --- Summary ---
remaining=$(find "$OTEL_DIR" -mindepth 1 -maxdepth 1 -type d 2>/dev/null | wc -l | tr -d ' ')
printf "\n${BOLD}%s session dir(s) remain in %s${NC}\n" "$remaining" "$OTEL_DIR"
