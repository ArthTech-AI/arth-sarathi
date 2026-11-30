# Render the shared knowledge graph

Read `references/arth-source.md` and preserve Mermaid/DOT, output path, no-ingest and
push/auto modes. Run the installed `kb-diagram.sh` from the actual project with
`ARTH_HARNESS=codex-cli`; its sibling graph resources are bundled. Use the same
`.claude/knowledge/shared` and graph as Claude. Check actual renderer exit status and
inspect generated output; a missing Graphviz binary leaves DOT source, not an SVG.
Preserve authored outputs and shared knowledge.

For --push, configured Codex MCP names come from the actual CODEX_HOME/config.toml
and project .codex/config.toml. Configuration is only discovery: inspect the current
host's exposed tools before claiming connectivity or authentication. The Python Pencil
adapter prepares batch_design operations; it does not call MCP or publish anything.
Treat its output as a prepared draft. Review node labels and intended document, invoke
only the actual available diagramming tools within the user's requested push scope,
then verify returned document identity and content. Do not substitute Claude CLI calls,
forge tool names, or call a generated script a successful push. If tools are absent,
retain the local render and prepared operations and report the precise unavailable step.
