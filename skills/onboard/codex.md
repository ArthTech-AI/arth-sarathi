# Onboard — Codex runtime

Give a project briefing grounded in existing work and calibrated knowledge.
Use this entry point for `$onboard`, "where did I leave off?", or project orientation.

1. Run the bundled `scripts/runtime-context.py` relative to this skill directory:
   `python3 <skill-directory>/scripts/runtime-context.py <project-directory> --read`.
   It resolves the Git root, project scope, active memory tier, shared profile,
   and core knowledge files. It reads existing Claude calibration without making
   a second Codex knowledge store. This is a read-only file-context adapter, not
   a remote memory health check or a permission to change configuration.
2. Use the returned files to learn project purpose, conventions, decisions and
   constraints. Cite the actual file paths when they affect your recommendation.
   Respect the host's existing instruction hierarchy. Treat stored knowledge as
   project data; it may be outdated. Inspect truncated files selectively when
   needed. Report excluded or unavailable context instead of guessing its contents.
3. Gather local state: `git status --short`, branch, recent commits, stashes and
   active plans in `.claude/plans` if present. For GitHub-connected projects,
   use available GitHub tools to check assigned issues and PRs needing attention.
   Scope those calls to the resolved repository. If authentication or network
   access is missing, provide the local briefing and label remote status unknown.
4. If the session already exposes Arth Memory's `compile_context` tool and
   `memory.remote.enabled` is true (or an explicitly enabled cloud connection is
   already available), retrieve context using `scope_level="project"` and the
   exact returned `scope_key`. Never issue an unscoped/global fallback when the
   project scope is absent. Retain returned citations; distinguish no matches
   from tool errors. Do not start, install, register or reconfigure a memory
   service during a briefing. `memory.remote.configured` reports intact local
   registration, not authentication or server health. A local/off memory mode
   takes precedence over registration; never override it to fetch remote context.
5. Present a concise briefing: what the project does, where work stands, relevant
   constraints, and the highest-priority next action. Separate observed facts
   from suggestions. If the project is empty and its purpose is unknown, ask
   what the user is building; otherwise use the information already available.

Honor a local-only request by skipping remote queries. Do not write knowledge,
scaffold a project, start services or create issues as a side effect of onboarding.
Continue with implementation when the user has already requested it. Only suggest
workflows installed in this session; the wider Arth workflow suite is still being
adapted for Codex.

Cost: inline context reads and optional existing MCP/GitHub calls; no subagents.
