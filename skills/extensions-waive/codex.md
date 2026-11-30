# Extension waive for Codex

Read `references/arth-source.md` for the complete shared contract and examples, and `references/codex-runtime.md` for runtime mappings. Use the bundled helper for state access; do not execute the historical inline shell implementation.

Run `python3 <this-skill>/scripts/extensions.py --project <actual-project-root> waive <domain/name/EXACT-RULE-ID> --reason "<user rationale>"` using the installed skill's absolute path. Pass arguments as separately quoted values; never interpolate user input into executable shell syntax. Obtain the written rationale from the user if absent. Enable only the explicitly requested pack.

The helper uses the same `.claude/extensions/.enabled.json` and lock as Claude, preserves history and unknown fields, searches project/plugin/compiled and Codex-installed packs, rejects unsafe paths and corrupt state, and emits JSON. Present that result clearly. For list/status, render a compact table including missing metadata or stale evidence; no git commit means freshness comparison is unavailable. A nonzero exit means the requested operation was not confirmed; report the actual error.

Read any returned `rules_path` when explaining a pack: it contains the complete rules, not a summary. Waivers retain the exact rule and rationale; disabled history is never active. Enabling state does not prove enforcement or regenerate evidence. Future workflows must load the shared extension context, apply every applicable rule and explicit waiver, and preserve evidence. Conflict winners use higher restrictiveness, then alphabetical pack ID; logged overlap is not a new rule.
