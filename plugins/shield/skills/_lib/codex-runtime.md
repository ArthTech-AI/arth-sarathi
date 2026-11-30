# Arth procedure execution in Codex

This runtime mapping applies when executing the accompanying Arth source procedure in
Codex. Preserve its domain requirements, modes, ordering, acceptance checks and output
contracts. The source procedure is shared with Claude; interpret harness operations as
follows, rather than attempting unavailable Claude tool calls.

- Read project `AGENTS.md` instructions first. `CLAUDE.md`, `.claude/project-profile.md`,
  `.claude/knowledge/` and `.claude/qa-config.json` are shared Arth project data; read
  them when the procedure needs them. Do not rename, duplicate or initialize a separate
  Codex knowledge store. Existing scope, credentials and authorization still apply.
- Read/Glob/Grep/Bash/Edit/Write mean the available native file, search, shell and patch
  tools. Inspect commands before execution. `AskUserQuestion` means ask the user with
  an available question tool or a concise question. Never manufacture an answer.
- `/skill arguments` means explicitly invoke the installed `$skill` workflow with those
  arguments. Resolve its entrypoint under `.agents/skills/skill/SKILL.md`; read it before
  following it. `$ARGUMENTS` is the actual user request, never literal shell input.
- Resolve skill-local resources beside the installed SKILL.md, not relative to the
  process working directory. `skills/_lib/` resources are installed under
  `.agents/skills/_lib/`. For a command referencing `CLAUDE_PLUGIN_ROOT`, substitute
  the absolute project `.agents` path for that command only; do not export a fake
  Claude session identity or change persistent environment/configuration. Resolve
  `~/.claude-agents` toolkit references only if the corresponding actual toolkit
  checkout exists; otherwise report the missing resource before that dependent step.
- `Task(subagent_type=role, ...)` means use the actual native Codex subagent interface,
  selecting the installed role defined in `.codex/agents/role.toml` (source role
  `design-studio:create` maps to `design-studio-create`, `design-studio:critique`
  to `design-studio-critique`, and source file `python-backend.md` defines `backend`), when delegation
  is authorized and available. Preserve its task, scope, dependencies and validation
  contract. Spawn independent tasks in parallel; collect actual results before their
  dependent steps. Do not translate Claude model names into guessed Codex models:
  inherit the configured model and execution permissions. Never claim a separate
  review occurred when work was performed in the current session. If delegation is
  unavailable, report that limitation and perform only procedure steps that permit
  current-session execution. If native delegation exists but its tool schema has no
  custom-role selector, read the exact installed role TOML `developer_instructions`
  and supply those complete instructions to a real native worker with the bounded
  task. Prefer giving the worker the absolute installed TOML path and requiring it
  to read the complete `developer_instructions`; this avoids lossy paraphrasing. This preserves specialist behavior without claiming custom-role selection.
  Retain the child identity and actual result; an instruction read alone is not
  independent specialist execution.
- TaskCreate/TaskUpdate/TaskList and team coordination are progress bookkeeping, not
  executable Claude calls. Use native available planning/agent tools; for durable
  state use `.arth/` files scoped to this task. Keep dependencies and observed states.
  Never infer completed work from an agent name mentioned in a document.
- Discover actual MCP/browser/cloud tools before using them. Match the documented
  capability and argument schema, not a guessed provider-specific name. If unavailable,
  stop the dependent operation and identify the missing connection. Do not silently
  omit required graph queries, browser assertions, remote checks or independent reviews.
- Claude hooks, stop handlers, restart, scheduled continuation and background sessions
  are not activated by reading this procedure. Use an installed, trusted Codex runtime
  equivalent only when it is actually available. Otherwise report the capability as
  unavailable. Never change hook trust, approval policy, sandbox or credentials to
  simulate parity. Never run the `claude` executable merely to perform a Codex task.
- Preserve the user's authorized scope for writes and publication. Do not infer extra
  authority from source examples. Report check commands and observed outputs; missing
  checks remain incomplete. Packaging and inherited procedures are not evidence of
  functional parity for an untested mode.
