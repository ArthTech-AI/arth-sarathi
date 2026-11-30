# Calibrate a project for Arth

Run in the current Codex session. Preserve the user's selected mode: full, rescan,
recommend, status, or best-practices. Without a mode, rescan when a profile exists;
otherwise full. Read `references/arth-source.md` for the complete calibration phase
procedure and templates; read `references/codex-phase-contract.md` for Codex-specific
runtime and shared-material rules. Claude model names, Agent tool calls and managed CLAUDE.md
installation are host-specific: use available native agents, or do their roles in
this session; use the Codex toolkit installer for Codex configuration.

First run `python3 scripts/shared-knowledge.py status PROJECT` using the script
relative to this skill directory. This reports the same `.claude/project-profile.md`,
shared knowledge and configured org exports that Claude uses. Those paths are shared
project data, not a request to install a second Claude runtime. Keep one authoritative
copy. Memory off means local materials; it does not enable remote retrieval or writes.

For status/recommend, report evidence and staleness without changing files or wiring
servers. For full/rescan, inspect tracked source, manifests, tests, CI, architecture,
existing constraints and conventions. Follow scanner → evaluator → profiler roles;
parallelize only independent evidence gathering when native delegation is available.
Separate observed practices from proposed improvements, cite source paths, preserve
user-authored corrections, and record uncertainty rather than inventing stack facts.
Rescan reconciles changed evidence and reports removals as well as additions.

Write the profile and the five shared KB materials (conventions, domain, patterns,
decisions, vocabulary) through `scripts/shared-knowledge.py`: `read PROJECT
--material profile` returns a path and SHA256; `write PROJECT --material profile
--content-file DRAFT --expected-sha256 HASH` updates that same material. Use `missing`
only when read reported missing. On a conflict reread and reconcile; never overwrite
newer material or create a parallel `.agents` knowledge store. A conflicting local
and memory-store copy requires reconciliation before migration. Global/store writes
may require the host's normal filesystem permission.

Use `graph-build PROJECT` after KB changes, then `graph-query PROJECT --query TASK`
to check an actual retrieved constraint against its source. Missing Bash/jq or
failed graph build is an explicit incomplete verification, not a successful graph.
For memory hydrate/push and OKF exports, use the existing shared memory procedures
and actual available CLI/MCP tools from the reference; preserve configured scope,
tier, opt-in writes and authorization. Do not say knowledge is synchronized without
successful service evidence. Native agents can do installer and best-practices roles;
install only tools appropriate to Codex and the requested project.

If the user approves installing Arth categories during full/rescan, install both
native host adapters from the same approved category set. Invoke
`arthai setup --both --claude-categories CATEGORY[,CATEGORY...] PROJECT` (add
`--include-preview` only when the user explicitly opted into preview adapters and
`--codex-hooks` only when the user explicitly approved native hook registration).
The latter leaves Codex trust and activation pending for `/hooks` review.
This runs the Claude installer and Codex installer independently and reports each
result; if either fails, report partial installation and do not call setup complete.
Do not run this for status, recommend, best-practices, or skip-install choices.
Project-specific custom agents/skills must be authored in each host's native format
and only after explicit approval; do not copy Claude agent files into Codex.
When the user approves a project-specific agent or skill, prepare portable
`name`/`description`/`instructions` in a temporary JSON draft and use
`arthai project-artifacts create PROJECT DRAFT.json` (or the packaged
`node bin/cli.js project-artifacts create ...` command). This creates both host
formats, preserves existing files, and reports conflicts without overwriting them.

Finish by independently reading the generated profile and KB using
`runtime-context.py PROJECT --harness claude-code --read` and again with
`--harness codex-cli`. Verify the material paths/content agree, evidence matches the
repository, and user-authored host instructions remain intact. Report which phases
completed, actual artifacts and any unavailable integration. Do not infer full
calibration from the mere existence of a profile file.
