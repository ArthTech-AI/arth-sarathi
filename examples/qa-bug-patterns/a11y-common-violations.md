# Common Accessibility Violations (axe-core)

Patterns detected by `@axe-core/playwright` injection in the `qa-e2e` agent.
Each pattern maps to an axe rule ID and remediation hint.

## Patterns

- **Missing image alt text** (`image-alt`): `<img>` elements without an `alt` attribute or with `alt=""` when the image is meaningful. Fix: add descriptive `alt="..."` to informational images; add `alt=""` to purely decorative images.

- **Unlabeled form controls** (`label`): `<input>`, `<select>`, `<textarea>` elements with no associated `<label>`, `aria-label`, or `aria-labelledby`. Fix: wrap the input in a `<label>` element or add `aria-label="field name"`.

- **Low contrast** (`color-contrast`): text or interactive element foreground color does not meet WCAG AA ratio (4.5:1 for normal text, 3:1 for large text). Fix: darken text or lighten background; use a contrast checker tool.

- **Non-semantic headings** (`heading-order`): heading levels skip levels (e.g., `<h1>` followed directly by `<h4>`) or headings are used for visual styling rather than document structure. Fix: use heading elements only for sectioning; style with CSS classes, not heading level.

- **Missing button accessible name** (`button-name`): `<button>` elements with no visible text, `aria-label`, or `aria-labelledby` (common with icon-only buttons). Fix: add `aria-label="Close dialog"` or a visually-hidden text span.
