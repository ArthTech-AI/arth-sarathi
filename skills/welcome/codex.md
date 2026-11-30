# Welcome — role-aware front door

Use this workflow when the user invokes `$welcome`, opens with a greeting or a
broad request, or asks what they can do. It gives non-engineers a short menu of
outcomes and routes the selected intent into the installed workflow suite.

## Resolve role and shared context

1. Resolve the actual project root and read scoped shared context before making
   project-specific claims:

   ```sh
   python3 <this-skill>/scripts/runtime-context.py <project-root> --harness codex-cli --read
   ```

   Use the returned `project_root`, `scope_key`, `memory.mode`, `files` and
   `warnings`. The helper reads the shared `.claude/project-profile.md` and
   `.claude/knowledge/shared/` material, and includes scoped organization exports
   only when shared memory is enabled and configured. Honor `ARTH_MEMORY=off`.
   Do not read a neighboring repository, query an unscoped organization store,
   or imply that remote memory was checked; the helper reports remote health as
   not checked. Use relevant returned content as context for routing, not as a
   reason to expose internal implementation details in the menu.

2. Read `<project_root>/.claude/.claude-agents.conf` if it exists. Use its
   `USER_ROLE="..."` value when present. Otherwise infer a role only from the
   explicit repository signals described in the shared `skills/welcome/SKILL.md`:
   `gtm-expert` without QA suggests founder/PM/marketer; design-studio without
   backend suggests designer; a complete agent set suggests engineer. These are
   weak signals. If they are absent or ambiguous, ask one short question with
   these choices: Product Manager, Founder, Designer, Marketer, Operations,
   Engineer. Treat a typed answer as a role too.

3. When the user identifies a role, persist it in the project’s existing
   `.claude/.claude-agents.conf` as `USER_ROLE="pm|founder|designer|marketer|ops|engineer"`.
   Preserve every other setting and comment. If the file is absent, create only
   this project-scoped config with the role line. Do not write a role to global
   Codex configuration or shared organization memory.

## Present the menu

Show at most four or five choices and ask at most one question before acting.
Use plain outcome language; do not mention agents, hooks, skills, symlinks,
models, or cost tiers. Keep “Something else” available. If the user's message
already states a specific task, skip the menu and route it directly.

- **Product Manager:** Plan a feature; Check project status; Create or review
  an issue; Something else.
- **Founder:** Plan a feature or strategy; Check project status; Review
  positioning or go-to-market; Something else.
- **Designer:** Design thinking session; Get a design critique; Plan a UI
  feature; Something else.
- **Marketer:** Create a launch strategy; Analyze positioning; Plan content or
  campaign; Something else.
- **Operations:** Check project status; Triage open issues; Review recent
  changes; Something else.
- **Engineer or unknown:** continue with `$onboard` rather than showing the
  non-engineer menu.

## Route the choice

Use explicit Codex skill invocation (`$skill`) for a workflow that is installed
in this session. Describe the next action plainly and let the user provide any
missing task details.

| Choice | Route |
| --- | --- |
| Plan a feature, strategy, or UI feature | Ask for the feature and brief, then `$planning`; include founder GTM considerations when asked. |
| Check project status or review recent changes | `$onboard` for the local project briefing. Label GitHub or deployment status unknown unless an available connected tool actually checked it. |
| Create or review an issue | `$issue` with the requested operation. |
| Something else | Let the user describe the goal, then use normal intent routing. |
| Design thinking or critique | Continue a focused design discussion in the current session. Invoke a design workflow only if one is installed and callable here; otherwise state that limitation and help directly. |
| Positioning, launch, or content strategy | Develop the requested GTM work in the current session using the shared project and scoped organization context. Do not claim an unavailable specialist was started. |
| Triage open issues | Use an available GitHub issue tool or `gh` only when available and authenticated; otherwise say remote issue data is unavailable and offer local alternatives. |
| Engineer or unknown role | `$onboard`. |

After completing the routed action, offer a short follow-up: share the result,
revise a section, or choose another task. Do not claim the selected route ran
when it only proposed a next step. Never automatically invoke an external
workflow or take a write action beyond saving the explicitly provided role.

## Limits

Codex has no Claude `AskUserQuestion` selector or Claude agent-spawn behavior.
Ask conversationally and perform specialist work inline unless this session
exposes a suitable callable capability. The shared Claude role config remains
the source of truth, while Codex's project and organization grounding comes
from the scoped runtime-context resolver.
