---
name: deploy-announce
description: "Post release summary to Discord after a merge. Reads git log, PR, and changed files to generate the announcement. Usage: /deploy-announce <pr-number>"
user-invocable: true
arguments: "<pr-number>"
priority: 60
---

# /deploy-announce — Post Release Summary to Discord

After a PR is merged, generate and post a release summary to the Discord #deployments channel.

## Prerequisites

- Discord bot token in `~/discord-mcp/.env` as `DISCORD_TOKEN`
- Bot must be in the target server with message send permissions

## Discord Config

| Setting | Value |
|---------|-------|
| Guild | LibAiServer (1467406044270428173) |
| #deployments | 1472108976509292696 |
| #updates | 1472191674204688550 |
| #claude-ops | 1472112174410502237 |

## Execution

### 1. Get PR and release info

```bash
# Get PR details
gh pr view <pr-number> --json title,body,mergedAt,mergeCommit,files

# Get version from latest tag
git tag -l 'v*' --sort=-v:refname | head -1

# Get diff stats
git diff HEAD~1 --stat | tail -1
```

### 2. Generate summary

Build the announcement from PR data:

```
## claude-agents <version> shipped — PR #<number> merged

<For each major feature in the PR title/body, create a bold section header>
<Under each, list 3-5 bullet points of what changed>

<If red team or security findings were fixed, add a Security line>

<file count> files | <insertions> insertions | <PR URL>
```

Keep it concise — Discord messages have a 2000 char limit.

### 3. Post to Discord

```bash
DISCORD_TOKEN=$(grep DISCORD_TOKEN ~/discord-mcp/.env | cut -d= -f2)

curl -s -X POST "https://discord.com/api/v10/channels/1472108976509292696/messages" \
  -H "Authorization: Bot $DISCORD_TOKEN" \
  -H "Content-Type: application/json" \
  -d "{\"content\": \"$SUMMARY\"}"
```

### 4. Confirm

Report: "Posted to #deployments" with a preview of what was sent.

## Argument Patterns

| Input | Action |
|-------|--------|
| `/deploy-announce 129` | Generate summary from PR #129, post to #deployments |
| `/deploy-announce` (no args) | Find the most recently merged PR, use that |

## Channel Selection

- **#deployments** — always (primary target for release announcements)
- **#updates** — only for major releases (new features, breaking changes)
- **#claude-ops** — never (that's for bot commands, not announcements)

## Cost

Negligible — inline tools only (gh CLI, git log, curl to Discord). No agent spawns.
