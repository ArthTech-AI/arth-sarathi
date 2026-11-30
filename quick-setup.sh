#!/bin/bash
# Claude Agents — Quick Setup for Non-Engineers
#
# One-command installer that an engineer runs on a teammate's machine.
# Detects role, installs appropriate categories, and configures the project.
#
# Usage:
#   curl -sL <hosted-url>/quick-setup.sh | bash -s -- /path/to/project
#   # or locally:
#   bash quick-setup.sh /path/to/project
#   bash quick-setup.sh --role pm /path/to/project
#   bash quick-setup.sh --role founder /path/to/project
#   bash quick-setup.sh --key ARTH-XXXX-XXXX-XXXX-XXXX /path/to/project

set -euo pipefail

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[0;33m'
CYAN='\033[0;36m'
BOLD='\033[1m'
DIM='\033[2m'
NC='\033[0m'

# ---------------------------------------------------------------------------
# Role → Category mapping
# ---------------------------------------------------------------------------
# Each role gets a curated subset of the toolkit — not the full 18 agents.

role_categories() {
    case "$1" in
        pm|product-manager)
            # PM needs: strategy agents (PM, architect, design, GTM) + planning/issue skills + guardrails
            echo "core strategy development guardrails hooks"
            ;;
        founder)
            # Founders need everything PMs need + operations visibility
            echo "core strategy development operations guardrails hooks"
            ;;
        designer)
            # Designers need: design studio + strategy + basic development skills
            echo "core strategy development guardrails hooks"
            ;;
        marketer|marketing)
            # Marketers need: GTM expert + PM + basic planning
            echo "core strategy development guardrails hooks"
            ;;
        ops|operations)
            # Ops needs: operations + quality + guardrails
            echo "core operations quality guardrails hooks"
            ;;
        engineer|dev|developer)
            # Engineers get everything (existing default)
            echo "core strategy development quality operations guardrails hooks superpowers"
            ;;
        all)
            echo "core strategy development quality operations guardrails hooks superpowers"
            ;;
        *)
            echo ""
            ;;
    esac
}

role_label() {
    case "$1" in
        pm|product-manager)  echo "Product Manager" ;;
        founder)             echo "Founder / CEO" ;;
        designer)            echo "Designer" ;;
        marketer|marketing)  echo "Marketer / Growth" ;;
        ops|operations)      echo "Operations / Project Manager" ;;
        engineer|dev|developer) echo "Engineer" ;;
        all)                 echo "Full Toolkit" ;;
        *)                   echo "Unknown" ;;
    esac
}

role_description() {
    case "$1" in
        pm|product-manager)
            echo "Plan features, write product briefs, review architecture, create launch strategies"
            ;;
        founder)
            echo "Product strategy, GTM planning, architecture oversight, team coordination"
            ;;
        designer)
            echo "Design thinking, UX research, design critiques, UI planning"
            ;;
        marketer|marketing)
            echo "Go-to-market strategy, positioning, launch planning, competitive analysis"
            ;;
        ops|operations)
            echo "Project status, QA oversight, deployment monitoring, issue triage"
            ;;
        engineer|dev|developer)
            echo "Full development toolkit: plan, build, test, ship, fix"
            ;;
        all)
            echo "Everything — all agents, skills, and hooks"
            ;;
    esac
}

# What the role will see as their primary commands
role_quickstart() {
    case "$1" in
        pm|product-manager)
            cat <<'QUICK'
  "plan the notifications feature"    → AI product + architecture team plans it
  "create an issue for dark mode"     → Creates a GitHub issue
  "what's the team working on?"       → Project status briefing
  "review the auth architecture"      → Architecture analysis
QUICK
            ;;
        founder)
            cat <<'QUICK'
  "plan a GTM strategy for launch"    → GTM expert creates a full strategy
  "plan the payments feature"         → Product + architecture team plans it
  "what's the project status?"        → Full project briefing
  "review our positioning"            → Positioning analysis
QUICK
            ;;
        designer)
            cat <<'QUICK'
  "critique the signup flow"          → Design critique using 4 Lenses
  "think through the onboarding UX"   → UX research + user journey mapping
  "plan the dashboard redesign"       → Design brief + architecture plan
  "review the component library"      → Design system analysis
QUICK
            ;;
        marketer|marketing)
            cat <<'QUICK'
  "create a launch strategy"          → GTM expert produces a full plan
  "analyze our positioning"           → Positioning canvas + competitive analysis
  "plan the blog announcement"        → Content strategy with codebase context
  "what shipped recently?"            → Recent changes summary
QUICK
            ;;
        ops|operations)
            cat <<'QUICK'
  "what's the project status?"        → Full briefing with PRs, issues, health
  "check if CI is passing"            → CI/CD status check
  "what's deployed?"                  → Deployment status
  "triage the open issues"            → Issue prioritization
QUICK
            ;;
        *)
            cat <<'QUICK'
  "plan a feature"                    → AI team plans it end-to-end
  "what should I work on?"            → Smart project briefing
  "create a PR"                       → QA + commit + push + PR
QUICK
            ;;
    esac
}

# ---------------------------------------------------------------------------
# Parse arguments
# ---------------------------------------------------------------------------

ROLE=""
LICENSE_KEY=""
TARGET_DIR=""

while [ $# -gt 0 ]; do
    case "$1" in
        --role)
            ROLE="${2:-}"
            shift 2
            ;;
        --key)
            LICENSE_KEY="${2:-}"
            shift 2
            ;;
        --help|-h)
            echo "Claude Agents — Quick Setup"
            echo ""
            echo "Usage: quick-setup.sh [--role ROLE] [--key LICENSE_KEY] /path/to/project"
            echo ""
            echo "Roles:"
            echo "  pm          Product Manager — planning, briefs, architecture review"
            echo "  founder     Founder / CEO — strategy, GTM, architecture, coordination"
            echo "  designer    Designer — design thinking, critiques, UX research"
            echo "  marketer    Marketer — GTM strategy, positioning, launch planning"
            echo "  ops         Operations — project status, QA, deployment monitoring"
            echo "  engineer    Engineer — full development toolkit (default)"
            echo ""
            echo "Options:"
            echo "  --role ROLE    Set the user's role (skips interactive picker)"
            echo "  --key KEY      Store an existing license key (optional — no key is required)"
            echo "  --help         Show this help"
            exit 0
            ;;
        *)
            TARGET_DIR="$1"
            shift
            ;;
    esac
done

# ---------------------------------------------------------------------------
# Validate prerequisites
# ---------------------------------------------------------------------------

echo ""
echo -e "${BOLD}Claude Agents — Quick Setup${NC}"
echo -e "${DIM}One-command setup for your whole team${NC}"
echo ""

# Check for Claude Code
if ! command -v claude &>/dev/null; then
    echo -e "${RED}Claude Code is not installed.${NC}"
    echo ""
    echo "Install it first:"
    echo "  npm install -g @anthropic-ai/claude-code"
    echo ""
    echo "Then re-run this setup."
    exit 1
fi

# Check for git
if ! command -v git &>/dev/null; then
    echo -e "${RED}Git is not installed.${NC}"
    echo "Please install git and try again."
    exit 1
fi

# ---------------------------------------------------------------------------
# Resolve toolkit directory
# ---------------------------------------------------------------------------

TOOLKIT_DIR="$HOME/.claude-agents"

if [ ! -d "$TOOLKIT_DIR" ]; then
    echo -e "${CYAN}Downloading Claude Agents toolkit...${NC}"
    # Clone to ~/.claude-agents if not already present
    if [ -n "${CLAUDE_AGENTS_REPO:-}" ]; then
        git clone "$CLAUDE_AGENTS_REPO" "$TOOLKIT_DIR" 2>/dev/null || {
            echo -e "${RED}Failed to clone toolkit repository.${NC}"
            echo "Set CLAUDE_AGENTS_REPO to the correct URL and try again."
            exit 1
        }
    else
        echo -e "${RED}Toolkit not found at $TOOLKIT_DIR${NC}"
        echo ""
        echo "Ask your team lead for the repository URL, then run:"
        echo "  git clone <repo-url> ~/.claude-agents"
        echo "  bash ~/.claude-agents/quick-setup.sh /path/to/project"
        exit 1
    fi
fi

INSTALL_SCRIPT="$TOOLKIT_DIR/install.sh"
if [ ! -f "$INSTALL_SCRIPT" ]; then
    echo -e "${RED}install.sh not found in $TOOLKIT_DIR${NC}"
    exit 1
fi

# ---------------------------------------------------------------------------
# Handle license key
# ---------------------------------------------------------------------------

# Optional: no key is required. --key only stores one for existing customers.
if [ -n "$LICENSE_KEY" ] && [ ! -f "$TOOLKIT_DIR/.license" ]; then
    bash "$INSTALL_SCRIPT" --key "$LICENSE_KEY"
    echo ""
fi

# ---------------------------------------------------------------------------
# Resolve target directory
# ---------------------------------------------------------------------------

if [ -z "$TARGET_DIR" ]; then
    TARGET_DIR="$(pwd)"
    echo -e "Project directory: ${CYAN}$TARGET_DIR${NC}"
    echo -n "Is this correct? [Y/n] "
    read -r confirm
    if [ "${confirm,,}" = "n" ]; then
        echo -n "Enter project path: "
        read -r TARGET_DIR
    fi
fi

# Resolve to absolute path
TARGET_DIR="$(cd "$TARGET_DIR" 2>/dev/null && pwd)" || {
    echo -e "${RED}Directory not found: $TARGET_DIR${NC}"
    exit 1
}

# ---------------------------------------------------------------------------
# Role selection (interactive if not provided via --role)
# ---------------------------------------------------------------------------

if [ -z "$ROLE" ]; then
    echo ""
    echo -e "${BOLD}What's your role?${NC}"
    echo ""
    echo "  1) Product Manager  — plan features, write briefs, review architecture"
    echo "  2) Founder / CEO    — strategy, GTM, architecture, team coordination"
    echo "  3) Designer         — design thinking, critiques, UX research"
    echo "  4) Marketer         — GTM strategy, positioning, launch planning"
    echo "  5) Operations       — project status, QA, deployment monitoring"
    echo "  6) Engineer         — full development toolkit"
    echo ""
    echo -n "Pick a number [1-6]: "
    read -r role_choice

    case "$role_choice" in
        1) ROLE="pm" ;;
        2) ROLE="founder" ;;
        3) ROLE="designer" ;;
        4) ROLE="marketer" ;;
        5) ROLE="ops" ;;
        6) ROLE="engineer" ;;
        *)
            echo -e "${YELLOW}Defaulting to engineer (full toolkit).${NC}"
            ROLE="engineer"
            ;;
    esac
fi

# Validate role
categories=$(role_categories "$ROLE")
if [ -z "$categories" ]; then
    echo -e "${RED}Unknown role: $ROLE${NC}"
    echo "Valid roles: pm, founder, designer, marketer, ops, engineer"
    exit 1
fi

label=$(role_label "$ROLE")
description=$(role_description "$ROLE")

echo ""
echo -e "${BOLD}Setting up for: ${GREEN}$label${NC}"
echo -e "${DIM}$description${NC}"
echo ""

# ---------------------------------------------------------------------------
# Run the installer with role-specific categories
# ---------------------------------------------------------------------------

# Scaffold if needed
if [ ! -d "$TARGET_DIR/.claude" ]; then
    bash "$INSTALL_SCRIPT" --init "$TARGET_DIR" </dev/null 2>/dev/null || true
fi

# Install role-specific categories
categories_csv=$(echo "$categories" | tr ' ' ',')
bash "$INSTALL_SCRIPT" --categories "$categories_csv" "$TARGET_DIR"

# ---------------------------------------------------------------------------
# Write role to config (used by welcome hook and triage router)
# ---------------------------------------------------------------------------

CONF_FILE="$TARGET_DIR/.claude/.claude-agents.conf"
if [ -f "$CONF_FILE" ]; then
    # Append role if not already present
    if ! grep -q "^USER_ROLE=" "$CONF_FILE" 2>/dev/null; then
        echo "USER_ROLE=\"$ROLE\"" >> "$CONF_FILE"
    else
        # Update existing role
        sed -i "s/^USER_ROLE=.*/USER_ROLE=\"$ROLE\"/" "$CONF_FILE"
    fi
fi

# ---------------------------------------------------------------------------
# Success message with role-specific quickstart
# ---------------------------------------------------------------------------

echo ""
echo -e "${GREEN}${BOLD}Setup complete!${NC}"
echo ""
echo -e "${BOLD}You're set up as: ${CYAN}$label${NC}"
echo -e "${DIM}$description${NC}"
echo ""
echo -e "${BOLD}Try these commands (just type them in plain English):${NC}"
echo ""
role_quickstart "$ROLE"
echo ""
echo -e "${BOLD}To get started:${NC}"
echo -e "  ${CYAN}cd $TARGET_DIR && claude${NC}"
echo ""
echo -e "${DIM}The AI assistant will know your role and show you relevant options.${NC}"
echo -e "${DIM}Change role anytime: quick-setup.sh --role <role> $TARGET_DIR${NC}"
