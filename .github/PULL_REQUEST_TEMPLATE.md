<!-- See CONTRIBUTING.md → Definition of Done. Run `bash tests/run.sh --suite 34` before pushing. -->

## What & why

<!-- One paragraph: what this changes and the motivation. -->

## Change type

<!-- Check all that apply. -->

- [ ] New skill (customer-facing)
- [ ] New skill (internal-only)
- [ ] Modify existing skill (behavior / flags / frontmatter)
- [ ] New / modified agent
- [ ] New / modified hook
- [ ] New shared `_lib` helper
- [ ] Skill that embeds a dynamic Workflow
- [ ] Cross-cutting concept (spans multiple skills)
- [ ] Docs / tests / infra only

## Definition of Done

<!-- Skip rows marked N/A for your change type. Details: CONTRIBUTING.md#definition-of-done -->

**Registration**
- [ ] In exactly one of `portable.manifest` / `internal.manifest` (count comment bumped) — `/register` for NEW items
- [ ] Customer item: in ≥1 non-prime `bundles/*.json` + `install.sh` updated
- [ ] Hook: `hook-defs.json` entry (key == script basename) + description in BOTH `generate-docs.sh` and `generate-site.sh`
- [ ] Agent model/effort: set in `model-policy.yml` then `bash install.sh --apply-model-policy` (never hand-edit frontmatter)

**Dependencies**
- [ ] Every sourced `skills/_lib/<x>` ships in every bundle that ships this item (G2)
- [ ] New `_lib` helper listed under "Used by" in `skills/_lib/SKILL.md`

**Cost & compliance**
- [ ] Spawns sub-agents → `## Cost` section present (G9)
- [ ] Embeds `Workflow()` → full `workflow-guard` gate + EST row + `compliance.json` concept participant (G4)
- [ ] Cross-cutting concept → `compliance.json` `concepts[]` updated, all participants in sync (G7)
- [ ] Adds or changes a judgment step → it is an Arth Decisions gate (`skills/_lib/decisions/` question file + `decisions-state.sh` call, shadow-first, today's path as fallback) — never a heuristic-only or decide-only spawn (CLAUDE.md "Decisions Go Through Arth Decisions")

**Docs**
- [ ] Internal item: `internal/release-notes/<date>_<name>.md` + `docs/guides/<name>-architecture.md` exist
- [ ] Customer item: `README.md` / `GETTING-STARTED.md` entries added (customer-docs + site auto-regenerate on merge)
- [ ] Behavior change: `## Cost` accurate; breaking change → `## Migration` note in the SKILL.md

**Verify**
- [ ] `bash tests/run.sh --suite 34` passes (contributor-contract gates)
- [ ] `bash tests/run.sh --mechanical` passes
