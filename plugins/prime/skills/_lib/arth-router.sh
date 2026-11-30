#!/usr/bin/env bash
# arth-router.sh — shared helpers for the Arth Router per-spawn integration.
#
# Lets skills (/goal, /implement) consult the Arth Router at agent-spawn time
# and report per-lane outcomes, without any skill body carrying curl/json
# plumbing. Mirrors the triage-router.sh fast-path posture exactly (merged
# #476): gate on ARTH_ROUTER_URL, 2s hard timeout, SILENT on ANY failure —
# with the env unset every subcommand prints nothing and exits 0, so skill
# behavior is byte-identical to today (F8 fail-open).
#
# Wire contract (arth-router REST):
#   POST $ARTH_ROUTER_URL/route   → {"decision":{"llm","effort"?,...},
#                                    "policy":{"decision_id":"rd_..."},...}
#                                    OR {"denied":true,...}
#   POST $ARTH_ROUTER_URL/outcome → 200 (learning-loop actuals)
# Local posture needs NO auth header; 'Authorization: Bearer $ARTH_ROUTER_TOKEN'
# is sent ONLY when that env is set (F6: ARTH_ROUTER_* namespace only).
#
# Harness-scoped rule: options.harnesses is always ["claude-code"], and a
# decision whose llm can't be mapped to a spawnable tier alias (opus/sonnet/
# haiku) is treated as router-absent (print nothing) — the caller's static
# model table then stands.
#
# route output (ONE line, or nothing):
#   model=<opus|sonnet|haiku> effort=<effort-or-empty> decision_id=<rd_...> llm=<catalog-id>
#
# Optional per-call env (set ONLY by a caller for one invocation — the spawn_lane
# gate in decisions-state.py; unset ⇒ request bodies are byte-identical to today):
#   ARTH_ROUTER_HINT_CONTEXT   JSON object merged into task.context (the Arth Decisions hint
#                              contract: risk, complexity, blast_radius, … hint_source)
#   ARTH_ROUTER_LLMS           JSON list of catalog ids → options.llms
#   ARTH_ROUTER_IDEMPOTENCY_KEY  outcome: idempotency_key (≤128 chars)
#   ARTH_ROUTER_REWORK_CYCLES    outcome: rework_cycles (non-negative integer)
#
# Usage: arth-router.sh route <type_hint> <description> [repo_slug] [session_id]
#        arth-router.sh outcome <decision_id> <true|false> [overridden true|false]
#                                [gates_passed true|false] [review_status] [evaluation_id] [task_fingerprint]
#        arth-router.sh hint-outcome <decision_id> <idempotency_key> <label_route>
#                                [hinted_route] [hinted_task_type] [evaluation_id]   (R3)

set -u

# Load the shared platform token (single source of truth) if present, so this
# lib has ARTH_PLATFORM_TOKEN even when invoked outside the triage hook (which
# already sources ~/.arthai/.env). Guarded: silent no-op when the file is absent.
set -a; [ -f "$HOME/.arthai/.env" ] && . "$HOME/.arthai/.env" 2>/dev/null; set +a

# Unify the auth token: the router-specific var wins, else the shared platform
# token. Resolve ONCE here so all existing `$ARTH_ROUTER_TOKEN` checks below work
# unchanged and the "auth header only when a token is set" behavior is preserved.
ARTH_ROUTER_TOKEN="${ARTH_ROUTER_TOKEN:-${ARTH_PLATFORM_TOKEN:-}}"

_have_cli() { command -v "$1" >/dev/null 2>&1; }

# POST <path> <json-body> — prints the response body; empty on ANY failure
# (curl -sf: non-200 → no output). Auth header only when ARTH_ROUTER_TOKEN set.
_post() {
  local url="${ARTH_ROUTER_URL%/}$1" body="$2"
  if [ -n "${ARTH_ROUTER_TOKEN:-}" ]; then
    curl -sf --max-time 2 -X POST "$url" -H 'content-type: application/json' \
      -H "Authorization: Bearer $ARTH_ROUTER_TOKEN" -d "$body" 2>/dev/null || true
  else
    curl -sf --max-time 2 -X POST "$url" -H 'content-type: application/json' \
      -d "$body" 2>/dev/null || true
  fi
}

# catalog — the router's ACTIVE models, one per line:  <id><TAB><alias,alias,…>
# Empty on ANY failure (env unset, no curl/python3, non-200, malformed). Callers must read
# empty as "catalog unknown" and fall back — never as "no models exist".
#
# Why callers need it: options.llms is an allowlist the router resolves against ITS OWN catalog,
# by exact id or declared alias, and an entry resolving to nothing is dropped silently — a list
# whose entries all fail yields zero candidates and DENIES. The toolkit's model-policy.yml pins
# its own ids, which drift from the router's catalog independently (today 2 of 3 Claude pins are
# absent), so a caller must ask the catalog what to name rather than assume. See arth-router
# docs/integration.md "options.llms — send tier aliases, not your own pinned ids".
cmd_catalog() {
  local resp
  [ -n "${ARTH_ROUTER_URL:-}" ] || return 0
  _have_cli curl || return 0
  _have_cli python3 || return 0
  if [ -n "${ARTH_ROUTER_TOKEN:-}" ]; then
    resp="$(curl -sf --max-time 2 "${ARTH_ROUTER_URL%/}/catalog/models" \
      -H "Authorization: Bearer $ARTH_ROUTER_TOKEN" 2>/dev/null || true)"
  else
    resp="$(curl -sf --max-time 2 "${ARTH_ROUTER_URL%/}/catalog/models" 2>/dev/null || true)"
  fi
  [ -n "$resp" ] || return 0
  printf '%s' "$resp" | python3 -c '
import json, sys
try:
    r = json.load(sys.stdin)
except Exception:
    sys.exit(0)
# Accept a bare list or an object wrapping it (shape not pinned by the router docs yet).
if isinstance(r, dict):
    for key in ("models", "data", "items"):
        if isinstance(r.get(key), list):
            r = r[key]
            break
if not isinstance(r, list):
    sys.exit(0)
for m in r:
    if not isinstance(m, dict):
        continue
    mid = str(m.get("id") or "")
    if not mid or str(m.get("status") or "active") != "active":
        continue
    aliases = m.get("aliases")
    if not isinstance(aliases, list):
        aliases = []
    print("%s\t%s" % (mid, ",".join(a for a in aliases if isinstance(a, str) and a)))
' 2>/dev/null || true
  return 0
}

# route <type_hint> <description> [repo_slug] [session_id]
# Prints one `model=... effort=... decision_id=... llm=...` line, or NOTHING
# (router unset/unreachable/denied/malformed/unmappable — all fail-open).
cmd_route() {
  local type_hint="${1:-general}" desc="${2:-}" repo="${3:-}" session="${4:-}" body resp
  [ -n "${ARTH_ROUTER_URL:-}" ] || return 0
  _have_cli curl || return 0
  _have_cli python3 || return 0
  [ -n "$repo" ] || repo="$(basename "$PWD")"
  body="$(AR_HINT="$type_hint" AR_DESC="$desc" AR_REPO="$repo" AR_SESSION="$session" \
          AR_ORG="${ARTH_ORG:-default}" python3 -c '
import json, os
b = {
    "task": {"description": os.environ.get("AR_DESC", ""),
             "type_hint": os.environ.get("AR_HINT", "general"),
             "context": {"repo": os.environ.get("AR_REPO", "")}},
    "options": {"harnesses": ["claude-code"]},
    "principal": {"org": os.environ.get("AR_ORG", "default"),
                  "project": os.environ.get("AR_REPO", "")},
}
if os.environ.get("AR_SESSION"):
    b["session_id"] = os.environ["AR_SESSION"]
try:
    hints = json.loads(os.environ.get("ARTH_ROUTER_HINT_CONTEXT") or "null")
    if isinstance(hints, dict):
        b["task"]["context"].update({k: v for k, v in hints.items() if k != "repo"})
    llms = json.loads(os.environ.get("ARTH_ROUTER_LLMS") or "null")
    if isinstance(llms, list) and llms and all(isinstance(m, str) and m for m in llms):
        b["options"]["llms"] = llms
except ValueError:
    pass
print(json.dumps(b))
' 2>/dev/null)" || true
  [ -n "$body" ] || return 0
  resp="$(_post /route "$body")"
  [ -n "$resp" ] || return 0
  printf '%s' "$resp" | python3 -c '
import json, sys
try:
    r = json.load(sys.stdin)
except Exception:
    sys.exit(0)
if not isinstance(r, dict) or r.get("denied"):
    sys.exit(0)
d = r.get("decision") or {}
llm = str(d.get("llm") or "")
alias = next((a for a in ("opus", "sonnet", "haiku") if a in llm), "")
if not alias:
    sys.exit(0)   # unmappable tier = router-absent (harness-scoped rule)
policy = r.get("policy") or {}
print("model=%s effort=%s decision_id=%s llm=%s"
      % (alias, str(d.get("effort") or ""), str(policy.get("decision_id") or ""), llm))
' 2>/dev/null || true
  return 0
}

# outcome <decision_id> <true|false> [overridden true|false, default false]
#         [gates_passed true|false] [review_status] [evaluation_id] [task_fingerprint]
# Reports lane actuals (learning loop). Silent, always exit 0.
# actual_cost_usd / tokens are OMITTED, never zeroed: the router's ledger burns
# pool balance from reported cost (with a tokens-based metered-equivalent
# fallback), so asserting 0.0/{} would under-record seat burn as a known-zero
# actual. Absent fields default safely server-side, and the bias SLO already
# excludes zero-cost rows. Wire real actuals here (from OTEL cost facts) when
# the toolkit can attribute per-lane spend — until then, report only what we know.
cmd_outcome() {
  local did="${1:-}" success="${2:-}" overridden="${3:-false}" gates="${4:-}" review="${5:-}" eval_id="${6:-}" fingerprint="${7:-}" body
  [ -n "${ARTH_ROUTER_URL:-}" ] || return 0
  [ -n "$did" ] || return 0
  _have_cli curl || return 0
  _have_cli python3 || return 0
  case "$success" in true|false) ;; *) return 0 ;; esac
  case "$overridden" in true|false) ;; *) overridden=false ;; esac
  case "$gates" in ""|true|false) ;; *) gates="" ;; esac
  case "$review" in ""|accepted|rework_required|rejected) ;; *) review="" ;; esac
  body="$(AR_DID="$did" AR_OK="$success" AR_OVR="$overridden" AR_GATES="$gates" \
          AR_REVIEW="$review" AR_EVAL_ID="$eval_id" AR_TASK_FP="$fingerprint" python3 -c '
import json, os
body = {"decision_id": os.environ.get("AR_DID", ""),
        "success": os.environ.get("AR_OK") == "true",
        "overridden": os.environ.get("AR_OVR") == "true"}
if os.environ.get("AR_GATES"):
    body["gates_passed"] = os.environ["AR_GATES"] == "true"
if os.environ.get("AR_REVIEW"):
    body["review_status"] = os.environ["AR_REVIEW"]
if os.environ.get("AR_EVAL_ID"):
    body["evaluation_id"] = os.environ["AR_EVAL_ID"]
if os.environ.get("AR_TASK_FP"):
    body["task_fingerprint"] = os.environ["AR_TASK_FP"]
if os.environ.get("ARTH_ROUTER_IDEMPOTENCY_KEY"):
    body["idempotency_key"] = os.environ["ARTH_ROUTER_IDEMPOTENCY_KEY"][:128]
if (os.environ.get("ARTH_ROUTER_REWORK_CYCLES") or "").isdigit():
    body["rework_cycles"] = int(os.environ["ARTH_ROUTER_REWORK_CYCLES"])
print(json.dumps(body))
' 2>/dev/null)" || true
  [ -n "$body" ] || return 0
  _post /outcome "$body" >/dev/null 2>&1 || true
  # R3 — one label set: when this router decision is linked to an Arth Decisions row (the
  # triage hook's route row carries router.decision_id), the same evidence is
  # mirrored onto it through the wrapper. No linked row = no write; silent.
  local decisions_sh; decisions_sh="$(dirname "${BASH_SOURCE[0]}")/decisions.sh"
  if [ -f "$decisions_sh" ]; then
    bash "$decisions_sh" router-outcome "$did" --success "$success" --overridden "$overridden" \
      ${gates:+--gates-passed "$gates"} ${review:+--review-status "$review"} \
      ${eval_id:+--evaluation-id "$eval_id"} >/dev/null 2>&1 || true
  fi
  return 0
}

# hint-outcome <router_decision_id> <idempotency_key> <label_route> [hinted_route]
#              [hinted_task_type] [evaluation_id]
# R3 — Arth Decisions → router: the skill that actually started is the label for the route
# Arth Decisions hinted on this router decision. Sent as hint_labels with NO success claim
# (it says whether the HINT was right, nothing about the model), so it never
# moves a success rate; the idempotency key keeps a retry from recording twice.
# Silent, always exit 0; nothing without ARTH_ROUTER_URL.
cmd_hint_outcome() {
  local did="${1:-}" key="${2:-}" label="${3:-}" hinted="${4:-}" hinted_type="${5:-}" eval_id="${6:-}" body
  [ -n "${ARTH_ROUTER_URL:-}" ] || return 0
  [ -n "$did" ] && [ -n "$key" ] && [ -n "$label" ] || return 0
  _have_cli curl || return 0
  _have_cli python3 || return 0
  body="$(AR_DID="$did" AR_KEY="$key" AR_LABEL="$label" AR_HINTED="$hinted" \
          AR_HINTED_TYPE="$hinted_type" AR_EVAL_ID="$eval_id" python3 -c '
import json, os
e = os.environ
labels = {"route": e.get("AR_LABEL", "")}
if e.get("AR_HINTED"):
    labels["hinted_route"] = e["AR_HINTED"]
    labels["route_matched"] = "true" if e["AR_HINTED"] == e.get("AR_LABEL") else "false"
if e.get("AR_HINTED_TYPE"):
    labels["hinted_task_type"] = e["AR_HINTED_TYPE"]
body = {"decision_id": e.get("AR_DID", ""), "idempotency_key": e.get("AR_KEY", "")[:128],
        "hint_labels": labels}
if e.get("AR_EVAL_ID"):
    body["evaluation_id"] = e["AR_EVAL_ID"]
print(json.dumps(body))
' 2>/dev/null)" || true
  [ -n "$body" ] || return 0
  _post /outcome "$body" >/dev/null 2>&1 || true
  return 0
}

main() {
  local sub="${1:-}"; shift || true
  case "$sub" in
    review-route|review-record|review-assess|review-report)
      _have_cli python3 || { printf '%s\n' '{"action":"baseline","reason":"python_unavailable"}'; return 0; }
      python3 "$(dirname "${BASH_SOURCE[0]}")/review-routing.py" "${sub#review-}" "$@"
      ;;
    route)   cmd_route "$@" ;;
    outcome) cmd_outcome "$@" ;;
    hint-outcome) cmd_hint_outcome "$@" ;;
    catalog) cmd_catalog "$@" ;;
    *) echo "usage: arth-router.sh {route <type_hint> <description> [repo_slug] [session_id] | outcome <decision_id> <true|false> [overridden] [gates_passed] [review_status] [evaluation_id] [task_fingerprint] | hint-outcome <decision_id> <idempotency_key> <label_route> [hinted_route] [hinted_task_type] [evaluation_id] | catalog}" >&2 ;;
  esac
  exit 0   # always — a routing helper must never fail a skill (F8)
}

main "$@"
