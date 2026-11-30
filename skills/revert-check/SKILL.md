---
name: revert-check
description: "Detect accidental reverts of recently-merged PRs in the working tree before commit. Catches stale-buffer / bad-stash-pop scenarios that would silently undo landed bug fixes. Usage: /revert-check [--strict|--advisory]"
user-invocable: true
arguments: "[--strict|--advisory]"
priority: 60
trigger: "revert check|accidental revert|stale buffer|am i undoing|safe to commit|check before commit"
---

# /revert-check — Catch Accidental Reverts of Recently-Merged Work

A safety check that runs before commit. Detects when modifications to a file in the
working tree look like they undo work that was recently merged into main — typically
caused by stale editor buffers, bad `git stash pop` outcomes, or staging the wrong
copy of a file after a branch switch.

**Real failure mode this catches**: 12 files across 6 merged PRs once got staged in a
single session as accidental reverts (stale buffers post-stash-pop). Tests caught some,
but only after burning ~5 minutes of CI on every push. This skill catches it in seconds,
locally, before commit.

## Argument Parsing

| Input | Mode |
|-------|------|
| `/revert-check` | **advisory** (default) — warn, don't block. Exit 0 even on warnings. |
| `/revert-check --advisory` | Same as default. |
| `/revert-check --strict` | **strict** — exit 1 if any suspected revert found. Use in pre-commit hooks or CI. |

## When This Runs

- **Standalone**: invoke `/revert-check` to audit your current working tree
- **Chained from `/precheck`**: as Step 0, before mechanical tests
- **Chained from `/pr`**: as Step 0a, before `/qa` (saves QA's expensive cycle)
- **Chained from `/ship`**: as Step 0, before pre-flight (the no-QA path's only revert defense)
- **Chained from `/qa commit`**: as a pre-test gate after diff analysis

## Heuristic (v1)

For each modified file in the working tree (staged + unstaged), the skill asks:

> "Does my change to this file look like it's undoing recently merged work?"

Answered by combining three signals:

1. **Recency**: Was this file touched by a recent commit on the default branch (last 30 days)?
   `git log origin/main --since="30 days ago" -- <file>`
   (Don't use `--merges` — most projects squash-merge, which produces single non-merge commits.)
2. **Direction**: Is the working tree net-deleting lines vs `origin/main`?
   `git diff origin/main -- <file>` → count `+` vs `-` lines
3. **Magnitude**: Is the deletion non-trivial (>20 lines OR >30% of file)?

If all three → **suspected revert**. Surface the file with the suspected PR(s) and let
the human decide.

This is intentionally heuristic. False positives (genuine large refactors that delete
old code) are acceptable in advisory mode — the human reviews and dismisses. False
negatives (subtle reverts that don't hit the line-count threshold) fall through to
`/qa`'s test execution as the second line of defense.

## Execution

### Step 1: Identify changed files

```bash
# Staged + unstaged + (intentionally) tracked-and-modified working tree files.
# Skip untracked files (no baseline to compare against).
CHANGED=$(git diff --name-only HEAD; git diff --name-only --cached) | sort -u
# Filter to source files — skip lock files, generated artifacts, baselines that drift legitimately
FILTERED=$(echo "$CHANGED" | grep -Ev '\.(lock|lockb)$|package-lock\.json|yarn\.lock|pnpm-lock\.yaml|coverage\.xml|trend_history\.jsonl|\.pyc$|node_modules/')
```

If `FILTERED` is empty → exit 0, "No changed files to check."

### Step 2: Detect default branch (the comparison baseline)

```bash
# Try in order: explicit origin/HEAD, fall back to common names
DEFAULT=$(git symbolic-ref refs/remotes/origin/HEAD 2>/dev/null | sed 's@^refs/remotes/origin/@@')
[ -z "$DEFAULT" ] && DEFAULT=$(git branch -r | grep -E 'origin/(main|master|develop)$' | head -1 | sed 's@.*origin/@@')
[ -z "$DEFAULT" ] && DEFAULT="main"
git fetch origin "$DEFAULT" --quiet 2>/dev/null
BASE="origin/$DEFAULT"
```

### Step 3: Per-file heuristic

For each file in `FILTERED`:

```bash
# 3a — recent commits that touched this file (last 30 days, on default branch)
# NOTE: do NOT use --merges — squash-merge workflows produce single non-merge commits
# that look like "fix: ... (#NNN)". The --merges filter would silently miss them.
RECENT_COMMITS=$(git log "$BASE" --oneline --since="30 days ago" -- "$FILE" 2>/dev/null | head -5)
[ -z "$RECENT_COMMITS" ] && continue   # no recent activity → no signal, skip

# Extract PR numbers from commit subjects (works for both squash and merge styles)
PR_NUMBERS=$(echo "$RECENT_COMMITS" | grep -oE '#[0-9]+' | sort -u | tr '\n' ' ')

# 3b — net line delta of working tree vs default branch
ADDED=$(git diff "$BASE" -- "$FILE" | grep -cE '^\+[^+]' || echo 0)
DELETED=$(git diff "$BASE" -- "$FILE" | grep -cE '^-[^-]' || echo 0)
NET=$((DELETED - ADDED))

# 3c — file size (for percentage threshold)
SIZE=$(wc -l < "$FILE" 2>/dev/null || echo 0)

# Verdict thresholds
if [ "$NET" -gt 20 ] && [ "$DELETED" -gt $((ADDED * 2)) ]; then
  # >20 net deletions AND deletions are 2x+ additions → suspected revert
  REPORT_SUSPECTED "$FILE" "$RECENT_COMMITS" "$ADDED" "$DELETED" "$SIZE"
fi
```

### Step 4: Report

If no files flagged → print `✓ No suspected reverts. Working tree changes look like genuine new work.` and exit 0.

If files flagged → print a structured warning:

```
⚠ Suspected accidental reverts detected ({N} files)

│ File                                          │ Net Δ   │ Recent PRs touching this file               │
│───────────────────────────────────────────────│─────────│─────────────────────────────────────────────│
│ backend/app/services/transcript_analysis.py   │ -115    │ #550 fix(#548): retry logic for OpenAI      │
│                                               │         │ #538 fix: question repetition (#471, #475)  │
│ backend/tests/unit/test_transcript_analysis.py│ -178    │ #550, #538                                  │

What this means:
  Your working-tree changes net-delete N lines from files that recently
  received merged work. This may be a stale-buffer accidental revert
  (post-stash-pop, branch switch, or editor history restore).

Verify before committing:
  • git diff origin/{branch} -- <file>   → shows what you're removing
  • gh pr view <PR-number>              → shows what that PR added
  • If the diffs invert each other → discard with: git restore -- <file>
  • If the deletion is intentional (refactor) → re-run with --strict to
    document acknowledgment in your commit message

Bypass: re-run with --advisory (default) to proceed with warning, or
--strict to enforce blocking.
```

In **strict** mode → exit 1.
In **advisory** mode → exit 0 (warning only).

### Step 5: Self-cleanup

The skill writes no files and registers no watchers. Pure read-only audit.

## Composition with Other Skills

| Caller | Where it slots in | Mode |
|--------|------------------|------|
| `/precheck` | Step 0 (before mechanical tests) | strict — block local push |
| `/pr` | Step 0a (before `/qa` invocation) | advisory — show warning, let user decide |
| `/ship` | Step 0 (before pre-flight) | advisory — show warning, let user decide |
| `/qa commit` | After diff analysis (Step 2c), before agent spawn | advisory — annotate the QA report |

Skill callers should invoke with `Skill { skill: "revert-check", args: "--strict" }` or
`--advisory` based on their gate semantics.

## Limits & Known False Positives

This is a heuristic — it favors recall (catch real reverts) over precision (avoid all
false positives). Expected false-positive cases:

- **Genuine refactors** that legitimately delete code (e.g., removing dead code, replacing
  a class with a function, deleting a deprecated module). Acknowledge with `--advisory`
  and proceed.
- **Test consolidation** (removing redundant tests). Same — acknowledge and proceed.
- **Auto-generated files** (lockfiles, build artifacts). The filter in Step 1 should skip
  these, but report any that slip through and consider adding to the skip list.

False **negatives** (reverts that don't trip the heuristic):
- Single-line semantic reverts (e.g., `7.0` → `None` on a fallback score). Net delta is 0,
  so the heuristic misses it. `/qa`'s actual test execution remains the catch for this case.
- Reverts where lines are also added (e.g., revert + new feature). Deletion-to-addition
  ratio test will skip these.

## Rules

- **Read-only.** This skill never modifies files, branches, or refs.
- **Never block in advisory mode.** Always exit 0 unless `--strict` is set.
- **Surface the suspected PRs.** Don't just say "this looks like a revert" — show
  which merged PR(s) the file was touched by, so the human can verify.
- **Skip gracefully** when origin or default branch can't be detected (no internet,
  no remote, etc.) — exit 0 with a one-line "skipped: no remote baseline" message.
- **Keep the threshold honest.** If false-positive rate climbs, raise the threshold
  rather than lowering specificity. Heuristic skills earn trust by being right when
  they fire.

## Cost

Negligible — inline tools only (git log, git diff, bash heuristics). No agent spawns.
