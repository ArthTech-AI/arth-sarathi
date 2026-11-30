# Deploy using shared calibrated knowledge

Read `references/arth-source.md` completely and `references/codex-runtime.md`. Preserve
all original modes: local, staging, preview, TestFlight Internal, Google Play Internal,
service selection, environment menu and `--dry-run`. This adapter changes host execution,
not the deployment procedure or target restrictions.

Load `.claude/project-profile.md` Deploy Targets/CI Pipeline, shared deployment knowledge,
SRE incident knowledge and CLAUDE.md environment/service tables in the original order.
Require meaningful calibrated target, environment type, service, command, branch and
health checks. If missing, stop with the specific missing data and invoke calibrate only
within the user's scope. Never invent an environment, production alias, CLI credentials,
MCP connection, successful CI run or deployment URL. Preserve original production gate.

Before mutation, produce a concrete dry-run: target identity/type, git commit and branch,
exact command argv or CI dispatch, migration steps, health URLs and checks, and expected
external effects. `--dry-run` returns this plan and actual read-only preflight results;
it performs no start, stop, upload, migration, push or deployment. Authorization already
covering this target/action carries forward; do not re-ask merely because this is Codex.
If scope does not cover a planned effect, obtain that specific approval after the plan.

Preserve every source preflight: clean worktree, target branch, latest CI for this commit,
authenticated installed platform CLI, linked project/environment and required environment
configuration. Record actual command exits/output; missing tools or network access remain
unverified blockers. If CI owns deployment, use its authorized dispatch/watch path;
do not silently bypass CI. Confirm a requested staging bypass as the shared source requires.

Local native direct HTTP services use `scripts/local-operations.py` with project, named
service, calibrated argv and loopback health URL as documented by `$restart`. It checks
ownership and stability and retains `.arth/local-services` receipts. Containers and
non-HTTP services use their actual named supervisor/protocol checks. Do not execute
source kill-by-port shortcuts or assume hook silence proves a successful restart.

For staging/preview/mobile use the source's complete platform-specific sequence with
actual callable tools. Delegate the bounded operation to the real installed SRE role
when supported and authorized. If custom roles are unavailable, spawn a real native
worker instructed to read the exact installed `.codex/agents/sre.toml` developer
instructions in full, plus the source procedure and target plan. Wait for that worker's
actual result; report unavailable delegation instead of fabricating an agent report.
Do not pass Claude model aliases such as sonnet; inherit the configured Codex model.

Run required pre/post checks through bundled `scripts/verify.py` where applicable
(read `--help` for supported syntax), preserving source/test/config hashes and real exit
status. A deployment command exiting zero proves command completion, not healthy rollout.
Require the actual returned deployment/release identity, rollout status, application
health, and configured database/migration checks. Capture failures and actual logs;
follow the original rollback/escalation procedure only within existing authorization.
Report unknown/inaccessible checks as such. Internal store upload never implies approval,
publication, tester availability, or production release. Update shared deployment/SRE
knowledge only with observed facts and preserve authored content.
