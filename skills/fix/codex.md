# Fix — Codex runtime

Reproduce the reported failure or establish its triggering path from concrete evidence.
Read scoped context with the bundled runtime-context.py and inspect the relevant
callers, tests and recent changes. Separate environment/setup failures from regressions
introduced by the code. If reproducing would mutate production, use a local fixture
or describe the missing evidence rather than performing an unauthorized operation.

Make the smallest cohesive root-cause fix, preserving behavior outside the request.
Honor existing behavior contracts, project extensions and scoped constraints. When
remote memory is enabled and available, retrieve scoped context and run constraint_check
against the exact pending patch and touched paths before applying it. Changed patches
need a fresh check; service errors do not count as approval.

Run a meaningful regression check that distinguishes the broken behavior from the fix,
then the relevant existing checks. Use bundled verify.py for durable local check
receipts when writable. Do not call a file edit or a successful CLI exit a verified fix.
For incomplete evidence, say which case remains unverified. After two unsuccessful
automatic repair cycles, report the blocker and preserve diagnostic evidence.

Review the final diff and carry remaining acceptance checks into QA. Continue shipping
only within the user's existing authorization; do not post GitHub comments, commit
unrelated files or write durable memory solely because this skill ran. Work in the
current Codex session without recursive routing or automatic delegation.
