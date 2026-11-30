---
name: revert-check
description: Detect large accidental reversals of recently merged work before commit. Use before committing, or when a stale editor buffer or stash may have overwritten newer work.
---

# Revert check

Use the bundled read-only helper to inspect tracked staged and unstaged changes:

```sh
python3 <this-skill>/scripts/revert-check.py --repo <project-directory> [--strict|--advisory]
```

Resolve `<this-skill>` to this installed skill's absolute directory, and
`<project-directory>` to the actual Git project root. Do not substitute another
checkout's copy. The helper compares against an already-fetched `origin/HEAD` or `origin/main`,
`origin/master`, or `origin/develop`. It never fetches or changes refs. It skips
lockfiles and generated coverage/history files, and ignores untracked files because
they have no baseline.

The heuristic reports a suspicion only when a changed file was touched on the
default branch within 30 days, and the current change removes more than 20 net lines
with more than twice as many deletions as additions. It includes recent commits and
PR numbers when present. This is a warning signal, not proof of an accidental revert.

Default/advisory mode exits successfully even when it finds a suspicion. With
`--strict`, exit status 1 means at least one suspected revert; status 2 means the
helper could not inspect the repository. If there is no baseline, report that the
check was skipped. Do not claim a clean check after an error or skip. For each
finding, show the file and recent commits, inspect the diff and ask the user to
decide whether the deletion is intentional. Never restore, stage, commit, fetch, or
otherwise modify the project as part of this check.
