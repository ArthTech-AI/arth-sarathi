# QA learning review

Review this project's QA knowledge at `.claude/qa-knowledge/` (the shared project
store used by the repository's QA workflows). Do not read a provider-specific copy.
The default `/qa-learn` request is read-only. If the directory is absent, report:
“QA knowledge base not initialized. Run `/qa commit` or `/qa full` to start
accumulating knowledge.” Do not create it.

For the default review, first run `python3 <skill-directory>/qa_learn.py <project>`
to inventory the shared store without changing it. Use the reported incident
classifications and candidate paths as evidence, then inspect any ambiguous entry.
For the default review, count incident files and classify each from its frontmatter
`status` (`covered` or `uncovered`); list promoted-test provenance paths and their
`test_file` values; count bug-pattern and coverage-gap entries from their actual
Markdown structure; and count challenger-log attacks and hits from the log's actual
records. State when an entry or hit rate cannot be determined reliably. Present the
metrics in a table with counts and concise details. Do not edit, normalize, or repair
the knowledge base while reporting stats.

Include Arth Decisions decision metrics only when the packaged runtime is available and
`bash <skill-directory>/scripts/decisions.sh status` reports `shadow` or `enforce`. In that
case run `stats` and summarize its per-question/backend rows, outcomes, agreement
when applicable, fitted-threshold precision and recommendation. If status is `off`,
omit the row. If the script is missing or fails, report Arth Decisions metrics as unavailable;
never infer that the layer is off from a failed invocation. Do not change Arth Decisions mode,
locks, calibration data, or decision rows.

For an explicit `/qa-learn prune` request, inspect candidates before changing
anything. Remove only covered incidents older than 30 days, and only when their
frontmatter date and status are clear. Remove promoted-test provenance only when its
recorded test path is project-relative, remains inside this project, and the test
file is absent. Remove a coverage gap only after verifying current tests cover it;
if the relationship is ambiguous, retain it and report why. Trim challenger-log
entries older than 90 days only when their dates are parseable, preserving malformed
or undated content. Never prune `.claude/qa-knowledge/decisions.jsonl` or other
Arth Decisions calibration data. Make no changes outside `.claude/qa-knowledge/`; summarize
every changed or retained candidate. If the user did not request `prune`, do not
perform these edits.

Do this review in the current session. Do not spawn agents, claim QA workers ran,
promote tests, run a QA audit, or modify application/test source as part of the
knowledge review.
