---
name: explore
description: Quickly find and explain files, symbols, and code paths in the current repository. Read-only.
---

# Explore the codebase

Use the user's query as the search question. Stay in the current repository, read
only relevant files, and return a concise answer with exact file paths and line
references where available. Keep the response under 500 words and include:

- **Found:** relevant files or symbols
- **Summary:** the direct answer, grounded in inspected source
- **Snippets:** only when the user asks for code excerpts

For a file or symbol lookup, prefer bounded searches such as `rg --files` and
`rg -n --glob '<relevant extensions>' '<query>' .`, then read the matching ranges.
For an architecture question, follow only the call paths needed to answer it.
Respect repository instructions and scoped project knowledge when they apply. State
when evidence is missing; do not invent paths, behavior, or certainty.

This workflow is read-only. Do not patch files, run tests, delegate recursively, or
access the network. Codex keeps the user's selected model and reasoning settings;
do not claim Claude's Haiku model or promise a particular cost. If the runtime
provides an independent worker and delegation materially helps, use the installed
`explore-light` agent instructions from `.codex/agents/explore-light.toml`; otherwise
answer from the current session without claiming that a worker ran.
