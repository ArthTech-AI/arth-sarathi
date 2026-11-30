---
name: extensions-enable
description: "Enable a compliance extension pack for this project. Usage: /extensions enable <pack_id>"
user-invocable: true
arguments: "<pack_id>"
priority: 50
trigger: "extensions enable|enable extension|enable pack|opt in"
---

# /extensions enable {pack_id}

Validate a pack, scan for conflicts with already-enabled packs, then append an entry to `.claude/extensions/.enabled.json`. Per LD-3, conflicts auto-resolve by `restrictiveness` integer — this command logs the resolution; it does not prompt.

## Process

1. **Parse `pack_id`** from `$1`. Required. If missing, print: `Usage: /extensions enable <domain>/<name> — e.g., /extensions enable security/baseline.` and exit 1.

2. **Resolve the extension root** (same order as `/extensions list`).

3. **Validate the pack exists**: `<ext_root>/<pack_id>/<name>.opt-in.md` AND `<ext_root>/<pack_id>/<name>.md` must both exist. Missing → exit 1 with `Pack {pack_id} not found at {ext_root}/{pack_id}. Run /extensions list to see available packs.`

4. **Read frontmatter** (`version`, `restrictiveness`, `source`) via the awk pattern from `extensions-context.sh`. Required keys missing → exit 1 with `Pack {pack_id} has malformed frontmatter — missing {key}.`

5. **EC-5 detection** — if `.enabled.json` already contains a disabled entry for the same `pack_id`, this is a re-enable. Append a NEW entry with `re_enabled_at`, preserve the prior `disabled_at` and `disabled_reason` (per EC-5). Skip duplicate-active check.

6. **Duplicate-active check**: if `.enabled.json` already lists this `pack_id` as active (no `disabled` field, or `enabled: true`), print: `Pack {pack_id} is already enabled (since {enabled_at}).` and exit 0.

7. **Conflict scan** — for each currently-enabled pack, parse its rule IDs from `<name>.md` headers (`^## Rule <PREFIX>-<NN>`). Build a set of all enabled rule IDs.
   - For the new pack, parse its rule IDs.
   - For each rule ID overlap: the higher `restrictiveness` wins (LD-3); append a one-line entry to `.claude/extensions/{pack-kebab}/conflict-log.md`:
     ```
     {timestamp}  CONFLICT  {rule_id}  winner={pack_id} (restrict={N})  loser={other_pack_id} (restrict={M})
     ```
   - On `restrictiveness` tie, alphabetical pack ID wins.
   - **No interactive prompt** (per LD-3).

8. **Write the entry** to `.claude/extensions/.enabled.json`. Create the file if absent with schema:
   ```json
   {"version": 1, "enabled": [], "waivers": []}
   ```
   Then append:
   ```json
   {"pack_id": "<pack_id>", "version": "<version>", "enabled_at": "<iso8601>", "enabled_by_email": "<git user.email>", "source": "manual"}
   ```
   For EC-5 re-enable, also include `"re_enabled_at": "<iso8601>"`.

9. **Confirm** to the user:
   ```
   Enabled {pack_id} v{version} (restrictiveness {N}, source {source}).
   {K} conflicts auto-resolved by restrictiveness (see .claude/extensions/{pack-kebab}/conflict-log.md).
   Evidence will be generated on next /pr run.
   ```

## Shared deterministic implementation

Use the host-neutral Python helper for every state read or mutation described above.
Resolve `extensions.py` from the first existing library: this installation's `skills/_lib/`
(`$CLAUDE_PLUGIN_ROOT/skills/_lib/` for plugins), project `.claude/skills/_lib/`,
project `.agents/skills/_lib/`, or toolkit `skills/_lib/`. Run from the actual project:

```text
python3 <resolved-library>/extensions.py --project <actual-project-root> enable <domain/name>
```

Pass user values as separately quoted arguments, never executable shell text. Obtain a
written reason for disable/waive when missing. This helper is also used by Codex: it
reads the same `.claude/extensions/.enabled.json`, serializes mutations with the same
`.claude/extensions/.lock` directory, preserves unknown fields and audit history, checks
exact rule headers and safe paths, and refuses corrupt state. Do not duplicate these
mutations with inline jq or shell scripts. Nonzero exit means the operation was not
confirmed; report the actual error. Format its JSON output using the table/message
contract above. Active entries have neither `disabled_at` nor `enabled: false`.

Complete pack rules remain in the returned `rules_path`. Disabling archives existing
evidence and preserves the historical row; re-enabling appends a new row. Enabling
state does not generate evidence or prove downstream enforcement. Missing Python or
helper is an unavailable dependency, not permission to report success.

## Edge Cases

- **Pack not on disk**: exit 1 with helpful path hint.
- **Already enabled (active)**: exit 0, idempotent.
- **EC-5 re-enable** (prior disabled entry exists): append new entry with `re_enabled_at`; preserve audit trail; do not modify prior disabled entry.
- **`jq` missing**: exit 1 — this command requires JSON manipulation.
- **No git user.email**: record `unknown@local` for `enabled_by_email`.

## Cost

Negligible — shell + jq, no agent spawns.
