#!/bin/bash
set -euo pipefail
# UserPromptSubmit hook: Route requests to appropriate agents/skills.
# v2: Injects full routing table ONCE per session, compact reminders afterward.
# Saves ~1,400 tokens per message after the first (95% context reduction).
# stdout is injected as context into the conversation.
#
# CONFIG-AWARE: Sources .claude-agents.conf to build routing table dynamically.
# AUTO-DISCOVERY: Scans for project-specific agents/skills (regular files, not symlinks).
# FALLBACK: If no config found, emits hardcoded table for backwards compatibility.

# ---------------------------------------------------------------------------
# Resolve project directory
# ---------------------------------------------------------------------------
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(pwd)}"
CONF_FILE="$PROJECT_DIR/.claude/.claude-agents.conf"
MARKER_FILE="$PROJECT_DIR/.claude/.triage-full-emitted"

# ---------------------------------------------------------------------------
# V2d: Check for stale verification-pending breadcrumb
# ---------------------------------------------------------------------------
BREADCRUMB_FILE="${PROJECT_DIR}/.claude/verification-pending"
if [ -f "$BREADCRUMB_FILE" ]; then
  BREADCRUMB_AGE=$(( $(date +%s) - $(stat -f %m "$BREADCRUMB_FILE" 2>/dev/null || stat -c %Y "$BREADCRUMB_FILE" 2>/dev/null || echo 0) ))
  if [ "${BREADCRUMB_AGE:-0}" -gt 3600 ]; then
    BREADCRUMB_SKILL=$(head -1 "$BREADCRUMB_FILE" 2>/dev/null || echo "unknown")
    echo "Previous $BREADCRUMB_SKILL run did not complete verification. Run /completion-verifier manually if needed."
    rm -f "$BREADCRUMB_FILE" 2>/dev/null || true
  fi
fi

# ---------------------------------------------------------------------------
# Conversational filter — skip routing for short follow-up messages
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Step 1: Autopilot intercept — runs FIRST, before any filtering
# ---------------------------------------------------------------------------
# Claude Code delivers the prompt ONLY as the UserPromptSubmit hook's stdin
# JSON ({"hook_event_name":"UserPromptSubmit","prompt":"...", ...}); it never
# sets CLAUDE_USER_PROMPT. Read stdin first; the env var stays as a fallback
# for callers that set it by hand. `read -t 1` means an inherited stdin that
# never closes cannot wedge the hook, and python3 runs only when stdin carried
# something. The value is exported so every child reader (registry fallback,
# decisions-routing.py) sees the same prompt.
_stdin_prompt=""
_stdin_raw=""
if [ ! -t 0 ]; then
    IFS= read -r -d '' -t 1 _stdin_raw || true
fi
if [ -n "$_stdin_raw" ] && command -v python3 >/dev/null 2>&1; then
    _stdin_prompt=$(printf '%s' "$_stdin_raw" | python3 -c '
import json, sys
try:
    d = json.loads(sys.stdin.read())
    p = d.get("prompt") if isinstance(d, dict) else None
    if isinstance(p, str):
        sys.stdout.write(p)
except Exception:
    pass
' 2>/dev/null || true)
fi
USER_MSG="${_stdin_prompt:-${CLAUDE_USER_PROMPT:-}}"
export CLAUDE_USER_PROMPT="$USER_MSG"
# A background-task completion notice (Claude Code delivers it through
# UserPromptSubmit as "<task-notification>…", sometimes behind a
# "[SYSTEM NOTIFICATION - NOT USER INPUT]" reminder) is not user input: a
# sub-agent's result text must never be routed ("CRITICAL INCIDENT", /fix …).
case "${USER_MSG#"${USER_MSG%%[![:space:]]*}"}" in
    '<task-notification>'*) exit 0 ;;
    *'[SYSTEM NOTIFICATION - NOT USER INPUT]'*'<task-notification>'*) exit 0 ;;
esac
WORKFLOW_STATE="$PROJECT_DIR/.claude/.workflow-state.json"
if [ -f "$WORKFLOW_STATE" ]; then
    _ap_mode=$(python3 -c "import json; print(json.load(open('$WORKFLOW_STATE')).get('mode',''))" 2>/dev/null || echo "")
    if [ "$_ap_mode" = "autopilot" ]; then
        # Auto-pause stale workflows (older than 24 hours)
        _ap_age=$(python3 -c "
import json, datetime
s = json.load(open('$WORKFLOW_STATE'))
started = s.get('started_at','')
if started:
    dt = datetime.datetime.fromisoformat(started.replace('Z','+00:00'))
    age_hours = (datetime.datetime.now(datetime.timezone.utc) - dt).total_seconds() / 3600
    print(int(age_hours))
else:
    print(0)
" 2>/dev/null || echo "0")
        if [ "${_ap_age:-0}" -gt 24 ]; then
            # Stale — auto-pause and fall through to normal routing
            python3 << PYEOF
import json
path = "$WORKFLOW_STATE"
with open(path) as f: s = json.load(f)
s["mode"] = "paused"
with open(path, "w") as f: json.dump(s, f, indent=2)
PYEOF
            echo "Autopilot auto-paused (stale — started ${_ap_age}h ago). Resume with /autopilot."
            # Fall through to normal routing below
        else
            # Active and fresh — route to autopilot
            _ap_phase=$(python3 -c "import json; print(json.load(open('$WORKFLOW_STATE')).get('phase','assess'))" 2>/dev/null || echo "assess")
            _ap_item=$(python3 -c "import json; i=json.load(open('$WORKFLOW_STATE')).get('current_item'); print(f'#{i[\"number\"]} {i[\"title\"]}' if i else 'none')" 2>/dev/null || echo "none")
            cat <<AUTOPILOT
AUTOPILOT ACTIVE — phase: $_ap_phase | item: $_ap_item

Continue the /autopilot workflow. Read .claude/.workflow-state.json for full context.

If the user says "stop", "pause", or "exit autopilot": set mode to "paused" in workflow state and stop.
If the user gives a specific unrelated instruction: pause autopilot and handle their request normally.
Otherwise: continue from current phase.
AUTOPILOT
            exit 0
        fi
    fi
fi

# ---------------------------------------------------------------------------
# Step 1.5: /goal intercept — runs after autopilot intercept, before filtering
# ---------------------------------------------------------------------------
# /goal is single-objective, speed-first. /autopilot is multi-issue, rigor-first.
# When /goal is active, route follow-ups back to it so the loop continues without
# the user having to retype "/goal" each turn.
GOAL_STATE="$PROJECT_DIR/.claude/.goals/current.json"
if [ -f "$GOAL_STATE" ]; then
    _goal_status=$(python3 -c "import json; print(json.load(open('$GOAL_STATE')).get('status',''))" 2>/dev/null || echo "")
    # Honor explicit lifecycle commands first — let them re-enter /goal directly
    if echo "$USER_MSG" | grep -qiE '^\s*/goal\b'; then
        : # Fall through to normal routing — /goal subcommand handling lives in the skill
    elif [ "$_goal_status" = "active" ]; then
        # Active goal — route follow-ups back to /goal unless user clearly switched intent
        if echo "$USER_MSG" | grep -qiE 'stop|pause|exit goal|cancel goal|abort goal|clear goal'; then
            echo "GOAL ACTIVE — user requested stop/pause. Use the Skill tool to invoke the \"goal\" skill with arg 'pause' (or 'clear' if explicitly cancelled)."
            exit 0
        elif echo "$USER_MSG" | grep -qiE '^\s*/(autopilot|fix|implement|planning|qa|deploy|ship|pr|incident|ci-fix|review|sre|setup|onboard|calibrate|scan|share)\b'; then
            # Explicit different slash command — pause goal, fall through to normal routing
            python3 - "$GOAL_STATE" <<'PYEOF' 2>/dev/null || true
import json, sys
p = sys.argv[1]
with open(p) as f: g = json.load(f)
g["status"] = "paused"
g.setdefault("stops", {})["auto_continue"] = False
with open(p, "w") as f: json.dump(g, f, indent=2)
PYEOF
            echo "Goal auto-paused — user invoked a different workflow. Resume with /goal resume."
        else
            _goal_obj=$(python3 -c "import json; print(json.load(open('$GOAL_STATE')).get('objective',''))" 2>/dev/null || echo "")
            cat <<GOAL
GOAL ACTIVE — "$_goal_obj"

Continue the /goal workflow. Read .claude/.goals/current.json for state, evidence, and next subtask.
Pick the next concrete action, execute it, capture evidence, update state. Stop only at PR creation.

If the user says "stop", "pause", or "clear goal": invoke /goal pause (or /goal clear).
If the user gives an unrelated instruction: pause goal and handle their request normally.
GOAL
            exit 0
        fi
    fi
fi

# ---------------------------------------------------------------------------
# Step 2: Conversational filter — skip routing for short follow-ups
# ---------------------------------------------------------------------------
# When the user says "ok", "why?", "what are you doing", etc., injecting the
# full routing table disrupts in-progress work and can cause the model to stall.
if [ -n "$USER_MSG" ]; then
    WORD_COUNT=$(echo "$USER_MSG" | wc -w | tr -d ' ')
    if [ "$WORD_COUNT" -lt 8 ]; then
        # Greetings → /onboard
        if echo "$USER_MSG" | grep -qiE '^(hey|hi|hello|yo|sup|help|what should|what can|what.s up|good morning|howdy|what.s new|status|brief)'; then
            echo "MANDATORY: Use the Skill tool to invoke the \"onboard\" skill NOW. Do not respond with a greeting. Do not say hi back. Invoke the skill immediately with no other output."
            exit 0
        # Explicit /pr command → precheck gate (before keyword fallthrough)
        elif echo "$USER_MSG" | grep -qiE '^\s*/pr(\s|$)'; then
            if [ -f "$PROJECT_DIR/tests/run.sh" ]; then
                _precheck_ok=false
                if [ -f "$PROJECT_DIR/.claude/.precheck-passed" ]; then
                    _pc_ts=$(awk '{print $1}' "$PROJECT_DIR/.claude/.precheck-passed" 2>/dev/null || echo "0")
                    _pc_commit=$(awk '{print $2}' "$PROJECT_DIR/.claude/.precheck-passed" 2>/dev/null || echo "")
                    _current_commit=$(cd "$PROJECT_DIR" && git rev-parse --short HEAD 2>/dev/null || echo "")
                    _pc_age=$(( $(date +%s) - ${_pc_ts:-0} ))
                    if [ "$_pc_commit" = "$_current_commit" ] && [ "$_pc_age" -lt 1800 ]; then
                        _precheck_ok=true
                    fi
                fi
                if ! $_precheck_ok; then
                    echo "⛔ PRECHECK REQUIRED. Run /precheck before /pr on toolkit projects."
                    echo "Use the Skill tool to invoke the \"precheck\" skill NOW. Do NOT invoke /pr until precheck passes."
                    exit 0
                fi
            fi
            : # Fall through — let harness handle /pr normally
        # ANY keyword that matches a workflow → fall through to pattern matching
        elif echo "$USER_MSG" | grep -qiE 'down|outage|crash|500|broke|fail|error|slow|timeout|incident|prod|deploy|fix|bug|build|add|create|implement|plan|test|lint|review|pr|merge|push|commit|restart|start|stop|check|health|debug|ship|release|refactor|migrate|search|find|where|show|login|auth|can.t|cannot|unable|exhaust|regress|wrong|broken|validate|verify|calibrate|autopilot|explain|how does|research|wiki|knowledge.base|deep.dive|compare|understand'; then
            : # Fall through — pattern matching in compact section will handle it
        # Explicit slash commands always get routed
        elif echo "$USER_MSG" | grep -qiE '^\s*/'; then
            : # Fall through to routing
        else
            exit 0  # Conversational follow-up — no routing needed
        fi
    fi
fi

# ---------------------------------------------------------------------------
# Non-engineer role detection — route vague messages to /welcome
# ---------------------------------------------------------------------------
USER_ROLE=""
if [ -f "$CONF_FILE" ]; then
    USER_ROLE=$(grep '^USER_ROLE=' "$CONF_FILE" 2>/dev/null | head -1 | sed 's/^USER_ROLE="//' | sed 's/"$//' || true)
fi

# Non-engineer roles get /welcome for vague/greeting messages
if [ -n "$USER_ROLE" ] && [ "$USER_ROLE" != "engineer" ] && [ "$USER_ROLE" != "dev" ] && [ "$USER_ROLE" != "developer" ]; then
    if [ -n "$USER_MSG" ]; then
        WORD_COUNT_CHECK=$(echo "$USER_MSG" | wc -w | tr -d ' ')
        # Vague/greeting messages from non-engineers → /welcome
        if [ "$WORD_COUNT_CHECK" -lt 8 ]; then
            if echo "$USER_MSG" | grep -qiE '^(hey|hi|hello|yo|sup|help|what|how|who)' && \
               ! echo "$USER_MSG" | grep -qiE '^\s*/'; then
                echo "NON-ENGINEER WELCOME — Role: $USER_ROLE"
                echo "Route to /welcome skill. This user is a $(echo "$USER_ROLE" | tr '-' ' '). Show the role-appropriate menu."
                echo "Do NOT show the full routing table. Do NOT mention agents, skills, hooks, or model tiers."
                date +%s > "$MARKER_FILE" 2>/dev/null || true
                exit 0
            fi
        fi
    fi
fi


# ---------------------------------------------------------------------------
# Determine: full table or compact reminder?
# ---------------------------------------------------------------------------
needs_full=false

# No marker → first message this session → need full table
if [ ! -f "$MARKER_FILE" ]; then
    needs_full=true
else
    # Check marker freshness (re-inject if stale >2 hours)
    if [ "$(uname)" = "Darwin" ]; then
        marker_age=$(( $(date +%s) - $(stat -f%m "$MARKER_FILE") ))
    else
        marker_age=$(( $(date +%s) - $(stat -c%Y "$MARKER_FILE") ))
    fi
    if [ "$marker_age" -gt 7200 ]; then
        needs_full=true
    fi
fi

# Force full table if user is asking about available tools/skills/agents
if [ -n "$USER_MSG" ]; then
    if echo "$USER_MSG" | grep -qiE '(what|which|list|show|available).*(skill|agent|tool|command|can I|can you)'; then
        needs_full=true
    fi
fi

# ---------------------------------------------------------------------------
# COMPACT ROUTING — pattern-matched direct routing for ALL workflows
# Checks patterns in priority order. First match wins.
#
# Structure (P5b, #610 — see docs/guides/triage-router-decisions.md):
#   route_text <key>   — the ONE place routing text lives. Both the regex
#                        ladder and the Arth Decisions path emit through it, so the two
#                        can never drift (suite 70 pins byte-identity).
#   regex_route        — today's ladder, side-effect free: sets REGEX_ROUTE
#                        to a route_text key (or leaves it empty).
#   Arth Decisions step           — after explicit slash commands, before the ladder is
#                        emitted. off → never invoked (byte-identical to
#                        origin/main). shadow → asks with --old-decision,
#                        ignores the answer, emits the regex result. enforce →
#                        acts on a route at/above the act threshold, otherwise
#                        the regex result.
# ---------------------------------------------------------------------------

# _pr_precheck_blocked — toolkit projects must run /precheck before /pr.
# Returns 0 (and emits the block message) when the gate blocks, 1 otherwise.
_pr_precheck_blocked() {
    [ -f "$PROJECT_DIR/tests/run.sh" ] || return 1
    local _precheck_ok=false _pc_ts _pc_commit _current_commit _pc_age
    if [ -f "$PROJECT_DIR/.claude/.precheck-passed" ]; then
        _pc_ts=$(awk '{print $1}' "$PROJECT_DIR/.claude/.precheck-passed" 2>/dev/null || echo "0")
        _pc_commit=$(awk '{print $2}' "$PROJECT_DIR/.claude/.precheck-passed" 2>/dev/null || echo "")
        _current_commit=$(cd "$PROJECT_DIR" && git rev-parse --short HEAD 2>/dev/null || echo "")
        _pc_age=$(( $(date +%s) - ${_pc_ts:-0} ))
        # Valid if: same commit AND less than 30 minutes old
        if [ "$_pc_commit" = "$_current_commit" ] && [ "$_pc_age" -lt 1800 ]; then
            _precheck_ok=true
        fi
    fi
    if $_precheck_ok; then
        return 1
    fi
    echo "⛔ PRECHECK REQUIRED. This is a toolkit project — run /precheck before creating a PR."
    echo "Use the Skill tool to invoke the \"precheck\" skill NOW. Do NOT invoke /pr until precheck passes."
    return 0
}

# route_text <key> — single source of routing text (regex ladder AND Arth Decisions path).
# Keys are the 14 Arth Decisions options from hooks/decisions/route.json plus the ladder's
# variants (incident-prod, incident-perf, bug-fix-issue) and the routes the
# question does not know yet (git-ops, ops, frontend, backend, goal, autopilot,
# calibrate, advisor). Always returns 0 (set -e safe); unknown key prints nothing.
route_text() {
    case "$1" in
        incident)
            echo "CRITICAL INCIDENT. Use the Skill tool to invoke the \"incident\" skill NOW with the user's description. Do not ask questions." ;;
        incident-prod)
            echo "PRODUCTION ISSUE. Use the Skill tool to invoke the \"incident\" skill with the user's description." ;;
        incident-perf)
            echo "PERFORMANCE INCIDENT. Use the Skill tool to invoke the \"incident\" skill with the user's description." ;;
        ci-fix)
            echo "CI FAILURE. Use the Skill tool to invoke the \"ci-fix\" skill. It handles 3-attempt diagnosis and fix." ;;
        bug-fix-issue)
            echo "BUG FIX. Use the Skill tool to invoke the \"fix\" skill with the user's description. Formal pipeline: root cause → scope lock → behavior contract → test." ;;
        bug-fix)
            echo "BUG FIX. Use the Skill tool to invoke the \"fix\" skill with the user's description." ;;
        pr-creation)
            # Precheck gate: if this is a toolkit project, require /precheck first
            if ! _pr_precheck_blocked; then
                echo "CREATE PR. Use the Skill tool to invoke the \"pr\" skill. It runs QA first, then creates the PR."
            fi ;;
        implementation)
            echo "IMPLEMENTATION. Use the Skill tool to invoke the \"implement\" skill. It reads the plan from .claude/plans/ and spawns dev agents." ;;
        feature-planning)
            echo "FEATURE DEVELOPMENT. Use the Skill tool to invoke the \"planning\" skill with the feature name extracted from the user's description. This spawns PM + architect to create an implementation plan." ;;
        qa-testing)
            echo "QA. Use the Skill tool to invoke the \"qa\" skill. Modes: /qa (commit), /qa full (comprehensive), /qa staging, /qa prod." ;;
        code-review)
            echo "CODE REVIEW. Use the Skill tool to invoke the \"review-pr\" skill. Auto-detects bug fix vs feature PR." ;;
        research)
            echo "RESEARCH. Use the Skill tool to invoke the \"wiki-knowledge-base\" skill. Commands: /wiki-knowledge-base init <topic>, /wiki-knowledge-base ingest <topic>, /wiki-knowledge-base query <topic> -- <question>, /wiki-knowledge-base lint <topic>, /wiki-knowledge-base status." ;;
        sre-ops)
            echo "SRE. Use the Skill tool to invoke the \"sre\" skill. Commands: /sre status, /sre health, /sre logs, /sre deploy-check, /sre debug." ;;
        restart)
            echo "RESTART. Use the Skill tool to invoke the \"restart\" skill to restart local dev servers." ;;
        codebase-search)
            echo "CODEBASE SEARCH. Spawn an explore-light agent (Haiku, 1x cost) to search the codebase. Do NOT search yourself — delegate to explore-light." ;;
        git-ops)
            echo "GIT OPS. Spawn an ops agent (Haiku, 1x cost) to handle git operations. Do NOT do git ops yourself — delegate to ops." ;;
        ops)
            echo "OPS. Spawn an ops agent (Haiku, 1x cost) to run the command." ;;
        frontend)
            echo "FRONTEND. Spawn a frontend agent (Sonnet, 10x) for UI/frontend code changes." ;;
        backend)
            echo "BACKEND. Spawn a backend agent (Sonnet, 10x) for backend/API code changes." ;;
        code-change)
            # Arth Decisions-only key (the ladder resolves frontend/backend itself). Text from feat/decisions-routing.
            echo "CODE CHANGE. Determine if frontend or backend, then spawn the appropriate agent (Sonnet, 10x)." ;;
        goal)
            echo "GOAL. Use the Skill tool to invoke the \"goal\" skill. It runs a fast, speed-first loop on ONE freeform objective: scout the codebase, propose approach, execute action-by-action, capture evidence, stop at PR. Different from /autopilot (which works a ranked backlog with full risk gating). Use /goal when the destination is clear but the path is not." ;;
        autopilot)
            echo "AUTOPILOT. Use the Skill tool to invoke the \"autopilot\" skill. It picks up issues, implements, QAs, and creates PRs autonomously." ;;
        calibrate)
            echo "CALIBRATE. Use the Skill tool to invoke the \"calibrate\" skill. It deep-learns the project and configures MCP servers, agents, skills, and workflows." ;;
        advisor)
            printf 'ADVISOR MODE. This task needs careful execution — use the Anthropic advisor strategy:\n'
            printf '1. ADVISOR — Spawn the `architect` agent (Opus). Task: review the request, identify risks\n'
            printf '   and edge cases, write a concise execution brief (scope, constraints, ordered steps,\n'
            printf '   what NOT to touch). Do NOT implement — advisor output only.\n'
            printf '2. EXECUTOR — Once you have the brief, spawn the appropriate agent (frontend/backend/ops/sre)\n'
            printf '   with the advisor brief prepended to context. Execute following the brief exactly.\n'
            printf '   Report any deviations before acting on them.\n'
            printf 'Cost: ~25x (small Opus brief + Sonnet execution) vs 60x Opus-only. Same quality, lower cost.\n' ;;
        architecture)
            echo "ARCHITECTURE. Spawn an architect agent (Opus, 60x — expensive). Only use for genuine architecture decisions, not for implementation." ;;
        *)
            : ;;
    esac
    return 0
}

# decisions_old_decision <regex-key> — canonicalise a ladder key to the question's
# option space for --old-decision (decisions-guard §3 shadow: "passes --old-decision").
# Variants collapse to their option; routes the question lacks (git-ops, ops,
# goal, autopilot, calibrate, advisor) are passed verbatim so `decisions.sh compare`
# shows the real disagreement instead of hiding it behind `none`.
decisions_old_decision() {
    case "$1" in
        incident-prod|incident-perf) echo "incident" ;;
        bug-fix-issue)               echo "bug-fix" ;;
        frontend|backend)            echo "code-change" ;;
        "")                          echo "none" ;;
        *)                           echo "$1" ;;
    esac
}

# router_task_type <decisions-route-option> — Arth Decisions' route → the Arth Router's TaskType
# (R1: sent as task.type_hint). Prints nothing for none / uncertain / unknown:
# no hint, the router's own classifier decides. The router's taxonomy is what
# KIND of model work follows, not which skill runs it:
#   incident → bug_fix. /incident's actual work is diagnosis: read the
#     evidence, find what broke, fix it. The router's `ops` band is mechanical
#     work (deploy, logs, restart, git) and its effort rule hands ops the
#     LOWEST effort unless complexity is high — the wrong lane for a live
#     incident. The router's guard floors are the structural backstop (high
#     risk / high blast radius / a protected path lift effort and quality
#     whatever the task type), but the type itself should name the work.
#   ci-fix, sre-ops, restart → ops (the router files deploy / logs / CI /
#     infra / restart there); pr-creation → ops too — /pr is git + gh
#     mechanics and the router's classifier already files commit / push / merge
#     under ops; `general` would throw the judgment away.
#   feature-planning, architecture → planning (both are design work: the
#     router's planning patterns include architect / system design).
#   implementation, code-change → implementation.
router_task_type() {
    case "$1" in
        bug-fix|incident)                  echo "bug_fix" ;;
        feature-planning|architecture)     echo "planning" ;;
        implementation|code-change)        echo "implementation" ;;
        code-review)                       echo "code_review" ;;
        qa-testing)                        echo "testing" ;;
        research)                          echo "research" ;;
        codebase-search)                   echo "lookup" ;;
        ci-fix|sre-ops|restart|pr-creation) echo "ops" ;;
        *)                                 : ;;
    esac
    return 0
}

# regex_route — today's pattern ladder, side-effect free. Sets REGEX_ROUTE to
# a route_text key on the first match; leaves it empty when nothing matches.
# Order is the pre-Arth Decisions order EXCEPT implementation now precedes feature
# planning (kept from feat/decisions-routing: "implement the plan" used to hit
# the planning regex's `implement.*(a|the|new)` first). The branch's regex
# broadening (bare `research`, `architect`, `versus`, `should.we.use`) is NOT
# applied: it changes the ARTH_DECISIONS_MODE=off path, widens false positives (any
# message mentioning "research" or "architect" would be routed) and the
# branch's own doc reported 12/13 on suite 09 with it. Semantic recall is
# Arth Decisions' job (enforce mode), not the regexes'.
regex_route() {
    REGEX_ROUTE=""

    # ===================================================================
    # PRIORITY 1: INCIDENTS (urgent — act immediately)
    # ===================================================================

    # Critical production incidents → /incident
    if echo "$USER_MSG" | grep -qiE 'down|outage|crash|data.?loss|security.?breach|breach|corrupt|site.*(not|is).*(work|respond)|can.?t.*(access|reach|connect|login|log.?in|sign.?in)|service.*(unavail|unreach)|users?.*(can.?t|cannot|unable)'; then
        REGEX_ROUTE="incident"; return 0
    fi

    # Production/staging errors → /incident
    if echo "$USER_MSG" | grep -qiE '(prod|production|staging|live).*(error|issue|problem|broken|slow|timeout|degrad)|50[0-4].?(error|in prod|in staging)|gateway.?timeout|bad.?gateway|service.?unavail'; then
        REGEX_ROUTE="incident-prod"; return 0
    fi

    # Performance issues → /incident
    if echo "$USER_MSG" | grep -qiE '(extremely|very|super).?slow|latency.*(spike|increas|high)|memory.?(leak|spike|full)|cpu.*(spike|100|high)|disk.?(full|space)|connection.?(pool|exhaust|limit)|exhaust|out.?of.?(memory|connections|space)'; then
        REGEX_ROUTE="incident-perf"; return 0
    fi

    # ===================================================================
    # PRIORITY 2: CI/CD (broken pipeline — needs fast fix)
    # ===================================================================

    # CI failures → /ci-fix
    if echo "$USER_MSG" | grep -qiE 'ci.*(fail|broke|red|down)|pipeline.*(fail|broke|error)|build.*(fail|broke|error)|actions.*(fail|red)|workflow.*(fail|error)|tests?.*(fail|broke).*(ci|pipeline|actions)|lint.*(fail|error).*(ci|pipeline)|type.*(error|fail).*(ci|pipeline)|checks?.*(fail|red)|fail.*(in|on).*(ci|pipeline|actions|workflow)'; then
        REGEX_ROUTE="ci-fix"; return 0
    fi

    # ===================================================================
    # PRIORITY 3: BUG FIXES (broken code — needs formal pipeline)
    # ===================================================================

    # Bug fix with issue reference → /fix #N
    if echo "$USER_MSG" | grep -qiE 'fix.*(issue|bug|ticket|#[0-9])|#[0-9]+.*(fix|bug|broken|regression)|resolve.*(issue|bug|#[0-9])|close.*(issue|bug|#[0-9])'; then
        REGEX_ROUTE="bug-fix-issue"; return 0
    fi

    # Bug fix without issue reference → /fix
    if echo "$USER_MSG" | grep -qiE 'fix.*(bug|crash|error|regression|issue|broken)|debug.*(this|the|a|why)|why.*(crash|fail|error|broken|wrong)|broken.*(feature|endpoint|page|button|form|api|login|auth)|regression.*(in|on|with|from)|not.?working.*(correct|proper|right|anymore)|stopped.?working|wrong.*(output|result|behavior|response)|(page|endpoint|feature|api|login|form|button).*(is|are).*(broken|wrong|not working)|there.?s.?a.?(bug|regression|issue|problem)'; then
        REGEX_ROUTE="bug-fix"; return 0
    fi

    # ===================================================================
    # PRIORITY 4: PR CREATION (ship code — before feature check so "create a PR" doesn't match feature)
    # ===================================================================

    # Create PR → /pr (with precheck gate for toolkit projects — in route_text)
    # "pr" must be a whole word: "create .claude/knowledge/probe.txt" is not a PR.
    if echo "$USER_MSG" | grep -qiE '(create|make|open|submit).*(a |the )?prs?([^a-z0-9]|$)|push.*(and|&).*(prs?([^a-z0-9]|$)|pull)|ship.*(this|it|the code|changes)|ready.?to.?(ship|merge|pr)|let.?s.?(ship|pr|merge|push)|merge.*(this|it|the|my)'; then
        REGEX_ROUTE="pr-creation"; return 0
    fi

    # ===================================================================
    # PRIORITY 5a: IMPLEMENTATION (from existing plan — checked BEFORE feature planning)
    # ===================================================================

    # Implement from existing plan → /implement
    if echo "$USER_MSG" | grep -qiE 'implement.*(plan|the plan|from plan)|build.*(from plan|the plan)|start.*(implement|building|coding)|execute.*(the plan|plan)|let.?s.?(code|implement|build).?it|ready.?to.?(build|implement|code)|go.?ahead.?(and)?.?(build|implement|code)'; then
        REGEX_ROUTE="implementation"; return 0
    fi

    # ===================================================================
    # PRIORITY 5b: FEATURE DEVELOPMENT (new work — needs planning)
    # ===================================================================

    # New feature → /planning (exclude PR-related phrases)
    if echo "$USER_MSG" | grep -qiE 'build.*(a|the|new|me)|create.*(a|the|new|me).*(feature|endpoint|page|component|system|service|module|api|app)|add.*(a|the|new|feature|support|ability|endpoint|page|component|functionality)|implement.*(a|the|new)|develop.*(a|the|new)|make.*(a|the|new)|design.*(a|the|new|system)|plan.*(a|the|new|feature|how)|new.?feature|feature.?request|i.?want.*(to add|to build|to create|a new)|let.?s.*(build|create|add|make|design)|we.?need.*(a|to add|to build|to create)'; then
        REGEX_ROUTE="feature-planning"; return 0
    fi

    # ===================================================================
    # PRIORITY 5: QA & REVIEW (validation — before shipping)
    # ===================================================================

    # Run tests/QA → /qa
    if echo "$USER_MSG" | grep -qiE 'run.*(test|qa|check|validat|lint|type.?check)|test.*(this|it|everything|all|the)|check.*(quality|code|if.*work|if.*pass)|validate|verify.*(this|the|code|changes|it)|does.*(this|it).*(work|pass)|make.?sure.*(it|this|everything).*(work|pass)|qa.*(this|check|run|full)|are.*(tests|checks).*(pass|green)'; then
        REGEX_ROUTE="qa-testing"; return 0
    fi

    # Review PR → /review-pr
    if echo "$USER_MSG" | grep -qiE 'review.*(pr|pull|code|this|the|my|changes|diff)|code.?review|check.*(my|the|this).*(pr|code|changes|diff)|look.?(at|over).*(my|the|this).*(pr|code|changes)|pr.*(review|feedback)|give.*(feedback|review)'; then
        REGEX_ROUTE="code-review"; return 0
    fi

    # ===================================================================
    # PRIORITY 6: RESEARCH & KNOWLEDGE (domain research, topic wikis)
    # ===================================================================

    # Research / knowledge base → /wiki-knowledge-base
    if echo "$USER_MSG" | grep -qiE 'research.*(about|into|on|topic|domain|competitor|vendor|api|technology)|wiki.*(init|ingest|query|lint|status|create|build|start)|knowledge.?base|deep.?dive|learn.*(about|more about)|understand.*(how|what|why).*before|competitive.?analysis|domain.?(research|knowledge|context)|compare.*(vendor|api|option|approach|provider)|what.*(do we know|have we learned).*about'; then
        REGEX_ROUTE="research"; return 0
    fi

    # ===================================================================
    # PRIORITY 7: OPS & SRE (infrastructure, deployment, health)
    # ===================================================================

    # SRE operations → /sre
    if echo "$USER_MSG" | grep -qiE 'deploy.*(to|status|check|log)|check.*(deploy|health|status|infra|prod|staging)|health.?(check|status|endpoint)|infra.?(status|health|check)|service.?(status|health)|what.?s.*(the status|running|deployed)|is.*(prod|staging|deploy).*(ok|healthy|up|running)|show.*(logs|status|health|deploy)|monitor|uptime'; then
        REGEX_ROUTE="sre-ops"; return 0
    fi

    # Restart → /restart
    if echo "$USER_MSG" | grep -qiE 'restart.*(server|service|app|dev|local|frontend|backend)|stop.*(server|service|app)|start.*(server|service|app|dev)|kill.*(server|port|process)|server.*(not|isn.t).*(starting|running|responding)'; then
        REGEX_ROUTE="restart"; return 0
    fi

    # ===================================================================
    # PRIORITY 7: SEARCH & EXPLORE (codebase questions)
    # ===================================================================

    # Codebase search → explore-light agent (Haiku, cheap)
    if echo "$USER_MSG" | grep -qiE 'find.*(file|function|class|where|code|import|usage|reference|middleware|handler|route|endpoint|component)|search.*(for|the|codebase)|where.*(is|are|does|do)|show.*(me|the).*(file|code|function|class|import|route|endpoint|api|component)|how.*(does|is|do).*(this|the|it|the.*flow|payment|auth|login).*(work|implement|structured|flow)|what.*(file|function|class|module|service).*(is|has|contains|does)|look.?(up|for)|locate|grep.?for|explain.*(the|this|how)'; then
        REGEX_ROUTE="codebase-search"; return 0
    fi

    # ===================================================================
    # PRIORITY 8: GIT OPS (cheap operations)
    # ===================================================================

    # Git operations → ops agent (Haiku, cheap)
    if echo "$USER_MSG" | grep -qiE 'git.*(status|log|diff|branch|stash|pull|fetch|checkout|rebase|cherry)|commit.*(this|the|changes|code)|push.*(this|the|code|branch)|branch.*(create|switch|delete|list|name)|what.*(branch|commit|changed)|show.*(diff|changes|log|history)|stash|merge.*(branch|conflict|this)'; then
        REGEX_ROUTE="git-ops"; return 0
    fi

    # Run commands → ops agent
    if echo "$USER_MSG" | grep -qiE 'run.*(lint|build|format|clean|install|migrate|seed)|lint.*(this|the|code|all)|build.*(this|the|app|project)|format.*(this|the|code)|clean.*(cache|build|node_modules)|install.*(deps|dependencies|packages)|migrate.*(database|db|schema)|seed.*(database|db|data)'; then
        REGEX_ROUTE="ops"; return 0
    fi

    # ===================================================================
    # PRIORITY 9: CODE CHANGES (targeted edits)
    # ===================================================================

    # Frontend code changes → frontend agent
    if echo "$USER_MSG" | grep -qiE '(change|update|edit|modify|style|tweak|adjust).*(component|page|button|form|modal|ui|css|style|layout|header|footer|nav|sidebar|theme|color|font|icon|image)|frontend.*(change|update|fix)|ui.*(change|update|fix|tweak)|css.*(change|fix|update)|style.*(change|fix|update)|responsive|mobile.?(view|layout|design)'; then
        REGEX_ROUTE="frontend"; return 0
    fi

    # Backend code changes → backend agent
    if echo "$USER_MSG" | grep -qiE '(change|update|edit|modify|add).*(endpoint|route|api|model|schema|service|controller|middleware|migration|query|database)|backend.*(change|update|fix)|api.*(change|update|fix|add)|database.*(change|update|query|add)|model.*(change|update|add|field)|endpoint.*(change|update|add|remove)|migration.*(create|add|run)'; then
        REGEX_ROUTE="backend"; return 0
    fi

    # ===================================================================
    # PRIORITY 10: AUTONOMOUS & CALIBRATE
    # ===================================================================

    # Goal → /goal (single-objective, fast loop — different from /autopilot's queue)
    # Match explicit /goal slash, "set a goal", or "drive toward X" phrasing.
    if echo "$USER_MSG" | grep -qiE '^\s*/goal\b|set.*(a|my|the).*goal|goal.*to.*(make|cut|reduce|improve|achieve|hit|build|ship|finish)|drive.*(toward|to).*(target|goal)|focus.*(on|toward).*(one|a single).*(objective|goal)|work.*toward.*(this|that|one).*goal'; then
        REGEX_ROUTE="goal"; return 0
    fi

    # Autopilot → /autopilot
    if echo "$USER_MSG" | grep -qiE 'autopilot|auto.?pilot|work.*(on|through).*(issues|tickets|backlog)|pick.?up.*(issues|work|tickets)|be.*(a|my).*(junior|engineer|dev)|handle.*(the|my).*(backlog|issues|tickets)|autonomous|auto.?mode'; then
        REGEX_ROUTE="autopilot"; return 0
    fi

    # Calibrate → /calibrate
    if echo "$USER_MSG" | grep -qiE 'calibrate|setup.*(toolkit|agents|mcp)|configure.*(toolkit|agents|mcp)|learn.*(my|the|this).*(project|codebase)|scan.*(codebase|project)|what.*(tools|mcp|agents).*(need|should|install|recommend)'; then
        REGEX_ROUTE="calibrate"; return 0
    fi

    # ===================================================================
    # PRIORITY 10b: ADVISOR MODE (Anthropic advisor strategy — Opus brief + Sonnet execute)
    # ===================================================================

    # Advisor mode — risky/careful execution where Opus should plan before Sonnet acts.
    # Implements Anthropic's advisor strategy: Opus reasons once (short brief), Sonnet executes.
    # Near-Opus quality at ~25x cost vs 60x for Opus-only.
    if echo "$USER_MSG" | grep -qiE 'careful(ly)?|don.?t (break|mess|touch)|need.*(this|it).*(right|correct|perfect|clean).*(first|time)|risky|sensitive.*(change|code|area)|critical.*(path|code|area|section)|without.*(breaking|messing)|make.*(sure|certain).*(nothing|nothing).*(breaks)|advisor|advise|(get|need).*(this|it).*(right|correct).*(first.?time|time)'; then
        REGEX_ROUTE="advisor"; return 0
    fi

    # ===================================================================
    # PRIORITY 11: ARCHITECTURE (expensive — Opus, last resort)
    # ===================================================================

    # Architecture decisions → architect agent (Opus)
    if echo "$USER_MSG" | grep -qiE 'architect.*(this|the|a|system|service)|system.?design|how.?should.*(we|i).*(structure|design|architect|organize)|what.*(approach|pattern|architecture)|trade.?off|scale.*(this|the|system|service)|microservice|monolith|event.?driven|should.*(we|i).*(use|pick|choose).*(pattern|framework|approach)'; then
        REGEX_ROUTE="architecture"; return 0
    fi

    return 0
}

# ---------------------------------------------------------------------------
# DECISIONS ROUTE (P5b, #610) — semantic route via skills/_lib/decisions.sh
# ---------------------------------------------------------------------------
# Contract: skills/_lib/decisions-guard.md (§2 CLI, §3 ladder, §9 hook rules).
# Question: hooks/decisions/route.json. Helper: hooks/lib/decisions-routing.py
# (stdlib; the wrapper is the only caller of the API).
#
# Four small steps so every path can ask (first message, later message, and
# the Arth Router path — which used to exit before Arth Decisions ran):
#   decisions_route_resolve   — mode ladder, cheapest first, so the off path costs nothing:
#     1. ARTH_DECISIONS_ROUTE=0 — legacy kill switch, alias of ARTH_DECISIONS_MODE=off.
#     2. Nothing that could enable Arth Decisions exists (no ARTH_DECISIONS_MODE, no
#        .claude/.arth-decisions.env, no "decisions" key in qa-config.json or
#        ~/.arthai/config.json) → off without invoking anything.
#     3. Otherwise `decisions.sh mode --gate route` (one call) resolves the ladder.
#   decisions_route_ask_start — runs today's ladder (regex_route → REGEX_ROUTE, the
#     old_decision and the fallback in every mode), then starts the helper in
#     the BACKGROUND writing its one line to a temp file. Nothing starts when
#     the mode is off or the message is an explicit slash command (those
#     always win over Arth Decisions). Deadline: 3 s in hook context (ARTH_DECISIONS_CONTEXT=hook,
#     ARTH_DECISIONS_TIMEOUT_MS ≤ 3000), zero retries, no fallback hop; the helper kills a
#     wedged wrapper at 3.5 s, so the join below is bounded.
#   decisions_route_join      — waits for that process and reads `_decisions_line`.
#   decisions_route_act       — enforce + confidence ≥ act threshold + known option →
#     prints route_text for Arth Decisions' option and returns 0; otherwise returns 1
#     (shadow: the row is logged by the wrapper, the answer is ignored).
# Any failure anywhere → today's result, exit 0.
decisions_route_resolve() {
    [ -z "${_DECISIONS_RESOLVED:-}" ] || return 0   # once per hook run
    _DECISIONS_RESOLVED=1
    _decisions_mode="off"
    DECISIONS_SH=""
    DECISIONS_HELPER=""
    DECISIONS_QUESTION=""
    DECISIONS_QUESTION_ROUTER=""
    # New names first, then the legacy aliases (removed in 1.2.0); widened
    # inline so the off path still runs zero subprocesses. Fail-secure: an
    # explicit off (kill switch 0/off/false/no, or mode off) under EITHER name
    # wins over the other name.
    _dec_route="${ARTH_DECISIONS_ROUTE:-}"; _dec_route_old="${TRIAGE_USE_TYPESAFE:-}"    # legacy alias
    _dec_mode="${ARTH_DECISIONS_MODE:-}"; _dec_mode_old="${JEV_MODE:-}"                    # legacy alias
    _dec_legacy_env=".arth-jev.env"                                            # legacy alias
    _dec_keys='"(decisions|jev)"[[:space:]]*:'                                 # legacy alias
    _dec_killed=0
    for _dec_v in "$_dec_route" "$_dec_route_old"; do
        case "$_dec_v" in 0|[Oo][Ff][Ff]|[Ff][Aa][Ll][Ss][Ee]|[Nn][Oo]) _dec_killed=1 ;; esac
    done
    case "$_dec_mode_old" in [Oo][Ff][Ff]) _dec_mode=off ;; esac
    case "$_dec_mode" in [Oo][Ff][Ff]) _dec_mode=off ;; esac
    [ -n "$_dec_mode" ] || _dec_mode="$_dec_mode_old"
    if [ "$_dec_killed" = 0 ] && [ "$_dec_mode" != "off" ]; then
        if [ -n "$_dec_mode" ] || [ -f "$PROJECT_DIR/.claude/.arth-decisions.env" ] \
           || [ -f "$PROJECT_DIR/.claude/$_dec_legacy_env" ] \
           || grep -qsE "$_dec_keys" "$PROJECT_DIR/.claude/qa-config.json" "${HOME:-/nonexistent}/.arthai/config.json"; then
            # Where do the helper and the question live? install.sh symlinks
            # this hook into <project>/.claude/hooks/, so follow the link back
            # to the toolkit checkout (portable: no readlink -f on macOS), then
            # try the plugin root and the default toolkit path.
            _hook_self="${BASH_SOURCE[0]}"
            while [ -L "$_hook_self" ]; do
                _hook_link="$(readlink "$_hook_self" 2>/dev/null || true)"
                [ -n "$_hook_link" ] || break
                case "$_hook_link" in
                    /*) _hook_self="$_hook_link" ;;
                    *)  _hook_self="$(dirname "$_hook_self")/$_hook_link" ;;
                esac
            done
            _HOOK_DIR="$(cd "$(dirname "$_hook_self")" 2>/dev/null && pwd || echo "/nonexistent")"
            for _decisions_hooks in "$_HOOK_DIR" \
                              "${CLAUDE_PLUGIN_ROOT:-/nonexistent}/hooks" \
                              "${HOME:-/nonexistent}/.claude-agents/hooks"; do
                if [ -f "$_decisions_hooks/lib/decisions-routing.py" ] && [ -f "$_decisions_hooks/decisions/route.json" ]; then
                    DECISIONS_HELPER="$_decisions_hooks/lib/decisions-routing.py"
                    DECISIONS_QUESTION="$_decisions_hooks/decisions/route.json"
                    # R1/R2 bundle: route + the six judgments in ONE request.
                    # EVERY file the bundle lists must be present — the loader
                    # reads them all, and one missing file would lose the whole
                    # ask rather than just that judgment. A partial install
                    # (an older plugin build, a half-finished sync) therefore
                    # falls back to route.json alone, which is exactly the
                    # pre-R1 behaviour.
                    _decisions_bundle=1
                    for _decisions_q in route-router route-risk route-complexity \
                                  route-blast-radius route-tool-reliability \
                                  route-latency route-protected-path; do
                        [ -f "$_decisions_hooks/decisions/$_decisions_q.json" ] || _decisions_bundle=0
                    done
                    if [ "$_decisions_bundle" = "1" ]; then
                        DECISIONS_QUESTION_ROUTER="$_decisions_hooks/decisions/route-router.json"
                    fi
                    break
                fi
            done
            for _decisions_cand in "$PROJECT_DIR/.claude/skills/_lib/decisions.sh" \
                             "${CLAUDE_PLUGIN_ROOT:-/nonexistent}/skills/_lib/decisions.sh" \
                             "$_HOOK_DIR/../skills/_lib/decisions.sh" \
                             "${HOME:-/nonexistent}/.claude-agents/skills/_lib/decisions.sh"; do
                if [ -f "$_decisions_cand" ]; then
                    DECISIONS_SH="$_decisions_cand"
                    break
                fi
            done
            if [ -n "$DECISIONS_SH" ] && [ -n "$DECISIONS_HELPER" ] && command -v python3 >/dev/null 2>&1; then
                _decisions_mode=$(bash "$DECISIONS_SH" mode --gate route 2>/dev/null | head -n1 || true)
                case "$_decisions_mode" in
                    shadow|enforce) ;;
                    *) _decisions_mode="off" ;;
                esac
            fi
        fi
    fi
}

decisions_route_ask_start() {
    # One ask per hook run: when the Arth Router path already asked and then
    # fell through (router unreachable / denied), the answer is reused.
    [ -z "${_DECISIONS_ASKED:-}" ] || return 0
    _DECISIONS_ASKED=1
    _DECISIONS_LINE_FILE=""
    _DECISIONS_PID=""
    _decisions_line=""
    REGEX_ROUTE=""
    regex_route
    [ "${_decisions_mode:-off}" != "off" ] || return 0
    _decisions_question="$DECISIONS_QUESTION"
    if [ "${1:-}" = "router" ] && [ -n "${DECISIONS_QUESTION_ROUTER:-}" ]; then
        _decisions_question="$DECISIONS_QUESTION_ROUTER"
    fi
    if echo "$USER_MSG" | grep -qE '^[[:space:]]*/'; then
        return 0   # explicit slash command: routed by name, never by Arth Decisions
    fi
    _decisions_has_goal=false
    [ "${_goal_status:-}" = "active" ] && _decisions_has_goal=true
    _decisions_has_autopilot=false
    if [ "${_ap_mode:-}" = "autopilot" ] && [ "${_ap_age:-0}" -le 24 ]; then
        _decisions_has_autopilot=true
    fi
    _DECISIONS_LINE_FILE="$(mktemp 2>/dev/null || echo "/tmp/triage-decisions-$$.line")"
    # The hook's values must win under either name: new names plus the same
    # values under the legacy aliases (no conflict warning; until 1.2.0).
    _dec_timeout="${ARTH_DECISIONS_TIMEOUT_MS:-${JEV_TIMEOUT_MS:-3000}}"         # legacy alias
    _dec_child_mode="$_decisions_mode"
    _dec_child_env=(JEV_MODE="$_dec_child_mode" JEV_CONTEXT=hook JEV_TIMEOUT_MS="$_dec_timeout")  # legacy alias
    (
        CLAUDE_USER_PROMPT="$USER_MSG" \
        ARTH_DECISIONS_MODE="$_decisions_mode" ARTH_DECISIONS_CONTEXT="hook" ARTH_DECISIONS_TIMEOUT_MS="$_dec_timeout" \
        TRIAGE_HAS_GOAL="$_decisions_has_goal" TRIAGE_HAS_AUTOPILOT="$_decisions_has_autopilot" \
        ARTH_PROJ="$(basename "${PROJECT_DIR:-$PWD}")" ARTH_ORG="${ARTH_ORG:-default}" \
        env "${_dec_child_env[@]}" python3 "$DECISIONS_HELPER" --decisions-sh "$DECISIONS_SH" --question "$_decisions_question" \
            --old-decision "$(decisions_old_decision "$REGEX_ROUTE")" 2>/dev/null | head -n1 > "$_DECISIONS_LINE_FILE"
    ) &
    _DECISIONS_PID=$!
}

decisions_route_join() {
    [ -n "${_DECISIONS_PID:-}" ] || return 0
    _decisions_line=""
    wait "$_DECISIONS_PID" 2>/dev/null || true
    _decisions_line="$(head -n1 "$_DECISIONS_LINE_FILE" 2>/dev/null || true)"
    rm -f "$_DECISIONS_LINE_FILE" 2>/dev/null || true
    _DECISIONS_PID=""
}

decisions_route_act() {
    [ "${_decisions_mode:-off}" = "enforce" ] && [ -n "${_decisions_line:-}" ] || return 1
    _decisions_route="${_decisions_line#route=}"
    _decisions_route="${_decisions_route%% *}"
    _decisions_conf=$(printf '%s' "$_decisions_line" | sed -n 's/.*confidence=\([0-9][0-9.]*\).*/\1/p')
    _decisions_act=$(sed -n 's/.*"act"[[:space:]]*:[[:space:]]*\([0-9][0-9.]*\).*/\1/p' "$DECISIONS_QUESTION" 2>/dev/null | head -n1)
    [ -n "$_decisions_act" ] || _decisions_act="0.8"
    if [ -n "$_decisions_conf" ] && awk -v c="$_decisions_conf" -v t="$_decisions_act" 'BEGIN { exit !(c + 0 >= t + 0) }'; then
        case "$_decisions_route" in
            incident|ci-fix|bug-fix|pr-creation|feature-planning|implementation|qa-testing|code-review|research|sre-ops|restart|codebase-search|code-change|architecture)
                # Only the matching routing text — never the full table.
                route_text "$_decisions_route"
                return 0 ;;
            *)
                return 1 ;;  # none / uncertain / unknown → today's result
        esac
    fi
    return 1
}

# _decisions_level <key> <allowed…> — the value the helper put on the answer line for
# `key`, when it is one of the allowed words, else empty. The helper writes
# every key as ` key=value ` (with `id=` last), and writes "-" for a judgment
# it withheld, so an allow-list read is exact and hostile text cannot ride in.
_decisions_level() {
    local key="$1"; shift
    local allowed
    for allowed in "$@"; do
        case "$_decisions_line" in *" $key=$allowed "*) printf '%s' "$allowed"; return 0 ;; esac
    done
    return 0
}

# decisions_route_hint — R1/R2: Arth Decisions' answer → the Arth Router hint. Sets
#   _hint_type / _hint_conf                              the route and its confidence
#   _hint_risk / _hint_complexity                        (R1) the two bands
#   _hint_blast / _hint_toolrel / _hint_latency /
#   _hint_protected                                      (R2) the four judgments
#   _hint_send    1 only in enforce at/above the route's act threshold
#   _hint_reason  sent | shadow | below-act | no-route | no-answer   (logged on the row)
# Every judgment rides with the route hint only: no type ⇒ nothing is sent. The
# helper already replaced a level below its own confidence floor — and a noul
# between its flag and act probabilities — with "-".
decisions_route_hint() {
    _hint_type=""; _hint_risk=""; _hint_complexity=""; _hint_conf=""; _hint_send=""; _hint_id=""
    _hint_blast=""; _hint_toolrel=""; _hint_latency=""; _hint_protected=""
    _hint_reason="no-answer"
    [ -n "${_decisions_line:-}" ] || return 0
    _hint_route="${_decisions_line#route=}"
    _hint_route="${_hint_route%% *}"
    _hint_conf=$(printf '%s' "$_decisions_line" | sed -n 's/.*confidence=\([0-9][0-9.]*\).*/\1/p')
    _hint_id=$(printf '%s' "$_decisions_line" | sed -n 's/.* id=\([A-Za-z0-9-]*\).*/\1/p')
    _hint_type="$(router_task_type "$_hint_route")"
    if [ -z "$_hint_type" ] || [ -z "$_hint_conf" ]; then
        _hint_type=""; _hint_conf=""; _hint_reason="no-route"
        return 0
    fi
    _hint_risk="$(_decisions_level risk low medium high)"
    _hint_complexity="$(_decisions_level complexity low medium high)"
    # R2 — blast radius keeps the shared rubric's four level names; the router
    # maps them (isolated_file/feature_area → low/medium, shared_component/
    # infrastructure → high), so one rubric serves both sides.
    _hint_blast="$(_decisions_level blast isolated_file feature_area shared_component infrastructure)"
    _hint_toolrel="$(_decisions_level tool_rel low medium high)"
    _hint_latency="$(_decisions_level latency low medium high)"
    _hint_protected="$(_decisions_level protected true false)"
    _hint_act=$(sed -n 's/.*"act"[[:space:]]*:[[:space:]]*\([0-9][0-9.]*\).*/\1/p' "$DECISIONS_QUESTION" 2>/dev/null | head -n1)
    [ -n "$_hint_act" ] || _hint_act="0.8"
    if ! awk -v c="$_hint_conf" -v t="$_hint_act" 'BEGIN { exit !(c + 0 >= t + 0) }'; then
        _hint_reason="below-act"
    elif [ "${_decisions_mode:-off}" = "enforce" ]; then
        _hint_reason="sent"; _hint_send=1
    else
        _hint_reason="shadow"
    fi
}

# decisions_route_link — R1: the router's pick (model, effort, task_type, decision_id)
# and the hint land on the SAME route row, through the wrapper (decisions-guard §6;
# the hook never writes the log). Needs the row's id and a router answer.
decisions_route_link() {
    [ -n "${_hint_id:-}" ] && [ "${_hint_id:-}" != "-" ] && [ -s "${_ARTH_LINK_FILE:-/nonexistent}" ] || return 0
    _link_sent=false
    [ -n "${_hint_send:-}" ] && _link_sent=true
    bash "$DECISIONS_SH" router-link "$_hint_id" --router-file "$_ARTH_LINK_FILE" \
        --hint-sent "$_link_sent" --hint-reason "$_hint_reason" \
        ${_hint_type:+--type-hint "$_hint_type"} ${_hint_risk:+--risk "$_hint_risk"} \
        ${_hint_complexity:+--complexity "$_hint_complexity"} ${_hint_conf:+--confidence "$_hint_conf"} \
        ${_hint_blast:+--blast-radius "$_hint_blast"} \
        ${_hint_toolrel:+--tool-use-reliability-needed "$_hint_toolrel"} \
        ${_hint_latency:+--latency-sensitivity "$_hint_latency"} \
        ${_hint_protected:+--protected-path "$_hint_protected"} \
        >/dev/null 2>&1 || true
}

# ---------------------------------------------------------------------------
# Arth Router fast path (Level 3 dogfood; active only when ARTH_ROUTER_URL set)
# Substantive prompts get a live routing decision from the Arth Router.
# Falls through to the static ladder when the router is unreachable/denies.
# Insertion point: after the routing functions (it uses regex_route and the
# decisions_route_* helpers), before the compact/full dispatch. Runs on the first
# message of a session as well as later ones.
# ---------------------------------------------------------------------------
if [ -n "${ARTH_ROUTER_URL:-}" ] && [ -n "$USER_MSG" ]; then
    # R1/R2 — one classification: the Arth Router picks the model / harness /
    # platform / effort lane, and Arth Decisions' judgment (route → task type, plus risk,
    # complexity, blast radius, tool-use reliability needed, latency
    # sensitivity and protected path — ONE Arth Decisions request) drives that pick
    # instead of the router's keyword classifier. The ask starts in the
    # background.
    #   off     → no Arth Decisions process, request body byte-identical to before R1.
    #   shadow  → ask overlaps the router call; NO hint is sent (the router
    #             decides as today); the row records what would have been sent.
    #   enforce → the answer is needed first, so the ask is joined BEFORE the
    #             router request; the hint is sent only at/above the route's
    #             act threshold. Budget (hook: 5 s): the router's 2 s timeout
    #             shrinks with what Arth Decisions used, so Arth Decisions ≤3.5 s + router never
    #             crosses it.
    # Any Arth Decisions failure / timeout / open circuit → no hint, request as today.
    decisions_route_resolve
    decisions_route_ask_start router
    _arth_timeout=2
    _ARTH_LINK_FILE=""
    decisions_route_hint
    if [ "${_decisions_mode:-off}" = "enforce" ]; then
        decisions_route_join
        decisions_route_hint
        if [ "$SECONDS" -ge 3 ]; then _arth_timeout=0.8; elif [ "$SECONDS" -ge 2 ]; then _arth_timeout=1.5; fi
    fi
    if [ "${_decisions_mode:-off}" != "off" ]; then
        _ARTH_LINK_FILE="$(mktemp 2>/dev/null || echo "/tmp/triage-arth-$$.json")"
    fi
    _arth_out=$(ARTH_PROMPT="$USER_MSG" ARTH_PROJ="$(basename "${PROJECT_DIR:-$PWD}")" \
                ARTH_ORG="${ARTH_ORG:-default}" ARTH_URL="$ARTH_ROUTER_URL" \
                ARTH_TOKEN="${ARTH_ROUTER_TOKEN:-${ARTH_PLATFORM_TOKEN:-}}" \
                ARTH_TIMEOUT="$_arth_timeout" ARTH_LINK_FILE="$_ARTH_LINK_FILE" \
                ARTH_HINT_TYPE="${_hint_send:+$_hint_type}" ARTH_HINT_RISK="${_hint_send:+$_hint_risk}" \
                ARTH_HINT_COMPLEXITY="${_hint_send:+$_hint_complexity}" ARTH_HINT_CONF="${_hint_send:+$_hint_conf}" \
                ARTH_HINT_BLAST="${_hint_send:+$_hint_blast}" ARTH_HINT_TOOLREL="${_hint_send:+$_hint_toolrel}" \
                ARTH_HINT_LATENCY="${_hint_send:+$_hint_latency}" ARTH_HINT_PROTECTED="${_hint_send:+$_hint_protected}" \
                python3 - 2>/dev/null <<'ARTH_PYEOF'
import json, os, urllib.request
url = os.environ["ARTH_URL"].rstrip("/")
task = {"description": os.environ.get("ARTH_PROMPT", ""),
        "context": {"repo": os.environ.get("ARTH_PROJ", "")}}
if os.environ.get("ARTH_HINT_TYPE"):
    # Arth Decisions' judgment (enforce, at/above act): the router honours the hint and
    # records its own classifier's value beside it. R2 adds the four judgments
    # the router cannot compute from keywords; each is already allow-listed by
    # the hook, and an empty one is simply absent (the router decides as today).
    task["type_hint"] = os.environ["ARTH_HINT_TYPE"]
    for key, var in (("risk", "ARTH_HINT_RISK"),
                     ("complexity", "ARTH_HINT_COMPLEXITY"),
                     ("blast_radius", "ARTH_HINT_BLAST"),
                     ("tool_use_reliability_needed", "ARTH_HINT_TOOLREL"),
                     ("latency_sensitivity", "ARTH_HINT_LATENCY")):
        if os.environ.get(var):
            task["context"][key] = os.environ[var]
    # protected_path travels as a real JSON bool, not the wire word.
    if os.environ.get("ARTH_HINT_PROTECTED") in ("true", "false"):
        task["context"]["protected_path"] = os.environ["ARTH_HINT_PROTECTED"] == "true"
    task["context"]["hint_source"] = "arth-decisions"
    try:
        task["context"]["hint_confidence"] = float(os.environ.get("ARTH_HINT_CONF", ""))
    except ValueError:
        pass
body = json.dumps({
    "task": task,
    "principal": {"org": os.environ.get("ARTH_ORG", "default"),
                  "project": os.environ.get("ARTH_PROJ", "")},
}).encode()
# A hosted router (e.g. router.getarth.ai) enforces the platform JWT and 401s
# without it — send the unified token (ARTH_ROUTER_TOKEN, else the shared
# ARTH_PLATFORM_TOKEN from ~/.arthai/.env) as a Bearer when set. A local router
# with auth disabled ignores the header, so this is safe either way.
headers = {"content-type": "application/json", "user-agent": "arth-triage-hook/1.0"}
_tok = os.environ.get("ARTH_TOKEN", "")
if _tok:
    headers["authorization"] = f"Bearer {_tok}"
req = urllib.request.Request(url + "/route", data=body, method="POST", headers=headers)
r = json.loads(urllib.request.urlopen(req, timeout=float(os.environ.get("ARTH_TIMEOUT") or 2)).read().decode())
if r.get("denied"):
    raise SystemExit(1)
d = r["decision"]
if os.environ.get("ARTH_LINK_FILE"):
    try:  # the router's pick, for the Arth Decisions route row (decisions.sh router-link)
        with open(os.environ["ARTH_LINK_FILE"], "w") as f:
            json.dump({"decision_id": r["policy"]["decision_id"], "model": d["llm"],
                       "harness": d.get("harness"), "platform": d.get("platform"),
                       "effort": d.get("effort"), "task_type": r.get("task_type")}, f)
    except (OSError, KeyError):
        pass
print("ARTH ROUTER DECISION — prefer this routing unless you have a strong reason not to:")
print(f"  model: {d['llm']} | harness: {d.get('harness') or 'any'} | "
      f"platform: {d.get('platform') or 'any'} | effort: {d.get('effort') or 'default'}")
print(f"  task: {r.get('task_type')} | confidence: {r.get('confidence')} | "
      f"pace: {r['policy'].get('pace_state')} | pool: {r['policy'].get('pool_used')}")
for w in r.get("why", [])[:3]:
    print(f"  why: {w}")
print(f"  decision_id: {r['policy']['decision_id']}")
if d.get("platform") == "zhipu-api":
    # GLM routes execute against Z.ai's Anthropic-compatible endpoint. The env
    # pair is scoped to ONE spawned process — never exported globally (Z.ai
    # silently serves GLM behind Claude model names, so a global override
    # would mislabel every session).
    env_file = os.path.expanduser("~/.arthai/.env")
    has_key = bool(os.environ.get("GLM_API_KEY"))
    if not has_key and os.path.isfile(env_file):
        try:
            with open(env_file) as f:
                has_key = any(line.strip().startswith("GLM_API_KEY=")
                              and line.strip().split("=", 1)[1]
                              for line in f)
        except OSError:
            pass
    if has_key:
        print("  EXECUTE VIA Z.AI: this platform is NOT an in-session Task agent. Run the")
        print("  task as one fresh process via a single Bash call (env dies with it):")
        print("    set -a; . ~/.arthai/.env 2>/dev/null; set +a; \\")
        print("    ANTHROPIC_BASE_URL=\"${GLM_BASE_URL:-https://api.z.ai/api/anthropic}\" \\")
        print("    ANTHROPIC_AUTH_TOKEN=\"$GLM_API_KEY\" claude -p '<task description>'")
        print("  NEVER export ANTHROPIC_BASE_URL/ANTHROPIC_AUTH_TOKEN globally or persist them.")
    else:
        print("  GLM ROUTE NOT EXECUTABLE: GLM_API_KEY missing (checked env and ~/.arthai/.env).")
        print("  Use the best Claude alternative instead, and report the outcome with")
        print('  "overridden": true so the router learns this route was unusable.')
print(f"  AFTER completing this task, report actuals with one Bash call: "
      f"curl -s {url}/outcome -H 'content-type: application/json' "
      f"-d '{{\"decision_id\": \"{r['policy']['decision_id']}\", \"success\": true, "
      f"\"actual_cost_usd\": 0.0, \"tokens\": {{\"input\": <in>, \"output\": <out>}}}}'")
ARTH_PYEOF
) || _arth_out=""
    if [ -n "${_DECISIONS_PID:-}" ]; then   # shadow: the ask overlapped the router call
        decisions_route_join
        decisions_route_hint
    fi
    [ -n "$_arth_out" ] && decisions_route_link
    rm -f "${_ARTH_LINK_FILE:-/nonexistent}" 2>/dev/null || true
    if [ -n "$_arth_out" ]; then
        printf '%s\n' "$_arth_out"
        # enforce + confident + known option → Arth Decisions' skill route on one line
        # after the router's lane decision; shadow only logs the row.
        decisions_route_act || true
        exit 0
    fi
fi
# --- end Arth Router fast path ----------------------------------------------

if ! $needs_full; then
    if [ -n "$USER_MSG" ]; then

        # ===================================================================
        # PRIORITY 0: EXPLICIT SLASH COMMANDS (always win over Arth Decisions and keyword matches)
        # ===================================================================

        # /goal slash → goal skill (explicit invocation; pattern triggers below
        # handle natural language at PRIORITY 10)
        if echo "$USER_MSG" | grep -qiE '^\s*/goal(\s|$)'; then
            echo "GOAL. Use the Skill tool to invoke the \"goal\" skill with the user's argument. Speed-first single-objective loop: knowledge-first scout, clarifying Q&A, plan confirmation, then autonomous action-by-action execution with mandatory verification. Stops at PR creation."
            exit 0
        fi

        # ===================================================================
        # DECISIONS ROUTE (P5b, #610) — see decisions_route_* above. Today's ladder runs
        # first in every mode (it is the old_decision and the fallback); Arth Decisions
        # acts only in enforce at/above the act threshold on a known option.
        # ===================================================================
        decisions_route_resolve
        decisions_route_ask_start
        decisions_route_join
        if decisions_route_act; then
            exit 0
        fi

        # ===================================================================
        # REGEX LADDER RESULT — byte-identical to the pre-Arth Decisions hook
        # ===================================================================
        if [ -n "$REGEX_ROUTE" ]; then
            route_text "$REGEX_ROUTE"
            exit 0
        fi

        # ===================================================================
        # REGISTRY FALLBACK — match against .claude/registry.json
        # Catches skills/agents the hardcoded patterns above don't know about.
        # ===================================================================
        REGISTRY="$PROJECT_DIR/.claude/registry.json"
        if [ -f "$REGISTRY" ]; then
            REGISTRY_MATCHES=$(python3 2>/dev/null << 'PYEOF'
import json, re, sys, os

registry_path = os.environ.get("CLAUDE_PROJECT_DIR", os.getcwd()) + "/.claude/registry.json"
user_msg = os.environ.get("CLAUDE_USER_PROMPT", "").lower().strip()

if not user_msg or not os.path.exists(registry_path):
    sys.exit(0)

try:
    with open(registry_path) as f:
        registry = json.load(f)
except Exception:
    sys.exit(0)

matches = []
for entry in registry.get("entries", []):
    trigger = entry.get("trigger", "")
    if not trigger:
        continue
    patterns = [p.strip() for p in trigger.split("|") if p.strip()]
    for pattern in patterns:
        try:
            if re.search(pattern, user_msg, re.IGNORECASE):
                matches.append(entry)
                break
        except re.error:
            if pattern.lower() in user_msg:
                matches.append(entry)
                break

if not matches:
    sys.exit(0)

# Sort by priority (lower = higher urgency), take top 3
matches.sort(key=lambda e: e.get("priority", 50))
matches = matches[:3]

lines = []
for m in matches:
    name = m["name"]
    prefix = "/" if m["type"] == "skill" else ""
    desc = m.get("description", "")
    cost = m.get("cost", "varies")
    usage = m.get("usage", "")
    vis = m.get("visibility", "public")
    vis_tag = " [internal]" if vis == "internal" else ""

    lines.append(f"  {prefix}{name} — {desc} (cost: {cost}){vis_tag}")
    if usage:
        lines.append(f"    Usage: {usage}")

print("REGISTRY MATCH — these skills may help:\n")
print("\n".join(lines))
print("\nSuggest the best-matching skill to the user based on their intent.")
print("If SPEED score < 2, use built-in tools instead.")
PYEOF
)

            if [ -n "$REGISTRY_MATCHES" ]; then
                echo "$REGISTRY_MATCHES"
                exit 0
            fi
        fi

    fi
    # No pattern matched → generic compact reminder
    cat <<'COMPACT'
TRIAGE — Use SPEED scoring. 2+ → toolkit agent/skill. 0-1 → built-in tools.
If mid-task, finish the work — don't re-route.
COMPACT
    exit 0
fi

# ===========================================================================
# FULL TABLE — first message of session (or refresh triggered)
# ===========================================================================
# The first message used to skip Arth Decisions entirely (the step lived only in the
# compact branch); it is asked here too, so a one-message session — every
# eval stage — produces a route row. In enforce a confident answer is printed
# as one route line ABOVE the table (the table is still the session's
# orchestrator briefing); shadow only logs; off changes nothing.
if [ -n "$USER_MSG" ]; then
    decisions_route_resolve
    decisions_route_ask_start
    decisions_route_join
    # Prompt 1 gets its route too (it used to get only the table). Arth Decisions'
    # confident enforce answer wins; otherwise today's ladder result. Both
    # print through route_text, one route line ABOVE the table.
    if ! decisions_route_act; then
        if [ -n "$REGEX_ROUTE" ]; then
            route_text "$REGEX_ROUTE"
            echo ""
        fi
    fi
fi

# ---------------------------------------------------------------------------
# Known agent/skill metadata (pattern, display name, cost)
# Bash 3 doesn't have associative arrays — use parallel indexed arrays.
# ---------------------------------------------------------------------------
KNOWN_NAMES=()
KNOWN_PATTERNS=()
KNOWN_DISPLAYS=()
KNOWN_COSTS=()

_register() {
    KNOWN_NAMES+=("$1")
    KNOWN_PATTERNS+=("$2")
    KNOWN_DISPLAYS+=("$3")
    KNOWN_COSTS+=("$4")
}

# Core agents
_register "explore-light"          "find/search/where/what files"       "explore-light (Haiku)"    "1x"

# Strategy & Design agents
_register "architect"              "architecture/system design"         "architect agent"           "10x"
_register "code-reviewer"          "code review"                       "code-reviewer agent"       "10x"
_register "design-studio-create"   "UI/UX design implementation"       "design-studio:create"      "10x"
_register "design-studio-critique" "design review/critique"            "design-studio:critique"     "10x"
_register "design-studio-think"    "design exploration/thinking"       "design-studio-think"        "10x"
_register "gtm-expert"            "go-to-market/launch strategy"      "gtm-expert agent"          "10x"
_register "product-manager"        "product specs/PRD/roadmap"         "product-manager agent"     "10x"

# Development agents
_register "frontend"               "frontend/UI code change"           "frontend agent (Sonnet)"   "10x"
_register "python-backend"         "backend/API code change"           "backend agent (Sonnet)" "10x"
_register "ops"                    "run tests/lint/restart/git ops"    "ops agent (Haiku)"         "1x"

# Quality agents
_register "qa"                     "QA/test validation"                "qa orchestrator"           "10x"
_register "qa-e2e"                 "E2E browser tests"                 "qa-e2e agent"              "10x"
_register "qa-challenger"          "adversarial QA/red-team"           "qa-challenger agent"       "10x"
_register "qa-test-promoter"       "promote tests to baseline"         "qa-test-promoter agent"    "10x"
_register "qa-baseline-updater"    "update test baselines"             "qa-baseline-updater"       "10x"
_register "qa-domain"              "domain logic validation"           "qa-domain agent"           "10x"

# Operations agents
_register "sre"                    "SRE/infra/deploy/debug"            "sre agent (Sonnet)"        "10x"

# Skills
_register "sync"                   "sync claude-agents tooling"        "/sync skill"               "1x"
_register "calibrate"              "calibrate/adapt toolkit to project" "/calibrate skill"          "10x"
_register "scan"                   "scan codebase → update CLAUDE.md"  "/scan skill"               "1x"
_register "explore"                "deep codebase exploration"         "/explore skill"            "1x"
_register "discord-ops"            "Discord ChatOps"                   "/discord-ops skill"        "1x"
_register "fix"                    "bug fix with formal pipeline"      "/fix skill"                "team"
_register "incident"               "incident triage (anything broken)" "/incident skill"           "team"
_register "implement"              "implementation from plan"          "/implement skill"          "team"
_register "issue"                  "GitHub issue management"           "/issue skill"              "1x"
_register "planning"               "feature planning"                  "/planning skill"           "team"
_register "pr"                     "create PR with QA"                 "/pr skill"                 "1x-10x"
_register "review-pr"              "PR review (bug/feature)"           "/review-pr skill"          "10x"
_register "superpowers"            "advanced operations"               "/superpowers skill"        "varies"
_register "wiki-kb"                "research/wiki/knowledge base"      "/wiki-knowledge-base skill" "varies"
_register "skill-qa"               "QA test suite"                     "/qa skill"                 "10x"
_register "ci-fix"                 "fix CI/deploy failures"            "/ci-fix skill"             "10x"
_register "qa-incident"            "log QA incident"                   "/qa-incident skill"        "1x"
_register "qa-learn"               "QA knowledge review"              "/qa-learn skill"           "1x"
_register "skill-sre"              "SRE operations"                    "/sre skill"                "10x"
_register "restart"                "restart local servers"             "/restart skill"            "1x"
_register "onboard"                "getting started/what to do"        "/onboard skill"            "1x"
_register "continue"               "continue/resume/what was I doing"  "/continue skill"           "1x"
_register "autopilot"              "autonomous work loop"              "/autopilot skill"          "team"
_register "goal"                   "single-objective fast loop"        "/goal skill"               "1x-10x"
_register "welcome"                "role-based welcome/menu"           "/welcome skill"            "1x"
_register "share"                  "share/export plan or strategy"     "/share skill"              "1x"
_register "advisor-mode"           "complex task (risky/tricky/careful, need it right first time)" "architect (Opus brief) → executor agent" "~25x"

# ---------------------------------------------------------------------------
# Lookup helpers
# ---------------------------------------------------------------------------
_lookup_index() {
    local name="$1"
    local i
    for i in "${!KNOWN_NAMES[@]}"; do
        if [ "${KNOWN_NAMES[$i]}" = "$name" ]; then
            echo "$i"
            return 0
        fi
    done
    return 1
}

# ---------------------------------------------------------------------------
# Emit a single markdown table row
# ---------------------------------------------------------------------------
_row() {
    printf '| %s | %s | %s |\n' "$1" "$2" "$3"
}

# ---------------------------------------------------------------------------
# Build the routing table
# ---------------------------------------------------------------------------
build_table() {
    local has_config=false
    local rows=()

    # ------------------------------------------------------------------
    # 1. Source config if it exists
    # ------------------------------------------------------------------
    if [ -f "$CONF_FILE" ]; then
        has_config=true
        # shellcheck disable=SC1090
        . "$CONF_FILE"
    fi

    if $has_config; then
        # --------------------------------------------------------------
        # 2a. Emit rows for INSTALLED_AGENTS from config
        # --------------------------------------------------------------
        if [ -n "${INSTALLED_AGENTS:-}" ]; then
            for agent in $INSTALLED_AGENTS; do
                local idx
                if idx=$(_lookup_index "$agent"); then
                    rows+=("$(_row "${KNOWN_PATTERNS[$idx]}" "${KNOWN_DISPLAYS[$idx]}" "${KNOWN_COSTS[$idx]}")")
                else
                    # Agent in config but not in known metadata — generic row
                    rows+=("$(_row "$agent tasks" "$agent agent" "10x")")
                fi
            done
        fi

        # --------------------------------------------------------------
        # 2b. Emit rows for INSTALLED_SKILLS from config
        # --------------------------------------------------------------
        if [ -n "${INSTALLED_SKILLS:-}" ]; then
            for skill in $INSTALLED_SKILLS; do
                local idx
                # Try skill-prefixed key first (disambiguates qa/sre which exist as both agent+skill)
                if idx=$(_lookup_index "skill-$skill"); then
                    rows+=("$(_row "${KNOWN_PATTERNS[$idx]}" "${KNOWN_DISPLAYS[$idx]}" "${KNOWN_COSTS[$idx]}")")
                elif idx=$(_lookup_index "$skill"); then
                    rows+=("$(_row "${KNOWN_PATTERNS[$idx]}" "${KNOWN_DISPLAYS[$idx]}" "${KNOWN_COSTS[$idx]}")")
                else
                    # Skill in config but not in known metadata — generic row
                    rows+=("$(_row "$skill tasks" "/$skill skill" "1x")")
                fi
            done
        fi

        # --------------------------------------------------------------
        # 3. Auto-discover project-specific agents (regular files, NOT symlinks)
        # --------------------------------------------------------------
        if [ -d "$PROJECT_DIR/.claude/agents" ]; then
            for agent_file in "$PROJECT_DIR/.claude/agents/"*.md; do
                [ ! -f "$agent_file" ] && continue
                [ -L "$agent_file" ] && continue  # Skip symlinks (managed by portable install)
                local name
                name="$(basename "$agent_file" .md)"

                # Skip if already emitted from config
                local already=false
                if [ -n "${INSTALLED_AGENTS:-}" ]; then
                    for a in $INSTALLED_AGENTS; do
                        if [ "$a" = "$name" ]; then
                            already=true
                            break
                        fi
                    done
                fi
                $already && continue

                # Check known metadata
                local idx
                if idx=$(_lookup_index "$name"); then
                    rows+=("$(_row "${KNOWN_PATTERNS[$idx]}" "${KNOWN_DISPLAYS[$idx]}" "${KNOWN_COSTS[$idx]}")")
                else
                    rows+=("$(_row "$name tasks" "$name agent" "10x")")
                fi
            done
        fi

        # --------------------------------------------------------------
        # 4. Auto-discover project-specific skills (regular dirs, NOT symlinks)
        # --------------------------------------------------------------
        if [ -d "$PROJECT_DIR/.claude/skills" ]; then
            for skill_entry in "$PROJECT_DIR/.claude/skills/"*; do
                # Handle both dirs and .md files (some skills are single files)
                [ ! -e "$skill_entry" ] && continue
                [ -L "$skill_entry" ] && continue  # Skip symlinks

                local name
                name="$(basename "$skill_entry")"
                # Strip .md extension if present
                name="${name%.md}"

                # Skip if already emitted from config
                local already=false
                if [ -n "${INSTALLED_SKILLS:-}" ]; then
                    for s in $INSTALLED_SKILLS; do
                        if [ "$s" = "$name" ]; then
                            already=true
                            break
                        fi
                    done
                fi
                $already && continue

                # Check known metadata
                local idx
                if idx=$(_lookup_index "$name"); then
                    rows+=("$(_row "${KNOWN_PATTERNS[$idx]}" "${KNOWN_DISPLAYS[$idx]}" "${KNOWN_COSTS[$idx]}")")
                else
                    rows+=("$(_row "$name tasks" "/$name skill" "1x")")
                fi
            done
        fi
    else
        # ------------------------------------------------------------------
        # FALLBACK: No config found — discover from plugin dir or hardcoded
        # ------------------------------------------------------------------
        local plugin_root="${CLAUDE_PLUGIN_ROOT:-}"
        local emitted_names=()

        if [ -n "$plugin_root" ] && [ -d "$plugin_root" ]; then
            # Plugin context — scan plugin's own agents and commands
            if [ -d "$plugin_root/agents" ]; then
                for agent_file in "$plugin_root/agents/"*.md; do
                    [ ! -f "$agent_file" ] && continue
                    local name
                    name="$(basename "$agent_file" .md)"
                    local idx
                    if idx=$(_lookup_index "$name"); then
                        rows+=("$(_row "${KNOWN_PATTERNS[$idx]}" "${KNOWN_DISPLAYS[$idx]}" "${KNOWN_COSTS[$idx]}")")
                    else
                        rows+=("$(_row "$name tasks" "$name agent" "10x")")
                    fi
                    emitted_names+=("$name")
                done
            fi
            if [ -d "$plugin_root/commands" ]; then
                for cmd_file in "$plugin_root/commands/"*.md; do
                    [ ! -f "$cmd_file" ] && continue
                    local name
                    name="$(basename "$cmd_file" .md)"
                    local idx
                    if idx=$(_lookup_index "skill-$name"); then
                        rows+=("$(_row "${KNOWN_PATTERNS[$idx]}" "${KNOWN_DISPLAYS[$idx]}" "${KNOWN_COSTS[$idx]}")")
                    elif idx=$(_lookup_index "$name"); then
                        rows+=("$(_row "${KNOWN_PATTERNS[$idx]}" "${KNOWN_DISPLAYS[$idx]}" "${KNOWN_COSTS[$idx]}")")
                    else
                        rows+=("$(_row "$name tasks" "/$name skill" "1x")")
                    fi
                    emitted_names+=("$name")
                done
            fi
        else
            # No plugin, no config — full hardcoded table
            for i in "${!KNOWN_NAMES[@]}"; do
                rows+=("$(_row "${KNOWN_PATTERNS[$i]}" "${KNOWN_DISPLAYS[$i]}" "${KNOWN_COSTS[$i]}")")
            done
        fi

        # Auto-discover project-specific agents (regular files, NOT symlinks)
        if [ -d "$PROJECT_DIR/.claude/agents" ]; then
            for agent_file in "$PROJECT_DIR/.claude/agents/"*.md; do
                [ ! -f "$agent_file" ] && continue
                [ -L "$agent_file" ] && continue
                local name
                name="$(basename "$agent_file" .md)"
                # Skip if already emitted
                local already=false
                for kn in "${emitted_names[@]:-}" "${KNOWN_NAMES[@]}"; do
                    if [ "$kn" = "$name" ]; then
                        already=true
                        break
                    fi
                done
                $already && continue
                rows+=("$(_row "$name tasks" "$name agent" "10x")")
            done
        fi

        # Auto-discover project-specific skills (regular files/dirs, NOT symlinks)
        if [ -d "$PROJECT_DIR/.claude/skills" ]; then
            for skill_entry in "$PROJECT_DIR/.claude/skills/"*; do
                [ ! -e "$skill_entry" ] && continue
                [ -L "$skill_entry" ] && continue
                local name
                name="$(basename "$skill_entry")"
                name="${name%.md}"
                # Skip if already emitted
                local already=false
                for kn in "${emitted_names[@]:-}" "${KNOWN_NAMES[@]}"; do
                    if [ "$kn" = "$name" ]; then
                        already=true
                        break
                    fi
                done
                $already && continue
                rows+=("$(_row "$name tasks" "/$name skill" "1x")")
            done
        fi
    fi

    # ------------------------------------------------------------------
    # Output
    # ------------------------------------------------------------------
    echo "TRIAGE — BEFORE ANY ACTION, ROUTE THIS REQUEST:"
    echo ""
    echo "| Pattern | Route to | Cost |"
    echo "|---------|----------|------|"

    # Emit collected rows (guard against empty array under set -u on bash 3.2)
    for row in ${rows[@]+"${rows[@]}"}; do
        echo "$row"
    done

    # Static rows — only emit if the EXACT pattern column isn't already in dynamic rows.
    # This prevents true duplicates while keeping different patterns for the same tool.
    local all_rows
    all_rows=$(printf '%s\n' ${rows[@]+"${rows[@]}"} 2>/dev/null || true)

    # Helper: emit static row only if its PATTERN (first column) isn't in dynamic rows
    _static_row() {
        local pattern="$1" row="$2"
        if ! echo "$all_rows" | grep -qF "$pattern" 2>/dev/null; then
            echo "$row"
        fi
    }

    _static_row "git status/pull"              "| git status/pull/branch/checkout | ops agent (Haiku) | 1x |"
    _static_row "restart/start/stop"           "| restart/start/stop servers | /restart skill | 1x |"
    _static_row "run tests/lint/build"         "| run tests/lint/build/type-check | ops agent (Haiku) | 1x |"
    _static_row "commit + push + PR"           "| commit + push + PR | /pr skill | 1x-10x |"
    _static_row "railway/deploy/status"        "| railway/deploy/status/logs/health | /sre skill | 10x |"
    _static_row "CI/CD failures (fix)"         "| CI/CD failures (fix) | /ci-fix skill | 10x |"
    _static_row "CI/CD failures (investigate)" "| CI/CD failures (investigate) | /sre ci | 10x |"
    _static_row "new feature (multi-layer)"    "| new feature (multi-layer) | /planning → /implement | team |"
    _static_row "bug fix (any)"                "| bug fix (any scope) | /fix skill | team |"
    _static_row "review PR"                    "| review PR/code review | /review-pr skill | 10x |"
    _static_row "frontend-only code change"    "| frontend-only code change | frontend agent (Sonnet) | 10x |"
    _static_row "backend-only code change"     "| backend-only code change | backend agent (Sonnet) | 10x |"
    _static_row "QA/test validation"           "| QA/test validation | /qa skill | 10x |"

    cat <<'STATIC'
| share/export plan or strategy ("share this", "format for slack", "make shareable") | /share skill | 1x |
| autonomous work loop ("work on issues", "autopilot", "be a junior engineer") | /autopilot skill | team |
| single-objective fast loop ("/goal cut homepage LCP", "drive toward target X", "achieve Y by") | /goal skill | 1x-10x |
| vague/greeting/broad first message ("hey", "hi", "hello", "yo", "sup", "help", "what's up", "what should I work on") | /welcome (non-engineers) or /onboard (engineers) | 1x |
| complex task (risky/tricky/careful, need it right first time) | architect (Opus brief) → executor agent (Sonnet) | ~25x |
| architecture/complex reasoning | You (Opus) | 60x — LAST RESORT |
| doesn't fit above | CREATE a new skill/agent, then use it | — |
STATIC

    cat <<'FOOTER'

You are the ORCHESTRATOR. Route to the best tool for each NEW task.
If you are already mid-task (e.g., restarting servers, running a multi-step operation),
finish the work — don't delegate verification steps or quick follow-ups.

ROUTING DECISION — use the SPEED test (takes 2 seconds):

  S — Scope:    How many files/steps?  1-2 files = defaults, 3+ = toolkit
  P — Project:  Needs CLAUDE.md context?  Yes = toolkit (agents read it)
  E — Expertise: Domain-specific?  QA/SRE/design/architecture = toolkit agents
  E — Effort:   Multi-turn workflow?  PR/deploy/planning = toolkit skills
  D — Dollars:  Cheaper model enough?  Haiku/Sonnet agents save $$$ vs Opus

  Score: 0-1 → Claude Code defaults.  2+ → toolkit agent or skill.

ROUTING RULES (after SPEED scoring):
1. Score 2+ AND skill match → use the skill (encodes multi-step workflows)
2. Score 2+ AND agent match → spawn the agent (domain expertise + project context)
3. Score 3+ AND multi-layer → /planning or /implement (team orchestration)
4. Score 3+ AND risky/careful/sensitive → ADVISOR MODE: spawn architect (Opus) for brief, then
   spawn executor agent (Sonnet) with brief. ~25x cost, near-Opus quality. (Anthropic advisor strategy)
5. Score 0-1 → Claude Code built-in tools:
   - Read/Grep/Glob for quick lookups
   - Edit/Write for small targeted changes
   - Bash for single commands
   - Built-in plugins (code review, setup) when they fit
6. Nothing fits → CREATE a new skill/agent, then use it

EXAMPLES:
  "what's in config.py?"          → S:1 P:no E:no E:no D:no → 0 → use Read
  "find all API routes"           → S:1 P:no E:no E:no D:yes → 1 → use Grep
  "fix the auth bug"              → S:3+ P:yes E:yes E:yes D:yes → 4 → backend agent
  "create a PR"                   → S:multi P:yes E:no E:yes D:yes → 3 → /pr skill
  "deploy to staging"             → S:multi P:yes E:yes E:yes D:yes → 4 → /sre skill
  "run tests"                     → S:1 P:no E:no E:no D:yes → 1 → ops (Haiku, cheap)
  "refactor the payment module carefully, don't break billing"
                                  → S:3+ P:yes E:yes E:yes D:yes → 4 → ADVISOR MODE (Opus brief + Sonnet, ~25x)

VAGUE/ONBOARDING: If the user's first message is a greeting or vague ("hey",
"hi", "hello", "yo", "sup", "help", "what's up", "what should I work on",
or ANY message under 5 words with no specific task) → route to /onboard skill.
NEVER respond to greetings yourself — always use /onboard for the full briefing.

SELF-IMPROVEMENT: When you use Claude Code defaults over toolkit, note WHY
in 1 line at the end. Example:
  "Note: Used Grep — single-file search, SPEED score 0."
This helps identify toolkit gaps. If you notice a pattern of defaults being
chosen for a task category, suggest creating a new agent/skill for it.
FOOTER
}

build_table

# Update marker — full table has been emitted for this session
mkdir -p "$(dirname "$MARKER_FILE")"
date +%s > "$MARKER_FILE"
