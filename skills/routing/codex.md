# Task routing and SPEED score

Use `$routing` when the user asks where a task belongs or wants a consistent
toolkit-versus-built-in recommendation. This workflow scores intent; it does not
automatically launch a workflow or delegate work.

## Find available Arth workflows

Inspect `.agents/skills/*/SKILL.md` and `.codex/agents/*.toml` in the current project.
Use the names and descriptions that are actually installed. Do not assume a workflow
exists because it appears in a generic Arth list. Codex does not have Claude's
`/skills` command or triage-router hook; this skill supplies the manual route.

## SPEED rubric

Score one point for each yes:

| Axis | Question |
|---|---|
| Scope | Does the task span three or more files or steps? |
| Project | Does it need repository instructions or project-specific context? |
| Expertise | Does it need a specialist domain such as QA, SRE, design, or architecture? |
| Effort | Is it a multi-turn workflow such as planning, PR review, or deployment? |
| Dollars | Could a lower-cost model handle it while meeting the quality bar? |

- **0–1:** use a built-in Codex capability directly.
- **2+:** use an installed Arth skill or native Codex agent that matches the task.
- **3+ and multi-layer:** start with `$planning`, then use `$implement` if installed.
- **3+ and risky:** inspect the relevant native agent and project safety rules, then
  present the recommended sequence before consequential actions.

When the user supplied a task, show the score by axis and recommend one concrete
installed route. Invoke it only if the user asked you to perform the task; otherwise
give the route and let them choose. If nothing installed fits, state that and recommend
the closest built-in workflow. Do not claim a Claude specialist was spawned.
