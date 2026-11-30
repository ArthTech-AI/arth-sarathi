---
name: magazine-generator
description: "Generate a single-file HTML horizontal-swipe magazine from product metadata and brand guidelines. Usage: /magazine-generator <product-name>"
user-invocable: true
arguments: "<product-name>"
priority: 50
---

# Magazine Generator

Generates a polished, single-file HTML horizontal-swipe magazine from product metadata and
brand guidelines. The output is a self-contained `.html` file — no build step, no server, no
dependencies. Open in any browser, share by email, or host as a static asset.

**Accessibility note:** This format uses `100vw × 100vh` fixed pages with horizontal-only
scroll. This is intentional for a magazine aesthetic but trades off WCAG 2.1 vertical-scroll
compliance. Document this trade-off to stakeholders before publishing.

## Argument Parsing

| Input | Action |
|---|---|
| `/magazine-generator` | Collect all inputs interactively |
| `/magazine-generator acme-pro` | Use "acme-pro" as product name, collect remaining inputs |
| `/magazine-generator acme-pro --fast` | Skip optional inputs, use sensible defaults |

## Step 1 — Read Project Context

Before collecting inputs, check for any existing brand context:

1. Read `.claude/knowledge/shared/domain.md` if it exists — extract product description, target
   audience, and key differentiators.
2. Read `CLAUDE.md` for product name, domain description, and tech stack.
3. Note any color or font preferences already documented.

## Step 2 — Collect Brand Inputs

Use `AskUserQuestion` to collect all required inputs in a single prompt. If a product name was
passed as an argument, pre-fill it and omit that question. If context from Step 1 already
answers a question, pre-fill it and note the source.

```
Magazine Generator — let's collect your brand details:

1. Product name: [pre-filled if provided]
2. One-sentence tagline: (e.g. "The AI dev orchestrator that scores every tool you touch")
3. Primary color: (hex or HSL — e.g. #1B4F5C or hsl(193, 54%, 23%))
4. Accent color: (hex or HSL — e.g. #E8847C)
5. Dark panel color: (hex — default: #0F0F0F)
6. Heading font: (Google Fonts name — e.g. "Inter", "Playfair Display", "Space Grotesk")
7. Body font: (Google Fonts name — e.g. "Inter", "Source Serif 4", "DM Sans")
8. Product copy: (paste your copy below, or provide a file path, or type "use project context")

If you're unsure about colors or fonts, type "defaults" and we'll use a clean dark-teal + Inter combination.
```

### Defaults (when user types "defaults")

| Input | Default |
|---|---|
| Primary color | `#1B4F5C` |
| Accent color | `#E8847C` |
| Dark panel color | `#0F0F0F` |
| Heading font | `Inter` |
| Body font | `Inter` |

### Product Copy Processing

If the user provides a file path, read that file. If they say "use project context", synthesize
copy from Step 1 findings. If they paste copy directly, use it as-is.

Extract or infer these content elements from the copy (fill in placeholders if not found):

| Element | Source |
|---|---|
| Problem statement | Extracted from copy or synthesized |
| Solution description | Extracted from copy or synthesized |
| 3-5 feature bullets | Extracted from copy or synthesized |
| Target audience segment | Extracted from copy or synthesized |
| Key competitor or alternative | Extracted from copy or "traditional tools" |
| Origin story / founding moment | Extracted from copy or leave as [PLACEHOLDER] |
| Key metric or traction stat | Extracted from copy or leave as [PLACEHOLDER] |
| Core tech stack | From CLAUDE.md or [PLACEHOLDER] |
| CTA / back cover headline | Synthesized from tagline |

## Step 3 — Generate HTML Magazine

Generate the complete single-file HTML magazine. The output must be a single self-contained
`.html` file. Follow every design rule below exactly.

### HTML Structure

```html
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{product-name} — Magazine</title>
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family={heading-font}:wght@300;400;600;700;900&family={body-font}:wght@300;400;500&display=swap" rel="stylesheet" />
  <style>
    /* All CSS inline here */
  </style>
</head>
<body>
  <!-- 10 pages as <section> elements -->
  <!-- Navigation dots -->
  <!-- Navigation arrows (optional) -->
  <script>
    /* All JS inline here */
  </script>
</body>
</html>
```

### CSS Design Rules (mandatory)

```css
* { margin: 0; padding: 0; box-sizing: border-box; }

html, body {
  width: 100vw;
  height: 100vh;
  overflow: hidden;
}

.magazine {
  display: flex;
  width: calc(10 * 100vw);   /* 10 pages */
  height: 100vh;
  scroll-snap-type: x mandatory;
  overflow-x: scroll;
  overflow-y: hidden;
  scroll-behavior: smooth;
  -webkit-overflow-scrolling: touch;
}

.page {
  width: 100vw;
  height: 100vh;
  scroll-snap-align: start;
  flex-shrink: 0;
  overflow: hidden;
  position: relative;
}

/* Scrollbar hidden */
.magazine::-webkit-scrollbar { display: none; }
.magazine { -ms-overflow-style: none; scrollbar-width: none; }
```

### Layout Patterns (use these — vary across pages for visual interest)

**Split layout (50/50 vertical halves):**
```css
.split { display: grid; grid-template-columns: 1fr 1fr; height: 100%; }
```

**Hero layout (full bleed with overlay text):**
```css
.hero { position: relative; width: 100%; height: 100%; }
.hero-content { position: absolute; bottom: 10%; left: 8%; right: 8%; }
```

**Quad layout (2×2 grid):**
```css
.quad { display: grid; grid-template-columns: 1fr 1fr; grid-template-rows: 1fr 1fr; height: 100%; }
```

**Stat layout (oversized number + label):**
The key metric must be rendered at `font-size: clamp(80px, 15vw, 140px)`.

### Typography Rules (mandatory)

```css
.heading-font { font-family: '{heading-font}', sans-serif; }
.body-font    { font-family: '{body-font}', sans-serif; }

h1 { font-size: clamp(48px, 8vw, 96px); font-weight: 900; line-height: 1.0; }
h2 { font-size: clamp(32px, 5vw, 64px); font-weight: 700; line-height: 1.1; }
h3 { font-size: clamp(20px, 3vw, 36px); font-weight: 600; line-height: 1.2; }
p  { font-size: clamp(14px, 1.5vw, 18px); line-height: 1.6; }
```

### Color Rules (mandatory)

Assign colors using CSS custom properties at `:root`:
```css
:root {
  --primary:  {primary-color};
  --accent:   {accent-color};
  --dark:     {dark-panel-color};
  --light:    #FFFFFF;
  --muted:    rgba(255,255,255,0.6);
}
```

Dark panels MUST appear on at least 3 of the 10 pages (pages 2, 6, 10 are good defaults).

### Navigation (mandatory)

**Dot indicators (bottom center):**
```html
<nav class="dots" aria-label="Page navigation">
  <button class="dot active" data-page="0" aria-label="Page 1"></button>
  <!-- ... 10 dots total -->
</nav>
```

```css
.dots {
  position: fixed;
  bottom: 24px;
  left: 50%;
  transform: translateX(-50%);
  display: flex;
  gap: 8px;
  z-index: 100;
}
.dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  border: none;
  background: rgba(255,255,255,0.4);
  cursor: pointer;
  transition: background 0.2s, transform 0.2s;
}
.dot.active { background: var(--accent); transform: scale(1.4); }
```

**Keyboard + touch navigation (JS, inline):**
```javascript
const magazine = document.querySelector('.magazine');
const dots = document.querySelectorAll('.dot');
let current = 0;

function goTo(n) {
  n = Math.max(0, Math.min(9, n));
  current = n;
  magazine.scrollTo({ left: n * window.innerWidth, behavior: 'smooth' });
  dots.forEach((d, i) => d.classList.toggle('active', i === n));
}

document.addEventListener('keydown', e => {
  if (e.key === 'ArrowRight') goTo(current + 1);
  if (e.key === 'ArrowLeft')  goTo(current - 1);
});

dots.forEach((d, i) => d.addEventListener('click', () => goTo(i)));

// Touch swipe
let touchStart = 0;
magazine.addEventListener('touchstart', e => { touchStart = e.touches[0].clientX; }, { passive: true });
magazine.addEventListener('touchend',   e => {
  const delta = touchStart - e.changedTouches[0].clientX;
  if (Math.abs(delta) > 50) goTo(delta > 0 ? current + 1 : current - 1);
});

// Sync dots on scroll (for trackpad users)
magazine.addEventListener('scroll', () => {
  const n = Math.round(magazine.scrollLeft / window.innerWidth);
  if (n !== current) { current = n; dots.forEach((d, i) => d.classList.toggle('active', i === n)); }
});
```

### The 10 Pages

Generate all 10 pages using the extracted content elements. Apply layouts and dark panels as
specified.

#### Page 1 — Cover (hero layout, primary color background)

- Full-bleed background in `var(--primary)`
- Product name as `<h1>` — large, high contrast
- Tagline as `<h3>` — below the name
- Subtle decorative element (large circle or geometric shape in accent color at 10% opacity)
- Issue "date" or version in small text, bottom right

#### Page 2 — Problem (dark panel, split layout)

- Left panel: dark background (`var(--dark)`), white text
- Right panel: primary color background
- Left: headline "The Problem" + 2-3 sentence problem statement in white
- Right: oversized number or icon representing the scale of the problem
  (e.g. "73%" or "4.2hrs" at 100px+ font)

#### Page 3 — Solution (light background, step layout)

- White or light background
- Headline: "The Solution" in primary color
- 3-4 step cards in a horizontal or 2×2 layout, each with a step number (in accent color) and
  one-sentence description

#### Page 4 — Features (quad layout, alternating panel colors)

- 2×2 grid of feature cards
- Each card: icon or symbol (Unicode or CSS-drawn), feature name (`<h3>`), one-sentence
  description
- Alternate background: primary, white, accent, dark

#### Page 5 — Audience (split layout, accent color)

- Left: accent color background, large `<h2>` "Who It's For"
- Right: white background, 2-3 audience segment descriptions, each with a short "pain they feel"
  and "what they gain"

#### Page 6 — Competition (dark panel, table layout)

- Dark background (`var(--dark)`)
- Headline: "The Alternative" or "vs. the Rest"
- Simple comparison: 3-column layout — Alternative | Us | Key Difference
- Keep it brief: 3 rows max, one differentiator per row

#### Page 7 — Origin Story (hero layout, muted palette)

- Primary color background at 90% opacity (overlay on subtle texture or gradient)
- Headline: "Why We Built This"
- 2-3 paragraph origin story or founding moment
- If no story is available, use a pull-quote format: large quote text in white with a thin
  accent border

#### Page 8 — Launch / Traction (quad layout, primary + accent)

- Top-left: key metric at `clamp(80px, 15vw, 140px)` font size in accent color
- Top-right: second metric or "Since [date]"
- Bottom-left: description of traction
- Bottom-right: CTA button to learn more or sign up (styled anchor tag, not functional)
- If no traction data, show "Private Beta" or "Coming [Quarter Year]"

#### Page 9 — Tech (split layout, primary color)

- Left: dark background, headline "How It Works" in white
- Right: primary color background, bullet list of core tech components
- Optional: simple ASCII or CSS-drawn architecture diagram (boxes + arrows using borders/flex)

#### Page 10 — Back Cover (dark panel, hero layout)

- Full-bleed dark background (`var(--dark)`)
- Large `<h1>` CTA headline (synthesized from tagline, e.g. "Ready to [verb]?")
- Website URL or contact info in body font
- Logo or product name in accent color at bottom
- Social links as plain text (not icons)

### HTML Completeness Rules

Before writing the output:
- Every page must have a unique `id` attribute: `id="page-0"` through `id="page-9"`
- All CSS must be inside `<style>` in `<head>` — no inline styles on elements
- All JS must be inside `<script>` before `</body>` — no `onclick` attributes
- Google Fonts URL must include both heading and body font families in a single `<link>` tag
- `scroll-snap-type: x mandatory` must appear on the `.magazine` container

## Step 4 — Quality Gate

Before writing the output file, check:

1. **10 pages present**: Count `<section>` tags — must be exactly 10.
2. **scroll-snap present**: `scroll-snap-type: x mandatory` in the CSS block.
3. **Dark panels**: At least 3 pages have `var(--dark)` as background.
4. **Oversized stat**: At least one element uses `font-size` at 80px or larger.
5. **Google Fonts link**: `fonts.googleapis.com` URL is in `<head>`.
6. **Navigation dots**: `.dots` nav and 10 `.dot` elements are present.
7. **Keyboard handler**: `ArrowRight` and `ArrowLeft` event listeners present in JS.
8. **Touch handler**: `touchstart` and `touchend` listeners present.
9. **No external JS libraries**: Only the Google Fonts API and standard browser APIs.
10. **Page IDs**: `id="page-0"` through `id="page-9"` all present.
11. **No placeholder text leaked**: All `[PLACEHOLDER]` markers must be replaced with real
    content or removed. If traction data is genuinely unavailable, use "Private Beta" copy.
12. **No secrets**: No API keys, tokens, or internal URLs in the output.

If any check fails, fix it before writing the file.

## Step 5 — Output

Write the generated HTML to:

```
output/magazine-{product-name-slug}.html
```

Where `{product-name-slug}` is the product name lowercased with spaces replaced by hyphens.

Create the `output/` directory if it does not exist.

After writing, report:

```
Magazine generated: output/magazine-{product-name-slug}.html

Open it in a browser to preview. Use arrow keys or click the dots to navigate.

What next?
  - "adjust colors" — change primary/accent/dark panel colors and regenerate
  - "update copy on page N" — rewrite a specific page's content
  - "change fonts" — swap heading or body font
  - "/share output/magazine-{product-name-slug}.html" — format for sharing
```

## Notes

- Keep all CSS and JS inline — the file must work when opened directly from a filesystem,
  not just from a web server.
- Google Fonts requires internet access to load. If the user will view offline, note this.
- `scroll-snap` behavior varies slightly between browsers. Chrome and Safari are the primary
  targets. Firefox has a known quirk with `scroll-behavior: smooth` + snap — the JS-based
  `scrollTo` approach handles this correctly.
- Horizontal-swipe on mobile is non-standard. Touch swipe detection is included, but users
  on mobile may not discover navigation without visible arrows. Consider adding visible
  left/right arrow buttons for mobile viewports (breakpoint at 768px).
- The output file is safe to commit to a repository as a static asset.

## Cost

~3-10 units per invocation (input-dependent).

**Spawn ladder:** 0-1 Haiku (optional, only if template selection needs guided synthesis).
**Inline:** Deterministic HTML generation from collected inputs.
**KB reads:** .claude/knowledge/shared/domain.md (product context), CLAUDE.md (brand hints).

Tier weights: Haiku=1, Sonnet=7, Opus=50.
