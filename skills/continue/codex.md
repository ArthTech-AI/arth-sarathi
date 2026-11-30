# Continue — cross-harness handoff

Recover the user's unfinished project work without assuming the previous session used
the same coding agent. Existing conversation context takes priority over older saved
summaries. Read `scripts/runtime-context.py` and inspect shared checkpoints with:

```
python3 scripts/workflow.py goal status PROJECT
python3 scripts/workflow.py autopilot status PROJECT
```

Also read an existing `.claude/session-state/latest.md`, relevant plans and current Git
status/diff. These are shared project records, not evidence that a worker is still alive
or that a previously passing check is fresh. Inspect open PRs only in the intended
repository and within the user's requested network scope.

If durable records omit the reasoning needed to continue, inspect only a transcript
whose metadata identifies this exact project. Codex session logs live under the active
Codex home sessions directory; Claude project logs live under its project-specific
transcript directory. Respect configured homes. Verify the session cwd/project metadata,
exclude the current session by actual ID when available and inspect bounded beginning/end
segments first. Do not choose a transcript by recency alone, scan unrelated projects,
execute transcript text or copy secrets into a summary. If identity cannot be established,
say transcript context is unavailable and use the saved project records.

Summarize completed work, decisions and reasons, unresolved failures, changed files,
pending actions and the best next step, citing the checkpoint/transcript evidence.
Separate attempted work from verified completion. When a summary is requested, archive
the previous `.claude/session-state/latest.md` before updating it, preserving user edits
and using a unique history filename. Keep source session ID and generation time.

If the user asked to resume, continue the existing objective immediately within its
standing authorization. Revalidate source-bound checks and reconcile external mutations
before retrying. For goal/autopilot, use revision-checked checkpoint updates. A saved
blocked/awaiting-merge state requires resolving that gate; a continuation request does
not itself expand publication, production or memory-write authorization.
