# Mechanical-suite flakiness — two sightings, 2026-09-19 (UTC-7)

Third independent observation of a cross-suite flake (per team lead: two
other agents traced it to a global glob over the shared system temp dir,
present in at least suites 71 and 74, reproduced under concurrent runs and
even on a quiet machine). This note records what *I* observed, on this
branch (`fix/provider-setup-live-probe`), independent of that investigation
— I did not chase the root cause myself.

## What I saw

Two isolated single-test failures, each in a *different* full
`tests/run.sh --mechanical` run (~2300+ tests), neither reproducing when the
affected suite was immediately re-run standalone:

1. **Suite 60** (`tests/suites/mechanical/60-provider-registry.sh`) — one
   test in the suite failed inside a full-mechanical run at commit `8eb8948`
   (the run right after the system-prompt-adherence admission gate landed).
   Re-running `tests/run.sh --suite 60` alone, four consecutive times
   immediately after, was clean every time (77-83/83 depending on how many
   T-cases existed at that commit).
2. **Suite 71** (`71-decisions-state-builder`) — one test failed inside a
   *different* full-mechanical run, same working tree, ~10 minutes later. I
   have never touched this suite or anything it exercises. Re-running
   `tests/run.sh --suite 71` alone was clean.

Both runs otherwise matched the expected baseline exactly: 27 pre-existing
worktree-symlink failures (suites 01/02/03/04/13/14/15/19, which fail from
any worktree because they assert symlinks resolve to `~/.claude-agents`) —
no other deviation.

## Conditions

- macOS (Darwin), running from a git worktree (`claude-agents-provider-fix`),
  not the main checkout.
- Both sightings occurred while running the *full* `--mechanical` battery
  (sequential across scenarios A/B/C); neither reproduced when the single
  affected suite was run in isolation immediately after.
- In at least one case I also had a live (non-test) background process
  hitting the real Fireworks API concurrently with the suite launch — noted
  in case it's relevant, though the second sighting (suite 71) had nothing
  else of mine running concurrently.
- I did not capture the exact failing assertion text for either sighting
  (the summary-only report format `tests/run.sh` writes doesn't include
  per-test failure detail unless you `grep` the live stdout at the moment it
  runs, and I only had the saved report afterward for the second sighting).

## Why this note exists

Never treat a single-run mechanical failure outside the known 27-item
baseline as a real regression without a standalone re-run to confirm — cited
here as three independent sightings (this one, plus the two team lead
mentions in suites 71/74) is what makes the shared-temp-dir defect class
undeniable rather than "probably just noise."
