# Codex workflow qualification backlog

This is a source audit and test design, not a claim of runtime parity. The source
preserving compatibility catalog is explicit preview. Dedicated adapter status is
also scoped by its recorded verification; exporting instructions does not qualify
all modes. Counts below exclude the nine original adapters and seven added native
entrypoints (calibrate, memory-setup, wiki-knowledge-base, goal, autopilot, continue,
revert-check).
Knowledge-graph is support infrastructure, not a user-invocable skill.

## Qualification groups (historical backlog; 19 currently preview workflows)

| Group | Workflows | Runtime bridge assessment | Independent acceptance fixtures |
|---|---|---|---|
| Consulting (9) | consulting, client-discovery, opportunity-map, pitch-generator, roi-calculator, market-research, solution-architect, deliverable-builder, engagement-tracker | Shared client documents and native specialists can implement document modes. Current market research requires actual browsing/citations. Multi-agent independence requires actual spawned specialists, not renamed current-session work. | Fictional client with known revenue/cost/time inputs and missing facts. Discovery → opportunities → ROI → proposal → plan → status chain. Independently recalculate base/downside/upside ROI, check provenance and durable schema, verify no invented client facts or outbound messages. Separate browser-backed research test with primary evidence. |
| Specialist QA/planning (4) | qa-incident, qa-learn, perf, implementation-plan | Requires grounded QA stores, real specialist results and applicable runtime tools. Performance claims need measurements; prune must preserve non-stale evidence. | Baseline/current benchmark with known regression, stale/fresh QA entries and scoped incident; bounded PRD with conflicting constraints. Require actual specialist identities/results, measurable before/after, retained acceptance and exclusion lists. |
| Delivery/operations (8) | deploy, restart, sre, incident, ci-fix, deploy-ios, setup, ship | Dry-run/local fixtures are feasible. Remote APIs, alerting, mobile signing and production modes need dedicated actual integrations. No generic bridge can turn a CLI name into verified cloud support. | Local loopback app with restart/crash controls; offline GitHub/CI fixture for retry limits and head checks; isolated bare Git remote; staging dry-run from calibrated targets; Xcode simulator on available macOS runner. Assert correct target, bounded repair, retained failed evidence, no publication outside authorized fixture. Real staging/TestFlight checks remain separate. |
| Extensions (5) | extensions-list, extensions-enable, extensions-disable, extensions-waive, extensions-status | Inline local state procedures can run if packs are available. The Codex installer now delivers the same pack files under shared _lib/extensions and workflow entries load applicable rules/waivers. Enabling configuration does not prove Claude hook enforcement exists in Codex. | Install real opt-in pack into disposable project; list/enable/status/waive/disable across both harnesses. Verify shared versioned state, rejection of traversal/malformed metadata, reason retention and evidence staleness. Independently exercise each claimed enforcement point before calling enforcement parity. |
| Stack/routing/evaluation (7) | otel-setup, cloud-setup, eval, router, routing, router-setup, arth-setup | Existing source frequently assumes Claude plans, hooks and global env registration; setup needs native adapters. Router service contracts are shared, but provider-seat calibration must use actual Codex eligibility/capacity. Evaluation needs original scripts outside installed skill resources. | Isolated service/container fixture with explicit credentials mocked at transport boundary, then real local services. Verify endpoint health and registration paths, no guessed plan/quota/models, exact route outcomes and usage unknown-state handling. Run same acceptance set on both Arth-enhanced harnesses, not only bare Claude. |
| Harness-specific delivery (2) | marker, schedule-routine | Native replacement required. Marker uses CLAUDE_SESSION_ID; scheduling explicitly drives Claude cloud routines. These are concrete missing capabilities, not wording changes. | Marker attached to actual Codex session and visible in Intelligence timeline. Native scheduling create/list/cancel with actual scheduler, persistence and no duplicate invocation. |

### Magazine generator qualification

The installed Codex workflow generated a ten-page single-file magazine from a
temporary Northstar fixture. Its independent HTML validator caught a missing visual
requirement in the first draft; after correction it passed the page IDs, navigation,
font, layout, dark-panel, accessibility, and sensitive-path checks. No unknown metrics,
URLs, or customer claims were invented, and only the requested HTML artifact was
created in the fixture. This qualifies local generation and validation; browser
rendering, external publication, and offline Google Fonts behavior remain outside the
smoke.

### Templates qualification

The installed `$templates` workflow passed Codex CLI 0.155.1 fixture runs for all
seven deliverables and the seven-choice menu. Status and meeting reports read local
project/Git sources; design critique accurately described its supplied text input;
persona output labeled inferences and missing research. An explicit save request
created only the named, previously absent artifact path, leaving all other fixture
files unchanged. No remote research, sharing, or specialist fan-out is claimed.

## Test execution order

1. Start with standalone catalog discovery and local analysis controls; these avoid
   services and expose missing resources immediately.
2. Run artifact and consulting chains against the same materials in Claude and
   Codex. Keep independent numeric/schema/provenance graders outside the agent's
   writable project. A well-written answer is not sufficient evidence.
3. Qualify specialist delegation with exact installed instructions, actual child
   events and child output. Treat custom role selection and the explicit instruction
   fallback as separate execution paths. Test a planted defect and a clean control.
4. Exercise stateful extension/QA/workflow transitions across harness switches,
   then service-backed routing, graph/memory and telemetry with actual local stores.
5. Qualify remote/cloud/mobile/scheduling modes on their real supported surfaces.
   Offline transport fixtures establish failure handling, not external integration.

Each fixture records source commit, installed artifact hashes, CLI/model, harness,
mode, supplied inputs, observed tool/child events, independent assertions and
unavailable coverage. Require both success and failure controls. Promote a mode
only for its demonstrated scope; do not mass-upgrade the entire compatibility
catalog after one successful task.

Native hook trust and validation remain pending at the user's request. Do not
change trust or reinterpret that exception as permission to claim hook parity.

### Explore

Codex CLI 0.155.1 / ChatGPT / gpt-5.6-luna passed an installed read-only
exploration smoke on 2026-09-20. It found and cited the invoice implementation and
test, ignored an unrelated README false lead, and preserved every installed fixture
file and Git state. Independent worker use is conditional on runtime availability;
the workflow does not claim Claude's Haiku model or cost profile. Reproduce with
`python3 tests/codex/explore-smoke.py --run --model gpt-5.6-luna`.

### Documentation lifecycle qualification

The installed `/docs audit` workflow passed a live source-checkout smoke on
2026-09-20. An isolated committed Arth checkout had the `/explore` customer page
removed; Codex reported that seeded gap, and independent checks confirmed the
application installation and toolkit Git state remained unchanged. Report:
`tests/reports/docs-audit-20260920T210055/summary.json`.

The complete lifecycle then passed against a committed checkout with a seeded new
skill: `/docs check` detected the missing page, `/docs write` created a grounded page
with every required section, updated generated references, and repaired the site
category warning; the final check and both generator `--check` modes passed with zero
final warnings. The application fixture stayed unchanged and nothing was staged or
committed. Report: `tests/reports/docs-lifecycle-20260920T211048/summary.json`.
Workspace discovery and missing-prerequisite outcomes also have offline coverage.
The published npm package lacks full maintainer documentation sources, so those modes
still require a real source checkout and fail clearly when it is unavailable.

### Knowledge diagram qualification

Codex CLI 0.155.1 / ChatGPT / gpt-5.6-luna passed the installed default workflow
against an existing shared knowledge graph on 2026-09-20. Mermaid and DOT outputs
included the independently seeded cross-file edge; the graph and all pre-existing
files were preserved, with only the requested diagrams added and no commit made.
Report: `tests/reports/kb-diagram-20260920T211954/summary.json`. This qualifies local
rendering only; external MCP publication remains conditional on actual host tools.

### Tech-debt qualification

Codex CLI 0.155.1 / ChatGPT / gpt-5.6-luna passed the default-installed
`/tech-debt` audit on 2026-09-20. It cited seeded duplicate boundary-validation logic
in both source files, honored an ignored path and a zero-critical cap, matched JSON
totals to the findings, recognized a prior baseline, and recorded one new and zero
resolved findings. It preserved an earlier agent-history entry, changed only the
three expected shared baseline/history files, left all source/configuration intact,
and made no commit. Report: `tests/reports/tech-debt-20260920T214912/summary.json`;
the smoke records source commit `92b2c0445f7a0c932d0b780dbc57928b691d6ee1`.
This qualifies a single-session local audit. Independent parallel auditor fan-out,
Claude hook telemetry and external actions remain outside the adapter's claim.

### Installed skills catalog qualification

Codex CLI 0.155.1 / ChatGPT / gpt-5.6-luna passed default-installed catalog
discovery on 2026-09-20. The quality filter returned the complete owned quality
entries with exact descriptions, statuses, categories and intact entrypoints; the
`qa` keyword filter included a real match from the guardrails category as well as the
quality results. After an intentional edit to the installed `qa` entrypoint, Codex
reported it as modified while retaining its manifest name, description and adapter
status. All results came from deterministic helper-rendered Markdown, and both
read-only calls left all other files and Git state unchanged. Report:
`tests/reports/skills-catalog-20260920T221138/summary.json`; tested source commit
`d78984b24b7f97130cd78061bf5057d65d6681f0`.

### Safe sharing qualification

Codex CLI 0.155.1 / ChatGPT / gpt-5.6-luna passed the default-installed `/share`
workflow for Markdown, Slack, Twitter/X, and local HTML on 2026-09-20. The fixture
seeded API and bearer credentials, an AWS key, a database secret, internal and local
URLs, absolute workstation paths, a private-key block, `.claude/` references, and an
HTML comment. All outputs were sanitized; the public documentation URL and useful
plan content remained, and every Twitter post stayed under 280 characters. The
responsive HTML was written only to `.claude/shared/launch.html`; the source plan
and all other files remained unchanged, and no external sharing or commit occurred.
Report: `tests/reports/share-20260920T223811/summary.json`; tested source commit
`a9d24674f2d436e1c317aae8b91e23c1112e619b`.
## Observed specialist execution (2026-09-20)

Codex CLI 0.155.1 / gpt-5.6-luna passed the invoice defect and clean controls using
one actual spawned worker reading the absolute installed code-reviewer TOML.
The independent harness found the complete installed `developer_instructions`
in that child's tool output, checked unchanged fixture files, and independently
reproduced the reported defect (or required zero findings for the clean control).
Reports: `native-agent-material-defect-20260920T104927` and
`native-agent-material-clean-20260920T104942` under the local test reports directory.
This qualifies one bounded specialist instruction-delegation path, not all 38 roles.

### Revert-check

The deterministic helper passed five offline contracts for recent-change detection,
deletion thresholds, strict/advisory exits, absent baselines, and unchanged Git state.
Codex CLI 0.155.1 / gpt-5.6-luna invoked the installed skill on a disposable project,
flagged an intentional large deletion, and cited its source PR. Independent file-hash
and Git-state checks confirmed the project was unchanged. The workflow is now
`adapted`; it uses an already-fetched default-branch ref and never fetches, stages,
restores, or commits. The fixture is reproducible with
`python3 tests/codex/revert-check-smoke.py --run --model gpt-5.6-luna`.

Earlier controls remain recorded as failures. Native role selection was not
available through the exposed spawn interface. Asking the parent to copy the role
text verbatim also failed preservation because it paraphrased instructions. The
working fallback supplies the absolute role path to a real worker and verifies
its complete read. No trust, hook activation, model defaults or approval settings
were changed. Custom-role selection remains separately unverified.

Run the opt-in controls with an explicitly selected available model:

```sh
python3 tests/codex/agent-smoke.py --run --model MODEL --mode material --case defect
python3 tests/codex/agent-smoke.py --run --model MODEL --mode material --case clean
```

### Standalone discovery and marker adapters

The `marker` workflow remains an `adapted-preview` adapter. `implementation-plan` and `qa-learn` are now promoted to `adapted` after live Codex qualification; the catalog currently contains 44 adapted workflows, 19 previews, and one support-only knowledge-graph entry.
The catalog reads owned installed metadata, descriptions and categories without a
global toolkit checkout; it detects modified/missing entrypoints. The shared marker
helper is used by Claude and Codex, binds to the actual supplied/current thread ID,
sends nanosecond timestamps as decimal strings and retains the shared append queue.

Six helper controls and two actual Codex catalog invocations passed. The queued
marker live control used the actual Codex `thread.started` identity and preserved
the quoted label, exact timestamp representation and installed files. Report
`utilities-queued-20260920T110925/audit.json` preserves and corrects the original
grader's requirement for a server request even when the sandbox blocks networking
before transmission. The original report remains unchanged. The dashboard-success
attempt (`utilities-recorded-20260920T110217`) is retained as failed: Codex queued
honestly when its sandbox could not reach the local server. Dashboard transport
success is helper-contract tested, not live workflow/dashboard certified. These two
adapters therefore remain explicit preview.

### Shared goal continuation

Codex CLI 0.155.1 / gpt-5.6-luna passed both live Claude-checkpoint → Codex
`$continue`/`$goal` controls (12 assertions each). The success case fixed the source,
ran the existing checks, recorded evidence bound to the fresh receipt and completed
the same goal. The failed-check case left the failing source intact, retained an
unsatisfied requirement and did not mark the goal done. Both preserved authored
requirements, unknown nested/top-level checkpoint fields, earlier turns, installed
configuration and tests; neither committed or created a competing goal store.
Reports: `workflow-success-20260920T111406` and
`workflow-failed-check-20260920T111506`. These controls establish local handoff and
completion gating, not unattended continuation, remote mutation or native Stop hooks.

```sh
python3 tests/codex/workflow-smoke.py --run --model MODEL --case success
python3 tests/codex/workflow-smoke.py --run --model MODEL --case failed-check
```


### Local scan and remote memory feedback (2026-09-20)

The installed `$scan services` compatibility procedure passed both actual Codex
controls: it derived port 7319 from the runnable configuration instead of a stale
README/default, and preserved an already authored service section byte-for-byte.
Both retained the authored constraint, all other files and the original commit.
Reports: `scan-placeholder-20260920T111650` and `scan-authored-20260920T111652`.
The full `/scan` workflow then passed all five section checks against package, Docker,
CI, Prisma and staging-environment evidence. Independent checks confirmed exact
facts, unknown deploy/health metadata, no environment value leakage, preserved
constraints, and no changes outside CLAUDE.md. Report `scan-full-20260920T190602`.
Other catalog workflows remain individually unqualified as recorded above.

The real MCP/HTTP memory smoke passed eight checks including authorized feedback
and independent observation of reinforcement on the same seeded item. Report:
`codex-memory-20260920T111439`. It uses an isolated in-memory server, real stdio MCP
and the reviewed bridge source, with approval review retained. The prior attempt
correctly failed when MCP loaded an older installed bridge without feedback; its
report is retained. Fixture launchers now pin the exact package source under test.
Production service deployment and native hook dispatch remain separate gates.


### Scheduling boundary

The native schedule-routine preview preserves the shared six-step draft and uses
an actual host scheduler when exposed. It never invokes Claude routines or treats
a saved draft as an active task. The installed Codex CLI has no Scheduled management
command and this session exposes no scheduling tool. Consequently create/run/delete
acceptance remains unavailable here; the adapter produces a ready-to-use draft
for the supported web/desktop UI. See [official scheduling documentation](https://learn.chatgpt.com/docs/automations).

### Native setup registration

`setup`, `router-setup` and `otel-setup` now have dedicated preview entrypoints that
retain the complete shared procedures and apply native host registration. Router
registration is consumed by the public Codex route command; candidates and platform
remain explicit, while environment settings take precedence over saved endpoint and
principal. No subscription plan, model availability or capacity is inferred.

Telemetry uses an owned user-level named profile rather than ineffective project
`[otel]` configuration. The actual installed Codex 0.155.1 CLI loaded that profile
through `codex --profile arth-otel mcp list --json`; a malformed profile control was
rejected and named the exact file. Authored main configuration and authentication
were unchanged. Seven setup controls cover that real load, registration consumption,
conflict/symlink/lock preservation, unsupported capabilities and secret-free inventory.

Profile loading is not collector delivery. Arth's `/v1/logs` currently acknowledges
without persistence; the helper refuses that target. Existing Intelligence Codex
rollout scanners require actual session directory access and registered projects.
Local provisioning, authenticated remote services, received spans and dashboard
visibility still require deployment-specific acceptance. No user configuration,
trust or running services were changed during these isolated helper tests.

### Extension administration qualification (2026-09-20)

Five native preview workflows use the same locked extension state as Claude. Six focused
fixture tests cover installed complete-rule discovery, authored fields and disabled history,
exact/idempotent waivers, evidence archiving, conflict precedence, malformed inputs,
symlink rejection, shared-lock contention and rollback when committing state fails.
A live gpt-5.6-luna fixture used all five installed helpers, preserved authored fields and
all installed files, waived HIPAA-312b, disabled and re-enabled the pack with its audit trail.
Evidence: `tests/reports/extensions-20260920T115308/report.json` (6/6 checks) and
`helper-audit.json` (five actual successful helper commands). First blocked app-server
attempt retained at `extensions-20260920T115140`; retry changed no hook trust.
These tests qualify local administration; they do not prove external compliance, rule
coverage in every downstream workflow, or cloud operations. Native hooks and evidence
readers must still apply the same active predicate and full applicable rules/waivers.

### Local operations qualification (2026-09-20)

Restart/deploy/SRE now have dedicated native preview entrypoints preserving complete
shared procedures and all original modes. The shared local-operations helper supports
direct foreground HTTP servers, exact process/start/cwd identity and owned listener
checks, graceful SIGTERM, bounded startup and sustained health checks. It deliberately
does not adopt arbitrary PIDs or manage shell/npm wrapper descendants. Docker, database
protocols and supervisors keep their explicit project-specific controls.

Six disposable-server tests verify stable start/restart/stop, startup failure, failed
health, crash after initial health, foreign-process preservation, calibrated subdirectory
identity, rejected restart preserving the running process, and unsafe input rejection.
The live Codex gpt-5.6-luna read-only fixture passed 8/8 checks at
`tests/reports/operations-20260920T123336/report.json`: actual calibrated local target and
command, restart preflight, deployment dry-run, unavailable SRE health, no deployment
command execution and preserved project/installed files. `execution-audit.json` verifies
all three bodies read plus actual knowledge, listener and HTTP checks. This is not live
model certification of service mutations, cloud deployments or all SRE commands.

### Shipping, CI remediation and router administration (2026-09-20)

Dedicated preview adapters replace Claude-only shipping markers, Monitor commands and
router model/platform defaults. Seven scoped tests cover actual source-bound shipping
receipts (missing, failed, stale, expired and valid), default-branch refusal, shared CI
state/unknown-field preservation, three-attempt and locking controls, and installed
router dependency closure with real request construction, token headers, malformed
response and HTTP401 controls. Router network transport is mocked in these tests;
no live router publication/outcome or remote CI repair is claimed.

CI remediation's manual path is available. Event-triggered wakeups still require an
actually connected webhook-capable scheduler/runner: a saved draft/monitor JSON file
is not a live watcher. Cloud deployments, store releases and publication retain their
own scenario qualification gates. The count of dedicated adapters is not a count of
fully certified workflows; native hook trust/activation remains separately pending.

### Wizard shared-state qualification

The installed `$wizard` now reads the same project-scoped `USER_ROLE` and
`.claude/.wizard-state.json` used by Claude. Codex CLI 0.155.1 / gpt-5.6-luna
read-only sessions independently exercised status, resume and role lookup against a
fixture-seeded Claude-compatible checkpoint. Status and resume recovered the marketer
workflow, completed step, saved summary and next step; resume clearly reported that
the full draft was not persisted. A separate role lookup used the shared
`.claude/.claude-agents.conf`. All session calls preserved the checkpoint and Git
state. Five local helper/installer tests cover start, completion, reset, unknown-field
preservation, stale revisions, and symlink refusal. This verifies shared local state
and role routing, not cross-session draft storage or the unavailable Claude agent
fan-out behavior.
