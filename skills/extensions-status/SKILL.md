---
name: extensions-status
description: "Print enabled extension packs with evidence freshness and waiver counts. Usage: /extensions status"
user-invocable: true
arguments: "(none)"
priority: 50
trigger: "extensions status|extension status|compliance status|pack status"
---

# /extensions status

Print a per-pack summary: which packs are enabled, when each enabled, when its evidence report was last regenerated, and how many waivers are active against it. A health line at the top calls out anything that needs attention.

Compared to `/extensions list`: list shows ALL packs on disk (including disabled). Status shows ONLY enabled packs but with operational detail (evidence freshness, waiver count, conflict log presence).

## Process

1. **Read `.claude/extensions/.enabled.json`**. If absent, print: `No extensions enabled in this project. Run /extensions list to see available packs and /extensions enable <pack> to opt in.` and exit 0.

2. **For each currently-active enabled entry** (`.enabled[] | select(.disabled_at == null and .enabled != false)`):
   - Read `enabled_at`, `version`.
   - Stat `.claude/extensions/{pack-kebab}/evidence-report.md` — capture mtime (or `(never)` if missing).
   - Count `.waivers[]` filtered to this `pack_id`.
   - Check for `.claude/extensions/{pack-kebab}/conflict-log.md` — capture line count or `(no conflicts)`.

3. **Print the status table**:

```
EXTENSIONS STATUS
─────────────────
3 packs enabled · 2 evidence reports current · 1 waiver active

PACK                              VERSION   ENABLED         EVIDENCE          WAIVERS  CONFLICTS
security/baseline                 1.0.0     2026-05-25T01Z  2026-05-26T15Z    1        2 entries
testing/property-based            1.0.0     2026-05-25T01Z  2026-05-26T15Z    0        (none)
security/baseline                 1.0.0     2026-05-25T00Z  (never)           0        (none)
```

4. **Health line** before the table:
   - Count packs where evidence-report.md is missing OR older than the most recent commit on the current branch (`git log -1 --format=%cI HEAD`).
   - If any are stale: `⚠ {N} packs have stale or missing evidence — run /pr (or /pr --skip-qa) to regenerate.`
   - If conflicts exist: `ℹ {K} unresolved rule conflicts auto-resolved by restrictiveness — see {first conflict log}.`
   - If neither: `✓ All evidence current.`

## Shared deterministic implementation

Use the host-neutral Python helper for every state read or mutation described above.
Resolve `extensions.py` from the first existing library: this installation's `skills/_lib/`
(`$CLAUDE_PLUGIN_ROOT/skills/_lib/` for plugins), project `.claude/skills/_lib/`,
project `.agents/skills/_lib/`, or toolkit `skills/_lib/`. Run from the actual project:

```text
python3 <resolved-library>/extensions.py --project <actual-project-root> status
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

- **`.enabled.json` absent**: friendly hint pointing to `/extensions list` and `/extensions enable`.
- **All entries disabled**: print `No active extensions` and exit 0.
- **Not in a git repo** (no `git log`): freshness check is skipped — evidence rows print without the stale comparison; health line says `(no git ref — freshness check skipped)`.
- **`stat` flag differences (macOS vs Linux)**: both `-f %m` (BSD) and `-c %Y` (GNU) tried; if both fail, the row shows `(unreadable)` and the pack is counted as stale.

## Cost

Negligible — shell + jq.
