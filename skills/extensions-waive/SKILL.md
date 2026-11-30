---
name: extensions-waive
description: "Waive a specific extension rule with a written rationale. Usage: /extensions waive <pack_id>/<rule_id> \"reason\""
user-invocable: true
arguments: "<pack_id>/<rule_id> \"<reason>\""
priority: 50
trigger: "extensions waive|waive rule|waive extension|extension waiver|skip rule"
---

# /extensions waive {pack_id}/{rule_id} "reason"

Append a waiver entry to `.claude/extensions/.enabled.json`. Waivers tell `code-reviewer` to NOT flag a specific rule as BLOCKING for this project, and they appear in the evidence report with status `waived` and the supplied rationale.

This is the **user override mechanism** for LD-3 — when the most-restrictive auto-resolution surfaces a rule that doesn't apply to this project, the user resolves it here.

## Process

1. **Parse args**:
   - `$1` = `<pack_id>/<rule_id>` — e.g., `security/baseline/SECURITY-01`. Split on the LAST `/` (rule IDs contain hyphens, pack IDs contain a single `/`).
     - Actually: `pack_id` is `<domain>/<name>` (always 2 segments). `rule_id` is the last segment after the third `/`. Parse as: pack_id = first 2 segments, rule_id = remainder.
   - `$2` = quoted reason string. Required.

2. **Validate the pack is enabled**: read `.enabled.json`, confirm `pack_id` appears in `.enabled[]` with no `disabled_at` (or the most-recent entry is active). If not enabled, print: `Cannot waive a rule in a pack that isn't enabled. Run /extensions enable {pack_id} first.` and exit 1.

3. **Validate the rule exists** in the pack's `<name>.md`: grep for `^## Rule {rule_id}:`. If missing, print: `Rule {rule_id} not found in {pack_id}. Run /extensions list to see rules.` and exit 1. (We don't need to enumerate rules in /extensions list output for MVP — the message just points users to the pack's `.md` file.)

4. **Duplicate-waiver check**: if `.waivers[]` already contains `{pack_id, rule_id}`, print: `Waiver for {pack_id}/{rule_id} already exists (reason: {existing_reason}).` and exit 0. Idempotent.

5. **Append the waiver**:
   ```json
   {"pack_id": "<pack_id>", "rule_id": "<rule_id>", "reason": "<reason>", "waived_at": "<iso8601>", "waived_by_email": "<git user.email>"}
   ```

6. **Confirm**:
   ```
   Waived {pack_id}/{rule_id} — "{reason}".
   This rule will appear as 'waived' in the next evidence report.
   To revoke: edit .claude/extensions/.enabled.json and remove the entry from .waivers[].
   ```

## Shared deterministic implementation

Use the host-neutral Python helper for every state read or mutation described above.
Resolve `extensions.py` from the first existing library: this installation's `skills/_lib/`
(`$CLAUDE_PLUGIN_ROOT/skills/_lib/` for plugins), project `.claude/skills/_lib/`,
project `.agents/skills/_lib/`, or toolkit `skills/_lib/`. Run from the actual project:

```text
python3 <resolved-library>/extensions.py --project <actual-project-root> waive <domain/name/EXACT-RULE-ID> --reason "<written rationale>"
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

- **Pack not enabled**: exit 1, point user to /extensions enable.
- **Rule ID not in pack**: exit 1, point user to the pack's `.md` file.
- **Duplicate waiver**: exit 0 (idempotent), no rewrite, no duplicate row in evidence report.
- **No `git user.email`**: record `unknown@local` for `waived_by_email`.

## How waivers flow into the evidence report

`skills/_lib/evidence-writer.sh` reads `.waivers[]` and renders waived rules as:

```
| SECURITY-01 | waived | (waived) | {reason from waiver} |
```

instead of the default `satisfied | verified by code-reviewer ...` row.

## Cost

Negligible — shell + jq.
