---
name: calibrate
description: "Deep-learn a project and configure the full toolkit — scans code patterns, recommends MCP servers/agents/skills/workflows, installs everything. The single entry point for project adaptation. Usage: /calibrate <full|rescan|recommend|status|best-practices>"
user-invocable: true
arguments: "<full|rescan|recommend|status|best-practices>"
priority: 50
verifier-hints: '{"input":["project"],"output":[".claude/project-profile.md"],"checks":["file-exists-recent"]}'
trigger: "calibrate|setup toolkit|configure toolkit|learn my project|adapt toolkit"
---

# /calibrate — Project Learning & Toolkit Adaptation (Orchestrator)

The single entry point that makes the toolkit deeply understand a new project and configures
everything to fit. This orchestrator spawns specialized sub-agents for each phase of calibration.

## When to Use

- **First time**: New user installs the toolkit on their project → run `/calibrate`
- **Rescan**: Project has evolved significantly → run `/calibrate rescan`
- **After major changes**: New framework, new service, new team member → `/calibrate rescan`

## Argument Parsing

| Input | Action |
|-------|--------|
| `/calibrate` | Full calibration if never run; **auto-rescan** if already calibrated |
| `/calibrate full` | Force full calibration even if already calibrated |
| `/calibrate rescan` | Explicit rescan — update project-profile.md, show what changed |
| `/calibrate recommend` | Show recommendations without installing (read-only) |
| `/calibrate status` | Show current calibration state — what's installed, what's stale |
| `/calibrate best-practices --source local` | Extract best practices from codebase |
| `/calibrate best-practices --source industry` | Generate industry best practices for detected stack |

## Phase 0: Prior Calibration Detection (inline — runs before any sub-agent)

Before spawning any sub-agent, check if this project has already been calibrated:

```bash
test -f "$CLAUDE_PROJECT_DIR/.claude/project-profile.md"
```

| Input | profile exists? | Action |
|-------|----------------|--------|
| `/calibrate` | No | Full calibration |
| `/calibrate` | Yes | Auto-switch to rescan |
| `/calibrate full` | Either | Force full calibration |
| `/calibrate rescan` | Either | Rescan (diff + update) |
| `/calibrate recommend` | Either | Evaluator → recommend (read-only) |
| `/calibrate status` | Either | Inline status check — no sub-agents |
| `/calibrate best-practices` | Either | Standalone best-practices agent |

**If auto-switching to rescan**, render the **A1 mode line** (v4 ladder) so
the user sees what we picked, why, the cost spread, and how to switch:

```bash
COUNT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/usage-counter.sh" increment calibrate)
TIER=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/usage-counter.sh" should-show-ladder calibrate)
```

**Case 1 — User passed mode arg explicitly** (`/calibrate full|rescan|recommend|status|best-practices`):
```
⚙️ /calibrate {MODE} · {MODE} from your input
```
Single line — explicit choice, no ladder.

**Case 2 — Auto-rescan fired AND `TIER=flashy`** (first 3 uses or after 30 days):
Render the boxed ladder:
```
╭─ ⚙️ /calibrate · rescan mode picked ─────────────────────────────
│  Why picked: project was calibrated on {date} — diffing instead of re-running full
│
│  Modes:  → rescan          diff + update profile       ~35u (picked)
│            status           inline state check          ~5u
│            recommend        read-only suggestions       ~12u
│            best-practices   generate/extract            ~18u
│            full             scanner + evaluator + ...   ~57u
│
│  Switch:  Ctrl-C, ↑, append `status|recommend|best-practices|full`, Enter
╰──────────────────────────────────────────────────────────────────
```
(Picked first; remaining modes in cost-ascending order. `u` = tier-weighted units — Haiku=1, Sonnet=7 — same scale as the Cost section.)

**Case 3 — Auto-rescan fired AND `TIER=dim`** (steady-state):
```
⚙️ /calibrate rescan · last calibrated {date} · [?] modes
```

**Case 4 — First-time calibration** (no profile, full mode auto-picked):
Always render flashy box (ignore `TIER`) — first-time users especially benefit
from seeing the ladder:
```
╭─ ⚙️ /calibrate · full mode picked ───────────────────────────────
│  Why picked: no .claude/project-profile.md found — first calibration
│
│  Modes:  → full             scanner + evaluator + ...  ~57u (picked)
│            recommend        read-only suggestions       ~12u
│            best-practices   generate/extract            ~18u
│
│  Switch:  Ctrl-C, ↑, append `recommend|best-practices`, Enter
╰──────────────────────────────────────────────────────────────────
```
(Picked first; remaining modes in cost-ascending order. `u` = tier-weighted units — Haiku=1, Sonnet=7 — same scale as the Cost section.)

**Managed block check (belt-and-suspenders):**
Run this block exactly as written. It is the only writer of the managed block
in /calibrate, and it is idempotent: it appends the block only when the start
marker is absent, and never touches a CLAUDE.md that git tracks (same rule as
the SessionStart setup hook). Do not add, copy or rewrite the block any other
way: when it prints `BLOCK_PRESENT`, CLAUDE.md already has it.
```bash
CMD="${CLAUDE_PROJECT_DIR:-$PWD}/CLAUDE.md"
MANAGED_START="<!-- >>> claude-agents toolkit (DO NOT EDIT THIS BLOCK) >>> -->"
MANAGED_END="<!-- <<< claude-agents toolkit <<< -->"
TPL="$(r="${CLAUDE_PLUGIN_ROOT}"; echo "${r:-$HOME/.claude-agents}")/templates/CLAUDE.md.managed-block"
if [ ! -f "$CMD" ]; then echo "NO_CLAUDE_MD"
elif grep -qF "$MANAGED_START" "$CMD"; then echo "BLOCK_PRESENT"
elif git -C "$(dirname "$CMD")" ls-files --error-unmatch -- CLAUDE.md >/dev/null 2>&1; then echo "BLOCK_SKIPPED_TRACKED"
elif [ ! -f "$TPL" ]; then echo "BLOCK_TEMPLATE_MISSING"
else { printf '\n%s\n' "$MANAGED_START"; cat "$TPL"; printf '%s\n' "$MANAGED_END"; } >> "$CMD" && echo "BLOCK_ADDED"; fi
```

Run `/scan` first if CLAUDE.md has `<!-- TODO -->` placeholders or doesn't exist.

## Phase 0d: Knowledge store + memory hydrate gate (inline)

Two things happen here. First — **always** — establish the local **knowledge store** so
calibrate's output (KB, profile, OKF) lands in one consistent place; second — **only when
arth-memory is configured** — decide hydrate-vs-generate.

**Always: establish the store + symlinks.** The toolkit keeps knowledge in a single local
store (`~/.arthai/memory/<scope>/`, configurable) shared across every repo, and points
`.claude/{knowledge,project-profile.md,okf}` at it via **gitignored symlinks**. This runs even
when memory is NOT configured (it's pure bash) — so the location is identical on or off, and
knowledge is never committed per-repo. Sub-agents that write `.claude/knowledge/**` then write
straight into the store.

```bash
LIB="$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-memory.sh"
ROOT="${CLAUDE_PROJECT_DIR:-$PWD}"
SCOPE="$(cd "$ROOT" && git remote get-url origin 2>/dev/null \
  | sed -E 's#\.git$##; s#.*[:/]([^/]+/[^/]+)$#\1#' | tr '[:upper:]' '[:lower:]')"
SCOPE="${SCOPE:-$(basename "$ROOT" | tr '[:upper:]' '[:lower:]')}"

# Establish store dir + gitignored .claude symlinks BEFORE any sub-agent writes.
[ -f "$LIB" ] && bash "$LIB" ensure-store "$SCOPE" "$ROOT" >/dev/null

MEM="not_configured"
[ -f "$LIB" ] && MEM="$(bash "$LIB" status)"

COUNT=0
[ "$MEM" = "configured" ] && COUNT="$(bash "$LIB" scope-count "$SCOPE" "$ROOT")"
```

The hydrate gate below only applies to **full** and (auto-)**rescan** modes;
`status`/`recommend`/`best-practices` are unaffected (but the store is still established).

Decision:

| Memory | `COUNT` for this scope | Action |
|--------|------------------------|--------|
| not configured | — | **GENERATE** — proceed to the normal full/rescan flow below. |
| configured | `0` (empty) | **GENERATE then PUSH** — run the normal flow; Phase 5c pushes the result into memory. |
| configured | `> 0` (populated) | **HYDRATE** — pull the knowledge, skip all generation, still wire the toolkit. |

**HYDRATE path** (when `COUNT > 0`):

```bash
bash "$LIB" hydrate "$SCOPE" "$ROOT"
```

This materializes the knowledge bundle into the global folder
`~/.arthai/arth/<scope>/` and points `.claude/knowledge` + `.claude/project-profile.md`
at it via gitignored symlinks (knowledge is never committed per-repo). Then:

- **SKIP** Phase 1 (scanner), Phase 2 (evaluator), Phase 3 (profiler), Phase 5
  `calibrate-knowledge` + `calibrate-best-practices` — all the expensive generation.
- **STILL RUN** Phase 5 `calibrate-installer` (MCP servers, toolkit categories, custom
  agents/skills, CLAUDE.md managed block) and Phase 5b (build the local `graph.jsonl` from
  the hydrated KB via `kg-ingest.sh --rebuild`). A fresh clone still needs its local toolkit
  wired even though the knowledge came from memory.
- Then jump to Phase 6 (Verify) and report:

```
✓ Hydrated from arth-memory (0 generation tokens)
  scope:     {SCOPE}
  items:     {COUNT} live  ·  materialized → ~/.arthai/arth/{safe-scope}/
  wired:     MCP servers, agents/skills, graph.jsonl
Knowledge came from the org memory — no scan/LLM ran.
```

If `hydrate` exits non-zero (no bundle present even though typed items exist — e.g. memory
was seeded by an older import without `--bundle`), fall back to **GENERATE then PUSH**.

## Phase Dependency DAG

```
/calibrate full:
  Phase 0 (inline) → Phase 0d memory gate (inline) →
    HYDRATE (memory populated):  Phase 5 installer only + Phase 5b build graph → Phase 6 Verify
    GENERATE (memory empty/off):  Phase 1 scanner → Phase 2 evaluator → Phase 3 profiler → Phase 4 Recommend (inline) → Phase 5 installer + knowledge + best-practices (parallel) → Phase 5b build knowledge graph (inline) → Phase 5b-OKF emit OKF bundle (inline, if CLI present) → Phase 5c push to memory (inline, if configured) → Phase 6 Verify (inline) → Phase 7 completion-verifier

/calibrate rescan:
  Phase 0 (inline) → Phase 1 scanner → Phase 2 evaluator → Phase 3 profiler (diff mode) → Phase 4 Recommend (inline) → Phase 4b Composition Integration → Phase 4c Tech-Debt Audit

/calibrate recommend:
  Phase 0 (inline) → Phase 2 evaluator (reads existing profile) → Phase 4 Recommend (inline)

/calibrate status:
  Phase 0 (inline) → inline status report (no sub-agents)

/calibrate best-practices:
  Phase 0 (inline) → calibrate-best-practices agent (standalone)
```

## Phase classification — what goes to memory vs what stays local

**Principle:** anything that is **valuable shared knowledge** (global to the codebase, useful
for KB/KG and for querying via `compile_context`/`constraint_check`) goes **to memory** — it's
generated once, pushed, and hydrated by everyone. Everything that is **machine-specific,
derived, or point-in-time** stays **local and runs exactly as it does today** — it is never
pushed to memory and is never hydrated (each machine produces its own).

This is what makes hydrate cheap: a teammate pulls the shared knowledge (0 tokens) but still
gets their machine wired and their current-code analyses run fresh.

| Output / phase | Class | To memory? | Why |
|---|---|---|---|
| `project-profile.md` (architecture, conventions, domain, testing patterns) | **shared** | ✅ push + hydrate | durable codebase knowledge, same for everyone |
| `.claude/knowledge/shared/*` (conventions, domain, patterns, vocabulary, decisions, critical-rules, best-practices) | **shared** | ✅ push + hydrate | the KB — the Decisions/Constraints/Facts agents query |
| `completion-failures.jsonl` | **shared** | ✅ push + hydrate | learned facts, queryable |
| Toolkit **install/wiring** (MCP servers, `settings.local.json`, CLAUDE.md managed block, `.claude` symlinks, custom agents/skills install) | **local** | ❌ runs as today | per-machine/per-clone setup; meaningless in memory |
| Evaluator **recommendations** (what to install here) | **local** | ❌ runs as today | machine-specific install choices, not knowledge |
| `graph.jsonl` (kg-ingest) | **local (derived)** | ❌ rebuilt locally | deterministic index of the hydrated KB — cheap to rebuild |
| `.claude/okf/` (OKF bundle) | **local (derived)** | ❌ rebuilt locally | a representation of the KB; regenerate via `calibrate-to-okf` |
| `.claude/knowledge/meta/*` (`change-detection.md` hashes, `stats.md`) | **local (state)** | ❌ runs as today | machine drift/stat state — regenerated against the *current* local files |
| **tech-debt** audit (Phase 4c) | **local (point-in-time)** | ❌ runs as today | analysis of the *current* code/branch on *this* machine — changes every commit, not shareable |
| current-state QA / anything scanning the working tree | **local (point-in-time)** | ❌ runs as today | reflects code state *right now*, not durable knowledge |
| `verify` / `completion-verifier` / license | **local** | ❌ runs as today | machine checks |

**How the flow honors this:**
- **Generate path → push:** Phase 5c pushes only the **shared** rows (`import-calibrate` reads the
  KB + bundles `project-profile.md` + `knowledge/**`, excluding the derived/state dirs). It never
  pushes wiring, recommendations, `graph/`, `okf/`, `meta/`, or tech-debt.
- **Hydrate path → pull + local:** pull the **shared** rows from memory (0 tokens); then **still run**
  every **local** row — installer/wiring, kg-ingest (rebuild `graph.jsonl`), OKF emit, and any
  point-in-time analysis (tech-debt) against the *actual current* code.

When adding a new calibrate phase, classify it here first: shared (hydratable) or local (always-run).

## Sub-Agent Spawn Protocol

### Load Model Policy (Single Source of Truth)

Before spawning any sub-agent, read `model-policy.yml` once — resolve from the first that exists: `${CLAUDE_PLUGIN_ROOT}/model-policy.yml` (marketplace plugin), `~/.claude-agents/model-policy.yml` (git-clone install), then `.claude/model-policy.yml` (project copy). Build:

```
POLICY[agent_key] = { "model": ..., "effort": ..., "fallback": ... }
```

Every spawn below references `{POLICY['<key>']['model'] or '<default>'}` instead of a
hardcoded tier — a change in `model-policy.yml` then propagates here with no edits.
If `model-policy.yml` is missing or unparseable, fall back to the inline defaults shown
in each spawn (`haiku`/`sonnet`) — zero regression.

### Deprecation Fallback Protocol

When spawning any agent, if the Task call returns a model-sunset/deprecation error:

1. Read `POLICY[agent_key]['fallback']`.
2. Emit to user: `⚠ <model> deprecated for <agent_key>; retrying with <fallback>`.
3. Retry the spawn with the fallback model.
4. If the retry also fails, hard-fail the skill with the error pointing to `model-policy.yml`.

### Calibration Context Block

Build this context and inject into every sub-agent's spawn prompt:

```
CALIBRATION_CONTEXT:
  mode: {full|rescan|recommend|status|best-practices}
  source_flag: {local|industry|null}  # only set for best-practices mode
  project_root: {absolute path}
  existing_profile: {contents of project-profile.md or "none"}
  claude_md: {contents of CLAUDE.md}
  phase_results:
    scanner: {output from scanner phase or "pending"}
    evaluator: {output from evaluator phase or "pending"}
    profiler: {output from profiler phase or "pending"}
```

Each sub-agent returns a structured result. Append it to `phase_results` before spawning the next phase.

### Full Calibration Flow

**Step 1: Spawn calibrate-scanner** (model: {POLICY['calibrate-scanner']['model'] or 'haiku'})
```
subagent_type: "calibrate-scanner"
prompt: "{CALIBRATION_CONTEXT}

Perform a deep project scan. Return structured results covering:
platform detection, architecture patterns, coding conventions, testing patterns,
domain model, external integrations, and environment discovery."
```

Wait for scanner to complete. Store result in `phase_results.scanner`.

**Step 2: Spawn calibrate-evaluator** (model: {POLICY['calibrate-evaluator']['model'] or 'haiku'})
```
subagent_type: "calibrate-evaluator"
prompt: "{CALIBRATION_CONTEXT}

## Scanner Results
{phase_results.scanner}

Evaluate all agents, skills, and hooks against the scan results.
Return: scored evaluation matrix, recommended workflows, identified gaps."
```

Wait for evaluator to complete. Store result in `phase_results.evaluator`.

**Step 3: Spawn calibrate-profiler** (model: {POLICY['calibrate-profiler']['model'] or 'haiku'})
```
subagent_type: "calibrate-profiler"
prompt: "{CALIBRATION_CONTEXT}

## Scanner Results
{phase_results.scanner}

## Evaluator Results
{phase_results.evaluator}

Write .claude/project-profile.md with all findings. Return the written content."
```

Wait for profiler to complete. Store result in `phase_results.profiler`.

**Step 4: Phase 4 — Recommend (inline)**
Synthesize evaluator output into a user-facing report. See "Phase 4: Recommendations" below.
Get the install choice via AskUserQuestion — see "Phase 4: Recommendations" for the exact
option set (Install all / Pick items / Skip) and the `multiSelect` "Pick items" follow-up.

**Step 5: Phase 5 — Spawn installer + knowledge + best-practices in parallel** (based on user choice)
```
# In a single message, spawn all three:
subagent_type: "calibrate-installer" (model: {POLICY['calibrate-installer']['model'] or 'sonnet'})
prompt: "{CALIBRATION_CONTEXT} + {phase_results} + {user_approved_items}"
      # For every approved Arth category install, Phase 5 must call the packaged
      # `bin/cli.js setup --both --claude-categories <approved categories> <project>`
      # once. This installs category-matched native Claude and Codex skills/agents.
      # Add `--codex-hooks` only after explicit hook-registration approval; the user
      # must separately review/trust definitions through Codex `/hooks`.
      # Keep custom MCP/config and generated project-specific agent work host-native.

subagent_type: "calibrate-knowledge" (model: {POLICY['calibrate-knowledge']['model'] or 'haiku'})
prompt: "{CALIBRATION_CONTEXT} + {phase_results}"

subagent_type: "calibrate-best-practices" (model: {POLICY['calibrate-best-practices']['model'] or 'sonnet'})
prompt: "{CALIBRATION_CONTEXT}
# source_flag defaults to 'local' in full mode — extract best practices
# from the scanned codebase. Falls back to industry defaults if the
# codebase is too small or new.

## Scanner Results
{phase_results.scanner}

Extract or generate best practices for this project. Write to
.claude/knowledge/shared/best-practices.md. Return summary of findings."
```

**Step 5b: Build the knowledge graph (inline, after the three sub-agents return)**

`calibrate-knowledge` has just seeded `.claude/knowledge/shared/*.md`. Build the
graph index from them so the kg-wired skills (planning, implement, fix, qa, pr,
review-pr, perf, ci-fix, implementation-plan, goal) can query ranked context
instead of reading the whole KB on first use. Without this, `graph.jsonl` does
not exist until the first rescan and `kg-query` no-ops.

Run AFTER all three Phase 5 sub-agents have returned (it reads the files
calibrate-knowledge wrote):

```bash
KG_INGEST="${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/kg-ingest.sh"   # plugin install: Claude Code substitutes the root at load
[ -f "$KG_INGEST" ] || KG_INGEST=".claude/skills/knowledge-graph/kg-ingest.sh"   # symlink install
bash "$KG_INGEST" --rebuild
```

Non-blocking: if the script is absent (knowledge-graph skill not installed) or
exits non-zero, log a one-line note and continue — calibration still succeeds,
the skills just fall back to raw KB reads.

**Step 5b-OKF: Emit an OKF bundle (inline, when the arth-memory CLI is available)**

Materialize the generated KB as a [Google Open Knowledge Format](https://github.com/GoogleCloudPlatform/knowledge-catalog)
bundle at `.claude/okf/` so the project's knowledge interoperates with the OKF
standard (queryable by any OKF consumer / agent). Deterministic, no engine or LLM —
it just transforms the markdown, so it runs whether or not memory is configured.

```bash
LIB="$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-memory.sh"
ROOT="${CLAUDE_PROJECT_DIR:-$PWD}"
if [ -f "$LIB" ]; then
  bash "$LIB" emit-okf "$ROOT/.claude/knowledge" "$ROOT/.claude/okf" "$SCOPE"   # SCOPE from Phase 0d
  grep -qxF '.claude/okf' "$ROOT/.gitignore" 2>/dev/null || echo '.claude/okf' >> "$ROOT/.gitignore"
fi
```

Non-blocking: `emit-okf` is a no-op (exit 0) when the `arth-memory-calibrate-to-okf`
CLI isn't installed (i.e. `memory-setup` was never run) — calibration is unaffected.

Likewise for Arth Decisions: `/calibrate` is **not** a setup door for it — when `bash "$LIB_DIR/decisions.sh" status` (same `_lib` dir) returns `off`, Phase 4 may only *recommend* `/arth-setup` → **decisions** (one line in the recommendations list); it never writes `.claude/.arth-decisions.env`, never asks for a key, and never changes a mode.

**Step 5c: Push the generated knowledge into memory (inline, only when arth-memory is configured)**

This runs only on the **GENERATE** path (memory off → skip entirely; memory on → push so the
next developer/clone HYDRATEs instead of regenerating). It does NOT run on the HYDRATE path
(the knowledge already came from memory).

```bash
LIB="$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-memory.sh"
ROOT="${CLAUDE_PROJECT_DIR:-$PWD}"
if [ -f "$LIB" ] && [ "$(bash "$LIB" status)" = "configured" ]; then
  bash "$LIB" push "$SCOPE" "$ROOT"   # SCOPE resolved in Phase 0d
fi
```

`push` runs `arth-memory-import-calibrate` once, which stores BOTH representations in a
single pass: the **typed** Decisions/Constraints/Facts (the searchable graph, queried via
the MCP `compile_context`/`constraint_check`) and the **lossless bundle** (the literal
`.claude/knowledge/**` + `project-profile.md`, used by hydrate). It is deterministic
(no generative LLM) and idempotent (supersede / overwrite-latest), so re-running is safe.

Non-blocking: if the push fails (store unreachable), log a one-line note and continue —
calibration still succeeded locally.

**Step 5d — offer on-merge memory refresh (CI)**

Right after the Step 5c push, offer to install a GitHub Actions workflow that re-imports
the committed KB into central memory on every merge to main — so the org store tracks the
repo without anyone re-running `/calibrate`. Three gates, checked in order; each one
failing means **silently skip this whole step** (fail-open — behavior identical to today):

1. `MEM` from Phase 0d is `configured` (memory off → no offer, no output).
2. The repo has an origin remote — check with the single command
   `git remote get-url origin` (non-zero exit → skip; no remote means no CI).
3. `.github/workflows/arth-memory-refresh.yml` does NOT already exist — check with
   `[ -f .github/workflows/arth-memory-refresh.yml ]`. If it exists, print exactly one
   line — `on-merge refresh already installed` — and skip the rest of this step.

**Committed-KB caveat detection.** The CI import reads `.claude/knowledge` from the
checked-out repo, but Phase 0d normally symlinks + gitignores it. Run two single
commands: `[ -L .claude/knowledge ]` and `git check-ignore -q .claude/knowledge`.
If EITHER succeeds (symlink or gitignored), the offer text below MUST include this
warning: *"Note: your `.claude/knowledge` is a gitignored symlink into the local store —
the CI import will no-op until the knowledge is committed to the repo."*

**Non-interactive pre-answer (cloud sandbox only — terminal users unaffected).**
Honor `ARTH_INSTALL_CHOICE` exactly as in Phase 4 (e.g. run
`echo "${ARTH_INSTALL_CHOICE:-unset}"`): `all` → install without asking, `skip` → skip
without asking, `ask`/unset → fall through to the AskUserQuestion below.

Then call **AskUserQuestion**. This is a CONTRACT — always ask, even in Auto Mode (the
user is approving a CI workflow install). Single question, header `CI refresh`, options:

1. **Install** *(Recommended)* — add `.github/workflows/arth-memory-refresh.yml`.
2. **Skip** — don't install; re-offer on the next full calibration.

On **Install**: resolve the vendored template via the three-path fallback — try
`$CLAUDE_PROJECT_DIR/.claude/skills/calibrate/templates/on-merge-refresh.yml`, else
`$CLAUDE_PLUGIN_ROOT/skills/calibrate/templates/on-merge-refresh.yml`, else
`$CLAUDE_PLUGIN_ROOT/commands/templates/on-merge-refresh.yml` (compiled marketplace
bundles flatten user-invocable skills into `commands/`) — and copy it to
`.github/workflows/arth-memory-refresh.yml` (create `.github/workflows/` if needed).
If none of the three paths exists (an edition that ships without the arth-memory
template), silently skip the rest of this step — fail-open, like the gates above.
NEVER overwrite an existing file (gate 3 already guarantees absence; if a race makes it
appear, skip and print the gate-3 line instead). Then print:

```
✓ Installed .github/workflows/arth-memory-refresh.yml
  Configure these repo secrets for it to work:
    ARTH_FALKORDB_HOST   — reachable central FalkorDB host
    ARTH_FALKORDB_PORT   — its port
    ARTH_GROUP_ID        — the org's partition
  The workflow only activates on push to main.
```

**Step 6: Phase 6 — Verify (inline)**
See "Phase 6: Verify & Report" below.

### Rescan Flow

Runs scanner → evaluator → profiler (diff mode) → Phase 4 inline → **Phase 4b: Composition Integration** → **Phase 4c: Conditional Tech-Debt Audit**. STOP after Phase 4c.

Differences from full calibration:
- Scanner runs in rescan mode (reads existing profile, returns FULL scan results with a `changes_summary` annotation — NOT a diff-only output)
- Evaluator re-runs the **full Role Coverage Matrix** (Section 6a-6c) against the new scan results to identify:
  - Existing custom agents that need updating (conventions changed, new patterns detected)
  - **New gaps** that weren't present in the original calibration (e.g., project added a new framework, new service, or the evaluator's gap tables have expanded since last calibration)
  - Existing custom agents that are now redundant (project dropped a framework)
- Profiler runs in diff mode (compares new scan against existing profile, presents only changes, preserves manually added sections)
- Phase 4 shows what changed + new recommendations + **new custom agent/skill recommendations if gaps detected**
- Ask user: "Update project-profile.md and install changes? [yes/no/pick]"
- If user approves updates, the profiler has already written the updated profile
- If new custom agents are recommended, spawn installer to create them
- If only profile updates, skip installer
- Update file hashes in `.claude/knowledge/meta/change-detection.md`
- **Rebuild knowledge graph**: run `bash "$KG_INGEST" --rebuild` (KG_INGEST resolved as in Phase 5: `${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/kg-ingest.sh`, else `.claude/skills/knowledge-graph/kg-ingest.sh`) to re-index any KB changes since last calibration
- **Re-push to memory** (if arth-memory is configured): after the profile/KB updates, run
  `bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-memory.sh" push "$SCOPE" "$ROOT"` so
  the org store reflects the rescanned knowledge (supersede is idempotent). Skip when memory
  is not configured. After the re-push, also run **Step 5d — offer on-merge memory refresh (CI)**
  (same gates; it silently no-ops when already installed or memory is off).

**Phase 4b: Composition Integration (backward compatibility)**

Scan for calibrate-created items that lack composition metadata — these were created
by older calibrate runs before additive composition existed.

```bash
# Find project-created agents missing composition fields
for f in .claude/agents/*.md; do
  [ -L "$f" ] && continue  # skip symlinks (toolkit agents)
  if ! grep -q "^composition:" "$f" 2>/dev/null; then
    echo "UNINTEGRATED: $f"
  fi
done

# Find project-created skills missing composition fields
for d in .claude/skills/*/SKILL.md; do
  parent=$(dirname "$d")
  [ -L "$parent" ] && continue  # skip symlinks (toolkit skills)
  if ! grep -q "^composition:" "$d" 2>/dev/null; then
    echo "UNINTEGRATED: $d"
  fi
done
```

For each unintegrated item:

1. Read its description and frontmatter
2. Use the evaluator's composition mode logic to determine:
   - `composition`: replace, augment, or extend
   - `integrates_with`: which workflow skill it maps to
   - `phase`: when to run (for extend mode)
3. Present findings to user:
   ```
   Found {N} calibrate-created items without workflow integration:

   .claude/agents/fastapi-backend.md
     → composition: replace (replaces python-backend in /implement, /fix)
     → Reasoning: specialized FastAPI agent is a strict superset of generic backend

   .claude/skills/credit-qa/SKILL.md
     → composition: augment (alongside /qa)
     → phase: post-baseline
     → Reasoning: adds domain-specific credit deduction tests

   Integrate these into workflows? [yes/no/pick]
   ```
4. If user approves, update frontmatter of each item with the new fields
5. Regenerate registry: `./generate-registry.sh`

**Important**: This step is judgment-based. Calibrate may determine that the generic
toolkit agents and skills are sufficient for a project — in that case, no custom items
are created and no composition happens. The composition system only activates when
calibrate (or the user) has created project-specific agents or skills.

**Phase 4c: Conditional Tech-Debt Audit**

After Phase 4b, evaluate whether to run `/tech-debt`. This step is skipped if
`--skip-debt` was passed. It runs unconditionally if `--force-debt` was passed.

Override flags:
- `/calibrate rescan --skip-debt` — skip the tech-debt audit entirely
- `/calibrate rescan --force-debt` — run the audit regardless of drift signals

Default decision logic (when neither flag is present):

```
should_run_tech_debt(context) → {run: bool, reason: string}

Inputs:
  - IS_FIRST_RESCAN: true if no prior tech-debt-baseline.md exists
  - DAYS_SINCE_LAST_SCAN: days since tech-debt-baseline.md was last written
  - NEW_FILE_COUNT: number of new files detected by scanner (vs prior profile)
  - TOTAL_FILE_COUNT: total files in scope now
  - PRIOR_TOTAL_FILE_COUNT: total files from prior profile (0 if unknown)
  - NEW_PATTERNS_DETECTED: true if scanner found new frameworks/conventions not in prior profile
  - RESCAN_CHANGE_TYPE: "new-files" | "edits-only" | "mixed"

Decision table (first matching row wins):
  IS_FIRST_RESCAN                                                → YES  "first rescan — no baseline exists"
  DAYS_SINCE_LAST_SCAN > 14                                      → YES  "baseline is >{days}d old"
  NEW_FILE_COUNT > (PRIOR_TOTAL_FILE_COUNT * 0.20)               → YES  "file count grew >20% ({pct}%)"
  NEW_PATTERNS_DETECTED                                          → YES  "new frameworks or patterns detected"
  RESCAN_CHANGE_TYPE == "edits-only" AND DAYS_SINCE_LAST_SCAN < 14 → NO  "edits-only rescan, baseline recent"
  (default)                                                      → NO   "no significant drift signals"
```

Log the decision visibly:
```
Tech-debt audit: {YES/NO} — {reason}
{if NO and --force-debt not set:}   Run with --force-debt to override.
```

If `run == true`, invoke `/tech-debt {scope} --audit-only --invoked-by calibrate_rescan` via the Skill tool.
The `--invoked-by` flag sets the `invoked_by` field in the baseline JSON to `calibrate_rescan`,
which then surfaces on the OTEL Stop span as `tech_debt.invoked_by=calibrate_rescan`.

If the triggers section in `.claude/tech-debt-config.json` has
`"calibrate_rescan": "disabled"`, skip this step and log:
`Tech-debt audit: SKIPPED (disabled in .claude/tech-debt-config.json)`

### Recommend-Only Flow

- Read existing `project-profile.md` (required — error if missing)
- Spawn evaluator with a dedicated prompt (do NOT use the full-calibration Step 2 template):
  ```
  subagent_type: "calibrate-evaluator" (model: {POLICY['calibrate-evaluator']['model'] or 'haiku'})
  prompt: "{CALIBRATION_CONTEXT}

  MODE: recommend — use existing_profile as your data source.
  Do NOT expect scanner results. The phase_results.scanner field is 'pending'
  because no scanner was run. Follow your 'Recommend Mode' section."
  ```
- Present recommendations via Phase 4 inline
- Do NOT install anything — STOP after presenting recommendations

### Status Flow (fully inline — no sub-agents)

Read and report:
1. Last calibration date from `project-profile.md`
2. MCP servers from `.claude/settings.json` — check configured count
3. Toolkit categories from `.claude/.claude-agents.conf`
4. Custom agents/skills in `.claude/agents/` and `.claude/skills/`
5. Knowledge base stats from `.claude/knowledge/meta/stats.md`
6. Change detection from `.claude/knowledge/meta/change-detection.md`
7. Recommend rescan if any hashes changed

### Best-Practices Flow

Parse `--source` flag (required — error if missing). Set `source_flag` in `CALIBRATION_CONTEXT` before spawning:
```
subagent_type: "calibrate-best-practices" (model: {POLICY['calibrate-best-practices']['model'] or 'sonnet'})
prompt: "{CALIBRATION_CONTEXT}
# source_flag is already set in CALIBRATION_CONTEXT above.

Extract or generate best practices for this project. Write to
.claude/knowledge/shared/best-practices.md. Return summary of findings."
```

If no `project-profile.md` exists, run full calibration first, then chain into best-practices.

## Phase 4: Recommendations (inline)

Present evaluator findings as an actionable report:

```
/calibrate Results for {project_name}
======================================

## What I Learned
Architecture: {1-line summary}
Stack: {detected stack}
Domain: {1-line what the app does}

## Recommendations

### MCP Servers ({N} recommended)
  ✦ {server_name} — {why}

### Toolkit Categories ({N} recommended)
  [x] core — Required
  [x] {category} — {why}

### Workflows for Your Project
  1. {workflow step} — {why}

### Custom Agents/Skills ({N} recommended)
  ✦ {name} ({type}) — {what gap it fills}
```

**Non-interactive pre-answer (cloud sandbox only — terminal users unaffected).**
Before asking, check the `ARTH_INSTALL_CHOICE` environment variable (e.g. run
`echo "${ARTH_INSTALL_CHOICE:-unset}"`). This variable is set **only** by the Arth
cloud sandbox, where there is no human to prompt — it is **never** set in a normal
terminal session. When it is set, honor it and **SKIP** the AskUserQuestion below:

- `ARTH_INSTALL_CHOICE=skip` → behave as **Skip** (write `project-profile.md`, install nothing).
- `ARTH_INSTALL_CHOICE=all`  → behave as **Install all** (proceed to Phase 5 with every item).
- `ARTH_INSTALL_CHOICE=ask`  → fall through to the normal AskUserQuestion below
  (reserved for the live Q&A channel that surfaces the question in the UI).

When `ARTH_INSTALL_CHOICE` is **unset** (every terminal user), ignore this block entirely
and ask exactly as specified below — the CONTRACT is preserved for interactive use.

Then call **AskUserQuestion** to get the install choice. This is a CONTRACT — always ask,
even in Auto Mode (the user is approving installs). Use a single question, header `Install`,
with these options:

1. **Install all** *(Recommended)* — install every recommended item above.
2. **Pick items** — choose a subset.
3. **Skip** — write `project-profile.md` only; install nothing.

Branch on the selected option label (do NOT free-text parse):

- **Install all** → proceed to Phase 5 with every recommended item.
- **Skip** → STOP after the profile is written; install nothing.
- **Pick items** → ask a SECOND `AskUserQuestion` with `multiSelect: true`, one option per
  recommended item (each MCP server, toolkit category, and custom agent/skill), labelled
  `{name} — {one-line why}`. The set of selected option labels IS the install list — pass
  only those to Phase 5.

## Phase 6: Verify & Report (inline)

After installation, verify:
1. MCP servers added to settings.json
2. Toolkit categories installed (symlinks exist)
3. Custom agents/skills in place
4. project-profile.md written
5. Knowledge base initialized
6. CLAUDE.md has no remaining `<!-- TODO -->` in critical sections

Present final report:
```
Calibration Complete
====================
Project Profile: .claude/project-profile.md ✓
Knowledge Base: .claude/knowledge/ ✓

Installed:
  ✓ MCP Servers: {list} ({N} added)
  ✓ Toolkit: {categories} ({N} categories)
  ✓ Custom Agents: {list} ({N} created)

Needs attention:
  ⚠ {items needing user action}

Your daily workflow:
  /onboard → /planning <feature> → /implement <feature> → /qa → /pr
```

## Graceful Partial Failure

If any sub-agent fails or times out:
1. Log the failure: "Phase {name} failed: {error}"
2. Mark phase as `skipped` in phase_results
3. Continue with phases that don't depend on the failed phase:
   - evaluator REQUIRES scanner → skip if scanner failed
   - profiler REQUIRES scanner → skip if scanner failed (evaluator optional)
   - installer REQUIRES profiler → skip if profiler failed
   - knowledge can run with partial data → always attempt
   - best-practices is standalone → no dependencies
4. Write profile with `calibration_status: partial` and `skipped_phases` list
5. Final report shows completed vs. skipped phases

## Completion Verification

After Phase 6 (Verify & Report) completes, spawn the completion-verifier agent — **Phase 7** (subagent_type="completion-verifier", model="{POLICY['completion-verifier']['model'] or 'sonnet'}"):

```
SKILL_NAME: calibrate
FEATURE_NAME: {project-name or calibration-mode}
PLAN_PATH: .claude/plans/{feature-name}.md (if applicable)
SPEC_PATH: .claude/specs/{feature-name}.md (if applicable)
FAILURE_LOG: .claude/knowledge/shared/completion-failures.jsonl
AUTO_FIX: false
```

Wait for output. Display verbatim — PASS, GAPS FOUND, or INCONCLUSIVE.
Do NOT block on gaps. User decides whether to rerun.

## Rules

- **Never overwrite user-customized files** — check for symlinks vs regular files
- **Never remove existing MCP servers** — only add new ones
- **Never remove existing toolkit categories** — only add new ones
- **Always present recommendations before installing** — user must approve
- **Always verify after installing** — don't report success until confirmed
- **Custom agents/skills are regular files** — never symlink them
- **Sub-agents NEVER prompt the user** — all AskUserQuestion goes through orchestrator
- **MCP credentials** — never store real credentials; use env var references
- **Read ALL agent/skill definitions** — never use a static list; always read actual files
- **Knowledge base is append-only during sessions** — only rescan may remove entries
- **Seed knowledge from scan, grow from use** — calibration seeds; agents grow it
- **External sources need MCP** — recommend MCP servers for external tools
- **MCP server restart reminder** — always remind user to restart Claude Code after adding MCP servers

---

## Context Hygiene

After Phase 7 (Completion Verification), print this block **verbatim** as the final output:

```
─────────────────────────────────────────────
💡 Context tip — /calibrate is the heaviest context operation in the toolkit.
   Scanner, evaluator, profiler, installer, knowledge, and best-practices agents
   all ran in sequence. Your context window is now at maximum load.

   The good news: EVERYTHING calibrate produced is in files, not in context.
     .claude/project-profile.md     ← conventions, patterns, architecture
     .claude/knowledge/shared/       ← domain rules, vocabulary, decisions
     .claude/knowledge/shared/best-practices.md
     .claude/settings.json           ← MCP servers
     .claude/agents/, .claude/skills/ ← custom agents and skills

   START A FRESH SESSION NOW.
     /clear — then open a new session. Every skill and agent will read
     the calibration files automatically. You lose nothing by clearing.
     The calibration context is dead weight — the files are the value.

   Suggested brief for your next session:
     "Project is calibrated. Ready to plan {feature} — start with /planning."
─────────────────────────────────────────────
```

## Cost

Modeled at ~57 units per invocation (small/medium project baseline, full mode). From toolkit
cost audit (2026-05-06). The `~Nu` figures in the Phase 0 mode ladder use this same tier-weighted
unit (Haiku=1, Sonnet=7) — full ≈ 57, rescan ≈ 35, best-practices ≈ 18, recommend ≈ 12, status ≈ 5.

**Spawn ladder, full mode (sequential):** 4 Haiku + 3 Sonnet (= 4×1 + 3×7 = 25 spawn units; the
balance to ~57 is orchestrator inline work + codebase scan reads + KB reads)
- Phase 1: calibrate-scanner (Haiku)
- Phase 2: calibrate-evaluator (Haiku)
- Phase 3: calibrate-profiler (Haiku)
- Phase 5 parallel: calibrate-installer (Sonnet) + calibrate-knowledge (Haiku) + calibrate-best-practices (Sonnet)
- Phase 7: completion-verifier (Sonnet)

**Codebase-size sensitivity** (multipliers vs 57-unit baseline):
- Tiny (<100 files): ~30 units
- Small/medium (100-500 files): ~57 (baseline)
- Large monorepo (500-2000 files): ~120-180
- Very large (2000+): ~250-400

**KB reads:** project-profile.md, all .claude/knowledge/shared/* files.

Tier weights: Haiku=1, Sonnet=7, Opus=50.
