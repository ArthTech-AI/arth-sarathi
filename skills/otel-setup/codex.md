# Observability setup for Codex

Inventory actual tools, current CODEX_HOME/session readability and project installation:

```sh
python3 <this-skill>/scripts/setup.py status <project>
```

Arth Intelligence already has a native Codex rollout scanner. For local observability,
use the existing registered project and ensure the Intelligence dashboard/MCP process
can read the actual CODEX_HOME/sessions directory. Containers need an explicitly
configured read-only mount at the path they actually use. Check the deployed version
supports Codex parsing before changing its mounts or restarting services. Do not
manufacture Claude OTEL environment values or fake Claude session identities.

With the supported Arth Intelligence CLI, `arth record codex --dry-run` previews real
session ingestion; it still needs configured database connectivity. The current command
can span registered projects, so use it only if that scope is authorized. Otherwise
verify this project's sessions through the project-scoped dashboard scanner. Confirm
an actual session ID/cwd, tool events and observed token usage in the destination;
unknown prices remain unknown. A running port or installed adapter does not prove
that this process can discover or persist sessions.

For an explicitly selected native OTLP collector, create a user-level named profile:

```sh
python3 <this-skill>/scripts/setup.py otel-profile --endpoint <https-or-loopback-url>/v1/traces --collector arth --signal traces
codex --profile arth-otel -C <project>
```

The installed CLI must advertise named `.config.toml` profiles. The helper writes
only an owned `<CODEX_HOME>/arth-otel.config.toml`; it preserves main config/auth and
refuses collisions or local edits. Codex ignores project-local `[otel]`, so placing
telemetry in the project's config would not work. Profile selection is explicit and
applies to that Codex invocation, not every session. `--codex-home` may identify an
existing custom home; it must be the same home used to launch Codex. Do not repoint
CODEX_HOME just to bypass host controls.

Codex OTEL headers are static: `${ARTH_OTEL_TOKEN}` is not interpolated. The helper
rejects `--token-env` without writing a profile. For an authenticated collector, first
validate its actual supported authentication mechanism independently; do not write a
placeholder header or claim authentication based on TOML parsing. Keep credentials
out of project files and logs.
Raw prompt export stays false. For a custom collector supporting logs, use
`--collector custom --signal logs --endpoint <url>/v1/logs` instead. Arth's current
`/v1/logs` endpoint returns 202 without persisting logs; the helper refuses this
combination rather than claiming ingestion worked.

Verify receipt of real runtime spans at the intended collector and the actual project
session in Intelligence. Report configuration, runtime export and dashboard ingestion
as separate observations. Network-denied or unavailable collectors leave delivery
unverified. A cloud endpoint and working credentials are required for cloud delivery;
local setup does not configure cloud orchestration, remote compute or account access.

To remove an unchanged managed profile:

```sh
python3 <this-skill>/scripts/setup.py otel-remove --profile arth-otel
```

Use the shared service provisioning procedure only for a requested local stack, replacing
its Claude-only environment configuration with these native steps. Preserve existing
stack configuration and perform service mutations only within the user's authorization.
Do not activate hooks, alter trust or weaken runtime network policy to simulate parity.
