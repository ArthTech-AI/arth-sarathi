# Implement — Codex runtime

Use the requested feature or accepted plan as the scope. Arth adds shared context,
constraint checks and traceable learnings to implementation in the current Codex
session. Do not start another Codex process or route recursively from this skill.

Read the bundled `scripts/runtime-context.py` output for the project:
`python3 <skill-directory>/scripts/runtime-context.py <project-directory> --read`.
Use the shared profile, decisions and conventions; cite relevant sources. Host
instructions retain their normal hierarchy. Existing `.claude/plans` may contain
the accepted plan; inspect the relevant plan when the user references it, without
assuming every old plan is current.

When `memory.remote.enabled` is true and Arth Memory tools are available, call
`compile_context` for the task with the exact returned project scope. Keep its
citations. Honor local-only requests and explicit local/off memory settings.
An unavailable service means remote context is unknown; it does not erase local
knowledge or authorize a global-scope fallback.

Inspect the affected code and the existing test commands. Work in small changes
that deliver the accepted behavior. Before `apply_patch`, use the available Arth
`constraint_check` with the exact pending patch as `change` and all touched
project-relative paths in `files` when remote checks are enabled and authorized.
This permits the optional native edit gate to recognize the result. A changed
patch needs a new check. Review actual violations and their provenance; errors
are unverified checks. Preserve the configured gate and approval policy.

Run the focused checks that demonstrate the requested behavior, then any required
repository checks. Report the resulting behavior, what was verified, and material
limits. A successful process exit alone is not proof that acceptance criteria pass.
If the user authorized durable memory recording, save only new supported learnings
through Arth's existing `write` tool with project-qualified source IDs and evidence.
Avoid duplicate writes; inspect an ambiguous outcome before retrying.

If launched by `arthai codex route --workflow implement`, the external adapter
already selected this process's model/platform and reports execution usage.
Do not reroute it or report a second router outcome from this skill. Model selection
does not expand permission to deploy, publish or contact others.

Cost: local context and verification commands; optional scoped MCP reads/writes.


For an authorized end-to-end development task, carry the accepted plan through the
installed native review-pr and QA workflows in this session. Review the final diff,
resolve supported findings within scope, then run the project's independent acceptance
checks using QA's bundled verify.py. Code changes after a passing receipt require
fresh checks. Allow at most two unsuccessful repair cycles before reporting the
remaining failure; do not reinterpret an incomplete review or missing QA coverage as
success. Continue to the native PR workflow only when publishing is already authorized.
Implementation-only requests retain their original scope.
