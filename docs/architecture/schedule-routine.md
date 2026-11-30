# Schedule Routine Skill

## What

A guided, six-step interactive skill (`/schedule-routine`) that walks Claude Code power users through configuring a cloud-hosted scheduled routine on Anthropic infrastructure. The skill collects the routine name, target repository, a self-contained prompt, a trigger (cron / GitHub webhook / API call), and optional connector authorizations, then validates the configuration and guides the user through deployment — either via the Claude Code CLI or the web UI.

## Why

Claude Code launched cloud-hosted routines (announced in the tweet that drove this triage). The feature is production-ready, but the setup process has several non-obvious failure modes: prompts that rely on conversational context fail silently, the RemoteTrigger API has a known 500-error bug on management operations, and connector authorization requires a separate web UI step. A guided skill eliminates all three friction points by enforcing self-contained prompt rules, documenting the known API bug, and surfacing connector setup steps at the right moment.

## How

**Files changed:**
- `skills/schedule-routine/SKILL.md` — the full skill implementation (instructions for the Claude Code agent)
- `portable.manifest` — registration as `skill-dir skills/schedule-routine`
- `install.sh` — skill added to `guardrails` category in `get_category_items()`, `get_category_label()`, `get_category_desc()`, and `--help` text

**Data flow:**
1. User invokes `/schedule-routine` (or `--list` / `--delete <name>`)
2. Skill reads `.claude/.routine-draft.json` for resume state
3. Steps 1–6 collect config via `AskUserQuestion`
4. Step 6 validates the prompt for self-containedness, writes `.claude/.routine-prompt.tmp`, and runs `claude routines create` (or shows manual web UI steps if CLI is absent)
5. On success, draft and temp files are cleaned up; user is directed to `/monitor ci` for post-deployment monitoring

**Reference implementations used as patterns:**
- `skills/monitor/SKILL.md` — YAML frontmatter fields, subcommand structure (--list/--delete parallel to monitor stop), error-handling table, integration suggestions
- `skills/wizard/SKILL.md` — AskUserQuestion at every interactive step, state persistence in `.claude/` as JSON, numbered step progression with resume support

## Existing overlap

- `skills/monitor` — monitors local event streams to wake the agent. Different problem (local vs. cloud, reactive vs. scheduled). Not extended; referenced for post-deployment pairing advice.
- `skills/autopilot` — local autonomous work loop. Different infrastructure model entirely. Not extended; referenced only as inspiration for JSON state schema shape.

## Test plan

- Skill directory and SKILL.md exist at expected path
- All required YAML frontmatter fields present (`name`, `description`, `user-invocable`, `arguments`, `priority`, `trigger`)
- `arguments` field is regex-safe (no square brackets — known Claude Code SyntaxError vector)
- `skill-dir skills/schedule-routine` present in `portable.manifest`
- Skill present in `install.sh` guardrails `get_category_items()` echo
- guardrails label count updated (7 → 8 skills)
- guardrails description updated to include schedule-routine
- All three trigger types documented (cron, github_event, api)
- Known RemoteTrigger API bug (#43440) documented
- `--list` and `--delete` subcommands present
- `/monitor` integration referenced
- Draft state file (`.routine-draft.json`) documented

## Out of scope

- Implementing the Claude Code routine engine itself (it already exists on Anthropic infrastructure)
- Wrapping the RemoteTrigger API client (the 500 bug makes this unreliable; documenting it is safer)
- Modifying the Claude Code web UI or CLI
- Local scheduling or polling loops (that is `skills/monitor`)
- Multi-repo routine management (out of scope for v1)
