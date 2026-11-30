---
name: issue
description: "Create, close, list, and remind on GitHub issues. Usage: /issue <title>, /issue close #N, /issue list, /issue remind"
user-invocable: true
priority: 50
trigger: "create issue|open issue|close issue|github issue|file issue|list issues"
---

# GitHub Issue Skill

Create, manage, close, and remind on GitHub issues for the current repository.

Use `/issue` in Claude or `$issue` in Codex; interpret the text following either
invocation as the request. This workflow uses the GitHub CLI (`gh`) and does not
require a particular model, agent tool, hook, or session environment variable.

Resolve the repository with `gh repo view --json nameWithOwner --jq .nameWithOwner`
unless the user supplied a repository. Pass `--repo OWNER/REPO` on issue commands
so an issue number cannot accidentally target another repository. If `gh` is
missing or authentication fails, report the failed prerequisite and how to fix
it; do not infer an empty issue list from an error.

For list/status, prefer JSON output and summarize the returned issues. Find the
most recently created open milestone using `gh api --paginate
repos/OWNER/REPO/milestones?state=open`; honor an explicitly requested milestone.
When no open milestone exists, list open issues without a milestone filter.
An explicit request for all open issues also omits the milestone filter.

Keep list/status and local drafts read-only. A reminder needs a specified posting
destination; if none is given, show the reminder text in the conversation. For
create/close/update, use the user's existing authorization for that operation.
Before retrying an ambiguous failed write, inspect GitHub to avoid duplicate
issues or comments. Report partial success by issue rather than retrying the
entire batch.

Pass multiline issue bodies/comments through `--body-file` using an actual UTF-8
file (or stdin where supported). Preserve literal backticks, dollar signs and
newlines; do not interpolate user text into shell code. Apply assignee and
milestone flags only when resolved, and preserve explicitly requested values.

## Instructions

1. Parse the user's input for:
   - **Title**: The issue description (required)
   - **Assignee**: `--assign <username>` or inferred from context
   - **Milestone**: `--milestone "Name"` or default to attaching to the most recent open milestone if one exists

2. Generate a concise issue body with:
   - `## Task` — one-liner describing what needs to be done
   - `## Acceptance Criteria` — 2-5 checkbox items

3. Create the issue:
   ```bash
   gh issue create --repo OWNER/REPO --title "<title>" --body-file <body-file> --assignee <users>
   ```

4. If a milestone is specified or a default open milestone exists, attach it:
   ```bash
   gh issue edit <number> --milestone "<milestone name>"
   ```

5. Report the issue URL back to the user.

## Argument Patterns

| User Input | Action |
|-----------|--------|
| `/issue Fix login bug` | Create issue titled "Fix login bug", ask for assignee |
| `/issue Fix login bug --assign username` | Create + assign to username |
| `/issue Set up CI --milestone "Launch Prep"` | Create + attach to milestone |
| `/issue` (no args) | Ask user what the issue should be about |

## Multiple Issues

If the user provides multiple issues in one message (comma-separated or line-separated), create all of them in parallel.

Example: `/issue fix auth bug --assign user1, add dark mode --assign user2`
Creates 2 separate issues with appropriate assignees.

## Defaults

- If no milestone specified, check for open milestones and attach to the most recent one
- If no assignee specified and context is ambiguous, ask the user
- Always generate acceptance criteria checkboxes

---

## Close / Complete Issues

Close one or more issues when done.

| User Input | Action |
|-----------|--------|
| `/issue close #270` | Close issue #270 |
| `/issue close #262 #263 #265` | Close multiple issues |
| `/issue close all done` | List open milestone issues, ask which to close |
| `/issue done #270` | Alias for close |

Command:
```bash
gh issue close <number> --comment "Completed"
```

If the user provides a reason, include it in the close comment.

---

## List / Status

Show open issues, optionally filtered by milestone or assignee.

| User Input | Action |
|-----------|--------|
| `/issue list` | List all open issues in the current milestone |
| `/issue list <username>` | List open issues assigned to username |
| `/issue status` | Show milestone progress (X/Y done, days remaining) |

Commands:
```bash
# List open issues in milestone
gh issue list --milestone "<milestone>" --state open

# Milestone progress
gh api repos/{owner}/{repo}/milestones/<N> --jq '{title, open_issues, closed_issues, due_on}'
```

Format the output as a clean table for the user.

---

## Remind / Update

Post a reminder about open issues, or add a comment/update to an issue.

| User Input | Action |
|-----------|--------|
| `/issue remind` | Post current milestone status + open issues |
| `/issue remind <username>` | Reminder for one person's issues only |
| `/issue update #270 waiting on API key` | Add a comment to issue #270 |
| `/issue update #270 --title "New title"` | Update the issue title |

Update command:
```bash
# Add comment
gh issue comment <number> --repo OWNER/REPO --body-file <comment-file>

# Update title
gh issue edit <number> --title "<new title>"
```

---

## Command Summary

| Command | Action |
|---------|--------|
| `/issue <title>` | Create new issue |
| `/issue close #N` | Close issue |
| `/issue done #N` | Close issue (alias) |
| `/issue list` | List open milestone issues |
| `/issue list <person>` | List issues for one person |
| `/issue status` | Milestone progress summary |
| `/issue remind` | Post reminder |
| `/issue update #N <comment>` | Add comment to issue |

## Cost

Negligible — inline tools only (gh CLI for GitHub issue management). No agent spawns; cost dominated by GitHub API calls.
