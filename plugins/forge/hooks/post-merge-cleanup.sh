#!/bin/bash
# PostToolUse hook (Bash): Clean up fix/plan artifacts after PR merge.
# Detects gh pr merge, git merge, or git pull (with merge) and removes
# stale artifacts that could interfere with future work.
#
# Artifacts cleaned:
#   .claude/.fix-scope-lock.json       — scope lock from /fix
#   .claude/.fix-behavior-contract.md  — behavior contract from /fix
#   .claude/.fix-baseline-*.txt        — test baseline snapshots from /fix
#   .claude/.toolkit-last-seen-sha     — updated (not deleted) to current
#   .claude/.decisions-pending-outcomes.jsonl — STALE lines only (>30 days / malformed;
#                                        pr_triage rows and the router's "route" rows alike);
#                                        never by PR number: /pr's Review Activity
#                                        Handling consumes the closing PR's line AFTER
#                                        this hook runs (decisions-selectors Decision d)
#
# stdout is injected as context.

set -euo pipefail

# --- Tool-call input -------------------------------------------------------
# Claude Code passes the tool call ONLY as stdin JSON ({"hook_event_name",
# "tool_name","tool_input",["tool_response"|"error"]}); it sets no
# CLAUDE_TOOL_* variables (0 occurrences in the 2.1.332 binary). When none is
# set, decode stdin into them so the rest of this hook is unchanged; callers
# that set them (the Codex adapter, tests) keep working. `read -t 1`: an
# inherited stdin that never closes cannot wedge the hook.
if [ -z "${CLAUDE_TOOL_INPUT:-}${CLAUDE_TOOL_INPUT_COMMAND:-}${CLAUDE_TOOL_INPUT_FILE_PATH:-}" ] && [ ! -t 0 ]; then
    _hook_stdin=""
    IFS= read -r -d '' -t 1 _hook_stdin || true
    if [ -n "$_hook_stdin" ] && command -v python3 >/dev/null 2>&1; then
        eval "$(printf '%s' "$_hook_stdin" | python3 -c '
import json, shlex, sys
try:
    d = json.loads(sys.stdin.read())
except Exception:
    sys.exit(0)
if not isinstance(d, dict):
    sys.exit(0)
ti = d.get("tool_input") if isinstance(d.get("tool_input"), dict) else {}
tr = d.get("tool_response")
tr = tr if isinstance(tr, dict) else ({"stdout": tr} if isinstance(tr, str) else {})
ev = str(d.get("hook_event_name") or "")
out, err = str(tr.get("stdout") or ""), str(tr.get("stderr") or "")
if ev == "PostToolUseFailure":
    err, code = err or str(d.get("error") or ""), "1"
else:
    code = next((str(tr[k]) for k in ("exit_code", "exitCode", "returncode", "code") if tr.get(k) is not None),
                "0" if ev == "PostToolUse" else "")
v = {"CLAUDE_TOOL_INPUT": json.dumps(ti), "CLAUDE_TOOL_NAME": str(d.get("tool_name") or ""),
     "CLAUDE_HOOK_EVENT_NAME": ev,
     "CLAUDE_TOOL_INPUT_COMMAND": str(ti.get("command") or ""),
     "CLAUDE_TOOL_INPUT_FILE_PATH": str(ti.get("file_path") or ""),
     "CLAUDE_TOOL_INPUT_SUBAGENT_TYPE": str(ti.get("subagent_type") or "")}
if ev in ("PostToolUse", "PostToolUseFailure"):
    v.update(CLAUDE_TOOL_OUTPUT=(out + ("\n" + err if err else ""))[-32000:],
             CLAUDE_TOOL_RESULT_STDOUT=out[-32000:], CLAUDE_TOOL_RESULT_STDERR=err[-32000:],
             CLAUDE_TOOL_EXIT_CODE=code, CLAUDE_TOOL_RESULT_EXIT_CODE=code)
for k, x in v.items():
    print("export %s=%s" % (k, shlex.quote(x)))
' 2>/dev/null || true)"
    fi
    unset _hook_stdin
fi
# ---------------------------------------------------------------------------

# --- PostToolUse context -----------------------------------------------------
# Plain stdout from a PostToolUse/PostToolUseFailure hook never reaches the
# model; only hookSpecificOutput.additionalContext does (verified live on
# Claude Code 2.1.332). Under Claude Code (event decoded from stdin above),
# buffer stdout and re-emit it as that JSON, capped so a long summary cannot
# flood the context. Other callers (Codex adapter, tests) keep plain stdout.
case "${CLAUDE_HOOK_EVENT_NAME:-}" in PostToolUse|PostToolUseFailure)
    _ctx_buf="$(mktemp 2>/dev/null || echo "/tmp/hook-ctx-$$")"
    exec 3>&1 1>"$_ctx_buf"
    # shellcheck disable=SC2329  # invoked via the EXIT trap below
    _ctx_flush() {
        local rc=$?
        exec 1>&3 3>&-
        if [ -s "$_ctx_buf" ]; then
            python3 -c '
import json, sys
t = sys.stdin.read().strip()
if len(t) > 2000:
    t = t[:2000].rstrip() + "\n… (truncated)"
if t:
    print(json.dumps({"hookSpecificOutput": {"hookEventName": sys.argv[1], "additionalContext": t}}))
' "$CLAUDE_HOOK_EVENT_NAME" < "$_ctx_buf" 2>/dev/null || cat "$_ctx_buf"
        fi
        rm -f "$_ctx_buf"
        return "$rc"
    }
    trap _ctx_flush EXIT ;;
esac
# -----------------------------------------------------------------------------

COMMAND="${CLAUDE_TOOL_INPUT_COMMAND:-}"
if [ -z "$COMMAND" ] && [ -n "${CLAUDE_TOOL_INPUT:-}" ]; then
    COMMAND=$(echo "$CLAUDE_TOOL_INPUT" | python3 -c "import json,sys; print(json.load(sys.stdin).get('command',''))" 2>/dev/null) || true
fi

[ -z "$COMMAND" ] && exit 0

PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(pwd)}"

# ---------------------------------------------------------------------------
# Detect merge-related commands
# ---------------------------------------------------------------------------

IS_MERGE=false

# gh pr merge
if echo "$COMMAND" | grep -qE 'gh\s+pr\s+merge'; then
    IS_MERGE=true
fi

# git merge (not --abort)
if echo "$COMMAND" | grep -qE 'git\s+merge\b' && ! echo "$COMMAND" | grep -q '\-\-abort'; then
    IS_MERGE=true
fi

# git pull (often results in a merge)
if echo "$COMMAND" | grep -qE 'git\s+pull\b'; then
    IS_MERGE=true
fi

$IS_MERGE || exit 0

# ---------------------------------------------------------------------------
# Check tool output for success (don't clean up if merge failed)
# ---------------------------------------------------------------------------

OUTPUT="${CLAUDE_TOOL_OUTPUT:-}"
if [ -n "$OUTPUT" ]; then
    # If output contains error indicators, skip cleanup
    if echo "$OUTPUT" | grep -qiE 'error|failed|conflict|abort|rejected|denied'; then
        exit 0
    fi
fi

# ---------------------------------------------------------------------------
# Clean up fix artifacts
# ---------------------------------------------------------------------------

cleaned=()

# Scope lock
if [ -f "$PROJECT_DIR/.claude/.fix-scope-lock.json" ]; then
    rm -f "$PROJECT_DIR/.claude/.fix-scope-lock.json"
    cleaned+=("scope lock")
fi

# Behavior contract
if [ -f "$PROJECT_DIR/.claude/.fix-behavior-contract.md" ]; then
    rm -f "$PROJECT_DIR/.claude/.fix-behavior-contract.md"
    cleaned+=("behavior contract")
fi

# Baseline test snapshots
for baseline in "$PROJECT_DIR/.claude/.fix-baseline-"*.txt; do
    if [ -f "$baseline" ]; then
        rm -f "$baseline"
        cleaned+=("test baseline")
        break  # Only report once even if multiple files
    fi
done

# Baseline summary
if [ -f "$PROJECT_DIR/.claude/.fix-baseline-summary.txt" ]; then
    rm -f "$PROJECT_DIR/.claude/.fix-baseline-summary.txt"
    # Don't add to cleaned — already covered by "test baseline"
fi

# Arth Decisions pending-outcome ledger (pr_triage decision ids keyed by PR number, written by
# /review-pr Step 1). Sweep only STALE lines — older than 30 days or unparseable.
# The line for the PR that just merged is consumed by the outcome call in /pr's
# post-merge workflow, which runs after this hook — so never delete by PR number.
# The ledger's two names (Arth Decisions rename, until 1.2.0): only the
# canonical one is rewritten; a stale line in the other one is retired with a
# {"resolved": <sha256 of the row>} record (never pruned) in the canonical one.
PENDING="$PROJECT_DIR/.claude/.decisions-pending-outcomes.jsonl"
for _dec_n in .decisions-pending-outcomes.jsonl .jev-pending-outcomes.jsonl; do   # legacy alias: the ledger's two names
    [ "$_dec_n" = "${PENDING##*/}" ] || PENDING_OTHER="$PROJECT_DIR/.claude/$_dec_n"
done
if [ -f "$PENDING" ] || [ -f "$PENDING_OTHER" ]; then
    stale=$(python3 - "$PENDING" "$PENDING_OTHER" <<'PYSWEEP' 2>/dev/null
import hashlib, json, os, sys, time
path, other = sys.argv[1], sys.argv[2]
cutoff = time.time() - 30 * 86400

def fresh(row):
    ts = row["ts"]
    if isinstance(ts, (int, float)):
        t = float(ts)
    else:
        t = time.mktime(time.strptime(str(ts)[:19], "%Y-%m-%dT%H:%M:%S"))
    return t >= cutoff and (isinstance(row.get("pr"), int) or row.get("gate") == "route")

keep, dropped, done = [], 0, set()
lines = open(path, encoding="utf-8").read().splitlines() if os.path.isfile(path) else []
for raw in lines:
    try:
        row = json.loads(raw)
        if isinstance(row, dict) and "resolved" in row:
            keep.append(raw); done.add(row["resolved"])
    except Exception:
        pass
retire = []
if os.path.isfile(other):
    for raw in open(other, encoding="utf-8").read().splitlines():
        if not raw.strip():
            continue
        try:
            row = json.loads(raw)
        except Exception:
            continue
        if not isinstance(row, dict):
            continue
        key = hashlib.sha256(json.dumps(row, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        try:
            ok = fresh(row)
        except Exception:
            ok = False
        if key not in done and not ok:
            retire.append(json.dumps({"resolved": key, "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, sort_keys=True))
            dropped += 1
for line in lines:
    raw = line.rstrip("\n")
    if not raw.strip():
        continue
    try:
        row = json.loads(raw)
        if isinstance(row, dict) and "resolved" in row:
            continue                       # kept above
        ts = row["ts"]
        if isinstance(ts, (int, float)):
            t = float(ts)
        else:
            t = time.mktime(time.strptime(str(ts)[:19], "%Y-%m-%dT%H:%M:%S"))
        # pr_triage rows carry a PR number; the triage router's pending
        # "route" rows (labelled by hooks/decisions-route-outcome.sh on the next
        # skill start) carry none — keep both while fresh.
        if t >= cutoff and (isinstance(row.get("pr"), int) or row.get("gate") == "route"):
            keep.append(raw)
            continue
    except Exception:
        pass
    dropped += 1
if dropped:
    keep += retire
    if keep:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("".join(k + "\n" for k in keep))
    elif os.path.isfile(path):
        os.remove(path)
print(dropped)
PYSWEEP
) || stale=0
    if [ "${stale:-0}" -gt 0 ] 2>/dev/null; then
        cleaned+=("$stale stale decisions pending-outcome line(s)")
    fi
fi

# ---------------------------------------------------------------------------
# Report what was cleaned
# ---------------------------------------------------------------------------

if [ ${#cleaned[@]} -gt 0 ]; then
    echo "Post-merge cleanup: removed $(IFS=', '; echo "${cleaned[*]}") from previous /fix run"
fi

exit 0
