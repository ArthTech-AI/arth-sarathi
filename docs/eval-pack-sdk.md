# Eval Pack SDK v1

An Eval Pack is a versioned task-set manifest plus frozen task specs and hidden
gates. Packs are portable; execution adapters are not assumed.

```yaml
schema_version: 1
name: enterprise-security
version: 1
harnesses: [claude-code, codex-cli]
tasks: [secret-redaction]
```

`harnesses` is mandatory for new packs. The current runner executes
`claude-code`; it refuses a Codex-only pack before checkout or spend. A future
Codex executor must emit the same immutable Evaluation Attempt v1 evidence.

Packs must keep customer task text and artifacts local. Only fingerprints,
gates, metrics, and explicitly attested delivery outcomes are publishable.
