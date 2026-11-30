# Engagement tracker for Codex

Use the complete shared workflow at [references/arth-source.md](references/arth-source.md)
for the `engagement.json` schema, dashboard and log formats, phase/milestone rules,
date calculations, and edge cases. This adapter defines evidence use and safe Codex
interaction.

## Resolve client and tracker evidence

Parse `/engagement-tracker <client-name> <--action status|update|milestone>`; the
action defaults to `status`. Resolve the named client to the project-relative
`clients/<slug>/` directory. Read `profile.json`, `engagement.json` when present, and
only the relevant `tracking/status.md`, `tracking/updates.md` and
`tracking/milestones.md`. Follow project `AGENTS.md` and shared `CLAUDE.md` instructions
when present. Do not read credentials or `.env` values.

Treat those files as the source of truth. Do not invent phases, milestone completion,
owners, dates, blockers, RAG, status changes, KPIs, or trends. Calculate the source
workflow's metrics from actual `engagement.json` values and the current date. Cite the
tracker file and field behind material claims. Only describe a trend when multiple
dated tracker entries support it; otherwise say there is not enough tracker history.
The source schema has no per-dimension RAG or milestone owner fields: mark those as
untracked unless dated evidence in the tracker supplies them. Do not infer RAG from
missing values. Report missing client profile or malformed tracker JSON and stop
before attempting a write.

If `engagement.json` is absent, do not silently initialize it. Ask for the start date
and target end date required by the shared schema, plus any missing client name needed
to initialize it. Do not generate or save the default engagement schema until the
user has reviewed it and explicitly said to save.
On an explicitly approved first-run save, create the complete shared `engagement.json`
schema, `tracking/status.md`, `tracking/updates.md`, and `tracking/milestones.md`. Start
the two logs with a short heading stating that no entries have been recorded yet.

## Actions

### Status (default)

Build the complete ASCII dashboard from current profile/config/log evidence, using the
source workflow's template and formulas. Use the actual report date. Show the dashboard
in the response. If a KPI, owner, detailed RAG dimension, or trend lacks evidence,
label it unavailable or untracked instead of filling the sample value. If the saved
dashboard is stale, show the regenerated preview. Ask whether to save it; do not write
anything until the user explicitly says to save.

### Update

Use update details supplied inline. Ask only for details needed to produce the
source-format entry that are absent: activities, decisions, risks/issues, next steps,
and notes. Use an author only if the user supplies one. Read the current phase and
status from the tracker; if missing, leave them unknown or ask when required. Use
today's date unless the user explicitly supplies a valid backdate. Do not turn vague
activity into completed work or assign an owner without evidence.

Prepare and show the dated update entry, proposed `engagement.json` changes, and
regenerated dashboard. Updating requires the user to explicitly say to save after
review. Append the entry to `tracking/updates.md`; preserve all earlier entries. Update
only supported tracker fields (`updates`, `next_actions`, `blockers`, phase progress)
and preserve all unrelated JSON keys and values.

### Milestone

List the milestones exactly as stored. If the user did not identify one, ask which ID.
Verify the ID exists and is not already complete. Use an explicit `--date` if provided;
otherwise use today's date. Derive phase progress from actual milestone statuses and
follow the source phase-transition rules. Do not invent milestone description,
deliverables, outcomes, or owners; use verified files and tracker evidence or mark
these details as not recorded. Show the proposed milestone entry, config changes, and
updated dashboard. Save only after the user explicitly approves saving.

## Save boundary

The user must explicitly approve saving the preview, even when they selected `update`
or `milestone`. A request to inspect or show status is not save approval. On refusal or
without approval, leave the workspace unchanged.

For an approved save, use the installed `scripts/safe_outputs.py` helper. First run its
`snapshot` command and use the returned SHA256 values as optimistic concurrency checks.
Then pass the helper a JSON object with the complete contents for only the files being
changed and their expected SHA256 values. Use its `--authorized` write mode only after
the user's explicit approval. The helper constrains writes to `engagement.json`,
`tracking/status.md`, `tracking/updates.md`, and `tracking/milestones.md` under this
client; it rejects symlinked paths and concurrent edits. Updates and milestones are
append-only. Never write those files directly or use shell redirection. If the helper
refuses, reread the tracker and reconcile; do not retry with stale content.

After a successful save, report the exact client-relative paths changed and the
evidence behind the updated status and metrics.
