# PR — Codex runtime

Resolve the intended repository, base branch and current task-owned changes before
preparing a pull request. Use scoped project context from the bundled runtime-context.py
and repository contribution/PR-template requirements. Preserve unrelated local work;
use an isolated branch/worktree when necessary. Do not commit directly to a protected
base or stage credentials, runtime receipts or unrelated files.

Review the diff against the actual base, check for accidental reverts, and run the
required local checks. The bundled verify.py can run explicit command arrays or read
`.agents/arth-checks.json`. A previous receipt is usable only if `status` still reports
passed and its checks cover the final change; source changes require rerunning affected
checks. A local pass is not a substitute for required remote CI.

Creating a PR authorizes the necessary task-scoped commit, push and PR creation.
If the request is draft-only or local-only, respect that boundary. Use the user's
configured author identity. Use argument arrays and a body file for multiline GitHub
content. Search for an existing PR for the same repository/head before creating one;
update it instead of duplicating it. Describe the final behavior, validation and limits,
using the repository template. Do not claim whole-product parity from a preview change.

Read CI and review state for the current PR head. If checks fail, inspect the failures,
fix those introduced by this work and rerun. Distinguish unrelated baseline/environment
failures, but do not bypass required checks. If the branch is behind, incorporate the
base safely and wait for checks on the updated head. Inspect the remote result before
retrying an ambiguous push/create/edit operation.

Merge only when the user has authorized merging, all required gates pass and the
reviewed head is still current. Use a head-bound merge (for GitHub CLI,
`gh pr merge NUMBER --squash --match-head-commit SHA` when squash is permitted by the
repository). Do not use admin bypass or assume auto-merge is enabled. Verify merged
state before reporting completion. Leave active worktrees and unrelated branches intact;
cleanup is not a reason to discard user work.
