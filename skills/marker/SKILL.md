---
name: marker
description: "Drop a timeline marker into the current session for later A/B comparison. Usage: /marker \"<label>\""
user-invocable: true
arguments: "<label>"
priority: 50
---

# Marker Skill

Drop a named marker at a specific point in the session timeline. Useful for annotating
meaningful moments (e.g., "starting refactor", "bug repro confirmed") during A/B
experiments so the Arth dashboard can display them in the compare view.

## Usage

```
/marker "starting refactor"
/marker "baseline recorded"
```

## How It Works

The shared Python helper uses an explicit observed session ID (`--session-id`) or
`ARTH_SESSION_ID`, `CODEX_THREAD_ID`, `CLAUDE_SESSION_ID`, then `OTEL_SESSION_ID`.
It never guesses the newest session. `CODEX_SESSION_ID` may identify a parent
session and is not substituted for the active thread.

It posts the label and nanosecond timestamp to the configured Arth dashboard.
On delivery failure it appends to the shared local `markers.jsonl` queue. `queued`
is not dashboard delivery; if persistence also fails, report the failure.

## Execution

Resolve the installed `_lib/marker.py` helper (plugin root, project skills, or the
actual toolkit checkout) and run it with the user's label, keeping quoting intact:

```bash
python3 "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/marker.py" "${SKILL_ARGUMENTS:-}"
```

Codex uses the bundled `scripts/marker.py` from its native skill. Both call the
same helper and retain the existing shared queue format/location. A missing
session ID is an error; obtain the real active runtime ID rather than fabricating
one or using another session. No hook activation is required.

## Edge Cases

- **No session id (EC-5)**: Exits 1 with a clear error message. No file is written.
- **Engine unreachable (EC-1)**: Falls back to `markers.jsonl`; exits 0 only if the marker is queued successfully.
- **Consecutive runs (SC-9)**: Each run appends a new JSON line — no overwrite.

## Cost

Zero agent spawns. One Python helper; no model calls.
