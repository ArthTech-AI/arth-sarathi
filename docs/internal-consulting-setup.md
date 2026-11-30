# Consulting Toolkit — Internal Setup Guide (Arth AI)

**Audience:** Arth AI team members only. This category is hidden from the public install menu.

---

## What's Included

| Type | Count | Items |
|------|-------|-------|
| Agent | 1 | `ai-consultant` — McKinsey/BCG/Deloitte-grade consulting frameworks |
| Skills | 9 | `/consulting` (orchestrator), `/client-discovery`, `/opportunity-map`, `/pitch-generator`, `/solution-architect`, `/market-research`, `/roi-calculator`, `/deliverable-builder`, `/engagement-tracker` |
| Hooks | 3 | `ensure-client-dir`, `check-deliverable`, `session-summary` |
| Templates | 6 | Proposal, exec summary, ROI model, engagement tracker, maturity assessment, solution architecture |

## Installation

### Option A: Fresh install with consulting enabled

```bash
cd /path/to/project
~/.claude-agents/install.sh --init .
```

After the interactive menu finishes, add consulting to the config:

```bash
# Open the config
vi .claude/.claude-agents.conf

# Add 'consulting' to INSTALLED_CATEGORIES, e.g.:
# INSTALLED_CATEGORIES="core strategy development quality operations hooks guardrails consulting"

# Then sync to create the symlinks
~/.claude-agents/install.sh .
```

### Option B: Add consulting to an existing install

```bash
cd /path/to/project

# Edit the config
vi .claude/.claude-agents.conf
# Append 'consulting' to INSTALLED_CATEGORIES

# Sync from config — creates symlinks for the new category
~/.claude-agents/install.sh .
```

### Option C: Quick verification

After adding consulting, verify it's active:

```bash
ls -la .claude/agents/ai-consultant.md    # Should be a symlink
ls -la .claude/skills/consulting/          # Should be a symlink
ls -la .claude/hooks/ensure-client-dir.sh  # Should be a symlink
```

## Usage

Once installed, the consulting skills are available as slash commands:

```
/consulting              # Main orchestrator — routes to the right sub-skill
/client-discovery        # Run a discovery session for a new client
/opportunity-map         # Map AI/automation opportunities in a client's business
/pitch-generator         # Generate a tailored pitch deck outline
/solution-architect      # Design a technical solution for a client engagement
/market-research         # Research a client's industry and competitive landscape
/roi-calculator          # Build an ROI model with sensitivity analysis
/deliverable-builder     # Generate a full consulting deliverable (proposal, exec summary, etc.)
/engagement-tracker      # Track engagement status, milestones, and next steps
```

### Typical workflow

1. `/client-discovery` — Understand the client's business, pain points, and goals
2. `/market-research` — Research their industry context
3. `/opportunity-map` — Identify where AI/automation adds value
4. `/roi-calculator` — Quantify the opportunity
5. `/solution-architect` — Design the technical approach
6. `/pitch-generator` — Create the pitch
7. `/deliverable-builder` — Generate the formal proposal
8. `/engagement-tracker` — Track the engagement once it kicks off

### Templates

Templates live in `~/.claude-agents/templates/consulting/` and are used by `/deliverable-builder`:

- `proposal-template.md` — Full consulting proposal
- `executive-summary-template.md` — One-page exec summary
- `roi-model-template.md` — ROI with NPV and sensitivity analysis
- `engagement-tracker-template.md` — Milestone and status tracker
- `maturity-assessment-template.md` — AI/digital maturity scorecard
- `solution-architecture-template.md` — Technical architecture document

## Important

- **Do not share** the consulting category with external users of the claude-agents toolkit
- The category is intentionally hidden from the interactive install menu
- If a user re-runs the interactive menu, their existing consulting config is preserved automatically
- Client data should go in `.claude/clients/` (created by the `ensure-client-dir` hook) — this directory is gitignored
