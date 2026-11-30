# Shared knowledge graph

Use the same `.claude/knowledge/shared/*.md` inputs and
`.claude/knowledge/graph/graph.jsonl` output as Claude. The graph schema, scoring,
weights and source semantics are documented in `references/arth-source.md`.
The bundled helpers are the existing Arth graph implementation, not a parallel
Codex index. They require Bash and jq; the wrapper checks this on macOS too.

Run commands using script paths relative to this skill directory:

- Build: `python3 scripts/shared-knowledge.py graph-build PROJECT`
- Query: `python3 scripts/shared-knowledge.py graph-query PROJECT --query 'keywords'`
- Load source context: `python3 scripts/runtime-context.py PROJECT --read`

Query exit 3 means stale; rebuild only when writing the graph is in scope, otherwise
read source KB files directly. Error/empty output never proves no constraints.
Always compare relevant findings with their source. Changes to source knowledge use
the shared-knowledge read/write expected-hash protocol, followed by rebuild; preserve
both harnesses' access to the same data. Runtime sandbox permissions still apply to
shared stores outside the project. No graph command changes native hook trust.
