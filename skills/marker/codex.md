# Timeline marker in Codex

Use the bundled helper with the user's actual label:

```sh
python3 <this-skill>/scripts/marker.py "<label>"
```

It uses an explicitly provided `--session-id`, `ARTH_SESSION_ID`, the observed
Codex `CODEX_THREAD_ID`, or a Claude/OTEL session identity. If unavailable, obtain
the actual current thread ID from runtime events and pass `--session-id`; never
invent an ID or select the newest session on disk. `CODEX_SESSION_ID` can identify
a root session rather than the current thread and is deliberately not substituted.

`recorded` means the configured Arth dashboard accepted the marker. `queued` means
only that it was appended to the shared local queue because delivery failed; do
not claim dashboard visibility. Report an explicit failure if neither operation
succeeds. Do not enable hooks or change trust to record a marker.
