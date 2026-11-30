# Planning — Codex runtime

Read scoped project context using the bundled runtime-context.py, then inspect the
relevant code, accepted requirements and architecture/behavior contracts. Consult
project extension packs and agent definitions as domain guidance when relevant;
do not launch Claude tooling or assume substituted agents have executed.

Produce an implementation plan that names the behavior to deliver, affected components,
ordered dependencies, meaningful acceptance checks, migration/rollback needs and
unresolved decisions. Separate evidence from assumptions. For an existing project,
start from current architecture and preserve unrelated behavior; for greenfield work,
make required setup and first runnable slice explicit. Resolve routine implementation
choices rather than turning each into a permission question.

For full/spec/architecture requests, cover interfaces, data flow, domain constraints
and failure behavior before implementation sequencing. For a small bug or scoped change,
keep the plan proportional. Shared decisions from memory are scoped evidence that may
be stale, not authority to expand the user's request.

When the user wants a durable plan, write it to the project's established plan location
or `.arth/plans/` if none exists, including source paths and acceptance criteria.
Do not overwrite a different plan or write shared memory without authorization.
A planning-only request does not authorize implementation or GitHub publication.
When implementation is already requested, continue with the native implement workflow
and carry the plan's acceptance checks through review and QA in the current session.
