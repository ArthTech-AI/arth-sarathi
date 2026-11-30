<!-- Backfilled 2026-05-30 from SKILL.md; maintainer review recommended. -->

# `deploy-announce` — architecture guide

## Overview

deploy-announce solves the problem of communicating merged features to internal teams without manual effort. It sits at the CI/CD boundary — after a PR is merged, the skill synthesizes commit metadata, file statistics, and PR context into a human-readable release summary and posts it to Discord. This is a synchronous, fire-and-forget operation with no persistent state. The skill is not a real-time monitor; instead, it is invoked explicitly (by human or webhook) once, after merge is confirmed.

## Data flow

```
User (or merge hook)
    |
    v
/deploy-announce <pr-number>
    |
    +---> gh pr view <pr-number>          → PR title, body, mergeCommit, files
    |
    +---> git tag -l 'v*' --sort=-v:refname   → version number
    |
    +---> git diff HEAD~1 --stat          → file count, insertions
    |
    v
Build announcement string
  (PR title/body → features → bullets → Security line → stats)
    |
    v
curl POST to Discord /channels/<id>/messages
    |
    v
Report: "Posted to #deployments" + preview
```

**File ownership:**
- Invocation: built-in /deploy-announce handler
- PR/git collection: gh CLI, git CLI (commands inlined in SKILL.md)
- Discord posting: curl (command inlined in SKILL.md)

## Component layout

```
skills/deploy-announce/
├── SKILL.md                     (executable specification; no separate impl files)
```

The skill has no implementation directory structure — all logic is expressed as CLI invocations in the SKILL.md.

## Key design decisions

### Decision: Inline CLI commands rather than a dedicated script

**Why:** Keeps the skill lightweight and readable. Execution is deterministic and easy to audit. No build step, no language runtime, no versioning complexity.

**Trade-offs:** Harder to unit test. Logic is procedural rather than composable. Changes require editing SKILL.md, which is also the spec.

### Decision: Hardcoded channel IDs instead of config file

**Why:** Minimizes dependencies and setup friction for internal use. Single source of truth in SKILL.md.

**Trade-offs:** Not portable across Discord servers. Promotes cannot be customer-facing without refactoring.

### Decision: Always post to #deployments, conditionally to #updates

**Why:** Ensures visibility of all deploys, reduces noise by reserving #updates for breaking changes only.

**Trade-offs:** No fine-grained channel selection per release type (alpha, beta, hotfix, etc.).

## Gotchas

- **Token location is hardcoded:** `~/discord-mcp/.env` must exist and contain `DISCORD_TOKEN=<token>`. No env var fallback. If the file is missing or token is wrong, the curl fails silently (or loudly, depending on curl flags).
- **Git assumptions:** The skill assumes HEAD is a commit after merge (not on a detached HEAD or partial merge state). `git diff HEAD~1 --stat` will fail or give unexpected results if HEAD~1 does not exist (e.g., on a new branch or first commit).
- **Version detection:** `git tag -l 'v*' --sort=-v:refname | head -1` returns the most recent tag matching `v*`. If no tags exist, this returns empty string, and the announcement will have a blank version.
- **PR metadata freshness:** `gh pr view` may lag behind GitHub's eventual consistency. If invoked immediately after merge, it might not yet show the merged state.
- **Discord message char limit:** The announcement is constructed to fit within Discord's 2000-character limit. Complex PRs with many files or long feature descriptions may be truncated or fail silently.

## Extension points

- **Multi-channel posting:** Parameterize `DEPLOYMENTS_CHANNEL_ID` and `UPDATES_CHANNEL_ID` in a config file, then select channels based on release tags or PR labels.
- **Custom formatting:** Add Discord embed formatting (title, description, fields, color) instead of plain text. Requires JSON construction instead of simple string interpolation.
- **Conditional summaries:** Use PR labels to decide whether to post, which channel to use, or how much detail to include.
- **Post-publish actions:** After curl succeeds, optionally post a reaction to the original PR, or update a Slack channel, or log to a database.

## Dependencies

**Required tools:**
- `gh` CLI with GitHub token configured
- `git` with access to the repository
- `curl` with network access to Discord API
- `grep`, `cut`, `tail`, `head` (standard Unix utilities)

**Environment:**
- `~/discord-mcp/.env` file containing `DISCORD_TOKEN=<bot-token>`
- Git repository with tags matching pattern `v*`
- Network access to github.com, discord.com

**Other skills/agents:**
- None — this skill does not spawn agents or call other skills.

**Called by:**
- Manual user invocation: `/deploy-announce <pr-number>`
- Future: merge webhook (not yet implemented)
