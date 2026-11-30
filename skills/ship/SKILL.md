---
name: ship
description: Use when the user wants to commit, push, and create a PR in one command. Shortcut for the full ship workflow — stages, commits, pushes, and opens a GitHub PR.
user-invocable: true
arguments: "<message>"
priority: 45
verifier-hints: '{"input":["branch"],"output":["commit","PR"],"checks":["commit-exists"]}'
---

# /ship — Commit, Push, and PR in One Step

One command to go from uncommitted changes to an open PR.

## Argument Parsing

- `/ship` — auto-generate commit message from diff
- `/ship <message>` — use the provided text as the commit message

**Name-only invocation is deliberate**: this skill has no `trigger` on purpose. Saying
"ship it" in prose routes to `/pr` (the QA'd path) by design — `/ship` runs only when
invoked by name.

## Workflow

### Step 0: Revert-check (advisory)

Before anything else, invoke the `/revert-check` skill in **advisory** mode:

1. Invoke `Skill { skill: "revert-check", args: "--advisory" }`
2. **If it passes** — continue silently to Step 1 (~2s, read-only, no output needed)
3. **If it reports suspected reverts** — surface the table and ask the user whether to
   proceed or abort — same semantics as `/pr` Step 0a

/ship is the only shipping path with no QA, so this is its single line of defense against
stale-buffer / bad-stash-pop reverts going straight from working tree to public PR. The
happy path stays zero-prompt — the question fires only on a suspected revert.

### Step 1: Pre-flight checks

1. Run `git status` and `git diff --stat` to see what changed
2. If on `main` branch — **STOP**. Tell the user to create a feature branch first. Never push to main.
3. **Toolkit precheck gate** — if `tests/run.sh` exists (toolkit-shaped project), require a
   fresh `.claude/.precheck-passed` marker — same validity rule the triage router enforces
   for `/pr`: the marker's commit must equal `git rev-parse --short HEAD` and its timestamp
   must be less than 30 minutes old. Missing or stale → **STOP**:
   ```
   ⛔ PRECHECK REQUIRED. Run /precheck before /ship on toolkit projects.
   ```
   Projects without `tests/run.sh` (customer projects) are unaffected — no tests are ever
   run inside /ship.
4. If working tree is clean (nothing to commit) — skip to Step 3 (push + PR)

### Step 2: Stage and commit

1. Stage relevant files — never stage `.env`, `.env.local`, credentials, `coverage.xml`, or large binaries
2. If the user provided a `<message>`, use it as the commit message
3. If no message provided, generate one from the diff:
   - Read `git diff --staged` and `git log --oneline -5` for style
   - Write a concise commit message (1-2 sentences) focused on the "why"
   - End with `Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>`
4. **Show the generated commit message before committing** — print it as the message of
   record (it also appears in the final report). Visibility, not a gate: do NOT ask for
   confirmation.
5. Create the commit

### Step 3: Push

1. **Sync with default branch before pushing** — avoids "push rejected, please pull" cycles
   and keeps the PR rebased on latest:
   ```bash
   git fetch origin
   DEFAULT_BRANCH=$(git symbolic-ref refs/remotes/origin/HEAD 2>/dev/null | sed 's@^refs/remotes/origin/@@')
   DEFAULT_BRANCH=${DEFAULT_BRANCH:-main}
   git rebase "origin/$DEFAULT_BRANCH" || {
     echo "✗ Rebase conflicts against origin/$DEFAULT_BRANCH"
     echo "  Resolve conflicts, then: git rebase --continue && re-run /ship"
     echo "  Or abort: git rebase --abort"
     exit 1
   }
   ```
   Fail loudly on conflicts — do not auto-resolve. The user should see the divergence
   before the PR opens against a base they didn't expect.
2. Push to remote: `git push -u origin <current-branch>` (use `--force-with-lease` if the
   rebase rewrote history that was previously pushed)
3. If push fails (e.g., no upstream), set upstream and retry

### Step 4: Create PR

1. Check if a PR already exists for this branch: `gh pr view --json url 2>/dev/null`
2. If PR exists — show the URL, done
3. If no PR — create one with `gh pr create`:
   - Title: concise, under 70 chars, from commit message or diff summary
   - Body format:
     ```
     ## Summary
     - <1-3 bullet points>

     ## Test plan
     - [ ] <what to verify>

     🤖 Generated with [Claude Code](https://claude.com/claude-code)
     ```
4. Return the PR URL

### Step 5: Final report

End every run with this fixed block. Re-fetch the PR URL via `gh pr view --json url` (a
free self-check that the PR really exists), and compare the staged-file count against
`git diff --stat HEAD~1`:

```
✓ Shipped
  Commit: {commit subject — as shown before the commit ran}
  Files:  {N} staged
  Branch: {branch}
  PR:     {URL — re-fetched via gh pr view --json url}

⚠ No local tests were run — CI is your only gate.
  Watch: /monitor ci or gh pr checks --watch
```

The CI advisory line always prints — /ship never runs local tests, so CI is its only
safety net. No watcher is registered and no prompt is added; the line composes with the
user's own CI-watching habits.

## What this skill does NOT do

- Does NOT run QA/lint/tests (use `/pr` if you want QA before PR). The toolkit precheck
  *marker check* (Step 1.3) is gate parity with `/pr`, not a test run inside /ship
- Does NOT merge the PR
- Does NOT deploy

## Error Handling

- **Rebase conflicts (Step 3)**: stop and show the resolve/abort instructions — never
  auto-resolve. The user resolves, then `git rebase --continue` and re-runs `/ship`
- **Pre-commit hook failure**: Fix the issue, re-stage, create a NEW commit (never amend)
- **No GitHub CLI**: Tell the user to install `gh` and authenticate

## Cost

Negligible — inline tools only (git commands, gh CLI). No agent spawns.
/revert-check (Step 0) is a linked read-only skill, ~2s, cost borne there.
