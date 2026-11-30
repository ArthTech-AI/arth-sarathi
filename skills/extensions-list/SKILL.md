---
name: extensions-list
description: "List compliance extension packs and their status. Usage: /extensions list"
user-invocable: true
arguments: "(none)"
priority: 50
trigger: "extensions list|list extensions|list packs|show extensions"
---

# /extensions list

Print a status table of all extension packs on disk, cross-referenced against the project's `.claude/extensions/.enabled.json`.

## Process

1. **Resolve the extension root** in this order:
   - `$CLAUDE_PROJECT_DIR/extensions/` (toolkit dev)
   - `$CLAUDE_PLUGIN_ROOT/extensions/` (plugin install)
   - `.claude/extensions-installed/` (compiled bundle install)

   If none exist, print: `No extension packs installed. Add packs under extensions/<domain>/<name>/ — see extensions/PACK-AUTHORING.md.` and exit.

2. **Enumerate packs** by walking `<ext_root>/*/*/<name>.opt-in.md` (two levels: domain/name).

3. **Read enabled state** from `.claude/extensions/.enabled.json` if present:
   - Build a map `pack_id → {enabled, version, enabled_at}`.
   - Missing file → all packs render as `disabled`.

4. **Print the table** in this format (Markdown when rendered, plain when piped):

```
PACK                              STATUS     VERSION   RESTRICT  SOURCE     ENABLED AT
security/baseline                 enabled    1.0.0     3         aidlc      2026-05-25T00:30Z
testing/property-based            disabled   1.0.0     2         aidlc      —
```

   For each pack, read frontmatter from `<name>.opt-in.md` (`pack_id`, `version`, `source`, `restrictiveness`) — use the same yq-free awk extraction used by `skills/_lib/extensions-context.sh`.

5. **Print a one-line footer** with totals: `4 packs available · 2 enabled · 0 waivers active`. Read waivers count from `.waivers[]` length in `.enabled.json`.

## Shared deterministic implementation

Use the host-neutral Python helper for every state read or mutation described above.
Resolve `extensions.py` from the first existing library: this installation's `skills/_lib/`
(`$CLAUDE_PLUGIN_ROOT/skills/_lib/` for plugins), project `.claude/skills/_lib/`,
project `.agents/skills/_lib/`, or toolkit `skills/_lib/`. Run from the actual project:

```text
python3 <resolved-library>/extensions.py --project <actual-project-root> list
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

- **`.enabled.json` missing**: all packs show `disabled`, no error.
- **Python helper missing**: report the missing dependency; do not print an invented disabled state.
- **No packs on disk**: print the install hint and exit 0.
- **Pack with malformed frontmatter**: render `?` for missing fields, do not abort.

## Cost

Negligible — pure shell, no agent spawns.
