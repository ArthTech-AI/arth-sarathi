# Use Arth with Claude Code and Codex

Arth keeps project knowledge in one canonical project scope so Claude Code and
Codex can use the same profile, knowledge base, graph, and configured Arth memory.
Each host has its own native adapter and host-specific configuration. The combined
setup command installs approved Arth categories for both hosts in one operation;
it does not make host-specific MCP or hook trust interchangeable.

## Install each host

Install Claude Code using the [Claude getting-started guide](../../GETTING-STARTED.md).
To install the same approved categories for both hosts, use:

```bash
arthai setup --both --claude-categories core,development /path/to/project
```

The command reports Claude and Codex separately; treat a partial result as incomplete.
Codex installs matching native categories and adapted skills/agents. Preview adapters
are excluded unless explicitly opted into with `--include-preview`. To also write
Arth's native Codex lifecycle hook configuration, add `--codex-hooks`:

```bash
arthai setup --both --claude-categories core,development /path/to/project --codex-hooks
```

This copies the managed hook runtime and registers its definitions in
`.codex/config.toml`; it does not trust or activate them. Restart Codex in the
project and review the exact definitions through `/hooks`. A `review-required`
status means the native trust step is still pending. To check the Codex
installation independently, use:

```bash
arthai codex doctor /path/to/project
```

Claude hooks without a Codex counterpart are reported as gaps. `--codex-hooks`
installs Arth's Codex lifecycle adapter, but hook behavior is not equivalent for
every Claude hook. Review the reported gaps and trust the native definitions
separately before calling hook parity validated.

During calibration, user-approved project-specific custom agents and skills can also
be created for both hosts from one portable instruction draft:

```bash
arthai project-artifacts create /path/to/project /path/to/artifacts.json
```

The draft contains `agents` and/or `skills` arrays with `name`, `description`, and
host-neutral `instructions`. Existing files are preserved and reported as conflicts.

For a source checkout, use `node bin/cli.js codex install` and
`node bin/cli.js codex doctor`. In Codex, install and invoke the supported
workflows as described in the [Codex guide](codex.md). In Claude Code, use the
installed slash-command workflows. Host-specific MCP, agent, skill, and hook
setup remains separate; only configure capabilities supported by that host.

## Shared project materials

Both hosts resolve the same canonical project profile and core knowledge files:

| Material | Canonical project path |
|---|---|
| Calibrated profile | `.claude/project-profile.md` |
| Core knowledge | `.claude/knowledge/shared/{conventions,domain,patterns,decisions,vocabulary}.md` |
| Other durable KB | Top-level Markdown files in `.claude/knowledge/shared/` (for example `deployment.md`, `critical-rules.md`, and `best-practices.md`) |
| Shared learning log | `.claude/knowledge/shared/completion-failures.jsonl` |
| Derived knowledge graph | `.claude/knowledge/graph/graph.jsonl` |

The `.claude` directory name is retained for compatibility; Codex does not keep
a second profile or knowledge graph. Codex `$calibrate` reads and updates the
same shared profile and core knowledge paths as Claude `/calibrate`. Graph build
and query use the same Arth knowledge-graph implementation and source files.
The graph is a derived local index: rebuild it after shared knowledge changes.

The context resolver exposes these shared files to both hosts within its 24K
character context bound. The completion-failure log is append-only. A shared file
being present does not mean every workflow reads it; confirm that the workflow
actually loads the material it needs. See the [shared-knowledge contract](../codex-shared-knowledge.md)
for safe concurrent edits, graph operations, and known limits.

## Arth Memory and scope

When configured, both hosts use the same Arth Memory mode, store, project scope,
and organization knowledge exports. The project scope comes from its Git origin;
without a usable project scope, do not assume remote material belongs to that
project. Memory `off` uses eligible local project files only and does not permit
remote reads or writes.

Local material parity is not proof of remote synchronization. Hydration, push,
authentication, service health, and organization replica freshness must each be
confirmed by their actual workflow or service result. Neither host should report
remote memory as synchronized merely because its configuration or local files
exist. Follow the host-specific [Codex memory/setup instructions](codex.md) and
the Claude `memory-setup` workflow for their respective registrations.

## Verify a handoff

After calibrating or updating shared knowledge in either host:

1. Read the profile and the relevant knowledge files through that host's workflow.
2. Run the shared graph build, then query it for a known rule and check the result
   against its source file.
3. Open the same project in the other host and confirm it resolves the same paths
   and content. Do not treat a matching path alone as proof that remote memory is
   current.
4. Confirm that each host's own skills, agents, MCP connections, and hooks are
   installed and available. Trust native Codex hooks only through Codex's review
   flow; installing them does not enable trust.

The detailed [Codex guide](codex.md) and
[shared-knowledge guide](../codex-shared-knowledge.md) document current support
and validation boundaries. Some Codex workflows remain previews, and a successful
local handoff does not establish full Claude/Codex workflow or model-quality parity.
