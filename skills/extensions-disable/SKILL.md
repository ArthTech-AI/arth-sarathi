---
name: extensions-disable
description: "Disable a previously enabled compliance extension pack. Usage: /extensions disable <pack_id> <reason>"
user-invocable: true
arguments: "<pack_id> <reason>"
priority: 50
trigger: "extensions disable|disable extension|disable pack|opt out"
---

# /extensions disable {pack_id} [reason]

Mark a pack as disabled in `.claude/extensions/.enabled.json` and archive its current evidence report. Disabled packs do not contribute rules to skill prompts on subsequent runs. Audit trail is preserved (the original `enabled` entry is updated, not deleted).

## Process

1. **Parse `pack_id`** from `$1`. Required.
   **Parse `reason`** from `$2` (optional, free-text). If absent, prompt via `AskUserQuestion`:
     - Question: "Why are you disabling {pack_id}? (Required for audit trail.)"
     - Options:
       - "Out of scope for this project" — common case
       - "Re-enabling later under different scope" — flags as temporary
       - "Other (free text)" — user types reason in 'Other'
       - "Cancel / exit"
   If Cancel: print `Disable cancelled.` exit 0.

2. **Validate the pack is currently enabled** by reading `.claude/extensions/.enabled.json`. If `pack_id` is not in `.enabled[]` (or its most-recent entry already has `disabled_at`), print: `Pack {pack_id} is not currently enabled.` and exit 0.

3. **Update the most-recent enabled entry** with `disabled_at: <iso8601>` and `disabled_reason: <reason>`. Do not delete the entry — EC-5 requires the audit trail be preserved for potential re-enable.

4. **Archive existing evidence report**:
   - If `.claude/extensions/{pack-kebab}/evidence-report.md` exists, move it to `.claude/extensions/{pack-kebab}/archive/{disabled_at_timestamp}/evidence-report.md`. Per EC-5.
   - If no evidence report exists yet, skip silently.

5. **Confirm** to the user:
   ```
   Disabled {pack_id} (reason: {reason}).
   Evidence archived to .claude/extensions/{pack-kebab}/archive/{timestamp}/.
   To re-enable: /extensions enable {pack_id} — new evidence will regenerate from scratch.
   ```

## Shared deterministic implementation

Use the host-neutral Python helper for every state read or mutation described above.
Resolve `extensions.py` from the first existing library: this installation's `skills/_lib/`
(`$CLAUDE_PLUGIN_ROOT/skills/_lib/` for plugins), project `.claude/skills/_lib/`,
project `.agents/skills/_lib/`, or toolkit `skills/_lib/`. Run from the actual project:

```text
python3 <resolved-library>/extensions.py --project <actual-project-root> disable <domain/name> --reason "<written rationale>"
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

- **`.enabled.json` absent**: nothing to disable, exit 0 with notice.
- **Pack not in enabled list**: exit 0 (idempotent).
- **Pack present but already disabled**: exit 0 (idempotent).
- **No evidence report on disk**: archive step is skipped silently — no error.
- **Re-enable later (EC-5)**: `/extensions enable {pack_id}` detects the prior `disabled_at` entry, appends a new entry with `re_enabled_at`, and regenerates evidence from scratch.

## Cost

Negligible — shell + jq.
