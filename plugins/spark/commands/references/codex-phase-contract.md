# Codex calibration phase contract

This reference summarizes the portable calibration contract for `$calibrate`. The
canonical Claude workflow is `skills/calibrate/SKILL.md`; Claude tools, Claude
configuration writes, and native hook behavior do not transfer to Codex.

## Select a mode

- No mode: run `status` first; choose `full` when no profile exists and `rescan`
  otherwise.
- `full`: inspect the current project and create or reconcile its profile and shared
  knowledge.
- `rescan`: inspect current source again, update stale facts, and report changed or
  removed findings while preserving authored knowledge.
- `recommend`: read current evidence and report suggestions without writing or
  installing anything.
- `status`: report profile/knowledge presence, source evidence, and staleness only.
- `best-practices`: extract project-local practices from source. Industry research is
  unavailable unless an allowed research source/tool is actually available.

Status and recommend are read-only. Full/rescan may update only the shared profile
and knowledge materials and derived graph, plus disposable drafts. Do not change
source, tests, host configuration, or install tools unless the user explicitly chooses
those changes after seeing recommendations.

## Gather and reconcile evidence

Inspect tracked source, manifests, tests, CI, architecture, project instructions, and
existing profile/knowledge. Cite repository paths for observed claims. Distinguish
observed facts from proposals, keep unknowns unknown, and preserve user-authored
constraints verbatim. If native Codex delegation is unavailable, perform the scanner,
evaluator, and profiler roles inline; never claim a specialist was spawned when it
was not. A rescan compares findings against existing profile/knowledge and reports
removed as well as added or changed facts.

The profile should describe architecture, stack, conventions, tests, domain, external
integrations, deployment/CI and workflow recommendations supported by evidence. Do
not copy machine-specific credentials or secrets into it. Recommendations are
advice; they are not installation approval.

## Shared material and concurrency contract

Both Claude and Codex consume one canonical project profile at
`.claude/project-profile.md` and the same shared knowledge under
`.claude/knowledge/shared/` (conventions, domain, patterns, decisions, vocabulary).
Use `scripts/shared-knowledge.py` for reads and writes; do not create `.agents`
knowledge or a second profile. A scoped Arth memory store is the same material only
when `runtime-context.py` resolves it for this project. Memory-off mode means local
files only; it does not authorize remote reads or writes.

For every material update, read it first and retain its reported path and SHA256.
Draft outside the material, then write using that exact digest with
`write PROJECT --material NAME --content-file DRAFT --expected-sha256 HASH`. Use
`missing` only when the read reported missing. If the expected digest conflicts,
reread and reconcile; never overwrite a newer edit. Refuse to migrate when local and
store copies conflict until their contents are reconciled.

## Graph and memory

After shared knowledge changes, run `graph-build PROJECT` and then
`graph-query PROJECT --query QUERY` for a real constraint from the updated knowledge.
Both operations use the existing `.claude/knowledge` data. Missing Bash/jq, a failed
build, or a query that does not retrieve the cited constraint is incomplete
verification. The graph is a local derived index; it is not the authoritative
knowledge store and is not itself proof of synchronized memory.

Hydrate, push, and OKF export are conditional on the existing Arth memory procedures
and an actually available authorized CLI/MCP integration. Preserve its configured
scope and opt-in requirements. Do not infer successful synchronization from local
files or configuration. If a required integration is absent, leave that phase
incomplete and say so.

## Installation and completion

Present recommendations before changing installation. If the user chooses to install
Arth categories, use `arthai setup --both --claude-categories CATEGORY[,CATEGORY...]
PROJECT` so both native adapters receive the same approved category set. Add
`--include-preview` only when the user explicitly opts into preview adapters. Check
the result for both hosts; a partial install is not complete. Add `--codex-hooks`
only if the user explicitly approved native hook registration. It does not activate
trust; the exact Codex definitions still need `/hooks` review. Do not run this for
status, recommend, best-practices, or a skip-install choice. Do not install
Claude-only MCP/settings or edit `CLAUDE.md` from Codex. Preserve existing
host-authored files and settings. Project-specific custom agents/skills require
native host formats and explicit approval; do not copy Claude agent files into Codex.
For approved project-specific agents or skills, provide the shared portable
instructions to `arthai project-artifacts create PROJECT DRAFT.json` so both native
files are created together. Preserve conflicts reported by the helper and report an
unsupported capability rather than generating a misleading Codex agent.

At completion, read the generated profile and shared materials through
`runtime-context.py PROJECT --harness claude-code --read` and
`runtime-context.py PROJECT --harness codex-cli --read`. Compare paths and contents,
confirm the evidence against the repository, and report each completed, skipped, or
failed phase with its artifacts. A present profile alone is not proof that
calibration completed.
