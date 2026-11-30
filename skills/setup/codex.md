# Project setup in Codex

Use the requested module from the [complete shared bootstrap procedure](references/arth-source.md)
with the [Codex runtime mapping](references/codex-runtime.md). Preserve its module ordering,
stack-specific detection, dependencies, acceptance checks and deployment constraints.
Read AGENTS.md first; shared CLAUDE.md, project profile and knowledge remain useful data.

Start with the read-only actual capability inventory:

```sh
python3 <this-skill>/scripts/setup.py status <project>
python3 <this-skill>/scripts/runtime-context.py <project>
```

For `status`, report observed files/tools and missing requirements; no changes or installs.
For a requested module, inspect its source procedure, skip already-complete actions and
verify results. Tool presence is not service health, authentication or successful setup.
Do not display secret values while checking credentials. Preserve authored config,
custom scripts, unknown fields and existing project instructions; fail on conflicts
instead of overwriting them. Run meaningful tests with the bundled verification helper.

Interpret module `claude-agents` as the current-host toolkit module: use the installed
`arthai codex doctor <project>` and `arthai codex install|update <project>` commands.
Do not run a Claude installer, rewrite CLAUDE.md/AGENTS.md or fabricate Claude identity.
Use `$calibrate` for shared project knowledge, `$memory-setup` for the existing memory
service, `$router-setup` for native routing and `$otel-setup` for actual observability.
If the toolkit CLI is unavailable, report that prerequisite before dependent setup.

External account creation, secret synchronization, notification, infrastructure startup
and deployment remain within the user's explicit authorization. A local bootstrap
request alone does not authorize production deployment or sending messages. If the
requested mode needs unavailable tools, credentials, endpoints or service images,
report the exact gap and retain completed local work without claiming full readiness.
Native hook trust remains separate; setup must not activate untrusted handlers.
