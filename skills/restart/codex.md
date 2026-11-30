# Restart local services with Codex

Read `references/arth-source.md` completely and follow its discovery, dependency order,
preflight, startup, crash diagnosis, and output phases for the requested mode. Read
`references/codex-runtime.md` for the host bridge. Read shared `CLAUDE.md` Local Dev
Services and `.claude/project-profile.md`; these are shared project knowledge, not
Claude-only configuration. Preserve authored tables and use AGENTS.md instructions.

Modes remain: all services, one named service plus required dependencies, and
`--preflight` (read-only discovery and health checks; never start or stop anything).
Carry forward the user's authorization and confirmed service choices. Unknown service
identity, start command, environment or dependencies require clarification; do not guess.

For a direct native HTTP server use the installed helper:

```text
python3 <this-skill>/scripts/local-operations.py --project <root> --service <name> --health-url <loopback-url> start -- <executable> <separate argv...>
python3 <this-skill>/scripts/local-operations.py --project <root> --service <name> restart
python3 <this-skill>/scripts/local-operations.py --project <root> --service <name> status
python3 <this-skill>/scripts/local-operations.py --project <root> --service <name> stop
```

Use explicit executable argv from the calibrated service definition, not shell text.
For a service subdirectory pass `--cwd <directory-within-project>` before the action.
The command must stay in the foreground and directly own its listening socket: resolve
`npm run`/shell background wrappers to their actual documented server executable, or use
the established project supervisor instead. Do not guess a substitute command. The helper
supports direct servers, not Docker, database protocols, process supervisors or adoption
of arbitrary pre-existing PIDs. For those, use the shared procedure's actual named
compose service/supervisor controls and protocol health commands within authorized scope.

The helper writes `.arth/local-services/<name>.json` and an append-only service log.
It verifies PID start/command/cwd and listener ownership, sends SIGTERM only to the exact
tracked service, and refuses changed or foreign identities. It never kills by port,
uses SIGKILL, or treats an old receipt as proof a PID is still owned. An untracked
listener is a blocker for automatic restart; report its actual identity and resolve
ownership before any supervisor action. A graceful-stop timeout stays a failure.

Startup polls are bounded, followed by another real HTTP check after an eight-second
stability interval, including process/listener identity. Do not lower the production
stability interval just to finish faster. A native hook's immediate TCP observation or
silence cannot replace these checks. If sandbox/network policy blocks sockets, report
that limitation and use the platform's approval flow where authorized; never alter trust.

On failure inspect the actual service log and stop dependent startup. Do not retry
blindly or change unrelated source/configuration. Report measured HTTP status, process
identity and checks; an unavailable check is UNKNOWN, never healthy. End with the source
contract's `RESTART-RESULT: service=<name> status=<STABLE|CRASHED|SKIPPED> port=<port>`
for each service; clearly explain UNKNOWN/blocked cases without manufacturing STABLE.
