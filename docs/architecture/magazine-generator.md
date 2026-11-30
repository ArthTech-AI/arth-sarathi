# Magazine Generator

## What

A toolkit skill (`/magazine-generator`) that collects product name, brand colors, Google Fonts
selections, and product copy from the user, then generates a complete single-file HTML
horizontal-swipe magazine. The output is a self-contained `.html` file with embedded CSS and JS
— no build step, no dependencies, no server required. The file can be opened directly in a
browser, shared via email, or hosted as a static asset.

## Why

Product teams and GTM specialists need a fast way to produce high-quality, interactive product
showcases without spinning up a web project. A tweet surfaced this use case: generating a
single-file HTML horizontal-swipe magazine from product metadata and brand guidelines. No existing
toolkit skill produces HTML artifacts from product metadata. pitch-generator and deliverable-builder
both produce Markdown documents. This is a genuine gap in the consulting/GTM surface.

## How

Data flow:

1. User invokes `/magazine-generator` (optionally with `<product-name>` inline).
2. Skill collects 6 inputs via `AskUserQuestion` (or inline args): product name, primary color
   (hex/HSL), accent color, heading font (Google Fonts name), body font (Google Fonts name),
   product copy (pasted text or file reference).
3. Skill optionally reads brand context from project files if available
   (`.claude/knowledge/shared/domain.md`, `CLAUDE.md`).
4. Skill generates a single-file HTML artifact with:
   - 10 pages: Cover, Problem, Solution with steps, Features, Audience, Competition, Origin Story,
     Launch/Traction, Tech, Back Cover
   - CSS: `scroll-snap-type: x mandatory`, `100vw × 100vh` pages, no vertical scroll
   - Google Fonts API link tags in `<head>`
   - Navigation: dot indicators at bottom, left/right arrow-key support, optional click-drag
   - Design: color-blocked split layouts, viewport-filling grids, 2×2 quadrants, key stats at
     100px+ font size, dark panels on 3+ pages
   - JS: keyboard navigation, dot sync, swipe detection for mobile (touch events)
5. Skill writes the file to `output/magazine-<product-name>.html`.
6. Skill presents next actions: refine colors/fonts/copy, re-generate, share.

Files changed:
- `skills/magazine-generator/SKILL.md` (created)
- `portable.manifest` (modified — add entry, update count)
- `install.sh` (modified — consulting category items, label, description)
- `bundles/counsel.json` (modified — add skill to skills array)

## Existing overlap

- **pitch-generator** (skills/pitch-generator/SKILL.md): Produces text-based consulting proposals.
  Extension not chosen — HTML artifact generation is a fundamentally different output type. The
  SKILL.md structural pattern is reused, but the content is entirely new.
- **templates** (skills/templates/SKILL.md): Spawns specialist agents for document generation.
  Extension not chosen — templates is for structured Markdown/text documents; a new skill avoids
  adding unrelated HTML generation logic to a skill with a well-defined scope.
- **design-studio-create** (agents/design-studio-create.md): Could be invoked as a specialist
  for the HTML generation step. Not invoked directly — the full HTML generation prompt is self-
  contained in the skill's SKILL.md, keeping the skill simple and fast. The design philosophy
  (Rams, Vignelli, Frost) informs the HTML design rules in the prompt.

## Test plan

- Happy path: SKILL.md has valid YAML frontmatter (name, description, user-invocable, arguments,
  priority fields all present and correct).
- Happy path: skill directory and SKILL.md file exist at the registered path.
- Happy path: manifest entry for `skill-dir skills/magazine-generator` is present in
  `portable.manifest`.
- Happy path: `skills/magazine-generator` appears in `get_category_items("consulting")` in
  `install.sh`.
- Happy path: `skills/magazine-generator` appears in `bundles/counsel.json` skills array.
- Edge case: generated HTML includes all 10 required page IDs.
- Edge case: generated HTML includes `scroll-snap-type` declaration.
- Error/skip path: if product copy is not provided and not available in project context, skill
  prompts user rather than generating empty content.

## Out of scope

- Responsive layouts (mobile breakpoints): horizontal-swipe on desktop is the design target;
  mobile swipe is touch-supported but layout is not reflowed.
- Custom JavaScript beyond navigation (no animations, no parallax, no video embeds).
- CMS integration or server-side hosting.
- Multi-file output (images, CSS files, JS files split out).
- Custom template selection or theme system.
- PDF export.
- Accessibility remediation beyond documenting the trade-offs.
