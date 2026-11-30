# Arth platform setup in Codex

Read the [full shared procedure](references/arth-source.md) and
[host mapping](references/codex-runtime.md). Preserve requested products, posture,
health checks, switch semantics and data-retention requirements. Resolve actual
project and shared user scope before changing configuration.

Start with bundled `scripts/setup.py status PROJECT`, `scripts/runtime-context.py
PROJECT`, and `scripts/platform-status.py`. Status is read-only. Host registration,
process presence, configured provider keys and service health are different facts.
Never report setup complete merely because a config file exists.

Use the native per-product procedures:

| Product | Native procedure and persistent surface |
| --- | --- |
| Project toolkit | `$setup`; `arthai codex doctor/install/update PROJECT` |
| Shared memory | `$memory-setup`; shared `~/.arthai/memory-configured` and `config.json` tier plus owned native MCP transport |
| Shared project knowledge | `$calibrate`; existing `.claude/project-profile.md`, `knowledge`, `qa-knowledge` |
| Routing | `$router-setup`; owned `.arth/setup/router.json`, actual endpoint/org and explicitly selected available models |
| Intelligence | `$otel-setup`; read-only native session ingestion and explicit user-level telemetry profile |
| Explain/cloud | `$cloud-setup`; shared Intelligence service, credentials and actual runtime capabilities |
| Decisions | Complete shared `decisions-setup` procedure and `.claude/.arth-decisions.env`; never source untrusted env or substitute Claude model invocation for native execution |

The legacy stack presets describe Claude provider interception; do not persist a
Claude-only preset as the selected Codex execution mode. Use the actual current
Codex authentication/model configuration. ChatGPT authentication does not establish
cloud API credentials or subscription capacity. Do not write Claude settings or
start the Claude model proxy to configure Codex. Preserve existing shared posture,
provider configuration, policies and unknown keys used by the other host.

For switches, apply only requested product changes through its native procedure;
check actual endpoints and re-probe. Cloud posture requires supplied service URLs
and valid service authentication, not invented endpoint paths or an automatic
login. Memory tier is explicitly shared across hosts: changing it affects both.
Turning off or removing a native transport alone does not change the shared tier.
`router-remove PROJECT` and `otel-remove --codex-home HOME --profile PROFILE` in
`scripts/setup.py` remove only unchanged owned registrations. Memory transport
removal uses `arthai codex memory remove PROJECT`; preserve the memory store.

Keep the source's product-specific uninstall and purge boundaries. Preserve user
configuration when ownership cannot be proven; never delete unrelated entries,
containers, volumes, model policies or another host's registration. Print remaining
service-stop steps without executing an unrequested stop. Report unsupported modes
and exact prerequisites rather than silently skipping products. Hook trust remains
separate and pending unless the user has completed native trust and validation.
