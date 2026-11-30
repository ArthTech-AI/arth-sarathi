# Precheck — Codex runtime

Establish the branch/base and include staged, unstaged and relevant untracked changes.
Use existing local refs for an accidental-revert check: inspect removed changes against
the accepted base and recently merged work. If a required base is unavailable, report
that coverage gap; do not silently use HEAD~1 as an equivalent comparison. A fetch
requires the task's normal network permissions.

Read the bundled context helper and project CI/test configuration. Select checks that
cover the changed components and required repository gates. Run them through:

`python3 <skill-directory>/scripts/verify.py run <project> --check '["COMMAND","ARG"]'`

Repeat `--check` for multiple commands or use an existing `.agents/arth-checks.json`.
The helper's receipt binds actual check results to HEAD, index and nonignored source.
It invalidates previous success at the start of a rerun; failed/missing/timed-out checks
and source changes cannot leave a valid passing receipt. Check `verify.py status
<project>` immediately before relying on the result. This receipt is local evidence,
not a tamper-proof security boundary or proof of unexecuted checks.

Report failures and missing coverage with the actual command output. Do not replace
failed checks with easier ones, preserve a stale pass marker, or fabricate a Claude
`.precheck-passed` marker. Fix and rerun when the user's task includes fixing failures.

If the user has already asked to commit/push/create or merge a PR, continue that
specified shipping sequence after checks pass. Otherwise return the precheck result;
invoking precheck alone does not authorize publishing. Stage only task-owned changes,
use the real author identity, verify PR head and CI before merge, and leave unrelated
working files intact. Do not bypass branch protection or delete a worktree in use.

Runtime receipts are written to `.arth/codex/verification/`, outside Codex's protected
`.agents` configuration directory. Read the helper output before classifying a
receipt as unavailable.
