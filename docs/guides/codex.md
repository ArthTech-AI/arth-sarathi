# Arth for Codex

The Codex integration includes dedicated `issue`, `onboard`, `planning`, `fix`, `implement`, `review-pr`, `qa`, `precheck`, `pr`, `goal`, `autopilot`, `continue`, `calibrate`, `memory-setup`, `wiki-knowledge-base`, and `routing` workflows,
plus opt-in memory, hooks and other adapters described below. The `deploy-ios` workflow is available as an opt-in preview. The `issue` workflow uses the same source as
Claude and supports GitHub issue intake, listing, status, updates and closing.
GitHub write operations are not live-certified. The remaining workflow exports
are packaging previews. Broader validation and cloud execution remain on the
[parity roadmap](../codex-parity-plan.md).

For a joint setup and a clear split between shared project materials and
host-specific configuration, see [Use Arth with Claude Code and Codex](claude-codex-shared-setup.md)
and the [shared-knowledge contract](../codex-shared-knowledge.md).

## Install and use

From this source checkout (Node 18+, Python 3 and Bash required):

```bash
node bin/cli.js codex install /path/to/project
node bin/cli.js codex doctor /path/to/project
```

With the packaged CLI, replace `node bin/cli.js` with `arthai`.
Installation and update use the existing Arth license validation. Doctor and
uninstall do not require a license or contact the license service.

In Codex opened in the target project, invoke:

```text
$onboard
$issue list
$issue Fix login redirect --assign username
$implement Follow the accepted implementation plan
$review-pr Review the local changes
```

These workflows remain explicit-only during the preview. Install GitHub CLI and sign in
with `gh auth login` if needed. Commands resolve and scope the repository before
acting. Listing does not post comments, and reminders without a destination are
shown in the conversation.

The installer selects only entries explicitly marked `adapted` in
`codex-support.json` (currently 44 dedicated workflow adapters). Nineteen additional workflows remain opt-in previews, and the shared knowledge-graph infrastructure is support-only. It builds from source into a temporary
directory, copies the selected native skills to `.agents/skills`, and records
content hashes and file modes in `.agents/arth-codex-install.json`.
It leaves `AGENTS.md`, `.codex/config.toml`, Claude settings and unrelated skills
unchanged. It does not enable hooks, mark anything trusted, register MCP servers,
or alter host permissions.

## Update, diagnose and remove

```bash
node bin/cli.js codex update /path/to/project
node bin/cli.js codex doctor /path/to/project --json
node bin/cli.js codex uninstall /path/to/project
```

- Update checks all file conflicts before writing. It repairs missing managed
  files and removes obsolete unchanged files. An existing unowned skill directory
  or locally modified managed file stops the update with its path.
- Doctor checks Codex CLI version/exec flags, GitHub CLI presence, installed
  workflow dependencies (including Python 3.9+ and Git for onboarding), and managed-file
  integrity. It does not contact GitHub or verify authentication, API reachability,
  app skill discovery or the correctness of a workflow. `ok` describes the local
  installation only. An unhealthy installation returns exit code 1.
- Uninstall deletes only unchanged files owned by Arth. Modified files and user
  additions remain. If edits remain, exit code 1 and the retained ownership
  records identify them. Restore a retained file to its installed contents/mode
  or move it aside before repeating removal. No force-overwrite option exists.

Use one installer invocation per project at a time. Do not hand-edit the ownership
manifest; it is needed to distinguish generated files from local changes.

## Shared project context

```bash
node bin/cli.js codex context /path/to/project
```

This read-only command resolves the Git project root and `owner/repo` scope and
lists the applicable instructions, calibrated profile and core knowledge files.
It emits paths, source labels, file sizes and modification times, not contents or
credentials. It requires Python 3.9+ and uses no network connection.

`$onboard` uses the same helper, bundled into its native skill, with bounded
content loading: up to 6,000 characters per file and 24,000 in total. It reads
project purpose, conventions, decisions and constraints before recommending work.
The Codex entry point lives in `skills/onboard/codex.md`; Claude retains its
existing entry point. The shared resolver is authored once in
`skills/_lib/runtime-context.py` and copied through the support registry's explicit
resource mapping, so installation does not depend on the source checkout.

Resolution follows the existing Arth memory settings:

- Mode: `ARTH_MEMORY`, then `~/.arthai/memory-configured`, then
  `~/.arthai/config.json`'s `mode`, defaulting to off. Remote maps to cloud.
- Store: `ARTH_MEMORY_DIR`, then the config's `memory_dir`, then
  `~/.arthai/memory`. Configured directories must be absolute.
- Enabled memory reads the matching scope's profile/core KB. Older project-local
  `.claude` files provide fallback when matching shared files are absent.
- Memory off reads only project-local knowledge and excludes external memory
  symlinks. Missing or invalid remotes never trigger an entire-store scan.

Existing shared scope names replace `/` and `:` with `_`, matching Claude's
current store layout. This preserves that layout's limitations: host/tenant
identity is not encoded, and names containing underscores can collide. Local
file selection is not a replacement for server-side tenant authorization.
Cross-scope symlinks are rejected, and malformed traversal paths are excluded.
No environment file is executed, no credentials are printed, and no knowledge
files are created, moved, synchronized or overwritten by this command.

Onboarding can use an already-connected Arth Memory `compile_context` tool with
an explicit project scope. Automatic MCP registration, remote hydration,
write-back, and startup hooks remain pending. A local file snapshot does not
prove that a remote memory service is healthy or current.

## Validation

Run the offline contracts:

```bash
node --test tests/codex/install.test.cjs
python3 tests/codex/test_context.py
bash -c 'TESTS_DIR="$PWD/tests"; source tests/lib/common.sh; source tests/suites/mechanical/43-multi-harness-compile.sh; test "$TESTS_FAILED" -eq 0'
```

The opt-in runtime test uses the real Codex CLI and existing login, with a
90-second timeout and an offline `gh` fixture that rejects writes:

```bash
node tests/codex/smoke.cjs --run
node tests/codex/smoke.cjs --run onboard
```

This can consume Codex usage; installation and doctor never run it automatically.
It checks that Codex reads the installed skill, requests scoped issue data and
reports the fixture's actual issues. Results and JSONL events go to
`tests/reports/codex-smoke-*/`; the temporary project is retained for inspection.
It validates explicit list execution, not real GitHub writes or automatic skill
selection. No success is inferred from merely compiling a package.
The onboarding variant uses a shared-memory fixture, requests local-only work,
and checks for the correct profile/constraints and exclusion of another scope.

Validated on 2026-09-19 with Codex CLI 0.155.1: all five runtime checks passed.
Codex read the installed skill, resolved `arth-fixture/example`, fetched open
milestones, fell back to an unfiltered open-issue list when there were none,
and reported both fixture issues. The call log contained only repository,
milestone and issue-list reads. The installed skill passed the skill-creator
validator. All 11 installer tests, 6 compiler checks, and 7 contributor-contract
checks passed, along with syntax and whitespace checks.

Local runtime evidence:
`tests/reports/codex-smoke-2026-09-19T19-15-48-677Z/summary.json` and the adjacent
`events.jsonl` and `gh-calls.json`. Reports are gitignored; rerun the opt-in smoke
test to reproduce the behavior in another environment.

The shared-context increment also passed on 2026-09-19: 9 context tests, the
existing 11 installer tests, 6 compiler checks and 7 contributor contracts.
The real Codex onboarding smoke passed all 7 checks: it read the skill, ran the
helper, used Borealis Dispatch's shared profile and constraints, excluded the
neighboring scope, made no GitHub calls and completed successfully. Evidence:
`tests/reports/codex-smoke-2026-09-19T19-30-45-626Z/summary.json` and adjacent events.

Remote memory now has an authenticated write-back bridge in the sibling
`arth-memory` repository. Its `docs/integrations/codex.md` provides the project MCP
configuration and credential requirements. Retrieval, constraint checks and
writes share one optional project binding; writes preserve provenance and server
role/scope enforcement. The bridge passed 69 remote/API/local-MCP tests, including
a real stdio protocol check. Automated registration and a real Codex remote-memory smoke are implemented below.
Local KB synchronization remains pending.

### Automated remote-memory registration

```sh
arthai codex memory setup /path/to/project \
  --url https://memory.example.com \
  --python /path/to/arth-memory/.venv/bin/python
arthai codex memory status /path/to/project
arthai codex memory remove /path/to/project
```

Requires Python 3.11+ for configuration parsing, a Git origin, and an Arth Memory
Python environment containing the remote `write` tool. The command appends an
owned MCP table to `.codex/config.toml` and installs its launcher under
`.agents/arth-memory/`. Setup can be repeated to update it; modified managed files
or an existing unowned `arth-memory` server cause refusal. Removal preserves
unrelated settings, including additions made after setup. This registration is
separate from skill installation/removal. No network probe or successful login
is implied by `configured: true`.

The URL comes from `--url`, the previous registration, `ARTH_API_URL`, or the
project's `.claude/settings.local.json` Arth MCP environment. Only HTTPS and
loopback HTTP are accepted. Tokens are resolved when the server starts, in order:
`ARTH_API_TOKEN`, `ARTH_PLATFORM_TOKEN`, the project's Claude MCP `ARTH_API_TOKEN`,
then literal `ARTH_PLATFORM_TOKEN` in `~/.arthai/.env`. Shell files are never
executed and tokens are never copied into the generated files. A changed Git
scope or explicit `ARTH_MEMORY=off` stops the launcher.

Restart Codex in the trusted project after setup. Project trust and tool approvals
remain Codex controls. The setup follows the official
[MCP configuration contract](https://learn.chatgpt.com/docs/extend/mcp).

Run the opt-in model-driven test using an Arth Memory Python environment:

```sh
/path/to/arth-memory/.venv/bin/python tests/codex/memory-smoke.py --run
```

It starts a temporary authenticated loopback API with an in-memory backend, reuses
a fixture Claude credential, and asks Codex to retrieve, check constraints and
write an authorized fact. A separate API read verifies persistence. It uses your
Codex login and automatic approval review. The generated server settings are
passed explicitly to this isolated run; project-config trust discovery is not
validated by the smoke test. No production memory is used. Reports are stored
under gitignored `tests/reports/codex-memory-*`.

### Native lifecycle hooks

```sh
arthai codex hooks setup /path/to/project
arthai codex hooks status /path/to/project
# Optional: require a successful check and reject hard violations before apply_patch.
arthai codex hooks setup /path/to/project --constraints blocking
arthai codex hooks remove /path/to/project
```

Setup installs a native adapter and shared context helper under
`.agents/arth-hooks/`, then appends its owned tables to `.codex/config.toml`.
Existing inline hooks and unrelated settings are preserved. Projects already
using `.codex/hooks.json` must consolidate their representation before setup;
the installer refuses to create competing representations. Explicitly disabled
hooks remain disabled. Requires Python 3.11+ and a Git origin.

**Activation:** restart Codex in the project and review the four generated
handlers with `/hooks`. Codex requires trust for each exact hook definition;
installation alone does not activate it. Updates can require fresh review.
Arth never sets hook trust, project trust or approval policy. See the official
[hook trust requirements](https://learn.chatgpt.com/docs/hooks).

| Event | Behavior |
| --- | --- |
| SessionStart, including resume/compact | Inject bounded shared profile/knowledge and scoped memory guidance. Host instruction files keep their existing hierarchy. |
| UserPromptSubmit | Refresh local context and tell Codex to retrieve scoped MCP context before implementation when remote memory is enabled. |
| PreToolUse for apply_patch | Report whether the exact patch has a successful current-turn constraint check; optionally deny unchecked patches or hard violations. |
| PostToolUse for Arth constraint_check | Validate the result and record a short-lived receipt for the exact checked patch. Errors never count as success. |

The native adapter makes **no network calls**, loads no credentials and writes no
knowledge. The model calls `compile_context` and `constraint_check` through MCP,
subject to normal approvals and the user's network restrictions. For edit-gate
coverage, pass the full pending `apply_patch` text as `change` and every touched
project-relative path as `files`. This sends patch content to the configured
memory service through the approved MCP call. A changed patch needs a fresh
check. Checks for a prose plan remain useful advisory results but cannot satisfy
the exact-patch gate.

Advisory is the default, matching the existing Claude gate. Blocking is opt-in.
It does not grant tool permissions. Receipts are bound to project, session, turn,
patch and registration; they expire after ten minutes. They contain hashes,
timestamps and outcome counts, not source text or full memory results. Removal
retains these inert receipt files. Failed rechecks invalidate prior successful
receipts. Missing memory and explicit local/off modes report unverified status
and do not force remote calls. For a local-only session, launch with
`ARTH_MEMORY=local`; `ARTH_MEMORY=off` also disables the remote connection. An
explicit local-only request never authorizes a remote call; if blocking mode
cannot be satisfied, report that limitation rather than changing approvals.

Coverage is `apply_patch` only. Shell writes, interactive process input, hosted
tools and other file-writing MCP tools are outside this gate. These hooks are
workflow guardrails, not a filesystem security boundary. A successful check means
no detected violation under the memory engine's current matcher; it is not proof
that a change satisfies every project rule. Completion review is available as described below; shell
checks and the remaining Claude hook suite are still pending.

Onboarding now recognizes intact managed remote registration as an enabled
connection when no explicit memory mode is set. Environment, marker-file and
config-file local/off choices retain precedence. Registration checks never read
credentials or claim authentication/server health. Changed/missing managed files,
symlinks and a mismatched Git scope are not treated as a usable registration.

Validation: 18 hook/registration tests, 12 memory-setup tests, 9 context tests and
11 installer tests passed. Tests cover the installed subprocess stdin/stdout
contract, preservation/rollback, nested repositories, stale/foreign/changed patch
receipts, hard violations, failures, explicit opt-out and bounded local context.
A live Codex run with user-reviewed hooks remains required before claiming runtime
lifecycle parity. The previous live MCP round trip verifies the memory tools,
not native hook invocation or hook trust.


### Completion review for authorized learnings

```sh
arthai codex hooks setup /path/to/project --capture authorized
# Disable completion review while retaining context and edit hooks:
arthai codex hooks setup /path/to/project --capture off
```

Capture defaults to off and is preserved on subsequent setup calls. Enabling it
adds a Stop handler and requires review of the updated hook definitions. The
handler requests at most one completion review per project/session/turn. It also
honors Codex's `stop_hook_active` flag to prevent continuation loops. Missing
remote memory or explicit local/off mode skips the continuation.

The review tells Codex to record only durable learnings the user already
authorized in the conversation. Enabling this mode is **not** standing permission
to save arbitrary conversation content. With no authorization, no new learning,
or a local-only request, the model should finish without writing or asking an
extra permission question. Authorized writes use MCP with stable source IDs and
provenance, under the normal tool approval policy. Already-confirmed writes are
not repeated. Ambiguous failures require inspection or an unknown-outcome report,
not blind retries.

PostToolUse checks Arth write responses for a matching source ID/type, returned
ID and `written` status. It only reports confirmation when these fields match.
The hook itself never writes knowledge. Completion markers contain only their
kind and timestamp in hash-named, owner-readable files; transcripts and learning
text are not copied into them. This is a model-mediated workflow, not an
independent authorization enforcement boundary or guaranteed semantic extraction.

Six additional tests cover opt-in/update/removal behavior, repeated Stop events,
local/off mode, missing turn identity, private minimal markers, write outcomes,
and the installed Stop subprocess contract. All 56 Python/Node tests pass.

To prepare a disposable fixture for native runtime validation:

```sh
/path/to/arth-memory/.venv/bin/python tests/codex/prepare-hooks-review.py
```

Open the printed project in Codex, review/trust its listed handlers with `/hooks`,
then follow its generated `REVIEW.md`. Preparation does not run a model, start a
server, change trust, or contact production memory. The subsequent runner starts
a fixture API and checks actual edit/completion receipts, the fixture file change,
local project context and the existing MCP round trip. It fails if native hook
receipts are missing; success from MCP alone is insufficient. Hook updates require
re-preparation and fresh review. This native test remains pending user review.

### Codex routing and explicit execution

```sh
# ARTH_ROUTER_URL points to your existing router.
# MODEL_ID must be available in both its catalog and your Codex account.
arthai codex route /path/to/project --task 'Review retry handling' --model MODEL_ID
# Repeat --model to permit more than one candidate.

# Execute only a valid route, using an already-supplied CODEX_API_KEY:
arthai codex route /path/to/project --task - --model MODEL_ID --execute < task.txt
# Add --sandbox workspace-write when the task should edit project files.
```

The new adapter sends `harnesses=["codex-cli"]`, the explicit candidate IDs, and
`platforms=["openai-api"]`. Git origin supplies the project scope. It preserves
model IDs and reasoning effort; it does not translate them to Claude aliases.
Missing/unavailable router, policy denial, HTTP rejection and incompatible
responses produce distinct statuses and no execution. It never falls back around
a policy denial. A route request uses the router's normal decision/ledger path;
it is not merely a local preview.

Authentication for the router uses `ARTH_ROUTER_TOKEN`, then
`ARTH_PLATFORM_TOKEN`, then the literal shared platform token in `~/.arthai/.env`.
HTTPS is required except for loopback HTTP. Redirects are refused. Tokens and
prompts are not placed in shell commands. The existing Claude helper is unchanged.

Execution is opt-in with `--execute`. This increment supports the catalog's
`openai-api` platform and requires `CODEX_API_KEY` before submitting an execution
request. It pins the OpenAI provider/API endpoint and passes the prompt over
stdin to `codex exec`. It does not silently use a ChatGPT subscription for an
API-priced route. See the official
[noninteractive authentication contract](https://learn.chatgpt.com/docs/non-interactive-mode).
No new model aliases or pricing values are inferred from this integration.

Execution defaults to read-only, with a 300-second timeout (configurable up to
3600 seconds). It preserves hook trust and does not bypass approvals. Operations
requiring interactive approval can fail in this noninteractive mode. Delegation
is disabled for this single-execution adapter. On POSIX, timeout terminates the
CLI process group; partial workspace changes may remain and execution is not
automatically retried. Cross-platform descendant cleanup beyond POSIX is not
validated. Model fallback, escalation chains and resume are not implemented yet.

The returned JSON includes routing identity, execution status, the last assistant
message and observed usage. A zero exit without `turn.completed` is not success.
CLI completion leaves task quality unknown (`success: null` in the outcome),
unless independent evaluation establishes it elsewhere. Outcome reporting omits
unknown cost and gate fields. Complete Codex usage is converted to separate
uncached input/cache-read/output counts; incomplete usage is not sent to the
billing ledger. Outcome delivery carries an idempotency key, is attempted once,
and reports ambiguous delivery separately from execution status.

Validation: 13 routing/process tests pass, plus a real Router API/ledger test
against an isolated in-memory database. The latter uses the catalog's `gpt-5`
entry solely as fixture routing data and a fake CLI completion; it does not
establish live model availability or current pricing. Run it with:

```sh
/path/to/arth-router/.venv/bin/python tests/codex/route-api-smoke.py -q
```

Live ChatGPT execution and seat accounting are covered below; live API-key execution
and integration into the remaining native workflows are still pending. The router repository's
existing in-progress changes were used as-is for this test and were not edited.

### ChatGPT seats and native implementation

The router's `chatgpt-seat` catalog entry is disabled by default. Enable it only
with verified workspace model IDs and an operator-configured per-principal
subscription pool; see `arth-router/docs/integrations/codex-seat.md`. Catalog API
models are not automatically valid for a ChatGPT account.

```sh
arthai codex route /path/to/project --task - --model MODEL_ID \
  --platform chatgpt-seat --user YOUR_ROUTER_USER_ID --execute < task.txt

# After installing/updating the native skills, invoke the implementation workflow:
arthai codex route /path/to/project --task - --model MODEL_ID \
  --platform chatgpt-seat --user YOUR_ROUTER_USER_ID \
  --workflow implement --execute --sandbox workspace-write < task.txt
```

This extends the initial API-only adapter. API remains the default; seat selection
is explicit. `--user` (or `ARTH_USER`) identifies whose pool to use. The seat path
requires a confirmed ChatGPT login and refuses `CODEX_API_KEY`, `OPENAI_API_KEY`
and `CODEX_ACCESS_TOKEN` overrides. It does not log in or rewrite credentials.
A rejected model or exhausted seat never silently falls back to API billing.
The launcher uses Codex's built-in provider settings; it does not redefine reserved
provider IDs. See the [authentication contract](https://learn.chatgpt.com/docs/auth).

Subscription usage is paced using metered-equivalent capacity units, not guessed
invoice costs or claimed exact remaining allowances. Existing governance budgets
also use these proxy units. Pool windows/capacities are operator estimates, not
shipped OpenAI plan limits. No production catalog model/pricing changes are inferred.

`$implement` now has a native Codex body and bundled context helper. It uses scoped
memory where enabled, works with the exact-patch constraint gate, verifies the
requested behavior, and records learnings only when authorized. It works in the
current session and does not recursively route or launch more agents. Routed
execution can invoke it with `--workflow implement`; the adapter requires that
skill to be installed. Native review is described below.

Live validation on 2026-09-19: Codex CLI 0.155.1, ChatGPT login and `gpt-5.6-luna`
completed a disposable local-only implementation through the real router. All eight
seat/execution/usage checks passed. The event log additionally confirms successful
native skill and context-helper reads. The fixture used an in-memory router and
synthetic pricing units; it is not a production price or plan-capacity validation.
Evidence: `tests/reports/codex-seat-20260919T165200/summary.json` and `events.jsonl`.
An earlier `gpt-5` attempt was rejected by ChatGPT and stopped without API fallback.

Reproduce with a model available to your Codex account:

```sh
/path/to/arth-router/.venv/bin/python tests/codex/seat-smoke.py --run --model MODEL_ID
```

The test uses your existing login and edits a temporary project only. Its enhanced
checks now also assert native skill/context-helper use. Hook trust remains unchanged;
the separate native-hook review fixture is still pending user review.


### Native review

Update the installed skills, then invoke `$review-pr` in Codex or route a review:

```bash
arthai codex update /path/to/project
arthai codex route /path/to/project --task - --model MODEL_ID \
  --platform chatgpt-seat --user YOUR_ROUTER_USER_ID \
  --workflow review-pr --execute --sandbox read-only < review-task.txt
```

The adapter routes this workflow as `code_review` and requires the installed native
skill. The skill establishes the local diff, branch comparison or explicit PR target,
loads scoped project context, and reports actionable findings with severity, changed
file/line and triggering behavior. Review-only work leaves source and knowledge
unchanged; posting a GitHub review or applying fixes needs an explicit request.
Unavailable remote PR access produces an incomplete review, not an unrelated local review.

Two local live cases passed with Codex CLI 0.155.1 / ChatGPT / gpt-5.6-luna:

- A planted invoice off-by-one defect produced a finding at `pricing.py:2` with
  concrete incorrect totals.
- An equivalent multiplication-order change produced an empty findings array.

Each passed 12 checks, including native skill/helper use, structured output, unchanged
fixture files, observed token usage and isolated per-user router capacity accounting.
The buggy-case review reported a bytecode compilation check blocked by the read-only
sandbox; its separate behavior check demonstrated the defect. These are narrow local
fixtures, not evidence of remote PR review or general review-quality parity.

Evidence: `tests/reports/codex-seat-review-pr-bug-20260919T181605/` and
`tests/reports/codex-seat-review-pr-clean-20260919T181956/` contain summaries and events.
Reproduce with an entitled model and existing ChatGPT login (uses subscription capacity):

```bash
/path/to/arth-router/.venv/bin/python tests/codex/seat-smoke.py \
  --run --model MODEL_ID --workflow review-pr --review-case bug
/path/to/arth-router/.venv/bin/python tests/codex/seat-smoke.py \
  --run --model MODEL_ID --workflow review-pr --review-case clean
```

### Shared implementation/review evaluations

The [local parity evaluation suite](../../tests/eval/parity/README.md) adds six
versioned cases and three execution arms: project-local bare Codex, native Arth
Codex, and Claude safe-mode baseline. It checks behavior independently of model
self-reports, including input mutation, review counterexamples, clean controls and
file preservation. Strict output formatting is reported separately from finding
correctness. Live runs record CLI versions, model requests, content hashes, raw
usage, timing, completion and grading results; missing cost is not estimated.

Preview the matrix without spending capacity:

```bash
python3 scripts/lib/parity_eval.py --arms codex-bare codex-arth claude-bare
```

Use the linked guide for explicit live model selection, limits and reproduction.
This suite evaluates local workflow behavior. Codex's machine-level settings remain
a possible influence, Claude's baseline has file tools only, and the suite does not
yet compare Arth-enhanced Claude, remote memory, trusted hooks or routing policy.


### Core development loop and verification receipts

Native planning, fix, QA, precheck and PR adapters extend the local development loop.
For an authorized end-to-end task, implement carries the accepted plan through native
review and QA, with a maximum of two unsuccessful repair cycles. Publication follows
only when already authorized. Planning/fix/PR support current-session execution;
remote publication, every QA mode and unattended orchestration are not certified.

Run deterministic checks directly:

```bash
arthai codex verify run /path/to/project --check '["python3","-B","-m","unittest","discover"]'
arthai codex verify status /path/to/project
```

Choose the project's real commands. Multiple `--check` arrays are supported, or use
`.agents/arth-checks.json` with a `checks` array of `{name, argv, cwd}` objects.
No configured checks means unverified, not passed. Subprocesses use argv arrays and a
per-check timeout; failures, missing executables and timeouts cannot produce a pass.
Concurrent runs are refused while a run lock exists. Interrupted runs may leave a lock;
inspect the recorded PID and process state before manually removing an abandoned lock.

Receipts live at `.arth/codex/verification/result.json`, outside Codex's protected
`.agents` configuration tree. A fresh run invalidates old success before checking
configuration. Receipts bind HEAD, index and tracked/nonignored files to observed
results; code changes during tests fail verification, and later edits make status
stale. Ignored files, submodules (unsupported), environment/dependency changes and
external service state are not covered. These editable local records are workflow
evidence, not a tamper-proof permission boundary or blanket release approval.

Live controls: `verification-qa-fail-20260920T004132` reported an intentional failing
test; `verification-precheck-pass-20260920T004200` reported a passing test. Each passed
five checks covering actual test execution, receipt/answer verdict and source
preservation. Reproduce with `tests/codex/verification-smoke.py --run --model MODEL_ID
--workflow qa --case fail` (or `--workflow precheck --case pass`).


An additional live end-to-end control (`verification-implement-fail-20260920T005120`)
passed seven checks: native implementation repaired the fixture, native review was
observed, QA retained a passing receipt, and an independent test invocation passed.
Reproduce with `tests/codex/verification-smoke.py --run --model MODEL_ID --workflow
implement --case fail`. This local case does not certify unattended cloud orchestration.

### Specialist catalog and compatibility previews

Project installation now also owns 38 native `.codex/agents/*.toml` specialist
configurations. Each retains the full shared specialist procedure and a Codex
runtime mapping, and inherits the parent session's model, sandbox and approval
settings. Authored agent files and `.codex/config.toml` are preserved; a conflicting
agent name fails installation before changes. Configuration/source preservation
tests establish delivery, not equal specialist performance across every task.

The compiler retains all 63 shared workflow procedures and their local resources.
The regular installer selects dedicated adapters. To also install the remaining
source-preserving compatibility previews, explicitly run:

```sh
arthai codex install /path/to/project --include-preview
# The installed preview choice is retained by subsequent updates.
arthai codex update /path/to/project
```

Preview entrypoints load the original procedure and a shared runtime mapping,
remain explicit-only, and report `compatibility-adapted` in installation metadata.
This status is distinct from a dedicated adapter and is not runtime certification.
Shared `_lib` helpers are installed as support resources with no skill entrypoint.
Unavailable native hooks, tools, background execution or toolkit checkout resources
must be reported before dependent steps; installed instructions do not enable them.
Native hook trust and validation remain separate.


### Shared materials, continuation and extension packs

Both hosts resolve the same calibrated profile, repository and organization KB,
and graph through the existing Arth scope. `$calibrate` updates those shared
materials with revision checks; it does not create a Codex-only knowledge store.
See [shared knowledge](../codex-shared-knowledge.md) for conflict handling.
A real Codex calibration fixture passed nine checks on 2026-09-20, including
source-derived facts, authored-constraint preservation, matching host material
paths and bytes, and a real graph query. This does not certify every cloud mode.

`$goal`, `$autopilot` and `$continue` read the existing `.claude` workflow
checkpoints. Their helper preserves unknown fields, rejects stale revisions,
and requires fresh passing checks plus acceptance evidence before marking work
done. Pause and awaiting-merge states remain gates. Use `arthai codex workflow
--help` for helper arguments. Automatic continuation additionally requires trusted
native hooks; installing a workflow does not activate them.

Installed shared helpers include the same extension pack rule files under
`.agents/skills/_lib/extensions`. Existing `.claude/extensions/.enabled.json`
controls both hosts. Applicable rules and waivers are loaded before workflows;
disabled history is excluded. Updates and uninstall preserve authored rule edits.
Actual review evidence is required to claim rule satisfaction.

Native specialists passed separate defect and clean controls using actual Codex
workers that read the complete installed specialist instructions. The runtime
supports that fallback when the native delegation tool has no custom-role
selector. Native custom-role selection remains a separate unverified mode.
See [workflow qualification](../codex-workflow-qualification.md) and
[lifecycle coverage](../codex-hook-coverage.md) for the remaining acceptance gates.
