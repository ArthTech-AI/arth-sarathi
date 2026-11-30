<!-- Backfilled 2026-05-30 from SKILL.md; maintainer review recommended. -->

# `register` — architecture guide

## Overview

The `/register` skill solves a critical toolkit development problem: **new skills must be registered in four distinct places simultaneously** (portable.manifest, install.sh categories, bundle assignments, compliance.json exemptions), and doing so manually is error-prone and takes 6+ steps. The skill automates manifest entry detection, category inference, file editing, bundle assignment lookup, and compliance validation. It operates at the **toolkit build layer**, not application layer — it orchestrates changes to the toolkit's own configuration files during development.

## Data flow

```
User input (/register <path> external|internal --promote)
           |
           v
Phase 1: Detect & Validate
    ├─ Read filesystem: path exists? skill-dir or agent file?
    ├─ Extract NAME from path
    └─ If no path: scan for unregistered (grep -F both manifests)
           |
           v
Phase 2: Choose Visibility (if needed)
    ├─ Read: internal.manifest, portable.manifest (check grep)
    └─ If ambiguous, prompt user for external|internal
           |
           v
Phase 3a: EXTERNAL Registration (5 steps)
    ├─ Step 1: Update portable.manifest
    │        ├─ Read: portable.manifest (count line)
    │        └─ Edit: sed count + add entry before "# Portable hooks"
    │
    ├─ Step 2: Determine category
    │        ├─ Read: SKILL.md (parse description/trigger for signals)
    │        ├─ Match: category keywords from table (deploy→operations, etc.)
    │        └─ If ambiguous: prompt user for category choice
    │
    ├─ Step 3: Edit install.sh (4 simultaneous edits)
    │        ├─ 3a: get_category_items() — append NAME to category's echo line
    │        ├─ 3b: get_category_label() — increment skill count
    │        ├─ 3c: get_category_desc() — append NAME to description
    │        └─ 3d: help text — update category summary line
    │
    ├─ Step 4: Add to bundle(s)
    │        ├─ Read: compliance.json → category_bundle_map[category]
    │        └─ Edit: bundles/BUNDLE.json → add path to .skills array (via jq)
    │
    └─ Step 4b: Check compliance exemptions
             ├─ Read: compliance.json → protocols list
             └─ For each protocol: prompt user if skill needs it, add to exempt list if not

Phase 3b: INTERNAL Registration (1 step)
    └─ Edit: internal.manifest → append "TYPE path   # {reason}"

Phase 3c: PROMOTE (--promote flag)
    ├─ Remove: grep -v from internal.manifest
    └─ Then run full external registration (Steps 1-5)

Phase 4: Verify
    ├─ grep -q portable.manifest (entry exists)
    ├─ grep -q install.sh (name in category)
    ├─ jq check bundles/*.json (path in .skills array)
    └─ Report: ✓ counts and file modifications

Phase 5: Report Summary
    └─ Output: entry added, file list, counts incremented, next steps
```

## Component layout

```
skills/register/
└── SKILL.md                 — Single source of truth for behavior (no implementation scripts exist yet)

Related (not in skills/register/ but used by command):
├── portable.manifest        — External-facing skills/agents/hooks/examples/railway entries
├── internal.manifest        — Toolkit-only skills/agents (register itself, sync, arth, etc.)
├── install.sh               — Symlink installer; contains get_category_* functions + help text
├── compliance.json          — Protocols, exemption lists, category_bundle_map
└── bundles/                 — Plugin bundles (sentinel.json, forge.json, compass.json, etc.)
    ├── spark.json           — Core (calibrate, sync, scan)
    ├── forge.json           — Development (planning, implement, fix, pr, ship)
    ├── prism.json           — Quality (QA agents/skills)
    ├── sentinel.json        — Operations (SRE, deploy, incidents)
    ├── compass.json         — Strategy (architects, GTM, product)
    ├── counsel.json         — Consulting (client discovery, engagement)
    ├── atlas.json           — Research (wiki, explore)
    └── prime.json           — Master bundle (include_all)
```

## Key design decisions

### Decision: Manifest as primary source of truth, not install.sh

**Why:** portable.manifest and internal.manifest are declarative, versioned lists. install.sh functions are derived views (install.sh reads manifests and produces category echoes). By editing manifest first, we maintain a single source; install.sh edits are deterministic updates to those derived views.

**Trade-offs:** Requires multiple file edits per registration, but avoids circular dependencies. Promoting (internal → external) is simply: remove from internal.manifest, add to portable.manifest, then re-derive install.sh entries.

### Decision: Category inference from SKILL.md description/trigger, not user-specified in manifest

**Why:** Categories (operations, development, quality, strategy, etc.) are not static attributes; they guide bundle assignment and help text. Inferring from description/trigger keywords keeps the SKILL.md as the single source of metadata, avoiding duplication in manifest.

**Trade-offs:** If category signals are ambiguous, requires user interaction. Maintainer must choose at registration time.

### Decision: Compliance exemptions prompted per-protocol, not pre-computed

**Why:** New protocols can be added to compliance.json. Asking during registration makes the decision explicit and auditable. The exemption list in compliance.json is maintained manually; promoting a skill may require removing its exemptions if the skill now complies.

**Trade-offs:** More interaction, but ensures intentional compliance posture. Reduces surprise failures in CI later.

### Decision: Promote is remove + re-register, not in-place transition

**Why:** Internal and external registrations have different prerequisites and steps. Promotion validates all external steps again, catching any missing piece (bundle assignment, compliance review).

**Trade-offs:** Slower than a simple flag flip, but safer and more auditable.

## Gotchas

1. **Manifest entry order matters for readability.** The script adds entries before the "# Portable hooks" comment line. If that comment moves or the manifest is reformatted, the grep-based insertion point may fail silently, placing new entries in the wrong location.

2. **install.sh category functions are tightly coupled.** Editing get_category_items(), get_category_label(), get_category_desc(), and help text must stay in sync. A partial edit (3 of 4 steps) leaves the file in an inconsistent state. The verify phase checks all four, but does not auto-rollback on failure.

3. **Bundle assignment from compliance.json may be incomplete.** If a new category is added to install.sh but not added to compliance.json's category_bundle_map, the registration command will prompt the user to pick a bundle manually. Forgetting to update both files creates friction.

4. **Compliance exemptions are cumulative.** Once a skill is added to a protocol's exempt list, the command does not remove it during promotion. If a skill moves internal → external and now implements a protocol, the maintainer must manually remove it from compliance.json's exempt list, or CI will skip validation.

5. **SKILL.md parsing is heuristic.** The category inference depends on keywords in description and trigger fields. If those descriptions are vague or use non-standard terminology, category matching may fail and require user input. There is no fallback if a skill's purpose doesn't match any signal.

6. **No dry-run mode.** All edits are applied immediately. Mistakes (e.g., registering the wrong category) require manual cleanup in manifests and install.sh.

## Extension points

1. **Add a new category:** Update install.sh's get_category_* functions, add a mapping in compliance.json's category_bundle_map, and update the category inference table in SKILL.md.

2. **Add a new protocol:** Add an entry to compliance.json's protocols array with name, description, required_patterns, and an empty exempt list. The registration command will prompt for exemption status during external registration.

3. **Add a new bundle:** Create bundles/NEWBUNDLE.json with agents, skills, hooks, and dependencies. Update compliance.json's category_bundle_map to route categories to the new bundle.

4. **Support new item types:** SKILL.md documents agent (single .md file) and skill-dir (directory with SKILL.md). To add e.g., "workflow-skill" or "library-skill", extend Phase 1 detection logic and update manifest TYPE validation.

5. **Automate promotion criteria checks:** Add a pre-promotion validation step that checks for docs/guides/<name>-architecture.md, internal/release-notes/YYYY-MM-DD_<name>.md, and test coverage. Fail if criteria are not met.

## Dependencies

**Tools:**
- bash (script orchestration)
- grep, sed (manifest/install.sh editing)
- jq (bundle JSON manipulation)

**Environment variables:**
- None required (operates on repo-relative paths)

**Other skills:**
- None (leaf operation)

**Files (all in repo root):**
- portable.manifest (read/write)
- internal.manifest (read/write)
- install.sh (read/write)
- compliance.json (read/write)
- bundles/*.json (read/write)
- All skill SKILL.md files (read only, for metadata extraction)
