# Extension Points — Spec

**Status**: implemented (v1: declare + validate · v2: render engine + migration tooling)
**Author**: Arth
**Date**: 2026-05-21 (v1), 2026-05-29 (v2)
**Tracks**: GitHub Issue TBD · v2 design: `.claude/specs/extension-points-v2.md`

## Why this exists

Today, projects customize toolkit agents and skills in two ways:

1. **Runtime discovery** — upstream agents read `CLAUDE.md`, `.claude/project-profile.md`, and `.claude/knowledge/shared/*.md` at runtime. This already covers stack facts, ports, test commands, conventions, and patterns. Most projects need **nothing more than a well-populated `CLAUDE.md`**.
2. **Hard fork (file override)** — when a project's `.claude/agents/<name>.md` or `.claude/skills/<name>/SKILL.md` is a regular file, `install.sh` skips it. Future toolkit updates don't reach it.

The gap: there's no middle ground. If a project needs *one* customization that runtime discovery can't provide (e.g., `model: haiku` for an agent, or a project-specific spawn-prompt prefix), the only option is hard fork — and the entire skill or agent then drifts from upstream.

**Extension points are the middle ground.** Upstream skills and agents declare named slots; projects fill those slots in a small companion file; the upstream body keeps propagating updates via symlink.

## Scope and non-goals

**In scope.** Customization that runtime discovery can't reach:
- Frontmatter fields (model, tools, description)
- Project-specific spawn-prompt prefixes that can't be derived from code
- Optional pre/post steps that upstream doesn't define
- Default commands that need overriding (rare — most belong in CLAUDE.md tables)
- Sections of upstream the project wants to *skip* (e.g., discovery logic that's redundant when the project knows the answers)

**Out of scope.** Things runtime discovery already handles — don't add extension points for these; populate `CLAUDE.md` / KB instead:
- Tech stack, ports, dev commands, test commands — `CLAUDE.md` "Local Dev Services" + "Test Commands" tables
- Coding conventions — `.claude/knowledge/shared/conventions.md`
- Domain rules — `.claude/knowledge/shared/domain.md`
- Architecture patterns — `.claude/knowledge/shared/patterns.md`

> **Rule of thumb.** If two projects would write the same extension value, the data belongs in the toolkit. If one project's value is unique to that project, it's a candidate extension point. If the value could be discovered from CLAUDE.md, it's *not* an extension point — fix `CLAUDE.md`.

## The contract

### 1. Upstream declares extension points (frontmatter)

```yaml
---
name: ops
description: Ops agent — local dev orchestration, startup, testing, and debugging
tools: Read, Edit, Write, Bash, Grep, Glob
model: sonnet
extension_points:
  - id: model_choice
    type: frontmatter_override
    target: model
    description: "Override the agent's model; some projects prefer haiku for ops tasks"
    default: sonnet
  - id: pre_test_hook
    type: prompt_prefix
    description: "Prose injected before the test-running step"
    default: ""
  - id: skip_platform_detection
    type: skip_section
    target_section_id: platform-detection
    description: "Skip the auto-discovery block when the project's CLAUDE.md is authoritative"
    default: false
---
```

### 2. Upstream marks substitution sites in the body (markdown)

```markdown
## Running Tests

{{ext:pre_test_hook}}

Run the project's test command. Discover it from CLAUDE.md's Test Commands table...
```

For `skip_section` types, wrap the skippable block with HTML comments matching the `target_section_id`:

```markdown
<!-- @section-start:platform-detection -->
## Platform Detection

Run `uname -a` and check for known platform indicators...
<!-- @section-end:platform-detection -->
```

When `skip_platform_detection: true` is set in the project's extensions file, the block is removed at install time.

### 3. Project fills extensions (companion file)

For skills: `.claude/skills/<skill-name>/extensions.yml`
For agents: `.claude/agents/<agent-name>.extensions.yml`

```yaml
# .claude/agents/ops.extensions.yml
upstream_pinned_at: f86f97c       # optional — for drift detection by --validate-extensions
extensions:
  model_choice: haiku             # frontmatter_override → rewrites `model: sonnet` to `model: haiku`
  pre_test_hook: |
    Before running tests, ensure the agent's venv is `venv/` (not `.venv/` like backend).
  skip_platform_detection: true   # skip_section → strips the marked block at install time
```

### 4. `install.sh` does the substitution (hybrid model)

| Substitution stage | What runs | Why |
|---|---|---|
| **Install-time** | `install.sh` reads `extensions.yml`, applies `frontmatter_override` (rewrites frontmatter via existing `rewrite_frontmatter` helper) and `skip_section` (strips blocks). Output goes to a project-local rendered copy at `.claude/.rendered/<type>/<name>.md`; the project's `.claude/<type>/<name>.md` becomes a symlink to the rendered file. | Static. Must be applied before Claude reads the agent. Symlink to rendered file means `install.sh --sync` re-renders when upstream updates flow through. |
| **Runtime** | Claude (executing the skill) reads `extensions.yml`, substitutes `{{ext:<id>}}` markers for `prompt_prefix`, `list_append`, `command_override` types. | Dynamic. Markers live in prose where Claude makes judgment calls; substitution is just text. |

**Backwards compatibility.** No `extensions.yml` in a project = empty values everywhere = upstream defaults. A skill or agent that declares no `extension_points:` in its frontmatter = no markers to substitute = unchanged behavior. Existing hard-fork overrides keep working until migrated.

## The 5 extension types

### `prompt_prefix`

Inject prose at a `{{ext:<id>}}` site. Used for project-specific context that should appear in spawn prompts.

**Default if missing**: empty string (marker disappears).

**When to use**: agent should know "this project uses Stytch JWT auth" before reasoning about an auth flow. (But: this is also a candidate for `.claude/knowledge/shared/patterns.md` — prefer that if the fact is project-universal, use extension only if it's agent-specific.)

### `list_append`

Append entries to a list at a `{{ext:<id>}}` site. Used when upstream defines a list of things (files to scan, agents to spawn, checks to run) and the project wants to add more.

**Default if missing**: empty list (marker disappears).

**Schema**:

```yaml
extensions:
  additional_test_files:
    - tests/integration/voice-pipeline-test.py
    - tests/regression/billing-edge-cases.py
```

### `command_override`

Replace a default command/path. Used rarely — most commands belong in CLAUDE.md's Test Commands table. Use only when upstream genuinely needs a parameter that can't be discovered.

**Default if missing**: the `default:` value declared in `extension_points:`.

### `skip_section`

Remove an upstream section the project knows is redundant. Used when upstream's generic discovery is wasteful given the project's known answers.

**Default if missing**: `false` (section is kept).

**Caution**: this is a powerful knife. Skipping a section means losing future upstream improvements *to that section*. Validate with `install.sh --validate-extensions` periodically — if the section's content changed in upstream, you may want to re-enable it.

### `frontmatter_override`

Replace a frontmatter field value. Used for `model:`, `tools:`, `description:`.

**Default if missing**: the upstream frontmatter value.

**Constrained fields**: `model`, `tools`, `description`, `priority`, `effort`. The `name:` field cannot be overridden (it's the identity).

## Hard forks (when extensions aren't enough)

Some overrides genuinely fork upstream's structure — a different workflow, an entirely new section, runbook-scale content. For these:

1. Don't try to retrofit extension points. Declare the fork explicitly in the override's frontmatter:

```yaml
---
name: qa
forked-from: ~/.claude-agents/agents/qa.md@<sha>
forked-on: 2026-04-25
forked-reason: "Acme Shop needs a Chief QA orchestrator that spawns parallel domain/E2E/visual agents — upstream qa is single-process"
---
```

2. `install.sh --audit-forks` reports the diff between each declared fork and its pinned upstream version, so the team can periodically decide whether to re-merge. (Shipped in v2 — see "v2: applying extensions" below.)

3. Strongly prefer **renaming to a project-owned name** (e.g., `shop-qa-chief`) so upstream's `qa` agent can keep evolving untouched. The `forked-from:` field documents lineage either way.

## Forbidden patterns (lint targets)

- **No absolute paths** in `extensions.yml`. Hardcoding `/Users/<name>/...` makes the file machine-specific. Use `{{project_root}}` or relative paths only.
- **No secrets** in `extensions.yml`. The file is checked into the project repo; secrets belong in `.env.local`.
- **No `extensions.yml` keys without matching `extension_points:` declarations.** `install.sh --validate-extensions` will flag these as orphans.
- **No re-declaring `extension_points:` in a project's extensions file.** Projects fill points, they don't declare them.

## Project-level discoverability

```sh
# List all declared extension points for an agent/skill
install.sh --list-extensions agents/ops          # → prints the 3 declared points from ops.md
install.sh --list-extensions skills/restart      # → prints declared points from restart/SKILL.md

# Validate a project's extensions against upstream's declared points
install.sh --validate-extensions /path/to/project  # → reports orphans, missing required, drift from pinned upstream

# Migration aids (v2)
install.sh --diff-override <name> [path]   # diff a project override file vs upstream
install.sh --audit-forks [path]            # report drift of every forked-from: override vs its pinned base
```

## v2: applying extensions

v1 declared and validated extension points. v2 *applies* them. Two halves, split by
**when** substitution happens (the "hybrid model" table above):

### Install-time (static) — `frontmatter_override`, `skip_section`

`install.sh` runs a **render pass** after the normal symlink sync. For each project
`extensions.yml` that fills at least one install-time extension with a non-default value, it:

1. reads the *fresh* upstream source (the sync reset the managed symlink to upstream first),
2. rewrites the declared frontmatter fields (`frontmatter_override`, whitelist:
   `model`, `tools`, `description`, `priority`, `effort` — `name` is immutable),
3. strips each `skip_section` block (between its `@section-start/end` markers),
4. writes the result to `.claude/.rendered/<type>/<name>.md`,
5. re-points the managed symlink `.claude/<type>/<name>.md` → the rendered copy.

Properties: **idempotent** (re-render → byte-identical), **update-flowing** (every sync
re-reads upstream, so upstream improvements to non-skipped sections reach the project),
and **gated** — a project that fills *only* runtime extensions triggers no render, so its
symlink keeps pointing straight at upstream. The render runs in every install path
(`--categories`, `--sync-from-config`, default sync, `--setup`, `--upgrade`).

`.claude/.rendered/` is a **build artifact** (resolves the v1 open question below): never
hand-edited, auto-added to `.gitignore`, regenerated on every sync.

### Runtime (dynamic) — `prompt_prefix`, `list_append`, `command_override`

These live as `{{ext:<id>}}` markers in prose. The render pass **preserves** them
untouched. When the agent/skill executes and encounters a `{{ext:<id>}}` marker in its own
body, it reads the companion `extensions.yml` and substitutes inline:

- **present** → replace with the value (`prompt_prefix`: prose; `list_append`: append items
  to the adjacent list; `command_override`: use as the command)
- **absent** → use the declared `default:` (empty string / empty list for prefix/append).
  The marker text itself never appears in output.

## Migration path

For each existing hard-fork override:

1. Run `install.sh --diff-override <name>` to see the diff between override and upstream. (Shipped in v2.)
2. Categorize each diff hunk:
   - **Discoverable** → move the fact to `CLAUDE.md` or `.claude/knowledge/shared/*.md`, delete the hunk
   - **Extension-eligible** → declare an extension point upstream, fill in the project's `extensions.yml`, delete the hunk
   - **Fork-only** → keep the hunk, add `forked-from:` frontmatter
3. When 100% of hunks are addressed, delete the override file. `install.sh --sync` will create a symlink to upstream.

## Versioning

The spec itself is versioned via `spec_version:` in the extensions file:

```yaml
spec_version: 1
upstream_pinned_at: f86f97c
extensions: { ... }
```

Future spec versions can introduce new types or modify semantics. `install.sh --validate-extensions` checks `spec_version` and refuses unknown versions rather than silently doing the wrong thing.

## Open questions for v1 review

- Should `frontmatter_override` allow overriding any field, or constrain to a whitelist? (Current spec: whitelist of `model`, `tools`, `description`, `priority`, `effort`.)
- Should `extensions.yml` support YAML anchors / includes? Useful for sharing extension values across multiple agents (e.g., all Acme Shop-specific agents get the same `pre_test_hook`).
- ~~Should the rendered file at `.claude/.rendered/` be checked into the project, gitignored, or treated as a build artifact?~~ **Resolved (v2): build artifact, gitignored, regenerated on every sync.**
- Cross-skill extension reuse: should there be a `~/.claude-agents/templates/extensions/<profile>.yml` mechanism for sharing extensions across projects (e.g., "Railway + PostgreSQL projects" preset)?
