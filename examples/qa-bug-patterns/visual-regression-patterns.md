# Visual Regression Patterns

Common layout failures caught by the `qa-visual` agent across desktop (1280x800),
tablet (768x1024), and mobile (375x812) viewports.

## Patterns

- **Viewport overflow / horizontal scroll** (`EC-9` risk): a component wider than its container causes horizontal scroll at mobile or tablet. Most common causes: fixed-width containers, wide images without `max-width: 100%`, or unbreakable text strings (long URLs, code blocks). Check: `document.documentElement.scrollWidth > window.innerWidth`.

- **Z-index collision**: two positioned elements stack incorrectly — modal appears behind a sticky header, tooltip clipped by overflow:hidden parent, or dropdown menu hidden under a sibling card. Most common cause: `z-index` values set per-component without a shared scale.

- **Text truncation at breakpoint**: text that fits at desktop overflows its container at tablet or mobile, either wrapping in unexpected ways or being clipped with `overflow: hidden` + no `text-overflow: ellipsis`. Look for clipped multi-line headings and CTA button labels.

- **Responsive breakpoint glitch**: at exactly `768px` (tablet boundary) or `375px` (mobile boundary) a layout element switches between two CSS rules but the transition leaves a visual gap — header height mismatch, grid column collapse, or sidebar reflow that exposes raw background.

- **Image aspect ratio distortion**: images set with `width: 100%` but no `height` constraint get stretched when the container changes aspect ratio between viewports. Fix: use `object-fit: cover` and a defined `aspect-ratio` or fixed height on the container.
