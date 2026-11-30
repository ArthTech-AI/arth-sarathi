# Review PR — Codex runtime

Review the requested PR, branch comparison, or local changes. Focus on actionable
correctness, regression, security and domain-rule problems introduced by those
changes. Work in the current Codex session; do not spawn a reviewer or recursively
invoke the router.

Establish the review target before drawing conclusions:

- For an explicit PR, use available GitHub read tools for that repository's PR
  metadata and diff. Record its base/head identity. If remote access is unavailable,
  label the review incomplete rather than substituting an unrelated local diff.
- For a requested branch/base comparison, resolve the supplied refs to commits and
  inspect the merge-base diff. Treat ref names as data, not shell expressions.
- For local changes, inspect status and both staged/unstaged changes relative to
  HEAD. Include relevant untracked source/test files, identifying them as untracked.
  Report the reviewed HEAD and working-tree scope. Do not checkout, reset, stash,
  fetch or rewrite the worktree as a side effect of review.

Run the bundled context helper:
`python3 <skill-directory>/scripts/runtime-context.py <project-directory> --read`.
Use project decisions and conventions as potentially stale evidence, retaining
source paths. When remote memory is enabled and allowed, retrieve scoped
`compile_context` for the review task. Never expand a missing project scope into
a global query. Local-only requests skip remote memory and GitHub.

Inspect changed code with enough surrounding code and callers to establish the
actual behavior. For bug fixes, check whether the triggering case is covered and
whether adjacent behavior regresses. For features, compare behavior with the
accepted requirements or referenced plan. Do not require a bug/feature label to
make progress. Existing fix-scope or behavior-contract files may help, but verify
that they describe the reviewed change before relying on them.

Run focused, non-mutating checks when they can substantiate a finding. Report what
you actually ran and its result. If a test requires services, credentials or writes
unavailable in the review environment, identify that gap; do not claim it passed
or silently relax the sandbox. A failing test is a finding only after connecting
it to the reviewed change rather than an existing failure or missing dependency.
Do not edit source code, tests, configuration or knowledge during a review-only task.

Lead with concrete findings, ordered by impact. Each finding needs:

- Severity (P1 high impact, P2 normal priority, P3 minor; reserve P0 for an established
  unconditional release blocker).
- A changed file/line and the smallest relevant location.
- The triggering input or condition, resulting incorrect behavior, and why the
  change causes it. State uncertainty where evidence remains incomplete.

Avoid speculative bugs, style-only objections and findings already resolved by
surrounding code. If there are no supported findings, say so and name material
coverage limits; do not invent issues to fill a quota. Distinguish a clean review
from a complete test pass. Follow a requested structured output format; otherwise
finish with a short account of review scope and checks.

A review request does not itself authorize posting comments, submitting a GitHub
review, approving/merging a PR, or applying fixes. Present findings locally unless
the user explicitly asks for a particular external action. If later authorized to
publish, verify that the reviewed head is still current and preserve evidence;
inspect an ambiguous response before retrying a write. No memory write-back is
performed by this review-only workflow.

When launched with `arthai codex route --workflow review-pr`, routing identity and
execution reporting belong to the external adapter. Do not post a second router
outcome or interpret process completion as verified review quality.

Cost: local diff/context reads and focused checks; optional scoped GitHub/MCP reads.
