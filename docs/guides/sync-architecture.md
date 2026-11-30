<!-- Backfilled 2026-05-30 from SKILL.md; maintainer review recommended. -->

# `sync` — architecture guide

## Overview

The `/sync` skill solves the problem of bi-directional sync between a developer's project (.claude/ directory) and the central toolkit (~/.claude-agents/). It operates at the CLI layer, exposing four commands that wrap install.sh and git operations. Unlike most skills, sync has no agent implementation; it is purely a SKILL.md-driven CLI wrapper that guides developers through target resolution, content validation, and contribution workflows. The skill is stateless and cost-negligible.

## Data flow

```
User input (/sync <args>)
    |
    v
SKILL.md routes to one of four commands:
    |
    +---> /sync (no args)
    |         |
    |         v
    |     install.sh --status (show symlink state)
    |         |
    |         v
    |     git pull --ff-only (pull latest toolkit)
    |         |
    |         v
    |     install.sh (re-sync symlinks)
    |         |
    |         v
    |     Report changes
    |
    +---> /sync status
    |         |
    |         v
    |     install.sh --status (show symlink/override/missing state)
    |
    +---> /sync push <target>
    |         |
    |         v
    |     Step 1: Resolve target
    |         (git diff, search .claude/agents|skills|hooks/)
    |         |
    |         v
    |     Step 2: Determine type & destination
    |         (agent, skill, skill-dir, hook)
    |         |
    |         v
    |     Step 3: Check content
    |         (grep for paths, env vars, service names, URLs)
    |         |
    |         v
    |     Step 4: Copy & update manifest
    |         (cp or cp -r, echo to portable.manifest)
    |         |
    |         v
    |     Step 4b: Register hook (if new hook)
    |         (read event type, edit install.sh HOOK_DEFS, etc.)
    |         |
    |         v
    |     Step 4c: Commit & PR
    |         (git checkout -b update/<name>, git add, git commit, gh pr create)
    |
    +---> /sync setup
            |
            v
        install.sh --setup (interactive category menu)
```

The sync-agents.sh hook runs at SessionStart and pulls updates autonomously (off this chart).

## Component layout

```
skills/sync/
├── SKILL.md                              [CLI spec: 4 commands, workflow steps]
└── (no implementation file; spec-driven)

~/.claude-agents/ (not in skills/sync)
├── install.sh                            [Core: symlink install, config mgmt, hook registration]
├── portable.manifest                     [Source of truth: list of symlink-managed files]
├── hooks/sync-agents.sh                  [SessionStart hook: auto-pull + re-sync]
└── authorized-keys.txt                   [License validation list]
```

## Key design decisions

### Decision: Specification-driven, not agent-backed

**Why:** `/sync` is a toolkit-internal, CLI-only workflow. It needs to run fast and offline, without spawning agents or network calls (except git pull and gh pr create). Users invoke it manually as a one-shot command, not as a loop.

**Trade-offs:** No AI assistance for content validation, hook registration is manual in install.sh, and target resolution is regex-based. Future versions could add an agent for smarter conflict detection and hook auto-registration.

### Decision: Hook registration is manual in install.sh

**Why:** Hooks are registered in three places (HOOK_DEFS, get_category_hooks, get_category_items) to integrate with both install.sh logic and settings.json. Automating this would require parsing and regenerating shell functions, which is fragile.

**Trade-offs:** Contributors must follow a checklist (section 4b in SKILL.md); failures are caught by the `15-manifest-coverage` CI test. A future agent could generate these registrations from hook metadata.

### Decision: Auto-sync on SessionStart, not on every pull

**Why:** The sync-agents.sh hook runs at SessionStart to avoid disrupting active sessions with unexpected symlink changes. It re-syncs only if install.sh detects project-specific config.

**Trade-offs:** Updates are not instant; developers see them on the next session start. This is acceptable for a toolkit that changes infrequently (weekly patches, few breaking changes).

### Decision: Push creates a PR, never commits to main

**Why:** Toolkit changes must be reviewed. Symlink misconfiguration or hardcoded paths can break multiple projects if merged without inspection.

**Trade-offs:** Slightly longer review cycle; contributors must wait for merge before seeing changes in their projects (one more session start after merge).

## Gotchas

1. **install.sh --status does not show uncommitted changes:** If a developer modifies a symlinked file locally, /sync status will not detect it (symlinks always resolve to the toolkit copy). They must use `git diff` in the project to see local changes.

2. **Hardcoded path detection is regex-based, not semantic:** `/sync push` warns on `/Users/`, `~/`, and known service names but cannot detect all project-specific references. Contributors must review the warning carefully and clean manually.

3. **New hooks MUST be registered or the PR will fail CI:** Section 4b is not optional. If skipped, `15-manifest-coverage` will fail the PR. This is by design (fail-safe).

4. **git pull --ff-only will fail silently if the toolkit has a local commit:** The sync-agents.sh hook uses `git pull --ff-only 2>/dev/null || true`, so it will fail silently. Developers who have manually committed to ~/.claude-agents/ will not see updates until they reset or rebase.

5. **portable.manifest is the source of truth, but it's not linted:** If a developer adds a file to manifest manually and that file doesn't exist, CI will not catch it until the next full test run.

## Extension points

- **Add `/sync validate`:** A new command that lints a file for project-specific content, hardcoded paths, and hook metadata. Could be backed by an agent for semantic analysis.
- **Automate hook registration:** Write a Python script that parses hook metadata from the .sh file's first 10 lines and auto-generates the install.sh entries. Requires careful shell escaping but eliminates manual steps 4b.1–4b.6.
- **Add `/sync status --watch`:** Implement a daemon mode that watches ~/.claude-agents/ for changes and notifies the project via a breadcrumb file, enabling instant updates without session restart.
- **Integrate with GitHub Actions:** Create a workflow that auto-syncs toolkit changes to all projects daily, running `install.sh --sync-from-config` on each project's default branch.

## Dependencies

- **Tools:** git (pull, checkout, add, commit, push), gh (pr create), install.sh (symlink mgmt, hook registration, config parsing), portable.manifest (manifest read/write).
- **Environment variables:** CLAUDE_PROJECT_DIR (project root; defaults to pwd), ARTHAI_LICENSE_KEY (license validation).
- **Other skills:** None directly called; post-merge, sync-agents.sh hook pulls updates on SessionStart.
- **Infrastructure:** ~/.claude-agents/ must be a git repo with write access; github CLI must be authenticated for PR creation.
