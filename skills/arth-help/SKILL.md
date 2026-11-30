---
name: arth-help
description: "Answer questions about installing, using, trusting and removing Arth, from the docs bundled with the plugin only — cites the page, says when the docs do not cover it, and makes no network call. Usage: /arth-help <question>"
user-invocable: true
arguments: "<question>"
priority: 60
trigger: "arth help|help with arth|how do i uninstall arth|what does arth send|what runs on my machine|arth docs"
---

# /arth-help — answers from the bundled docs

Answers a user's question about Arth (Arth Sarathi, Arth Intelligence, Arth
Decisions) using **only** the launch docs that ship inside this plugin, in
`arth-help-docs/`. These are the same pages as the docs site and the public
repositories' `docs/` folders, byte for byte (suite 110 checks it).

**Rules (all mandatory):**

- **Grounded only.** Every fact in the answer comes from a bundled page. Do not
  answer from memory, from the code, or from general knowledge about Claude
  Code. If the pages do not say it, say so (Step 4).
- **No network.** Never use WebFetch, WebSearch, `curl`, `wget`, `gh` or any
  MCP tool for this skill. Read local files only.
- **Cite the page** for every answer: its title and its docs-site address
  (from `INDEX.txt`), with the section anchor when there is one.
- **Copy commands verbatim** from the page, in a fenced block. Never invent a
  flag, path or command, and never "fix" one.
- **Do not run anything** the answer describes. Show it; the user runs it. For
  anything that deletes data (`--purge-data`, `docker volume rm`, `rm -rf`),
  also repeat the page's warning.
- **Never ask for or display a key.**

## Step 1: Find the bundled docs

```bash
HELP_DIR=""
for d in "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/commands/arth-help-docs" \
         ".claude/skills/arth-help/arth-help-docs" \
         "$HOME/.claude-agents/skills/arth-help/arth-help-docs" \
         "$(git rev-parse --show-toplevel 2>/dev/null)/skills/arth-help/arth-help-docs"; do
  [ -n "$d" ] && [ -f "$d/INDEX.txt" ] && { HELP_DIR="$d"; break; }
done
echo "HELP_DIR=${HELP_DIR:-none}"
```

If `HELP_DIR=none`, tell the user: "The Arth docs are not bundled with this
install, so I can't answer from them. The same pages are at
https://getarth.ai/docs/, and you can ask on the Arth Sarathi repository's
issues page." Then stop. Do not fall back to memory.

## Step 2: Get the question

The question is the text after `/arth-help`. If there is none, read
`$HELP_DIR/INDEX.txt` and ask with AskUserQuestion:

> **What do you want to know about Arth?**
>
> 1. **Install and run a first fix**
> 2. **What it runs and sends from my machine**
> 3. **Set up or read the dashboard**
> 4. **Upgrade or uninstall**

Use the choice (or the text the user types instead) as the question.

## Step 3: Find the answer

1. Read `$HELP_DIR/INDEX.txt`. It lists every page: file, title, docs-site
   address and what it covers.
2. Pick the one or two pages that cover the question, and read them in full
   with the Read tool. To find a term across pages, use Grep on `$HELP_DIR`.
3. Answer in a few sentences, in the page's own words where you can, with the
   commands from the page. Keep the page's order of steps.
4. End with the source line:

   `Source: <Page title>, <docs-site address>#<anchor>`

   The anchor is the section heading in lower case, punctuation removed,
   spaces replaced with `-` (for example "Step 3: Remove the dashboard's
   settings from Claude Code" becomes `#step-3-remove-the-dashboards-settings-from-claude-code`).

## Step 4: When the docs do not cover it

If no page answers the question, or answers only part of it, say exactly which
part the docs do not cover, for example:

> The Arth docs don't cover running the dashboard on Windows.

Then point to what they do cover nearby (one line, with its source), and give
the issues link from `INDEX.txt` so the user can ask the maintainers. If the
question is about using Arth with a team (shared servers, org-wide memory,
budgets, governance), give the `Teams:` line from `INDEX.txt` verbatim. Never
fill the gap with a guess.

## Cost

Negligible: local file reads and at most one AskUserQuestion. No agent spawns,
no network.
