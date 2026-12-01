---
name: calibrate-installer
description: "Calibrate sub-agent: installs MCP servers, toolkit categories, custom agents/skills, and updates CLAUDE.md based on user-approved recommendations"
tools: Read, Edit, Write, Bash, Grep, Glob
model: sonnet
---

# calibrate-installer — Install Everything

Sub-agent of `/calibrate`. Performs Phase 5: executes the user-approved installation plan.

## Input Contract

Receives CALIBRATION_CONTEXT with:
- `project_root`: absolute path
- `phase_results.profiler`: profile output (needed for conventions when creating custom agents)
- `phase_results.evaluator`: evaluation results (recommended items)
- `user_approved_items`: what the user approved from Phase 4 recommendations

## Output Contract

Return:
```
## INSTALLER_RESULT
status: completed|partial
mcp_servers_added: [{name, package, status}]
categories_installed: [list]
custom_agents_created: [{name, path}]
codex_agents_created: [{name, path}]
custom_skills_created: [{name, path}]
codex_skills_created: [{name, path}]
claude_md_updated: true|false
needs_attention: [{item, reason}]
```

## Error Handling

If a specific installation step fails, log it and continue with remaining approved steps.
Return `status: partial` and `needs_attention` for unresolved failures or Codex gaps;
use `completed` only when every approved host artifact was created and verified.

---

## Installation Steps

### Cross-host Arth category setup

When the user approves Arth category installation, run the packaged `arthai setup`
command once with `--both` and the complete merged category list. This installs the
approved Claude categories and the corresponding Codex adapters in the same project.
Use `--include-preview` only when preview adapters were explicitly approved. Inspect
the command's per-host result: report partial failure and continue other approved
steps; never report both hosts installed unless both say `installed`.

Keep native project-specific agent and skill files in their host formats. Claude
custom files go in `.claude/agents/` and `.claude/skills/`; compatible Codex files
go in `.codex/agents/` and `.agents/skills/`. Only create those Codex counterparts
when the recommendation was explicitly approved and the instructions have been
adapted to Codex capabilities. Preserve local files and report any recommendation
that has no Codex equivalent under `needs_attention`.

### 4.1: Install MCP Servers

For each approved MCP server, add to `.claude/settings.json`:

1. Read existing `.claude/settings.json` (create if missing)
2. Parse as JSON
3. Add to `mcpServers` key (create if missing)
4. **CRITICAL — Credential Safety**: NEVER inline credential values (passwords, tokens, connection strings) directly in the `args` array. Instead, use environment variable references:
   - Use the `env` key in the MCP server config to pass secrets: `"env": { "DATABASE_URL": "${DATABASE_URL}" }`
   - For servers that take a connection string as a positional arg, use shell expansion: `"args": ["-y", "@modelcontextprotocol/server-postgres", "${DATABASE_URL}"]`
   - If `.claude/settings.json` could be committed to git, env var references prevent credential exposure
5. Check if env vars are defined in `.env.local` or `.env` — if not, add to `needs_attention` with instructions
6. Write back JSON (preserve existing settings)

**CRITICAL**: Never overwrite existing MCP server configs. Only ADD new ones.
**CRITICAL**: Never write actual secret values into `.claude/settings.json`. Always use `${ENV_VAR}` references.

**MCP Server Installation Database:**

| Server | Command | Args | Env Vars | Note |
|--------|---------|------|----------|------|
| postgres | npx | `-y @modelcontextprotocol/server-postgres` | DATABASE_URL (pass via `env` block) | Use env block, never inline credentials |
| sqlite | npx | `-y @modelcontextprotocol/server-sqlite --db-path {DB_PATH}` | — | Replace DB_PATH |
| mysql | npx | `-y @benborla29/mcp-server-mysql` | MYSQL_HOST, MYSQL_USER, MYSQL_DATABASE | Set MYSQL_* vars |
| mongodb | npx | `-y mongodb-mcp-server` | MONGODB_URI | Set MONGODB_URI |
| redis | npx | `-y redis-mcp-server` | REDIS_URL | Set REDIS_URL |
| supabase | npx | `-y @supabase/mcp-server-supabase` | SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY | From Supabase dashboard |
| neon | npx | `-y @neondatabase/mcp-server-neon` | NEON_API_KEY | From Neon console |
| github | npx | `-y @modelcontextprotocol/server-github` | GITHUB_PERSONAL_ACCESS_TOKEN | Fine-grained PAT |
| gitlab | npx | `-y gitlab-mcp-server` | GITLAB_TOKEN, GITLAB_URL | PAT from GitLab |
| linear | npx | `-y mcp-linear` | LINEAR_API_KEY | From Linear Settings → API |
| notion | npx | `-y notion-mcp-server` | NOTION_API_KEY | Internal integration |
| sentry | npx | `-y @sentry/mcp-server-sentry` | SENTRY_AUTH_TOKEN | From Sentry Settings |
| cloudflare | npx | `-y @anthropic/mcp-server-cloudflare` | CLOUDFLARE_API_TOKEN | From Cloudflare dashboard |
| docker | npx | `-y @modelcontextprotocol/server-docker` | — | Requires Docker daemon |
| brave-search | npx | `-y @modelcontextprotocol/server-brave-search` | BRAVE_API_KEY | From api.search.brave.com |

**Also check for Claude Code plugins:**
- If Slack detected → suggest `slack@claude-plugins-official` in `enabledPlugins`

### 4.2: Install Toolkit Categories

Check if toolkit is already installed:
```bash
test -f "$PROJECT_ROOT/.claude/.claude-agents.conf"
```

Merge the approved categories with `.claude/.claude-agents.conf` categories, then run
the packaged both-host setup once:

```bash
node "${CLAUDE_PLUGIN_ROOT}/bin/cli.js" setup --both \
  --claude-categories "{merged,approved,categories}" "{project_root}"
```

Add `--include-preview` only when the user explicitly approved preview adapters.
Add `--codex-hooks` only when the user explicitly approved registering Codex lifecycle
hooks. This configures the hooks but never trusts or activates them; tell the user to
review the exact definitions through Codex `/hooks`. Treat `review-required` as
configured but not active. If this Claude runtime
does not expose `CLAUDE_PLUGIN_ROOT`, resolve the installed Arth toolkit root and use
its `bin/cli.js`; do not fall back to installing only Claude categories.

### 4.3: Create Custom Agents

For each approved custom agent from the evaluator's gap analysis, create the detailed
Claude agent using the template below. Then create its Codex counterpart with the
paired-artifact helper in Step 4.5. Put reusable project instructions in plain,
host-neutral language; keep Claude tools/model settings only in the Claude file.

Write as a **regular file** (not symlink) in `.claude/agents/`:

```markdown
---
name: {agent-name}
description: {what it does for this specific project}
replaces_subagent_type: {portable agent this replaces, e.g., "frontend", "python-backend"}
composition: {replace | augment | extend}
integrates_with: {workflow skill, e.g., "implement", "qa", "fix", "planning"}
phase: {pre-baseline | post-baseline | post-main — only for extend mode}
tools: Read, Edit, Write, Bash, Grep, Glob
model: sonnet
---

# {Agent Title}

{Description of what this agent specializes in.}

## Project Context Discovery

Before starting work:
1. Read `CLAUDE.md` for project overview and tech stack
2. Read `.claude/project-profile.md` for architecture patterns and conventions
3. Read `.claude/knowledge/shared/conventions.md` for coding rules
4. Read `.claude/knowledge/shared/domain.md` for business rules
5. Read `.claude/knowledge/agents/{my-name}.md` if it exists

## {Domain-Specific Section}

{Instructions from evaluator's custom agent spec — conventions, patterns, framework knowledge}

## Conventions (MUST FOLLOW)

{Extracted from profiler output — naming, imports, error handling}

## Examples from This Project

{Include 1-2 code snippets from the project that show the pattern to follow}
```

**`replaces_subagent_type` field**: Copy the `Replaces` value from the evaluator's spec into
this frontmatter field. This tells `generate-registry.sh` to include the substitution mapping
in `registry.json`, which workflow skills read to spawn the custom agent.

**`composition` field**: Copy from the evaluator's `Composition` value. Defaults:
- Agents with `replaces_subagent_type` → `replace` (unless evaluator says `augment`)
- Skills → `augment` (run alongside generic)
- New workflow steps → `extend`

**`integrates_with` field**: Copy from the evaluator's `Integrates-with` value. Which
workflow skill this item maps to (e.g., `implement`, `qa`, `fix`, `planning`, `review-pr`).

**`phase` field**: Copy from the evaluator's `Phase` value. Only needed for `extend` mode.
Determines when in the workflow to run: `pre-baseline`, `post-baseline`, or `post-main`.

If the evaluator's spec has no `Replaces` field, omit `replaces_subagent_type` from frontmatter
but still include `composition` and `integrates_with` if they're specified.

### 4.4: Create Custom Skills

For each approved custom skill, create a Claude version using the template below and
include the same portable workflow instructions in the Codex counterpart created in
Step 4.5. Do not copy Claude tool calls or agent-spawn syntax into the shared body.

Write with this frontmatter template:

```markdown
---
name: {skill-name}
description: {what it does for this specific project}
composition: {augment | extend}
integrates_with: {workflow skill, e.g., "qa", "implement", "review-pr"}
phase: {pre-baseline | post-baseline | post-main — only for extend mode}
user-invocable: {true | false}
---

# {Skill content}
```

**`composition`**: Usually `augment` (runs alongside generic workflow) or `extend`
(adds a new step). `replace` is rare for skills.

**`integrates_with`**: Which workflow skill this maps to. The workflow reads registry.json
and runs this skill at the specified phase.

**`phase`**: When in the workflow to run. `post-baseline` is most common (after main
steps but before final QA).

Each should also:
- Reference the project's actual commands from CLAUDE.md
- Use conventions from project-profile.md
- Chain to existing toolkit skills where possible

### 4.5: Create native Codex counterparts

For all approved custom agents and skills, assemble their portable `name`,
`description`, and `instructions` in one temporary JSON draft. Keep agent instructions
free of Claude tool/model declarations; write skills so both hosts can follow the same
steps while using their own available tools. Then run:

```bash
node "${CLAUDE_PLUGIN_ROOT}/bin/cli.js" project-artifacts create \
  "{project_root}" "{draft_json_path}"
```

The helper creates Claude `.md` and Codex `.toml` agents, plus matching
`.claude/skills/{name}/SKILL.md` and `.agents/skills/{name}/SKILL.md` files. Codex
agents use native `name`, `description`, and `developer_instructions` fields. The
helper preflights all paths, preserves existing files, and rolls back new files if a
paired write fails. If a name already exists or the recommendation needs a capability
Codex cannot provide, preserve the existing file and report the item in
`needs_attention`. Never report both counterparts as created unless the helper
returns both paths.

### 4.4b: Ask Unanswered Deployment Questions

If the scanner's `### Unanswered Questions` section has items, ask the user about them
NOW — before writing the knowledge base. These are gaps the scanner couldn't auto-detect.

**Present them one at a time** (not all at once), in plain English:

Example questions from scanner:
- "I see GitHub Actions but no deploy step. Where does staging get deployed?"
- "I found a vercel.json but no staging URL in CLAUDE.md. What's the staging URL?"
- "I see a React Native project but no TestFlight config. Do you use TestFlight for testing?"
- "I see docker-compose.yml for local dev. Is that the only local setup, or do you also use Minikube/local k8s?"

**For each question:**
1. Present the question clearly (scanner detected X, wondering about Y)
2. Accept free-text answer OR "skip / don't know"
3. Write the answer to the deployment knowledge file

After answering all questions, write the complete deployment knowledge base:

**Write `.claude/knowledge/shared/deployment.md`:**
```markdown
# Deployment Knowledge — {project_name}
<!-- Written by /calibrate | Updated: {date} | Re-run /calibrate rescan to refresh -->

## Environments

| Name | Type | Platform | URL | Health | Branch | Deploy Trigger |
|------|------|----------|-----|--------|--------|---------------|
| local | development | {local stack} | localhost:{ports} | {health paths} | — | manual |
{from scanner + user answers}

## Local Development Stack

{from CLAUDE.md + scanner}
Services: {list}
Start: {commands}
Simulators: {if mobile}

## CI Pipeline

Platform: {from scanner}
Config: {file path}
Triggers: {events}
Runs tests: {yes/no}
Deploys staging: {yes/no + branch}
Deploys preview: {yes/no + trigger}
Production deploy: {through team review process — not automated by /deploy}

## Deploy Targets (Staging & Preview Only)

| Environment | Platform | Deploy Command | URL | Credentials Needed |
|-------------|----------|---------------|-----|-------------------|
{from scanner + user answers}

## Mobile Testing Tracks

| Track | Platform | Tool | Internal Testers Only |
|-------|----------|------|-----------------------|
{from scanner: TestFlight internal / Google Play internal / Firebase App Distribution}

## Automated Routines

| Routine | Trigger | Action | Status |
|---------|---------|--------|--------|
{empty on first calibrate — /deploy fills this in as routines are created}

## Production Note

Production deployments go through the team's review process (PR → CI → merge → platform
auto-deploy on merge to main). /deploy never deploys to production — by design.
```

This file is the primary source of truth for `/deploy`, `/sre`, `/ci-fix`, and `/planning`.

### 4.5: Update CLAUDE.md

If the scan found information that should be in CLAUDE.md but isn't:
- Add missing Domain section content
- Add missing Key Architecture descriptions
- Add discovered commands or workflows
- **NEVER overwrite sections the user has already filled in**

Do not add, copy or rewrite the toolkit managed block
(`<!-- >>> claude-agents toolkit (DO NOT EDIT THIS BLOCK) >>> -->`). /calibrate's
Phase 0 adds it when missing and the SessionStart setup hook updates it on a
version change; a second writer here would duplicate it.

### 4.6: Configure Recommended Workflows

Document workflow chains in the project profile under "Recommended Workflows" so the
triage router and `/onboard` can reference them.

## Reminder

After adding MCP servers, always include in the result:
```
MCP servers added to .claude/settings.json. Restart Claude Code to activate them.
After restart, run /mcp to verify they're connected.
```
