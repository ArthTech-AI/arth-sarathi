# QA — Codex runtime

Resolve the requested scope: local/commit checks, full local suite, staging, production
read-only, browser/E2E, visual or iOS. Do not silently replace unavailable browser,
simulator or deployed-environment coverage with a local test pass. For a no-argument
request with no diff, report the empty scope and offer a full audit; noninteractive
runs must specify a scope. Work in the current session without automatic delegation.

Read `python3 <skill-directory>/scripts/runtime-context.py <project> --read`, then the
project's test commands, requirements and applicable QA configuration. Existing
CLAUDE.md, qa-manifest.yml, qa-config.json and project-specific agents/extensions can
supply domain checks; use their actual content without assuming a Claude runtime.
When enabled and authorized, retrieve scoped memory context. Missing tools or services
are coverage gaps, not passing checks.

For local checks, run the bundled deterministic helper:

`python3 <skill-directory>/scripts/verify.py run <project> --check '["python3","-m","unittest","discover"]'`

That command is an example: select the project's actual test/lint/build commands.
Repeat `--check` for multiple argv arrays, or use existing `.agents/arth-checks.json`
with `{"checks":[{"name":"unit","argv":["COMMAND","ARG"],"cwd":"."}]}`.
Do not create a placeholder success command or choose weaker checks merely to pass.
The helper records exit status and output and invalidates the receipt if checks
modify the code. It does not invent coverage or authorize shipping. If the sandbox
blocks receipt writes, run the authorized test commands directly and report their
results without claiming a stored receipt exists.

Use the four-layer strategy proportionally: existing baseline tests; focused scenarios
for changed behavior; useful boundary/property cases; then a coverage audit against
requirements. A QA-only request does not authorize source fixes. When fixes are part
of the task, rerun failed and affected checks after each change; stop automatic repair
after two unsuccessful attempts and report remaining failures. Avoid adding tests
that simply repeat implementation logic.

For staging/prod, use the explicitly selected target and credentials already available.
Production checks remain read-only. Browser/visual/iOS checks require their real tools
and actual inspected output. E2E generation is opt-in; do not generate or commit tests
under a review-only request. No deployment, GitHub posting or memory write-back follows
merely from a QA request.

Report scope, commands/results, uncovered requirements and one of passed, failed or
incomplete. A partial test pass with required checks unavailable is incomplete.
`verify.py status <project>` detects changed source since a local passing receipt;
its scope excludes ignored files and external service state, so describe those limits.

Runtime receipts are written to `.arth/codex/verification/`, outside Codex's protected
`.agents` configuration directory. Read the helper output before classifying a
receipt as unavailable.
