#!/usr/bin/env python3
"""
render-html.py — Convert a skill-produced markdown file into a polished, self-contained HTML page.

Used by the post-html-render hook (and explicit skill calls) to keep every
.md output in `.claude/` mirrored as a sibling .html for browser viewing.

Design: zero runtime dependencies. Vendored markdown subset that handles
everything skills emit (headings, lists, tables, code blocks, blockquotes,
links, emphasis). Self-contained CSS in a single <style> block.

Usage:
    python3 render-html.py <input.md> [output.html]

If output is omitted, writes <input>.html next to the source. Returns 0 on
success, non-zero on failure (input missing, write error). Never raises —
hook callers expect a quiet exit.
"""

from __future__ import annotations

import html
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

VERSION = "1.0.0"

SEVERITY_PATTERNS = [
    (re.compile(r"\b(CRITICAL|critical|FATAL|fatal|BLOCKER|blocker)\b"), "sev-critical"),
    (re.compile(r"\b(HIGH|high|ERROR|error|FAIL(?:ED|URE)?|fail(?:ed|ure)?)\b"), "sev-high"),
    (re.compile(r"\b(MEDIUM|medium|WARN(?:ING)?|warn(?:ing)?)\b"), "sev-medium"),
    (re.compile(r"\b(LOW|low|INFO|info|NOTE|note)\b"), "sev-low"),
    (re.compile(r"\b(PASS(?:ED)?|pass(?:ed)?|OK|ok|SUCCESS|success|APPROVED|approved)\b"), "sev-good"),
]

KB_TARGETS = {
    "conventions.md", "domain.md", "patterns.md", "vocabulary.md",
    "decisions.md", "deployment.md", "best-practices.md", "backlog.md",
    "tech-debt-baseline.md", "goals-history.md",
}


# ---------------------------------------------------------------------------
# Markdown → HTML (vendored, minimal but covers every construct skills emit).
# ---------------------------------------------------------------------------

def _slugify(text: str) -> str:
    s = re.sub(r"[^\w\s-]", "", text.lower()).strip()
    s = re.sub(r"[\s_-]+", "-", s)
    return s or "section"


def _inline(text: str) -> str:
    """Render inline markdown: code, bold, italic, links, autolinks."""
    placeholders: list[str] = []

    def stash(token: str) -> str:
        placeholders.append(token)
        return f"\x00{len(placeholders) - 1}\x00"

    # Inline code first — no further processing inside.
    text = re.sub(r"`([^`]+)`", lambda m: stash(f"<code>{html.escape(m.group(1))}</code>"), text)
    # Escape what's left.
    text = html.escape(text, quote=False)
    # Restore code placeholders' angle brackets (we re-escape the markup we add).
    text = re.sub(r"\\\x00", "\x00", text)
    # Images: ![alt](url)
    text = re.sub(
        r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"([^\"]*)\")?\)",
        lambda m: stash(
            f'<img src="{html.escape(m.group(2))}" alt="{html.escape(m.group(1))}"'
            + (f' title="{html.escape(m.group(3))}"' if m.group(3) else "")
            + " />"
        ),
        text,
    )
    # Links: [text](url)
    def link_sub(m: re.Match[str]) -> str:
        label = m.group(1)
        url = m.group(2)
        title = m.group(3)
        # Cross-link to KB HTML page if href references a known KB filename.
        href = _maybe_rewrite_kb_link(url)
        attrs = f' href="{html.escape(href)}"'
        if title:
            attrs += f' title="{html.escape(title)}"'
        if href.startswith("http"):
            attrs += ' target="_blank" rel="noopener"'
        return stash(f"<a{attrs}>{label}</a>")

    text = re.sub(
        r"\[([^\]]+)\]\(([^)\s]+)(?:\s+\"([^\"]*)\")?\)",
        link_sub,
        text,
    )
    # Autolinks: <http://...>
    text = re.sub(
        r"&lt;(https?://[^\s&]+)&gt;",
        lambda m: stash(f'<a href="{html.escape(m.group(1))}" target="_blank" rel="noopener">{html.escape(m.group(1))}</a>'),
        text,
    )
    # Bold + italic — order matters.
    text = re.sub(r"\*\*\*([^*]+)\*\*\*", r"<strong><em>\1</em></strong>", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<!\w)\*([^*\s][^*]*[^*\s]|\S)\*(?!\w)", r"<em>\1</em>", text)
    text = re.sub(r"(?<!\w)_([^_\s][^_]*[^_\s]|\S)_(?!\w)", r"<em>\1</em>", text)
    # Strikethrough.
    text = re.sub(r"~~([^~]+)~~", r"<del>\1</del>", text)

    # Restore placeholders.
    def restore(m: re.Match[str]) -> str:
        idx = int(m.group(1))
        return placeholders[idx]

    text = re.sub(r"\x00(\d+)\x00", restore, text)
    return text


def _maybe_rewrite_kb_link(url: str) -> str:
    """Rewrite KB markdown links to the HTML version if it would exist."""
    if url.startswith(("http://", "https://", "#", "mailto:")):
        return url
    base = os.path.basename(url)
    if base in KB_TARGETS and url.endswith(".md"):
        return url[:-3] + ".html"
    if url.startswith(".claude/plans/") and url.endswith(".md"):
        return url[:-3] + ".html"
    if url.startswith(".claude/specs/") and url.endswith(".md"):
        return url[:-3] + ".html"
    return url


def _strip_frontmatter(lines: list[str]) -> tuple[dict, list[str]]:
    if not lines or not lines[0].startswith("---"):
        return {}, lines
    end = None
    for i, line in enumerate(lines[1:], start=1):
        if line.startswith("---"):
            end = i
            break
    if end is None:
        return {}, lines
    fm: dict = {}
    for raw in lines[1:end]:
        if ":" in raw:
            k, _, v = raw.partition(":")
            fm[k.strip()] = v.strip().strip("'\"")
    return fm, lines[end + 1 :]


def md_to_html(md: str) -> tuple[str, list[tuple[int, str, str]]]:
    """Returns (html_body, toc) where toc is [(level, slug, text), ...]."""
    lines = md.splitlines()
    fm, lines = _strip_frontmatter(lines)
    out: list[str] = []
    toc: list[tuple[int, str, str]] = []
    i = 0
    n = len(lines)
    seen_slugs: dict[str, int] = {}

    def push_para(buf: list[str]) -> None:
        if not buf:
            return
        joined = " ".join(buf).strip()
        if joined:
            out.append(f"<p>{_inline(joined)}</p>")
        buf.clear()

    while i < n:
        line = lines[i]
        # Fenced code block.
        m = re.match(r"^```(\S*)\s*$", line)
        if m:
            lang = m.group(1)
            i += 1
            code: list[str] = []
            while i < n and not re.match(r"^```\s*$", lines[i]):
                code.append(lines[i])
                i += 1
            i += 1  # consume closing ```
            cls = f' class="lang-{html.escape(lang)}"' if lang else ""
            out.append(f"<pre><code{cls}>{html.escape(chr(10).join(code))}</code></pre>")
            continue

        # Heading.
        m = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line)
        if m:
            level = len(m.group(1))
            text = m.group(2)
            slug = _slugify(re.sub(r"[`*_]", "", text))
            seen_slugs[slug] = seen_slugs.get(slug, 0) + 1
            if seen_slugs[slug] > 1:
                slug = f"{slug}-{seen_slugs[slug]}"
            toc.append((level, slug, text))
            out.append(f'<h{level} id="{slug}"><a class="anchor" href="#{slug}">#</a> {_inline(text)}</h{level}>')
            i += 1
            continue

        # Setext heading (=== or ---).
        if i + 1 < n:
            nxt = lines[i + 1]
            if line.strip() and re.match(r"^=+\s*$", nxt):
                slug = _slugify(line.strip())
                seen_slugs[slug] = seen_slugs.get(slug, 0) + 1
                toc.append((1, slug, line.strip()))
                out.append(f'<h1 id="{slug}"><a class="anchor" href="#{slug}">#</a> {_inline(line.strip())}</h1>')
                i += 2
                continue
            if line.strip() and re.match(r"^-+\s*$", nxt) and not re.match(r"^\s*$", line):
                slug = _slugify(line.strip())
                seen_slugs[slug] = seen_slugs.get(slug, 0) + 1
                toc.append((2, slug, line.strip()))
                out.append(f'<h2 id="{slug}"><a class="anchor" href="#{slug}">#</a> {_inline(line.strip())}</h2>')
                i += 2
                continue

        # Horizontal rule.
        if re.match(r"^\s*([-*_])\s*\1\s*\1[\s\1]*$", line) or re.match(r"^---+$|^\*\*\*+$|^___+$", line.strip()):
            out.append("<hr />")
            i += 1
            continue

        # Blockquote (multi-line).
        if line.startswith(">"):
            buf: list[str] = []
            while i < n and lines[i].startswith(">"):
                buf.append(re.sub(r"^>\s?", "", lines[i]))
                i += 1
            inner_html, _ = md_to_html("\n".join(buf))
            out.append(f"<blockquote>{inner_html}</blockquote>")
            continue

        # Table (GFM).
        if "|" in line and i + 1 < n and re.match(r"^\s*\|?[\s:|-]+\|?\s*$", lines[i + 1]):
            header = [c.strip() for c in line.strip().strip("|").split("|")]
            sep = lines[i + 1]
            aligns: list[str] = []
            for c in sep.strip().strip("|").split("|"):
                c = c.strip()
                left = c.startswith(":")
                right = c.endswith(":")
                if left and right:
                    aligns.append("center")
                elif right:
                    aligns.append("right")
                else:
                    aligns.append("left")
            rows: list[list[str]] = []
            j = i + 2
            while j < n and "|" in lines[j] and lines[j].strip():
                rows.append([c.strip() for c in lines[j].strip().strip("|").split("|")])
                j += 1
            i = j
            head_cells = "".join(
                f'<th style="text-align:{aligns[k] if k < len(aligns) else "left"}">{_inline(c)}</th>'
                for k, c in enumerate(header)
            )
            body_rows = "".join(
                "<tr>" + "".join(
                    f'<td style="text-align:{aligns[k] if k < len(aligns) else "left"}">{_inline(c)}</td>'
                    for k, c in enumerate(row)
                ) + "</tr>"
                for row in rows
            )
            out.append(f'<table><thead><tr>{head_cells}</tr></thead><tbody>{body_rows}</tbody></table>')
            continue

        # Lists (ul/ol).
        m_ul = re.match(r"^(\s*)([-*+])\s+(.*)$", line)
        m_ol = re.match(r"^(\s*)(\d+)\.\s+(.*)$", line)
        if m_ul or m_ol:
            ordered = m_ol is not None
            i, items = _consume_list(lines, i, ordered)
            tag = "ol" if ordered else "ul"
            rendered_items = []
            for itm in items:
                # If item content has multiple paragraphs/lists, recurse.
                if "\n" in itm.strip():
                    sub_html, _ = md_to_html(itm)
                    rendered_items.append(f"<li>{sub_html}</li>")
                else:
                    rendered_items.append(f"<li>{_inline(itm.strip())}</li>")
            out.append(f"<{tag}>" + "".join(rendered_items) + f"</{tag}>")
            continue

        # Blank line.
        if not line.strip():
            i += 1
            continue

        # Paragraph (gather contiguous non-blank, non-special lines).
        buf = [line]
        i += 1
        while i < n:
            nxt = lines[i]
            if not nxt.strip():
                break
            if re.match(r"^(#{1,6}\s|```|>\s|\s*[-*+]\s|\s*\d+\.\s|---+$)", nxt):
                break
            buf.append(nxt)
            i += 1
        push_para(buf)

    return "\n".join(out), toc


def _consume_list(lines: list[str], start: int, ordered: bool) -> tuple[int, list[str]]:
    items: list[str] = []
    current: list[str] = []
    i = start
    n = len(lines)
    base_indent = None
    pat = r"^(\s*)(\d+)\.\s+(.*)$" if ordered else r"^(\s*)([-*+])\s+(.*)$"
    while i < n:
        line = lines[i]
        m = re.match(pat, line)
        if m:
            indent = len(m.group(1))
            if base_indent is None:
                base_indent = indent
            if indent < base_indent:
                break
            if indent == base_indent:
                if current:
                    items.append("\n".join(current))
                    current = []
                current.append(m.group(3))
                i += 1
                continue
            # nested — append as-is to current item.
            current.append(line[base_indent:])
            i += 1
            continue
        if not line.strip():
            # Lookahead — if next line continues the list at same indent, keep going; else stop.
            if i + 1 < n:
                nxt = lines[i + 1]
                m2 = re.match(pat, nxt)
                if m2 and len(m2.group(1)) == base_indent:
                    current.append("")
                    i += 1
                    continue
            break
        # Continuation line (indented).
        if line.startswith(" " * (base_indent + 1)) or line.startswith("\t"):
            current.append(line[base_indent:].rstrip() if line.startswith(" " * base_indent) else line.rstrip())
            i += 1
            continue
        break
    if current:
        items.append("\n".join(current))
    return i, items


# ---------------------------------------------------------------------------
# HTML template + emit.
# ---------------------------------------------------------------------------

CSS = r"""
:root {
  --fg: #1f2328;
  --fg-muted: #59636e;
  --bg: #ffffff;
  --bg-elev: #f6f8fa;
  --border: #d1d9e0;
  --accent: #0969da;
  --accent-hover: #0550ae;
  --code-bg: #f6f8fa;
  --critical: #cf222e;
  --high: #d1242f;
  --medium: #bf8700;
  --low: #1f883d;
  --good: #1a7f37;
  --max-w: 980px;
  --nav-w: 280px;
}
@media (prefers-color-scheme: dark) {
  :root {
    --fg: #e6edf3;
    --fg-muted: #9198a1;
    --bg: #0d1117;
    --bg-elev: #151b23;
    --border: #3d444d;
    --accent: #4493f8;
    --accent-hover: #58a6ff;
    --code-bg: #151b23;
  }
}
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; }
body {
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Helvetica Neue", Arial, sans-serif;
  font-size: 16px;
  line-height: 1.6;
  color: var(--fg);
  background: var(--bg);
  -webkit-font-smoothing: antialiased;
}
.app { display: grid; grid-template-columns: var(--nav-w) 1fr; min-height: 100vh; }
.sidebar {
  position: sticky; top: 0; align-self: start; height: 100vh; overflow-y: auto;
  background: var(--bg-elev); border-right: 1px solid var(--border); padding: 24px 18px;
}
.sidebar h2 { font-size: 12px; text-transform: uppercase; letter-spacing: 0.05em; color: var(--fg-muted); margin: 0 0 12px; }
.sidebar a {
  display: block; padding: 6px 10px; margin: 1px 0; border-radius: 6px;
  color: var(--fg); text-decoration: none; font-size: 13px;
  border-left: 3px solid transparent;
}
.sidebar a:hover { background: var(--bg); color: var(--accent); }
.sidebar a.lvl-2 { padding-left: 22px; font-size: 13px; }
.sidebar a.lvl-3 { padding-left: 34px; font-size: 12px; color: var(--fg-muted); }
.sidebar a.lvl-4, .sidebar a.lvl-5, .sidebar a.lvl-6 { padding-left: 46px; font-size: 12px; color: var(--fg-muted); }
.sidebar .meta { margin-top: 24px; padding-top: 16px; border-top: 1px solid var(--border); font-size: 12px; color: var(--fg-muted); }
.sidebar .meta a { display: inline; padding: 0; font-size: 12px; color: var(--accent); }
.sidebar .meta div { margin: 4px 0; }
.main { padding: 56px 64px; max-width: var(--max-w); width: 100%; }
.header { margin-bottom: 32px; padding-bottom: 24px; border-bottom: 1px solid var(--border); }
.header .eyebrow { font-size: 12px; text-transform: uppercase; letter-spacing: 0.08em; color: var(--fg-muted); }
.header h1 { font-size: 32px; line-height: 1.2; margin: 4px 0 12px; }
.header .meta { font-size: 13px; color: var(--fg-muted); }
.header .meta span { margin-right: 16px; }
.content h1, .content h2, .content h3, .content h4, .content h5, .content h6 { line-height: 1.25; margin-top: 28px; margin-bottom: 12px; }
.content h1 { font-size: 28px; }
.content h2 { font-size: 22px; padding-bottom: 6px; border-bottom: 1px solid var(--border); }
.content h3 { font-size: 18px; }
.content h4 { font-size: 16px; }
.content p { margin: 12px 0; }
.content a { color: var(--accent); text-decoration: none; }
.content a:hover { color: var(--accent-hover); text-decoration: underline; }
.content a.anchor { color: var(--fg-muted); opacity: 0; margin-right: 6px; transition: opacity .12s; }
.content h1:hover .anchor, .content h2:hover .anchor, .content h3:hover .anchor, .content h4:hover .anchor { opacity: 1; }
.content code { font-family: "SF Mono", Monaco, "Cascadia Code", Consolas, monospace; font-size: 13px; background: var(--code-bg); padding: 2px 6px; border-radius: 4px; }
.content pre { background: var(--code-bg); border: 1px solid var(--border); padding: 14px 16px; border-radius: 8px; overflow-x: auto; line-height: 1.45; }
.content pre code { background: transparent; padding: 0; font-size: 13px; }
.content blockquote { margin: 14px 0; padding: 4px 16px; border-left: 4px solid var(--border); color: var(--fg-muted); background: var(--bg-elev); border-radius: 0 6px 6px 0; }
.content table { border-collapse: collapse; width: 100%; margin: 14px 0; font-size: 14px; display: block; overflow-x: auto; }
.content th, .content td { border: 1px solid var(--border); padding: 8px 12px; }
.content th { background: var(--bg-elev); font-weight: 600; }
.content tr:nth-child(even) td { background: var(--bg-elev); }
.content ul, .content ol { padding-left: 28px; }
.content li { margin: 4px 0; }
.content li > ul, .content li > ol { margin: 4px 0; }
.content hr { border: none; border-top: 1px solid var(--border); margin: 28px 0; }
.content img { max-width: 100%; border-radius: 6px; }
.sev-critical { color: #fff; background: var(--critical); padding: 1px 6px; border-radius: 4px; font-weight: 600; }
.sev-high { color: var(--high); font-weight: 600; }
.sev-medium { color: var(--medium); font-weight: 600; }
.sev-low { color: var(--low); }
.sev-good { color: var(--good); font-weight: 600; }
details { background: var(--bg-elev); border: 1px solid var(--border); border-radius: 8px; padding: 8px 14px; margin: 12px 0; }
details > summary { cursor: pointer; font-weight: 600; padding: 6px 0; }
.footer { margin-top: 56px; padding-top: 24px; border-top: 1px solid var(--border); font-size: 12px; color: var(--fg-muted); }
.footer a { color: var(--accent); text-decoration: none; }
.toggle { display: none; }
@media (max-width: 900px) {
  .app { grid-template-columns: 1fr; }
  .sidebar { position: relative; height: auto; max-height: 50vh; border-right: none; border-bottom: 1px solid var(--border); }
  .main { padding: 24px 20px; }
  .header h1 { font-size: 26px; }
}
@media print {
  .sidebar { display: none; }
  .app { grid-template-columns: 1fr; }
  .main { padding: 0; max-width: none; }
  .content a.anchor { display: none; }
}
"""

JS = r"""
// Highlight current section in TOC on scroll.
(function () {
  var headings = document.querySelectorAll('.content h1[id], .content h2[id], .content h3[id]');
  var links = document.querySelectorAll('.sidebar a[href^="#"]');
  if (!('IntersectionObserver' in window)) return;
  var byId = {};
  links.forEach(function (a) { byId[a.getAttribute('href').slice(1)] = a; });
  var io = new IntersectionObserver(function (entries) {
    entries.forEach(function (e) {
      var a = byId[e.target.id];
      if (!a) return;
      if (e.isIntersecting) a.style.borderLeftColor = 'var(--accent)';
      else a.style.borderLeftColor = 'transparent';
    });
  }, { rootMargin: '-40% 0px -50% 0px' });
  headings.forEach(function (h) { io.observe(h); });
})();
"""


def _apply_severity_classes(rendered: str) -> str:
    """Wrap severity keywords inside text nodes (avoid touching tags)."""
    parts = re.split(r"(<[^>]+>)", rendered)
    for i, part in enumerate(parts):
        if i % 2 == 1:
            continue  # tag
        for pat, cls in SEVERITY_PATTERNS:
            part = pat.sub(lambda m, c=cls: f'<span class="{c}">{m.group(0)}</span>', part)
        parts[i] = part
    return "".join(parts)


def _build_toc(toc: list[tuple[int, str, str]]) -> str:
    if not toc:
        return ""
    items = []
    min_level = min(level for level, _, _ in toc)
    for level, slug, text in toc:
        rel = level - min_level + 2
        clean = re.sub(r"<[^>]+>", "", _inline(text))
        items.append(f'<a class="lvl-{rel}" href="#{slug}">{clean}</a>')
    return "\n".join(items)


def _detect_skill(md_path: Path, fm: dict) -> str:
    """Best-effort skill name from frontmatter or path conventions."""
    if fm.get("skill"):
        return str(fm["skill"])
    if fm.get("generator"):
        return str(fm["generator"])
    parts = md_path.parts
    for marker in ("plans", "specs", "qa", "reports", ".goals", "knowledge"):
        if marker in parts:
            idx = parts.index(marker)
            if marker == "plans":
                return "planning"
            if marker == "specs":
                return "planning"
            if marker == "qa":
                return "qa"
            if marker == ".goals":
                return "goal"
            if marker == "knowledge":
                return "knowledge-base"
            if marker == "reports":
                return "reporter"
    if md_path.name == "project-profile.md":
        return "calibrate"
    return "skill"


def _project_name(project_dir: Path) -> str:
    name = project_dir.name
    if name.startswith("."):
        name = project_dir.parent.name
    return name


def render_html(md_path: Path, output_path: Path | None = None, project_dir: Path | None = None) -> Path:
    project_dir = project_dir or _resolve_project_dir(md_path)
    raw = md_path.read_text(encoding="utf-8", errors="replace")
    fm_lines = raw.splitlines()
    fm, _ = _strip_frontmatter(fm_lines)
    body_html, toc = md_to_html(raw)
    body_html = _apply_severity_classes(body_html)
    title = fm.get("title") or _derive_title(raw, md_path)
    skill = _detect_skill(md_path, fm)
    project = _project_name(project_dir)
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    try:
        rel_path = md_path.relative_to(project_dir)
    except ValueError:
        rel_path = md_path

    try:
        rel_index = os.path.relpath(project_dir / ".claude" / "html-index.html", md_path.parent)
    except ValueError:
        rel_index = "../html-index.html"

    toc_html = _build_toc(toc)
    sidebar = f"""
    <aside class="sidebar">
      <h2>On this page</h2>
      <nav>{toc_html or '<div style="color:var(--fg-muted);font-size:13px">No headings</div>'}</nav>
      <div class="meta">
        <div><strong>Project:</strong> {html.escape(project)}</div>
        <div><strong>Skill:</strong> {html.escape(skill)}</div>
        <div><strong>Source:</strong> <code style="font-size:11px">{html.escape(str(rel_path))}</code></div>
        <div><a href="{html.escape(rel_index)}">↩ Project index</a></div>
      </div>
    </aside>
    """

    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<meta name="generator" content="claude-agents render-html v{VERSION}" />
<meta name="claude-agents-skill" content="{html.escape(skill)}" />
<meta name="claude-agents-project" content="{html.escape(project)}" />
<meta property="og:title" content="{html.escape(title)}" />
<meta property="og:description" content="{html.escape(skill)} output for {html.escape(project)}" />
<title>{html.escape(title)} — {html.escape(project)}</title>
<style>{CSS}</style>
</head>
<body>
<div class="app">
{sidebar}
<main class="main">
  <header class="header">
    <div class="eyebrow">{html.escape(skill)} · {html.escape(project)}</div>
    <h1>{html.escape(title)}</h1>
    <div class="meta">
      <span>Generated {html.escape(generated)}</span>
      <span><code>{html.escape(str(rel_path))}</code></span>
    </div>
  </header>
  <article class="content">
{body_html}
  </article>
  <footer class="footer">
    Rendered by <a href="https://github.com/ArthTech-AI/arth-sarathi">arth-sarathi</a> · render-html v{VERSION}
  </footer>
</main>
</div>
<script>{JS}</script>
</body>
</html>
"""
    output_path = output_path or md_path.with_suffix(".html")
    output_path.write_text(page, encoding="utf-8")
    return output_path


def _derive_title(raw: str, md_path: Path) -> str:
    for line in raw.splitlines():
        m = re.match(r"^#\s+(.+?)\s*#*\s*$", line)
        if m:
            return m.group(1)
    return md_path.stem.replace("-", " ").replace("_", " ").title()


def _resolve_project_dir(md_path: Path) -> Path:
    cur = md_path.resolve().parent
    for _ in range(10):
        if (cur / ".claude").is_dir() or (cur / "CLAUDE.md").is_file() or (cur / ".git").exists():
            return cur
        if cur.parent == cur:
            break
        cur = cur.parent
    return md_path.resolve().parent


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("usage: render-html.py <input.md> [output.html]", file=sys.stderr)
        return 2
    md_path = Path(argv[1]).expanduser().resolve()
    if not md_path.is_file():
        print(f"render-html: input not found: {md_path}", file=sys.stderr)
        return 1
    output_path = Path(argv[2]).expanduser().resolve() if len(argv) >= 3 else None
    try:
        result = render_html(md_path, output_path)
    except Exception as exc:  # never crash the hook caller
        print(f"render-html: failed to render {md_path}: {exc}", file=sys.stderr)
        return 1
    print(str(result))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
