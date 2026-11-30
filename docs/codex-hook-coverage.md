# Native Codex lifecycle coverage

The owned installer registers SessionStart, UserPromptSubmit, PreToolUse,
PostToolUse, Stop and SessionEnd handlers. Installing these definitions does **not** activate
them: Codex's native review/trust requirement remains in force. Native trusted-hook
validation is pending by explicit user choice. The contracts below are validated by
calling installed command handlers with disposable canonical event fixtures.

| Existing behavior | Native implementation | Boundary |
|---|---|---|
| `pre-task-context.sh`, context portion of session startup | SessionStart/UserPromptSubmit shared scoped profile, core KB and org context | Bounded context; no remote calls or fabricated server health |
| `pre-bash-guard.sh` | PreToolUse Bash/exec_command runs the identical owned guard script with command as data | Advisory by default, deny on shared policy exit 2 only in blocking mode; this is pattern-based policy, not complete shell analysis |
| `pre-edit-guard.sh` | Every apply_patch add/update/delete/move path checked for protected files and fix/watch/frozen zones | Advisory warnings, including while remote memory is off; no arbitrary shell-write interception |
| `constraint-gate.sh` | Exact-patch current-session/current-turn MCP receipt, full path coverage, registration binding and expiry | apply_patch only; unsupported input stays unverified; never grants tool permission |
| `goal-auto-continue.sh` | Reads the same `.claude/.goals/current.json`, requires active status and explicit auto_continue, honors blocked/user-input gates | No goal creation or authorization; turn-count increments alone do not count as progress |
| `autopilot-auto-continue.sh` | Reads the same `.claude/.workflow-state.json`, allows known active phases, honors pause/blocked/awaiting_merge, six-agent and two-QA-fix gates | No deployment, PR or merge actions performed by hook |
| `post-edit-lint.sh` | PostToolUse confirmed successful apply_patch/Edit/Write runs installed single-file Ruff/ESLint with bounded execution | No autofix or package downloads; missing tools do not count as passed; timeout/unprocessed files remain unverified |
| `post-test-summary.sh` | Canonical Bash/exec_command response text feeds the same pytest/Jest/Vitest/Playwright/lint/type parser | Never re-executes the user's command; unsupported/truncated output is not full test certification; Arth Decisions triage remains unwired |
| `post-diff-test-compare.sh` | Same shared `.fix-baseline-*` files and actual shell response feed baseline comparison | Aggregate-count comparison only; not proof of individual test identity |
| `post-git-state.sh` | Successful direct matching `gh pr merge` plus explicit merge-confirmation output advances active awaiting-merge state | Push/failed/queued/auto/wrong-PR/paused cases never imply a merge; unrecognized output leaves state unchanged |
| `pre-pr-docs-check.sh` | Before canonical `gh pr create`, runs existing advisory check against actual branch diff | No PR creation or GitHub call; remains advisory |
| `spec-drift-check.sh` | Successful patch paths feed the same read-only body/hash check with normalized event input | No regeneration; PENDING skips in-progress specs; malformed/unreadable specs stay unverified |
| `post-config-change-restart-reminder.sh` | Same file-type/config reminder for every confirmed patch path | Suggestion only; no restart or package installation performed |
| `pre-server-port-guard.sh` | Canonical shell input feeds the same server-command detector and TCP LISTEN probe | Never starts/kills processes; missing lsof is unverified; pattern-based port detection |
| `session-summary.sh` | Stop shows the same recent engagement files and phases | Two-hour modification window is labeled accurately, not claimed as current-session ownership |
| `session-end.sh` function | Native SessionEnd atomically saves `.arth/sessions/latest.json` with real Codex identity, Git state and shared workflow gates | No global Claude tasks or transcript parsing; knowledge graph refresh/sync is not claimed |
| `ensure-client-dir.sh` | All relevant patch paths get the same missing-client-profile warning; new deliverables are denied in opt-in blocking mode | Existing client profile stays authoritative; no discovery results are invented |
| `check-deliverable.sh` | Successful artifact writes inspect actual version/date/summary formatting | Advisory, no automatic rewrite |
| `escalation-guard.sh` | Confirmed exit codes/output feed the shared failure-signature counter and circuit report | Unknown results do not reset/increment; successful unrelated commands do not clear failures; raw error text/token arguments are not persisted |
| `post-html-render.sh` behavior | Same owned Python renderers produce watched Markdown siblings (including native `.arth/plans`) and the shared HTML index | Synchronous, bounded and successful execution required; authored HTML and symlink destinations preserved; no browser preview claimed |
| `kb-diagram-refresh.sh` behavior | Same owned graph ingester and Mermaid renderer regenerate graph/diagram after confirmed shared-KB patches | No background success claim or external diagram publishing; large/timed-out/conflicting artifacts report incomplete |
| `intent-classifier.sh`, `triage-router.sh` | UserPromptSubmit reuses the same ordered regex patterns and shared Arth Decisions route question/client, with installed `$skills` or native agent model configuration | Explicit `/`/`$` invocations, short follow-ups and active workflows suppress classification; advisory only; no implicit child execution or model switch |
| Arth Decisions route outcome | Session/turn-correlated native classification ledger retains decision IDs, pending outcome and unavailable execution identity | No native Skill-start event exists; a skill-file read or a completed check is not a skill execution or successful task outcome |
| `post-deploy-health.sh` behavior | Successful direct deployment command plus explicit completion output can trigger at most two configured authorized health requests | No queued/push/kubectl-apply inference, no propagation sleep; HTTP status is one observation, not sustained health or deployment identity |
| `post-server-crash-watch.sh` behavior | A successful supported server command with explicit port gets a bounded immediate loopback TCP observation | No listener means unknown, not a proven crash; no process ownership, delayed stability, Docker or application-health claim |
| `post-merge-cleanup.sh` behavior | Confirmed direct PR merge must match project GitHub origin and a reviewed authorization manifest; only unchanged expired owned constraint receipts can be removed | Active goals defer cleanup; shared fix baselines, authored files, knowledge and goal evidence remain intact |
| `otel-telemetry.sh`, `otel-phase-marker.sh` behavior | Opt-in observed native event spans and explicit phase markers with real session identity and collector response | Zero-duration observation spans; no inferred parent/skill/agent spans, prompt payloads, fabricated usage/model/cost or delivery on failure |
| Native bootstrap | SessionStart reports native installer inventory and branch metadata alongside shared context | No automatic remote pull, license validation or rewriting authored instructions |
| Memory completion recording | Opt-in reminder once per turn; actual MCP response must confirm a matching scoped write | Capture off by default; reminder never grants write authorization or saves knowledge itself |

Stop is registered even with capture off so explicitly active shared workflows can
continue without enabling memory writes. `stop_hook_active` suppresses recursion.
No-progress counts persist across turns, reset only on substantive state fingerprints,
and are bounded to at most 12 goal / 15 autopilot nudges per unchanged fingerprint
(configurable downwards). An existing goal gate suppresses stale autopilot state and
memory capture reminders. Invalid/symlinked state is reported unavailable and left
untouched. Runtime receipts/counters live under `.arth/codex/hooks/receipts`; installed
owned code/configuration continues to live under `.agents` and `.codex`.

The following source handlers do **not** have a fully equivalent native automatic
implementation in this adapter. Related skill guidance or manually invoked checks
must not be reported as automatic hook parity:

- Native skill-start outcome collection for `decisions-route-outcome.sh`; remote model dispatch and the multi-question `hooks/decisions/*` router bundle are not automatic prompt-hook actions
- Rich Claude skill/agent/task telemetry events without a native observed equivalent; native events are emitted only when hook telemetry is explicitly configured
- Sustained service/process crash detection and deployment-to-endpoint identity linkage; immediate hook probes do not establish those facts
- `project-setup.sh`, non-context setup in `session-bootstrap.sh` and `session-start.sh`
- `sync-agents.sh`, transcript-rich session history and session-end graph rebuilding

No handler claims that lint, tests, rendered UI, deployment health or cleanup ran
without an actual corresponding execution result. These remaining integrations and
native trust activation are separate acceptance gates for complete lifecycle parity.

Post-tool fixture validation invokes the installed owned subprocess definitions,
including actual Ruff diagnostics without source modification, deterministic linter
invocation arguments, pytest baseline regression summaries, passing Jest/Vitest
summaries, real Git branch docs-gap detection and confirmed/failed/queued/paused merge
controls. These contract tests do not activate native hook trust. Shell output is
bounded before environment transport; normal full QA remains the completion gate.

The SessionEnd definition uses the documented three-second maximum and emits a
nonzero failure if its checkpoint cannot be saved. The checkpoint contains operational
metadata, not captured conversation text or remote memory writes; capture remains off
by default. Both harness context resolvers can read this project-local checkpoint.
Compatibility variables are translated only inside bounded shared-script subprocesses;
Codex session identity is never relabeled as a Claude session or read from global
Claude task directories. Native lifecycle semantics and the timeout bound follow the
[official hook documentation](https://learn.chatgpt.com/docs/hooks).

Artifact resources are installed as owned copies with the hook runtime; update and
removal preserve local modifications instead of sourcing arbitrary project renderers.
Missing dependencies, deadlines and conflicting existing outputs are reported as
incomplete, not fresh artifacts. Graph/diagram regeneration applies to confirmed
patch events; arbitrary shell writes still require the workflow's explicit rebuild.
Shared HTML disable configuration (`CLAUDE_AGENTS_DISABLE_HTML=1`) remains honored.

Claude's `project-setup.sh` writes CLAUDE.md and performs its plugin license gate;
`sync-agents.sh` pulls the global Claude checkout and rebuilds Claude symlinks. Those
host-specific mutations are not run inside Codex. Native setup/update/ownership is
provided by the existing `arthai codex install|update|doctor` path. Automatic Codex
update polling and session-level license-service validation are not implemented by
this hook adapter and must not be reported as automatic lifecycle parity.

Native prompt routing is independent of memory connectivity. The existing Arth Decisions
mode ladder must explicitly enable shadow/enforce; its shared client owns secret
redaction, endpoint policy, logging and deadlines. Enforce requires the same 0.8
route-confidence floor, shadow never replaces the local route, and the local Arth Decisions
backend remains shadow-only. No Anthropic models, Skill tool calls or relative
price estimates are synthesized. Agent model/effort fields describe installed
configuration only; execution model and cost remain unknown. Model-selection
policy and domain floors belong to the explicit native router execution path,
which this classification hook does not invoke or weaken.

The native route ledger never labels an Arth Decisions decision from a shell read of SKILL.md,
a suggested route, or a check result. It persists no prompt or credential text;
without actual session/turn identity no correlated receipt is written. Automatic
remote outcome reporting remains pending until an actual native workflow-start
contract can supply matching execution evidence.

## Bounded operations and telemetry configuration

The installed helper is `.agents/arth-hooks/assets/hooks/codex/operations.py`.
Canonical hook adapters invoke it in a separate bounded process (1.4 seconds for
shell completion; 0.7 seconds for telemetry-only events). It never executes the
submitted command. No background process or 8/30-second sleep is introduced.

Health requests require an explicit project configuration at
`.arth/codex/lifecycle.json`, for example:

```json
{"deployment_health":{"authorized":true,"targets":[
  {"name":"staging API","command_prefix":["railway","deploy"],"url":"https://staging.example.com/health"}
]},"server_probe":true}
```

Only HTTPS or loopback HTTP URLs without embedded credentials, queries or fragments
are accepted. Redirects are not followed. The immediate TCP server observation can
be disabled with `server_probe:false`; the explicit restart helper's process identity
and sustained health checks remain separate evidence.

Before merging, run `python3 .agents/arth-hooks/assets/hooks/codex/operations.py
--project . prepare-cleanup --pr 123` to create a reviewable list of expired owned
constraint receipts. The manifest starts with `authorized:false`. A workflow or
user must review the exact file hashes and explicitly authorize it before the merge
hook can remove anything. This does not authorize deleting legacy `.claude` fix or
goal artifacts. Changed hashes, unknown ownership, fresh receipts, other PRs,
other repositories and active goals preserve files.

Set `ARTH_CODEX_HOOK_TELEMETRY=1` together with an explicit
`OTEL_EXPORTER_OTLP_ENDPOINT` to opt into observed hook spans; `OTEL_DISABLED=true`
always wins. `OTEL_EXPORTER_OTLP_HEADERS` is supported without recording header
values. This observes hook events independently of native Codex token/log telemetry
and does not relabel Claude sessions. A known workflow phase is labeled
`workflow.observed_phase`, not inferred phase entry. For an intentional phase marker:

```sh
python3 .agents/arth-hooks/assets/hooks/codex/operations.py --project . phase-marker --phase scope_debate --session-id ACTUAL_CODEX_SESSION
```

`CODEX_THREAD_ID` can supply the actual identity when `--session-id` is omitted.
There is no latest-session guessing. Collector acceptance is required before the
helper reports delivery; failures do not become successful exports or retries.
