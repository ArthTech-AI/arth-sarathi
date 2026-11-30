#!/bin/bash
# Claude Agents — Symlink Install System
#
# Installs portable agents, skills, and hooks into any project's .claude/
# directory using symlinks. Changes to the repo propagate automatically.
#
# Usage:
#   install.sh [path]                Sync symlinks into project (auto-detects setup needs)
#   install.sh --setup [path]        Interactive setup (pick categories, configure hooks)
#   install.sh --uninstall [path]    Clean uninstall (preserves knowledge/wikis/plans)
#   install.sh --sync-from-config [path]  Sync only configured categories (used by hook)
#   install.sh --init [path]         Scaffold + sync (greenfield)
#   install.sh --convert [path]      One-time migration: replace matching copies with symlinks
#   install.sh --assess [path]       Brownfield assessment (read-only)
#   install.sh --upgrade [path]      Brownfield upgrade (converts stale/identical to symlinks)
#   install.sh --generate-config [path]  Generate config from existing .claude/ contents
#   install.sh --status [path]       Show symlink status report
#   install.sh --key KEY             Deprecated no-op (no licence key is needed; nothing is stored)
#   install.sh --railway             Include Railway sub-skills
#   install.sh --categories cat1,cat2  Install specific categories (non-interactive)
#   install.sh --json-output         Emit JSON summary on completion
#   install.sh --check-license-only  Validate license and exit (used by sync hook)
#   install.sh --help                Show help

set -euo pipefail

# CLAUDE_AGENTS_TOOLKIT_DIR can override SCRIPT_DIR (used by test harness in CI
# where ~/.claude-agents is a symlink and BASH_SOURCE resolves to physical path)
SCRIPT_DIR="${CLAUDE_AGENTS_TOOLKIT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}"
MANIFEST="$SCRIPT_DIR/portable.manifest"
LICENSE_FILE="$SCRIPT_DIR/.license"
AUTHORIZED_KEYS="$SCRIPT_DIR/authorized-keys.txt"

# Config & backup constants
CONFIG_NAME=".claude-agents.conf"
BACKUP_DIR_NAME=".claude-agents-backup"
# What --init / scaffold added to a project, so --uninstall can remove exactly that.
INIT_RECORD_NAME=".claude-agents-init.json"
GITIGNORE_MARKER_START="# >>> claude-agents managed (DO NOT EDIT THIS BLOCK) >>>"
GITIGNORE_MARKER_END="# <<< claude-agents managed <<<"
CLAUDEMD_MARKER_START="<!-- >>> claude-agents toolkit (DO NOT EDIT THIS BLOCK) >>> -->"
CLAUDEMD_MARKER_END="<!-- <<< claude-agents toolkit <<< -->"
CLAUDEMD_MANAGED_TEMPLATE="$SCRIPT_DIR/templates/CLAUDE.md.managed-block"

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[0;33m'
CYAN='\033[0;36m'
BOLD='\033[1m'
DIM='\033[2m'
NC='\033[0m' # No Color

# Counters
CREATED=0
UPDATED=0
SKIPPED=0
CONVERTED=0
UPGRADED=0
ERRORS=0
RENDERED_COUNT=0
REMOVED=0
KEPT=0
STALE_DEFERRED=()
SKIP_ITEMS=""
FORCE_YES=false
NO_LICENSE="${NO_LICENSE:-0}"   # --no-license: accepted no-op since the licence gate was removed

# ============================================================================
# License Validation
# ============================================================================

check_license() {
    # Only reached via --check-license-only (the keyed sync-agents.sh path). No
    # install or sync mode calls this any more (licence gate removed, launch
    # plan §7 Phase 5), and it never writes a key file.
    # ------------------------------------------------------------------
    # Roadmap 2.7 — explicit, opt-in bypasses (default still requires a key)
    # ------------------------------------------------------------------
    # CI / offline test license: deterministic, never touches the allowlist.
    # Lets the test suite run with no customer key (audit weakness #9).
    if [ "${CLAUDE_AGENTS_TEST_LICENSE:-0}" = "1" ]; then
        return 0
    fi
    # Demo / evaluation mode (--no-license or CLAUDE_AGENTS_DEMO=1): try the
    # full loop before buying. Prints a banner so it is never silent.
    if [ "${NO_LICENSE:-0}" = "1" ] || [ "${CLAUDE_AGENTS_DEMO:-0}" = "1" ]; then
        echo -e "${YELLOW}DEMO MODE — running unlicensed (evaluation).${NC}" >&2
        return 0
    fi

    if [ ! -f "$LICENSE_FILE" ]; then
        echo -e "${YELLOW}No license key found.${NC}"
        echo "Contact support for a license key."
        exit 1
    fi

    local key
    key=$(cat "$LICENSE_FILE")

    # Validate key format: ARTH-XXXX-XXXX-XXXX-XXXX
    if ! echo "$key" | grep -qE '^ARTH-[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}$'; then
        echo -e "${RED}Invalid license key format.${NC} Expected: ARTH-XXXX-XXXX-XXXX-XXXX"
        exit 1
    fi

    # Phase 1: Check against local hashed allowlist
    if [ ! -f "$AUTHORIZED_KEYS" ]; then
        echo -e "${RED}Authorization file missing.${NC} Re-clone the repo."
        exit 1
    fi

    local key_hash
    key_hash=$(echo -n "$key" | shasum -a 256 | awk '{print $1}')

    if ! grep -v '^#' "$AUTHORIZED_KEYS" | grep -q "$key_hash"; then
        echo -e "${RED}Invalid license key.${NC} Contact support."
        exit 1
    fi
}

# ============================================================================
# Category Definitions
# ============================================================================
# Maps categories to their manifest entry paths.
# Categories: core, agents, skills, hooks, railway

get_category_items() {
    case "$1" in
        core)
            echo "agents/explore-light.md agents/calibrate-scanner.md agents/calibrate-evaluator.md agents/calibrate-profiler.md agents/calibrate-installer.md agents/calibrate-knowledge.md agents/calibrate-best-practices.md skills/scan skills/calibrate hooks/sync-agents.sh"
            ;;
        strategy)
            echo "agents/architect.md agents/code-reviewer.md agents/design-spec-writer.md agents/design-studio-create.md agents/design-studio-critique.md agents/design-studio-think.md agents/gtm-expert.md agents/product-manager.md agents/stakeholder-reporter.md agents/meeting-prep.md agents/content-strategist.md agents/user-researcher.md agents/competitive-analyst.md"
            ;;
        development)
            echo "agents/frontend.md agents/python-backend.md agents/ops.md agents/troubleshooter.md skills/planning skills/implementation-plan skills/implement skills/fix skills/pr skills/ship skills/precheck skills/revert-check skills/review-pr skills/issue skills/knowledge-graph skills/kb-architecture-diagram skills/docs skills/_lib hooks/pre-pr-docs-check.sh"
            ;;
        quality)
            echo "agents/qa.md agents/qa-e2e.md agents/qa-e2e-gen.md agents/qa-visual.md agents/qa-ios.md agents/qa-challenger.md agents/qa-test-promoter.md agents/qa-baseline-updater.md agents/qa-domain.md agents/performance.md agents/completion-verifier.md skills/qa skills/ci-fix skills/qa-incident skills/qa-learn skills/perf skills/tech-debt examples/playwright-support examples/qa-bug-patterns"
            ;;
        operations)
            echo "agents/sre.md agents/setup.md skills/sre skills/deploy skills/deploy-ios skills/incident skills/setup skills/restart skills/marker skills/arth skills/custom-domain skills/arth-setup skills/provider-setup"
            ;;
        hooks)
            echo "hooks/triage-router.sh hooks/decisions-route-outcome.sh hooks/intent-classifier.sh hooks/session-end.sh"
            ;;
        guardrails)
            echo "hooks/session-bootstrap.sh hooks/pre-bash-guard.sh hooks/pre-task-context.sh hooks/pre-edit-guard.sh hooks/post-test-summary.sh hooks/post-edit-lint.sh hooks/post-deploy-health.sh hooks/post-diff-test-compare.sh hooks/post-git-state.sh hooks/post-merge-cleanup.sh hooks/post-html-render.sh hooks/escalation-guard.sh hooks/project-setup.sh hooks/pre-server-port-guard.sh hooks/post-config-change-restart-reminder.sh hooks/post-server-crash-watch.sh hooks/spec-drift-check.sh hooks/kb-diagram-refresh.sh hooks/goal-auto-continue.sh hooks/autopilot-auto-continue.sh skills/brainstorm skills/onboard skills/welcome skills/share skills/templates skills/wizard skills/autopilot skills/goal skills/continue skills/schedule-routine skills/extensions-list skills/extensions-enable skills/extensions-disable skills/extensions-waive skills/extensions-status skills/skills skills/routing skills/arth-help"
            ;;
        router)
            echo "skills/router skills/router-setup skills/decisions-setup"
            ;;
        railway)
            echo "skills/railway/central-station skills/railway/database skills/railway/deploy skills/railway/deployment skills/railway/domain skills/railway/environment skills/railway/metrics skills/railway/new skills/railway/projects skills/railway/railway-docs skills/railway/service skills/railway/status skills/railway/templates"
            ;;
        superpowers)
            echo "skills/superpowers"
            ;;
        research)
            echo "agents/explore-light.md skills/explore.md skills/wiki-knowledge-base"
            ;;
        consulting)
            echo "agents/ai-consultant.md skills/consulting skills/client-discovery skills/opportunity-map skills/pitch-generator skills/roi-calculator skills/market-research skills/solution-architect skills/deliverable-builder skills/engagement-tracker skills/magazine-generator hooks/ensure-client-dir.sh hooks/check-deliverable.sh hooks/session-summary.sh"
            ;;
        observability)
            echo "hooks/otel-telemetry.sh hooks/otel-phase-marker.sh skills/otel-setup skills/cloud-setup skills/eval"
            ;;
        memory)
            echo "skills/memory-setup hooks/constraint-gate.sh"
            ;;
    esac
}

get_category_label() {
    case "$1" in
        core)        echo "Core (required, 7 agents)" ;;
        strategy)    echo "Strategy & Design (13 agents)" ;;
        development) echo "Development (4 agents, 14 skills, 1 hook)" ;;
        quality)     echo "Quality Assurance (11 agents, 6 skills)" ;;
        operations)  echo "Operations (2 agents, 11 skills)" ;;
        hooks)       echo "Hooks (4)" ;;
        guardrails)  echo "Guardrails (20 hooks, 18 skills)" ;;
        router)      echo "Arth Router (3 skills)" ;;
        railway)     echo "Railway (13 skills, 1 hook)" ;;
        superpowers) echo "Superpowers (1 skill)" ;;
        research)    echo "Research (1 agent, 2 skills)" ;;
        consulting)    echo "Consulting (1 agent, 10 skills, 3 hooks)" ;;
        observability) echo "Observability (2 hooks, 3 skills)" ;;
        memory)        echo "Memory (1 skill, 1 hook)" ;;
    esac
}

get_category_desc() {
    case "$1" in
        core)        echo "Scan, calibrate (orchestrator + 6 sub-agents), exploration, auto-update hook" ;;
        strategy)    echo "Architect, code-review, design-spec-writer, design-studio, PM, GTM, competitive-analyst, stakeholder-reporter, meeting-prep, content-strategist, user-researcher agents" ;;
        development) echo "Frontend, backend, ops agents + planning (PRD), implementation-plan, implement, fix, PR, ship, revert-check, review-pr, issue, knowledge-graph, kb-architecture-diagram, docs, _lib (mode-line UX shared helpers) skills + pre-PR docs check hook" ;;
        quality)     echo "QA orchestrator, E2E (axe a11y + network/console assertions + auth), E2E-gen, visual (desktop/tablet/mobile multi-viewport), iOS simulator (qa-ios), challenger, promoter, baseline, domain, performance, completion-verifier + QA, perf, tech-debt skills" ;;
        operations)  echo "SRE + setup agents, deploy, deploy-ios, SRE, setup, restart, marker, arth, custom-domain, arth-setup (umbrella Arth stack: local/cloud install, switch, uninstall), provider-setup (internal: mixed-execution provider selection behind /arth-setup's stack answer) skills" ;;
        hooks)       echo "Triage router (cost delegation) + decisions-route-outcome (labels the router's Arth Decisions route with the skill that started) + git worktree sync + session-end memory" ;;
        guardrails)  echo "Safety guards, auto-lint, test summaries, deploy checks, spec-drift, kb-diagram-refresh, post-html-render (mirrors skill .md outputs to .html + project wiki index), goal+autopilot auto-continue Stop hooks, brainstorm, onboard, welcome, share, templates, wizard, autopilot, goal, continue, schedule-routine, skills (catalog browser), routing (triage rubric on demand), arth-help (answers from the bundled launch docs, no network), extensions-list/enable/disable/waive/status (opt-in compliance pack management)" ;;
        router)      echo "router (operate the Arth Router service), router-setup (one-command Arth Router install), decisions-setup (internal: Arth Decisions setup behind /arth-setup's decisions product)" ;;
        railway)     echo "Railway deployment skills (deploy, database, domain, etc.)" ;;
        superpowers) echo "Advanced workflow patterns (brainstorming, TDD, systematic debugging)" ;;
        research)    echo "Research + knowledge — topic wikis, deep explore, codebase search" ;;
        consulting)    echo "AI consulting agent, client discovery, opportunity mapping, pitch generation, ROI calculator, HTML magazine generator" ;;
        observability) echo "OpenTelemetry workflow tracing + phase-marker helper + /otel-setup (telemetry) and /cloud-setup (Explain + Cloud Orchestrator) interactive configuration + /eval (model/stack eval studies on your own tasks)" ;;
        memory)        echo "arth-memory decision/memory layer — memory-setup (team edition) interactive configuration (Local Docker or Global AWS) + constraint-gate PreToolUse hook (advisory memory constraint check on Edit/Write)" ;;
    esac
}

get_category_default() {
    case "$1" in
        guardrails)  echo "1" ;;
        railway)     echo "0" ;;
        superpowers) echo "0" ;;
        research)    echo "0" ;;
        consulting)    echo "0" ;;
        observability) echo "0" ;;
        memory)        echo "0" ;;
        *)             echo "1" ;;
    esac
}

# Returns the settings.json hook names that correspond to a category
get_category_hooks() {
    case "$1" in
        core)       echo "sync-agents" ;;
        hooks)      echo "triage-router decisions-route-outcome intent-classifier session-end" ;;
        guardrails) echo "session-bootstrap pre-bash-guard pre-task-context pre-edit-guard post-test-summary post-edit-lint post-html-render post-deploy-health post-diff-test-compare post-git-state post-merge-cleanup escalation-guard project-setup pre-server-port-guard post-config-change-restart-reminder post-server-crash-watch goal-auto-continue autopilot-auto-continue" ;;
        consulting) echo "ensure-client-dir check-deliverable session-summary" ;;
        observability) echo "otel-telemetry" ;;
        memory)        echo "constraint-gate" ;;
        *)             echo "" ;;
    esac
}

# Build combined item list for a space-separated list of categories
items_for_categories() {
    local categories="$1"
    local all_items=""
    for cat in $categories; do
        local items
        items=$(get_category_items "$cat")
        all_items="$all_items $items"
    done
    echo "$all_items" | sed 's/^ *//' | sed 's/ *$//'
}

# Detect whether a marketplace plugin already ships the OTEL hook.
# Scans ~/.claude/plugins/installed_plugins.json — for each installed plugin,
# checks if its installPath contains hooks/otel-telemetry.sh. If so, the
# source-symlink topology must NOT register the hook (would dual-emit). (#309)
marketplace_provides_otel() {
    local manifest="${HOME}/.claude/plugins/installed_plugins.json"
    [ -f "$manifest" ] || return 1
    python3 - "$manifest" <<'PYEOF' 2>/dev/null
import json, os, sys
try:
    with open(sys.argv[1]) as f:
        d = json.load(f)
except Exception:
    sys.exit(1)
for _name, entries in (d.get("plugins") or {}).items():
    for e in entries or []:
        path = e.get("installPath") or ""
        if path and os.path.isfile(os.path.join(path, "hooks", "otel-telemetry.sh")):
            sys.exit(0)
sys.exit(1)
PYEOF
}

# Build combined settings hook list for categories.
# #309: If a marketplace plugin already ships the OTEL hook, exclude
# otel-telemetry from the returned list to prevent dual emission.
hooks_for_categories() {
    local categories="$1"
    local all_hooks=""
    local skip_otel=0
    if marketplace_provides_otel; then
        skip_otel=1
    fi
    for cat in $categories; do
        local h
        h=$(get_category_hooks "$cat")
        if [ -n "$h" ]; then
            if [ "$skip_otel" = "1" ] && [ "$cat" = "observability" ]; then
                # Drop otel-telemetry from this category's hook list. Other hooks
                # in the category (none today, but future-proof) still flow through.
                if [ -z "${_OTEL_SKIP_NOTICE_EMITTED:-}" ]; then
                    echo "ℹ Marketplace plugin already provides hooks/otel-telemetry.sh — skipping source-symlink registration to avoid dual emission. (#309)" >&2
                    export _OTEL_SKIP_NOTICE_EMITTED=1
                fi
                local filtered=""
                for hook in $h; do
                    if [ "$hook" != "otel-telemetry" ]; then
                        filtered="$filtered $hook"
                    fi
                done
                h=$(echo "$filtered" | sed 's/^ *//' | sed 's/ *$//')
                if [ -n "$h" ]; then
                    all_hooks="$all_hooks $h"
                fi
            else
                all_hooks="$all_hooks $h"
            fi
        fi
    done
    echo "$all_hooks" | sed 's/^ *//' | sed 's/ *$//'
}

# ============================================================================
# Config System
# ============================================================================

config_path() {
    echo "$1/.claude/$CONFIG_NAME"
}

config_exists() {
    [ -f "$(config_path "$1")" ]
}

# Sources config into CONF_* variables
load_config() {
    local conf_file
    conf_file=$(config_path "$1")
    if [ ! -f "$conf_file" ]; then
        return 1
    fi
    # Source the file — sets INSTALLED_CATEGORIES, INSTALLED_AGENTS, etc.
    # shellcheck disable=SC1090
    . "$conf_file"
    # Export as CONF_ prefixed for clarity
    CONF_INSTALLED_CATEGORIES="${INSTALLED_CATEGORIES:-}"
    # Back-compat shim (2026-08): router skills (skills/router, skills/router-setup)
    # used to ship inside the guardrails category and moved to their own `router`
    # category. Existing configs that installed guardrails but predate the move
    # would silently lose /router + router-setup on the next --sync-from-config
    # unless we treat `router` as implicitly installed alongside `guardrails`.
    case " $CONF_INSTALLED_CATEGORIES " in
        *" guardrails "*)
            case " $CONF_INSTALLED_CATEGORIES " in
                *" router "*) ;;
                *) CONF_INSTALLED_CATEGORIES="$CONF_INSTALLED_CATEGORIES router" ;;
            esac
            ;;
    esac
    CONF_INSTALLED_AGENTS="${INSTALLED_AGENTS:-}"
    CONF_INSTALLED_SKILLS="${INSTALLED_SKILLS:-}"
    CONF_INSTALLED_HOOKS="${INSTALLED_HOOKS:-}"
    CONF_INSTALLED_RAILWAY="${INSTALLED_RAILWAY:-}"
    CONF_SETTINGS_HOOKS_ADDED="${SETTINGS_HOOKS_ADDED:-}"
    CONF_BACKUP_EXISTS="${BACKUP_EXISTS:-false}"
}

write_config() {
    local target_dir="$1"
    local categories="$2"  # space-separated
    local conf_file
    conf_file=$(config_path "$target_dir")

    # Derive individual lists from categories
    local agents="" skills="" hooks_list="" railway=""
    for cat in $categories; do
        local items
        items=$(get_category_items "$cat")
        for item in $items; do
            local bname
            bname=$(basename "$item")
            bname="${bname%.md}"
            bname="${bname%.sh}"
            case "$item" in
                agents/*)
                    agents="$agents $bname"
                    ;;
                skills/railway/*)
                    railway="$railway $bname"
                    ;;
                skills/*)
                    skills="$skills $bname"
                    ;;
                hooks/*)
                    hooks_list="$hooks_list $bname"
                    ;;
            esac
        done
    done

    # Trim leading spaces
    agents="${agents# }"
    skills="${skills# }"
    hooks_list="${hooks_list# }"
    railway="${railway# }"

    # Settings hooks we manage
    local settings_hooks
    settings_hooks=$(hooks_for_categories "$categories")

    # Backup status
    local backup_exists="false"
    if [ -d "$target_dir/.claude/$BACKUP_DIR_NAME" ]; then
        backup_exists="true"
    fi

    cat > "$conf_file" << CONFEOF
# claude-agents project config — generated by install.sh
# Re-run: install.sh --setup $(basename "$target_dir")
INSTALLED_CATEGORIES="$categories"
INSTALLED_AGENTS="$agents"
INSTALLED_SKILLS="$skills"
INSTALLED_HOOKS="$hooks_list"
INSTALLED_RAILWAY="$railway"
INSTALLED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
SETTINGS_HOOKS_ADDED="$settings_hooks"
BACKUP_EXISTS=$backup_exists
CONFEOF
}

# ============================================================================
# JSON Output
# ============================================================================

emit_json_summary() {
    local mode="${1:-sync}"
    local target="${2:-}"
    local conf_file
    conf_file=$(config_path "$target")
    local categories=""
    if config_exists "$target"; then
        load_config "$target"
        categories="${CONF_INSTALLED_CATEGORIES:-}"
    fi
    printf '{"status":"success","mode":"%s","target":"%s","stats":{"created":%d,"updated":%d,"skipped":%d,"errors":%d},"categories":"%s","configPath":"%s"}\n' \
        "$mode" "$target" "$CREATED" "$UPDATED" "$SKIPPED" "$ERRORS" "$categories" "$conf_file"
}

# ============================================================================
# Backup System
# ============================================================================

backup_dir() {
    echo "$1/.claude/$BACKUP_DIR_NAME"
}

# Create backup snapshot — only on FIRST install (or if backup dir is missing)
snapshot_pre_install() {
    local target_dir="$1"
    local bdir
    bdir=$(backup_dir "$target_dir")

    if [ -d "$bdir" ]; then
        return 0  # Backup already exists, don't overwrite
    fi

    mkdir -p "$bdir"

    # Back up settings.json if it exists
    if [ -f "$target_dir/.claude/settings.json" ]; then
        cp "$target_dir/.claude/settings.json" "$bdir/settings.json.bak"
    fi

    # Back up .gitignore if it exists
    if [ -f "$target_dir/.claude/.gitignore" ]; then
        cp "$target_dir/.claude/.gitignore" "$bdir/gitignore.bak"
    fi

    echo -e "  ${DIM}Backup created at .claude/$BACKUP_DIR_NAME/${NC}" >&2
}

# Record all symlinks we created (written AFTER install completes)
post_install_record() {
    local target_dir="$1"
    local bdir
    bdir=$(backup_dir "$target_dir")
    mkdir -p "$bdir"

    local manifest_file="$bdir/manifest.txt"
    : > "$manifest_file"  # Truncate

    # Walk .claude/ for symlinks pointing to our repo
    for subdir in agents skills hooks examples; do
        local search_dir="$target_dir/.claude/$subdir"
        [ ! -d "$search_dir" ] && continue

        # Find symlinks (non-recursive for agents/hooks, handle skill subdirs)
        for item in "$search_dir"/*; do
            [ ! -e "$item" ] && [ ! -L "$item" ] && continue
            if [ -L "$item" ]; then
                local link_target
                link_target=$(readlink "$item" 2>/dev/null || true)
                if echo "$link_target" | grep -qE "/\.claude-agents/|/\.rendered/"; then
                    echo "$item" >> "$manifest_file"
                fi
            fi
        done
    done
}

# post_install_knowledge_graph: Create graph/ dir, gitignore, optional auto-ingest + smoke test
# Args: $1=target_dir $2=skill_dir (path to knowledge-graph skill scripts)
post_install_knowledge_graph() {
    local target_dir="$1"
    local skill_dir="$2"
    local graph_dir="$target_dir/.claude/knowledge/graph"
    local kb_dir="$target_dir/.claude/knowledge/shared"

    # Do NOT mkdir graph_dir here — kg-ingest.sh creates it on first run.
    # Creating it during install causes orphan detection failures:
    # uninstall sees .claude/knowledge/ exists → re-injects gitignore entry →
    # .gitignore survives as orphan (test 13-destructive-behavior).

    # Auto-ingest: only when KB files exist
    local ingest_script="$skill_dir/kg-ingest.sh"
    local query_script="$skill_dir/kg-query.sh"

    shopt -s nullglob
    local kb_files=("${kb_dir}"/*.md)
    shopt -u nullglob

    if [ ${#kb_files[@]} -eq 0 ]; then
        echo -e "  ${DIM}No KB files found. Run /calibrate then kg-ingest.sh to build the knowledge graph.${NC}"
        return 0
    fi

    if [ ! -f "$ingest_script" ]; then
        return 0
    fi

    # Run auto-ingest
    ( cd "$target_dir" && bash "$ingest_script" 2>/dev/null ) || true

    # Smoke test
    if [ -f "${graph_dir}/graph.jsonl" ] && [ -f "$query_script" ]; then
        local node_count
        node_count=$(( $(wc -l < "${graph_dir}/graph.jsonl") - 1 ))
        local test_result
        test_result=$( cd "$target_dir" && bash "$query_script" "bash script conventions" --top 1 2>/dev/null || true )
        if [ -n "$test_result" ]; then
            echo -e "  ${GREEN}✓${NC} Knowledge graph: ${node_count} nodes, query working"
        else
            echo -e "  ${YELLOW}⚠${NC} Knowledge graph: ${node_count} nodes, test query returned 0 results"
        fi
    fi
}

# ============================================================================
# Settings.json Merge (Phase 3)
# ============================================================================
# Uses embedded Python3 for safe JSON manipulation.
# Adds/removes hook entries without touching other settings.

merge_settings_hooks() {
    local settings_file="$1"
    local action="$2"       # "add" or "remove"
    local hooks_str="$3"    # space-separated hook names: "sync-agents triage-router"

    if [ -z "$hooks_str" ]; then
        return 0
    fi

    if ! command -v python3 &>/dev/null; then
        echo -e "${YELLOW}Warning: python3 not found. Cannot auto-merge hooks into settings.json.${NC}" >&2
        echo -e "Please manually add/remove hooks in $settings_file" >&2
        return 1
    fi

    python3 - "$settings_file" "$action" "$hooks_str" "$SCRIPT_DIR" <<'PYEOF'
import json, sys, os

settings_file = sys.argv[1]
action = sys.argv[2]
hooks_to_process = sys.argv[3].split()
script_dir = sys.argv[4] if len(sys.argv) > 4 else os.path.dirname(os.path.abspath(__file__))

# Load hook definitions from hook-defs.json (single source of truth)
# Translates entries-array format into the flat per-matcher HOOK_DEFS dict
# that install.sh's settings merge logic expects.
hook_defs_path = os.path.join(script_dir, "hook-defs.json")
_raw_defs = {}
if os.path.exists(hook_defs_path):
    with open(hook_defs_path) as _f:
        _raw_defs = json.load(_f)

# HOOK_DEFS maps hook name → list of entries.
# Multi-entry hooks (e.g. pre-edit-guard with Edit+Write, otel-telemetry with 9 events)
# store ALL entries under the base name so merge_settings_hooks processes them all.
HOOK_DEFS = {}
for _name, _defn in _raw_defs.items():
    _script = _defn["script"]
    _entries = _defn["entries"]
    HOOK_DEFS[_name] = []
    for _e in _entries:
        if _name == "sync-agents":
            _cmd = _e.get("command_override",
                   "bash -c 'export HOME=$(eval echo ~$(id -un)); [ -x \"$HOME/.claude-agents/hooks/sync-agents.sh\" ] && \"$HOME/.claude-agents/hooks/sync-agents.sh\" || true'")
        else:
            _cmd = f"$CLAUDE_PROJECT_DIR/.claude/hooks/{_script}"
        HOOK_DEFS[_name].append({
            "event": _e["event"],
            "entry": {"matcher": _e.get("matcher", ""), "hooks": [{"type": "command", "command": _cmd, "timeout": _e["timeout"]}]},
            "fingerprint": _script,
        })

# Fallback: if hook-defs.json missing, keep hardcoded sync-agents for safety
if not HOOK_DEFS:
    HOOK_DEFS = {
        "sync-agents": [{
            "event": "SessionStart",
            "entry": {"matcher": "", "hooks": [{"type": "command", "command": "bash -c 'export HOME=$(eval echo ~$(id -un)); [ -x \"$HOME/.claude-agents/hooks/sync-agents.sh\" ] && \"$HOME/.claude-agents/hooks/sync-agents.sh\" || true'", "timeout": 30}]},
            "fingerprint": "sync-agents.sh",
        }]
    }

# Read or create settings
if os.path.exists(settings_file):
    with open(settings_file) as f:
        try:
            settings = json.load(f)
        except json.JSONDecodeError:
            settings = {}
else:
    settings = {}

if "hooks" not in settings:
    settings["hooks"] = {}

for hook_name in hooks_to_process:
    if hook_name not in HOOK_DEFS:
        continue
    # HOOK_DEFS[name] is a list — iterate all entries for multi-event hooks
    for defn in HOOK_DEFS[hook_name]:
        event = defn["event"]
        fingerprint = defn["fingerprint"]

        if action == "add":
            if event not in settings["hooks"]:
                settings["hooks"][event] = []
            # Check if already present (by fingerprint AND matcher to avoid false dedup)
            entry_matcher = defn["entry"].get("matcher", "")
            already_present = False
            for entry in settings["hooks"][event]:
                if entry.get("matcher", "") != entry_matcher:
                    continue
                for h in entry.get("hooks", []):
                    if fingerprint in h.get("command", ""):
                        already_present = True
                        break
                if already_present:
                    break
            if not already_present:
                settings["hooks"][event].append(defn["entry"])

        elif action == "remove":
            if event in settings["hooks"]:
                entry_matcher = defn["entry"].get("matcher", "")
                settings["hooks"][event] = [
                    entry for entry in settings["hooks"][event]
                    if not (
                        entry.get("matcher", "") == entry_matcher and
                        any(fingerprint in h.get("command", "") for h in entry.get("hooks", []))
                    )
                ]
                if not settings["hooks"][event]:
                    del settings["hooks"][event]

# Clean up empty hooks dict
if not settings.get("hooks"):
    if "hooks" in settings:
        del settings["hooks"]

with open(settings_file, "w") as f:
    json.dump(settings, f, indent=2)
    f.write("\n")
PYEOF
}

# Remove settings.json hook entries whose scripts don't exist on disk.
# Safety net for uninstall — catches entries missed by fingerprint matching
# (e.g. manually added hooks, plugin hooks, or hooks from older versions).
cleanup_stale_hooks() {
    local settings_file="$1"
    local target_dir="$2"

    if [ ! -f "$settings_file" ]; then
        return 0
    fi

    if ! command -v python3 &>/dev/null; then
        return 0
    fi

    python3 - "$settings_file" "$target_dir" <<'PYEOF'
import json, sys, os

settings_file = sys.argv[1]
project_dir = sys.argv[2]

try:
    with open(settings_file) as f:
        settings = json.load(f)
except (json.JSONDecodeError, FileNotFoundError):
    sys.exit(0)

hooks = settings.get("hooks", {})
if not hooks:
    sys.exit(0)

removed = 0
for event in list(hooks.keys()):
    cleaned = []
    for entry in hooks[event]:
        keep = True
        for h in entry.get("hooks", []):
            cmd = h.get("command", "")
            resolved = cmd.replace("$CLAUDE_PROJECT_DIR", project_dir)
            # Skip inline bash -c (e.g. sync-agents) — can't validate path
            if resolved.startswith("bash -c"):
                continue
            # Extract script path
            if resolved.startswith("bash "):
                script_path = resolved[5:].strip()
            else:
                script_path = resolved.strip()
            if script_path and not os.path.exists(script_path):
                keep = False
                removed += 1
                break
        if keep:
            cleaned.append(entry)
    if cleaned:
        hooks[event] = cleaned
    else:
        del hooks[event]

if not hooks:
    if "hooks" in settings:
        del settings["hooks"]

if removed > 0:
    with open(settings_file, "w") as f:
        json.dump(settings, f, indent=2)
        f.write("\n")
    print(f"  Settings.json: removed {removed} stale entries (missing scripts)")
PYEOF
}

# ============================================================================
# Gitignore Management
# ============================================================================
# Maintains a marker block in .claude/.gitignore for our symlinks.
# User entries outside the block are never touched.

update_gitignore_block() {
    local target_dir="$1"
    local items="$2"      # space-separated list of manifest entry paths
    local gitignore="$target_dir/.claude/.gitignore"

    # Build the block content
    local block=""
    block="$GITIGNORE_MARKER_START"$'\n'

    for item in $items; do
        local bname
        bname=$(basename "$item")
        case "$item" in
            agents/*)          block="${block}agents/$bname"$'\n' ;;
            skills/railway/*)  block="${block}skills/$bname"$'\n' ;;
            skills/*)          block="${block}skills/$bname"$'\n' ;;
            hooks/*)           block="${block}hooks/$bname"$'\n' ;;
        esac
    done

    # Always gitignore our config and backup
    block="${block}$CONFIG_NAME"$'\n'
    block="${block}$BACKUP_DIR_NAME/"$'\n'

    # Generated content — toolkit artifacts that should never be committed
    block="${block}"$'\n'
    block="${block}# Generated content (toolkit artifacts)"$'\n'
    block="${block}knowledge/"$'\n'
    block="${block}wikis/"$'\n'
    block="${block}plans/"$'\n'
    block="${block}specs/"$'\n'
    block="${block}qa-knowledge/"$'\n'
    block="${block}extensions/"$'\n'
    block="${block}project-profile.md"$'\n'

    # State files (runtime data)
    block="${block}"$'\n'
    block="${block}# State files (runtime data)"$'\n'
    block="${block}.*.json"$'\n'
    block="${block}.triage-full-emitted"$'\n'
    block="${block}.fix-scope-lock.json"$'\n'
    block="${block}.fix-behavior-contract.md"$'\n'
    block="${block}.fix-baseline-summary.txt"$'\n'
    block="${block}.arth-decisions-legacy"$'\n'
    block="${block}.arth-decisions.env"$'\n'

    block="$block$GITIGNORE_MARKER_END"

    if [ -f "$gitignore" ]; then
        # Remove existing block if present, then append new one
        local tmp
        tmp=$(mktemp)
        local in_block=false
        while IFS= read -r line; do
            if [ "$line" = "$GITIGNORE_MARKER_START" ]; then
                in_block=true
                continue
            fi
            if [ "$line" = "$GITIGNORE_MARKER_END" ]; then
                in_block=false
                continue
            fi
            if ! $in_block; then
                echo "$line" >> "$tmp"
            fi
        done < "$gitignore"
        # Append our block
        echo "" >> "$tmp"
        echo "$block" >> "$tmp"
        mv "$tmp" "$gitignore"
    else
        # Create new file with just our block
        echo "$block" > "$gitignore"
    fi
}

remove_gitignore_block() {
    local target_dir="$1"
    local gitignore="$target_dir/.claude/.gitignore"

    if [ ! -f "$gitignore" ]; then
        return 0
    fi

    local tmp
    tmp=$(mktemp)
    local in_block=false
    while IFS= read -r line; do
        if [ "$line" = "$GITIGNORE_MARKER_START" ]; then
            in_block=true
            continue
        fi
        if [ "$line" = "$GITIGNORE_MARKER_END" ]; then
            in_block=false
            continue
        fi
        if ! $in_block; then
            echo "$line" >> "$tmp"
        fi
    done < "$gitignore"

    # Remove trailing blank lines
    sed -e :a -e '/^[[:space:]]*$/{ $d; N; ba; }' "$tmp" > "$gitignore" 2>/dev/null || mv "$tmp" "$gitignore"
    rm -f "$tmp"

    # If gitignore is now empty, remove it
    if [ ! -s "$gitignore" ]; then
        rm -f "$gitignore"
    fi
}

# Replace managed gitignore block with only generated-content entries that still exist.
# Called during uninstall — removes symlink entries but preserves protection for
# knowledge/, wikis/, plans/, etc. so they don't accidentally get committed.
replace_gitignore_with_generated_content() {
    local target_dir="$1"
    local gitignore="$target_dir/.claude/.gitignore"

    if [ ! -f "$gitignore" ]; then
        # No gitignore — inject generated-content entries if dirs exist
        inject_generated_content_gitignore "$target_dir"
        return
    fi

    # Remove the managed block
    remove_gitignore_block "$target_dir"

    # Re-inject generated-content entries for dirs that still exist
    inject_generated_content_gitignore "$target_dir"
}

# Inject gitignore entries for generated content that exists on disk.
# Standalone function — safe to call when no managed block exists.
inject_generated_content_gitignore() {
    local target_dir="$1"
    local gitignore="$target_dir/.claude/.gitignore"
    local claude_dir="$target_dir/.claude"

    # Collect entries for generated content that exists on disk
    local entries=""
    [ -d "$claude_dir/knowledge" ]      && entries="${entries}knowledge/"$'\n'
    [ -d "$claude_dir/wikis" ]          && entries="${entries}wikis/"$'\n'
    [ -d "$claude_dir/plans" ]          && entries="${entries}plans/"$'\n'
    [ -d "$claude_dir/specs" ]          && entries="${entries}specs/"$'\n'
    [ -d "$claude_dir/qa-knowledge" ]   && entries="${entries}qa-knowledge/"$'\n'
    [ -f "$claude_dir/project-profile.md" ] && entries="${entries}project-profile.md"$'\n'

    # Nothing to protect
    if [ -z "$entries" ]; then
        return 0
    fi

    local block=""
    block="# Generated content — preserved after toolkit uninstall"$'\n'
    block="${block}# Remove these entries if you want to commit this content to git"$'\n'
    block="${block}${entries}"

    if [ -f "$gitignore" ]; then
        # Avoid duplicates — check if any entry is already present
        local new_entries=""
        while IFS= read -r entry; do
            [ -z "$entry" ] && continue
            if ! grep -qF "$entry" "$gitignore" 2>/dev/null; then
                new_entries="${new_entries}${entry}"$'\n'
            fi
        done <<< "$entries"
        [ -z "$new_entries" ] && return 0

        local separator=""
        if [ -s "$gitignore" ]; then
            # Add blank line before our block if file doesn't end with one
            local last_char
            last_char=$(tail -c 1 "$gitignore" 2>/dev/null)
            separator=$'\n'
        fi
        printf '%s%s' "$separator" "# Generated content — preserved after toolkit uninstall
# Remove these entries if you want to commit this content to git
${new_entries}" >> "$gitignore"
    else
        printf '%s' "# Generated content — preserved after toolkit uninstall
# Remove these entries if you want to commit this content to git
${entries}" > "$gitignore"
    fi
}

# ============================================================================
# CLAUDE.md Managed Block (toolkit instructions that auto-update)
# ============================================================================

update_claudemd_block() {
    local target_dir="$1"
    local mode="${2:-silent}"   # "silent" = update existing block only, "ask" = offer to inject
    local claudemd="$target_dir/CLAUDE.md"

    # No template? Nothing to do.
    if [ ! -f "$CLAUDEMD_MANAGED_TEMPLATE" ]; then
        return 0
    fi

    # No CLAUDE.md? Nothing to do. (--init creates it separately)
    if [ ! -f "$claudemd" ]; then
        return 0
    fi

    # Build the block content (markers + template)
    local block_content
    block_content="$CLAUDEMD_MARKER_START"$'\n'
    block_content+=$(cat "$CLAUDEMD_MANAGED_TEMPLATE")
    block_content+=$'\n'"$CLAUDEMD_MARKER_END"

    # Check if markers already exist
    if grep -qF "$CLAUDEMD_MARKER_START" "$claudemd" 2>/dev/null; then
        # Markers exist — replace the block in-place
        local tmp
        tmp=$(mktemp)
        local in_block=false
        local replaced=false
        while IFS= read -r line; do
            if [ "$line" = "$CLAUDEMD_MARKER_START" ]; then
                in_block=true
                if ! $replaced; then
                    echo "$block_content" >> "$tmp"
                    replaced=true
                fi
                continue
            fi
            if $in_block && [ "$line" = "$CLAUDEMD_MARKER_END" ]; then
                in_block=false
                continue
            fi
            if ! $in_block; then
                echo "$line" >> "$tmp"
            fi
        done < "$claudemd"
        mv "$tmp" "$claudemd"
        return 0
    fi

    # No markers yet — behavior depends on mode
    if [ "$mode" = "silent" ]; then
        # Silent mode (sync): don't inject into unmarked files
        return 0
    fi

    # Ask mode (upgrade/setup): offer to inject
    echo ""
    echo -e "  ${BOLD}CLAUDE.md toolkit instructions:${NC}"
    echo -e "  Your CLAUDE.md doesn't have toolkit instructions yet."
    echo -e "  These tell Claude how to use the toolkit (routing, session start, delegation)."
    echo -e "  They go in a managed block — your content won't be touched."
    echo ""

    if [ "$FORCE_YES" = "true" ]; then
        echo -e "  Adding toolkit instructions to CLAUDE.md (--yes)"
    else
        echo -n "  Add toolkit instructions to CLAUDE.md? [y/N] "
        local answer
        if [ -t 0 ]; then
            read -r answer < /dev/tty 2>/dev/null || read -r answer
        else
            read -r answer
        fi
        case "$answer" in
            y|Y) ;;
            *)
                echo -e "  ${DIM}Skipped — run --upgrade again to add later${NC}"
                return 0
                ;;
        esac
    fi

    # Inject after the first line (the # heading)
    local tmp
    tmp=$(mktemp)
    local first_line=true
    while IFS= read -r line; do
        echo "$line" >> "$tmp"
        if $first_line; then
            first_line=false
            echo "" >> "$tmp"
            echo "$block_content" >> "$tmp"
        fi
    done < "$claudemd"
    mv "$tmp" "$claudemd"
    echo -e "  ${GREEN}✓${NC} Added toolkit instructions to CLAUDE.md"
}

remove_claudemd_block() {
    local target_dir="$1"
    local claudemd="$target_dir/CLAUDE.md"

    if [ ! -f "$claudemd" ]; then
        return 0
    fi

    # No markers? Nothing to remove.
    if ! grep -qF "$CLAUDEMD_MARKER_START" "$claudemd" 2>/dev/null; then
        return 0
    fi

    claudemd_strip_block_file "$claudemd"
    echo -e "  CLAUDE.md: ${GREEN}removed toolkit instructions block${NC}"
}

# claudemd_strip_block_file <file> — strip the toolkit managed block in place
claudemd_strip_block_file() {
    local claudemd="$1"
    local tmp
    tmp=$(mktemp)
    local in_block=false
    local prev_blank=false
    while IFS= read -r line; do
        if [ "$line" = "$CLAUDEMD_MARKER_START" ]; then
            in_block=true
            continue
        fi
        if [ "$line" = "$CLAUDEMD_MARKER_END" ]; then
            in_block=false
            # Skip the blank line after the block too
            prev_blank=true
            continue
        fi
        if ! $in_block; then
            # Skip one blank line right after block removal
            if $prev_blank && [ -z "$line" ]; then
                prev_blank=false
                continue
            fi
            prev_blank=false
            echo "$line" >> "$tmp"
        fi
    done < "$claudemd"
    mv "$tmp" "$claudemd"
}

# ============================================================================
# Project State Detection
# ============================================================================
# Detects the state of the target project to tailor the setup experience.
# Returns: "greenfield" | "minimal" | "established"
#
# greenfield   — no .claude/ dir, or .claude/ exists but is mostly empty
# minimal      — .claude/ exists with settings.json/CLAUDE.md but few agents/skills
# established  — .claude/ exists with significant existing agents/skills/hooks

detect_project_state() {
    local target_dir="$1"

    # No .claude dir at all → greenfield
    if [ ! -d "$target_dir/.claude" ]; then
        echo "greenfield"
        return
    fi

    # Count existing non-symlink agents, skills, hooks
    local agent_count=0
    local skill_count=0
    local hook_count=0

    if [ -d "$target_dir/.claude/agents" ]; then
        for f in "$target_dir/.claude/agents"/*.md; do
            [ ! -f "$f" ] && continue
            [ -L "$f" ] && continue
            agent_count=$((agent_count + 1))
        done
    fi

    if [ -d "$target_dir/.claude/skills" ]; then
        for d in "$target_dir/.claude/skills"/*/; do
            [ ! -d "$d" ] && continue
            [ -L "${d%/}" ] && continue
            skill_count=$((skill_count + 1))
        done
        # Also count single-file skills
        for f in "$target_dir/.claude/skills"/*.md; do
            [ ! -f "$f" ] && continue
            [ -L "$f" ] && continue
            skill_count=$((skill_count + 1))
        done
    fi

    if [ -d "$target_dir/.claude/hooks" ]; then
        for f in "$target_dir/.claude/hooks"/*.sh; do
            [ ! -f "$f" ] && continue
            [ -L "$f" ] && continue
            hook_count=$((hook_count + 1))
        done
    fi

    local total=$((agent_count + skill_count + hook_count))

    # Has settings.json but very few custom tools → minimal
    if [ "$total" -le 2 ]; then
        if [ -f "$target_dir/.claude/settings.json" ] || [ -f "$target_dir/CLAUDE.md" ]; then
            echo "minimal"
        else
            echo "greenfield"
        fi
        return
    fi

    # Significant existing setup
    echo "established"
}

# ============================================================================
# Interactive Menu
# ============================================================================
# Pure bash interactive category selector.
# All UI output goes to stderr; result (selected categories) goes to stdout.

show_interactive_menu() {
    local target_dir="$1"
    local preselected="$2"  # space-separated category names, or "" for defaults
    local project_state="$3"  # greenfield | minimal | established

    local num_categories=11
    local current=0

    # Category names (indexed array — bash 3+ compatible)
    # Note: 'consulting' is a hidden category — not shown in menu.
    # Install via: INSTALLED_CATEGORIES="... consulting" in .claude-agents.conf
    local cat_names_0="core"
    local cat_names_1="strategy"
    local cat_names_2="development"
    local cat_names_3="quality"
    local cat_names_4="operations"
    local cat_names_5="hooks"
    local cat_names_6="guardrails"
    local cat_names_7="railway"
    local cat_names_8="superpowers"
    local cat_names_9="research"
    local cat_names_10="router"

    # Initialize selections from defaults
    local sel_0=1 sel_1=1 sel_2=1 sel_3=1 sel_4=1 sel_5=1 sel_6=1 sel_7=0 sel_8=0 sel_9=0 sel_10=1

    # Hidden categories (consulting) are preserved if already in config
    local _hidden_cats=""

    # Pre-populate from existing config if provided
    if [ -n "$preselected" ]; then
        sel_0=0; sel_1=0; sel_2=0; sel_3=0; sel_4=0; sel_5=0; sel_6=0; sel_7=0; sel_8=0; sel_9=0; sel_10=0
        for cat in $preselected; do
            case "$cat" in
                core)        sel_0=1 ;;
                strategy)    sel_1=1 ;;
                development) sel_2=1 ;;
                quality)     sel_3=1 ;;
                operations)  sel_4=1 ;;
                hooks)       sel_5=1 ;;
                guardrails)  sel_6=1 ;;
                railway)     sel_7=1 ;;
                superpowers) sel_8=1 ;;
                research)    sel_9=1 ;;
                router)      sel_10=1 ;;
                consulting)  _hidden_cats="$_hidden_cats consulting" ;;
            esac
        done
    fi

    # Hide cursor
    printf '\033[?25l' >&2

    # Ensure cursor is restored on exit/interrupt
    trap 'printf "\033[?25h" >&2' EXIT INT TERM

    # Header
    echo "" >&2
    echo -e "${BOLD}Claude Agents — Setup${NC}" >&2
    echo -e "Target: ${CYAN}$target_dir${NC}" >&2
    echo "" >&2

    # Show project state context
    case "$project_state" in
        greenfield)
            echo -e "${GREEN}Fresh project detected.${NC} We'll set up the full toolkit — agents, skills," >&2
            echo -e "hooks, and workflows — so Claude Code works optimally from day one." >&2
            echo "" >&2
            ;;
        minimal)
            echo -e "${CYAN}Existing project with basic Claude Code setup.${NC} We'll add our agents" >&2
            echo -e "and skills alongside your existing configuration. Your CLAUDE.md and" >&2
            echo -e "settings stay untouched — we only add, never replace." >&2
            echo "" >&2
            # Count and show what they have
            local their_agents=0 their_skills=0 their_hooks=0
            if [ -d "$target_dir/.claude/agents" ]; then
                for f in "$target_dir/.claude/agents"/*.md; do
                    [ -f "$f" ] && [ ! -L "$f" ] && their_agents=$((their_agents + 1))
                done
            fi
            if [ -d "$target_dir/.claude/skills" ]; then
                for d in "$target_dir/.claude/skills"/*/; do
                    [ -d "$d" ] && [ ! -L "${d%/}" ] && their_skills=$((their_skills + 1))
                done
            fi
            if [ -d "$target_dir/.claude/hooks" ]; then
                for f in "$target_dir/.claude/hooks"/*.sh; do
                    [ -f "$f" ] && [ ! -L "$f" ] && their_hooks=$((their_hooks + 1))
                done
            fi
            if [ $((their_agents + their_skills + their_hooks)) -gt 0 ]; then
                echo -e "  ${DIM}Your existing tools: ${their_agents} agents, ${their_skills} skills, ${their_hooks} hooks${NC}" >&2
                echo -e "  ${DIM}These will be auto-discovered by the triage router and work${NC}" >&2
                echo -e "  ${DIM}alongside our portable tools — better together.${NC}" >&2
                echo "" >&2
            fi
            ;;
        established)
            echo -e "${YELLOW}Established Claude Code project detected.${NC} Your existing agents," >&2
            echo -e "skills, and hooks are preserved. We symlink our tools alongside yours —" >&2
            echo -e "the triage router auto-discovers everything and routes optimally." >&2
            echo "" >&2
            ;;
    esac

    echo "Select categories to install (arrows to move, space to toggle, enter to confirm):" >&2
    echo "" >&2

    # Save cursor position for reliable re-rendering
    printf '\033[s' >&2

    while true; do
        # Restore cursor to saved position before each render
        printf '\033[u' >&2

        # Render each category line
        local i=0
        while [ "$i" -lt "$num_categories" ]; do
            local prefix="  "
            if [ "$i" -eq "$current" ]; then
                prefix="> "
            fi

            # Get selection state
            local sel_val=0
            case "$i" in
                0) sel_val=$sel_0 ;; 1) sel_val=$sel_1 ;; 2) sel_val=$sel_2 ;;
                3) sel_val=$sel_3 ;; 4) sel_val=$sel_4 ;; 5) sel_val=$sel_5 ;;
                6) sel_val=$sel_6 ;; 7) sel_val=$sel_7 ;; 8) sel_val=$sel_8 ;;
                9) sel_val=$sel_9 ;; 10) sel_val=$sel_10 ;;
            esac

            local checkbox="[ ]"
            if [ "$sel_val" -eq 1 ]; then
                checkbox="[x]"
            fi
            # Core is required — show locked indicator
            if [ "$i" -eq 0 ]; then
                checkbox="[x]"  # Always checked, cannot toggle
            fi

            # Get label and description
            local cat_name=""
            case "$i" in
                0) cat_name="core" ;; 1) cat_name="strategy" ;; 2) cat_name="development" ;;
                3) cat_name="quality" ;; 4) cat_name="operations" ;; 5) cat_name="hooks" ;;
                6) cat_name="guardrails" ;; 7) cat_name="railway" ;; 8) cat_name="superpowers" ;;
                9) cat_name="research" ;; 10) cat_name="router" ;;
            esac

            local label desc
            label=$(get_category_label "$cat_name")
            desc=$(get_category_desc "$cat_name")

            # Highlight current row
            if [ "$i" -eq "$current" ]; then
                printf '\033[K' >&2
                printf "${BOLD}%s %s %-22s${NC} %s\n" "$prefix" "$checkbox" "$label" "$desc" >&2
            else
                printf '\033[K' >&2
                printf "%s %s %-22s ${DIM}%s${NC}\n" "$prefix" "$checkbox" "$label" "$desc" >&2
            fi

            i=$((i + 1))
        done

        # Read key
        IFS= read -rsn1 key < /dev/tty 2>/dev/null || IFS= read -rsn1 key

        if [ "$key" = $'\x1b' ]; then
            IFS= read -rsn2 key < /dev/tty 2>/dev/null || IFS= read -rsn2 key
            case "$key" in
                '[A')  # Up
                    current=$(( (current - 1 + num_categories) % num_categories ))
                    ;;
                '[B')  # Down
                    current=$(( (current + 1) % num_categories ))
                    ;;
            esac
        elif [ "$key" = " " ]; then
            # Toggle selection (core is always-on — cannot be deselected)
            case "$current" in
                0) ;; # core is required — no toggle
                1) sel_1=$(( 1 - sel_1 )) ;; 2) sel_2=$(( 1 - sel_2 )) ;;
                3) sel_3=$(( 1 - sel_3 )) ;; 4) sel_4=$(( 1 - sel_4 )) ;;
                5) sel_5=$(( 1 - sel_5 )) ;; 6) sel_6=$(( 1 - sel_6 )) ;;
                7) sel_7=$(( 1 - sel_7 )) ;; 8) sel_8=$(( 1 - sel_8 )) ;;
                9) sel_9=$(( 1 - sel_9 )) ;; 10) sel_10=$(( 1 - sel_10 )) ;;
            esac
        elif [ "$key" = "" ]; then
            # Enter — confirm
            break
        fi

        # Cursor restore happens at top of loop via \033[u
    done

    # Restore cursor
    printf '\033[?25h' >&2
    trap - EXIT INT TERM

    echo "" >&2

    # Build result string (to stdout)
    local result=""
    [ "$sel_0" -eq 1 ] && result="$result core"
    [ "$sel_1" -eq 1 ] && result="$result strategy"
    [ "$sel_2" -eq 1 ] && result="$result development"
    [ "$sel_3" -eq 1 ] && result="$result quality"
    [ "$sel_4" -eq 1 ] && result="$result operations"
    [ "$sel_5" -eq 1 ] && result="$result hooks"
    [ "$sel_6" -eq 1 ] && result="$result guardrails"
    [ "$sel_7" -eq 1 ] && result="$result railway"
    [ "$sel_8" -eq 1 ] && result="$result superpowers"
    [ "$sel_9" -eq 1 ] && result="$result research"
    [ "$sel_10" -eq 1 ] && result="$result router"

    # Re-append hidden categories that were already in config
    result="$result$_hidden_cats"

    # Trim leading space and output
    echo "${result# }"
}

# ============================================================================
# Symlink Helpers
# ============================================================================

# safe_symlink: Default mode for daily sync
# - Symlink exists → update (it's ours)
# - Regular file exists → SKIP (project override)
# - Doesn't exist → create symlink
safe_symlink() {
    local source="$1"  # Absolute path in repo
    local target="$2"  # Absolute path in project .claude/

    if [ -L "$target" ]; then
        # It's a symlink — update it (managed by us)
        rm "$target"
        ln -sfn "$source" "$target"
        UPDATED=$((UPDATED + 1))
    elif [ -e "$target" ]; then
        # Regular file/dir exists — project override, skip
        SKIPPED=$((SKIPPED + 1))
    else
        # Doesn't exist — create symlink
        local target_dir
        target_dir=$(dirname "$target")
        mkdir -p "$target_dir"
        ln -sfn "$source" "$target"
        CREATED=$((CREATED + 1))
    fi
}

# convert_to_symlink: One-time migration mode (--convert)
# - Symlink exists → update
# - Regular file, matches repo → replace with symlink
# - Regular file, differs → SKIP + warn (project override)
# - Doesn't exist → create symlink
convert_to_symlink() {
    local source="$1"
    local target="$2"

    if [ -L "$target" ]; then
        # Already a symlink — update
        rm "$target"
        ln -sfn "$source" "$target"
        UPDATED=$((UPDATED + 1))
    elif [ -d "$target" ] && [ -d "$source" ]; then
        # Both are directories — compare contents
        if diff -rq "$source" "$target" >/dev/null 2>&1; then
            # Contents match — replace with symlink
            rm -rf "$target"
            ln -sfn "$source" "$target"
            CONVERTED=$((CONVERTED + 1))
        else
            # Differs — project override
            echo -e "  ${YELLOW}OVERRIDE${NC} $(basename "$target") (differs from repo)"
            SKIPPED=$((SKIPPED + 1))
        fi
    elif [ -f "$target" ] && [ -f "$source" ]; then
        # Both are files — compare
        if diff -q "$source" "$target" >/dev/null 2>&1; then
            # Matches — replace with symlink
            rm "$target"
            ln -sfn "$source" "$target"
            CONVERTED=$((CONVERTED + 1))
        else
            # Differs — project override
            echo -e "  ${YELLOW}OVERRIDE${NC} $(basename "$target") (differs from repo)"
            SKIPPED=$((SKIPPED + 1))
        fi
    elif [ ! -e "$target" ]; then
        # Doesn't exist — create
        local target_dir
        target_dir=$(dirname "$target")
        mkdir -p "$target_dir"
        ln -sfn "$source" "$target"
        CREATED=$((CREATED + 1))
    else
        echo -e "  ${RED}ERROR${NC} $(basename "$target") — unexpected state"
        ERRORS=$((ERRORS + 1))
    fi
}

# ============================================================================
# Brownfield Assessment Helpers
# ============================================================================

# get_size: Returns total bytes for a file or directory
get_size() {
    local path="$1"
    if [ -f "$path" ]; then
        wc -c < "$path" | tr -d ' '
    elif [ -d "$path" ]; then
        find "$path" -type f -exec cat {} + 2>/dev/null | wc -c | tr -d ' '
    else
        echo "0"
    fi
}

# classify_file: Compare a regular file/dir at target to its toolkit source
# Returns: SYMLINK | MISSING | IDENTICAL | STALE | CUSTOMIZED | MODIFIED
classify_file() {
    local source="$1"
    local target="$2"

    if [ -L "$target" ]; then
        echo "SYMLINK"
        return
    fi

    if [ ! -e "$target" ]; then
        echo "MISSING"
        return
    fi

    # Compare content
    if [ -d "$source" ] && [ -d "$target" ]; then
        if diff -rq "$source" "$target" >/dev/null 2>&1; then
            echo "IDENTICAL"
            return
        fi
    elif [ -f "$source" ] && [ -f "$target" ]; then
        if diff -q "$source" "$target" >/dev/null 2>&1; then
            echo "IDENTICAL"
            return
        fi
    fi

    # Size-based classification
    local source_size target_size
    source_size=$(get_size "$source")
    target_size=$(get_size "$target")

    if [ "$source_size" -eq 0 ]; then
        echo "MODIFIED"
        return
    fi

    local ratio=$((target_size * 100 / source_size))

    if [ "$ratio" -lt 70 ]; then
        echo "STALE"
    elif [ "$ratio" -gt 150 ]; then
        echo "CUSTOMIZED"
    else
        echo "MODIFIED"
    fi
}

# generate_config_from_existing: Scan what exists in .claude/ and derive a config
# Args: $1=target_dir $2=dry_run (optional, "true" to skip writing)
# Echoes: space-separated category list
generate_config_from_existing() {
    local target_dir="$1"
    local dry_run="${2:-false}"

    local categories="core"

    local cat_list="strategy development quality operations hooks guardrails router railway superpowers research"
    for cat in $cat_list; do
        local items
        items=$(get_category_items "$cat")
        local found=false
        for item in $items; do
            local bname target_path
            bname=$(basename "$item")
            case "$item" in
                agents/*)          target_path="$target_dir/.claude/agents/$bname" ;;
                skills/railway/*)  target_path="$target_dir/.claude/skills/$bname" ;;
                skills/*)          target_path="$target_dir/.claude/skills/$bname" ;;
                hooks/*)           target_path="$target_dir/.claude/hooks/$bname" ;;
                *)                 continue ;;
            esac
            if [ -e "$target_path" ] || [ -L "$target_path" ]; then
                found=true
                break
            fi
        done
        if $found; then
            categories="$categories $cat"
        fi
    done

    if [ "$dry_run" != "true" ]; then
        write_config "$target_dir" "$categories"
    fi

    echo "$categories"
}

# smart_sync: Enhanced symlink for brownfield upgrades
# - Symlink → update (same as safe_symlink)
# - Missing → create symlink (same as safe_symlink)
# - IDENTICAL regular file → backup + convert to symlink
# - STALE regular file → backup + convert to symlink + warning
# - CUSTOMIZED/MODIFIED → skip
smart_sync() {
    local source="$1"
    local target="$2"

    if [ -L "$target" ]; then
        rm "$target"
        ln -sfn "$source" "$target"
        UPDATED=$((UPDATED + 1))
        return
    fi

    if [ ! -e "$target" ]; then
        local target_parent
        target_parent=$(dirname "$target")
        mkdir -p "$target_parent"
        ln -sfn "$source" "$target"
        CREATED=$((CREATED + 1))
        return
    fi

    # Regular file/dir exists
    local bname
    bname=$(basename "$target")

    # Check --skip list (only for regular files — symlinks still updated, missing still created)
    if [ -n "$SKIP_ITEMS" ] && echo ",$SKIP_ITEMS," | grep -q ",$bname,"; then
        SKIPPED=$((SKIPPED + 1))
        return
    fi

    # Classify it
    local classification
    classification=$(classify_file "$source" "$target")

    # Derive project root from target path (strip /.claude/...)
    local project_root
    project_root=$(echo "$target" | sed 's|/.claude/.*||')
    local bdir
    bdir=$(backup_dir "$project_root")
    mkdir -p "$bdir"

    case "$classification" in
        IDENTICAL)
            # Backup + convert to symlink
            cp -a "$target" "$bdir/$bname.pre-upgrade" 2>/dev/null || true
            if [ -d "$target" ]; then
                rm -rf "$target"
            else
                rm "$target"
            fi
            ln -sfn "$source" "$target"
            CONVERTED=$((CONVERTED + 1))
            ;;
        STALE)
            # Defer for interactive confirmation (or auto-convert with --yes)
            STALE_DEFERRED+=("$source|$target|$bname")
            ;;
        CUSTOMIZED|MODIFIED)
            SKIPPED=$((SKIPPED + 1))
            ;;
    esac
}

# do_stale_upgrade: Performs the actual backup + symlink conversion for a stale item
do_stale_upgrade() {
    local source="$1" target="$2" name="$3"
    local project_root
    project_root=$(echo "$target" | sed 's|/.claude/.*||')
    local bdir
    bdir=$(backup_dir "$project_root")
    mkdir -p "$bdir"

    cp -a "$target" "$bdir/$name.pre-upgrade" 2>/dev/null || true
    if [ -d "$target" ]; then
        rm -rf "$target"
    else
        rm "$target"
    fi
    ln -sfn "$source" "$target"
    UPGRADED=$((UPGRADED + 1))
}

# prompt_stale_conversion: Interactive per-file confirmation for stale items
prompt_stale_conversion() {
    local source="$1" target="$2" name="$3"
    local source_size target_size
    source_size=$(get_size "$source")
    target_size=$(get_size "$target")
    local ratio=0
    if [ "$source_size" -gt 0 ]; then
        ratio=$((target_size * 100 / source_size))
    fi

    echo -e "    ⚠ ${BOLD}$name${NC} (${target_size}B → ${source_size}B toolkit — ${ratio}%)"

    # Show preview of each version
    local your_line="" toolkit_line=""
    if [ -f "$target" ]; then
        your_line=$(head -5 "$target" 2>/dev/null | grep -v '^$' | grep -v '^---$' | head -1 | cut -c1-80)
    elif [ -d "$target" ]; then
        your_line="[directory: $(ls "$target" 2>/dev/null | wc -l | tr -d ' ') files]"
    fi
    if [ -f "$source" ]; then
        toolkit_line=$(head -5 "$source" 2>/dev/null | grep -v '^$' | grep -v '^---$' | head -1 | cut -c1-80)
    elif [ -d "$source" ]; then
        toolkit_line="[directory: $(ls "$source" 2>/dev/null | wc -l | tr -d ' ') files]"
    fi
    echo -e "      ${DIM}Your version:${NC}    $your_line"
    echo -e "      ${DIM}Toolkit version:${NC} $toolkit_line"

    while true; do
        if [ "$FORCE_YES" = "true" ]; then
            echo -e "      Replace with toolkit version? [y/N/d(diff)] ${GREEN}y${NC} (--yes)"
            do_stale_upgrade "$source" "$target" "$name"
            echo -e "      ${GREEN}✓ Upgraded${NC} $name"
            return
        fi
        printf "      Replace with toolkit version? [y/N/d(diff)] " >&2
        if [ -t 0 ]; then
            read -r answer < /dev/tty 2>/dev/null || read -r answer
        else
            read -r answer
        fi
        case "$answer" in
            y|Y)
                do_stale_upgrade "$source" "$target" "$name"
                echo -e "      ${GREEN}✓ Upgraded${NC} $name"
                return
                ;;
            d|D)
                echo ""
                if [ -d "$target" ]; then
                    diff -r "$target" "$source" 2>/dev/null | head -40 || true
                else
                    diff "$target" "$source" 2>/dev/null | head -40 || true
                fi
                echo -e "      ${DIM}(showing first 40 lines of diff)${NC}"
                echo ""
                ;;
            *)
                echo -e "      ${CYAN}Kept${NC} your version of $name"
                KEPT=$((KEPT + 1))
                return
                ;;
        esac
    done
}

# ============================================================================
# Manifest Parsing
# ============================================================================

# Process entries from the manifest
# Args: $1=target_dir $2=mode(safe|convert) $3=include_railway(true|false) $4=filter_items(optional)
# If filter_items is provided (space-separated paths), only those entries are processed.
# If empty, all entries are processed (with railway controlled by $3).
process_manifest() {
    local target_dir="$1"
    local mode="$2"
    local include_railway="$3"
    local filter_items="${4:-}"

    local linker="safe_symlink"
    if [ "$mode" = "convert" ]; then
        linker="convert_to_symlink"
    elif [ "$mode" = "smart" ]; then
        linker="smart_sync"
    fi

    while IFS= read -r line; do
        # Skip comments and empty lines
        [[ "$line" =~ ^#.*$ ]] && continue
        [[ -z "$line" ]] && continue

        local entry_type entry_path
        entry_type=$(echo "$line" | awk '{print $1}')
        entry_path=$(echo "$line" | awk '{print $2}')

        # Apply filter if provided
        if [ -n "$filter_items" ]; then
            local in_filter=false
            for allowed in $filter_items; do
                if [ "$entry_path" = "$allowed" ]; then
                    in_filter=true
                    break
                fi
            done
            if ! $in_filter; then
                continue
            fi
        else
            # No filter — use railway flag for backwards compat
            if [ "$entry_type" = "railway-skill-dir" ] && [ "$include_railway" != "true" ]; then
                continue
            fi
        fi

        local source_abs="$SCRIPT_DIR/$entry_path"
        local target_abs=""

        case "$entry_type" in
            agent)
                local filename
                filename=$(basename "$entry_path")
                target_abs="$target_dir/.claude/agents/$filename"
                ;;
            skill)
                local filename
                filename=$(basename "$entry_path")
                target_abs="$target_dir/.claude/skills/$filename"
                ;;
            skill-dir)
                local dirname
                dirname=$(basename "$entry_path")
                target_abs="$target_dir/.claude/skills/$dirname"
                ;;
            hook)
                local filename
                filename=$(basename "$entry_path")
                target_abs="$target_dir/.claude/hooks/$filename"
                ;;
            railway-skill-dir)
                local dirname
                dirname=$(basename "$entry_path")
                target_abs="$target_dir/.claude/skills/$dirname"
                ;;
            cowork-skill-dir)
                # Cowork dispatch skills are plugin-only — not installed in OG toolkit
                continue
                ;;
            script)
                # User-run helpers live in place under ~/.claude-agents/scripts/
                # (this checkout) and are compiled into plugin scripts/ — never symlinked
                continue
                ;;
            extension-dir)
                # Extension packs are plugin-only: compiler.sh ships them into a
                # bundle's extensions/ when its "extensions" field opts in
                # (extensions/PACK-AUTHORING.md). Never symlinked by install.sh.
                continue
                ;;
            example-dir)
                local dirname
                dirname=$(basename "$entry_path")
                target_abs="$target_dir/.claude/examples/$dirname"
                ;;
            *)
                echo -e "  ${YELLOW}WARN${NC} Unknown entry type: $entry_type"
                continue
                ;;
        esac

        # Verify source exists
        if [ ! -e "$source_abs" ]; then
            echo -e "  ${RED}MISSING${NC} $entry_path (not found in repo)"
            ERRORS=$((ERRORS + 1))
            continue
        fi

        $linker "$source_abs" "$target_abs"
    done < "$MANIFEST"
}

# ============================================================================
# Deselection Handler (Phase 7)
# ============================================================================
# Removes items for categories that were previously installed but are now deselected.

remove_category_items() {
    local target_dir="$1"
    local category="$2"
    local items
    items=$(get_category_items "$category")

    for item in $items; do
        local target_abs=""
        local bname
        bname=$(basename "$item")

        case "$item" in
            agents/*)          target_abs="$target_dir/.claude/agents/$bname" ;;
            skills/railway/*)  target_abs="$target_dir/.claude/skills/$bname" ;;
            skills/*)          target_abs="$target_dir/.claude/skills/$bname" ;;
            hooks/*)           target_abs="$target_dir/.claude/hooks/$bname" ;;
        esac

        # Only remove if it's a symlink pointing to our repo
        if [ -L "$target_abs" ]; then
            local link_target
            link_target=$(readlink "$target_abs" 2>/dev/null || true)
            if echo "$link_target" | grep -q "/.claude-agents/"; then
                rm "$target_abs"
                REMOVED=$((REMOVED + 1))
            fi
        fi
    done

    # Remove corresponding hooks from settings.json
    local hooks_to_remove
    hooks_to_remove=$(get_category_hooks "$category")
    if [ -n "$hooks_to_remove" ]; then
        merge_settings_hooks "$target_dir/.claude/settings.json" "remove" "$hooks_to_remove"
    fi
}

handle_deselection() {
    local target_dir="$1"
    local old_cats="$2"
    local new_cats="$3"

    for old_cat in $old_cats; do
        local still_selected=false
        for new_cat in $new_cats; do
            if [ "$old_cat" = "$new_cat" ]; then
                still_selected=true
                break
            fi
        done

        if ! $still_selected; then
            echo -e "  Removing ${YELLOW}$old_cat${NC} (deselected)..."
            remove_category_items "$target_dir" "$old_cat"
        fi
    done
}

# ============================================================================
# Uninstall Handler (Phase 4)
# ============================================================================

handle_uninstall() {
    local target_dir="$1"

    echo -e "${BOLD}Claude Agents — Uninstall${NC}"
    echo -e "Target: ${CYAN}$target_dir${NC}"
    echo ""

    local bdir
    bdir=$(backup_dir "$target_dir")
    local manifest_file="$bdir/manifest.txt"

    # Count what will be removed
    local symlink_count=0
    local preserved_count=0

    if [ -f "$manifest_file" ]; then
        while IFS= read -r item_path; do
            [ -z "$item_path" ] && continue
            if [ -L "$item_path" ]; then
                local link_target
                link_target=$(readlink "$item_path" 2>/dev/null || true)
                if echo "$link_target" | grep -qE "/\.claude-agents/|/\.rendered/"; then
                    symlink_count=$((symlink_count + 1))
                fi
            elif [ -e "$item_path" ]; then
                preserved_count=$((preserved_count + 1))
            fi
        done < "$manifest_file"
    else
        # No manifest — scan for symlinks
        for subdir in agents skills hooks examples; do
            local search_dir="$target_dir/.claude/$subdir"
            [ ! -d "$search_dir" ] && continue
            for item in "$search_dir"/*; do
                [ ! -e "$item" ] && [ ! -L "$item" ] && continue
                if [ -L "$item" ]; then
                    local link_target
                    link_target=$(readlink "$item" 2>/dev/null || true)
                    if echo "$link_target" | grep -qE "/\.claude-agents/|/\.rendered/"; then
                        symlink_count=$((symlink_count + 1))
                    fi
                fi
            done
        done
    fi

    echo "This will:"
    echo "  - Remove $symlink_count symlinks managed by claude-agents"
    if [ "$preserved_count" -gt 0 ]; then
        echo -e "  - ${GREEN}Preserve $preserved_count project-specific files${NC} (not ours)"
    fi
    if [ -f "$bdir/settings.json.bak" ]; then
        echo "  - Restore settings.json from backup"
    else
        echo "  - Remove our hook entries from settings.json"
    fi
    if [ -f "$bdir/gitignore.bak" ]; then
        echo "  - Restore .gitignore from backup"
    fi
    if [ -f "$(init_record_path "$target_dir")" ]; then
        echo "  - Remove what --init added (unchanged settings.json entries, empty dirs);"
        echo "    ask before deleting the CLAUDE.md it generated"
    fi
    echo "  - Remove config and backup files"
    echo ""

    # Confirm
    if [ "$FORCE_YES" = "true" ]; then
        echo -e "Proceed? [y/N] ${GREEN}y${NC} (--yes)"
    else
        printf "Proceed? [y/N] "
        local confirm
        if [ -t 0 ]; then
            read -r confirm < /dev/tty 2>/dev/null || read -r confirm
        else
            read -r confirm
        fi
        if [ "$confirm" != "y" ] && [ "$confirm" != "Y" ]; then
            echo "Aborted."
            exit 0
        fi
    fi

    echo ""

    # Step 1: Remove symlinks
    local removed=0
    local kept=0

    remove_our_symlinks() {
        local search_path="$1"
        if [ -L "$search_path" ]; then
            local lt
            lt=$(readlink "$search_path" 2>/dev/null || true)
            # Ours = points into ~/.claude-agents/ OR into the project's rendered
            # build dir (Extension Points v2 re-points managed links there).
            if echo "$lt" | grep -qE "/\.claude-agents/|/\.rendered/"; then
                rm "$search_path"
                removed=$((removed + 1))
                return
            fi
        fi
        if [ -e "$search_path" ] && [ ! -L "$search_path" ]; then
            kept=$((kept + 1))
        fi
    }

    if [ -f "$manifest_file" ]; then
        while IFS= read -r item_path; do
            [ -z "$item_path" ] && continue
            remove_our_symlinks "$item_path"
        done < "$manifest_file"
    else
        for subdir in agents skills hooks examples; do
            local search_dir="$target_dir/.claude/$subdir"
            [ ! -d "$search_dir" ] && continue
            for item in "$search_dir"/*; do
                [ ! -e "$item" ] && [ ! -L "$item" ] && continue
                remove_our_symlinks "$item"
            done
        done
    fi

    # Generated effort variants (install.sh --apply-model-policy --effort-variants) are ours too
    local variant
    for variant in "$target_dir/.claude/agents"/*-effort-*.md; do
        [ -f "$variant" ] && [ ! -L "$variant" ] || continue
        if grep -q "^generated_by: model-policy\$" "$variant" 2>/dev/null; then
            rm "$variant"
            removed=$((removed + 1))
        fi
    done

    echo -e "  Symlinks removed: ${GREEN}$removed${NC}"
    if [ "$kept" -gt 0 ]; then
        echo -e "  Project files preserved: ${GREEN}$kept${NC}"
    fi

    # Step 2: Restore settings.json
    if [ -f "$bdir/settings.json.bak" ]; then
        cp "$bdir/settings.json.bak" "$target_dir/.claude/settings.json"
        echo -e "  Settings.json: ${GREEN}restored from backup${NC}"
    elif [ -f "$target_dir/.claude/settings.json" ]; then
        # No backup — remove our hooks by fingerprint
        local hooks_to_remove
        hooks_to_remove=""
        if config_exists "$target_dir"; then
            load_config "$target_dir"
            hooks_to_remove="$CONF_SETTINGS_HOOKS_ADDED"
        elif [ -n "$(init_record_hooks "$target_dir")" ]; then
            # Non-interactive --init writes no config but records the hooks it merged
            hooks_to_remove="$(init_record_hooks "$target_dir")"
        else
            hooks_to_remove="sync-agents triage-router decisions-route-outcome intent-classifier session-end session-bootstrap pre-bash-guard pre-task-context pre-edit-guard post-test-summary post-edit-lint post-html-render post-deploy-health post-diff-test-compare post-git-state post-merge-cleanup escalation-guard project-setup pre-server-port-guard post-config-change-restart-reminder post-server-crash-watch otel-telemetry ensure-client-dir check-deliverable session-summary"
            hooks_to_remove="$hooks_to_remove jev-route-outcome"   # legacy alias: the hook's pre-rename name (until 1.2.0)
        fi
        if [ -n "$hooks_to_remove" ]; then
            merge_settings_hooks "$target_dir/.claude/settings.json" "remove" "$hooks_to_remove"
            echo -e "  Settings.json: ${GREEN}removed hook entries by name${NC}"
        fi

        # Safety net: remove ANY remaining entries whose scripts don't exist on disk
        cleanup_stale_hooks "$target_dir/.claude/settings.json" "$target_dir"
    fi

    # Step 2b: Remove what --init's settings template added (enabledPlugins, env,
    # template hooks) — only entries still exactly as init wrote them.
    undo_init_settings "$target_dir"

    # Step 2c: Remove empty directories --init created (before .gitignore is
    # rebuilt, so it does not re-protect directories that are gone)
    undo_init_dirs "$target_dir"

    # Step 3: Restore .gitignore (preserve generated-content entries if dirs exist)
    if [ -f "$bdir/gitignore.bak" ]; then
        cp "$bdir/gitignore.bak" "$target_dir/.claude/.gitignore"
        # Re-inject generated-content entries if those dirs/files still exist
        inject_generated_content_gitignore "$target_dir"
        echo -e "  .gitignore: ${GREEN}restored from backup + preserved generated-content entries${NC}"
    else
        replace_gitignore_with_generated_content "$target_dir"
        echo -e "  .gitignore: ${GREEN}replaced managed block with generated-content entries${NC}"
    fi

    # Step 3b: Remove CLAUDE.md managed block
    remove_claudemd_block "$target_dir"

    # Step 3c: If --init generated CLAUDE.md, ask before deleting it
    undo_init_claudemd "$target_dir"

    # Step 4: Remove the rendered build artifacts (Extension Points v2) — regenerated
    # on next install, never hand-edited, so safe to drop entirely.
    if [ -d "$target_dir/.claude/.rendered" ]; then
        rm -rf "$target_dir/.claude/.rendered"
        echo -e "  ${DIM}Removed .claude/.rendered/ (extension build artifacts)${NC}"
    fi

    # Step 4b: Remove empty directories
    for subdir in agents skills hooks examples; do
        local dir="$target_dir/.claude/$subdir"
        if [ -d "$dir" ]; then
            # Remove if empty (rmdir fails on non-empty, which is what we want)
            rmdir "$dir" 2>/dev/null && echo -e "  ${DIM}Removed empty .claude/$subdir/${NC}" || true
        fi
    done

    # Step 5: Remove our config and backup
    rm -f "$(config_path "$target_dir")"
    rm -rf "$bdir"
    if [ -f "$(init_record_path "$target_dir")" ]; then
        local init_made_claude_dir=false
        grep -q '"\.claude"' "$(init_record_path "$target_dir")" 2>/dev/null && init_made_claude_dir=true
        rm -f "$(init_record_path "$target_dir")"
        # .claude/ itself, if --init created it and nothing else is left in it
        if $init_made_claude_dir; then
            rmdir "$target_dir/.claude" 2>/dev/null && echo -e "  ${DIM}Removed empty .claude/ (created by --init)${NC}" || true
        fi
    fi

    echo ""

    # Step 6: Preserve summary — show what generated content survived
    local preserved=""
    local preserved_count=0
    local claude_dir="$target_dir/.claude"
    if [ -d "$claude_dir/knowledge" ]; then
        local kcount
        kcount=$(find "$claude_dir/knowledge" -type f 2>/dev/null | wc -l | tr -d ' ')
        preserved="${preserved}    .claude/knowledge/         ${kcount} files — learned conventions, domain rules\n"
        preserved_count=$((preserved_count + 1))
    fi
    if [ -d "$claude_dir/wikis" ]; then
        local wcount
        wcount=$(find "$claude_dir/wikis" -type f 2>/dev/null | wc -l | tr -d ' ')
        preserved="${preserved}    .claude/wikis/             ${wcount} files — wiki knowledge articles\n"
        preserved_count=$((preserved_count + 1))
    fi
    if [ -d "$claude_dir/plans" ]; then
        local pcount
        pcount=$(find "$claude_dir/plans" -type f 2>/dev/null | wc -l | tr -d ' ')
        preserved="${preserved}    .claude/plans/             ${pcount} files — feature/implementation plans\n"
        preserved_count=$((preserved_count + 1))
    fi
    if [ -d "$claude_dir/specs" ]; then
        local scount
        scount=$(find "$claude_dir/specs" -type f 2>/dev/null | wc -l | tr -d ' ')
        preserved="${preserved}    .claude/specs/             ${scount} files — implementation specs\n"
        preserved_count=$((preserved_count + 1))
    fi
    if [ -d "$claude_dir/qa-knowledge" ]; then
        local qcount
        qcount=$(find "$claude_dir/qa-knowledge" -type f 2>/dev/null | wc -l | tr -d ' ')
        preserved="${preserved}    .claude/qa-knowledge/      ${qcount} files — QA learning data\n"
        preserved_count=$((preserved_count + 1))
    fi
    if [ -f "$claude_dir/project-profile.md" ]; then
        preserved="${preserved}    .claude/project-profile.md — calibration output\n"
        preserved_count=$((preserved_count + 1))
    fi

    echo -e "${BOLD}Uninstall complete.${NC}"
    echo ""

    if [ "$preserved_count" -gt 0 ]; then
        echo -e "  ${GREEN}Preserved${NC} (your project data — created by /calibrate, agents, and sessions):"
        echo -e "$preserved"
        echo "  These files are still gitignored. To remove everything:"
        echo "    rm -rf .claude/knowledge .claude/wikis .claude/plans .claude/specs .claude/qa-knowledge .claude/project-profile.md"
    else
        echo "  Your project is restored to its pre-install state."
    fi
}

# ============================================================================
# Setup Handler (Phase 2 + 7)
# ============================================================================
# Full interactive setup flow: detect state, show menu, install, configure.

handle_setup() {
    local target_dir="$1"

    # Detect project state
    local project_state
    project_state=$(detect_project_state "$target_dir")

    # Load existing config if present (for re-setup)
    local old_categories=""
    if config_exists "$target_dir"; then
        load_config "$target_dir"
        old_categories="$CONF_INSTALLED_CATEGORIES"
    fi

    # Show interactive menu
    local new_categories
    new_categories=$(show_interactive_menu "$target_dir" "$old_categories" "$project_state")

    if [ -z "$new_categories" ]; then
        echo -e "${YELLOW}No categories selected. Nothing to install.${NC}"
        exit 0
    fi

    echo -e "${BOLD}Claude Agents${NC} — Installing into: ${CYAN}$target_dir${NC}"
    echo ""

    # Snapshot backup (first time only)
    snapshot_pre_install "$target_dir"

    # Handle deselections (re-setup only)
    if [ -n "$old_categories" ]; then
        handle_deselection "$target_dir" "$old_categories" "$new_categories"
    fi

    # Build filter list from selected categories
    local filter_items
    filter_items=$(items_for_categories "$new_categories")

    # Ensure directories
    mkdir -p "$target_dir/.claude/agents"
    mkdir -p "$target_dir/.claude/skills"
    mkdir -p "$target_dir/.claude/hooks"

    # Process manifest (filtered)
    echo -e "Mode: ${GREEN}setup${NC} (interactive install)"
    process_manifest "$target_dir" "safe" "false" "$filter_items"

    # Merge settings.json hooks
    local hooks_to_add
    hooks_to_add=$(hooks_for_categories "$new_categories")
    if [ -n "$hooks_to_add" ]; then
        merge_settings_hooks "$target_dir/.claude/settings.json" "add" "$hooks_to_add"
    fi

    # If hooks were deselected, make sure they're removed
    if [ -n "$old_categories" ]; then
        local old_hooks new_hooks
        old_hooks=$(hooks_for_categories "$old_categories")
        new_hooks=$(hooks_for_categories "$new_categories")
        for oh in $old_hooks; do
            local still_needed=false
            for nh in $new_hooks; do
                if [ "$oh" = "$nh" ]; then
                    still_needed=true
                    break
                fi
            done
            if ! $still_needed; then
                merge_settings_hooks "$target_dir/.claude/settings.json" "remove" "$oh"
            fi
        done
    fi

    # Update .gitignore marker block
    update_gitignore_block "$target_dir" "$filter_items"

    # Create CLAUDE.md from template if it doesn't exist (greenfield setup)
    if [ ! -f "$target_dir/CLAUDE.md" ]; then
        local project_name
        project_name=$(basename "$target_dir")
        sed "s/{{PROJECT_NAME}}/$project_name/g" "$SCRIPT_DIR/templates/CLAUDE.md.template" > "$target_dir/CLAUDE.md"
        # Inject toolkit managed block into freshly created CLAUDE.md
        if [ -f "$CLAUDEMD_MANAGED_TEMPLATE" ]; then
            local tmp block_content
            tmp=$(mktemp)
            block_content="$CLAUDEMD_MARKER_START"$'\n'
            block_content+=$(cat "$CLAUDEMD_MANAGED_TEMPLATE")
            block_content+=$'\n'"$CLAUDEMD_MARKER_END"
            local first_line=true
            while IFS= read -r line; do
                echo "$line" >> "$tmp"
                if $first_line; then
                    first_line=false
                    echo "" >> "$tmp"
                    echo "$block_content" >> "$tmp"
                fi
            done < "$target_dir/CLAUDE.md"
            mv "$tmp" "$target_dir/CLAUDE.md"
        fi
        echo -e "  ${GREEN}Created${NC} CLAUDE.md (edit the TODOs)"
    fi

    # Update CLAUDE.md managed block (ask on setup, silent on sync)
    if [ "$MODE" = "setup" ]; then
        update_claudemd_block "$target_dir" "ask"
    else
        update_claudemd_block "$target_dir" "silent"
    fi

    # Make hooks executable
    for hook in "$target_dir/.claude/hooks/"*.sh; do
        if [ -f "$hook" ] || [ -L "$hook" ]; then
            chmod +x "$hook" 2>/dev/null || true
        fi
    done

    # Write config
    write_config "$target_dir" "$new_categories"

    # Post-install record (manifest.txt of symlinks)
    post_install_record "$target_dir"

    # Knowledge graph: create scaffold, gitignore, optional auto-ingest + smoke test
    local _kg_skill_dir="$target_dir/.claude/skills/knowledge-graph"
    if [ -d "$_kg_skill_dir" ] || [ -L "$_kg_skill_dir" ]; then
        post_install_knowledge_graph "$target_dir" "$_kg_skill_dir"
    fi

    # Extension Points v2 — render install-time extensions over the fresh symlinks
    render_extensions "$target_dir"

    # Summary
    echo ""
    echo -e "${BOLD}Done!${NC}"
    echo -e "  Created:   ${GREEN}$CREATED${NC}"
    echo -e "  Updated:   ${GREEN}$UPDATED${NC}"
    echo -e "  Skipped:   ${YELLOW}$SKIPPED${NC} (project overrides)"
    if [ "$REMOVED" -gt 0 ]; then
        echo -e "  Removed:   ${YELLOW}$REMOVED${NC} (deselected)"
    fi
    if [ "$ERRORS" -gt 0 ]; then
        echo -e "  Errors:    ${RED}$ERRORS${NC}"
    fi

    # Post-setup guidance based on project state
    echo ""
    case "$project_state" in
        greenfield)
            echo -e "${BOLD}Your project is ready!${NC} Here's what was set up:"
            echo ""
            echo "  Agents:  AI-powered specialists (architect, code-reviewer, design, PM, QA)"
            echo "  Skills:  Workflow automations (/planning, /implementation-plan, /implement, /pr, /issue)"
            echo "  Hooks:   Auto-sync on session start + cost-saving triage router"
            echo ""
            echo "Start with:"
            echo -e "  - Run ${CYAN}claude${NC} to begin — the triage router auto-delegates to cheap agents"
            echo -e "  - Use ${CYAN}/planning <feature>${NC} to draft a PRD, then ${CYAN}/implementation-plan <feature>${NC} to plan the build"
            echo -e "  - Use ${CYAN}/pr${NC} to create a PR with automated QA"
            echo -e "  - Use ${CYAN}/sync status${NC} to see what's installed"
            ;;
        minimal)
            echo -e "${BOLD}Tools installed alongside your existing setup.${NC}"
            echo ""
            echo "  Your existing agents/skills/hooks are auto-discovered by the triage"
            echo "  router and will be included in routing decisions alongside ours."
            echo ""
            echo -e "  Use ${CYAN}/sync status${NC} to see everything that's linked."
            echo -e "  Use ${CYAN}/sync setup${NC} to change your selections later."
            ;;
        established)
            echo -e "${BOLD}Portable tools symlinked — your project files are untouched.${NC}"
            echo ""
            echo "  The triage router sees both your tools and ours. Routing is automatic."
            echo -e "  Use ${CYAN}/sync status${NC} to review. Use ${CYAN}/sync setup${NC} to adjust."
            ;;
    esac

    # Cross-sell clade/arth if available
    if command -v clade &>/dev/null || command -v arth &>/dev/null; then
        echo ""
        echo -e "${BOLD}Also available:${NC}"
        if command -v clade &>/dev/null; then
            echo -e "  ${CYAN}clade sync${NC}                Translate toolkit to Cursor/Codex/Kiro/Gemini"
        fi
        if command -v arth &>/dev/null; then
            echo -e "  ${CYAN}arth setup .${NC}             Full setup: toolkit + multi-engine + dashboard"
        fi
    fi
}

# ============================================================================
# Sync From Config (Phase 6)
# ============================================================================
# Silent sync respecting previously configured categories.

handle_sync_from_config() {
    local target_dir="$1"

    if ! config_exists "$target_dir"; then
        # No config — fall through to full sync (backwards compat)
        return 1
    fi

    load_config "$target_dir"

    local filter_items
    filter_items=$(items_for_categories "$CONF_INSTALLED_CATEGORIES")

    # Ensure directories
    mkdir -p "$target_dir/.claude/agents"
    mkdir -p "$target_dir/.claude/skills"
    mkdir -p "$target_dir/.claude/hooks"

    echo -e "${BOLD}Claude Agents${NC} — Installing into: ${CYAN}$target_dir${NC}"
    echo ""
    echo -e "Mode: ${GREEN}sync${NC} (safe symlinks — won't touch regular files)"

    process_manifest "$target_dir" "safe" "false" "$filter_items"

    # Merge settings.json hooks (ensure all configured hooks are registered)
    local hooks_to_add
    hooks_to_add=$(hooks_for_categories "$CONF_INSTALLED_CATEGORIES")
    if [ -n "$hooks_to_add" ]; then
        merge_settings_hooks "$target_dir/.claude/settings.json" "add" "$hooks_to_add"
    fi

    # Update CLAUDE.md managed block (silent — only updates existing markers)
    update_claudemd_block "$target_dir" "silent"

    # Make hooks executable
    for hook in "$target_dir/.claude/hooks/"*.sh; do
        if [ -f "$hook" ] || [ -L "$hook" ]; then
            chmod +x "$hook" 2>/dev/null || true
        fi
    done

    # Update manifest.txt
    post_install_record "$target_dir"

    # Knowledge graph: create scaffold, gitignore, optional auto-ingest + smoke test
    local _kg_skill_dir="$target_dir/.claude/skills/knowledge-graph"
    if [ -d "$_kg_skill_dir" ] || [ -L "$_kg_skill_dir" ]; then
        post_install_knowledge_graph "$target_dir" "$_kg_skill_dir"
    fi

    # Extension Points v2 — render install-time extensions over the fresh symlinks
    render_extensions "$target_dir"

    # Summary
    echo ""
    echo -e "${BOLD}Done!${NC}"
    echo -e "  Created:   ${GREEN}$CREATED${NC}"
    echo -e "  Updated:   ${GREEN}$UPDATED${NC}"
    echo -e "  Skipped:   ${YELLOW}$SKIPPED${NC} (project overrides)"
    if [ "$RENDERED_COUNT" -gt 0 ]; then
        echo -e "  Rendered:  ${GREEN}$RENDERED_COUNT${NC} (extension points applied)"
    fi
    if [ "$ERRORS" -gt 0 ]; then
        echo -e "  Errors:    ${RED}$ERRORS${NC}"
    fi

    return 0
}

# ============================================================================
# Status Report
# ============================================================================

show_status() {
    local target_dir="$1"
    local include_railway="$2"

    echo -e "${BOLD}Claude Agents — Status Report${NC}"
    echo -e "Project: ${CYAN}$target_dir${NC}"
    echo -e "Repo:    ${CYAN}$SCRIPT_DIR${NC}"
    echo ""

    # Show config info if present
    if config_exists "$target_dir"; then
        load_config "$target_dir"
        echo -e "Config:  ${GREEN}found${NC} (categories: $CONF_INSTALLED_CATEGORIES)"
        echo ""
    else
        echo -e "Config:  ${YELLOW}none${NC} (using full manifest)"
        echo ""
    fi

    local linked=0
    local overridden=0
    local missing=0

    printf "%-14s %-30s %s\n" "TYPE" "NAME" "STATUS"
    printf "%-14s %-30s %s\n" "----" "----" "------"

    while IFS= read -r line; do
        [[ "$line" =~ ^#.*$ ]] && continue
        [[ -z "$line" ]] && continue

        local entry_type entry_path
        entry_type=$(echo "$line" | awk '{print $1}')
        entry_path=$(echo "$line" | awk '{print $2}')

        if [ "$entry_type" = "railway-skill-dir" ] && [ "$include_railway" != "true" ]; then
            continue
        fi

        local target_abs=""
        local display_name
        display_name=$(basename "$entry_path")

        case "$entry_type" in
            agent)          target_abs="$target_dir/.claude/agents/$display_name" ;;
            skill)          target_abs="$target_dir/.claude/skills/$display_name" ;;
            skill-dir)      target_abs="$target_dir/.claude/skills/$display_name" ;;
            hook)           target_abs="$target_dir/.claude/hooks/$display_name" ;;
            railway-skill-dir)
                entry_type="railway"
                target_abs="$target_dir/.claude/skills/$display_name"
                ;;
            cowork-skill-dir)
                # Plugin-only — skip in status display
                continue
                ;;
            script)
                # Lives in place under scripts/ — nothing to link, skip in status display
                continue
                ;;
            extension-dir)
                # Plugin-only (shipped by compiler.sh bundles) — never linked, skip in status display
                continue
                ;;
            example-dir)   target_abs="$target_dir/.claude/examples/$display_name" ;;
        esac

        local status=""
        if [ -L "$target_abs" ]; then
            status="${GREEN}symlinked${NC}"
            linked=$((linked + 1))
        elif [ -e "$target_abs" ]; then
            status="${YELLOW}override${NC}"
            overridden=$((overridden + 1))
        else
            status="${RED}missing${NC}"
            missing=$((missing + 1))
        fi

        printf "%-14s %-30s " "$entry_type" "$display_name"
        echo -e "$status"
    done < "$MANIFEST"

    echo ""
    echo -e "Symlinked: ${GREEN}$linked${NC}  Overridden: ${YELLOW}$overridden${NC}  Missing: ${RED}$missing${NC}"

    # Show project-specific items (auto-discovered)
    local project_agents=0
    local project_skills=0
    if [ -d "$target_dir/.claude/agents" ]; then
        for f in "$target_dir/.claude/agents"/*.md; do
            [ -f "$f" ] && [ ! -L "$f" ] && project_agents=$((project_agents + 1))
        done
    fi
    if [ -d "$target_dir/.claude/skills" ]; then
        for d in "$target_dir/.claude/skills"/*/; do
            [ -d "$d" ] && [ ! -L "${d%/}" ] && project_skills=$((project_skills + 1))
        done
    fi
    if [ $((project_agents + project_skills)) -gt 0 ]; then
        echo ""
        echo -e "${DIM}Project-specific (auto-discovered by triage router):${NC}"
        if [ -d "$target_dir/.claude/agents" ]; then
            for f in "$target_dir/.claude/agents"/*.md; do
                [ -f "$f" ] && [ ! -L "$f" ] && printf "  %-14s %s\n" "agent" "$(basename "$f")"
            done
        fi
        if [ -d "$target_dir/.claude/skills" ]; then
            for d in "$target_dir/.claude/skills"/*/; do
                [ -d "$d" ] && [ ! -L "${d%/}" ] && printf "  %-14s %s\n" "skill" "$(basename "$d")"
            done
        fi
    fi

}

# ============================================================================
# Scaffold (Greenfield)
# ============================================================================

# init_record_path <target_dir>
init_record_path() {
    echo "$1/.claude/$INIT_RECORD_NAME"
}

# write_init_record <target_dir> <had_claude_dir> <had_plans> <had_qa> <had_settings> <had_claudemd>
# Records what scaffold_project just created: the settings.json content it wrote
# (only when it created the file), the hash of the CLAUDE.md it generated
# (without the toolkit block, which --uninstall strips separately), and the
# directories it created. An existing record is kept: a re-run of --init on a
# scaffolded project adds nothing new, and the first record is the truth.
write_init_record() {
    local target_dir="$1"
    local record
    record=$(init_record_path "$target_dir")
    [ -f "$record" ] && return 0
    command -v python3 &>/dev/null || return 0
    local claudemd_hash=""
    if [ "$6" != "true" ] && [ -f "$target_dir/CLAUDE.md" ]; then
        local stripped
        stripped=$(mktemp)
        cp "$target_dir/CLAUDE.md" "$stripped"
        claudemd_strip_block_file "$stripped"
        claudemd_hash=$(shasum -a 256 "$stripped" | awk '{print $1}')
        rm -f "$stripped"
    fi
    python3 - "$record" "$target_dir/.claude/settings.json" "$2" "$3" "$4" "$5" "$claudemd_hash" <<'PYEOF'
import json, sys
record, settings, had_claude, had_plans, had_qa, had_settings, md_hash = sys.argv[1:8]
data = {"version": 1, "settings_json": None, "claude_md": None, "dirs_created": [], "hooks_merged": []}
if had_settings != "true":
    try:
        with open(settings) as f:
            data["settings_json"] = {"created": True, "content": json.load(f)}
    except (OSError, ValueError):
        pass
if md_hash:
    data["claude_md"] = {"created": True, "sha256": md_hash}
if had_qa != "true":
    data["dirs_created"].append(".claude/qa-knowledge")
if had_plans != "true":
    data["dirs_created"].append(".claude/plans")
if had_claude != "true":
    data["dirs_created"].append(".claude")
with open(record, "w") as f:
    json.dump(data, f, indent=2)
    f.write("\n")
PYEOF
}

# record_init_hooks <target_dir> <space-separated hook names>
# Adds the hook names a non-interactive --init merged into settings.json to the
# init record (that path writes no config, so uninstall would not know them).
record_init_hooks() {
    local record
    record=$(init_record_path "$1")
    [ -f "$record" ] || return 0
    command -v python3 &>/dev/null || return 0
    python3 - "$record" "$2" <<'PYEOF'
import json, sys
path, names = sys.argv[1], sys.argv[2].split()
with open(path) as f:
    data = json.load(f)
merged = data.get("hooks_merged") or []
data["hooks_merged"] = merged + [n for n in names if n not in merged]
with open(path, "w") as f:
    json.dump(data, f, indent=2)
    f.write("\n")
PYEOF
}

# init_record_hooks <target_dir> — prints the recorded hook names (space-separated)
init_record_hooks() {
    local record
    record=$(init_record_path "$1")
    [ -f "$record" ] || return 0
    python3 -c 'import json,sys; print(" ".join(json.load(open(sys.argv[1])).get("hooks_merged") or []))' "$record" 2>/dev/null || true
}

# undo_init_settings <target_dir>
# Removes from settings.json every entry --init's settings template added that
# is still exactly as init wrote it (enabledPlugins / env keys with the same
# value, identical hook groups). Entries the user added or changed stay. When
# init created the file and nothing user-authored is left, the file is removed.
undo_init_settings() {
    local target_dir="$1"
    local record settings
    record=$(init_record_path "$target_dir")
    settings="$target_dir/.claude/settings.json"
    [ -f "$record" ] && [ -f "$settings" ] || return 0
    command -v python3 &>/dev/null || return 0
    python3 - "$record" "$settings" <<'PYEOF'
import json, os, sys
record_path, settings_path = sys.argv[1], sys.argv[2]
with open(record_path) as f:
    record = json.load(f)
info = record.get("settings_json") or {}
if not info.get("created"):
    sys.exit(0)
added = info.get("content") or {}
try:
    with open(settings_path) as f:
        current = json.load(f)
except (OSError, ValueError):
    print("  Settings.json: not valid JSON, left as is")
    sys.exit(0)

removed = 0
for key, value in added.items():
    if key not in current:
        continue
    if key == "hooks" and isinstance(value, dict) and isinstance(current[key], dict):
        for event, groups in value.items():
            cur_groups = current["hooks"].get(event)
            if not isinstance(cur_groups, list):
                continue
            keep = [g for g in cur_groups if g not in groups]
            removed += len(cur_groups) - len(keep)
            if keep:
                current["hooks"][event] = keep
            else:
                del current["hooks"][event]
        if not current["hooks"]:
            del current["hooks"]
    elif isinstance(value, dict) and isinstance(current[key], dict):
        for sub, subval in value.items():
            if sub in current[key] and current[key][sub] == subval:
                del current[key][sub]
                removed += 1
        if not current[key]:
            del current[key]
    elif current[key] == value:
        del current[key]
        removed += 1

if not current:
    os.remove(settings_path)
    print("  Settings.json: removed (created by --init, no entries of yours left)")
else:
    with open(settings_path, "w") as f:
        json.dump(current, f, indent=2)
        f.write("\n")
    print(f"  Settings.json: removed {removed} --init entries, kept your own")
PYEOF
}

# undo_init_claudemd <target_dir>
# Runs after the toolkit block is stripped. If --init generated CLAUDE.md, ask
# before deleting it. --yes deletes it only when it is unchanged since --init;
# an edited file is always kept unless the user answers y interactively.
undo_init_claudemd() {
    local target_dir="$1"
    local record claudemd
    record=$(init_record_path "$target_dir")
    claudemd="$target_dir/CLAUDE.md"
    [ -f "$record" ] && [ -f "$claudemd" ] || return 0
    local recorded_hash
    recorded_hash=$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])).get("claude_md") or {}; print(d.get("sha256","") if d.get("created") else "")' "$record" 2>/dev/null || true)
    [ -n "$recorded_hash" ] || return 0
    local current_hash state
    current_hash=$(shasum -a 256 "$claudemd" | awk '{print $1}')
    if [ "$current_hash" = "$recorded_hash" ]; then
        state="unchanged since --init"
    else
        state="edited since --init"
    fi
    local answer=""
    if [ "$FORCE_YES" = "true" ]; then
        if [ "$current_hash" = "$recorded_hash" ]; then
            answer="y"
            echo -e "  Delete CLAUDE.md generated by --init ($state)? [y/N] ${GREEN}y${NC} (--yes)"
        else
            echo -e "  CLAUDE.md: ${YELLOW}kept${NC} — generated by --init but $state (--yes never deletes your edits)"
            return 0
        fi
    else
        printf "  Delete CLAUDE.md generated by --init (%s)? [y/N] " "$state"
        if [ -t 0 ]; then
            read -r answer < /dev/tty 2>/dev/null || read -r answer || true
        else
            read -r answer || true
            echo ""
        fi
    fi
    if [ "$answer" = "y" ] || [ "$answer" = "Y" ]; then
        rm -f "$claudemd"
        echo -e "  CLAUDE.md: ${GREEN}deleted${NC}"
    else
        echo -e "  CLAUDE.md: ${GREEN}kept${NC}"
    fi
}

# undo_init_dirs <target_dir> — rmdir the directories --init created, if empty
undo_init_dirs() {
    local target_dir="$1"
    local record
    record=$(init_record_path "$target_dir")
    [ -f "$record" ] || return 0
    local d
    for d in $(python3 -c 'import json,sys; print(" ".join(json.load(open(sys.argv[1])).get("dirs_created") or []))' "$record" 2>/dev/null || true); do
        [ "$d" = ".claude" ] && continue   # handled last, after our files are gone
        rmdir "$target_dir/$d" 2>/dev/null && echo -e "  ${DIM}Removed empty $d/ (created by --init)${NC}" || true
    done
}

scaffold_project() {
    local target_dir="$1"

    echo -e "${BOLD}Scaffolding new project...${NC}"

    # Note what exists before we touch anything, so --uninstall can remove
    # exactly what this scaffold added (and nothing the user authored).
    local had_claude_dir=false had_plans=false had_qa=false had_settings=false had_claudemd=false
    [ -d "$target_dir/.claude" ] && had_claude_dir=true
    [ -d "$target_dir/.claude/plans" ] && had_plans=true
    [ -d "$target_dir/.claude/qa-knowledge" ] && had_qa=true
    [ -f "$target_dir/.claude/settings.json" ] && had_settings=true
    [ -f "$target_dir/CLAUDE.md" ] && had_claudemd=true

    # Create directory structure
    mkdir -p "$target_dir/.claude/agents"
    mkdir -p "$target_dir/.claude/skills"
    mkdir -p "$target_dir/.claude/hooks"
    mkdir -p "$target_dir/.claude/plans"
    mkdir -p "$target_dir/.claude/qa-knowledge"

    # Copy settings template if doesn't exist
    if [ ! -f "$target_dir/.claude/settings.json" ]; then
        cp "$SCRIPT_DIR/templates/settings.json" "$target_dir/.claude/settings.json"
        echo -e "  ${GREEN}Created${NC} .claude/settings.json"
    else
        echo -e "  ${YELLOW}Exists${NC}  .claude/settings.json"
    fi

    # Copy CLAUDE.md template if doesn't exist
    if [ ! -f "$target_dir/CLAUDE.md" ]; then
        local project_name
        project_name=$(basename "$target_dir")
        sed "s/{{PROJECT_NAME}}/$project_name/g" "$SCRIPT_DIR/templates/CLAUDE.md.template" > "$target_dir/CLAUDE.md"
        # Inject toolkit managed block into freshly created CLAUDE.md
        if [ -f "$CLAUDEMD_MANAGED_TEMPLATE" ]; then
            local tmp block_content
            tmp=$(mktemp)
            block_content="$CLAUDEMD_MARKER_START"$'\n'
            block_content+=$(cat "$CLAUDEMD_MANAGED_TEMPLATE")
            block_content+=$'\n'"$CLAUDEMD_MARKER_END"
            local first_line=true
            while IFS= read -r line; do
                echo "$line" >> "$tmp"
                if $first_line; then
                    first_line=false
                    echo "" >> "$tmp"
                    echo "$block_content" >> "$tmp"
                fi
            done < "$target_dir/CLAUDE.md"
            mv "$tmp" "$target_dir/CLAUDE.md"
        fi
        echo -e "  ${GREEN}Created${NC} CLAUDE.md (edit the TODOs)"
    else
        echo -e "  ${YELLOW}Exists${NC}  CLAUDE.md"
    fi

    write_init_record "$target_dir" "$had_claude_dir" "$had_plans" "$had_qa" "$had_settings" "$had_claudemd"

    # Copy example agents for reference
    if [ -d "$SCRIPT_DIR/examples/agents" ]; then
        echo ""
        echo "Example project-specific agents available at:"
        echo "  $SCRIPT_DIR/examples/agents/"
        echo "  Copy any you need to: $target_dir/.claude/agents/"
    fi

    echo ""
}

# ============================================================================
# Brownfield Assessment (--assess)
# ============================================================================

handle_assess() {
    local target_dir="$1"

    echo -e "${BOLD}Claude Agents — Brownfield Assessment${NC}"
    echo -e "Project: ${CYAN}$target_dir${NC}"
    echo ""

    # Legend
    echo -e "${BOLD}Legend:${NC}"
    echo -e "  ✓ ${GREEN}SYMLINK${NC}      Already managed by toolkit. Auto-updated on sync."
    echo -e "  = ${CYAN}IDENTICAL${NC}    Same content as toolkit. Safe to convert to symlink."
    echo -e "  ⚠ ${YELLOW}STALE${NC}        Much smaller than toolkit version (<70% size)."
    echo -e "                  Could be: outdated copy OR completely different file sharing a name."
    echo -e "  ★ ${BOLD}CUSTOMIZED${NC}   Much larger than toolkit (>150% size). Your project-specific content."
    echo -e "  ~ ${DIM}MODIFIED${NC}     Similar size but different content. Your edits preserved."
    echo -e "  ◆ PROJECT-ONLY No toolkit equivalent. Unique to your project."
    echo ""

    local section_symlinks="" section_identical="" section_stale=""
    local section_customized="" section_modified="" section_missing=""
    local count_symlinks=0 count_identical=0 count_stale=0
    local count_customized=0 count_modified=0 count_missing=0
    local stale_data=()

    while IFS= read -r line; do
        [[ "$line" =~ ^#.*$ ]] && continue
        [[ -z "$line" ]] && continue

        local entry_type entry_path
        entry_type=$(echo "$line" | awk '{print $1}')
        entry_path=$(echo "$line" | awk '{print $2}')

        local source_abs="$SCRIPT_DIR/$entry_path"
        local target_abs=""
        local display_name
        display_name=$(basename "$entry_path")

        case "$entry_type" in
            agent)              target_abs="$target_dir/.claude/agents/$display_name" ;;
            skill|skill-dir)    target_abs="$target_dir/.claude/skills/$display_name" ;;
            hook)               target_abs="$target_dir/.claude/hooks/$display_name" ;;
            railway-skill-dir)  target_abs="$target_dir/.claude/skills/$display_name" ;;
            example-dir)        target_abs="$target_dir/.claude/examples/$display_name" ;;
            *)                  continue ;;
        esac

        if [ ! -e "$source_abs" ]; then
            continue
        fi

        local classification
        classification=$(classify_file "$source_abs" "$target_abs")

        local source_size target_size
        source_size=$(get_size "$source_abs")
        target_size=$(get_size "$target_abs")

        case "$classification" in
            SYMLINK)
                local link_target
                link_target=$(readlink "$target_abs" 2>/dev/null || true)
                section_symlinks="${section_symlinks}    ✓ $display_name → $link_target\n"
                count_symlinks=$((count_symlinks + 1))
                ;;
            IDENTICAL)
                section_identical="${section_identical}    = $display_name (${target_size}B = ${source_size}B)\n"
                count_identical=$((count_identical + 1))
                ;;
            STALE)
                local ratio=$((target_size * 100 / source_size))
                stale_data+=("$source_abs|$target_abs|$display_name|$source_size|$target_size|$ratio")
                section_stale="${section_stale}    ⚠ $display_name (${target_size}B vs ${source_size}B toolkit — ${ratio}%)\n"
                count_stale=$((count_stale + 1))
                ;;
            CUSTOMIZED)
                local ratio=$((target_size * 100 / source_size))
                section_customized="${section_customized}    ★ $display_name (${target_size}B vs ${source_size}B — ${ratio}%)\n"
                count_customized=$((count_customized + 1))
                ;;
            MODIFIED)
                local ratio=$((target_size * 100 / source_size))
                section_modified="${section_modified}    ~ $display_name (${target_size}B vs ${source_size}B — ${ratio}%)\n"
                count_modified=$((count_modified + 1))
                ;;
            MISSING)
                section_missing="${section_missing}    - $display_name\n"
                count_missing=$((count_missing + 1))
                ;;
        esac
    done < "$MANIFEST"

    # Display sections
    if [ $count_symlinks -gt 0 ]; then
        echo -e "  ${GREEN}SYMLINKS${NC} (managed by toolkit — auto-updated):"
        echo -e "$section_symlinks"
    fi

    if [ $count_identical -gt 0 ]; then
        echo -e "  ${CYAN}IDENTICAL${NC} (can safely convert to symlink):"
        echo -e "$section_identical"
    fi

    if [ ${#stale_data[@]} -gt 0 ]; then
        echo -e "  ${YELLOW}STALE${NC} (recommend upgrade — review diffs below):"
        for _stale_entry in "${stale_data[@]}"; do
            IFS='|' read -r _src _tgt _dname _ssize _tsize _ratio <<< "$_stale_entry"
            echo -e "    ⚠ $_dname (${_tsize}B vs ${_ssize}B toolkit — ${_ratio}%)"
            # Show preview of first line from each version
            local _your_preview="" _toolkit_preview=""
            if [ -f "$_tgt" ]; then
                _your_preview=$(head -5 "$_tgt" 2>/dev/null | grep -v '^$' | grep -v '^---$' | head -1 | cut -c1-80)
            elif [ -d "$_tgt" ]; then
                _your_preview="[directory: $(ls "$_tgt" 2>/dev/null | wc -l | tr -d ' ') files]"
            fi
            if [ -f "$_src" ]; then
                _toolkit_preview=$(head -5 "$_src" 2>/dev/null | grep -v '^$' | grep -v '^---$' | head -1 | cut -c1-80)
            elif [ -d "$_src" ]; then
                _toolkit_preview="[directory: $(ls "$_src" 2>/dev/null | wc -l | tr -d ' ') files]"
            fi
            echo -e "      ${DIM}--- your version ---${NC}"
            echo -e "      $_your_preview"
            echo -e "      ${DIM}--- toolkit version ---${NC}"
            echo -e "      $_toolkit_preview"
            echo -e "      ${DIM}→ --upgrade will ASK before converting this file.${NC}"
            echo ""
        done
    fi

    if [ $count_customized -gt 0 ]; then
        echo -e "  ${BOLD}CUSTOMIZED${NC} (project-specific — will not touch):"
        echo -e "$section_customized"
    fi

    if [ $count_modified -gt 0 ]; then
        echo -e "  ${DIM}MODIFIED${NC} (similar size but different — will not touch):"
        echo -e "$section_modified"
    fi

    if [ $count_missing -gt 0 ]; then
        echo -e "  ${RED}MISSING${NC} (not installed):"
        echo -e "$section_missing"
    fi

    # Scan for project-only items (exist in .claude/ but NOT in manifest)
    local section_project_only=""
    local count_project_only=0
    if [ -d "$target_dir/.claude/agents" ]; then
        for f in "$target_dir/.claude/agents"/*.md; do
            [ ! -f "$f" ] && continue
            [ -L "$f" ] && continue
            local bname
            bname=$(basename "$f")
            if ! grep -q "agents/$bname" "$MANIFEST" 2>/dev/null; then
                section_project_only="${section_project_only}    ◆ agents/$bname\n"
                count_project_only=$((count_project_only + 1))
            fi
        done
    fi
    if [ -d "$target_dir/.claude/skills" ]; then
        for d in "$target_dir/.claude/skills"/*/; do
            [ ! -d "$d" ] && continue
            [ -L "${d%/}" ] && continue
            local bname
            bname=$(basename "$d")
            if ! grep -q "skills/$bname" "$MANIFEST" 2>/dev/null; then
                section_project_only="${section_project_only}    ◆ skills/$bname\n"
                count_project_only=$((count_project_only + 1))
            fi
        done
    fi
    if [ -d "$target_dir/.claude/hooks" ]; then
        for f in "$target_dir/.claude/hooks"/*.sh; do
            [ ! -f "$f" ] && continue
            [ -L "$f" ] && continue
            local bname
            bname=$(basename "$f")
            if ! grep -q "hooks/$bname" "$MANIFEST" 2>/dev/null; then
                section_project_only="${section_project_only}    ◆ hooks/$bname\n"
                count_project_only=$((count_project_only + 1))
            fi
        done
    fi

    if [ $count_project_only -gt 0 ]; then
        echo -e "  ${DIM}PROJECT-ONLY${NC} (no toolkit equivalent):"
        echo -e "$section_project_only"
    fi

    # Summary box
    local _skip_count=$((count_customized + count_modified + count_project_only))
    echo ""
    echo "─── What --upgrade would do ────────────────────────────────"
    printf "  Auto-convert:   %3d  (identical files → symlink, backed up)\n" "$count_identical"
    printf "  Ask you first:  %3d  (stale files — you decide per file)\n" "$count_stale"
    printf "  Create new:     %3d  (missing toolkit items)\n" "$count_missing"
    printf "  Skip:           %3d  (modified + customized + project-only)\n" "$_skip_count"
    echo ""
    echo -e "  Backups saved to: ${CYAN}.claude/$BACKUP_DIR_NAME/${NC}"
    echo "  Each converted file gets a .pre-upgrade copy."
    echo "────────────────────────────────────────────────────────────"

    # Config status
    if config_exists "$target_dir"; then
        load_config "$target_dir"
        echo -e "  CONFIG: ${GREEN}found${NC} (categories: $CONF_INSTALLED_CATEGORIES)"
    else
        echo -e "  CONFIG: ${YELLOW}⚠ No .claude-agents.conf found${NC}"
        local derived
        derived=$(generate_config_from_existing "$target_dir" "true")
        if [ -n "$derived" ]; then
            echo "    → Will generate from existing files"
            echo "    → Derived categories: $derived"
        fi
    fi

    echo ""
    echo -e "${DIM}Run install.sh --upgrade to apply changes.${NC}"
    echo -e "${DIM}  Add --yes to auto-approve all stale conversions (CI/non-interactive mode).${NC}"
    echo -e "${DIM}  Add --skip file1,file2 to exclude specific items.${NC}"
}

# ============================================================================
# Brownfield Upgrade (--upgrade)
# ============================================================================

handle_upgrade() {
    local target_dir="$1"

    echo -e "${BOLD}Claude Agents — Brownfield Upgrade${NC}"
    echo -e "Target: ${CYAN}$target_dir${NC}"
    echo ""

    # Step 1: Assess current state
    echo -e "${BOLD}Step 1/4:${NC} Assessing current state..."

    # Step 2: Generate config if missing
    echo -e "${BOLD}Step 2/4:${NC} Generating config..."
    if ! config_exists "$target_dir"; then
        local derived_categories
        derived_categories=$(generate_config_from_existing "$target_dir")
        echo -e "  Derived categories: ${GREEN}$derived_categories${NC}"
    else
        load_config "$target_dir"
        echo -e "  Using existing config: ${GREEN}$CONF_INSTALLED_CATEGORIES${NC}"
    fi
    echo ""

    # Load config (either existing or newly generated)
    load_config "$target_dir"

    local filter_items
    filter_items=$(items_for_categories "$CONF_INSTALLED_CATEGORIES")

    # Ensure directories
    mkdir -p "$target_dir/.claude/agents"
    mkdir -p "$target_dir/.claude/skills"
    mkdir -p "$target_dir/.claude/hooks"

    # Snapshot backup
    snapshot_pre_install "$target_dir"

    # Step 3: Converting files
    echo -e "${BOLD}Step 3/4:${NC} Converting files..."
    echo ""

    # Reset deferred stale array
    STALE_DEFERRED=()

    # Process manifest with smart_sync (identical auto-converts, stale deferred)
    process_manifest "$target_dir" "smart" "false" "$filter_items"

    # Report auto-converted identical files
    if [ $CONVERTED -gt 0 ]; then
        echo -e "  ${CYAN}IDENTICAL files${NC} (auto-converted — content is the same):"
        echo -e "    ✓ Converted $CONVERTED identical files to symlinks"
        echo ""
    fi

    # Handle stale items interactively (or auto with --yes)
    if [ ${#STALE_DEFERRED[@]} -gt 0 ]; then
        echo -e "  ${YELLOW}STALE files${NC} (asking per file):"
        echo ""
        for entry in "${STALE_DEFERRED[@]}"; do
            IFS='|' read -r src tgt name <<< "$entry"
            # Check --skip list
            if [ -n "$SKIP_ITEMS" ] && echo ",$SKIP_ITEMS," | grep -q ",$name,"; then
                echo -e "    ${DIM}Skipped${NC} $name (--skip)"
                SKIPPED=$((SKIPPED + 1))
                continue
            fi
            prompt_stale_conversion "$src" "$tgt" "$name"
        done
        echo ""
    fi

    # Report created items
    if [ $CREATED -gt 0 ]; then
        echo -e "  Creating missing toolkit items..."
        echo -e "    ✓ Created $CREATED new symlinks"
        echo ""
    fi

    # Merge settings.json hooks
    local hooks_to_add
    hooks_to_add=$(hooks_for_categories "$CONF_INSTALLED_CATEGORIES")
    if [ -n "$hooks_to_add" ]; then
        merge_settings_hooks "$target_dir/.claude/settings.json" "add" "$hooks_to_add"
    fi

    # Update .gitignore
    update_gitignore_block "$target_dir" "$filter_items"

    # Update CLAUDE.md managed block (ask — offer to inject if not present)
    update_claudemd_block "$target_dir" "ask"

    # Make hooks executable
    for hook in "$target_dir/.claude/hooks/"*.sh; do
        if [ -f "$hook" ] || [ -L "$hook" ]; then
            chmod +x "$hook" 2>/dev/null || true
        fi
    done

    # Post-install record
    post_install_record "$target_dir"

    # Knowledge graph: create scaffold, gitignore, optional auto-ingest + smoke test
    local _kg_skill_dir="$target_dir/.claude/skills/knowledge-graph"
    if [ -d "$_kg_skill_dir" ] || [ -L "$_kg_skill_dir" ]; then
        post_install_knowledge_graph "$target_dir" "$_kg_skill_dir"
    fi

    # Extension Points v2 — render install-time extensions over the fresh symlinks
    render_extensions "$target_dir"

    # Step 4: Summary
    echo ""
    echo -e "${BOLD}Step 4/4: Done!${NC}"
    echo -e "  Converted: ${GREEN}$CONVERTED${NC} (identical → symlink)"
    echo -e "  Upgraded:  ${GREEN}$UPGRADED${NC} (stale → symlink, user approved)"
    echo -e "  Kept:      ${CYAN}$KEPT${NC} (stale → user chose to keep)"
    echo -e "  Created:   ${GREEN}$CREATED${NC} (new)"
    echo -e "  Skipped:   ${YELLOW}$SKIPPED${NC} (modified/customized)"
    echo -e "  Updated:   ${GREEN}$UPDATED${NC}"
    if [ "$ERRORS" -gt 0 ]; then
        echo -e "  Errors:    ${RED}$ERRORS${NC}"
    fi
    echo ""
    echo -e "  Backups at: ${CYAN}.claude/$BACKUP_DIR_NAME/${NC}"
}

# ============================================================================
# Generate Config (--generate-config)
# ============================================================================

handle_generate_config() {
    local target_dir="$1"

    if config_exists "$target_dir"; then
        echo -e "${YELLOW}Config already exists at$(config_path "$target_dir")${NC}"
        echo "Use --setup to change selections."
        return 0
    fi

    local derived
    derived=$(generate_config_from_existing "$target_dir")
    echo -e "${GREEN}Generated config${NC} with categories: $derived"
}

# ============================================================================
# Apply Model Policy (--apply-model-policy)
# ============================================================================

# policy_get <agent-name> <field>
# Reads model-policy.yml and returns the value for agents.<agent>.<field>.
# Returns empty string if agent or field not found.
# Pure bash + awk — no yq dependency.
policy_get() {
    local agent_name="$1"
    local field="$2"
    local policy_file="$SCRIPT_DIR/model-policy.yml"

    [ -f "$policy_file" ] || return 0

    # State-machine parser: find "  <agent_name>:" under "agents:" block,
    # then find "    <field>: <value>" within that agent's indented block.
    awk -v agent="$agent_name" -v fld="$field" '
        /^agents:/ { in_agents=1; next }
        in_agents && /^[a-zA-Z]/ { in_agents=0 }
        in_agents && /^  [a-zA-Z]/ {
            # A top-level key under agents: — is it our agent?
            key=$0; gsub(/^  /, "", key); gsub(/:.*/, "", key)
            in_agent = (key == agent)
            next
        }
        in_agent && /^    / {
            # Indented field under the agent
            sub(/^    /, "")
            split($0, kv, ": ")
            if (kv[1] == fld) {
                val = kv[2]
                # Strip inline comments and trailing whitespace
                sub(/#.*$/, "", val)
                gsub(/^[[:space:]]+|[[:space:]]+$/, "", val)
                print val
                exit
            }
        }
        in_agent && /^  [a-zA-Z]/ { in_agent=0 }
    ' "$policy_file"
}

# extract_frontmatter_field <file> <field>
# Reads the YAML frontmatter (between --- delimiters) of an agent .md file
# and returns the value of the given field.
extract_frontmatter_field() {
    local file="$1"
    local field="$2"

    [ -f "$file" ] || return 0

    # Extract lines between the first --- and the second --- (frontmatter only)
    awk -v fld="$field" '
        /^---/ { if (seen_open) { exit } else { seen_open=1; next } }
        seen_open {
            split($0, kv, ": ")
            if (kv[1] == fld) {
                val = kv[2]
                sub(/#.*$/, "", val)
                gsub(/^[[:space:]]+|[[:space:]]+$/, "", val)
                print val
                exit
            }
        }
    ' "$file"
}

# rewrite_frontmatter <file> <field> <value>
# Rewrites or inserts a field in the YAML frontmatter of an agent .md file.
# If the file is a symlink, resolves to the real target first so that symlinks
# are preserved (mv would replace a symlink with a regular file — we avoid that
# by using cat > real_file to write contents in-place).
# Operations are scoped ONLY to the first ---...--- frontmatter block.
# If the field exists in frontmatter: replaces its value.
# If the field does not exist and field=="effort": inserts before the closing ---.
# Idempotent: running twice produces identical output.
rewrite_frontmatter() {
    local file="$1"
    local field="$2"
    local value="$3"

    # Resolve symlink to real path so we edit the actual file, not a copy
    local real_file="$file"
    if [ -L "$file" ]; then
        real_file="$(readlink "$file")"
        # readlink on macOS gives relative paths for relative symlinks — resolve
        if [[ "$real_file" != /* ]]; then
            real_file="$(dirname "$file")/$real_file"
        fi
    fi

    local tmp
    tmp="$(mktemp)"

    # awk rewrites only the first ---...--- frontmatter block:
    #   - If field exists in frontmatter: replace its line with "field: value"
    #   - If field absent and field=="effort": insert before closing ---
    #   - Body content (after second ---) is never touched
    awk -v field="$field" -v value="$value" '
        BEGIN { in_fm=0; fm_end=0; wrote=0 }
        /^---$/ {
            if (in_fm == 0) {
                in_fm=1
                print
                next
            } else if (fm_end == 0) {
                # Closing delimiter: insert effort if not yet written
                if (wrote == 0 && field == "effort") {
                    print field ": " value
                    wrote=1
                }
                fm_end=1
                print
                next
            }
        }
        in_fm == 1 && fm_end == 0 {
            if ($0 ~ ("^" field ": ")) {
                print field ": " value
                wrote=1
                next
            }
        }
        { print }
    ' "$real_file" > "$tmp"

    # Preserve symlink identity — write contents in-place via cat, never mv
    cat "$tmp" > "$real_file"
    rm -f "$tmp"
}

# ─────────────────────────────────────────────────────────────────────────
# Extension Points (v1) — see docs/extension-points.md
# ─────────────────────────────────────────────────────────────────────────
#
# handle_list_extensions <target>
#   target: "agents/<name>" or "skills/<name>" — resolves against $SCRIPT_DIR
# Reads the file's YAML frontmatter and prints declared extension_points.
handle_list_extensions() {
    local target="$1"
    if [ -z "$target" ]; then
        echo "Error: --list-extensions requires a target (e.g., agents/ops or skills/restart)" >&2
        return 1
    fi

    local file
    if [[ "$target" == agents/* ]]; then
        file="$SCRIPT_DIR/${target}.md"
    elif [[ "$target" == skills/* ]]; then
        file="$SCRIPT_DIR/${target}/SKILL.md"
    else
        echo "Error: target must start with 'agents/' or 'skills/' (got: $target)" >&2
        return 1
    fi

    if [ ! -f "$file" ]; then
        echo "Error: $file not found" >&2
        return 1
    fi

    python3 - "$file" "$target" <<'PYEOF'
import sys, re, yaml

path, target = sys.argv[1], sys.argv[2]
with open(path) as f:
    content = f.read()

m = re.match(r'^---\n(.*?)\n---\n', content, re.DOTALL)
if not m:
    print(f"(no frontmatter in {target})")
    sys.exit(0)

try:
    fm = yaml.safe_load(m.group(1)) or {}
except yaml.YAMLError as e:
    print(f"Error: invalid YAML frontmatter in {target}: {e}", file=sys.stderr)
    sys.exit(1)

eps = fm.get("extension_points")
if not eps:
    print(f"{target}: no extension points declared")
    sys.exit(0)

print(f"Extension points for {target}:")
print()
for ep in eps:
    if not isinstance(ep, dict) or "id" not in ep:
        print(f"  ⚠ malformed entry (missing 'id'): {ep}")
        continue
    print(f"  • {ep['id']}")
    if "type" in ep:                print(f"      type:               {ep['type']}")
    if "target" in ep:              print(f"      target:             {ep['target']}")
    if "target_section_id" in ep:   print(f"      target_section_id:  {ep['target_section_id']}")
    if "default" in ep:             print(f"      default:            {ep['default']!r}")
    if "description" in ep:         print(f"      description:        {ep['description']}")
    print()
PYEOF
}

# handle_validate_extensions [target_dir]
# Scans project's .claude/agents/*.extensions.yml and .claude/skills/*/extensions.yml.
# For each, checks that every key in extensions: matches an extension_points: id declared upstream.
# Reports orphan keys (would silently do nothing at runtime).
handle_validate_extensions() {
    local target_dir="${1:-$(pwd)}"
    local agents_dir="$target_dir/.claude/agents"
    local skills_dir="$target_dir/.claude/skills"

    if [ ! -d "$agents_dir" ] && [ ! -d "$skills_dir" ]; then
        echo "No .claude/agents or .claude/skills found in $target_dir" >&2
        return 1
    fi

    python3 - "$SCRIPT_DIR" "$agents_dir" "$skills_dir" <<'PYEOF'
import sys, os, re, glob, yaml

script_dir, agents_dir, skills_dir = sys.argv[1], sys.argv[2], sys.argv[3]

def declared_ids(upstream_file):
    """Return set of extension_points: ids declared in the file's frontmatter. None if file missing."""
    if not os.path.isfile(upstream_file):
        return None
    with open(upstream_file) as f:
        content = f.read()
    m = re.match(r'^---\n(.*?)\n---\n', content, re.DOTALL)
    if not m:
        return set()
    try:
        fm = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError:
        return set()
    eps = fm.get("extension_points") or []
    return {ep["id"] for ep in eps if isinstance(ep, dict) and "id" in ep}

def project_keys(ext_file):
    """Return set of keys under extensions: in the project's extensions.yml."""
    try:
        with open(ext_file) as f:
            data = yaml.safe_load(f) or {}
        return set((data.get("extensions") or {}).keys())
    except yaml.YAMLError as e:
        print(f"      ⚠ invalid YAML in {ext_file}: {e}", file=sys.stderr)
        return set()

total_files = 0
total_orphans = 0
total_ok = 0

# Agents: <name>.extensions.yml → ~/.claude-agents/agents/<name>.md
if os.path.isdir(agents_dir):
    for ext_file in sorted(glob.glob(os.path.join(agents_dir, "*.extensions.yml"))):
        total_files += 1
        name = os.path.basename(ext_file).replace(".extensions.yml", "")
        upstream = os.path.join(script_dir, "agents", f"{name}.md")
        declared = declared_ids(upstream)
        if declared is None:
            print(f"  ✗ agents/{name}: upstream not found at {upstream}")
            continue
        keys = project_keys(ext_file)
        orphans = keys - declared
        if orphans:
            print(f"  ✗ agents/{name}: {len(orphans)} orphan key(s): {', '.join(sorted(orphans))}")
            print(f"      declared upstream: {sorted(declared) or '(none)'}")
            total_orphans += len(orphans)
        else:
            print(f"  ✓ agents/{name}: {len(keys)} key(s), all declared")
            total_ok += 1

# Skills: <skill>/extensions.yml → ~/.claude-agents/skills/<skill>/SKILL.md
if os.path.isdir(skills_dir):
    for ext_file in sorted(glob.glob(os.path.join(skills_dir, "*/extensions.yml"))):
        total_files += 1
        skill = os.path.basename(os.path.dirname(ext_file))
        upstream = os.path.join(script_dir, "skills", skill, "SKILL.md")
        declared = declared_ids(upstream)
        if declared is None:
            print(f"  ✗ skills/{skill}: upstream not found at {upstream}")
            continue
        keys = project_keys(ext_file)
        orphans = keys - declared
        if orphans:
            print(f"  ✗ skills/{skill}: {len(orphans)} orphan key(s): {', '.join(sorted(orphans))}")
            print(f"      declared upstream: {sorted(declared) or '(none)'}")
            total_orphans += len(orphans)
        else:
            print(f"  ✓ skills/{skill}: {len(keys)} key(s), all declared")
            total_ok += 1

print()
if total_files == 0:
    print("No extensions.yml files found.")
    sys.exit(0)
print(f"Summary: {total_ok}/{total_files} OK, {total_orphans} orphan key(s) total.")
sys.exit(1 if total_orphans > 0 else 0)
PYEOF
}

# render_extensions [target_dir]
# Extension Points v2 — install-time render engine. Runs as a post-sync pass.
# For each project extensions.yml that declares an active install-time extension
# (frontmatter_override / skip_section), renders the upstream source into
# .claude/.rendered/<type>/<name>.md and re-points the managed symlink to it.
# Runtime markers ({{ext:...}}) are preserved untouched for the runtime reader.
# Idempotent; runtime-only extensions (prompt_prefix/list_append/command_override)
# trigger no render so the direct-to-upstream symlink keeps flowing updates.
render_extensions() {
    local target_dir="${1:-$(pwd)}"
    local agents_dir="$target_dir/.claude/agents"
    local skills_dir="$target_dir/.claude/skills"
    local rendered_root="$target_dir/.claude/.rendered"

    [ -d "$agents_dir" ] || [ -d "$skills_dir" ] || return 0

    local ext_file name managed out_path

    _render_one() {
        # $1=ext_file  $2=name  $3=managed_path  $4=rendered_out_path
        local ext_file="$1" name="$2" managed="$3" out_path="$4"

        # Only render when the managed file is OUR symlink. A regular file is a
        # project override (fork) — extensions don't apply; leave it alone.
        if [ ! -L "$managed" ]; then
            return 0
        fi
        local upstream
        upstream="$(readlink "$managed")"
        # In the normal sync flow safe_symlink resets the managed link to upstream
        # before this runs, so readlink gives true upstream. If render is called
        # again without that reset, the link points into .rendered — recover the
        # true upstream from the sidecar we record below, so we never render from
        # an already-rendered (stale) copy.
        case "$upstream" in
            *"/.rendered/"*) upstream="$(readlink "${out_path}.src" 2>/dev/null || true)" ;;
        esac
        [ -n "$upstream" ] || return 0
        if [[ "$upstream" != /* ]]; then
            upstream="$(cd "$(dirname "$managed")" && pwd)/$upstream"
        fi
        [ -f "$upstream" ] || return 0

        mkdir -p "$(dirname "$out_path")"
        local rc=0
        python3 - "$upstream" "$ext_file" "$out_path" <<'PYEOF' || rc=$?
import sys, re, yaml

upstream, ext_file, out_path = sys.argv[1], sys.argv[2], sys.argv[3]
WHITELIST = {"model", "tools", "description", "priority", "effort"}

with open(upstream) as f:
    content = f.read()

m = re.match(r'^---\n(.*?)\n---\n', content, re.DOTALL)
if not m:
    print("NO_RENDER")          # nothing declared upstream
    sys.exit(0)
try:
    fm = yaml.safe_load(m.group(1)) or {}
except yaml.YAMLError:
    print("NO_RENDER")
    sys.exit(0)

declared = {}
for ep in (fm.get("extension_points") or []):
    if isinstance(ep, dict) and "id" in ep:
        declared[ep["id"]] = ep

try:
    with open(ext_file) as f:
        proj = yaml.safe_load(f) or {}
except yaml.YAMLError as e:
    print(f"WARN invalid YAML in {ext_file}: {e}", file=sys.stderr)
    print("NO_RENDER")
    sys.exit(0)
filled = proj.get("extensions") or {}

# Collect ACTIVE install-time extensions (declared + filled + right type).
fm_overrides = {}   # field -> value
skip_ids = []       # target_section_id list
for key, val in filled.items():
    ep = declared.get(key)
    if not ep:
        continue                       # orphan — already flagged by --validate-extensions
    etype = ep.get("type")
    if etype == "frontmatter_override":
        field = ep.get("target")
        if field == "name" or field not in WHITELIST:
            print(f"WARN refusing off-whitelist frontmatter_override '{key}' "
                  f"(target={field!r}); name is immutable", file=sys.stderr)
            continue
        fm_overrides[field] = val
    elif etype == "skip_section":
        if val is True:
            sid = ep.get("target_section_id")
            if sid:
                skip_ids.append(sid)

if not fm_overrides and not skip_ids:
    print("NO_RENDER")                 # runtime-only (or nothing) — keep upstream symlink
    sys.exit(0)

# --- Apply frontmatter_override (first ---...--- block only) ---
fm_text = m.group(1)
lines = fm_text.split("\n")
for field, value in fm_overrides.items():
    pat = re.compile(r'^' + re.escape(field) + r':\s')
    replaced = False
    for i, ln in enumerate(lines):
        if pat.match(ln):
            lines[i] = f"{field}: {value}"
            replaced = True
            break
    if not replaced:
        lines.append(f"{field}: {value}")
new_fm = "\n".join(lines)
body = content[m.end():]
rendered = f"---\n{new_fm}\n---\n{body}"

# --- Strip skip_section blocks (inclusive of the marker comments) ---
for sid in skip_ids:
    start = re.escape(f"<!-- @section-start:{sid} -->")
    end = re.escape(f"<!-- @section-end:{sid} -->")
    block = re.compile(start + r'.*?' + end + r'\n?', re.DOTALL)
    new_rendered, n = block.subn("", rendered)
    if n == 0:
        print(f"WARN skip_section '{sid}' — no matching @section markers in upstream "
              f"(renamed/removed?); skipping", file=sys.stderr)
    rendered = new_rendered

with open(out_path, "w") as f:
    f.write(rendered)
print("RENDERED")
PYEOF
        if [ "$rc" -ne 0 ]; then
            echo -e "  ${RED}render error${NC} for $name (python rc=$rc)" >&2
            return 0
        fi
        # python writes out_path only when it emits RENDERED. If it's present and
        # non-empty, re-point the managed symlink at the rendered copy.
        if [ -s "$out_path" ]; then
            local out_abs
            out_abs="$(cd "$(dirname "$out_path")" && pwd)/$(basename "$out_path")"
            ln -sf "$upstream" "${out_path}.src"   # record true upstream for re-render
            rm -f "$managed"
            ln -sfn "$out_abs" "$managed"
            echo -e "  ${GREEN}rendered${NC} $name → .claude/.rendered/$(basename "$(dirname "$out_path")")/$(basename "$out_path")"
            RENDERED_COUNT=$((RENDERED_COUNT + 1))
        fi
    }

    # Agents: <name>.extensions.yml
    if [ -d "$agents_dir" ]; then
        for ext_file in "$agents_dir"/*.extensions.yml; do
            [ -f "$ext_file" ] || continue
            name="$(basename "$ext_file" .extensions.yml)"
            managed="$agents_dir/$name.md"
            out_path="$rendered_root/agents/$name.md"
            _render_one "$ext_file" "$name" "$managed" "$out_path"
        done
    fi

    # Skills: <skill>/extensions.yml
    if [ -d "$skills_dir" ]; then
        for ext_file in "$skills_dir"/*/extensions.yml; do
            [ -f "$ext_file" ] || continue
            name="$(basename "$(dirname "$ext_file")")"
            managed="$skills_dir/$name/SKILL.md"
            out_path="$rendered_root/skills/$name/SKILL.md"
            _render_one "$ext_file" "$name" "$managed" "$out_path"
        done
    fi

    # If we rendered anything, ensure .rendered/ is gitignored (build artifact).
    if [ -d "$rendered_root" ] && [ -f "$target_dir/.gitignore" ]; then
        if ! grep -qE '^\.claude/\.rendered/?$' "$target_dir/.gitignore" 2>/dev/null; then
            printf '\n# Extension Points v2 — rendered build artifacts\n.claude/.rendered/\n' >> "$target_dir/.gitignore"
        fi
    fi

    unset -f _render_one 2>/dev/null || true
    return 0
}

# handle_diff_override <name> [target_dir]
# Extension Points v2 — read-only migration aid. Diffs a project override file
# (a regular file at .claude/agents/<name>.md or .claude/skills/<name>/SKILL.md)
# against current upstream, so the team can categorize each hunk during migration.
# Exit 0 if identical (override is redundant), 1 if it differs.
handle_diff_override() {
    local name="$1"
    local target_dir="${2:-$(pwd)}"
    if [ -z "$name" ]; then
        echo "Error: --diff-override requires an agent or skill name (e.g., qa)" >&2
        return 2
    fi

    # Resolve <name> to a project override file and its upstream counterpart.
    local override="" upstream="" kind=""
    if [ -e "$target_dir/.claude/agents/$name.md" ]; then
        override="$target_dir/.claude/agents/$name.md"
        upstream="$SCRIPT_DIR/agents/$name.md"
        kind="agents/$name"
    elif [ -e "$target_dir/.claude/skills/$name/SKILL.md" ]; then
        override="$target_dir/.claude/skills/$name/SKILL.md"
        upstream="$SCRIPT_DIR/skills/$name/SKILL.md"
        kind="skills/$name"
    else
        echo "Error: no project file for '$name' at .claude/agents/$name.md or .claude/skills/$name/SKILL.md" >&2
        return 2
    fi

    if [ -L "$override" ]; then
        echo "  $kind is a managed symlink (not an override) — nothing to diff."
        echo "  It already tracks upstream. Extensions, if any, render on sync."
        return 0
    fi
    if [ ! -f "$upstream" ]; then
        echo "Error: upstream not found at $upstream (renamed or removed?)" >&2
        return 2
    fi

    # Surface a declared fork's pinned base, if any.
    local forked_from
    forked_from="$(awk '/^---$/{c++; next} c==1 && /^forked-from:/{sub(/^forked-from:[ ]*/,""); print; exit}' "$override")"
    if [ -n "$forked_from" ]; then
        echo -e "${DIM}forked-from: $forked_from${NC}"
    fi

    echo -e "${BOLD}diff${NC} $kind  ${DIM}(< project override   > upstream)${NC}"
    echo ""
    if diff -u --label "project: $kind" --label "upstream: $kind" "$override" "$upstream" 2>/dev/null; then
        echo "  identical — override is redundant. Convert to symlink with: install.sh --convert ."
        return 0
    fi
    return 1
}

# handle_audit_forks [target_dir]
# Extension Points v2 — read-only fork drift report. Walks regular-file overrides
# under .claude/agents and .claude/skills that declare forked-from: frontmatter,
# and reports how far each has drifted from its pinned upstream base and how far
# upstream has moved since. Always exit 0 (it's a report); non-zero only on bad path.
handle_audit_forks() {
    local target_dir="${1:-$(pwd)}"
    local agents_dir="$target_dir/.claude/agents"
    local skills_dir="$target_dir/.claude/skills"

    if [ ! -d "$agents_dir" ] && [ ! -d "$skills_dir" ]; then
        echo "No .claude/agents or .claude/skills found in $target_dir" >&2
        return 1
    fi

    python3 - "$SCRIPT_DIR" "$agents_dir" "$skills_dir" <<'PYEOF'
import sys, os, re, glob, subprocess

script_dir, agents_dir, skills_dir = sys.argv[1], sys.argv[2], sys.argv[3]

def frontmatter(path):
    with open(path) as f:
        content = f.read()
    m = re.match(r'^---\n(.*?)\n---\n', content, re.DOTALL)
    return m.group(1) if m else ""

def field(fm, key):
    m = re.search(r'^' + re.escape(key) + r':\s*(.+)$', fm, re.MULTILINE)
    return m.group(1).strip().strip('"\'') if m else None

def is_git_repo(d):
    return subprocess.run(["git", "-C", d, "rev-parse", "--git-dir"],
                          capture_output=True).returncode == 0

def git_show(sha, relpath):
    r = subprocess.run(["git", "-C", script_dir, "show", f"{sha}:{relpath}"],
                       capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else None

def diff_lines(a_text, b_path):
    """Count changed lines between in-memory a_text and file b_path."""
    try:
        with open(b_path) as f:
            b_text = f.read()
    except OSError:
        return None
    import difflib
    d = difflib.unified_diff(a_text.splitlines(), b_text.splitlines(), n=0)
    return sum(1 for ln in d if ln and ln[0] in "+-" and not ln.startswith(("+++", "---")))

repo_is_git = is_git_repo(script_dir)
rows = []

def scan(files, kind):
    for path in sorted(files):
        if os.path.islink(path):
            continue                       # managed symlink, not a fork
        fm = frontmatter(path)
        ff = field(fm, "forked-from")
        if not ff:
            continue
        forked_on = field(fm, "forked-on") or "?"
        # Parse "<...>/agents/qa.md@<sha>" → relpath + sha
        sha = None
        ref = ff
        if "@" in ff:
            ref, sha = ff.rsplit("@", 1)
        name = os.path.basename(ref).replace(".md", "")
        relpath = f"agents/{name}.md" if kind == "agent" else f"skills/{name}/SKILL.md"
        upstream_path = os.path.join(script_dir, relpath)

        drift = None        # override vs pinned base
        moved = None        # pinned base vs current upstream
        note = ""
        if sha and repo_is_git:
            base = git_show(sha, relpath)
            if base is None:
                note = f"pinned sha {sha[:8]} not in repo"
            else:
                drift = diff_lines(base, path)
                head = None
                try:
                    with open(upstream_path) as f:
                        head = f.read()
                except OSError:
                    head = None
                if head is not None:
                    import difflib
                    d = difflib.unified_diff(base.splitlines(), head.splitlines(), n=0)
                    moved = sum(1 for ln in d if ln and ln[0] in "+-"
                                and not ln.startswith(("+++", "---")))
        else:
            # No sha or not a git repo: compare against current upstream only.
            if os.path.isfile(upstream_path):
                with open(upstream_path) as f:
                    drift = diff_lines(f.read(), path)
                note = "vs current upstream (no pinned sha)" if not sha else "not a git repo"
            else:
                note = "upstream missing"

        if drift is None:
            rec = "review"
        elif drift == 0:
            rec = "redundant — convert to symlink"
        elif moved is not None and moved == 0:
            rec = "re-merge candidate (upstream unchanged)"
        elif moved is not None and moved > 0:
            rec = "diverged — keep fork or rebase"
        else:
            rec = "diverged — keep fork"
        rows.append((f"{kind}/{name}", forked_on, drift, moved, rec, note))

scan(glob.glob(os.path.join(agents_dir, "*.md")), "agent")
scan(glob.glob(os.path.join(skills_dir, "*", "SKILL.md")), "skill")

if not rows:
    print("No declared forks found (no `forked-from:` frontmatter in any override).")
    sys.exit(0)

print(f"Fork audit — {len(rows)} declared fork(s):")
print()
print(f"  {'name':<22} {'forked-on':<12} {'drift':>6} {'upstream±':>10}  recommendation")
print(f"  {'-'*22} {'-'*12} {'-'*6} {'-'*10}  {'-'*30}")
for name, fon, drift, moved, rec, note in rows:
    ds = "?" if drift is None else str(drift)
    ms = "?" if moved is None else f"+{moved}"
    line = f"  {name:<22} {fon:<12} {ds:>6} {ms:>10}  {rec}"
    print(line)
    if note:
        print(f"  {'':<22} {'':<12} {'':>6} {'':>10}  ({note})")
print()
print("  drift = lines the project changed since fork; upstream± = lines upstream moved since.")
sys.exit(0)
PYEOF
}

# policy_list <block> <key> — the inline list `  <key>: [a, b, c]` under top-level `<block>:`.
policy_list() {
    local block="$1" key="$2"
    local policy_file="$SCRIPT_DIR/model-policy.yml"
    [ -f "$policy_file" ] || return 0
    awk -v block="$block" -v key="$key" '
        $0 ~ ("^" block ":") { inb=1; next }
        inb && /^[a-zA-Z]/ { inb=0 }
        inb && $0 ~ ("^  " key ":") {
            sub(/^[^\[]*\[/, ""); sub(/\].*$/, ""); gsub(/[[:space:]]/, ""); gsub(/,/, "\n"); print; exit
        }
    ' "$policy_file"
}

EFFORT_VARIANT_MARKER="generated_by: model-policy"

# generate_effort_variants <agents_dir> <dry_run>
# Writes <agent>-effort-<level>.md for every (agent, level) in model-policy.yml
# `effort_variants`: a copy of the INSTALLED agent (symlink target or user override) with
# `name:` / `effort:` rewritten, the marker added and the description flagged internal.
# Deterministic and idempotent — a file is rewritten only when its content would change.
generate_effort_variants() {
    local agents_dir="$1" dry_run="$2"
    local written=0 same=0 agent level src out tmp base_name
    while IFS= read -r agent; do
        [ -n "$agent" ] || continue
        src="$agents_dir/$agent.md"
        [ -f "$src" ] || continue
        base_name="$(extract_frontmatter_field "$src" "name")"
        while IFS= read -r level; do
            [ -n "$level" ] || continue
            out="$agents_dir/$agent-effort-$level.md"
            tmp="$(mktemp)"
            awk -v vname="$agent-effort-$level" -v level="$level" -v marker="$EFFORT_VARIANT_MARKER" -v base="${base_name:-$agent}" '
                BEGIN { fm=0 }
                /^---$/ {
                    fm++
                    if (fm == 2) { print "effort: " level; print marker }
                    print; next
                }
                fm == 1 && /^name: / { print "name: " vname; next }
                fm == 1 && /^effort: / { next }
                fm == 1 && /^generated_by: / { next }
                fm == 1 && /^(trigger|priority): / { next }   # never a triage-router target
                fm == 1 && /^description: / {
                    d=$0; sub(/^description: /, "", d); gsub(/^"|"$/, "", d)
                    print "description: \"INTERNAL effort variant of " base " (" level ") — spawned only by the spawn_lane gate; never pick directly. " d "\""
                    next
                }
                { print }
            ' "$src" > "$tmp"
            if [ -f "$out" ] && cmp -s "$tmp" "$out"; then
                same=$(( same + 1 ))
                rm -f "$tmp"
            elif [ "$dry_run" = "true" ]; then
                echo -e "  ${CYAN}+${NC} $agent-effort-$level (effort variant — would be generated)"
                rm -f "$tmp"
            else
                mv "$tmp" "$out"
                written=$(( written + 1 ))
                echo -e "  ${GREEN}+${NC} $agent-effort-$level (effort variant generated)"
            fi
        done < <(policy_list effort_variants levels)
    done < <(policy_list effort_variants agents)
    echo -e "  Effort variants: $written written, $same unchanged"
}

# handle_apply_model_policy [target_dir]
# Walks agents/*.md in target_dir's .claude/agents/, reads model-policy.yml,
# and rewrites model: (and effort: if set) in each managed agent's frontmatter.
# Skips regular files (user overrides — EC-3) with a one-line notice.
# Supports --dry-run (DRYRUN=true env var or global).
handle_apply_model_policy() {
    local target_dir="${1:-$(pwd)}"
    local policy_file="$SCRIPT_DIR/model-policy.yml"
    local dry_run="${DRYRUN:-false}"
    local agents_dir="$target_dir/.claude/agents"

    if [ ! -f "$policy_file" ]; then
        echo -e "${RED}ERROR: model-policy.yml not found at $policy_file${NC}"
        echo "Run from the claude-agents repo root, or ensure \$SCRIPT_DIR points to the repo."
        exit 1
    fi

    if [ ! -d "$agents_dir" ]; then
        echo -e "${YELLOW}No agents directory found at $agents_dir${NC}"
        echo "Run install.sh --setup first to install agents."
        exit 0
    fi

    echo -e "${BOLD}Apply Model Policy${NC} — reading $policy_file"
    echo -e "  Target agents dir: ${CYAN}$agents_dir${NC}"
    if [ "$dry_run" = "true" ]; then
        echo -e "  ${YELLOW}(DRY-RUN: no files will be modified)${NC}"
    fi
    echo ""

    local updated=0 unchanged=0 user_override=0 missing=0

    for agent_file in "$agents_dir"/*.md; do
        # Skip glob literal if no files match
        [ -f "$agent_file" ] || [ -L "$agent_file" ] || continue

        local agent_name
        agent_name="$(basename "$agent_file" .md)"

        # Generated effort variants are ours, not user overrides — handled after this loop
        if [ ! -L "$agent_file" ] && grep -q "^$EFFORT_VARIANT_MARKER\$" "$agent_file" 2>/dev/null; then
            continue
        fi

        # EC-3: Skip user overrides FIRST — regular file (not symlink) means user override
        if [ ! -L "$agent_file" ] && [ -f "$agent_file" ]; then
            user_override=$(( user_override + 1 ))
            echo -e "  ${YELLOW}⊘${NC} $agent_name (user override — regular file; skipped)"
            continue
        fi

        # Look up target model and effort from policy
        local target_model target_effort
        target_model="$(policy_get "$agent_name" "model")"
        target_effort="$(policy_get "$agent_name" "effort")"

        if [ -z "$target_model" ]; then
            missing=$(( missing + 1 ))
            echo -e "  ${DIM}?${NC} $agent_name (not in model-policy.yml — skipped)"
            continue
        fi

        # Read current frontmatter values
        local current_model current_effort
        current_model="$(extract_frontmatter_field "$agent_file" "model")"
        current_effort="$(extract_frontmatter_field "$agent_file" "effort")"

        # Check if anything needs changing
        local needs_update=false
        [ "$current_model" != "$target_model" ] && needs_update=true
        # Only check effort if target has one (don't force empty effort onto agents that shouldn't have it)
        if [ -n "$target_effort" ] && [ "$current_effort" != "$target_effort" ]; then
            needs_update=true
        fi

        if [ "$needs_update" = "false" ]; then
            unchanged=$(( unchanged + 1 ))
            continue
        fi

        if [ "$dry_run" = "true" ]; then
            local effort_part=""
            [ -n "$target_effort" ] && effort_part=", effort: ${current_effort:-<unset>} → $target_effort"
            echo -e "  ${CYAN}~${NC} $agent_name: model ${current_model:-<unset>} → $target_model${effort_part}"
        else
            rewrite_frontmatter "$agent_file" "model" "$target_model"
            if [ -n "$target_effort" ]; then
                rewrite_frontmatter "$agent_file" "effort" "$target_effort"
            fi
            updated=$(( updated + 1 ))
            local effort_part=""
            [ -n "$target_effort" ] && effort_part=", effort → $target_effort"
            echo -e "  ${GREEN}✓${NC} $agent_name: model → $target_model${effort_part}"
        fi
    done

    # Effort variants: generated on request, then kept in sync on every later run
    if [ "${EFFORT_VARIANTS:-false}" = "true" ] || grep -lq "^$EFFORT_VARIANT_MARKER\$" "$agents_dir"/*-effort-*.md 2>/dev/null; then
        generate_effort_variants "$agents_dir" "$dry_run"
    fi

    echo ""
    echo -e "${BOLD}Summary:${NC} $updated updated, $unchanged unchanged, $user_override user overrides skipped, $missing not in policy"
    if [ "$dry_run" = "true" ]; then
        echo -e "${YELLOW}(dry-run: no files modified)${NC}"
    fi
}

# ============================================================================
# Main
# ============================================================================

TARGET_DIR=""
MODE="sync"           # sync | setup | uninstall | cleanup-hooks | sync-from-config | init | convert | status | assess | upgrade | generate-config | check-license | apply-model-policy
INSTALL_RAILWAY=false
KEY_FLAG_GIVEN=false
CATEGORIES_ARG=""
JSON_OUTPUT=false
DRYRUN=false
DIFF_OVERRIDE_NAME=""

# Parse arguments
while [ $# -gt 0 ]; do
    case $1 in
        --setup)
            MODE="setup"
            shift
            ;;
        --uninstall)
            MODE="uninstall"
            shift
            ;;
        --cleanup-hooks)
            MODE="cleanup-hooks"
            shift
            ;;
        --sync-from-config)
            MODE="sync-from-config"
            shift
            ;;
        --init)
            MODE="init"
            shift
            ;;
        --convert)
            MODE="convert"
            shift
            ;;
        --assess)
            MODE="assess"
            shift
            ;;
        --upgrade)
            MODE="upgrade"
            shift
            ;;
        --skip)
            SKIP_ITEMS="${2:-}"
            shift
            [ $# -gt 0 ] && shift
            ;;
        --apply-model-policy)
            MODE="apply-model-policy"
            shift
            ;;
        --effort-variants)
            EFFORT_VARIANTS=true
            shift
            ;;
        --dry-run)
            DRYRUN=true
            shift
            ;;
        --yes|-y)
            FORCE_YES=true
            shift
            ;;
        --generate-config)
            MODE="generate-config"
            shift
            ;;
        --status)
            MODE="status"
            shift
            ;;
        --key)
            # Deprecated: the licence gate was removed. Accept the flag and its
            # value so old scripts keep working, but never store the value.
            KEY_FLAG_GIVEN=true
            shift
            [ $# -gt 0 ] && shift
            ;;
        --railway)
            INSTALL_RAILWAY=true
            shift
            ;;
        --check-license-only)
            MODE="check-license"
            shift
            ;;
        --no-license)
            NO_LICENSE=1
            shift
            ;;
        --force-remove-hooks)
            MODE="force-remove-hooks"
            FORCE_HOOKS_TARGET="${2:-}"
            FORCE_HOOKS_LIST="${3:-}"
            shift
            [ $# -gt 0 ] && shift
            [ $# -gt 0 ] && shift
            ;;
        --revoke)
            MODE="revoke"
            REVOKE_LABEL="${2:-}"
            shift
            [ $# -gt 0 ] && shift
            ;;
        --add-user)
            MODE="add-user"
            ADD_USER_LABEL="${2:-}"
            shift
            [ $# -gt 0 ] && shift
            ;;
        --list-users)
            MODE="list-users"
            shift
            ;;
        --list-extensions)
            MODE="list-extensions"
            LIST_EXT_TARGET="${2:-}"
            shift
            [ $# -gt 0 ] && shift
            ;;
        --validate-extensions)
            MODE="validate-extensions"
            shift
            ;;
        --diff-override)
            MODE="diff-override"
            DIFF_OVERRIDE_NAME="${2:-}"
            shift
            [ $# -gt 0 ] && shift
            ;;
        --audit-forks)
            MODE="audit-forks"
            shift
            ;;
        --categories)
            CATEGORIES_ARG="${2:-}"
            shift
            [ $# -gt 0 ] && shift
            ;;
        --bundle)
            # Install a named bundle (e.g., forge, spark, prime)
            # Delegates to bin/cli.js install for compiled plugin mode.
            BUNDLE_NAME="${2:-}"
            if [ -z "$BUNDLE_NAME" ]; then
                echo "Error: --bundle requires a bundle name" >&2
                echo "Available bundles: forge spark scalpel sentinel prism canvas compass counsel shield cruise prime" >&2
                exit 1
            fi
            shift
            [ $# -gt 0 ] && shift
            # Determine target path (next arg if present and not a flag)
            BUNDLE_TARGET="${1:-}"
            if [[ -n "$BUNDLE_TARGET" && ! "$BUNDLE_TARGET" =~ ^-- ]]; then
                shift
            else
                BUNDLE_TARGET="."
            fi
            BUNDLE_TARGET="$(cd "$BUNDLE_TARGET" && pwd)"
            CLI_JS="$SCRIPT_DIR/bin/cli.js"
            if command -v node &>/dev/null && [ -f "$CLI_JS" ]; then
                exec node "$CLI_JS" install "$BUNDLE_NAME" "$BUNDLE_TARGET"
            else
                echo "Error: node not found or bin/cli.js missing. Cannot install bundle." >&2
                echo "Ensure Node.js is installed and the toolkit is fully set up." >&2
                exit 1
            fi
            ;;
        --json-output)
            JSON_OUTPUT=true
            shift
            ;;
        --help|-h)
            echo -e "${BOLD}Claude Agents — Symlink Install System${NC}"
            echo ""
            echo "Quick start:"
            echo "  install.sh --setup [path]        Interactive setup (pick categories) — no key needed"
            echo ""
            echo "Usage:"
            echo "  install.sh [path]                Sync (auto-detects if setup needed)"
            echo "  install.sh --setup [path]        Interactive setup (pick categories)"
            echo "  install.sh --uninstall [path]    Clean uninstall (preserves knowledge/wikis/plans)"
            echo "  install.sh --sync-from-config [path]  Sync configured categories only"
            echo "  install.sh --init [path]         Scaffold new project + sync"
            echo "  install.sh --convert [path]      Replace matching copies with symlinks"
            echo "  install.sh --assess [path]       Brownfield assessment (read-only)"
            echo "  install.sh --upgrade [path]      Brownfield upgrade (converts stale/identical)"
            echo "    --yes                          Auto-approve all stale conversions (CI mode)"
            echo "    --skip file1,file2             Exclude specific items from conversion"
            echo "  install.sh --generate-config [path]  Generate config from existing files"
            echo "  install.sh --status [path]       Show what's linked/overridden/missing"
            echo "  install.sh --apply-model-policy [path]  Apply model-policy.yml to managed agent frontmatters"
            echo "  install.sh --apply-model-policy --effort-variants [path]  …and generate the <agent>-effort-<level> variants the spawn_lane gate spawns"
            echo "    --dry-run                      Preview changes without modifying files"
            echo "  install.sh --railway             Include Railway deployment skills"
            echo "  install.sh --categories cat1,cat2  Install specific categories (non-interactive)"
            echo "  install.sh --bundle NAME [path]  Install a compiled plugin bundle (requires node)"
            echo "  install.sh --json-output         Output JSON summary on completion"
            echo ""
            echo "Extension Points (v1+v2 — see docs/extension-points.md):"
            echo "  install.sh --list-extensions <agents/NAME|skills/NAME>  Show extension points declared by an agent or skill"
            echo "  install.sh --validate-extensions [path]                 Validate project's extensions.yml against upstream declarations"
            echo "  install.sh --diff-override <name> [path]                Diff a project override vs upstream (migration aid)"
            echo "  install.sh --audit-forks [path]                         Report drift of forked-from: overrides vs pinned upstream"
            echo "  (extensions render automatically on sync → .claude/.rendered/, symlink re-pointed)"
            echo ""
            echo "Admin commands (Arth employees only — requires repo write access):"
            echo "  install.sh --add-user NAME       Generate a license key for a new user"
            echo "  install.sh --revoke NAME         Revoke a user's license (removes on next session)"
            echo "  install.sh --list-users          List all licensed users"
            echo ""
            echo "  install.sh --help                Show this help"
            echo ""
            echo "Categories:"
            echo "  core        Sync, scan, calibrate (orchestrator + 6 sub-agents), explore-light (always included)"
            echo "  strategy    Strategy & Design agents (architect, PM, GTM, design-spec-writer, design-studio)"
            echo "  development Development agents + planning (PRD), implementation-plan, implement, PR, ship, revert-check, issue, knowledge-graph, kb-architecture-diagram, docs, _lib (mode-line shared helpers) skills + pre-PR docs hook"
            echo "  quality     QA agents (incl. E2E-gen, visual multi-viewport, iOS simulator) + a11y + performance agent + QA, perf, tech-debt skills"
            echo "  operations  SRE agent + deploy, deploy-ios, marker + operations skills (incl. arth-setup umbrella + internal provider-setup)"
            echo "  hooks       Triage router + decisions-route-outcome (route precision back-fill) + git worktree sync"
            echo "  guardrails  Safety hooks + spec-drift + kb-diagram-refresh + goal/autopilot auto-continue Stop hooks + brainstorm, onboard, arth-help, goal, autopilot, schedule-routine, extensions-{list,enable,disable,waive,status} skills"
            echo "  router      Arth Router + decision layer (router, router-setup skills + internal decisions-setup)"
            echo "  railway     Railway deployment skills"
            echo "  superpowers Advanced workflow patterns (brainstorming, TDD, debugging)"
            echo "  research      Research + knowledge (topic wikis, deep explore, codebase search)"
            echo "  observability OpenTelemetry workflow tracing (opt-in, requires OTLP collector) + /eval model/stack studies"
            echo ""
            echo "First install auto-launches interactive setup."
            echo "Subsequent runs do silent sync respecting your selections."
            echo ""
            echo "Symlink behavior (sync):"
            echo "  Symlink exists     → Update (managed by us)"
            echo "  Regular file exists → Skip (your project override)"
            echo "  Doesn't exist      → Create symlink"
            exit 0
            ;;
        *)
            TARGET_DIR="$1"
            shift
            ;;
    esac
done

# Handle --key: deprecated no-op. No licence key is needed for any mode, so the
# value is ignored and never written to disk.
if [ "$KEY_FLAG_GIVEN" = "true" ]; then
    echo -e "${YELLOW}--key is deprecated and ignored: no licence key is needed. Nothing was stored.${NC}" >&2

    # If no other mode was requested, there is nothing else to do
    if [ "$MODE" = "sync" ] && [ -z "$TARGET_DIR" ] && [ -z "$CATEGORIES_ARG" ]; then
        exit 0
    fi
fi

# Handle --check-license-only mode
if [ "$MODE" = "check-license" ]; then
    check_license
    exit 0
fi

# Handle --force-remove-hooks (used by sync-agents.sh during revocation)
if [ "$MODE" = "force-remove-hooks" ]; then
    if [ -n "$FORCE_HOOKS_TARGET" ] && [ -f "$FORCE_HOOKS_TARGET/.claude/settings.json" ] && [ -n "$FORCE_HOOKS_LIST" ]; then
        merge_settings_hooks "$FORCE_HOOKS_TARGET/.claude/settings.json" "remove" "$FORCE_HOOKS_LIST"
    fi
    exit 0
fi

# ============================================================================
# Admin Commands (Arth employees only — requires repo write access)
# ============================================================================

# Handle --list-users
if [ "$MODE" = "list-users" ]; then
    if [ ! -f "$AUTHORIZED_KEYS" ]; then
        echo -e "${RED}authorized-keys.txt not found.${NC}"
        exit 1
    fi
    echo -e "${BOLD}Licensed Users${NC}"
    echo "---"
    current_label=""
    while IFS= read -r line; do
        # Skip empty lines
        [ -z "$line" ] && continue
        # Comment line = label
        if echo "$line" | grep -q '^#'; then
            current_label=$(echo "$line" | sed 's/^#[[:space:]]*//')
            continue
        fi
        # Hash line
        hash="$line"
        short_hash="${hash:0:12}..."
        if [ -n "$current_label" ]; then
            echo -e "  ${CYAN}$current_label${NC}  ($short_hash)"
            current_label=""
        else
            echo -e "  ${DIM}(unlabeled)${NC}  ($short_hash)"
        fi
    done < "$AUTHORIZED_KEYS"
    echo ""
    echo "Total: $(grep -v '^#' "$AUTHORIZED_KEYS" | grep -v '^$' | wc -l | tr -d ' ') key(s)"
    exit 0
fi

# Handle --add-user LABEL
if [ "$MODE" = "add-user" ]; then
    if [ -z "$ADD_USER_LABEL" ]; then
        echo -e "${RED}Usage: $0 --add-user USERNAME${NC}"
        echo "  Example: $0 --add-user john"
        exit 1
    fi
    if [ ! -f "$AUTHORIZED_KEYS" ]; then
        echo -e "${RED}authorized-keys.txt not found.${NC}"
        exit 1
    fi

    # Check for duplicate label
    if grep -q "^# $ADD_USER_LABEL$" "$AUTHORIZED_KEYS" 2>/dev/null; then
        echo -e "${RED}User '$ADD_USER_LABEL' already exists in authorized-keys.txt${NC}"
        exit 1
    fi

    # Generate key: ARTH-XXXX-XXXX-XXXX-XXXX (uppercase alphanumeric)
    GEN_KEY="ARTH"
    for i in 1 2 3 4; do
        SEGMENT=$(openssl rand -hex 2 | tr '[:lower:]' '[:upper:]')
        GEN_KEY="${GEN_KEY}-${SEGMENT}"
    done

    # Hash the key
    GEN_HASH=$(echo -n "$GEN_KEY" | shasum -a 256 | awk '{print $1}')

    # Append to authorized-keys.txt
    echo "" >> "$AUTHORIZED_KEYS"
    echo "# $ADD_USER_LABEL" >> "$AUTHORIZED_KEYS"
    echo "$GEN_HASH" >> "$AUTHORIZED_KEYS"

    echo -e "${BOLD}User added: ${CYAN}$ADD_USER_LABEL${NC}"
    echo ""
    echo -e "${BOLD}License key (give to user — store securely, shown only once):${NC}"
    echo ""
    echo -e "  ${GREEN}$GEN_KEY${NC}"
    echo ""
    echo -e "Hash: ${DIM}$GEN_HASH${NC}"
    echo ""
    echo -e "${YELLOW}Next steps:${NC}"
    echo "  1. Give the key above to $ADD_USER_LABEL (securely — not in plain text chat)"
    echo "  2. Commit: git add authorized-keys.txt && git commit -m 'add license: $ADD_USER_LABEL'"
    echo "  3. Push:   git push"
    echo ""
    echo "  User installs with: install.sh --key $GEN_KEY"
    exit 0
fi

# Handle --revoke LABEL
if [ "$MODE" = "revoke" ]; then
    if [ -z "$REVOKE_LABEL" ]; then
        echo -e "${RED}Usage: $0 --revoke USERNAME${NC}"
        echo "  Example: $0 --revoke john"
        echo ""
        echo "  List users: $0 --list-users"
        exit 1
    fi
    if [ ! -f "$AUTHORIZED_KEYS" ]; then
        echo -e "${RED}authorized-keys.txt not found.${NC}"
        exit 1
    fi

    # Find the label
    if ! grep -q "^# $REVOKE_LABEL$" "$AUTHORIZED_KEYS" 2>/dev/null; then
        echo -e "${RED}User '$REVOKE_LABEL' not found in authorized-keys.txt${NC}"
        echo ""
        echo "Available users:"
        # Show only single-word labels (user names) — lines like "# username" with no spaces in the name
        grep -E '^# [a-zA-Z0-9_-]+$' "$AUTHORIZED_KEYS" | sed 's/^# /  /'
        exit 1
    fi

    # Remove the label line and the hash line immediately after it
    tmp=$(mktemp)
    skip_next=false
    while IFS= read -r line; do
        if $skip_next; then
            # This is the hash line — skip it
            skip_next=false
            continue
        fi
        if [ "$line" = "# $REVOKE_LABEL" ]; then
            skip_next=true
            continue
        fi
        echo "$line" >> "$tmp"
    done < "$AUTHORIZED_KEYS"
    mv "$tmp" "$AUTHORIZED_KEYS"

    echo -e "${BOLD}License revoked: ${RED}$REVOKE_LABEL${NC}"
    echo ""
    echo -e "${YELLOW}What happens next:${NC}"
    echo "  1. Commit & push this change to propagate revocation"
    echo "  2. On their next Claude Code session, sync-agents.sh will:"
    echo "     a. Pull the updated authorized-keys.txt"
    echo "     b. Detect the license is no longer valid"
    echo "     c. Remove all toolkit symlinks from their project"
    echo "     d. Remove hook entries from settings.json"
    echo "     e. Remove the managed CLAUDE.md block"
    echo "     f. Display: 'License revoked. Toolkit has been disabled.'"
    echo ""
    echo -e "${YELLOW}To complete revocation:${NC}"
    echo "  git add authorized-keys.txt && git commit -m 'revoke license: $REVOKE_LABEL' && git push"
    exit 0
fi

# --status and --assess are read-only
if [ "$MODE" = "status" ] || [ "$MODE" = "assess" ]; then
    if [ -z "$TARGET_DIR" ]; then
        TARGET_DIR="$(pwd)"
    fi
    TARGET_DIR="$(cd "$TARGET_DIR" 2>/dev/null && pwd)" || {
        echo -e "${RED}Error: $TARGET_DIR is not a valid directory${NC}"
        exit 1
    }
    if [ "$MODE" = "status" ]; then
        show_status "$TARGET_DIR" "$INSTALL_RAILWAY"
    else
        handle_assess "$TARGET_DIR"
    fi
    exit 0
fi

# Extension Points commands are read-only — no license required (like --status / --assess)
if [ "$MODE" = "list-extensions" ]; then
    handle_list_extensions "$LIST_EXT_TARGET"
    exit $?
fi

if [ "$MODE" = "validate-extensions" ]; then
    handle_validate_extensions "$TARGET_DIR"
    exit $?
fi

if [ "$MODE" = "diff-override" ]; then
    handle_diff_override "$DIFF_OVERRIDE_NAME" "$TARGET_DIR"
    exit $?
fi

if [ "$MODE" = "audit-forks" ]; then
    handle_audit_forks "$TARGET_DIR"
    exit $?
fi

# No licence key is required for any mode (licence gate removed — launch plan
# §7 Phase 5). check_license stays only behind --check-license-only.

# Default target to current directory
if [ -z "$TARGET_DIR" ]; then
    TARGET_DIR="$(pwd)"
fi

# Resolve to absolute path
TARGET_DIR="$(cd "$TARGET_DIR" 2>/dev/null && pwd)" || {
    echo -e "${RED}Error: $TARGET_DIR is not a valid directory${NC}"
    exit 1
}

# Verify manifest exists
if [ ! -f "$MANIFEST" ]; then
    echo -e "${RED}Error: portable.manifest not found. Re-clone the repo.${NC}"
    exit 1
fi

# ---- Mode dispatch ----

# Handle --cleanup-hooks (remove orphaned settings.json entries)
if [ "$MODE" = "cleanup-hooks" ]; then
    local_settings="$TARGET_DIR/.claude/settings.json"
    if [ ! -f "$local_settings" ]; then
        echo "No .claude/settings.json found in $TARGET_DIR"
        exit 0
    fi
    echo -e "${BOLD}Cleaning orphaned hook entries${NC} in $TARGET_DIR"
    cleanup_stale_hooks "$local_settings" "$TARGET_DIR"
    echo "Done."
    exit 0
fi

# Handle --uninstall
if [ "$MODE" = "uninstall" ]; then
    handle_uninstall "$TARGET_DIR"
    exit 0
fi

# Handle --setup (explicit interactive setup)
if [ "$MODE" = "setup" ]; then
    handle_setup "$TARGET_DIR"
    exit 0
fi

# Handle --upgrade (brownfield upgrade)
if [ "$MODE" = "upgrade" ]; then
    handle_upgrade "$TARGET_DIR"
    exit 0
fi

# Handle --generate-config (generate config from existing files)
if [ "$MODE" = "generate-config" ]; then
    handle_generate_config "$TARGET_DIR"
    exit 0
fi

# Handle --apply-model-policy (rewrite agent frontmatter from model-policy.yml)
if [ "$MODE" = "apply-model-policy" ]; then
    handle_apply_model_policy "$TARGET_DIR"
    exit 0
fi

# Handle --sync-from-config (used by sync hook)
if [ "$MODE" = "sync-from-config" ]; then
    if handle_sync_from_config "$TARGET_DIR"; then
        exit 0
    fi
    # Falls through to full sync if no config found
    MODE="sync"
fi

# Handle --init
if [ "$MODE" = "init" ]; then
    echo -e "${BOLD}Claude Agents${NC} — Installing into: ${CYAN}$TARGET_DIR${NC}"
    echo ""
    scaffold_project "$TARGET_DIR"

    # After scaffolding, run setup if interactive
    if [ -t 0 ]; then
        handle_setup "$TARGET_DIR"
    else
        # Non-interactive init — install everything
        mkdir -p "$TARGET_DIR/.claude/agents"
        mkdir -p "$TARGET_DIR/.claude/skills"
        mkdir -p "$TARGET_DIR/.claude/hooks"
        process_manifest "$TARGET_DIR" "safe" "$INSTALL_RAILWAY"

        # Merge hook entries into settings.json
        INIT_CATS="core strategy development quality operations hooks guardrails router"
        if [ "$INSTALL_RAILWAY" = "true" ]; then
            INIT_CATS="$INIT_CATS railway"
        fi
        INIT_HOOKS=$(hooks_for_categories "$INIT_CATS")
        if [ -n "$INIT_HOOKS" ]; then
            merge_settings_hooks "$TARGET_DIR/.claude/settings.json" "add" "$INIT_HOOKS"
            record_init_hooks "$TARGET_DIR" "$INIT_HOOKS"
        fi

        for hook in "$TARGET_DIR/.claude/hooks/"*.sh; do
            if [ -f "$hook" ] || [ -L "$hook" ]; then
                chmod +x "$hook" 2>/dev/null || true
            fi
        done

        echo ""
        echo -e "${BOLD}Done!${NC}"
        echo -e "  Created:   ${GREEN}$CREATED${NC}"
        echo -e "  Updated:   ${GREEN}$UPDATED${NC}"
        echo -e "  Skipped:   ${YELLOW}$SKIPPED${NC} (project overrides)"

        if [ "$JSON_OUTPUT" = "true" ]; then
            emit_json_summary "init" "$TARGET_DIR"
        elif [ -t 1 ]; then
            echo ""
            echo -e "${BOLD}Next steps:${NC}"
            echo -e "  ${CYAN}cd $(basename "$TARGET_DIR") && claude${NC}    Start Claude Code in this project"
            echo -e "  ${CYAN}/calibrate${NC}                   Deep-learn your project (first session — run this once)"
            echo ""
            echo -e "  ${DIM}/calibrate reads your source code to learn architecture patterns, coding"
            echo -e "  conventions, and domain language. It then recommends and installs MCP servers,"
            echo -e "  agents, skills, and workflows tailored to your project.${NC}"
            echo ""
            if command -v clade &>/dev/null; then
                echo -e "  ${CYAN}clade sync${NC}                Translate toolkit to Cursor/Codex/Kiro/Gemini"
            fi
            if command -v arth &>/dev/null; then
                echo -e "  ${CYAN}arth setup .${NC}             Full setup: toolkit + multi-engine + dashboard"
            fi
            echo -e "  ${CYAN}install.sh --status .${NC}    See what's linked/overridden"
            echo -e "  ${CYAN}install.sh --setup .${NC}     Change category selections"
        fi
    fi
    exit 0
fi

# ---- Default sync mode ----
# Smart first-run detection:
#   config exists            → sync from config (silent)
#   --categories provided    → use those directly (non-interactive)
#   no .claude/ AND no config → greenfield, run init flow (interactive)
#   .claude/ exists, no config → suggest --assess (interactive)
#   interactive + no config  → launch setup

if config_exists "$TARGET_DIR"; then
    # Config exists — sync from config silently
    if handle_sync_from_config "$TARGET_DIR"; then
        if [ "$JSON_OUTPUT" = "true" ]; then
            emit_json_summary "sync-from-config" "$TARGET_DIR"
        fi
        exit 0
    fi
fi

# --categories provided → use those directly (non-interactive)
if [ -n "$CATEGORIES_ARG" ]; then
    cats="${CATEGORIES_ARG//,/ }"
    # Validate categories
    for cat in $cats; do
        label=$(get_category_label "$cat")
        if [ -z "$label" ]; then
            echo -e "${RED}Unknown category: $cat${NC}" >&2
            echo "Valid categories: core, strategy, development, quality, operations, hooks, guardrails, router, railway, superpowers, research, consulting, observability, memory" >&2
            echo "" >&2
            echo "Example: install.sh --categories strategy,development,railway ." >&2
            exit 1
        fi
    done
    # Ensure core is always included
    if ! echo " $cats " | grep -q " core "; then
        cats="core $cats"
    fi
    echo -e "${BOLD}Claude Agents${NC} — Installing into: ${CYAN}$TARGET_DIR${NC}"
    echo -e "Categories: ${GREEN}$cats${NC}"
    echo ""
    mkdir -p "$TARGET_DIR/.claude/agents"
    mkdir -p "$TARGET_DIR/.claude/skills"
    mkdir -p "$TARGET_DIR/.claude/hooks"
    snapshot_pre_install "$TARGET_DIR"
    write_config "$TARGET_DIR" "$cats"
    handle_sync_from_config "$TARGET_DIR"
    if [ "$JSON_OUTPUT" = "true" ]; then
        emit_json_summary "categories" "$TARGET_DIR"
    elif [ -t 1 ]; then
        echo ""
        echo -e "${DIM}Change selections: ${CYAN}install.sh --setup .${NC}${DIM}  |  See status: ${CYAN}install.sh --status .${NC}"
    fi
    exit 0
fi

if [ ! -d "$TARGET_DIR/.claude" ] && [ ! -f "$(config_path "$TARGET_DIR")" ]; then
    # No .claude/ AND no config → greenfield, run init flow
    if [ -t 0 ]; then
        echo -e "${BOLD}Claude Agents${NC} — New project detected: ${CYAN}$TARGET_DIR${NC}"
        echo ""
        scaffold_project "$TARGET_DIR"
        handle_setup "$TARGET_DIR"
        exit 0
    fi
fi

if [ -d "$TARGET_DIR/.claude" ] && [ ! -f "$(config_path "$TARGET_DIR")" ]; then
    # .claude/ exists but no config → suggest --assess
    if [ -t 0 ]; then
        echo -e "${YELLOW}Existing .claude/ directory found but no claude-agents config.${NC}"
        echo ""
        echo "This project may have manually-created .claude/ files."
        echo "Options:"
        echo "  install.sh --setup .           Interactive setup — pick categories to install"
        echo "  install.sh --categories cat1,cat2 .  Non-interactive install of specific categories"
        echo "  install.sh --assess .          See what you have vs the toolkit"
        echo "  install.sh --generate-config . Generate config from existing files"
        echo ""
        echo "Available categories: core (always), strategy, development, quality,"
        echo "  operations, hooks, guardrails, router, railway, superpowers, research"
        exit 0
    fi
fi

if [ -t 0 ] && [ ! -f "$(config_path "$TARGET_DIR")" ]; then
    # Interactive + no config → launch setup
    handle_setup "$TARGET_DIR"
    exit 0
fi

# Fallback: no config, non-interactive — install defaults with category awareness
# Use default categories (all on except railway, superpowers)
FALLBACK_CATEGORIES="core strategy development quality operations hooks guardrails router"
if [ "$INSTALL_RAILWAY" = "true" ]; then
    FALLBACK_CATEGORIES="$FALLBACK_CATEGORIES railway"
fi

echo -e "${BOLD}Claude Agents${NC} — Installing into: ${CYAN}$TARGET_DIR${NC}"
echo ""
echo -e "${DIM}Installing default categories: $FALLBACK_CATEGORIES${NC}"
echo -e "${DIM}Tip: Use ${CYAN}--setup${DIM} for interactive selection or ${CYAN}--categories${DIM} for specific categories${NC}"
echo ""

# Build filter list from fallback categories
FALLBACK_ITEMS=$(items_for_categories "$FALLBACK_CATEGORIES")

# Ensure base directories exist
mkdir -p "$TARGET_DIR/.claude/agents"
mkdir -p "$TARGET_DIR/.claude/skills"
mkdir -p "$TARGET_DIR/.claude/hooks"

if [ "$MODE" = "convert" ]; then
    echo -e "Mode: ${YELLOW}convert${NC} (replacing matching copies with symlinks)"
    process_manifest "$TARGET_DIR" "convert" "false" "$FALLBACK_ITEMS"
else
    echo -e "Mode: ${GREEN}sync${NC} (safe symlinks — won't touch regular files)"
    process_manifest "$TARGET_DIR" "safe" "false" "$FALLBACK_ITEMS"
fi

# Write config so subsequent runs use sync-from-config
write_config "$TARGET_DIR" "$FALLBACK_CATEGORIES"

# Merge hook entries into settings.json
FALLBACK_HOOKS=$(hooks_for_categories "$FALLBACK_CATEGORIES")
if [ -n "$FALLBACK_HOOKS" ]; then
    merge_settings_hooks "$TARGET_DIR/.claude/settings.json" "add" "$FALLBACK_HOOKS"
fi

# Make hooks executable
for hook in "$TARGET_DIR/.claude/hooks/"*.sh; do
    if [ -f "$hook" ] || [ -L "$hook" ]; then
        chmod +x "$hook" 2>/dev/null || true
    fi
done

# Extension Points v2 — render install-time extensions over the fresh symlinks
render_extensions "$TARGET_DIR"

# Summary
echo ""
echo -e "${BOLD}Done!${NC}"
echo -e "  Created:   ${GREEN}$CREATED${NC}"
echo -e "  Updated:   ${GREEN}$UPDATED${NC}"
if [ "$MODE" = "convert" ]; then
    echo -e "  Converted: ${GREEN}$CONVERTED${NC}"
fi
echo -e "  Skipped:   ${YELLOW}$SKIPPED${NC} (project overrides)"
if [ "$RENDERED_COUNT" -gt 0 ]; then
    echo -e "  Rendered:  ${GREEN}$RENDERED_COUNT${NC} (extension points applied)"
fi
if [ "$ERRORS" -gt 0 ]; then
    echo -e "  Errors:    ${RED}$ERRORS${NC}"
fi

# Next steps (only in interactive mode, not with --json-output)
if [ "$JSON_OUTPUT" != "true" ] && [ -t 1 ]; then
    echo ""
    # Check if project has been calibrated
    local has_profile=false
    [ -f "$TARGET_DIR/.claude/project-profile.md" ] && has_profile=true

    if ! $has_profile; then
        echo -e "${BOLD}First time? Calibrate the toolkit to your project:${NC}"
        echo -e "  ${CYAN}claude${NC}                     Start Claude Code"
        echo -e "  ${CYAN}/calibrate${NC}                 Deep-learn your project (run once in Claude Code)"
        echo ""
        echo -e "  ${DIM}/calibrate reads source code to learn your architecture, conventions, and domain."
        echo -e "  It recommends and installs MCP servers, agents, skills, and workflows.${NC}"
        echo ""
    fi

    echo -e "${BOLD}Customize your install:${NC}"
    echo -e "  ${CYAN}install.sh --setup .${NC}     Interactive category picker"
    echo -e "  ${CYAN}install.sh --categories railway,research .${NC}"
    echo -e "                             Add optional categories (non-interactive)"
    echo ""
    echo -e "${BOLD}Available categories:${NC}"
    echo -e "  ${GREEN}Installed:${NC}  core, strategy, development, quality, operations, hooks, guardrails, router"
    echo -e "  ${YELLOW}Optional:${NC}   railway (Railway deployment), superpowers (workflow patterns), research (topic wikis + explore)"
    echo ""
    echo -e "${BOLD}Other commands:${NC}"
    echo -e "  ${CYAN}claude${NC}                     Start Claude Code in this project"

    if command -v clade &>/dev/null; then
        echo -e "  ${CYAN}clade sync${NC}                Translate toolkit to Cursor/Codex/Kiro/Gemini"
    fi

    if command -v arth &>/dev/null; then
        echo -e "  ${CYAN}arth setup .${NC}             Full setup: toolkit + multi-engine + dashboard"
    fi

    echo -e "  ${CYAN}install.sh --status .${NC}    See what's linked/overridden"

    if $has_profile; then
        echo -e "  ${CYAN}/calibrate rescan${NC}         Re-scan project after major changes"
    fi
fi

# JSON summary (last line, parseable by callers)
if [ "$JSON_OUTPUT" = "true" ]; then
    emit_json_summary "sync" "$TARGET_DIR"
fi
