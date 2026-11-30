# Claude-Agents to Kiro Conversion Assessment

**Date:** March 23, 2026
**Status:** Research / Analysis (no code changes)

---

## Executive Summary

**~75% of the claude-agents toolkit can be directly converted to Kiro's native primitives.** The remaining ~25% requires workarounds or has no equivalent. Critically, the existing clade Kiro translator is **outdated** -- it writes agents to `.kiro/specs/` and skills to `.kiro/steering/`, but Kiro now has native `.kiro/agents/` and `.kiro/skills/` directories that match claude-agents' format almost 1:1.

---

## Feature Mapping

### 1. Agents (21 agents) -> `.kiro/agents/*.md`

**Conversion: ~90% direct**

Kiro's IDE subagent format is nearly identical to claude-agents:

| | Claude Code | Kiro |
|---|---|---|
| Location | `.claude/agents/*.md` | `.kiro/agents/*.md` |
| Format | Markdown + YAML frontmatter | Markdown + YAML frontmatter |
| Fields | `name`, `description`, `tools`, `model` | `name`, `description`, `tools`, `model`, `includeMcpJson`, `includePowers` |

**Direct conversions (17 agents):**
All agents that primarily use Read/Edit/Write/Bash/Grep/Glob tools convert cleanly: `architect`, `code-reviewer`, `design-studio-*` (3), `explore-light`, `frontend`, `ops`, `python-backend`, `qa`, `qa-*` (5), `setup`, `sre`

**Partial conversions (3 agents):**
- `ai-consultant` (999 lines) -- Converts but may hit Kiro's 200-256K context limit vs Claude Code's 1M. Would need splitting.
- `gtm-expert` (811 lines) / `product-manager` (563 lines) -- Same context concern for large agents. Also use `WebSearch`/`WebFetch` which need MCP equivalent in Kiro.

**Problematic (1 agent):**
- `domain-hunter` -- Heavily depends on Chrome automation MCP tools (`mcp__claude-in-chrome__*`) and domain-specific MCP tools. Would need equivalent MCP servers configured in Kiro's `mcp.json`.

**Tool mapping:**

| Claude Code Tool | Kiro Equivalent |
|---|---|
| Read, Edit, Write | `read`, `write` |
| Bash | `shell` |
| Grep, Glob | `@builtin` (but NOT available in CLI subagents) |
| Agent (spawn) | Native concurrent subagent spawning |
| WebSearch, WebFetch | `web` or MCP server |
| Skill | No direct equivalent -- skills are auto-matched, not tool-invoked |
| Task* tools | No equivalent |

**Key gap:** Kiro CLI subagents cannot use `grep`, `glob`, `web_search`, or `web_fetch`. The IDE subagents can. This means agents like `explore-light` (which relies on Grep/Glob) would be IDE-only.

### 2. Skills (30 skills) -> `.kiro/skills/*/SKILL.md`

**Conversion: ~85% direct**

Kiro adopted the **Agent Skills standard** (agentskills.io) -- the exact same format claude-agents uses.

| | Claude Code | Kiro |
|---|---|---|
| Location | `.claude/skills/*/SKILL.md` | `.kiro/skills/*/SKILL.md` |
| Format | Markdown + YAML frontmatter | Markdown + YAML frontmatter |
| Invocation | `/skill-name` | `/skill-name` |
| Fields | `name`, `description`, `user-invocable`, `arguments` | `name`, `description` (+ `license`, `compatibility`, `metadata`) |

**Direct conversions (24 skills):**
Most skills convert with minimal changes: `autopilot`, `ci-fix`, `implement`, `issue`, `onboard`, `planning`, `pr`, `qa`, `qa-incident`, `qa-learn`, `restart`, `scan`, `setup`, `share`, `sre`, `sync`, `welcome`, `continue`, `custom-domain`, `discord-ops`, `client-discovery`, `consulting`, `engagement-tracker`, `deliverable-builder`

**Partial conversions (6 skills):**
- Skills that **spawn agents** via the `Agent` tool (`/planning`, `/implement`, `/qa`) -- Kiro has subagent spawning but it works differently (concurrent with isolated contexts, not coordinated teams with SendMessage). The orchestration pattern would need rethinking.
- `market-research`, `opportunity-map`, `pitch-generator`, `roi-calculator`, `solution-architect` -- These use WebSearch/WebFetch which need MCP configuration.

**Key gap:** Claude Code skills can explicitly spawn named agents with specific models and prompts via the `Agent` tool. Kiro's skill-to-subagent interaction is more implicit (description matching) or requires the main agent to orchestrate. The **team coordination pattern** (agents talking to each other via `SendMessage`) has no Kiro equivalent.

### 3. Hooks (14 hooks) -> Kiro hooks (IDE UI or CLI JSON)

**Conversion: ~60%**

This is where the biggest gap is. Claude Code hooks are shell scripts registered in `settings.json`. Kiro has two separate hook systems:

| | Claude Code | Kiro IDE | Kiro CLI |
|---|---|---|---|
| Format | Shell scripts + JSON config | UI-managed (no file format) | JSON in agent config |
| Location | `.claude/hooks/*.sh` | IDE panel | `.kiro/agents/*.json` |
| Events | SessionStart, UserPromptSubmit, PreToolUse, PostToolUse | 10 events (including file create/save/delete, spec tasks) | 5 events |

**Event mapping:**

| Claude Code Event | Kiro Equivalent | Notes |
|---|---|---|
| SessionStart | `agentSpawn` (CLI) / UI (IDE) | Closest match |
| UserPromptSubmit | `userPromptSubmit` (CLI) / Prompt Submit (IDE) | Direct match |
| PreToolUse | `preToolUse` (CLI) / Pre Tool Use (IDE) | Direct match, supports matchers |
| PostToolUse | `postToolUse` (CLI) / Post Tool Use (IDE) | Direct match |
| SessionEnd | `stop` (CLI) / Agent Stop (IDE) | Close match |

**Direct conversions (8 hooks):**
- `pre-bash-guard.sh` -> PreToolUse with shell matcher
- `pre-edit-guard.sh` -> PreToolUse with write matcher
- `post-test-summary.sh` -> PostToolUse with shell matcher
- `post-deploy-health.sh` -> PostToolUse with shell matcher
- `post-git-state.sh` -> PostToolUse with shell matcher
- `post-edit-lint.sh` -> PostToolUse with write matcher
- `session-end.sh` -> stop / Agent Stop
- `check-deliverable.sh` -> stop / Agent Stop

**Partial conversions (3 hooks):**
- `session-bootstrap.sh` -> agentSpawn (loses some project context injection)
- `ensure-client-dir.sh` -> agentSpawn (functional equivalent)
- `session-summary.sh` -> stop (functional equivalent)

**Cannot convert (3 hooks):**
- **`triage-router.sh`** -- The crown jewel. This is a sophisticated prompt-injection hook that dynamically builds routing context based on user role, installed tools, and conversation state. Kiro's UserPromptSubmit hook can run shell commands, but the **output injection pattern** (adding context to the agent's prompt) works differently. In Claude Code, hook stdout is injected as context. In Kiro CLI, hook stdout is also added to context, so this *might* work -- but the 60-second timeout and the complexity of the router make it risky.
- **`sync-agents.sh`** -- Claude-agents infrastructure (auto-pull, license check, re-sync symlinks). No equivalent needed in Kiro since there's no symlink system.
- **`pre-task-context.sh`** -- Depends on Claude Code's Task tool which doesn't exist in Kiro.

**Major limitation:** Kiro hooks do NOT fire inside subagents. This means guardrails like `pre-bash-guard` won't protect commands run by spawned subagents -- a significant safety gap.

### 4. Install System -> No equivalent needed

Kiro has its own config system (`.kiro/` directory). The symlink-based install system is Claude Code-specific. For Kiro, the clade translator would generate files directly.

### 5. Templates -> `.kiro/steering/` or skill assets

**Conversion: ~95%**

- `CLAUDE.md.template` -> `.kiro/steering/product.md` + `.kiro/steering/tech.md` + `.kiro/steering/structure.md` (Kiro's three foundational steering docs)
- Consulting templates -> `.kiro/skills/deliverable-builder/assets/` (skill assets directory)
- `settings.json` template -> `.kiro/settings/mcp.json` + hook configuration

### 6. Category System -> No equivalent

Kiro has no concept of selectable categories. All agents/skills in `.kiro/` are available. The clade translator could selectively generate files based on the user's installed categories.

---

## Kiro-Unique Features (No Claude Code Equivalent)

| Kiro Feature | Potential Benefit |
|---|---|
| **Specs** (EARS requirements + design + tasks) | Could replace `/planning` skill's output format with structured specs |
| **Powers** (dynamic MCP loading) | Would reduce context overhead -- only load tools when relevant |
| **Steering inclusion modes** (`always`/`fileMatch`/`manual`/`auto`) | More granular than CLAUDE.md -- could scope agent instructions to specific file types |
| **Autonomous cloud agent** | Could replace `/autopilot` with sandboxed execution |
| **AST-based editing** | More precise code changes than text-based diffs |
| **Persistent codebase indexing** | Would speed up `explore-light` equivalent |

---

## Clade Translator Status

The existing Kiro translator in clade is **outdated and needs a rewrite:**

| What clade does now | What it should do |
|---|---|
| Agents -> `.kiro/specs/*.md` | Agents -> `.kiro/agents/*.md` with proper frontmatter (`name`, `description`, `tools`, `model`) |
| Skills -> `.kiro/steering/*.md` | Skills -> `.kiro/skills/*/SKILL.md` (Agent Skills standard -- already the same format!) |
| Hooks -> `.kiro/steering/*.md` | Hooks -> IDE: generate setup instructions; CLI: `.kiro/agents/*.json` hooks section |

The skills translation should be nearly zero-effort since Kiro adopted the same SKILL.md standard.

---

## Conversion Scorecard

| Component | Count | Directly Convertible | Partial | Cannot Convert |
|---|---|---|---|---|
| Agents | 21 | 17 (81%) | 3 (14%) | 1 (5%) |
| Skills | 30 | 24 (80%) | 6 (20%) | 0 |
| Hooks | 14 | 8 (57%) | 3 (21%) | 3 (21%) |
| Templates | 8 | 8 (100%) | 0 | 0 |
| **Total** | **73** | **57 (78%)** | **12 (16%)** | **4 (5%)** |

---

## Top 3 Risks

1. **Context window** -- Kiro maxes at 200-256K vs Claude Code's 1M. Large agents (`ai-consultant` at 999 lines, `gtm-expert` at 811 lines) may need to be split or use Kiro's progressive loading.

2. **Team coordination** -- Claude Code's `SendMessage` pattern (agents talking to each other) has no Kiro equivalent. The `/planning` -> `/implement` workflow where PM hands off to architect who hands off to frontend/backend would need restructuring as sequential subagent spawns rather than a coordinated team.

3. **Hook safety gap** -- Kiro hooks don't fire inside subagents. All the guardrail hooks (`pre-bash-guard`, `pre-edit-guard`) that protect against destructive commands would be ineffective when work is delegated to subagents.

---

## Recommended Next Steps

1. **Update clade Kiro translator** to use `.kiro/agents/` and `.kiro/skills/` (issue #67 partially covers this)
2. **Split large agents** (ai-consultant, gtm-expert, product-manager) for Kiro's smaller context window
3. **Map MCP tools** -- Create `.kiro/settings/mcp.json` template for WebSearch/WebFetch equivalents
4. **Redesign team orchestration** -- Replace SendMessage pattern with Kiro's concurrent subagent model
5. **Evaluate steering files** -- Migrate triage-router logic to Kiro steering with `auto` inclusion mode as partial replacement
