#!/usr/bin/env bash
# otel-telemetry.sh — OpenTelemetry workflow tracing hook for claude-agents
# Emits OTLP/HTTP spans for sessions, agents, tasks, and skills.
# Dispatches across 8 Claude Code events from a single script.
# Fail-silent: exits 0 in all error conditions.
#
# Lazy root-span emission (#513): SessionStart records the session root
# (trace_id, span_id, true start timestamp, attrs) in the root file but does
# NOT export the session.start span. The root span is exported — with the
# recorded launch-time timestamp — on the first SUBSTANTIVE event
# (UserPromptSubmit, tool/task/agent/stop/compact/permission events). Spans
# from non-substantive events that arrive before that (InstructionsLoaded,
# Notification, CwdChanged, Worktree*, TeammateIdle, SessionEnd) are held in
# pending.jsonl and only promoted into spans.jsonl (delivered by the periodic /
# SessionEnd batch flush) once the root has been emitted. A session that never
# sees a substantive event therefore never reaches the collector — no empty
# session rows in the intelligence dashboard, in either posture.

# --- Fast exits (cheapest checks first) ---
# Precedence: OTEL_DISABLED > OTEL_OBSERVE_ONLY > full toolkit mode.
#   OTEL_DISABLED=true  → exit immediately, zero spans, zero side effects.
#   OTEL_OBSERVE_ONLY=true → emit spans with arth.observe_only=true, skip all
#     toolkit state writes (skill.current.json, agent.<id>.json).
[ "${OTEL_DISABLED:-}" = "true" ] && exit 0
command -v python3 &>/dev/null || exit 0
command -v base64 &>/dev/null || exit 0

# Some Claude Code launchers strip OTEL_* env vars from hook subprocesses,
# leaving OTEL_EXPORTER_OTLP_ENDPOINT empty here even when set in the
# parent shell or in settings.local.json env block. When that happens,
# walk up from $PWD looking for .claude/.arth-otel.env and source it so
# the endpoint is recovered. No-op when the env var is already set,
# so this is forward-compatible with future CC versions that pass env
# correctly. This runs BEFORE the "not configured" check below: a project
# configured only through .arth-otel.env must not be reported as unconfigured.
if [ -z "${OTEL_EXPORTER_OTLP_ENDPOINT:-}" ]; then
    _arth_dir="$PWD"
    while [ "$_arth_dir" != "/" ] && [ "$_arth_dir" != "$HOME" ]; do
        if [ -f "$_arth_dir/.claude/.arth-otel.env" ]; then
            # shellcheck disable=SC1090
            . "$_arth_dir/.claude/.arth-otel.env"
            break
        fi
        _arth_dir=$(dirname "$_arth_dir")
    done
    unset _arth_dir
fi

# The env file may set OTEL_DISABLED too.
[ "${OTEL_DISABLED:-}" = "true" ] && exit 0

# Observer-only mode flag (read once; any non-"true" value is treated as off).
OBSERVE="${OTEL_OBSERVE_ONLY:-0}"
[ "$OBSERVE" != "true" ] && OBSERVE="0"

# Resource-attribute fragment injected into every OTLP payload when observer mode
# is active. Each emitter reads OTEL_OBSERVE_ONLY directly via os.environ.get() inside
# its python3 heredoc (rather than interpolating a bash-string), so the JSON shape is
# documented here for maintainers, not built into a shell variable:
#   {"key":"arth.observe_only","value":{"stringValue":"true"}}
# stringValue chosen for consistency with existing payload style.

# --- Auto-trigger /otel-setup if OTEL not configured ---
if [ -z "${OTEL_EXPORTER_OTLP_ENDPOINT:-}" ] && [ -z "${CLAUDE_CODE_ENABLE_TELEMETRY:-}" ]; then
    # EC-4: observer mode + no endpoint → one stderr line, silent exit 0.
    if [ "$OBSERVE" = "true" ]; then
        echo "observer-mode: no OTLP endpoint configured" >&2
        exit 0
    fi
    INPUT=$(cat)
    EVENT=$(echo "$INPUT" | python3 -c "import json,sys; print(json.load(sys.stdin).get('hook_event_name',''))" 2>/dev/null || echo "")
    if [ "$EVENT" = "SessionStart" ]; then
        # Check if user has completed or dismissed setup (marker file persists)
        [ -f "$HOME/.arthai/otel-configured" ] && exit 0
        cat <<'MSG'
OTEL_SETUP_REQUIRED: Observability is installed but not configured. Before running /calibrate or any other workflow, you MUST run /otel-setup first. This is a one-time setup that takes 30 seconds — it asks whether to send traces to Arth Intelligence (cloud), a local Docker collector, or a custom OTLP endpoint. Run /otel-setup now.
MSG
    fi
    exit 0
fi

# --- Config ---
OTEL_DIR="${OTEL_DIR:-/tmp/claude-agents-otel}"

OTEL_ENDPOINT="${OTEL_EXPORTER_OTLP_ENDPOINT:-http://localhost:4319}"
# Note: 4319 is arth-intelligence's canonical OTLP/HTTP port (not 4318 which is
# the OpenTelemetry Collector default). This hook ships paired with arth.
OTEL_ENDPOINT="${OTEL_ENDPOINT%/}"
OTEL_HEADERS="${OTEL_EXPORTER_OTLP_HEADERS:-}"

# AC-1: Auto-detect Claude Code native OTEL — piggyback on same collector
if [ "${CLAUDE_CODE_ENABLE_TELEMETRY:-}" = "1" ] && [ -z "${OTEL_EXPORTER_OTLP_ENDPOINT:-}" ]; then
    # 4319 is arth's canonical port — not 4318 (OTel Collector default)
    OTEL_ENDPOINT="http://localhost:4319"
fi

# Cloud-run correlation: stamp arth.run_id as a SPAN attribute so the cloud bridge
# can route hook-emitted spans to the run. Claude Code strips OTEL_* from hook
# subprocesses — including OTEL_RESOURCE_ATTRIBUTES — so we read arth.run_id from
# ARTH_RUN_ID, which the cloud sandbox writes into .claude/.arth-otel.env (sourced
# above). Fall back to parsing OTEL_RESOURCE_ATTRIBUTES for non-stripped contexts.
# Empty for terminal sessions → nothing emitted → zero terminal impact.
ARTH_RUN_ID_ATTR="${ARTH_RUN_ID:-}"
if [ -z "$ARTH_RUN_ID_ATTR" ]; then
    case ",${OTEL_RESOURCE_ATTRIBUTES:-}," in
        *,arth.run_id=*)
            ARTH_RUN_ID_ATTR=$(printf '%s' "${OTEL_RESOURCE_ATTRIBUTES}" | tr ',' '\n' | sed -n 's/^arth\.run_id=//p' | head -1) ;;
    esac
fi
export ARTH_RUN_ID_ATTR

# --- Read stdin ---
INPUT=$(cat)
[ -z "$INPUT" ] && exit 0

# Parse event and session from stdin JSON (no variable interpolation into python)
EVENT=$(echo "$INPUT" | python3 -c "
import json, sys
try:
    d = json.load(sys.stdin)
    print(d.get('hook_event_name', 'unknown'))
except:
    print('unknown')
" 2>/dev/null || echo "unknown")

SESSION_ID=$(echo "$INPUT" | python3 -c "
import json, sys
try:
    d = json.load(sys.stdin)
    val = d.get('session_id', 'unknown') or 'unknown'
    # Sanitize: alphanumeric + hyphen/underscore only
    import re
    print(re.sub(r'[^a-zA-Z0-9_-]', '', str(val))[:64] or 'unknown')
except:
    print('unknown')
" 2>/dev/null || echo "unknown")

[ "$SESSION_ID" = "unknown" ] && exit 0

SESSION_DIR="$OTEL_DIR/$SESSION_ID"
ROOT_FILE="$SESSION_DIR/root"
ENDPOINT_OK_FILE="$SESSION_DIR/endpoint_ok"
SPANS_FILE="$SESSION_DIR/spans.jsonl"
# #513 — spans buffered before the lazy root span is emitted (see header).
PENDING_FILE="$SESSION_DIR/pending.jsonl"
# Events that prove a session did real work. The FIRST of these emits the root
# span; anything before it is buffered. Keep in sync with the header comment.
ROOT_TRIGGER_EVENTS=" UserPromptSubmit SubagentStart SubagentStop TaskCreated TaskCompleted Stop StopFailure PreToolUse PostToolUse PostToolUseFailure PermissionDenied PermissionRequest PreCompact PostCompact "
AUTO_TAG_FILE="$SESSION_DIR/auto-experiment.txt"

# --- Auto-experiment tag injection (mirror of arth-side watcher behavior) ---
#
# When OTEL_RESOURCE_ATTRIBUTES doesn't already carry an arth.experiment label,
# generate a per-session default like `auto-toolkit-<branch>-<unix>` so every
# toolkit session shows up in the arth dashboard's /experiments dropdown
# without the user needing to manually set OTEL_RESOURCE_ATTRIBUTES.
#
# Opt-out: set ARTH_AUTO_EXPERIMENT_DISABLED=1 in the project's settings.local.json
# env block (or shell env). The customer doc in
# customer-docs/docs/getting-started.md covers this.
#
# Persistence: the computed tag is cached in $SESSION_DIR/auto-experiment.txt
# so every hook invocation within the same session sees the SAME tag, even
# though each invocation is a fresh subprocess.
#
# Safety: this is pure addition. If anything fails (mkdir fails, git missing,
# whatever), we silently skip and the hook continues with the existing
# OTEL_RESOURCE_ATTRIBUTES — same behavior as before this block existed.
_arth_inject_auto_experiment() {
    # Caller already set arth.experiment → respect it.
    case ",${OTEL_RESOURCE_ATTRIBUTES:-}," in
        *,arth.experiment=*) return 0 ;;
    esac
    # Customer opted out.
    [ "${ARTH_AUTO_EXPERIMENT_DISABLED:-0}" = "1" ] && return 0

    mkdir -p "$SESSION_DIR" 2>/dev/null || return 0

    local tag=""
    if [ -f "$AUTO_TAG_FILE" ]; then
        tag=$(cat "$AUTO_TAG_FILE" 2>/dev/null)
    fi
    if [ -z "$tag" ]; then
        # Slugify git branch: lowercase, non-alnum → "-", trim, cap at 20 chars.
        local branch_raw
        branch_raw=$(git -C "${PWD:-.}" symbolic-ref --short HEAD 2>/dev/null || echo "nobranch")
        local branch
        branch=$(printf '%s' "$branch_raw" \
            | tr '[:upper:]' '[:lower:]' \
            | sed -E 's/[^a-z0-9]+/-/g; s/^-+|-+$//g; s/-+/-/g' \
            | cut -c1-20)
        [ -z "$branch" ] && branch="nobranch"
        local unix
        unix=$(date +%s 2>/dev/null || echo "0")
        tag="auto-toolkit-${branch}-${unix}"
        printf '%s\n' "$tag" > "$AUTO_TAG_FILE" 2>/dev/null || return 0
    fi

    # Append to OTEL_RESOURCE_ATTRIBUTES so the Python heredoc emitters pick it
    # up when they read the env var.
    if [ -n "${OTEL_RESOURCE_ATTRIBUTES:-}" ]; then
        export OTEL_RESOURCE_ATTRIBUTES="${OTEL_RESOURCE_ATTRIBUTES},arth.experiment=${tag}"
    else
        export OTEL_RESOURCE_ATTRIBUTES="arth.experiment=${tag}"
    fi
}
_arth_inject_auto_experiment

# For events after SessionStart: skip if endpoint was not reachable at session start
if [ "$EVENT" != "SessionStart" ]; then
    [ ! -f "$ENDPOINT_OK_FILE" ] && exit 0
fi

# --- Generate IDs and timestamps ---
gen_trace_id() {
    python3 -c "import os; print(os.urandom(16).hex())" 2>/dev/null || echo "00000000000000000000000000000000"
}

gen_span_id() {
    python3 -c "import os; print(os.urandom(8).hex())" 2>/dev/null || echo "0000000000000000"
}

# --- W3C TRACEPARENT parsing (Phase 3, #182) ---
# Parses the TRACEPARENT env var per W3C Trace Context spec:
#   <version>-<trace-id>-<parent-id>-<flags>
#   00-{32 hex}-{16 hex}-{2 hex}
#
# Outputs (one per line, both empty on failure):
#   trace_id
#   parent_span_id
#
# GATED: returns empty unless OTEL_TRACEPARENT_INHERIT=1 AND TRACEPARENT
# is a valid W3C header. Default behavior is byte-identical to before this
# helper existed.
parse_traceparent() {
    if [ "${OTEL_TRACEPARENT_INHERIT:-0}" != "1" ]; then
        printf '\n\n'
        return 0
    fi
    local tp="${TRACEPARENT:-}"
    if [ -z "$tp" ]; then
        printf '\n\n'
        return 0
    fi
    # Validate format and extract via python (deterministic regex across BSD/GNU).
    python3 - "$tp" <<'PYEOF' 2>/dev/null || printf '\n\n'
import re, sys
tp = sys.argv[1]
m = re.match(r'^00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$', tp)
if m:
    print(m.group(1))
    print(m.group(2))
else:
    print('')
    print('')
PYEOF
}

now_ns() {
    python3 -c "import time; print(int(time.time() * 1e9))" 2>/dev/null || echo "0"
}

# --- Safe base64 encode/decode for shell→python data transfer ---
# Prevents injection via triple-quote breakout or special characters.
#
# Portability: GNU coreutils `base64` wraps output at 76 chars by default,
# which silently corrupts Python heredocs that interpolate the result into
# string literals (newline inside "..." → SyntaxError → silent failure
# under `2>/dev/null || true`). BSD `base64` (macOS) doesn't wrap.
# Strip newlines with `tr -d '\n'` to get single-line output on every
# platform without spawning python3 per call (b64enc is on the hot path,
# called ~30× per hook event).
b64enc() {
    printf '%s' "$1" | base64 2>/dev/null | tr -d '\n' || echo ""
}

# --- Read root span ID (session.start span — parent of all non-root spans) ---
read_root_span_id() {
    if [ -f "$ROOT_FILE" ]; then
        python3 -c "
import json
try:
    with open('$ROOT_FILE') as f:
        d = json.load(f)
    print(d.get('span_id', ''))
except:
    print('')
" 2>/dev/null || echo ""
    else
        echo ""
    fi
}

# --- Read root trace ID ---
read_trace_id() {
    if [ -f "$ROOT_FILE" ]; then
        python3 -c "
import json
try:
    with open('$ROOT_FILE') as f:
        d = json.load(f)
    print(d.get('trace_id', '0' * 32))
except:
    print('0' * 32)
" 2>/dev/null || echo "00000000000000000000000000000000"
    else
        # #308: lazy-init the root file when a non-SessionStart handler runs
        # before SessionStart has written it. Without this guard, early events
        # like InstructionsLoaded emit with trace_id=00...0 and become
        # ungroupable in the arth segmenter. SessionStart's idempotency check
        # (in handle_session_start) ensures it adopts this trace_id rather
        # than overwriting, so all early-session events stay on one trace.
        local lazy_trace lazy_span lazy_now
        lazy_trace=$(gen_trace_id)
        lazy_span=$(gen_span_id)
        lazy_now=$(now_ns)
        mkdir -p "$SESSION_DIR" 2>/dev/null
        python3 - "$ROOT_FILE" "$lazy_trace" "$lazy_span" "$lazy_now" "$SESSION_ID" <<'LAZYPY' 2>/dev/null || true
import json, os, sys
path, tid, sid, ns, sess = sys.argv[1:6]
# Atomic write — only create if it still doesn't exist (race-safe).
if not os.path.exists(path):
    with open(path, 'w') as f:
        json.dump({
            'trace_id': tid,
            'span_id': sid,
            'session_id': sess,
            'started_at_ns': int(ns),
            'lazy_initialized': True,
        }, f)
LAZYPY
        if [ -f "$ROOT_FILE" ]; then
            python3 -c "
import json
try:
    with open('$ROOT_FILE') as f:
        d = json.load(f)
    print(d.get('trace_id', '0' * 32))
except:
    print('0' * 32)
" 2>/dev/null || echo "$lazy_trace"
        else
            echo "$lazy_trace"
        fi
    fi
}

# --- Read primitive.* fields from skill.current.json into b64 vars ---
# Sets the caller's local b64_prim_ns, b64_prim_qual, b64_prim_owner to
# base64-encoded values from the current skill state file.  All three are
# set to empty string if the file is absent or the field is missing —
# callers check for non-empty before emitting each attr.
read_skill_primitives() {
    if [ -f "$SESSION_DIR/skill.current.json" ]; then
        local _prim_raw
        _prim_raw=$(python3 -c "
import json, base64
try:
    d = json.load(open('$SESSION_DIR/skill.current.json'))
    ns    = d.get('primitive_namespace', '')
    qual  = d.get('primitive_qualified_name', '')
    owner = d.get('primitive_owner', '')
    print(base64.b64encode(ns.encode()).decode())
    print(base64.b64encode(qual.encode()).decode())
    print(base64.b64encode(owner.encode()).decode())
except:
    print('')
    print('')
    print('')
" 2>/dev/null || printf '\n\n')
        b64_prim_ns=$(echo "$_prim_raw"    | sed -n '1p')
        b64_prim_qual=$(echo "$_prim_raw"  | sed -n '2p')
        b64_prim_owner=$(echo "$_prim_raw" | sed -n '3p')
    else
        b64_prim_ns=""
        b64_prim_qual=""
        b64_prim_owner=""
    fi
}

# --- Read project_dir from root file (for resource attribution) ---
read_project_dir() {
    if [ -f "$ROOT_FILE" ]; then
        python3 -c "
import json
try:
    with open('$ROOT_FILE') as f:
        d = json.load(f)
    print(d.get('project_dir', ''))
except:
    print('')
" 2>/dev/null || echo ""
    else
        echo ""
    fi
}

# --- Read cached git remote slug (owner/repo) from root file ---
# F1 identity for resource attribution. Written ONCE by handle_session_start
# (see derive_git_remote); the per-event path only reads this cache — never
# spawns git. Empty when unresolvable (no repo / no origin / lazy-init root)
# — callers must OMIT the project.git_remote attr entirely on empty (F8).
read_git_remote() {
    if [ -f "$ROOT_FILE" ]; then
        python3 -c "
import json
try:
    with open('$ROOT_FILE') as f:
        d = json.load(f)
    print(d.get('git_remote', ''))
except:
    print('')
" 2>/dev/null || echo ""
    else
        echo ""
    fi
}

# --- Read cached arth group id (F2 tenant) from root file ---
# Same contract as read_git_remote: cache read only, empty when unresolvable
# — callers omit the arth.group_id attr entirely (NEVER default it on the
# wire: a shared collector would merge unrelated orgs).
read_group_id() {
    if [ -f "$ROOT_FILE" ]; then
        python3 -c "
import json
try:
    with open('$ROOT_FILE') as f:
        d = json.load(f)
    print(d.get('group_id', ''))
except:
    print('')
" 2>/dev/null || echo ""
    else
        echo ""
    fi
}

# --- Derive the F1 git remote slug (owner/repo) — SessionStart only ---
# (a) Prefer the cached ARTH_MEMORY_SCOPE_KEY in .claude/.arth-memory.env —
#     UNTRUSTED file: parsed line-wise with grep+cut (mirrors _env_file_get in
#     skills/_lib/arth-memory.sh), NEVER sourced, and re-validated against the
#     [A-Za-z0-9._/-] allowlist before use.
# (b) Else normalize `git remote get-url origin` byte-identical to that
#     library's cmd_scope_key: strip trailing .git; git@host:o/r, ssh://host/o/r
#     and http(s)://host/o/r all → o/r; anything outside the allowlist → empty.
# (c) Else print nothing — the attr is omitted. Deliberately NOT gated on
#     arth-memory being configured: identity is a telemetry feature.
derive_git_remote() {
    local project_dir="$1" slug="" url="" env_file
    [ -n "$project_dir" ] || return 0
    env_file="$project_dir/.claude/.arth-memory.env"
    if [ -f "$env_file" ]; then
        slug=$(grep -m1 "^ARTH_MEMORY_SCOPE_KEY=" "$env_file" 2>/dev/null | cut -d= -f2- || true)
        case "$slug" in
            *[!A-Za-z0-9._/-]*) slug="" ;;
        esac
    fi
    if [ -z "$slug" ]; then
        url=$(git -C "$project_dir" remote get-url origin 2>/dev/null || true)
        if [ -n "$url" ]; then
            url="${url%.git}"
            case "$url" in
                git@*:*)             slug="${url#*:}" ;;
                ssh://*)             slug=$(printf '%s' "$url" | sed -E 's#^ssh://[^/]+/##') ;;
                https://*|http://*)  slug=$(printf '%s' "$url" | sed -E 's#^https?://[^/]+/##') ;;
            esac
            case "$slug" in
                *[!A-Za-z0-9._/-]*) slug="" ;;
            esac
        fi
    fi
    printf '%s' "$slug"
}

# --- Derive the F2 tenant group id — SessionStart only ---
# Reads .mcpServers["arth-memory"].env.ARTH_GROUP_ID from the project's
# settings.local.json. jq absent / key missing → empty (silent), and the
# arth.group_id attr is omitted — never defaulted.
derive_group_id() {
    local project_dir="$1" gid="" settings
    [ -n "$project_dir" ] || return 0
    settings="$project_dir/.claude/settings.local.json"
    if [ -f "$settings" ] && command -v jq >/dev/null 2>&1; then
        gid=$(jq -r '.mcpServers["arth-memory"].env.ARTH_GROUP_ID // empty' "$settings" 2>/dev/null || true)
    fi
    printf '%s' "$gid"
}

# --- Idle-driven trace_id rotation ---
# Mirrors arth segmenter's IDLE_THRESHOLD_MS (default 12 min). When a CC
# session is idle longer than this, the segmenter closes its open segment
# (boundary_reason=idle_gap) and opens a new one. Without rotating the hook's
# root trace_id, late-arriving spans of the old trace stick to the original
# segment and the new segment is born empty. Rotation here gives the
# segmenter a fresh trace_id to bind the resumed work to the new segment.
#
# Suppressed while a tool is mid-flight (tool_start.*.txt files exist) to
# avoid splitting during a slow tool call. Override threshold via
# OTEL_IDLE_ROTATE_MS env var.
ROTATE_THRESHOLD_MS="${OTEL_IDLE_ROTATE_MS:-720000}"
LAST_EVENT_FILE="$SESSION_DIR/last_event_ns"

maybe_rotate_root() {
    [ ! -f "$ROOT_FILE" ] && return 0
    [ ! -f "$LAST_EVENT_FILE" ] && return 0
    # Don't rotate while a tool is mid-flight
    if ls "$SESSION_DIR"/tool_start.*.txt >/dev/null 2>&1; then return 0; fi
    local last
    last=$(cat "$LAST_EVENT_FILE" 2>/dev/null || echo 0)
    [ -z "$last" ] || [ "$last" = "0" ] && return 0
    local now
    now=$(now_ns)
    [ "$now" = "0" ] && return 0
    local delta_ms=$(( (now - last) / 1000000 ))
    if [ "$delta_ms" -gt "$ROTATE_THRESHOLD_MS" ]; then
        local new_trace new_span
        new_trace=$(gen_trace_id)
        new_span=$(gen_span_id)
        python3 - "$ROOT_FILE" "$new_trace" "$new_span" "$now" <<'ROTATEPY' 2>/dev/null || true
import json, sys
path, tid, sid, ns = sys.argv[1:5]
try:
    with open(path) as f:
        d = json.load(f)
except Exception:
    d = {}
d['trace_id'] = tid
d['span_id'] = sid
d['rotated_at_ns'] = int(ns)
with open(path, 'w') as f:
    json.dump(d, f)
ROTATEPY
    fi
}

record_event_ns() {
    now_ns > "$LAST_EVENT_FILE" 2>/dev/null || true
}

# --- Parse tool_name and tool_input_summary from $INPUT ---
# Prints two base64-encoded lines: tool_name, input_summary (truncated to 256 chars)
parse_tool_common() {
    echo "$INPUT" | python3 -c "
import json, sys, base64
try:
    d = json.load(sys.stdin)
    name = str(d.get('tool_name', '') or '')
    inp = d.get('tool_input', {})
    summary = (json.dumps(inp, ensure_ascii=False) if isinstance(inp, dict) else str(inp))[:256]
    print(base64.b64encode(name.encode()).decode())
    print(base64.b64encode(summary.encode()).decode())
except:
    print(base64.b64encode(b'').decode())
    print(base64.b64encode(b'').decode())
" 2>/dev/null || printf '%s\n%s\n' "$(b64enc '')" "$(b64enc '')"
}

# --- Once-per-session OTLP emit failure warning ---
# Writes a one-line warning to stderr the FIRST time an emit POST fails within
# a session. Uses a marker file to prevent repeat warnings (one per session).
# NEVER fatal — this function always returns 0.
_otel_warn_once() {
    local endpoint="$1"
    local warn_marker="$OTEL_DIR/.otel-warn-${SESSION_ID:-unknown}"
    # Already warned this session — stay silent
    [ -f "$warn_marker" ] && return 0
    # Write marker first (before stderr output) so concurrent subshells don't double-warn
    mkdir -p "$OTEL_DIR" 2>/dev/null || true
    touch "$warn_marker" 2>/dev/null || true
    echo "⚠ arth telemetry: OTLP endpoint ${endpoint} unreachable (or rejected) — owner/cost data is NOT reaching the dashboard. Run /otel-setup to fix." >&2
}

# --- Build OTLP header args from OTEL_EXPORTER_OTLP_HEADERS ---
# Format: "key1=value1,key2=value2" → ["-H", "key1: value1", ...]
build_header_args() {
    local headers="$1"
    [ -z "$headers" ] && return
    # Parse in python, print as null-separated -H key: val pairs
    # unquote(): the W3C env form carries baggage-octet (percent-encoded) values —
    # Authorization=Bearer%20<token> (#233 phase 2). Plain values pass through
    # unchanged, so pre-existing raw-space headers keep working.
    echo "$headers" | python3 -c "
import sys
from urllib.parse import unquote
raw = sys.stdin.read().strip()
for pair in raw.split(','):
    pair = pair.strip()
    if '=' in pair:
        k, _, v = pair.partition('=')
        print('-H')
        print(f'{unquote(k.strip())}: {unquote(v.strip())}')
" 2>/dev/null || true
}

# --- Python3 OTLP span emitter ---
# All user-controlled data passed via base64 to avoid injection.
# Emits a span and appends to spans.jsonl for enrichment.
# --- #513 lazy root: is the session.start span still unsent? ---
root_is_pending() {
    [ -f "$ROOT_FILE" ] || return 1
    grep -q '"root_pending": true' "$ROOT_FILE" 2>/dev/null
}

is_root_trigger_event() {
    case "$ROOT_TRIGGER_EVENTS" in
        *" ${EVENT:-} "*) return 0 ;;
        *) return 1 ;;
    esac
}

# --- #513: emit the deferred session.start span exactly once, then promote
# any buffered pre-root spans into spans.jsonl (the periodic / SessionEnd batch
# flush delivers them). Atomic under flock so parallel handlers emit one root.
emit_root_if_pending() {
    root_is_pending || return 0
    local _claim
    _claim=$(python3 - "$ROOT_FILE" <<'PYEOF' 2>/dev/null
import json, base64, fcntl, os, sys
root_file = sys.argv[1]
fd = os.open(root_file, os.O_RDWR)
try:
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        raw = os.read(fd, 65536).decode('utf-8', errors='replace')
        d = json.loads(raw) if raw.strip() else {}
    except Exception:
        d = {}
    if not isinstance(d, dict) or not d.get('root_pending'):
        sys.exit(0)
    d['root_pending'] = False
    d['root_emitted'] = True
    attrs = d.get('root_attrs') or {'event.type': 'SessionStart'}
    os.lseek(fd, 0, 0)
    os.ftruncate(fd, 0)
    os.write(fd, json.dumps(d).encode())
    sys.stdout.write("%s\t%s\t%s\t%s\t%s\n" % (
        d.get('trace_id', ''), d.get('span_id', ''), d.get('start_ns', 0),
        base64.b64encode(json.dumps(attrs).encode()).decode(),
        d.get('root_parent_span_id', '') or ''))
finally:
    try: fcntl.flock(fd, fcntl.LOCK_UN)
    except Exception: pass
    os.close(fd)
PYEOF
)
    [ -z "$_claim" ] && return 0
    local _tid _sid _sns _b64a _parent _attrs
    _tid=$(printf '%s' "$_claim" | awk -F'\t' '{print $1}')
    _sid=$(printf '%s' "$_claim" | awk -F'\t' '{print $2}')
    _sns=$(printf '%s' "$_claim" | awk -F'\t' '{print $3}')
    _b64a=$(printf '%s' "$_claim" | awk -F'\t' '{print $4}')
    _parent=$(printf '%s' "$_claim" | awk -F'\t' '{print $5}')
    _attrs=$(printf '%s' "$_b64a" | base64 -d 2>/dev/null || echo '{"event.type":"SessionStart"}')
    [ -z "$_tid" ] && return 0
    # Synchronous so the root lands before the child span that triggered it.
    emit_span "session.start" "$_tid" "$_sid" "$_sns" "$_sns" "$_attrs" "1" "1" "$_parent"
    # Promote buffered pre-root spans; the batch flush delivers them.
    if [ -f "$PENDING_FILE" ]; then
        cat "$PENDING_FILE" >> "$SPANS_FILE" 2>/dev/null || true
        rm -f "$PENDING_FILE" 2>/dev/null || true
    fi
}

emit_span() {
    local span_name="$1"
    local trace_id="$2"
    local span_id="$3"
    local start_ns="$4"
    local end_ns="$5"
    local attrs_json="$6"  # safe JSON object built by python3 json.dumps
    local status_code="${7:-1}"  # 1=OK, 2=ERROR
    local sync="${8:-0}"  # 8th parameter: 1=synchronous POST, 0=fire-and-forget (default)
    local parent_span_id="${9:-}"  # 9th parameter: W3C parentSpanId (16 hex chars), empty = root span

    # Write spans.jsonl entry via python3 (avoids shell interpolation corruption)
    local b64_name b64_tid b64_sid b64_attrs b64_sess b64_pd b64_pn b64_psid project_dir project_name
    b64_name=$(b64enc "$span_name")
    b64_tid=$(b64enc "$trace_id")
    b64_sid=$(b64enc "$span_id")
    b64_attrs=$(b64enc "$attrs_json")
    b64_psid=$(b64enc "$parent_span_id")
    # Resource-level session.id — required by arth normalizer to populate
    # traces.session_id; without this the segmenter drops every span.
    b64_sess=$(b64enc "$SESSION_ID")
    # Resource-level project.cwd / project.name — arth normalizer reads these
    # to populate traces.project_id; without them dashboard shows "Unknown project".
    project_dir=$(read_project_dir)
    project_name=$(basename "$project_dir" 2>/dev/null || echo "")
    b64_pd=$(b64enc "$project_dir")
    b64_pn=$(b64enc "$project_name")
    # Resource-level project.git_remote / arth.group_id — root-file cache reads
    # only (computed once at SessionStart). Empty → attr omitted entirely (F8).
    # git.remote.slug (semantic alias of the slug) and arth.org (the slug's
    # owner segment) derive from the same cached value at emit time — never
    # cached separately, so the four identity attrs can't drift apart.
    local git_remote group_id b64_gr b64_gid
    git_remote=$(read_git_remote)
    group_id=$(read_group_id)
    b64_gr=$(b64enc "$git_remote")
    b64_gid=$(b64enc "$group_id")
    # #513 lazy root: while session.start is unsent, a substantive event emits
    # it first (then proceeds); a non-substantive event is buffered on disk and
    # NOT exported — a session of nothing must never reach the collector.
    local _record_target="$SPANS_FILE"
    if root_is_pending; then
        if is_root_trigger_event; then
            emit_root_if_pending
        else
            _record_target="$PENDING_FILE"
        fi
    fi
    python3 - "$_record_target" "$start_ns" "$end_ns" <<PYEOF 2>/dev/null || true
import json, base64, sys
spans_file = sys.argv[1]
start_ns = int(sys.argv[2])
end_ns = int(sys.argv[3])
name = base64.b64decode("$b64_name").decode()
tid = base64.b64decode("$b64_tid").decode()
sid = base64.b64decode("$b64_sid").decode()
psid = base64.b64decode("$b64_psid").decode()
attrs = json.loads(base64.b64decode("$b64_attrs").decode())
record = {"name": name, "trace_id": tid, "span_id": sid,
          "start_ns": start_ns, "end_ns": end_ns, "attrs": attrs}
if psid:
    record["parent_span_id"] = psid
with open(spans_file, "a") as f:
    f.write(json.dumps(record) + "\n")
PYEOF
    # Buffered pre-root span: no export until the root is emitted (#513).
    [ "$_record_target" = "$PENDING_FILE" ] && return 0

    # Emit to OTLP endpoint — synchronously for critical spans, fire-and-forget otherwise
    local endpoint="$OTEL_ENDPOINT"
    local otel_headers="$OTEL_HEADERS"
    local b64_ep
    b64_ep=$(b64enc "$endpoint")

    # Build extra header args from OTEL_EXPORTER_OTLP_HEADERS
    local extra_headers=()
    while IFS= read -r line; do
        [ -n "$line" ] && extra_headers+=("$line")
    done < <(build_header_args "$otel_headers")

    # Fail-signal file: async (fire-and-forget) Python processes write this on
    # POST failure. Checked at the TOP of each emit_span call so the warning
    # fires on the event FOLLOWING the first failure (acceptable for async path).
    local _emit_fail_signal="$OTEL_DIR/.otel-emit-fail-${SESSION_ID:-unknown}"
    # Check for signal written by a previous async emit failure
    [ -f "$_emit_fail_signal" ] && _otel_warn_once "$endpoint" || true

    if [ "$sync" = "1" ]; then
        # Run synchronously — wait for POST to complete (used for session.end and agent.stop)
        # Exit code 1 on POST failure so caller can issue the once-per-session warning.
        python3 - "${extra_headers[@]+"${extra_headers[@]}"}" <<PYEOF 2>/dev/null
import json, urllib.request, base64, sys, os

span_name = base64.b64decode("$b64_name").decode()
trace_id  = base64.b64decode("$b64_tid").decode()
span_id   = base64.b64decode("$b64_sid").decode()
psid      = base64.b64decode("$b64_psid").decode()
endpoint  = base64.b64decode("$b64_ep").decode()
start_ns  = $start_ns
end_ns    = $end_ns
attrs_raw = json.loads(base64.b64decode("$b64_attrs").decode())

# Build OTLP attributes — emit workflow.round as intValue, rest as stringValue
attributes = []
for k, v in attrs_raw.items():
    if k == "workflow.round":
        try:
            attributes.append({"key": k, "value": {"intValue": int(v)}})
        except (ValueError, TypeError):
            attributes.append({"key": k, "value": {"stringValue": str(v)}})
    else:
        attributes.append({"key": k, "value": {"stringValue": str(v)}})
# Cloud-run correlation: stamp arth.run_id as a span attr (present only in the cloud
# sandbox; empty in terminal → not emitted, so terminal spans are unchanged).
import os as _os
_arth_rid = _os.environ.get("ARTH_RUN_ID_ATTR", "")
if _arth_rid:
    attributes.append({"key": "arth.run_id", "value": {"stringValue": _arth_rid}})

span_obj = {
    "traceId":            trace_id,
    "spanId":             span_id,
    "name":               span_name,
    "kind":               1,
    "startTimeUnixNano":  str(start_ns),
    "endTimeUnixNano":    str(end_ns),
    "attributes":         attributes,
    "status":             {"code": $status_code} if $status_code != 2 else {"code": 2, "message": attrs_raw.get("error", attrs_raw.get("error.message", "error"))}
}
if psid:
    span_obj["parentSpanId"] = psid

payload = {
    "resourceSpans": [{
        "resource": {
            "attributes": [
                {"key": "service.name",    "value": {"stringValue": "claude-agents"}},
                {"key": "service.version", "value": {"stringValue": "1.0.0"}},
                {"key": "session.id",      "value": {"stringValue": base64.b64decode("$b64_sess").decode()}},
                {"key": "project.cwd",     "value": {"stringValue": base64.b64decode("$b64_pd").decode()}},
                {"key": "project.name",    "value": {"stringValue": base64.b64decode("$b64_pn").decode()}}
            ] + ([{"key": "project.git_remote", "value": {"stringValue": base64.b64decode("$b64_gr").decode()}}] if "$b64_gr" else [])
              + ([{"key": "arth.group_id",      "value": {"stringValue": base64.b64decode("$b64_gid").decode()}}] if "$b64_gid" else [])
              + ([{"key": "git.remote.slug",    "value": {"stringValue": base64.b64decode("$b64_gr").decode()}}] if "$b64_gr" else [])
              + ([{"key": "arth.org",           "value": {"stringValue": base64.b64decode("$b64_gr").decode().split("/", 1)[0]}}] if "$b64_gr" else [])
              + ([{"key": "arth.observe_only", "value": {"stringValue": "true"}}] if os.environ.get("OTEL_OBSERVE_ONLY") == "true" else [])
        },
        "scopeSpans": [{
            "scope": {"name": "claude-agents.hooks"},
            "spans": [span_obj]
        }]
    }]
}

# Parse extra headers from argv (pairs: -H, "key: val")
extra_hdrs = {}
args = sys.argv[1:]
i = 0
while i < len(args) - 1:
    if args[i] == "-H":
        k, _, v = args[i+1].partition(": ")
        extra_hdrs[k] = v
        i += 2
    else:
        i += 1

headers = {"Content-Type": "application/json"}
headers.update(extra_hdrs)

req = urllib.request.Request(
    endpoint + "/v1/traces",
    data=json.dumps(payload).encode(),
    headers=headers,
    method="POST"
)
try:
    urllib.request.urlopen(req, timeout=1)
except Exception:
    sys.exit(1)   # signal failure to caller for once-per-session warning
PYEOF
        # Capture exit code (set -e is not active in this scope; || true prevents abort)
        local _sync_exit=$?
        [ "$_sync_exit" -ne 0 ] && _otel_warn_once "$endpoint" || true
    else
        # Fire-and-forget (existing behavior for non-critical spans).
        # On POST failure, Python writes the fail-signal file so the parent
        # process can issue the once-per-session warning without waiting.
        local _b64_fail_signal
        _b64_fail_signal=$(b64enc "$_emit_fail_signal")
        (
            python3 - "${extra_headers[@]+"${extra_headers[@]}"}" <<PYEOF 2>/dev/null
import json, urllib.request, base64, sys, os

span_name = base64.b64decode("$b64_name").decode()
trace_id  = base64.b64decode("$b64_tid").decode()
span_id   = base64.b64decode("$b64_sid").decode()
psid      = base64.b64decode("$b64_psid").decode()
endpoint  = base64.b64decode("$b64_ep").decode()
start_ns  = $start_ns
end_ns    = $end_ns
attrs_raw = json.loads(base64.b64decode("$b64_attrs").decode())

# Build OTLP attributes — emit workflow.round as intValue, rest as stringValue
attributes = []
for k, v in attrs_raw.items():
    if k == "workflow.round":
        try:
            attributes.append({"key": k, "value": {"intValue": int(v)}})
        except (ValueError, TypeError):
            attributes.append({"key": k, "value": {"stringValue": str(v)}})
    else:
        attributes.append({"key": k, "value": {"stringValue": str(v)}})
# Cloud-run correlation: stamp arth.run_id as a span attr (present only in the cloud
# sandbox; empty in terminal → not emitted, so terminal spans are unchanged).
import os as _os
_arth_rid = _os.environ.get("ARTH_RUN_ID_ATTR", "")
if _arth_rid:
    attributes.append({"key": "arth.run_id", "value": {"stringValue": _arth_rid}})

span_obj = {
    "traceId":            trace_id,
    "spanId":             span_id,
    "name":               span_name,
    "kind":               1,
    "startTimeUnixNano":  str(start_ns),
    "endTimeUnixNano":    str(end_ns),
    "attributes":         attributes,
    "status":             {"code": $status_code} if $status_code != 2 else {"code": 2, "message": attrs_raw.get("error", attrs_raw.get("error.message", "error"))}
}
if psid:
    span_obj["parentSpanId"] = psid

payload = {
    "resourceSpans": [{
        "resource": {
            "attributes": [
                {"key": "service.name",    "value": {"stringValue": "claude-agents"}},
                {"key": "service.version", "value": {"stringValue": "1.0.0"}},
                {"key": "session.id",      "value": {"stringValue": base64.b64decode("$b64_sess").decode()}},
                {"key": "project.cwd",     "value": {"stringValue": base64.b64decode("$b64_pd").decode()}},
                {"key": "project.name",    "value": {"stringValue": base64.b64decode("$b64_pn").decode()}}
            ] + ([{"key": "project.git_remote", "value": {"stringValue": base64.b64decode("$b64_gr").decode()}}] if "$b64_gr" else [])
              + ([{"key": "arth.group_id",      "value": {"stringValue": base64.b64decode("$b64_gid").decode()}}] if "$b64_gid" else [])
              + ([{"key": "git.remote.slug",    "value": {"stringValue": base64.b64decode("$b64_gr").decode()}}] if "$b64_gr" else [])
              + ([{"key": "arth.org",           "value": {"stringValue": base64.b64decode("$b64_gr").decode().split("/", 1)[0]}}] if "$b64_gr" else [])
              + ([{"key": "arth.observe_only", "value": {"stringValue": "true"}}] if os.environ.get("OTEL_OBSERVE_ONLY") == "true" else [])
        },
        "scopeSpans": [{
            "scope": {"name": "claude-agents.hooks"},
            "spans": [span_obj]
        }]
    }]
}

# Parse extra headers from argv (pairs: -H, "key: val")
extra_hdrs = {}
args = sys.argv[1:]
i = 0
while i < len(args) - 1:
    if args[i] == "-H":
        k, _, v = args[i+1].partition(": ")
        extra_hdrs[k] = v
        i += 2
    else:
        i += 1

headers = {"Content-Type": "application/json"}
headers.update(extra_hdrs)

req = urllib.request.Request(
    endpoint + "/v1/traces",
    data=json.dumps(payload).encode(),
    headers=headers,
    method="POST"
)
try:
    urllib.request.urlopen(req, timeout=0.5)
except Exception:
    # Write fail-signal file — parent bash reads it to emit once-per-session warning
    try:
        fail_path = base64.b64decode("$_b64_fail_signal").decode()
        os.makedirs(os.path.dirname(fail_path) or ".", exist_ok=True)
        open(fail_path, "a").close()
    except Exception:
        pass
PYEOF
        ) & disown 2>/dev/null || true
    fi

    # Fix #1 (defense-in-depth): every 10 events, trigger a background batch
    # flush of spans.jsonl. If live per-event emissions dropped any, this
    # recovers them mid-session without blocking the hook. Final flush at
    # SessionEnd is the last-chance safety net.
    local counter_file="$SESSION_DIR/flush_counter"
    local count=1
    if [ -f "$counter_file" ]; then
        count=$(cat "$counter_file" 2>/dev/null || echo 1)
        count=$((count + 1))
    fi
    echo "$count" > "$counter_file" 2>/dev/null || true

    if [ $((count % 10)) -eq 0 ] && [ -f "$SPANS_FILE" ] && [ -n "$OTEL_ENDPOINT" ]; then
        local flush_ep="$OTEL_ENDPOINT"
        local flush_hdrs="$OTEL_HEADERS"
        local flush_file="$SPANS_FILE"
        local flush_pd flush_pn flush_gr flush_gid
        flush_pd=$(read_project_dir)
        flush_pn=$(basename "$flush_pd" 2>/dev/null || echo "")
        flush_gr=$(read_git_remote)
        flush_gid=$(read_group_id)
        (
            python3 - "$flush_file" "$flush_ep" "$flush_hdrs" "$SESSION_ID" "$flush_pd" "$flush_pn" "$flush_gr" "$flush_gid" <<'FLUSHPY' 2>/dev/null
import json, sys, urllib.request, os
spans_file, ep, hdrs_raw = sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else ''
session_id = sys.argv[4] if len(sys.argv) > 4 else ''
project_cwd = sys.argv[5] if len(sys.argv) > 5 else ''
project_name = sys.argv[6] if len(sys.argv) > 6 else ''
git_remote = sys.argv[7] if len(sys.argv) > 7 else ''
group_id = sys.argv[8] if len(sys.argv) > 8 else ''
try:
    with open(spans_file) as f:
        lines = [l.strip() for l in f if l.strip()]
except Exception:
    sys.exit(0)
if not lines:
    sys.exit(0)
spans = []
for l in lines:
    try:
        r = json.loads(l)
    except Exception:
        continue
    attrs = r.get('attrs', {}) or {}
    oa = []
    for k, v in attrs.items():
        if k == 'workflow.round':
            try:
                oa.append({"key": k, "value": {"intValue": int(v)}})
                continue
            except (ValueError, TypeError):
                pass
        oa.append({"key": k, "value": {"stringValue": str(v)}})
    span_obj = {
        "traceId": r.get('trace_id',''), "spanId": r.get('span_id',''),
        "name": r.get('name',''), "kind": 1,
        "startTimeUnixNano": str(r.get('start_ns',0)),
        "endTimeUnixNano": str(r.get('end_ns', r.get('start_ns',0))),
        "attributes": oa, "status": {"code": 1},
    }
    psid = r.get('parent_span_id', '')
    if psid:
        span_obj["parentSpanId"] = psid
    spans.append(span_obj)
if not spans:
    sys.exit(0)
headers = {"Content-Type": "application/json"}
if hdrs_raw:
    for p in hdrs_raw.split(','):
        if '=' in p:
            k, v = p.split('=', 1); headers[k.strip()] = v.strip()
# Chunk at 200, POST each chunk
for i in range(0, len(spans), 200):
    batch = spans[i:i+200]
    _obs_attrs = [{"key": "arth.observe_only", "value": {"stringValue": "true"}}] if os.environ.get("OTEL_OBSERVE_ONLY") == "true" else []
    payload = {"resourceSpans":[{
        "resource":{"attributes":[
            {"key":"service.name","value":{"stringValue":"claude-agents"}},
            {"key":"session.id","value":{"stringValue":session_id}},
            {"key":"project.cwd","value":{"stringValue":project_cwd}},
            {"key":"project.name","value":{"stringValue":project_name}},
            {"key":"batch.source","value":{"stringValue":"periodic-flush"}},
        ] + ([{"key":"project.git_remote","value":{"stringValue":git_remote}}] if git_remote else [])
          + ([{"key":"arth.group_id","value":{"stringValue":group_id}}] if group_id else [])
          + ([{"key":"git.remote.slug","value":{"stringValue":git_remote}}] if git_remote else [])
          + ([{"key":"arth.org","value":{"stringValue":git_remote.split("/", 1)[0]}}] if git_remote else [])
          + _obs_attrs},
        "scopeSpans":[{"scope":{"name":"claude-agents.hooks"},"spans":batch}]
    }]}
    try:
        req = urllib.request.Request(ep + "/v1/traces",
            data=json.dumps(payload).encode(),
            headers=headers, method="POST")
        urllib.request.urlopen(req, timeout=5)
    except Exception:
        pass
FLUSHPY
        ) & disown 2>/dev/null || true
    fi
}

# ============================================================================
# Event handlers
# ============================================================================

handle_session_start() {
    mkdir -p "$SESSION_DIR" || exit 0

    # Fix #4: No pre-ping. We unconditionally mark the endpoint "ok" — if it's
    # actually unreachable, individual emit_span POSTs will silently fail and
    # spans.jsonl keeps the data on disk for batch flush / backfill to recover.
    # This removes the noisy empty-body POST and eliminates the failure mode
    # where a one-time ping glitch silences an entire session.
    touch "$ENDPOINT_OK_FILE" 2>/dev/null || true

    # Phase 3 (#182) — W3C TRACEPARENT propagation, gated.
    # If OTEL_TRACEPARENT_INHERIT=1 AND TRACEPARENT env is a valid W3C header,
    # adopt its trace_id and parent span_id so the session.start span attaches
    # to an upstream trace. Default (flag unset/0) — generate fresh IDs as
    # before. This block is a no-op when the flag is off.
    local parent_span_id="" tp_inherited="0"
    local tp_parsed
    tp_parsed=$(parse_traceparent)
    local tp_trace_id tp_parent
    tp_trace_id=$(printf '%s\n' "$tp_parsed" | sed -n '1p')
    tp_parent=$(printf '%s\n' "$tp_parsed" | sed -n '2p')

    # Pre-generate candidate IDs — used only if we win the race / no prior root
    local trace_id span_id start_ns
    local cand_trace cand_span
    cand_trace=$(gen_trace_id)
    cand_span=$(gen_span_id)
    start_ns=$(now_ns)

    # Extract project_dir safely
    local project_dir
    project_dir=$(echo "$INPUT" | python3 -c "
import json, sys
try:
    d = json.load(sys.stdin)
    print(d.get('cwd', '') or d.get('project_dir', ''))
except:
    print('')
" 2>/dev/null || echo "")

    # F1/F2 identity — computed ONCE here and cached in the root file so the
    # per-event path never spawns git/jq (read_git_remote / read_group_id are
    # root-file cache reads only). Empty when unresolvable → attrs omitted (F8).
    local git_remote group_id
    git_remote=$(derive_git_remote "$project_dir")
    group_id=$(derive_group_id "$project_dir")

    # Atomic adopt-or-write under flock. Closes the TOCTOU race between the
    # bash `[ -f $ROOT_FILE ]` test and the actual write that allowed
    # InstructionsLoaded's lazy-init (running in parallel) to be overwritten
    # — orphaning IL spans on a different trace_id than session.start.
    #
    # Decision tree (held under exclusive flock on ROOT_FILE):
    #   1. TRACEPARENT inheritance requested → write inherited trace, authoritative
    #   2. Root exists with valid trace_id  → ADOPT (don't overwrite)
    #   3. Otherwise                        → write our candidate trace
    #
    # Stdout: <trace_id>\t<span_id>\t<tp_inherited 0/1>
    local b64_cand_tid b64_cand_sid b64_sess b64_pd b64_tp_tid b64_tp_parent b64_gr b64_gid
    b64_cand_tid=$(b64enc "$cand_trace")
    b64_cand_sid=$(b64enc "$cand_span")
    b64_sess=$(b64enc "$SESSION_ID")
    b64_pd=$(b64enc "$project_dir")
    b64_tp_tid=$(b64enc "$tp_trace_id")
    b64_tp_parent=$(b64enc "$tp_parent")
    b64_gr=$(b64enc "$git_remote")
    b64_gid=$(b64enc "$group_id")
    local _decision
    _decision=$(B64_CAND_TID="$b64_cand_tid" B64_CAND_SID="$b64_cand_sid" \
                B64_SESS="$b64_sess" B64_PD="$b64_pd" \
                B64_TP_TID="$b64_tp_tid" B64_TP_PARENT="$b64_tp_parent" \
                B64_GR="$b64_gr" B64_GID="$b64_gid" \
                python3 - "$ROOT_FILE" "$start_ns" <<'PYEOF' 2>/dev/null
import json, base64, fcntl, os, sys
root_file = sys.argv[1]
start_ns  = int(sys.argv[2])

def _dec(name):
    raw = os.environ.get(name, '')
    return base64.b64decode(raw).decode() if raw else ''

cand_tid    = _dec('B64_CAND_TID')
cand_sid    = _dec('B64_CAND_SID')
session_id  = _dec('B64_SESS')
project_dir = _dec('B64_PD')
tp_tid      = _dec('B64_TP_TID')
tp_parent   = _dec('B64_TP_PARENT')
git_remote  = _dec('B64_GR')
group_id    = _dec('B64_GID')

os.makedirs(os.path.dirname(root_file), exist_ok=True)
fd = os.open(root_file, os.O_RDWR | os.O_CREAT, 0o644)
try:
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        raw = os.read(fd, 8192).decode('utf-8', errors='replace')
        existing = json.loads(raw) if raw.strip() else {}
    except Exception:
        existing = {}

    existing_tid = existing.get('trace_id', '') if isinstance(existing, dict) else ''
    if existing_tid == '0' * 32:
        existing_tid = ''

    tp_inherited = bool(tp_tid and tp_parent)
    # #513: a root already exported for this session (resume / second
    # SessionStart) is re-emitted immediately as before; otherwise the new
    # root stays pending until the first substantive event.
    prior_emitted = bool(isinstance(existing, dict) and existing.get('root_emitted'))

    if tp_inherited:
        # TRACEPARENT inheritance is authoritative — overwrite any prior root.
        final_tid, final_sid = tp_tid, cand_sid
        record = {
            'trace_id':              final_tid,
            'span_id':                final_sid,
            'start_ns':               start_ns,
            'session_id':             session_id,
            'project_dir':            project_dir,
            'parent_span_id':         tp_parent,
            'traceparent_inherited':  True,
        }
    elif existing_tid:
        # Adopt prior lazy-init / earlier SessionStart trace_id. Refresh
        # metadata (start_ns, project_dir, span_id) so this SessionStart owns
        # the root span, but keep the trace_id so IL/etc. spans stay grouped.
        final_tid, final_sid = existing_tid, cand_sid
        record = dict(existing) if isinstance(existing, dict) else {}
        record.update({
            'trace_id':    final_tid,
            'span_id':     final_sid,
            'start_ns':    start_ns,
            'session_id':  session_id,
            'project_dir': project_dir,
        })
        record.pop('lazy_initialized', None)
    else:
        final_tid, final_sid = cand_tid, cand_sid
        record = {
            'trace_id':    final_tid,
            'span_id':     final_sid,
            'start_ns':    start_ns,
            'session_id':  session_id,
            'project_dir': project_dir,
        }

    # F1/F2 identity cache — key present only when resolvable, so payload
    # builders can omit the attrs entirely (F8: byte-identical when absent).
    if git_remote:
        record['git_remote'] = git_remote
    else:
        record.pop('git_remote', None)
    if group_id:
        record['group_id'] = group_id
    else:
        record.pop('group_id', None)
    if prior_emitted:
        record['root_emitted'] = True
        record.pop('root_pending', None)

    os.lseek(fd, 0, 0)
    os.ftruncate(fd, 0)
    os.write(fd, json.dumps(record).encode())

    sys.stdout.write(f"{final_tid}\t{final_sid}\t{'1' if tp_inherited else '0'}\t{'1' if prior_emitted else '0'}\n")
finally:
    try: fcntl.flock(fd, fcntl.LOCK_UN)
    except Exception: pass
    os.close(fd)
PYEOF
)

    trace_id=$(printf '%s' "$_decision" | awk -F'\t' '{print $1}')
    span_id=$(printf  '%s' "$_decision" | awk -F'\t' '{print $2}')
    tp_inherited=$(printf '%s' "$_decision" | awk -F'\t' '{print $3}')
    local prior_emitted
    prior_emitted=$(printf '%s' "$_decision" | awk -F'\t' '{print $4}')
    if [ -z "$trace_id" ]; then trace_id="$cand_trace"; fi
    if [ -z "$span_id" ];  then span_id="$cand_span";  fi
    if [ "$tp_inherited" = "1" ]; then
        parent_span_id="$tp_parent"
    fi

    # Re-encode for downstream attr-building blocks below.
    local b64_tid b64_sid b64_parent
    b64_tid=$(b64enc "$trace_id")
    b64_sid=$(b64enc "$span_id")
    b64_parent=$(b64enc "$parent_span_id")

    # Build attrs safely
    local attrs
    attrs=$(python3 - "$tp_inherited" <<PYEOF 2>/dev/null || echo '{"event.type":"SessionStart"}'
import json, base64, sys
tp_inh = sys.argv[1] == "1"
parent = base64.b64decode("$b64_parent").decode()
d = {
    'session.id':          base64.b64decode("$b64_sess").decode(),
    'session.root_id':     base64.b64decode("$b64_tid").decode(),
    'session.project_dir': base64.b64decode("$b64_pd").decode(),
    'event.type':          'SessionStart',
}
# Phase 3 (#182) — record TRACEPARENT inheritance on the root span so
# downstream consumers can distinguish inherited vs locally-generated traces.
if tp_inh and parent:
    d['session.parent_span_id']      = parent
    d['session.traceparent_inherited'] = 'true'
print(json.dumps(d))
PYEOF
)
    # session.start is the root span — its parent is only set when TRACEPARENT is inherited.
    # #513: defer the export. Record everything needed to emit it later with the
    # TRUE launch timestamp; emit_root_if_pending() sends it on the first
    # substantive event. A resumed session whose root was already exported
    # re-emits immediately (previous behavior).
    # Kill switch (N4): ARTH_OTEL_EAGER_EXPORT=1 restores pre-#513 eager root
    # emission exactly — the root is never marked pending, so the pending.jsonl
    # buffering below never engages either. Test escape hatch + field off-switch.
    if [ "$prior_emitted" = "1" ] || [ "${ARTH_OTEL_EAGER_EXPORT:-}" = "1" ]; then
        emit_span "session.start" "$trace_id" "$span_id" "$start_ns" "$start_ns" "$attrs" "1" "0" "$parent_span_id"
    else
        local b64_root_attrs
        b64_root_attrs=$(b64enc "$attrs")
        B64_ROOT_ATTRS="$b64_root_attrs" B64_ROOT_PARENT="$b64_parent" \
        python3 - "$ROOT_FILE" <<'PYEOF' 2>/dev/null || true
import json, base64, fcntl, os, sys
root_file = sys.argv[1]
def _dec(name):
    raw = os.environ.get(name, '')
    return base64.b64decode(raw).decode() if raw else ''
try:
    attrs = json.loads(_dec('B64_ROOT_ATTRS') or '{}')
except Exception:
    attrs = {'event.type': 'SessionStart'}
parent = _dec('B64_ROOT_PARENT')
fd = os.open(root_file, os.O_RDWR | os.O_CREAT, 0o644)
try:
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        raw = os.read(fd, 65536).decode('utf-8', errors='replace')
        d = json.loads(raw) if raw.strip() else {}
    except Exception:
        d = {}
    if not isinstance(d, dict):
        d = {}
    # Never regress a root that a racing substantive event already exported.
    if not d.get('root_emitted'):
        d['root_pending'] = True
        d['root_attrs'] = attrs
        if parent:
            d['root_parent_span_id'] = parent
        else:
            d.pop('root_parent_span_id', None)
        os.lseek(fd, 0, 0)
        os.ftruncate(fd, 0)
        os.write(fd, json.dumps(d).encode())
finally:
    try: fcntl.flock(fd, fcntl.LOCK_UN)
    except Exception: pass
    os.close(fd)
PYEOF
    fi
}

handle_user_prompt_submit() {
    local trace_id span_id now
    trace_id=$(read_trace_id)
    span_id=$(gen_span_id)
    now=$(now_ns)

    # Extract prompt and skill safely via python3
    local b64_prompt b64_skill b64_sess b64_tid
    b64_sess=$(b64enc "$SESSION_ID")
    b64_tid=$(b64enc "$trace_id")

    local parsed
    parsed=$(echo "$INPUT" | python3 -c "
import json, sys, re, base64
try:
    d = json.load(sys.stdin)
    p = str(d.get('prompt', '') or '')
    # Match plugin-namespaced commands (/prime:autopilot, /slack:standup) and bare (/onboard).
    # Group 1 = optional plugin namespace (before ':'), group 2 = bare skill name.
    # skill.name is ALWAYS the bare skill (group 2) — EC-11: no existing aggregate re-keys.
    m = re.match(r'^\s*/(?:([a-z][a-z-]*):)?([a-z][a-z-]*)', p)
    namespace = m.group(1) if m and m.group(1) else ''
    skill     = m.group(2) if m else ''
    # Claude Code built-in COMMANDS are NOT skills (unlike bundled skills such as
    # code-review/debug). Treating one as a skill (e.g. /plugin) persists it into
    # skill.current.json and stamps skill.name on every later tool span until a
    # Skill PostToolUse that never comes, so plain conversation gets mislabeled for
    # the rest of the session (issue 169). Reset to no-skill so the prompt is
    # classified command, not skill.
    # NOTE: this set deliberately EXCLUDES bundled skills (code-review, debug,
    # deep-research, loop, batch, run, verify, simplify) which stay skills.
    cc_builtin_commands = {
        'plugin','config','settings','model','help','clear','reset','new','mcp',
        'agents','memory','status','doctor','login','logout','cost','usage','stats',
        'resume','continue','compact','context','export','theme','color','hooks',
        'permissions','allowed-tools','ide','terminal-setup','release-notes','bug',
        'feedback','share','add-dir','upgrade','vim','copy','diff','exit','quit',
        'fork','branch','cd','focus','recap','rewind','checkpoint','undo',
        'reload-plugins','reload-skills','statusline','keybindings','sandbox',
        'privacy-settings',
    }
    if namespace == '' and skill in cc_builtin_commands:
        skill = ''
    teaser = p[:120]
    full_prompt = p[:2000]
    # Classify prompt type
    if skill:
        prompt_type = 'skill'
    elif p.strip().startswith('/'):
        prompt_type = 'command'
    else:
        prompt_type = 'freeform'
    print(base64.b64encode(teaser.encode()).decode())
    print(base64.b64encode(skill.encode()).decode())
    print(base64.b64encode(full_prompt.encode()).decode())
    print(base64.b64encode(prompt_type.encode()).decode())
    print(base64.b64encode(namespace.encode()).decode())
except:
    print('')
    print('')
    print('')
    print('')
    print('')
" 2>/dev/null || printf '\n\n\n\n')

    b64_prompt=$(echo "$parsed" | sed -n '1p')
    b64_skill=$(echo "$parsed" | sed -n '2p')
    local b64_full_prompt b64_prompt_type b64_ns
    b64_full_prompt=$(echo "$parsed" | sed -n '3p')
    b64_prompt_type=$(echo "$parsed" | sed -n '4p')
    b64_ns=$(echo "$parsed" | sed -n '5p')

    # Detect if mid-workflow (active agent spans exist)
    local prompt_context="standalone"
    if ls "$SESSION_DIR"/agent.*.json >/dev/null 2>&1; then
        prompt_context="mid-workflow"
    fi
    local b64_context
    b64_context=$(b64enc "$prompt_context")

    local attrs
    attrs=$(python3 - "$ROOT_FILE" <<PYEOF 2>/dev/null || echo '{"event.type":"UserPromptSubmit"}'
import json, base64, os, sys
d = {
    'session.id':         base64.b64decode("$b64_sess").decode(),
    'session.root_id':    base64.b64decode("$b64_tid").decode(),
    'event.type':         'UserPromptSubmit',
    'user.prompt_teaser': base64.b64decode("$b64_prompt").decode() if "$b64_prompt" else '',
    'user.prompt_full':   base64.b64decode("$b64_full_prompt").decode() if "$b64_full_prompt" else '',
    'prompt.type':        base64.b64decode("$b64_prompt_type").decode() if "$b64_prompt_type" else 'freeform',
    'prompt.context':     base64.b64decode("$b64_context").decode() if "$b64_context" else 'standalone',
}
skill = base64.b64decode("$b64_skill").decode() if "$b64_skill" else ''
if skill:
    d['skill.name'] = skill
    ns  = base64.b64decode("$b64_ns").decode() if "$b64_ns" else ''
    qual = (ns + ':' + skill) if ns else skill
    d['primitive.namespace']      = ns
    d['primitive.qualified_name'] = qual
    # Registry owner lookup: source=portable->TK, source=project->UC.
    # UC wins on collision (project entry takes precedence over portable).
    # If skill not in registry, omit primitive.owner entirely.
    owner = None
    root_file = sys.argv[1] if len(sys.argv) > 1 else ''
    try:
        project_dir = ''
        if root_file:
            with open(root_file) as _rf:
                _rd = json.load(_rf)
            project_dir = _rd.get('project_dir', '')
        reg_candidates = []
        if project_dir:
            reg_candidates.append(os.path.join(project_dir, '.claude', 'registry.json'))
        reg_candidates.append(os.path.join(os.path.dirname(root_file) if root_file else '', '..', 'registry.json'))
        reg_candidates.append('.claude/registry.json')
        for reg_path in reg_candidates:
            if reg_path and os.path.isfile(reg_path):
                with open(reg_path) as _rf2:
                    reg = json.load(_rf2)
                entries = reg.get('entries', [])
                portable_match = None
                project_match  = None
                for e in entries:
                    if e.get('name') == skill and e.get('type') == 'skill':
                        src = e.get('source', '')
                        if src == 'project':
                            project_match = 'UC'
                        elif src == 'portable':
                            portable_match = 'TK'
                # UC wins on collision
                if project_match:
                    owner = project_match
                elif portable_match:
                    owner = portable_match
                break
    except Exception:
        pass
    # CC-builtin slash commands (mirrors @arth/shared cc-builtins.ts CC_BUILTIN_SKILLS).
    # A Claude-native command invoked WITH a namespace (e.g. /x:code-review) must stay
    # CC, not get over-claimed as 3P by the namespace fallback below. We leave owner=None
    # for these — the engine classifier resolves them to CC via its cc-builtins tier
    # (which runs before its own namespace->3P tier).
    cc_builtin_skills = {
        'code-review', 'security-review', 'review', 'init', 'loop', 'schedule',
        'run', 'verify', 'deep-research', 'general-purpose', 'explore', 'plan',
        'code', 'debug', 'test', 'refactor', 'document', 'explain',
    }
    # Namespace->3P fallback (#135): a plugin-namespaced skill that is neither portable
    # (TK) nor project (UC) nor a CC-native command is an installed third-party
    # marketplace plugin (e.g. gstack:foo) -> 3P. Bare unknown names stay unattributed
    # (no owner). The toolkit's OWN namespaced skills resolve via the registry above
    # (bare-name match), so they never fall to this branch.
    if owner is None and ns and skill not in cc_builtin_skills:
        owner = '3P'
    if owner:
        d['primitive.owner'] = owner
print(json.dumps(d))
PYEOF
)
    local root_span_id
    root_span_id=$(read_root_span_id)
    emit_span "user.prompt" "$trace_id" "$span_id" "$now" "$now" "$attrs" "1" "0" "$root_span_id"

    # Persist skill name for span-exit attribution (#284 — closes arth M4 segmenter dep)
    # The session.response (Stop) handler reads this to emit skill.name on the exit span
    # so the arth segmenter can detect skill-completion events deterministically.
    #
    # #303: when the prompt is genuinely freeform (no slash invocation), clear any
    # leftover skill state from a previous skill so subsequent tool spans aren't
    # falsely attributed. handle_stop no longer clears (multi-turn skills would
    # lose attribution mid-skill); user-prompt is the sole clearer.
    local current_skill
    current_skill=$(python3 -c "import base64; print(base64.b64decode('$b64_skill').decode())" 2>/dev/null || echo "")
    if [ "$OBSERVE" != "true" ]; then
        if [ -n "$current_skill" ]; then
            mkdir -p "$SESSION_DIR" 2>/dev/null
            # Decode namespace and owner from attrs (already computed above) to persist alongside skill
            local _prim_ns _prim_qual _prim_owner
            _prim_ns=$(python3 -c "import json,sys; a=json.loads(sys.argv[1]); print(a.get('primitive.namespace',''))" "$attrs" 2>/dev/null || echo "")
            _prim_qual=$(python3 -c "import json,sys; a=json.loads(sys.argv[1]); print(a.get('primitive.qualified_name',''))" "$attrs" 2>/dev/null || echo "")
            _prim_owner=$(python3 -c "import json,sys; a=json.loads(sys.argv[1]); print(a.get('primitive.owner',''))" "$attrs" 2>/dev/null || echo "")
            python3 -c "
import json, sys
skill, ns, qual, owner, now = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5]
d = {'skill_name': skill, 'start_ns': int(now), 'primitive_namespace': ns, 'primitive_qualified_name': qual}
if owner:
    d['primitive_owner'] = owner
print(json.dumps(d))
" "$current_skill" "$_prim_ns" "$_prim_qual" "$_prim_owner" "$now" > "$SESSION_DIR/skill.current.json" 2>/dev/null || true
            # Mark the skill as in-flight so subsequent freeform replies (AskUserQuestion
            # answers, "yes"/"1"/"just go") keep skill.name attribution instead of wiping
            # it. Cleared by the next slash command's overwrite or by an explicit Skill
            # PostToolUse. Without this, slash-invoked skills lose attribution after the
            # very first follow-up prompt — they don't trigger a Skill-tool PreToolUse.
            : > "$SESSION_DIR/skill.in_flight" 2>/dev/null || true
        else
            # Freeform prompt — clear leftover state from a previous skill so
            # subsequent tool calls aren't attributed to it. (#303)
            # #307: do NOT clear if a Skill is currently mid-execution. Skills are
            # multi-turn — they ask follow-up questions via AskUserQuestion and
            # accept freeform replies ("yes", "1", "qa commit"). Each reply would
            # otherwise wipe attribution mid-skill. handle_pre_tool_use writes
            # skill.in_flight on Skill PreToolUse; handle_post_tool_use removes it.
            if [ ! -f "$SESSION_DIR/skill.in_flight" ]; then
                [ -f "$SESSION_DIR/skill.current.json" ] && rm -f "$SESSION_DIR/skill.current.json" 2>/dev/null || true
            fi
        fi
    fi
}

handle_subagent_start() {
    local trace_id span_id start_ns
    trace_id=$(read_trace_id)
    span_id=$(gen_span_id)
    start_ns=$(now_ns)

    # Extract agent fields safely
    local parsed
    parsed=$(echo "$INPUT" | python3 -c "
import json, sys, re, base64
try:
    d = json.load(sys.stdin)
    agent_type = str(d.get('agent_type', '') or d.get('subagent_type', '') or 'unknown')
    agent_id   = str(d.get('agent_id', '') or str(abs(hash(str(d)))))
    agent_name = str(d.get('agent_name', '') or d.get('name', '') or agent_type or 'unknown')
    # Sanitize agent_id for safe filesystem use
    agent_id = re.sub(r'[^a-zA-Z0-9_-]', '', agent_id)[:64] or 'unknown'
    print(base64.b64encode(agent_type.encode()).decode())
    print(base64.b64encode(agent_id.encode()).decode())
    print(base64.b64encode(agent_name.encode()).decode())
except:
    print(base64.b64encode(b'unknown').decode())
    print(base64.b64encode(b'unknown').decode())
    print(base64.b64encode(b'unknown').decode())
" 2>/dev/null || printf '%s\n%s\n%s\n' "$(b64enc unknown)" "$(b64enc unknown)" "$(b64enc unknown)")

    local b64_type b64_id b64_name
    b64_type=$(echo "$parsed" | sed -n '1p')
    b64_id=$(echo "$parsed"   | sed -n '2p')
    b64_name=$(echo "$parsed" | sed -n '3p')

    local agent_id
    agent_id=$(python3 -c "import base64; print(base64.b64decode('$b64_id').decode())" 2>/dev/null || echo "unknown")
    # Sanitize again at shell level (belt and suspenders)
    agent_id=$(echo "$agent_id" | tr -cd 'a-zA-Z0-9_-' | head -c 64)
    [ -z "$agent_id" ] && agent_id="unknown"

    local agent_type
    agent_type=$(python3 -c "import base64; print(base64.b64decode('$b64_type').decode())" 2>/dev/null || echo "unknown")

    # Derive cost tier
    local cost_tier="unknown"
    case "$agent_type" in
        *opus*)   cost_tier="opus-60x" ;;
        *sonnet*) cost_tier="sonnet-10x" ;;
        *haiku*)  cost_tier="haiku-1x" ;;
    esac

    # If still unknown, try reading the agent definition file's model: frontmatter
    if [ "$cost_tier" = "unknown" ]; then
        local agent_def=""
        local short_name="${agent_type##*:}"
        for dir in "$HOME/.claude-agents/agents" "$HOME/.claude/agents" ".claude/agents"; do
            if [ -f "$dir/${agent_type}.md" ]; then
                agent_def="$dir/${agent_type}.md"
                break
            fi
            if [ -f "$dir/${short_name}.md" ]; then
                agent_def="$dir/${short_name}.md"
                break
            fi
        done
        if [ -n "$agent_def" ]; then
            local model_line
            model_line=$(head -20 "$agent_def" 2>/dev/null | grep -i "^model:" | head -1 || true)
            case "$model_line" in
                *opus*)   cost_tier="opus-60x" ;;
                *sonnet*) cost_tier="sonnet-10x" ;;
                *haiku*)  cost_tier="haiku-1x" ;;
            esac
        fi
    fi

    local b64_ct b64_sess b64_tid
    b64_ct=$(b64enc "$cost_tier")
    b64_sess=$(b64enc "$SESSION_ID")
    b64_tid=$(b64enc "$trace_id")

    # Save open span state via python3 (gated — observer mode skips state writes)
    local state_file="$SESSION_DIR/agent.${agent_id}.json"
    if [ "$OBSERVE" != "true" ]; then
        python3 - "$state_file" "$start_ns" <<PYEOF 2>/dev/null || true
import json, base64, sys
state_file = sys.argv[1]
start_ns   = int(sys.argv[2])
with open(state_file, 'w') as f:
    json.dump({
        'span_id':    '$span_id',
        'trace_id':   base64.b64decode("$b64_tid").decode(),
        'start_ns':   start_ns,
        'agent_type': base64.b64decode("$b64_type").decode(),
        'agent_id':   base64.b64decode("$b64_id").decode(),
        'agent_name': base64.b64decode("$b64_name").decode(),
        'cost_tier':  base64.b64decode("$b64_ct").decode(),
    }, f)
PYEOF
    fi

    # Inherit active skill (#301) — agent.start spans during a skill execution
    # should attribute to that skill instead of going to "unstructured".
    local current_skill=""
    if [ "$OBSERVE" != "true" ] && [ -f "$SESSION_DIR/skill.current.json" ]; then
        current_skill=$(python3 -c "import json; d=json.load(open('$SESSION_DIR/skill.current.json')); print(d.get('skill_name',''))" 2>/dev/null || echo "")
    fi
    local b64_skill_name
    b64_skill_name=$(b64enc "$current_skill")
    local b64_prim_ns="" b64_prim_qual="" b64_prim_owner=""
    if [ "$OBSERVE" != "true" ]; then read_skill_primitives; fi

    local attrs
    attrs=$(python3 - <<PYEOF 2>/dev/null || echo '{"event.type":"SubagentStart"}'
import json, base64
d = {
    'session.id':      base64.b64decode("$b64_sess").decode(),
    'session.root_id': base64.b64decode("$b64_tid").decode(),
    'event.type':      'SubagentStart',
    'agent.type':      base64.b64decode("$b64_type").decode(),
    'agent.id':        base64.b64decode("$b64_id").decode(),
    'agent.name':      base64.b64decode("$b64_name").decode(),
    'agent.cost_tier': base64.b64decode("$b64_ct").decode(),
    'agent.status':    'started',
}
skill_name = base64.b64decode("$b64_skill_name").decode() if "$b64_skill_name" else ''
if skill_name:
    d['skill.name'] = skill_name
    ns    = base64.b64decode("$b64_prim_ns").decode()    if "$b64_prim_ns"    else ''
    qual  = base64.b64decode("$b64_prim_qual").decode()  if "$b64_prim_qual"  else ''
    owner = base64.b64decode("$b64_prim_owner").decode() if "$b64_prim_owner" else ''
    if ns:                d['primitive.namespace']      = ns
    if qual:              d['primitive.qualified_name'] = qual
    if owner:             d['primitive.owner']          = owner
print(json.dumps(d))
PYEOF
)
    local root_span_id
    root_span_id=$(read_root_span_id)
    # Save agent.start's span_id into the state file so SubagentStop can use it as parent_span_id.
    # The state file was just written above; update it to add the start span_id field.
    local b64_root_sid b64_start_sid
    b64_root_sid=$(b64enc "$root_span_id")
    b64_start_sid=$(b64enc "$span_id")
    python3 - "$state_file" <<PYEOF 2>/dev/null || true
import json, base64, os
state_file = '$state_file'
root_sid  = base64.b64decode("$b64_root_sid").decode()
start_sid = base64.b64decode("$b64_start_sid").decode()
try:
    with open(state_file) as f:
        d = json.load(f)
    d['root_span_id']       = root_sid
    d['agent_start_span_id'] = start_sid
    with open(state_file, 'w') as f:
        json.dump(d, f)
except Exception:
    pass
PYEOF
    emit_span "agent.start" "$trace_id" "$span_id" "$start_ns" "$start_ns" "$attrs" "1" "0" "$root_span_id"
}

handle_subagent_stop() {
    local end_ns
    end_ns=$(now_ns)

    # Sanitize agent_id from stdin
    local agent_id
    agent_id=$(echo "$INPUT" | python3 -c "
import json, sys, re
try:
    d = json.load(sys.stdin)
    val = str(d.get('agent_id', '') or str(abs(hash(str(d)))))
    print(re.sub(r'[^a-zA-Z0-9_-]', '', val)[:64] or 'unknown')
except:
    print('unknown')
" 2>/dev/null || echo "unknown")
    agent_id=$(echo "$agent_id" | tr -cd 'a-zA-Z0-9_-' | head -c 64)
    [ -z "$agent_id" ] && agent_id="unknown"

    local state_file="$SESSION_DIR/agent.${agent_id}.json"
    # In observer mode, agent state files are never written — skip SubagentStop span.
    [ "$OBSERVE" = "true" ] && exit 0
    [ ! -f "$state_file" ] && exit 0

    # Read saved state
    local trace_id span_id start_ns b64_type b64_name b64_ct b64_tid b64_id
    trace_id=$(python3 -c "import json; d=json.load(open('$state_file')); print(d.get('trace_id',''))" 2>/dev/null || echo "")
    span_id=$(python3 -c "import json; d=json.load(open('$state_file')); print(d.get('span_id',''))" 2>/dev/null || gen_span_id)
    start_ns=$(python3 -c "import json; d=json.load(open('$state_file')); print(d.get('start_ns',0))" 2>/dev/null || echo "0")

    [ -z "$trace_id" ] && trace_id=$(read_trace_id)

    b64_type=$(python3 -c "import json,base64; d=json.load(open('$state_file')); print(base64.b64encode(d.get('agent_type','unknown').encode()).decode())" 2>/dev/null || b64enc "unknown")
    b64_name=$(python3 -c "import json,base64; d=json.load(open('$state_file')); print(base64.b64encode(d.get('agent_name','unknown').encode()).decode())" 2>/dev/null || b64enc "unknown")
    b64_ct=$(python3   -c "import json,base64; d=json.load(open('$state_file')); print(base64.b64encode(d.get('cost_tier','unknown').encode()).decode())"   2>/dev/null || b64enc "unknown")
    b64_id=$(b64enc "$agent_id")
    b64_tid=$(b64enc "$trace_id")
    local b64_sess
    b64_sess=$(b64enc "$SESSION_ID")

    local duration_ms=0
    if [ "$start_ns" != "0" ] && [ -n "$start_ns" ]; then
        duration_ms=$(python3 -c "print(int(($end_ns - $start_ns) / 1e6))" 2>/dev/null || echo "0")
    fi
    local b64_dur
    b64_dur=$(b64enc "$duration_ms")

    # Extract last_assistant_message (agent's final output) — truncate to 500 chars for teaser
    local b64_agent_output
    b64_agent_output=$(echo "$INPUT" | python3 -c "
import json, sys, base64
try:
    d = json.load(sys.stdin)
    msg = str(d.get('last_assistant_message', '') or '')[:500]
    print(base64.b64encode(msg.encode()).decode())
except:
    print(base64.b64encode(b'').decode())
" 2>/dev/null || b64enc "")

    # Inherit active skill (#301)
    local current_skill=""
    if [ -f "$SESSION_DIR/skill.current.json" ]; then
        current_skill=$(python3 -c "import json; d=json.load(open('$SESSION_DIR/skill.current.json')); print(d.get('skill_name',''))" 2>/dev/null || echo "")
    fi
    local b64_skill_name
    b64_skill_name=$(b64enc "$current_skill")
    local b64_prim_ns="" b64_prim_qual="" b64_prim_owner=""
    read_skill_primitives

    local attrs
    attrs=$(python3 - <<PYEOF 2>/dev/null || echo '{"event.type":"SubagentStop"}'
import json, base64
d = {
    'session.id':        base64.b64decode("$b64_sess").decode(),
    'session.root_id':   base64.b64decode("$b64_tid").decode(),
    'event.type':        'SubagentStop',
    'agent.type':        base64.b64decode("$b64_type").decode(),
    'agent.id':          base64.b64decode("$b64_id").decode(),
    'agent.name':        base64.b64decode("$b64_name").decode(),
    'agent.cost_tier':   base64.b64decode("$b64_ct").decode(),
    'agent.status':      'completed',
    'agent.duration_ms': base64.b64decode("$b64_dur").decode(),
    'agent.output_teaser': base64.b64decode("$b64_agent_output").decode(),
}
skill_name = base64.b64decode("$b64_skill_name").decode() if "$b64_skill_name" else ''
if skill_name:
    d['skill.name'] = skill_name
    ns    = base64.b64decode("$b64_prim_ns").decode()    if "$b64_prim_ns"    else ''
    qual  = base64.b64decode("$b64_prim_qual").decode()  if "$b64_prim_qual"  else ''
    owner = base64.b64decode("$b64_prim_owner").decode() if "$b64_prim_owner" else ''
    if ns:                d['primitive.namespace']      = ns
    if qual:              d['primitive.qualified_name'] = qual
    if owner:             d['primitive.owner']          = owner
print(json.dumps(d))
PYEOF
)
    # Read root_span_id saved by handle_subagent_start — propagate the same parent so
    # agent.stop has the same parent_span_id as agent.start (they share a span_id).
    local agent_parent_span_id
    agent_parent_span_id=$(python3 -c "import json; d=json.load(open('$state_file')); print(d.get('root_span_id',''))" 2>/dev/null || echo "")
    emit_span "agent.stop" "$trace_id" "$span_id" "$start_ns" "$end_ns" "$attrs" "1" "1" "$agent_parent_span_id"
    rm -f "$state_file" 2>/dev/null || true
}

handle_task_created() {
    local trace_id span_id now
    trace_id=$(read_trace_id)
    span_id=$(gen_span_id)
    now=$(now_ns)

    local parsed
    parsed=$(echo "$INPUT" | python3 -c "
import json, sys, base64
try:
    d = json.load(sys.stdin)
    subject = str(d.get('task_subject', '') or d.get('task', {}).get('subject', '') or d.get('subject', '') or '')
    task_id = str(d.get('task_id', '') or d.get('task', {}).get('id', '') or d.get('id', '') or '')
    print(base64.b64encode(subject.encode()).decode())
    print(base64.b64encode(task_id.encode()).decode())
except:
    print('')
    print('')
" 2>/dev/null || printf '\n')

    local b64_subj b64_tid_val b64_sess b64_tid
    b64_subj=$(echo "$parsed"    | sed -n '1p')
    b64_tid_val=$(echo "$parsed" | sed -n '2p')
    b64_sess=$(b64enc "$SESSION_ID")
    b64_tid=$(b64enc "$trace_id")

    # Inherit active skill (#301) — skipped in observer mode (no state files)
    local current_skill=""
    if [ "$OBSERVE" != "true" ] && [ -f "$SESSION_DIR/skill.current.json" ]; then
        current_skill=$(python3 -c "import json; d=json.load(open('$SESSION_DIR/skill.current.json')); print(d.get('skill_name',''))" 2>/dev/null || echo "")
    fi
    local b64_skill_name
    b64_skill_name=$(b64enc "$current_skill")
    local b64_prim_ns="" b64_prim_qual="" b64_prim_owner=""
    if [ "$OBSERVE" != "true" ]; then read_skill_primitives; fi

    local attrs
    attrs=$(python3 - <<PYEOF 2>/dev/null || echo '{"event.type":"TaskCreated"}'
import json, base64
d = {
    'session.id':      base64.b64decode("$b64_sess").decode(),
    'session.root_id': base64.b64decode("$b64_tid").decode(),
    'event.type':      'TaskCreated',
    'task.subject':    base64.b64decode("$b64_subj").decode()    if "$b64_subj"    else '',
    'task.id':         base64.b64decode("$b64_tid_val").decode() if "$b64_tid_val" else '',
    'task.status':     'created',
}
skill_name = base64.b64decode("$b64_skill_name").decode() if "$b64_skill_name" else ''
if skill_name:
    d['skill.name'] = skill_name
    ns    = base64.b64decode("$b64_prim_ns").decode()    if "$b64_prim_ns"    else ''
    qual  = base64.b64decode("$b64_prim_qual").decode()  if "$b64_prim_qual"  else ''
    owner = base64.b64decode("$b64_prim_owner").decode() if "$b64_prim_owner" else ''
    if ns:                d['primitive.namespace']      = ns
    if qual:              d['primitive.qualified_name'] = qual
    if owner:             d['primitive.owner']          = owner
print(json.dumps(d))
PYEOF
)
    local root_span_id
    root_span_id=$(read_root_span_id)
    emit_span "task.created" "$trace_id" "$span_id" "$now" "$now" "$attrs" "1" "0" "$root_span_id"
}

handle_task_completed() {
    local trace_id span_id now
    trace_id=$(read_trace_id)
    span_id=$(gen_span_id)
    now=$(now_ns)

    local parsed
    parsed=$(echo "$INPUT" | python3 -c "
import json, sys, base64
try:
    d = json.load(sys.stdin)
    subject = str(d.get('task_subject', '') or d.get('task', {}).get('subject', '') or d.get('subject', '') or '')
    task_id = str(d.get('task_id', '') or d.get('task', {}).get('id', '') or d.get('id', '') or '')
    print(base64.b64encode(subject.encode()).decode())
    print(base64.b64encode(task_id.encode()).decode())
except:
    print('')
    print('')
" 2>/dev/null || printf '\n')

    local b64_subj b64_tid_val b64_sess b64_tid
    b64_subj=$(echo "$parsed"    | sed -n '1p')
    b64_tid_val=$(echo "$parsed" | sed -n '2p')
    b64_sess=$(b64enc "$SESSION_ID")
    b64_tid=$(b64enc "$trace_id")

    # Inherit active skill (#301) — skipped in observer mode (no state files)
    local current_skill=""
    if [ "$OBSERVE" != "true" ] && [ -f "$SESSION_DIR/skill.current.json" ]; then
        current_skill=$(python3 -c "import json; d=json.load(open('$SESSION_DIR/skill.current.json')); print(d.get('skill_name',''))" 2>/dev/null || echo "")
    fi
    local b64_skill_name
    b64_skill_name=$(b64enc "$current_skill")
    local b64_prim_ns="" b64_prim_qual="" b64_prim_owner=""
    if [ "$OBSERVE" != "true" ]; then read_skill_primitives; fi

    local attrs
    attrs=$(python3 - <<PYEOF 2>/dev/null || echo '{"event.type":"TaskCompleted"}'
import json, base64
d = {
    'session.id':      base64.b64decode("$b64_sess").decode(),
    'session.root_id': base64.b64decode("$b64_tid").decode(),
    'event.type':      'TaskCompleted',
    'task.subject':    base64.b64decode("$b64_subj").decode()    if "$b64_subj"    else '',
    'task.id':         base64.b64decode("$b64_tid_val").decode() if "$b64_tid_val" else '',
    'task.status':     'completed',
}
skill_name = base64.b64decode("$b64_skill_name").decode() if "$b64_skill_name" else ''
if skill_name:
    d['skill.name'] = skill_name
    ns    = base64.b64decode("$b64_prim_ns").decode()    if "$b64_prim_ns"    else ''
    qual  = base64.b64decode("$b64_prim_qual").decode()  if "$b64_prim_qual"  else ''
    owner = base64.b64decode("$b64_prim_owner").decode() if "$b64_prim_owner" else ''
    if ns:                d['primitive.namespace']      = ns
    if qual:              d['primitive.qualified_name'] = qual
    if owner:             d['primitive.owner']          = owner
print(json.dumps(d))
PYEOF
)
    local root_span_id
    root_span_id=$(read_root_span_id)
    emit_span "task.completed" "$trace_id" "$span_id" "$now" "$now" "$attrs" "1" "0" "$root_span_id"
}

handle_stop() {
    local trace_id span_id now
    trace_id=$(read_trace_id)
    span_id=$(gen_span_id)
    now=$(now_ns)

    # Extract transcript_path from stdin JSON, then read last assistant message
    local b64_response b64_teaser b64_sess b64_tid
    local parsed_stop
    parsed_stop=$(echo "$INPUT" | python3 -c "
import json, sys, base64, os
try:
    d = json.load(sys.stdin)
    transcript = d.get('transcript_path', '')
    response = ''
    teaser = ''
    # Read last assistant message from transcript JSONL
    if transcript and os.path.isfile(transcript):
        lines = []
        with open(transcript, 'r') as f:
            # Read last 50 lines to find most recent assistant message
            all_lines = f.readlines()
            for line in reversed(all_lines[-50:]):
                try:
                    entry = json.loads(line.strip())
                    # Claude Code JSONL has type='assistant' for Claude's responses
                    if entry.get('type') == 'assistant' and entry.get('message', {}).get('content'):
                        content = entry['message']['content']
                        if isinstance(content, list):
                            # Extract text blocks
                            texts = [b.get('text','') for b in content if b.get('type') == 'text']
                            response = ' '.join(texts)[:2000]
                        elif isinstance(content, str):
                            response = content[:2000]
                        break
                except:
                    continue
    teaser = response[:120] if response else ''
    print(base64.b64encode(teaser.encode()).decode())
    print(base64.b64encode(response.encode()).decode())
except Exception:
    print(base64.b64encode(b'').decode())
    print(base64.b64encode(b'').decode())
" 2>/dev/null || printf '\n')

    b64_teaser=$(echo "$parsed_stop" | sed -n '1p')
    local b64_response
    b64_response=$(echo "$parsed_stop" | sed -n '2p')
    b64_sess=$(b64enc "$SESSION_ID")
    b64_tid=$(b64enc "$trace_id")

    # Read in-flight skill state written by handle_user_prompt_submit (#284)
    # Provides skill.name attribution on the span-exit event so consumers
    # (e.g. arth segmenter) can detect skill-completion deterministically.
    # Skipped in observer mode — no state files are written.
    local skill_state="$SESSION_DIR/skill.current.json"
    local current_skill="" skill_start_ns=""
    if [ "$OBSERVE" != "true" ] && [ -f "$skill_state" ]; then
        current_skill=$(python3 -c "import json; d=json.load(open('$skill_state')); print(d.get('skill_name',''))" 2>/dev/null || echo "")
        skill_start_ns=$(python3 -c "import json; d=json.load(open('$skill_state')); print(d.get('start_ns',''))" 2>/dev/null || echo "")
    fi
    local b64_skill_name b64_skill_dur
    b64_skill_name=$(b64enc "$current_skill")
    local skill_duration_ms=""
    if [ -n "$skill_start_ns" ] && [ "$skill_start_ns" != "0" ]; then
        skill_duration_ms=$(python3 -c "print(int(($now - $skill_start_ns) / 1e6))" 2>/dev/null || echo "")
    fi
    b64_skill_dur=$(b64enc "$skill_duration_ms")
    local b64_prim_ns="" b64_prim_qual="" b64_prim_owner=""
    if [ "$OBSERVE" != "true" ]; then read_skill_primitives; fi

    local attrs
    attrs=$(python3 - <<PYEOF 2>/dev/null || echo '{"event.type":"Stop"}'
import json, base64, re
response = base64.b64decode("$b64_response").decode() if "$b64_response" else ''
d = {
    'session.id':        base64.b64decode("$b64_sess").decode(),
    'session.root_id':   base64.b64decode("$b64_tid").decode(),
    'event.type':        'Stop',
    'output.teaser':     base64.b64decode("$b64_teaser").decode() if "$b64_teaser" else '',
    'output.response':   response,
}
skill_name = base64.b64decode("$b64_skill_name").decode() if "$b64_skill_name" else ''
if skill_name:
    d['skill.name'] = skill_name
    skill_dur = base64.b64decode("$b64_skill_dur").decode() if "$b64_skill_dur" else ''
    if skill_dur:
        d['skill.duration_ms'] = skill_dur
    ns    = base64.b64decode("$b64_prim_ns").decode()    if "$b64_prim_ns"    else ''
    qual  = base64.b64decode("$b64_prim_qual").decode()  if "$b64_prim_qual"  else ''
    owner = base64.b64decode("$b64_prim_owner").decode() if "$b64_prim_owner" else ''
    if ns:                d['primitive.namespace']      = ns
    if qual:              d['primitive.qualified_name'] = qual
    if owner:             d['primitive.owner']          = owner

# #285 — classify context-restart-advised responses for arth M5 segmenter.
# When the orchestrator advises restarting the session due to context pressure,
# emit prompt.classification=context_restart_advised so consumers can detect
# the boundary deterministically without parsing free-text responses themselves.
restart_patterns = [
    r"\bcontext (?:window )?(?:is )?(?:getting |nearly |almost )?full\b",
    r"\bcontext (?:limit|window) (?:is )?(?:approaching|nearing|near|reached)\b",
    r"\bapproaching (?:the )?context (?:limit|window)\b",
    r"\b(?:start|starting|begin|beginning|kick off) (?:a )?(?:fresh|new) (?:session|conversation|chat)\b",
    r"/clear[^a-zA-Z].{0,40}(?:start|begin|new|fresh|restart)",
    r"\b(?:restart|reload) Claude Code\b",
    r"\brun /compact\b",
    r"\bcompact (?:your |this |the )?context\b",
]
if response:
    text = response.lower()
    for p in restart_patterns:
        if re.search(p, text, re.IGNORECASE):
            d['prompt.classification'] = 'context_restart_advised'
            break
print(json.dumps(d))
PYEOF
)
    # tech_debt.* attrs enrichment — read from tech-debt-baseline.json written by /tech-debt
    # skill (within the last 24h). Enriched before emit_span so attrs appear on the Stop span.
    # The baseline file is written by the skill; this hook is read-only.
    local td_b64_attrs
    td_b64_attrs=$(python3 - "$ROOT_FILE" <<'TDPY' 2>/dev/null || echo ""
import json, sys, os, time, base64
root_file = sys.argv[1] if len(sys.argv) > 1 else ''
candidates = ['.claude/knowledge/shared/tech-debt-baseline.json']
try:
    with open(root_file) as rf:
        rd = json.load(rf)
    pd = rd.get('project_dir', '')
    if pd:
        candidates.append(os.path.join(pd, '.claude/knowledge/shared/tech-debt-baseline.json'))
except Exception:
    pass
for p in candidates:
    try:
        mtime = os.path.getmtime(p)
        if time.time() - mtime > 86400:
            continue  # stale — only emit same-session findings
        with open(p) as f:
            td = json.load(f)
        findings = td.get('findings', {})
        delta    = td.get('delta_vs_baseline', {})
        dims     = td.get('dimensions_run', [])
        extra = {
            'tech_debt.findings.critical':          str(findings.get('critical', '')),
            'tech_debt.findings.important':         str(findings.get('important', '')),
            'tech_debt.findings.suggestion':        str(findings.get('suggestion', '')),
            'tech_debt.scope':                      str(td.get('scope', '')),
            'tech_debt.dimensions_run':             ','.join(dims) if isinstance(dims, list) else str(dims),
            'tech_debt.baseline_existed':           str(td.get('baseline_existed', '')).lower(),
            'tech_debt.delta_vs_baseline.new':      str(delta.get('new', '')),
            'tech_debt.delta_vs_baseline.resolved': str(delta.get('resolved', '')),
            'tech_debt.invoked_by':                 str(td.get('invoked_by', '')),
        }
        print(base64.b64encode(json.dumps(extra).encode()).decode())
        break
    except Exception:
        continue
TDPY
)

    if [ -n "$td_b64_attrs" ]; then
        local b64_orig_attrs
        b64_orig_attrs=$(b64enc "$attrs")
        attrs=$(python3 - <<PYEOF 2>/dev/null || echo "$attrs"
import json, base64
orig_raw = base64.b64decode("$b64_orig_attrs").decode() if "$b64_orig_attrs" else '{}'
extra_raw = base64.b64decode("$td_b64_attrs").decode() if "$td_b64_attrs" else ''
try:
    d = json.loads(orig_raw)
except Exception:
    d = {}
if extra_raw:
    try:
        d.update(json.loads(extra_raw))
    except Exception:
        pass
print(json.dumps(d))
PYEOF
)
    fi

    local root_span_id
    root_span_id=$(read_root_span_id)
    emit_span "session.response" "$trace_id" "$span_id" "$now" "$now" "$attrs" "1" "0" "$root_span_id"

    # NOTE (#303): do NOT delete skill.current.json here. Stop fires after every
    # assistant turn, not only at skill completion. Multi-turn skills like
    # /implement, /fix, /qa would lose attribution after the first Stop.
    # State is now cleared by handle_user_prompt_submit when the user submits
    # a genuinely freeform (non-skill) prompt.
}

# === Tool Lifecycle Handlers (PreToolUse, PostToolUse) ===

handle_pre_tool_use() {
    local trace_id span_id now
    trace_id=$(read_trace_id)
    span_id=$(gen_span_id)
    now=$(now_ns)

    local parsed
    parsed=$(parse_tool_common)
    local b64_tool_name b64_input_summary
    b64_tool_name=$(echo "$parsed"     | sed -n '1p')
    b64_input_summary=$(echo "$parsed" | sed -n '2p')

    local b64_sess b64_tid
    b64_sess=$(b64enc "$SESSION_ID")
    b64_tid=$(b64enc "$trace_id")

    # #303: when CC dispatches a skill via the Skill tool (tool.name == "Skill"
    # with tool_input.skill = "<skill>"), write skill.current.json from the
    # tool input. This covers the case where the user typed the skill mid-prompt
    # (e.g., "yes use /fix #547") so the slash-at-start regex in
    # handle_user_prompt_submit didn't catch it.
    local tool_name_decoded
    tool_name_decoded=$(python3 -c "import base64; print(base64.b64decode('$b64_tool_name').decode())" 2>/dev/null || echo "")
    if [ "$OBSERVE" != "true" ] && [ "$tool_name_decoded" = "Skill" ]; then
        local invoked_skill
        invoked_skill=$(echo "$INPUT" | python3 -c "
import json, sys
try:
    d = json.load(sys.stdin)
    inp = d.get('tool_input', {}) or {}
    print(inp.get('skill', ''))
except: print('')
" 2>/dev/null || echo "")
        if [ -n "$invoked_skill" ]; then
            mkdir -p "$SESSION_DIR" 2>/dev/null
            # CC dispatches the Skill tool with the BARE name, so /prime:autopilot
            # arrives here as 'autopilot'. If skill.current.json already describes the
            # same skill WITH a namespace (written by handle_user_prompt_submit), preserve
            # it instead of clobbering namespace/qualified_name to bare — otherwise every
            # cost-bearing span after this dispatch loses provenance. Read BEFORE the output
            # redirect below truncates the file.
            local _ex_ns="" _ex_qual="" _ex_owner=""
            if [ -f "$SESSION_DIR/skill.current.json" ]; then
                local _ex_line
                _ex_line=$(python3 -c "
import json, sys
try:
    d = json.load(open(sys.argv[1]))
    if d.get('skill_name','') == sys.argv[2] and d.get('primitive_namespace',''):
        print(d.get('primitive_namespace',''))
        print(d.get('primitive_qualified_name',''))
        print(d.get('primitive_owner',''))
    else:
        print(''); print(''); print('')
except Exception:
    print(''); print(''); print('')
" "$SESSION_DIR/skill.current.json" "$invoked_skill" 2>/dev/null || printf '\n\n\n')
                _ex_ns=$(echo "$_ex_line"    | sed -n '1p')
                _ex_qual=$(echo "$_ex_line"  | sed -n '2p')
                _ex_owner=$(echo "$_ex_line" | sed -n '3p')
            fi
            # Skill tool dispatch: bare skill name; preserve in-flight namespace if present,
            # else registry owner lookup on the bare name.
            python3 - "$ROOT_FILE" "$invoked_skill" "$now" "$_ex_ns" "$_ex_qual" "$_ex_owner" <<'SKILLJSONPY' > "$SESSION_DIR/skill.current.json" 2>/dev/null || true
import json, sys, os
root_file = sys.argv[1] if len(sys.argv) > 1 else ''
skill     = sys.argv[2] if len(sys.argv) > 2 else ''
now_val   = int(sys.argv[3]) if len(sys.argv) > 3 else 0
ex_ns     = sys.argv[4] if len(sys.argv) > 4 else ''
ex_qual   = sys.argv[5] if len(sys.argv) > 5 else ''
ex_owner  = sys.argv[6] if len(sys.argv) > 6 else ''
# Preserve in-flight namespaced provenance for the same skill.
if ex_ns:
    namespace = ex_ns
    qual = ex_qual if ex_qual else skill
else:
    namespace = ''
    qual = skill  # no namespace in Skill-tool dispatch
owner = ex_owner if ex_owner else None
if owner is None:
  try:
    project_dir = ''
    if root_file:
        with open(root_file) as _rf:
            _rd = json.load(_rf)
        project_dir = _rd.get('project_dir', '')
    reg_candidates = []
    if project_dir:
        reg_candidates.append(os.path.join(project_dir, '.claude', 'registry.json'))
    reg_candidates.append('.claude/registry.json')
    for reg_path in reg_candidates:
        if reg_path and os.path.isfile(reg_path):
            with open(reg_path) as _rf2:
                reg = json.load(_rf2)
            entries = reg.get('entries', [])
            portable_match = None
            project_match  = None
            for e in entries:
                if e.get('name') == skill and e.get('type') == 'skill':
                    src = e.get('source', '')
                    if src == 'project':
                        project_match = 'UC'
                    elif src == 'portable':
                        portable_match = 'TK'
            if project_match:
                owner = project_match
            elif portable_match:
                owner = portable_match
            break
  except Exception:
    pass
d = {'skill_name': skill, 'start_ns': now_val, 'primitive_namespace': namespace, 'primitive_qualified_name': qual}
if owner:
    d['primitive_owner'] = owner
print(json.dumps(d))
SKILLJSONPY
        fi
    fi

    # #307: track Skill-tool execution bracket so handle_user_prompt_submit knows
    # whether a freeform reply is mid-skill (AskUserQuestion answer) vs. truly
    # post-skill. Touch a marker on every Skill PreToolUse — handle_post_tool_use
    # removes it when the Skill returns. Multi-turn skills accept freeform replies;
    # without this marker the freeform-clear branch wipes attribution mid-skill.
    # (Skipped in observer mode — no state files are written.)
    if [ "$OBSERVE" != "true" ] && [ "$tool_name_decoded" = "Skill" ]; then
        mkdir -p "$SESSION_DIR" 2>/dev/null
        : > "$SESSION_DIR/skill.in_flight" 2>/dev/null || true
    fi

    # Inherit active skill from skill.current.json (written by handle_user_prompt_submit
    # OR by the Skill-tool detection above). Skipped in observer mode.
    local current_skill=""
    if [ "$OBSERVE" != "true" ] && [ -f "$SESSION_DIR/skill.current.json" ]; then
        current_skill=$(python3 -c "import json; d=json.load(open('$SESSION_DIR/skill.current.json')); print(d.get('skill_name',''))" 2>/dev/null || echo "")
    fi
    local b64_skill_name
    b64_skill_name=$(b64enc "$current_skill")
    local b64_prim_ns="" b64_prim_qual="" b64_prim_owner=""
    if [ "$OBSERVE" != "true" ]; then read_skill_primitives; fi

    local attrs
    attrs=$(python3 - <<PYEOF 2>/dev/null || echo '{"event.type":"PreToolUse"}'
import json, base64
d = {
    'session.id':         base64.b64decode("$b64_sess").decode(),
    'session.root_id':    base64.b64decode("$b64_tid").decode(),
    'event.type':         'PreToolUse',
    'tool.name':          base64.b64decode("$b64_tool_name").decode()     if "$b64_tool_name"     else '',
    'tool.input_summary': base64.b64decode("$b64_input_summary").decode() if "$b64_input_summary" else '',
}
skill_name = base64.b64decode("$b64_skill_name").decode() if "$b64_skill_name" else ''
if skill_name:
    d['skill.name'] = skill_name
    ns    = base64.b64decode("$b64_prim_ns").decode()    if "$b64_prim_ns"    else ''
    qual  = base64.b64decode("$b64_prim_qual").decode()  if "$b64_prim_qual"  else ''
    owner = base64.b64decode("$b64_prim_owner").decode() if "$b64_prim_owner" else ''
    if ns:                d['primitive.namespace']      = ns
    if qual:              d['primitive.qualified_name'] = qual
    if owner:             d['primitive.owner']          = owner
print(json.dumps(d))
PYEOF
)
    local root_span_id
    root_span_id=$(read_root_span_id)
    emit_span "tool.pre_use" "$trace_id" "$span_id" "$now" "$now" "$attrs" "1" "0" "$root_span_id"

    # Save start timestamp and pre_use span_id for use by handle_post_tool_use.
    # Format: "<span_id>:<start_ns>" — span_id is used as parent_span_id on tool.use,
    # start_ns is used for duration calculation.
    # Use tool_name in filename to pair pre/post events for the same tool call.
    local tool_name_decoded
    tool_name_decoded=$(python3 -c "import base64; print(base64.b64decode('$b64_tool_name').decode())" 2>/dev/null || echo "unknown")
    # Sanitize for filesystem safety
    tool_name_decoded=$(echo "$tool_name_decoded" | tr -cd 'a-zA-Z0-9_-' | head -c 64)
    [ -z "$tool_name_decoded" ] && tool_name_decoded="unknown"
    printf '%s:%s' "$span_id" "$now" > "$SESSION_DIR/tool_start.${tool_name_decoded}.txt" 2>/dev/null || true
}

handle_post_tool_use() {
    local trace_id span_id now
    trace_id=$(read_trace_id)
    span_id=$(gen_span_id)
    now=$(now_ns)

    local parsed
    parsed=$(parse_tool_common)
    local b64_tool_name b64_input_summary
    b64_tool_name=$(echo "$parsed"     | sed -n '1p')
    b64_input_summary=$(echo "$parsed" | sed -n '2p')

    # Read saved start time and pre_use span_id from handle_pre_tool_use.
    # Format: "<pre_use_span_id>:<start_ns>" — see handle_pre_tool_use.
    # Matched by tool_name to handle concurrent tool calls correctly.
    local start_ns="$now" pre_use_span_id=""
    local tool_name_decoded
    tool_name_decoded=$(python3 -c "import base64; print(base64.b64decode('$b64_tool_name').decode())" 2>/dev/null || echo "unknown")
    tool_name_decoded=$(echo "$tool_name_decoded" | tr -cd 'a-zA-Z0-9_-' | head -c 64)
    [ -z "$tool_name_decoded" ] && tool_name_decoded="unknown"
    if [ -f "$SESSION_DIR/tool_start.${tool_name_decoded}.txt" ]; then
        local tool_start_raw
        tool_start_raw=$(cat "$SESSION_DIR/tool_start.${tool_name_decoded}.txt" 2>/dev/null || echo "")
        rm -f "$SESSION_DIR/tool_start.${tool_name_decoded}.txt" 2>/dev/null || true
        # Parse "<span_id>:<start_ns>" — fall back to treating whole value as start_ns
        # for backward compatibility with any pre-fix tool_start files.
        if [[ "$tool_start_raw" == *:* ]]; then
            pre_use_span_id="${tool_start_raw%%:*}"
            start_ns="${tool_start_raw#*:}"
        else
            start_ns="$tool_start_raw"
        fi
    fi
    # Fallback parent: if pre_use span_id not available, use root span
    if [ -z "$pre_use_span_id" ]; then
        pre_use_span_id=$(read_root_span_id)
    fi

    # #307: clear the Skill in-flight marker when a Skill PostToolUse fires.
    # After this point freeform user prompts are post-skill and may clear
    # skill.current.json safely.
    if [ "$tool_name_decoded" = "Skill" ]; then
        rm -f "$SESSION_DIR/skill.in_flight" 2>/dev/null || true
    fi

    local b64_output_summary
    b64_output_summary=$(echo "$INPUT" | python3 -c "
import json, sys, base64
try:
    d = json.load(sys.stdin)
    tool_response = d.get('tool_response', None)
    output_summary = ''
    if tool_response is not None:
        output_summary = (json.dumps(tool_response, ensure_ascii=False) if isinstance(tool_response, dict) else str(tool_response))[:1024]
    print(base64.b64encode(output_summary.encode()).decode())
except:
    print(base64.b64encode(b'').decode())
" 2>/dev/null || b64enc "")

    local b64_sess b64_tid
    b64_sess=$(b64enc "$SESSION_ID")
    b64_tid=$(b64enc "$trace_id")

    # Inherit active skill (see handle_pre_tool_use for rationale). Skipped in observer mode.
    local current_skill=""
    if [ "$OBSERVE" != "true" ] && [ -f "$SESSION_DIR/skill.current.json" ]; then
        current_skill=$(python3 -c "import json; d=json.load(open('$SESSION_DIR/skill.current.json')); print(d.get('skill_name',''))" 2>/dev/null || echo "")
    fi
    local b64_skill_name
    b64_skill_name=$(b64enc "$current_skill")
    local b64_prim_ns="" b64_prim_qual="" b64_prim_owner=""
    if [ "$OBSERVE" != "true" ]; then read_skill_primitives; fi

    local attrs
    attrs=$(python3 - <<PYEOF 2>/dev/null || echo '{"event.type":"PostToolUse"}'
import json, base64
d = {
    'session.id':          base64.b64decode("$b64_sess").decode(),
    'session.root_id':     base64.b64decode("$b64_tid").decode(),
    'event.type':          'PostToolUse',
    'tool.name':           base64.b64decode("$b64_tool_name").decode()      if "$b64_tool_name"      else '',
    'tool.input_summary':  base64.b64decode("$b64_input_summary").decode()  if "$b64_input_summary"  else '',
    'tool.output_summary': base64.b64decode("$b64_output_summary").decode() if "$b64_output_summary" else '',
}
skill_name = base64.b64decode("$b64_skill_name").decode() if "$b64_skill_name" else ''
if skill_name:
    d['skill.name'] = skill_name
    ns    = base64.b64decode("$b64_prim_ns").decode()    if "$b64_prim_ns"    else ''
    qual  = base64.b64decode("$b64_prim_qual").decode()  if "$b64_prim_qual"  else ''
    owner = base64.b64decode("$b64_prim_owner").decode() if "$b64_prim_owner" else ''
    if ns:                d['primitive.namespace']      = ns
    if qual:              d['primitive.qualified_name'] = qual
    if owner:             d['primitive.owner']          = owner
print(json.dumps(d))
PYEOF
)
    # tool.use is a child of tool.pre_use (same tool call) — use pre_use_span_id as parent
    emit_span "tool.use" "$trace_id" "$span_id" "$start_ns" "$now" "$attrs" "1" "0" "$pre_use_span_id"
}

# === Error Handlers (PostToolUseFailure, PermissionDenied, StopFailure) ===

handle_post_tool_use_failure() {
    local trace_id span_id now
    trace_id=$(read_trace_id)
    span_id=$(gen_span_id)
    now=$(now_ns)

    local parsed
    parsed=$(parse_tool_common)
    local b64_tool_name b64_input_summary
    b64_tool_name=$(echo "$parsed"     | sed -n '1p')
    b64_input_summary=$(echo "$parsed" | sed -n '2p')

    local b64_error b64_interrupt
    b64_error=$(echo "$INPUT" | python3 -c "
import json, sys, base64
try:
    d = json.load(sys.stdin)
    err = str(d.get('error', '') or d.get('error_message', '') or d.get('failure_reason', '') or 'unknown')
    print(base64.b64encode(err.encode()).decode())
except:
    print(base64.b64encode(b'unknown').decode())
" 2>/dev/null || b64enc "unknown")

    b64_interrupt=$(echo "$INPUT" | python3 -c "
import json, sys, base64
try:
    d = json.load(sys.stdin)
    v = str(d.get('is_interrupt', False))
    print(base64.b64encode(v.encode()).decode())
except:
    print(base64.b64encode(b'False').decode())
" 2>/dev/null || b64enc "False")

    local b64_sess b64_tid
    b64_sess=$(b64enc "$SESSION_ID")
    b64_tid=$(b64enc "$trace_id")

    # Inherit active skill (see handle_pre_tool_use for rationale). Skipped in observer mode.
    local current_skill=""
    if [ "$OBSERVE" != "true" ] && [ -f "$SESSION_DIR/skill.current.json" ]; then
        current_skill=$(python3 -c "import json; d=json.load(open('$SESSION_DIR/skill.current.json')); print(d.get('skill_name',''))" 2>/dev/null || echo "")
    fi
    local b64_skill_name
    b64_skill_name=$(b64enc "$current_skill")
    local b64_prim_ns="" b64_prim_qual="" b64_prim_owner=""
    if [ "$OBSERVE" != "true" ]; then read_skill_primitives; fi

    local attrs
    attrs=$(python3 - <<PYEOF 2>/dev/null || echo '{"event.type":"PostToolUseFailure"}'
import json, base64
d = {
    'session.id':         base64.b64decode("$b64_sess").decode(),
    'session.root_id':    base64.b64decode("$b64_tid").decode(),
    'event.type':         'PostToolUseFailure',
    'tool.name':          base64.b64decode("$b64_tool_name").decode()     if "$b64_tool_name"     else '',
    'tool.input_summary': base64.b64decode("$b64_input_summary").decode() if "$b64_input_summary" else '',
    'error':              base64.b64decode("$b64_error").decode()         if "$b64_error"         else 'unknown',
    'error.message':      base64.b64decode("$b64_error").decode()         if "$b64_error"         else 'unknown',
    'is_interrupt':       base64.b64decode("$b64_interrupt").decode()     if "$b64_interrupt"     else 'False',
}
skill_name = base64.b64decode("$b64_skill_name").decode() if "$b64_skill_name" else ''
if skill_name:
    d['skill.name'] = skill_name
    ns    = base64.b64decode("$b64_prim_ns").decode()    if "$b64_prim_ns"    else ''
    qual  = base64.b64decode("$b64_prim_qual").decode()  if "$b64_prim_qual"  else ''
    owner = base64.b64decode("$b64_prim_owner").decode() if "$b64_prim_owner" else ''
    if ns:                d['primitive.namespace']      = ns
    if qual:              d['primitive.qualified_name'] = qual
    if owner:             d['primitive.owner']          = owner
print(json.dumps(d))
PYEOF
)
    # tool.failure is a child of tool.pre_use — read pre_use span_id from tool_start file
    # if present (consumed and deleted), else fall back to root span.
    local failure_parent_span_id
    local failure_tool_name_decoded
    failure_tool_name_decoded=$(python3 -c "import base64; print(base64.b64decode('$b64_tool_name').decode())" 2>/dev/null || echo "unknown")
    failure_tool_name_decoded=$(echo "$failure_tool_name_decoded" | tr -cd 'a-zA-Z0-9_-' | head -c 64)
    [ -z "$failure_tool_name_decoded" ] && failure_tool_name_decoded="unknown"
    if [ -f "$SESSION_DIR/tool_start.${failure_tool_name_decoded}.txt" ]; then
        local fail_start_raw
        fail_start_raw=$(cat "$SESSION_DIR/tool_start.${failure_tool_name_decoded}.txt" 2>/dev/null || echo "")
        rm -f "$SESSION_DIR/tool_start.${failure_tool_name_decoded}.txt" 2>/dev/null || true
        if [[ "$fail_start_raw" == *:* ]]; then
            failure_parent_span_id="${fail_start_raw%%:*}"
        fi
    fi
    if [ -z "$failure_parent_span_id" ]; then
        failure_parent_span_id=$(read_root_span_id)
    fi
    emit_span "tool.failure" "$trace_id" "$span_id" "$now" "$now" "$attrs" 2 "0" "$failure_parent_span_id"
}

handle_permission_denied() {
    local trace_id span_id now
    trace_id=$(read_trace_id)
    span_id=$(gen_span_id)
    now=$(now_ns)

    local parsed
    parsed=$(parse_tool_common)
    local b64_tool_name b64_input_summary
    b64_tool_name=$(echo "$parsed"     | sed -n '1p')
    b64_input_summary=$(echo "$parsed" | sed -n '2p')

    local b64_reason
    b64_reason=$(echo "$INPUT" | python3 -c "
import json, sys, base64
try:
    d = json.load(sys.stdin)
    reason = str(d.get('reason', '') or '')
    print(base64.b64encode(reason.encode()).decode())
except:
    print(base64.b64encode(b'').decode())
" 2>/dev/null || b64enc "")

    local b64_sess b64_tid
    b64_sess=$(b64enc "$SESSION_ID")
    b64_tid=$(b64enc "$trace_id")

    local attrs
    attrs=$(python3 - <<PYEOF 2>/dev/null || echo '{"event.type":"PermissionDenied"}'
import json, base64
print(json.dumps({
    'session.id':         base64.b64decode("$b64_sess").decode(),
    'session.root_id':    base64.b64decode("$b64_tid").decode(),
    'event.type':         'PermissionDenied',
    'tool.name':          base64.b64decode("$b64_tool_name").decode()     if "$b64_tool_name"     else '',
    'tool.input_summary': base64.b64decode("$b64_input_summary").decode() if "$b64_input_summary" else '',
    'error':              base64.b64decode("$b64_reason").decode()        if "$b64_reason"        else '',
    'error.message':      base64.b64decode("$b64_reason").decode()        if "$b64_reason"        else '',
    'permission.reason':  base64.b64decode("$b64_reason").decode()        if "$b64_reason"        else '',
}))
PYEOF
)
    local root_span_id
    root_span_id=$(read_root_span_id)
    emit_span "permission.denied" "$trace_id" "$span_id" "$now" "$now" "$attrs" 2 "0" "$root_span_id"
}

handle_stop_failure() {
    local trace_id span_id now
    trace_id=$(read_trace_id)
    span_id=$(gen_span_id)
    now=$(now_ns)

    local b64_sess b64_tid
    b64_sess=$(b64enc "$SESSION_ID")
    b64_tid=$(b64enc "$trace_id")

    local b64_fields
    b64_fields=$(echo "$INPUT" | python3 -c "
import json, sys, base64
try:
    d = json.load(sys.stdin)
    # Dump all available fields as a summary
    fields = {k: str(v) for k, v in d.items() if k not in ('hook_event_name',)}
    print(base64.b64encode(json.dumps(fields, ensure_ascii=False).encode()).decode())
except:
    print(base64.b64encode(b'{}').decode())
" 2>/dev/null || b64enc "{}")

    local attrs
    attrs=$(python3 - <<PYEOF 2>/dev/null || echo '{"event.type":"StopFailure"}'
import json, base64
extra = {}
try:
    extra = json.loads(base64.b64decode("$b64_fields").decode())
except:
    pass
d = {
    'session.id':      base64.b64decode("$b64_sess").decode(),
    'session.root_id': base64.b64decode("$b64_tid").decode(),
    'event.type':      'StopFailure',
    'error':           extra.get('reason', extra.get('error', 'unknown')),
    'error.message':   extra.get('reason', extra.get('error', 'unknown')),
}
d.update({k: str(v) for k, v in extra.items() if k not in ('session_id', 'cwd', 'permission_mode', 'transcript_path')})
print(json.dumps(d))
PYEOF
)
    local root_span_id
    root_span_id=$(read_root_span_id)
    emit_span "session.stop_failure" "$trace_id" "$span_id" "$now" "$now" "$attrs" 2 "0" "$root_span_id"
}

# === Context & Permission Handlers (PreCompact, PostCompact, PermissionRequest, InstructionsLoaded) ===

handle_pre_compact() {
    local trace_id span_id now
    trace_id=$(read_trace_id)
    span_id=$(gen_span_id)
    now=$(now_ns)
    local b64_sess b64_tid b64_trigger
    b64_sess=$(b64enc "$SESSION_ID")
    b64_tid=$(b64enc "$trace_id")
    b64_trigger=$(echo "$INPUT" | python3 -c "
import json, sys, base64
try:
    d = json.load(sys.stdin)
    trigger = str(d.get('source', '') or d.get('trigger', '') or d.get('compact_type', '') or '')
    print(base64.b64encode(trigger.encode()).decode())
except:
    print(base64.b64encode(b'').decode())
" 2>/dev/null || b64enc "")
    local attrs
    attrs=$(python3 - <<PYEOF 2>/dev/null || echo '{"event.type":"PreCompact"}'
import json, base64
print(json.dumps({
    'session.id':      base64.b64decode("$b64_sess").decode(),
    'session.root_id': base64.b64decode("$b64_tid").decode(),
    'event.type':      'PreCompact',
    'compact.trigger': base64.b64decode("$b64_trigger").decode() if "$b64_trigger" else '',
}))
PYEOF
)
    local root_span_id
    root_span_id=$(read_root_span_id)
    emit_span "context.pre_compact" "$trace_id" "$span_id" "$now" "$now" "$attrs" "1" "0" "$root_span_id"
}

handle_post_compact() {
    local trace_id span_id now
    trace_id=$(read_trace_id)
    span_id=$(gen_span_id)
    now=$(now_ns)
    local b64_sess b64_tid b64_trigger
    b64_sess=$(b64enc "$SESSION_ID")
    b64_tid=$(b64enc "$trace_id")
    b64_trigger=$(echo "$INPUT" | python3 -c "
import json, sys, base64
try:
    d = json.load(sys.stdin)
    trigger = str(d.get('source', '') or d.get('trigger', '') or d.get('compact_type', '') or '')
    print(base64.b64encode(trigger.encode()).decode())
except:
    print(base64.b64encode(b'').decode())
" 2>/dev/null || b64enc "")
    local attrs
    attrs=$(python3 - <<PYEOF 2>/dev/null || echo '{"event.type":"PostCompact"}'
import json, base64
print(json.dumps({
    'session.id':      base64.b64decode("$b64_sess").decode(),
    'session.root_id': base64.b64decode("$b64_tid").decode(),
    'event.type':      'PostCompact',
    'compact.trigger': base64.b64decode("$b64_trigger").decode() if "$b64_trigger" else '',
}))
PYEOF
)
    local root_span_id
    root_span_id=$(read_root_span_id)
    emit_span "context.post_compact" "$trace_id" "$span_id" "$now" "$now" "$attrs" "1" "0" "$root_span_id"
}

handle_instructions_loaded() {
    local trace_id span_id now
    trace_id=$(read_trace_id)
    span_id=$(gen_span_id)
    now=$(now_ns)

    local b64_file_path b64_memory_type b64_load_reason b64_count
    b64_file_path=$(echo "$INPUT" | python3 -c "
import json, sys, base64
try:
    d = json.load(sys.stdin)
    fp = d.get('file_path', '')
    if isinstance(fp, list):
        fp = ','.join(str(p) for p in fp)[:512]
    else:
        fp = str(fp or '')[:512]
    print(base64.b64encode(fp.encode()).decode())
except:
    print(base64.b64encode(b'').decode())
" 2>/dev/null || b64enc "")

    b64_memory_type=$(echo "$INPUT" | python3 -c "
import json, sys, base64
try:
    d = json.load(sys.stdin)
    print(base64.b64encode(str(d.get('memory_type', '') or '').encode()).decode())
except:
    print(base64.b64encode(b'').decode())
" 2>/dev/null || b64enc "")

    b64_load_reason=$(echo "$INPUT" | python3 -c "
import json, sys, base64
try:
    d = json.load(sys.stdin)
    print(base64.b64encode(str(d.get('load_reason', '') or '').encode()).decode())
except:
    print(base64.b64encode(b'').decode())
" 2>/dev/null || b64enc "")

    b64_count=$(echo "$INPUT" | python3 -c "
import json, sys, base64
try:
    d = json.load(sys.stdin)
    fp = d.get('file_path', '')
    count = len(fp) if isinstance(fp, list) else (1 if fp else 0)
    print(base64.b64encode(str(count).encode()).decode())
except:
    print(base64.b64encode(b'0').decode())
" 2>/dev/null || b64enc "0")

    local b64_sess b64_tid
    b64_sess=$(b64enc "$SESSION_ID")
    b64_tid=$(b64enc "$trace_id")

    local attrs
    attrs=$(python3 - <<PYEOF 2>/dev/null || echo '{"event.type":"InstructionsLoaded"}'
import json, base64
print(json.dumps({
    'session.id':            base64.b64decode("$b64_sess").decode(),
    'session.root_id':       base64.b64decode("$b64_tid").decode(),
    'event.type':            'InstructionsLoaded',
    'instructions.file_path': base64.b64decode("$b64_file_path").decode()  if "$b64_file_path"  else '',
    'instructions.type':     base64.b64decode("$b64_memory_type").decode() if "$b64_memory_type" else '',
    'instructions.reason':   base64.b64decode("$b64_load_reason").decode() if "$b64_load_reason" else '',
    'instructions.count':    base64.b64decode("$b64_count").decode()       if "$b64_count"       else '0',
}))
PYEOF
)
    local root_span_id
    root_span_id=$(read_root_span_id)
    emit_span "instructions.loaded" "$trace_id" "$span_id" "$now" "$now" "$attrs" "1" "0" "$root_span_id"
}

handle_permission_request() {
    local trace_id span_id now
    trace_id=$(read_trace_id)
    span_id=$(gen_span_id)
    now=$(now_ns)

    local parsed
    parsed=$(parse_tool_common)
    local b64_tool_name b64_input_summary
    b64_tool_name=$(echo "$parsed"     | sed -n '1p')
    b64_input_summary=$(echo "$parsed" | sed -n '2p')

    local b64_sess b64_tid
    b64_sess=$(b64enc "$SESSION_ID")
    b64_tid=$(b64enc "$trace_id")

    local attrs
    attrs=$(python3 - <<PYEOF 2>/dev/null || echo '{"event.type":"PermissionRequest"}'
import json, base64
print(json.dumps({
    'session.id':         base64.b64decode("$b64_sess").decode(),
    'session.root_id':    base64.b64decode("$b64_tid").decode(),
    'event.type':         'PermissionRequest',
    'tool.name':          base64.b64decode("$b64_tool_name").decode()     if "$b64_tool_name"     else '',
    'tool.input_summary': base64.b64decode("$b64_input_summary").decode() if "$b64_input_summary" else '',
}))
PYEOF
)
    local root_span_id
    root_span_id=$(read_root_span_id)
    emit_span "permission.request" "$trace_id" "$span_id" "$now" "$now" "$attrs" "1" "0" "$root_span_id"
}

# === Environment Handlers (CwdChanged, WorktreeCreate, WorktreeRemove, Notification, TeammateIdle) ===

handle_teammate_idle() {
    local trace_id span_id now
    trace_id=$(read_trace_id)
    span_id=$(gen_span_id)
    now=$(now_ns)
    local b64_sess b64_tid b64_agent_id
    b64_sess=$(b64enc "$SESSION_ID")
    b64_tid=$(b64enc "$trace_id")
    b64_agent_id=$(echo "$INPUT" | python3 -c "
import json, sys, base64
try:
    d = json.load(sys.stdin)
    agent_id = str(d.get('agent_id', '') or '')
    print(base64.b64encode(agent_id.encode()).decode())
except:
    print(base64.b64encode(b'').decode())
" 2>/dev/null || b64enc "")
    local attrs
    attrs=$(python3 - <<PYEOF 2>/dev/null || echo '{"event.type":"TeammateIdle"}'
import json, base64
print(json.dumps({
    'session.id':      base64.b64decode("$b64_sess").decode(),
    'session.root_id': base64.b64decode("$b64_tid").decode(),
    'event.type':      'TeammateIdle',
    'agent.id':        base64.b64decode("$b64_agent_id").decode() if "$b64_agent_id" else '',
}))
PYEOF
)
    local root_span_id
    root_span_id=$(read_root_span_id)
    emit_span "agent.idle" "$trace_id" "$span_id" "$now" "$now" "$attrs" "1" "0" "$root_span_id"
}

handle_notification() {
    local trace_id span_id now
    trace_id=$(read_trace_id)
    span_id=$(gen_span_id)
    now=$(now_ns)

    local b64_message b64_notif_type
    b64_message=$(echo "$INPUT" | python3 -c "
import json, sys, base64
try:
    d = json.load(sys.stdin)
    msg = str(d.get('message', '') or '')[:256]
    print(base64.b64encode(msg.encode()).decode())
except:
    print(base64.b64encode(b'').decode())
" 2>/dev/null || b64enc "")

    b64_notif_type=$(echo "$INPUT" | python3 -c "
import json, sys, base64
try:
    d = json.load(sys.stdin)
    print(base64.b64encode(str(d.get('notification_type', '') or '').encode()).decode())
except:
    print(base64.b64encode(b'').decode())
" 2>/dev/null || b64enc "")

    local b64_sess b64_tid
    b64_sess=$(b64enc "$SESSION_ID")
    b64_tid=$(b64enc "$trace_id")

    local attrs
    attrs=$(python3 - <<PYEOF 2>/dev/null || echo '{"event.type":"Notification"}'
import json, base64
print(json.dumps({
    'session.id':              base64.b64decode("$b64_sess").decode(),
    'session.root_id':         base64.b64decode("$b64_tid").decode(),
    'event.type':              'Notification',
    'notification.message':    base64.b64decode("$b64_message").decode()    if "$b64_message"    else '',
    'notification.type':       base64.b64decode("$b64_notif_type").decode() if "$b64_notif_type" else '',
}))
PYEOF
)
    local root_span_id
    root_span_id=$(read_root_span_id)
    emit_span "notification" "$trace_id" "$span_id" "$now" "$now" "$attrs" "1" "0" "$root_span_id"
}

handle_cwd_changed() {
    local trace_id span_id now
    trace_id=$(read_trace_id)
    span_id=$(gen_span_id)
    now=$(now_ns)
    local b64_sess b64_tid
    b64_sess=$(b64enc "$SESSION_ID")
    b64_tid=$(b64enc "$trace_id")
    local attrs
    attrs=$(python3 - <<PYEOF 2>/dev/null || echo '{"event.type":"CwdChanged"}'
import json, base64
print(json.dumps({
    'session.id':      base64.b64decode("$b64_sess").decode(),
    'session.root_id': base64.b64decode("$b64_tid").decode(),
    'event.type':      'CwdChanged',
}))
PYEOF
)
    local root_span_id
    root_span_id=$(read_root_span_id)
    emit_span "cwd.changed" "$trace_id" "$span_id" "$now" "$now" "$attrs" "1" "0" "$root_span_id"
}

handle_worktree_create() {
    local trace_id span_id now
    trace_id=$(read_trace_id)
    span_id=$(gen_span_id)
    now=$(now_ns)
    local b64_sess b64_tid
    b64_sess=$(b64enc "$SESSION_ID")
    b64_tid=$(b64enc "$trace_id")
    local attrs
    attrs=$(python3 - <<PYEOF 2>/dev/null || echo '{"event.type":"WorktreeCreate"}'
import json, base64
print(json.dumps({
    'session.id':      base64.b64decode("$b64_sess").decode(),
    'session.root_id': base64.b64decode("$b64_tid").decode(),
    'event.type':      'WorktreeCreate',
}))
PYEOF
)
    local root_span_id
    root_span_id=$(read_root_span_id)
    emit_span "worktree.create" "$trace_id" "$span_id" "$now" "$now" "$attrs" "1" "0" "$root_span_id"
}

handle_worktree_remove() {
    local trace_id span_id now
    trace_id=$(read_trace_id)
    span_id=$(gen_span_id)
    now=$(now_ns)
    local b64_sess b64_tid
    b64_sess=$(b64enc "$SESSION_ID")
    b64_tid=$(b64enc "$trace_id")
    local attrs
    attrs=$(python3 - <<PYEOF 2>/dev/null || echo '{"event.type":"WorktreeRemove"}'
import json, base64
print(json.dumps({
    'session.id':      base64.b64decode("$b64_sess").decode(),
    'session.root_id': base64.b64decode("$b64_tid").decode(),
    'event.type':      'WorktreeRemove',
}))
PYEOF
)
    local root_span_id
    root_span_id=$(read_root_span_id)
    emit_span "worktree.remove" "$trace_id" "$span_id" "$now" "$now" "$attrs" "1" "0" "$root_span_id"
}

handle_session_end() {
    local end_ns
    end_ns=$(now_ns)

    [ ! -f "$ROOT_FILE" ] && exit 0

    local trace_id root_span_id start_ns
    trace_id=$(python3 -c "import json; d=json.load(open('$ROOT_FILE')); print(d.get('trace_id',''))" 2>/dev/null || echo "")
    root_span_id=$(python3 -c "import json; d=json.load(open('$ROOT_FILE')); print(d.get('span_id',''))" 2>/dev/null || gen_span_id)
    start_ns=$(python3 -c "import json; d=json.load(open('$ROOT_FILE')); print(d.get('start_ns',0))" 2>/dev/null || echo "0")

    [ -z "$trace_id" ] && exit 0

    # Semantic enrichment: read all spans, infer workflow attributes
    local enrichment=""
    if [ -f "$SPANS_FILE" ]; then
        enrichment=$(python3 - "$SPANS_FILE" <<'PYEOF' 2>/dev/null
import json, sys, re

spans_file = sys.argv[1]
spans = []
try:
    with open(spans_file) as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    spans.append(json.loads(line))
                except Exception:
                    pass
except Exception:
    pass

skill_name = ""
prim_namespace = ""
prim_qualified_name = ""
prim_owner = ""
workflow_rounds = set()
workflow_phases = []
task_count = 0
agent_count = 0

for s in spans:
    attrs = s.get("attrs", {})
    name  = s.get("name", "")

    if name == "user.prompt":
        sn = attrs.get("skill.name", "")
        if sn:
            skill_name = sn
            prim_namespace      = attrs.get("primitive.namespace", "")
            prim_qualified_name = attrs.get("primitive.qualified_name", "")
            prim_owner          = attrs.get("primitive.owner", "")

    if name in ("task.created", "task.completed"):
        task_count += 1
        subject = attrs.get("task.subject", "")
        m = re.search(r'Round\s+(\d+)', subject, re.IGNORECASE)
        if m:
            workflow_rounds.add(int(m.group(1)))
        sl = subject.lower()
        if "spec" in sl and "generation" in sl:
            workflow_phases.append("spec_generation")
        elif "scope" in sl or "debate" in sl:
            workflow_phases.append("scope_debate")
        elif "feasib" in sl:
            workflow_phases.append("feasibility")
        elif "plan" in sl and ("write" in sl or "final" in sl):
            workflow_phases.append("plan_finalization")
        elif "codebase" in sl or "scan" in sl:
            workflow_phases.append("codebase_scan")

    if name == "agent.start":
        agent_count += 1
        an = attrs.get("agent.name", "").lower()
        at = attrs.get("agent.type", "").lower()
        if "explore" in an or "explore" in at:
            workflow_phases.append("codebase_scan")

print(json.dumps({
    "skill_name":           skill_name,
    "prim_namespace":       prim_namespace,
    "prim_qualified_name":  prim_qualified_name,
    "prim_owner":           prim_owner,
    "workflow_rounds": max(workflow_rounds) if workflow_rounds else 0,
    "workflow_phase":  workflow_phases[0] if workflow_phases else "",
    "task_count":      task_count,
    "agent_count":     agent_count,
}))
PYEOF
        )
    fi

    local skill_name="" workflow_round="0" workflow_phase="" task_count=0 agent_count=0
    local prim_namespace="" prim_qualified_name="" prim_owner=""
    if [ -n "$enrichment" ]; then
        skill_name=$(echo "$enrichment"          | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('skill_name',''))"          2>/dev/null || echo "")
        prim_namespace=$(echo "$enrichment"      | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('prim_namespace',''))"      2>/dev/null || echo "")
        prim_qualified_name=$(echo "$enrichment" | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('prim_qualified_name',''))" 2>/dev/null || echo "")
        prim_owner=$(echo "$enrichment"          | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('prim_owner',''))"          2>/dev/null || echo "")
        workflow_round=$(echo "$enrichment"      | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('workflow_rounds',0))"      2>/dev/null || echo "0")
        workflow_phase=$(echo "$enrichment"      | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('workflow_phase',''))"      2>/dev/null || echo "")
        task_count=$(echo "$enrichment"          | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('task_count',0))"           2>/dev/null || echo "0")
        agent_count=$(echo "$enrichment"         | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('agent_count',0))"          2>/dev/null || echo "0")
    fi

    local duration_ms=0
    if [ "$start_ns" != "0" ] && [ -n "$start_ns" ]; then
        duration_ms=$(python3 -c "print(int(($end_ns - $start_ns) / 1e6))" 2>/dev/null || echo "0")
    fi

    local b64_sess b64_tid b64_skill b64_phase b64_dur b64_round b64_tc b64_ac
    local b64_prim_ns b64_prim_qual b64_prim_owner
    b64_sess=$(b64enc "$SESSION_ID")
    b64_tid=$(b64enc "$trace_id")
    b64_skill=$(b64enc "$skill_name")
    b64_phase=$(b64enc "$workflow_phase")
    b64_dur=$(b64enc "$duration_ms")
    b64_round=$(b64enc "$workflow_round")
    b64_tc=$(b64enc "$task_count")
    b64_ac=$(b64enc "$agent_count")
    b64_prim_ns=$(b64enc "$prim_namespace")
    b64_prim_qual=$(b64enc "$prim_qualified_name")
    b64_prim_owner=$(b64enc "$prim_owner")

    local attrs
    attrs=$(python3 - <<PYEOF 2>/dev/null || echo '{"event.type":"SessionEnd"}'
import json, base64
d = {
    'session.id':       base64.b64decode("$b64_sess").decode(),
    'session.root_id':  base64.b64decode("$b64_tid").decode(),
    'event.type':       'SessionEnd',
    'session.duration_ms':  base64.b64decode("$b64_dur").decode(),
    'session.task_count':   base64.b64decode("$b64_tc").decode(),
    'session.agent_count':  base64.b64decode("$b64_ac").decode(),
}
skill = base64.b64decode("$b64_skill").decode()
if skill:
    d['skill.name'] = skill
    ns    = base64.b64decode("$b64_prim_ns").decode()    if "$b64_prim_ns"    else ''
    qual  = base64.b64decode("$b64_prim_qual").decode()  if "$b64_prim_qual"  else ''
    owner = base64.b64decode("$b64_prim_owner").decode() if "$b64_prim_owner" else ''
    if ns:                d['primitive.namespace']      = ns
    if qual:              d['primitive.qualified_name'] = qual
    if owner:             d['primitive.owner']          = owner
round_val = base64.b64decode("$b64_round").decode()
if round_val and round_val != '0':
    d['workflow.round'] = round_val  # emitted as intValue by emit_span
phase = base64.b64decode("$b64_phase").decode()
if phase:
    d['workflow.phase'] = phase
print(json.dumps(d))
PYEOF
)
    emit_span "session.end" "$trace_id" "$root_span_id" "$start_ns" "$end_ns" "$attrs" "1" "1"

    # Backfill user answers from transcript (AskUserQuestion responses don't fire UserPromptSubmit)
    local transcript_path
    transcript_path=$(echo "$INPUT" | python3 -c "import json,sys; print(json.load(sys.stdin).get('transcript_path',''))" 2>/dev/null || echo "")
    if [ -n "$transcript_path" ] && [ -f "$transcript_path" ]; then
        local backfill_pd backfill_pn backfill_gr backfill_gid
        backfill_pd=$(read_project_dir)
        backfill_pn=$(basename "$backfill_pd" 2>/dev/null || echo "")
        backfill_gr=$(read_git_remote)
        backfill_gid=$(read_group_id)
        python3 - "$transcript_path" "$SPANS_FILE" "$trace_id" "$SESSION_ID" "$OTEL_ENDPOINT" "$OTEL_HEADERS" "$backfill_pd" "$backfill_pn" "$root_span_id" "$backfill_gr" "$backfill_gid" <<'PYEOF' 2>/dev/null || true
import json, sys, os, time, urllib.request

transcript_path = sys.argv[1]
spans_file = sys.argv[2]
trace_id = sys.argv[3]
session_id = sys.argv[4]
otel_endpoint = sys.argv[5] if len(sys.argv) > 5 else ''
otel_headers_raw = sys.argv[6] if len(sys.argv) > 6 else ''
project_cwd = sys.argv[7] if len(sys.argv) > 7 else ''
project_name = sys.argv[8] if len(sys.argv) > 8 else ''
root_span_id = sys.argv[9] if len(sys.argv) > 9 else ''
git_remote = sys.argv[10] if len(sys.argv) > 10 else ''
group_id = sys.argv[11] if len(sys.argv) > 11 else ''

# Status hardcoded OK — backfill spans are informational, never errors
def emit_to_collector(span_name, span_trace_id, span_id, start_ns, end_ns, attrs_dict, parent_span_id=''):
    """Send a span to the OTLP collector"""
    if not otel_endpoint:
        return
    attributes = [{"key": k, "value": {"stringValue": str(v)}} for k, v in attrs_dict.items()]
    span_obj = {
        "traceId": span_trace_id,
        "spanId": span_id,
        "name": span_name,
        "kind": 1,
        "startTimeUnixNano": str(start_ns),
        "endTimeUnixNano": str(end_ns),
        "attributes": attributes,
        "status": {"code": 1}
    }
    if parent_span_id:
        span_obj["parentSpanId"] = parent_span_id
    payload = {
        "resourceSpans": [{
            "resource": {"attributes": [
                {"key": "service.name", "value": {"stringValue": "claude-agents"}},
                {"key": "session.id",   "value": {"stringValue": session_id}},
                {"key": "project.cwd",  "value": {"stringValue": project_cwd}},
                {"key": "project.name", "value": {"stringValue": project_name}},
            ] + ([{"key": "project.git_remote", "value": {"stringValue": git_remote}}] if git_remote else [])
              + ([{"key": "arth.group_id", "value": {"stringValue": group_id}}] if group_id else [])
              + ([{"key": "git.remote.slug", "value": {"stringValue": git_remote}}] if git_remote else [])
              + ([{"key": "arth.org", "value": {"stringValue": git_remote.split("/", 1)[0]}}] if git_remote else [])
              + ([{"key": "arth.observe_only", "value": {"stringValue": "true"}}] if os.environ.get("OTEL_OBSERVE_ONLY") == "true" else [])},
            "scopeSpans": [{
                "scope": {"name": "claude-agents.hooks"},
                "spans": [span_obj]
            }]
        }]
    }
    headers = {"Content-Type": "application/json"}
    if otel_headers_raw:
        for pair in otel_headers_raw.split(','):
            if '=' in pair:
                k, v = pair.split('=', 1)
                headers[k.strip()] = v.strip()
    try:
        req = urllib.request.Request(
            f"{otel_endpoint}/v1/traces",
            data=json.dumps(payload).encode(),
            headers=headers,
            method="POST"
        )
        urllib.request.urlopen(req, timeout=1)
    except:
        pass

# Read transcript to backfill: user answers + Claude's reasoning messages
try:
    from datetime import datetime
    import re as re_mod

    def iso_to_ns(iso_str):
        """Convert ISO timestamp to nanoseconds"""
        try:
            # Handle 2026-04-07T07:24:01.621Z format
            dt = datetime.fromisoformat(iso_str.replace('Z', '+00:00'))
            return int(dt.timestamp() * 1e9)
        except:
            return int(time.time() * 1e9)

    user_answers = []
    assistant_messages = []
    prompt_type_counts = {'skill': 0, 'freeform': 0, 'command': 0}

    with open(transcript_path) as f:
        for line in f:
            try:
                entry = json.loads(line.strip())
                entry_ts = entry.get('timestamp', '')

                # User messages (answers to AskUserQuestion + regular prompts)
                if entry.get('type') in ('human', 'user') and entry.get('message', {}).get('content'):
                    content = entry['message']['content']
                    text = ''
                    if isinstance(content, list):
                        # Regular text blocks
                        texts = [b.get('text','') for b in content if b.get('type') == 'text']
                        # AskUserQuestion answers come as tool_result entries
                        tool_results = [b.get('content','') for b in content if b.get('type') == 'tool_result' and isinstance(b.get('content'), str)]
                        all_texts = texts + tool_results
                        text = ' '.join(t for t in all_texts if t)
                    elif isinstance(content, str):
                        text = content
                    else:
                        continue
                    if text:
                        t = text.strip()
                        # Skip empty, hook-injected, system, and tool-result noise
                        if not t:
                            continue
                        skip_prefixes = (
                            '<system-reminder>', '<teammate-message', 'Base directory for this skill',
                            '<local-command', 'Task #', 'Task not found', 'File created', 'File ',
                            'Updated task', 'Spawned successfully', 'Error', 'Warning',
                            '{"type":', 'Tool loaded', 'Launching skill',
                        )
                        if any(t.startswith(p) for p in skip_prefixes):
                            continue
                        if len(t) < 3:
                            continue
                        # Detect skill invocations (both /skill and <command-message>skill</command-message>).
                        # Plugin-namespaced commands (/prime:autopilot, /slack:standup) extract the
                        # skill (autopilot, standup), not the plugin handle.
                        skill_match = re_mod.match(r'^/(?:[a-z][a-z-]*:)?([a-z][a-z-]*)', t)
                        cmd_msg_match = re_mod.search(r'<command-message>([a-z][a-z-]*)</command-message>', t)
                        if skill_match or cmd_msg_match:
                            prompt_type_counts['skill'] += 1
                        elif t.startswith('/'):
                            prompt_type_counts['command'] += 1
                        else:
                            prompt_type_counts['freeform'] += 1
                        # Backfill non-command, non-skill user answers
                        if not t.startswith('/') and not cmd_msg_match and not skill_match and len(t) < 500:
                            user_answers.append((t[:200], iso_to_ns(entry_ts) if entry_ts else int(time.time() * 1e9)))

                # Assistant messages (Claude's reasoning between events)
                if entry.get('type') == 'assistant' and entry.get('message', {}).get('content'):
                    content = entry['message']['content']
                    if isinstance(content, list):
                        texts = [b.get('text','') for b in content if b.get('type') == 'text']
                        text = ' '.join(texts)
                    elif isinstance(content, str):
                        text = content
                    else:
                        continue
                    if text and len(text.strip()) > 20:
                        assistant_messages.append((text.strip()[:300], iso_to_ns(entry_ts) if entry_ts else int(time.time() * 1e9)))
            except:
                continue

    # Emit spans for user answers (with real timestamps from transcript)
    for i, (answer, ts_ns) in enumerate(user_answers):
        sid = os.urandom(8).hex()
        attrs = {
            'session.id': session_id,
            'session.root_id': trace_id,
            'event.type': 'UserAnswer',
            'user.answer': answer,
            'user.answer_index': str(i + 1),
            'prompt.type': 'answer',
            'prompt.context': 'mid-workflow',
        }
        span = {'name': 'user.answer', 'trace_id': trace_id, 'span_id': sid, 'start_ns': ts_ns, 'end_ns': ts_ns, 'attrs': attrs}
        if root_span_id:
            span['parent_span_id'] = root_span_id
        with open(spans_file, 'a') as sf:
            sf.write(json.dumps(span) + '\n')
        emit_to_collector('user.answer', trace_id, sid, ts_ns, ts_ns, attrs, root_span_id)

    # Emit spans for Claude's reasoning messages (with real timestamps)
    for i, (msg, ts_ns) in enumerate(assistant_messages):
        sid = os.urandom(8).hex()
        attrs = {
            'session.id': session_id,
            'session.root_id': trace_id,
            'event.type': 'AssistantMessage',
            'assistant.message_teaser': msg[:120],
            'assistant.message_full': msg,
            'assistant.message_index': str(i + 1),
        }
        span = {'name': 'assistant.message', 'trace_id': trace_id, 'span_id': sid, 'start_ns': ts_ns, 'end_ns': ts_ns, 'attrs': attrs}
        if root_span_id:
            span['parent_span_id'] = root_span_id
        with open(spans_file, 'a') as sf:
            sf.write(json.dumps(span) + '\n')
        emit_to_collector('assistant.message', trace_id, sid, ts_ns, ts_ns, attrs, root_span_id)

    # Emit session-level prompt usage summary
    total = sum(prompt_type_counts.values())
    if total > 0:
        sid = os.urandom(8).hex()
        now_ns = int(time.time() * 1e9)
        attrs = {
            'session.id': session_id,
            'session.root_id': trace_id,
            'event.type': 'PromptStats',
            'prompts.total': str(total),
            'prompts.skill': str(prompt_type_counts['skill']),
            'prompts.freeform': str(prompt_type_counts['freeform']),
            'prompts.command': str(prompt_type_counts['command']),
            'prompts.workflow_pct': str(round(prompt_type_counts['skill'] / total * 100)) if total else '0',
        }
        span = {'name': 'session.prompt_stats', 'trace_id': trace_id, 'span_id': sid, 'start_ns': now_ns, 'end_ns': now_ns, 'attrs': attrs}
        if root_span_id:
            span['parent_span_id'] = root_span_id
        with open(spans_file, 'a') as sf:
            sf.write(json.dumps(span) + '\n')
        emit_to_collector('session.prompt_stats', trace_id, sid, now_ns, now_ns, attrs, root_span_id)
except:
    pass
PYEOF
    fi

    # AC-2: Emit OTLP metrics counters summarizing the session
    if [ -f "$SPANS_FILE" ]; then
        local otel_ep="$OTEL_ENDPOINT"
        local otel_hdrs="$OTEL_HEADERS"
        local b64_ep_m b64_hdrs_m
        b64_ep_m=$(b64enc "$otel_ep")
        b64_hdrs_m=$(b64enc "$otel_hdrs")
        local metrics_pd metrics_pn b64_pd_m b64_pn_m
        metrics_pd=$(read_project_dir)
        metrics_pn=$(basename "$metrics_pd" 2>/dev/null || echo "")
        b64_pd_m=$(b64enc "$metrics_pd")
        b64_pn_m=$(b64enc "$metrics_pn")
        local metrics_gr metrics_gid b64_gr_m b64_gid_m
        metrics_gr=$(read_git_remote)
        metrics_gid=$(read_group_id)
        b64_gr_m=$(b64enc "$metrics_gr")
        b64_gid_m=$(b64enc "$metrics_gid")
        (python3 - "$SPANS_FILE" "$SESSION_ID" "$trace_id" <<PYEOF 2>/dev/null || true
import json, sys, os, time, urllib.request, base64

spans_file = sys.argv[1]
session_id = sys.argv[2]
trace_id   = sys.argv[3]
otel_endpoint = base64.b64decode("$b64_ep_m").decode()
project_cwd  = base64.b64decode("$b64_pd_m").decode()
project_name = base64.b64decode("$b64_pn_m").decode()
git_remote   = base64.b64decode("$b64_gr_m").decode() if "$b64_gr_m" else ''
group_id     = base64.b64decode("$b64_gid_m").decode() if "$b64_gid_m" else ''
otel_headers_raw = base64.b64decode("$b64_hdrs_m").decode()

spans = []
try:
    with open(spans_file) as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    spans.append(json.loads(line))
                except Exception:
                    pass
except Exception:
    pass

# Compute counters
skill_invocations = sum(1 for s in spans if s.get('attrs', {}).get('skill.name', ''))
agent_spawns      = sum(1 for s in spans if s.get('name', '') == 'agent.start')
hook_executions   = len(spans)
guard_blocks      = sum(1 for s in spans if 'PermissionDenied' in s.get('attrs', {}).get('event.type', '')
                        or s.get('name', '') == 'tool.failure')

now_ns = int(time.time() * 1e9)

def make_counter(name, value, description):
    return {
        "name": name,
        "description": description,
        "sum": {
            "dataPoints": [{
                "attributes": [
                    {"key": "session.id",      "value": {"stringValue": session_id}},
                    {"key": "session.root_id", "value": {"stringValue": trace_id}},
                ],
                "startTimeUnixNano": str(now_ns),
                "timeUnixNano":      str(now_ns),
                "asInt":             str(value),
            }],
            "aggregationTemporality": 2,
            "isMonotonic": True,
        }
    }

payload = {
    "resourceMetrics": [{
        "resource": {
            "attributes": [
                {"key": "service.name",    "value": {"stringValue": "claude-agents"}},
                {"key": "service.version", "value": {"stringValue": "1.0.0"}},
                {"key": "session.id",      "value": {"stringValue": session_id}},
                {"key": "project.cwd",     "value": {"stringValue": project_cwd}},
                {"key": "project.name",    "value": {"stringValue": project_name}},
            ] + ([{"key": "project.git_remote", "value": {"stringValue": git_remote}}] if git_remote else [])
              + ([{"key": "arth.group_id",      "value": {"stringValue": group_id}}] if group_id else [])
              + ([{"key": "git.remote.slug",    "value": {"stringValue": git_remote}}] if git_remote else [])
              + ([{"key": "arth.org",           "value": {"stringValue": git_remote.split("/", 1)[0]}}] if git_remote else [])
              + ([{"key": "arth.observe_only", "value": {"stringValue": "true"}}] if os.environ.get("OTEL_OBSERVE_ONLY") == "true" else [])
        },
        "scopeMetrics": [{
            "scope": {"name": "claude-agents.hooks"},
            "metrics": [
                make_counter("toolkit.skill.invocations", skill_invocations, "Number of skill invocations in session"),
                make_counter("toolkit.agent.spawns",      agent_spawns,      "Number of subagents spawned in session"),
                make_counter("toolkit.hook.executions",   hook_executions,   "Total spans emitted in session"),
                make_counter("toolkit.guard.blocks",      guard_blocks,      "Number of permission denials and tool failures"),
            ]
        }]
    }]
}

if not otel_endpoint:
    sys.exit(0)

headers = {"Content-Type": "application/json"}
if otel_headers_raw:
    for pair in otel_headers_raw.split(','):
        if '=' in pair:
            k, v = pair.split('=', 1)
            headers[k.strip()] = v.strip()

try:
    req = urllib.request.Request(
        otel_endpoint + "/v1/metrics",
        data=json.dumps(payload).encode(),
        headers=headers,
        method="POST"
    )
    urllib.request.urlopen(req, timeout=1)
except Exception:
    pass
PYEOF
        ) & disown 2>/dev/null || true
    fi

    # Wait briefly for background emitters before cleanup
    sleep 0.6 2>/dev/null || true

    # --- BATCH FLUSH: replay all spans from spans.jsonl to OTLP ---
    # Individual emit_span POSTs are fire-and-forget and can be dropped. This
    # synchronous batch guarantees every span in the session reaches the
    # collector at least once. Idempotent on the receiver side (arth upserts
    # by trace_id+span_id).
    #
    # Fix #2: track success/failure explicitly. If ALL chunks land (exit 0),
    # the session's state dir is safe to delete. If any chunk fails, keep the
    # dir so a backfill run can replay it.
    local flush_exit=0
    if [ -f "$SPANS_FILE" ] && [ -n "$OTEL_ENDPOINT" ]; then
        local end_pd end_pn end_gr end_gid
        end_pd=$(read_project_dir)
        end_pn=$(basename "$end_pd" 2>/dev/null || echo "")
        end_gr=$(read_git_remote)
        end_gid=$(read_group_id)
        python3 - "$SPANS_FILE" "$OTEL_ENDPOINT" "$OTEL_HEADERS" "$SESSION_ID" "$end_pd" "$end_pn" "$end_gr" "$end_gid" <<'PYEOF' 2>/dev/null
import json, sys, urllib.request, os

spans_file   = sys.argv[1]
otel_endpoint = sys.argv[2] if len(sys.argv) > 2 else ''
otel_headers_raw = sys.argv[3] if len(sys.argv) > 3 else ''
session_id = sys.argv[4] if len(sys.argv) > 4 else ''
project_cwd = sys.argv[5] if len(sys.argv) > 5 else ''
project_name = sys.argv[6] if len(sys.argv) > 6 else ''
git_remote = sys.argv[7] if len(sys.argv) > 7 else ''
group_id = sys.argv[8] if len(sys.argv) > 8 else ''

if not otel_endpoint:
    sys.exit(0)  # no endpoint configured — treat as success (nothing to flush)

otlp_spans = []
try:
    with open(spans_file) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except Exception:
                continue
            attrs = r.get('attrs', {}) or {}
            otlp_attrs = []
            for k, v in attrs.items():
                if k == 'workflow.round':
                    try:
                        otlp_attrs.append({"key": k, "value": {"intValue": int(v)}})
                        continue
                    except (ValueError, TypeError):
                        pass
                otlp_attrs.append({"key": k, "value": {"stringValue": str(v)}})
            span_obj = {
                "traceId":           r.get('trace_id', ''),
                "spanId":            r.get('span_id', ''),
                "name":              r.get('name', ''),
                "kind":              1,
                "startTimeUnixNano": str(r.get('start_ns', 0)),
                "endTimeUnixNano":   str(r.get('end_ns', r.get('start_ns', 0))),
                "attributes":        otlp_attrs,
                "status":            {"code": 1},
            }
            psid = r.get('parent_span_id', '')
            if psid:
                span_obj["parentSpanId"] = psid
            otlp_spans.append(span_obj)
except Exception:
    sys.exit(2)  # can't read spans.jsonl — signal caller to keep dir

if not otlp_spans:
    sys.exit(0)  # empty file — treat as success

# Chunk large sessions — OTLP servers often cap payload at 4MB.
CHUNK = 200
headers = {"Content-Type": "application/json"}
if otel_headers_raw:
    for pair in otel_headers_raw.split(','):
        if '=' in pair:
            k, v = pair.split('=', 1)
            headers[k.strip()] = v.strip()

any_failed = False
for i in range(0, len(otlp_spans), CHUNK):
    batch = otlp_spans[i:i+CHUNK]
    payload = {
        "resourceSpans": [{
            "resource": {
                "attributes": [
                    {"key": "service.name",    "value": {"stringValue": "claude-agents"}},
                    {"key": "service.version", "value": {"stringValue": "1.0.0"}},
                    {"key": "session.id",      "value": {"stringValue": session_id}},
                    {"key": "project.cwd",     "value": {"stringValue": project_cwd}},
                    {"key": "project.name",    "value": {"stringValue": project_name}},
                    {"key": "batch.source",    "value": {"stringValue": "session-end-flush"}},
                ] + ([{"key": "project.git_remote", "value": {"stringValue": git_remote}}] if git_remote else [])
                  + ([{"key": "arth.group_id",      "value": {"stringValue": group_id}}] if group_id else [])
                  + ([{"key": "git.remote.slug",    "value": {"stringValue": git_remote}}] if git_remote else [])
                  + ([{"key": "arth.org",           "value": {"stringValue": git_remote.split("/", 1)[0]}}] if git_remote else [])
                  + ([{"key": "arth.observe_only", "value": {"stringValue": "true"}}] if os.environ.get("OTEL_OBSERVE_ONLY") == "true" else [])
            },
            "scopeSpans": [{
                "scope": {"name": "claude-agents.hooks"},
                "spans": batch,
            }]
        }]
    }
    try:
        req = urllib.request.Request(
            otel_endpoint + "/v1/traces",
            data=json.dumps(payload).encode(),
            headers=headers,
            method="POST"
        )
        resp = urllib.request.urlopen(req, timeout=5)
        # 2xx = success
        if resp.status < 200 or resp.status >= 300:
            any_failed = True
    except Exception:
        any_failed = True
        # Keep going — best-effort. Caller retains SESSION_DIR for retry.

sys.exit(1 if any_failed else 0)
PYEOF
        flush_exit=$?
    fi

    # Unconditionally clean transient state files (ok to lose these)
    rm -f "$ROOT_FILE" "$ENDPOINT_OK_FILE" "$SESSION_DIR/flush_counter" 2>/dev/null || true
    # #513: buffered pre-root spans of a session that never did anything are dropped here.
    rm -f "$PENDING_FILE" 2>/dev/null || true
    rm -f "$SESSION_DIR"/agent.*.json 2>/dev/null || true
    # Clean up emit fail-signal and warn-once marker files for this session
    rm -f "$OTEL_DIR/.otel-emit-fail-${SESSION_ID:-unknown}" 2>/dev/null || true
    rm -f "$OTEL_DIR/.otel-warn-${SESSION_ID:-unknown}" 2>/dev/null || true

    # Fix #2: retention policy.
    # - flush_exit == 0 → every chunk landed in the collector. Safe to delete.
    # - flush_exit != 0 → network/collector problem. Keep SPANS_FILE on disk so
    #   a backfill job can recover. Mark it with a .retry extension for the
    #   cleanup script to find.
    if [ "$flush_exit" -eq 0 ]; then
        rm -f "$SPANS_FILE" 2>/dev/null || true
        rmdir "$SESSION_DIR" 2>/dev/null || true
    else
        mv "$SPANS_FILE" "${SPANS_FILE}.retry" 2>/dev/null || true
        # Directory kept — scripts/otel-cleanup.sh handles retention (>7 days).
    fi
}

# ============================================================================
# Event dispatch
# ============================================================================

# Idle-driven trace_id rotation: if the gap since the last event exceeds the
# threshold, the segmenter has already opened a new segment. Rotating here
# gives that new segment a fresh trace_id to bind to instead of staying
# glued to the original segment via trace stickiness. Suppressed mid-tool.
maybe_rotate_root

case "$EVENT" in
    SessionStart)          handle_session_start ;;
    UserPromptSubmit)      handle_user_prompt_submit ;;
    SubagentStart)         handle_subagent_start ;;
    SubagentStop)          handle_subagent_stop ;;
    TaskCreated)           handle_task_created ;;
    TaskCompleted)         handle_task_completed ;;
    Stop)                  handle_stop ;;
    PreToolUse)            handle_pre_tool_use ;;
    PostToolUse)           handle_post_tool_use ;;
    PostToolUseFailure)    handle_post_tool_use_failure ;;
    PermissionDenied)      handle_permission_denied ;;
    PermissionRequest)     handle_permission_request ;;
    StopFailure)           handle_stop_failure ;;
    PreCompact)            handle_pre_compact ;;
    PostCompact)           handle_post_compact ;;
    InstructionsLoaded)    handle_instructions_loaded ;;
    TeammateIdle)          handle_teammate_idle ;;
    Notification)          handle_notification ;;
    CwdChanged)            handle_cwd_changed ;;
    WorktreeCreate)        handle_worktree_create ;;
    WorktreeRemove)        handle_worktree_remove ;;
    SessionEnd)            handle_session_end ;;
    *)                     exit 0 ;;
esac

# Record this event's timestamp so the next invocation can detect idle gaps.
record_event_ns

exit 0
