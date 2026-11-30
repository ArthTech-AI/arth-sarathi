#!/usr/bin/env python3
"""
render-html-index.py — Build .claude/html-index.html, the project's living wiki.

Scans every HTML output produced by `render-html.py` plus the project's
knowledge base, and emits a single browsable index that ties them together
into a navigable knowledge graph.

Sections (rendered when content exists):
  1. Project overview        — name + description from project-profile.md / CLAUDE.md
  2. Knowledge base          — conventions, patterns, domain, vocabulary, decisions
  3. Plans & specs           — .claude/plans/*.html, .claude/specs/*.html
  4. Goals                   — .claude/.goals/*.html
  5. QA reports              — .claude/qa/*.html
  6. Status reports          — .claude/reports/*.html
  7. Other artifacts         — anything else under .claude/ that has an .html
  8. Wikis                   — .claude/wikis/*/wiki/index.html  (if /wiki-knowledge-base used)
  9. Arth Intelligence       — extra panel when an Arth install is detected nearby

No external deps. Idempotent: running twice produces no diff.

Usage:
    python3 render-html-index.py [project_dir]

Returns 0 on success, 1 on failure. Always writes <project>/.claude/html-index.html.
"""

from __future__ import annotations

import html
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

VERSION = "1.0.0"


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------

def _resolve_project_dir(arg: str | None) -> Path:
    if arg:
        return Path(arg).expanduser().resolve()
    cwd = Path.cwd().resolve()
    cur = cwd
    for _ in range(10):
        if (cur / ".claude").is_dir() or (cur / "CLAUDE.md").is_file() or (cur / ".git").exists():
            return cur
        if cur.parent == cur:
            break
        cur = cur.parent
    return cwd


def _read_text(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _project_summary(project: Path) -> tuple[str, str]:
    """Return (project_name, one_line_description) from project-profile.md or CLAUDE.md."""
    name = project.name
    desc = ""
    profile = project / ".claude" / "project-profile.md"
    if profile.is_file():
        text = _read_text(profile)
        m = re.search(r"^#\s+(.+?)\s*$", text, re.MULTILINE)
        if m:
            line = m.group(1)
            line = re.sub(r"^Project Profile[:\s—-]*", "", line, flags=re.IGNORECASE)
            if line.strip():
                name = line.strip()
        m2 = re.search(r"^>\s*(.+?)\s*$", text, re.MULTILINE)
        if m2:
            desc = m2.group(1)
    if not desc:
        claude_md = project / "CLAUDE.md"
        if claude_md.is_file():
            txt = _read_text(claude_md)
            m = re.search(r"##\s*Project Overview\s*\n+([^\n#]+)", txt)
            if m:
                desc = m.group(1).strip()
    return name, desc


def _file_meta(p: Path) -> dict:
    try:
        st = p.stat()
        ts = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc)
        return {
            "size": st.st_size,
            "mtime": ts.strftime("%Y-%m-%d %H:%M UTC"),
            "mtime_epoch": int(st.st_mtime),
        }
    except OSError:
        return {"size": 0, "mtime": "", "mtime_epoch": 0}


def _summarize_md(md_path: Path, max_chars: int = 240) -> str:
    """Pull a one-line summary out of a markdown file."""
    if not md_path.is_file():
        return ""
    txt = _read_text(md_path)
    in_fm = txt.startswith("---")
    lines = txt.splitlines()
    start = 0
    if in_fm:
        for i, line in enumerate(lines[1:], start=1):
            if line.startswith("---"):
                start = i + 1
                break
    skip_first_h1 = True
    for line in lines[start:]:
        s = line.strip()
        if not s:
            continue
        if s.startswith("#"):
            if skip_first_h1:
                skip_first_h1 = False
                continue
            continue
        if s.startswith(">"):
            return s.lstrip("> ").strip()[:max_chars]
        # Skip pure markup lines.
        if re.match(r"^[-*_=]{3,}$", s):
            continue
        if s.startswith("```"):
            continue
        return re.sub(r"[*_`]", "", s)[:max_chars]
    return ""


def _discover_artifacts(project: Path) -> dict[str, list[dict]]:
    claude = project / ".claude"
    sections: dict[str, list[dict]] = {
        "plans": [],
        "specs": [],
        "goals": [],
        "qa": [],
        "reports": [],
        "knowledge": [],
        "wikis": [],
        "other": [],
        "profile": [],
    }
    def add(kind: str, html_path: Path, md_path: Path | None = None) -> None:
        meta = _file_meta(html_path)
        summary = _summarize_md(md_path) if md_path else ""
        try:
            rel_html = html_path.relative_to(claude)
        except ValueError:
            # Native Codex plans live outside protected host configuration paths.
            # Keep one shared index, with links relative to .claude/html-index.html.
            try:
                native = html_path.relative_to(project / '.arth/plans')
            except ValueError:
                return
            rel_html = Path('../.arth/plans') / native
        md_link = ''
        if md_path:
            try:
                md_link = str(md_path.relative_to(claude))
            except ValueError:
                md_link = str(Path('../.arth/plans') / md_path.relative_to(project / '.arth/plans'))
        sections[kind].append({
            "name": html_path.stem,
            "html": str(rel_html),
            "md": md_link,
            "summary": summary,
            **meta,
        })

    # Plans + specs.
    for kind, sub in (("plans", "plans"), ("specs", "specs")):
        d = claude / sub
        if d.is_dir():
            for html_file in sorted(d.glob("*.html")):
                md_file = html_file.with_suffix(".md")
                add(kind, html_file, md_file if md_file.is_file() else None)

    native_plans = project / '.arth/plans'
    if native_plans.is_dir():
        for html_file in sorted(native_plans.glob('*.html')):
            md_file = html_file.with_suffix('.md')
            add('plans', html_file, md_file if md_file.is_file() else None)

    # Goals.
    goals_dir = claude / ".goals"
    if goals_dir.is_dir():
        for html_file in sorted(goals_dir.glob("*.html")):
            md_file = html_file.with_suffix(".md")
            add("goals", html_file, md_file if md_file.is_file() else None)

    # QA + reports.
    for kind in ("qa", "reports"):
        d = claude / kind
        if d.is_dir():
            for html_file in sorted(d.rglob("*.html")):
                md_file = html_file.with_suffix(".md")
                add(kind, html_file, md_file if md_file.is_file() else None)

    # Knowledge base.
    kb_dir = claude / "knowledge" / "shared"
    if kb_dir.is_dir():
        for html_file in sorted(kb_dir.glob("*.html")):
            md_file = html_file.with_suffix(".md")
            add("knowledge", html_file, md_file if md_file.is_file() else None)

    # project-profile.
    profile_html = claude / "project-profile.html"
    if profile_html.is_file():
        add("profile", profile_html, claude / "project-profile.md")

    # Wikis (from /wiki-knowledge-base — index pages only).
    wikis_dir = claude / "wikis"
    if wikis_dir.is_dir():
        for wiki_root in sorted(wikis_dir.iterdir()):
            if not wiki_root.is_dir():
                continue
            wiki_index_html = wiki_root / "wiki" / "index.html"
            wiki_index_md = wiki_root / "wiki" / "index.md"
            if wiki_index_html.is_file():
                add("wikis", wiki_index_html, wiki_index_md if wiki_index_md.is_file() else None)
            elif wiki_index_md.is_file():
                # Wiki exists but hasn't been rendered to HTML yet.
                meta = _file_meta(wiki_index_md)
                rel_md = wiki_index_md.relative_to(claude)
                sections["wikis"].append({
                    "name": wiki_root.name,
                    "html": "",
                    "md": str(rel_md),
                    "summary": _summarize_md(wiki_index_md),
                    "pending": True,
                    **meta,
                })

    # Other .html files anywhere under .claude/ that aren't already captured.
    captured = {
        item["html"] for items in sections.values() for item in items if item.get("html")
    }
    for html_file in sorted(claude.rglob("*.html")):
        try:
            rel = html_file.relative_to(claude)
        except ValueError:
            continue
        if str(rel) == "html-index.html":
            continue
        if str(rel) in captured:
            continue
        # Skip files inside known sections that didn't pass earlier filters.
        if rel.parts and rel.parts[0] in {"plans", "specs", ".goals", "qa", "reports", "wikis", "knowledge"}:
            continue
        if rel.name == "project-profile.html":
            continue
        meta = _file_meta(html_file)
        md_file = html_file.with_suffix(".md")
        sections["other"].append({
            "name": html_file.stem,
            "html": str(rel),
            "md": str(md_file.relative_to(claude)) if md_file.is_file() else "",
            "summary": _summarize_md(md_file) if md_file.is_file() else "",
            **meta,
        })

    # Sort each section by mtime descending.
    for items in sections.values():
        items.sort(key=lambda it: it.get("mtime_epoch", 0), reverse=True)

    return sections


# ---------------------------------------------------------------------------
# Arth detection
# ---------------------------------------------------------------------------

def _detect_arth(project: Path) -> dict | None:
    """Look for an Arth Intelligence install nearby. Returns metadata dict or None."""
    if os.environ.get("CLAUDE_AGENTS_DISABLE_ARTH") == "1":
        return None

    candidates: list[Path] = []
    # Sibling install (common monorepo layout: ArthAI/arth and ArthAI/<project>).
    candidates.append(project.parent / "arth")
    # Sub-project layout.
    candidates.append(project / "arth")
    # Hidden install root.
    candidates.append(project / ".claude" / "arth")
    # Home install.
    home = Path.home()
    candidates.append(home / ".arth")
    candidates.append(home / "ArthAI" / "arth")

    for path in candidates:
        if not path.is_dir():
            continue
        # Heuristics: must contain something arth-shaped.
        markers = [
            path / "package.json",
            path / "packages" / "engine",
            path / "packages" / "dashboard",
            path / "docker-compose.yml",
        ]
        score = sum(1 for m in markers if m.exists())
        if score >= 2:
            return {
                "path": str(path),
                "dashboard": "http://localhost:3000",
                "found_via": "filesystem",
            }

    # Env var override.
    if os.environ.get("ARTH_HOME"):
        ah = Path(os.environ["ARTH_HOME"])
        if ah.is_dir():
            return {"path": str(ah), "dashboard": "http://localhost:3000", "found_via": "env"}

    return None


# ---------------------------------------------------------------------------
# Knowledge graph (lightweight cross-reference)
# ---------------------------------------------------------------------------

def _build_kg_links(project: Path, sections: dict[str, list[dict]]) -> dict[str, list[str]]:
    """For each artifact, find the KB pages it references (by filename mention)."""
    kb_files = {item["name"]: item["html"] for item in sections.get("knowledge", [])}
    if not kb_files:
        return {}
    links: dict[str, list[str]] = {}
    for kind, items in sections.items():
        if kind == "knowledge":
            continue
        for item in items:
            md_rel = item.get("md")
            if not md_rel:
                continue
            md_path = project / ".claude" / md_rel
            if not md_path.is_file():
                continue
            text = _read_text(md_path).lower()
            referenced = []
            for kb_name in kb_files:
                if kb_name.lower() in text:
                    referenced.append(kb_name)
            if referenced:
                key = f"{kind}/{item['name']}"
                links[key] = referenced
    return links


# ---------------------------------------------------------------------------
# HTML emission
# ---------------------------------------------------------------------------

CSS = r"""
:root {
  --fg: #1f2328; --fg-muted: #59636e; --bg: #ffffff; --bg-elev: #f6f8fa;
  --border: #d1d9e0; --accent: #0969da; --accent-hover: #0550ae;
  --critical: #cf222e; --high: #d1242f; --medium: #bf8700; --low: #1f883d;
  --good: #1a7f37;
}
@media (prefers-color-scheme: dark) {
  :root {
    --fg: #e6edf3; --fg-muted: #9198a1; --bg: #0d1117; --bg-elev: #151b23;
    --border: #3d444d; --accent: #4493f8; --accent-hover: #58a6ff;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0; padding: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Helvetica Neue", Arial, sans-serif;
  font-size: 16px; line-height: 1.55; color: var(--fg); background: var(--bg);
  -webkit-font-smoothing: antialiased;
}
.shell { max-width: 1200px; margin: 0 auto; padding: 56px 32px; }
.hero {
  display: flex; align-items: flex-start; justify-content: space-between; gap: 32px;
  border-bottom: 1px solid var(--border); padding-bottom: 24px; margin-bottom: 32px;
}
.hero h1 { margin: 0; font-size: 32px; line-height: 1.2; }
.hero .desc { margin: 8px 0 0; color: var(--fg-muted); max-width: 720px; font-size: 15px; }
.hero .meta { font-size: 12px; color: var(--fg-muted); margin-top: 12px; }
.hero .meta span { margin-right: 16px; }
.hero .arth-badge {
  background: var(--accent); color: white; padding: 8px 14px; border-radius: 8px;
  font-size: 13px; text-decoration: none; white-space: nowrap;
}
.hero .arth-badge:hover { background: var(--accent-hover); }
.tabs { display: flex; gap: 4px; border-bottom: 1px solid var(--border); margin-bottom: 24px; flex-wrap: wrap; }
.tabs button {
  background: none; border: none; padding: 10px 16px; cursor: pointer;
  font-size: 14px; color: var(--fg-muted); border-bottom: 2px solid transparent;
  font-family: inherit;
}
.tabs button[aria-selected="true"] { color: var(--accent); border-bottom-color: var(--accent); font-weight: 600; }
.tabs button:hover { color: var(--accent); }
.tab-panel { display: none; }
.tab-panel[data-active="true"] { display: block; }
.section { margin-bottom: 40px; }
.section h2 { font-size: 18px; margin: 0 0 4px; display: flex; align-items: baseline; gap: 12px; }
.section h2 .count { font-size: 13px; color: var(--fg-muted); font-weight: 400; }
.section .desc { font-size: 13px; color: var(--fg-muted); margin: 0 0 14px; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 12px; }
.card {
  display: block; padding: 16px; background: var(--bg-elev);
  border: 1px solid var(--border); border-radius: 10px;
  text-decoration: none; color: var(--fg); transition: border-color .12s, transform .12s;
}
.card:hover { border-color: var(--accent); transform: translateY(-1px); }
.card .name { font-weight: 600; margin-bottom: 4px; }
.card .summary { font-size: 13px; color: var(--fg-muted); line-height: 1.5; }
.card .meta { display: flex; justify-content: space-between; margin-top: 10px; font-size: 11px; color: var(--fg-muted); }
.card.pending { opacity: 0.7; border-style: dashed; }
.card.pending .name::after { content: " (md only)"; color: var(--fg-muted); font-weight: 400; }
.kb-card { background: linear-gradient(135deg, rgba(9,105,218,0.06), rgba(31,136,61,0.03)); }
.empty { color: var(--fg-muted); font-style: italic; padding: 12px 0; }
.kg-links { margin-top: 8px; }
.kg-links a { font-size: 11px; padding: 2px 8px; background: var(--bg); border: 1px solid var(--border); border-radius: 999px; margin-right: 4px; text-decoration: none; color: var(--fg-muted); }
.kg-links a:hover { color: var(--accent); border-color: var(--accent); }
.search { margin-bottom: 20px; }
.search input {
  width: 100%; padding: 10px 14px; font-size: 14px; border: 1px solid var(--border);
  border-radius: 8px; background: var(--bg); color: var(--fg); font-family: inherit;
}
.search input:focus { outline: none; border-color: var(--accent); }
.footer { margin-top: 64px; padding-top: 20px; border-top: 1px solid var(--border); font-size: 12px; color: var(--fg-muted); }
.footer a { color: var(--accent); text-decoration: none; }
.arth-panel {
  margin: 24px 0; padding: 20px; border-radius: 10px;
  background: linear-gradient(135deg, rgba(9,105,218,0.08), rgba(9,105,218,0.02));
  border: 1px solid var(--accent);
}
.arth-panel h3 { margin: 0 0 8px; font-size: 16px; }
.arth-panel p { margin: 4px 0; font-size: 13px; color: var(--fg-muted); }
.arth-panel a { color: var(--accent); text-decoration: none; font-weight: 600; }
.recent-list { list-style: none; padding: 0; margin: 0; border: 1px solid var(--border); border-radius: 10px; overflow: hidden; }
.recent-list li { display: grid; grid-template-columns: 110px 1fr 130px 70px; gap: 16px; align-items: center; padding: 10px 16px; border-bottom: 1px solid var(--border); font-size: 14px; }
.recent-list li:last-child { border-bottom: none; }
.recent-list li:hover { background: var(--bg-elev); }
.recent-list .when { color: var(--fg-muted); font-size: 12px; font-variant-numeric: tabular-nums; }
.recent-list .label { display: inline-block; padding: 2px 8px; background: var(--bg-elev); border: 1px solid var(--border); border-radius: 999px; font-size: 11px; color: var(--fg-muted); white-space: nowrap; text-transform: lowercase; }
.recent-list a { color: var(--fg); text-decoration: none; font-weight: 500; }
.recent-list a:hover { color: var(--accent); }
.recent-list .size { color: var(--fg-muted); font-size: 12px; text-align: right; font-variant-numeric: tabular-nums; }
.tree { font-family: "SF Mono", Monaco, "Cascadia Code", Consolas, monospace; font-size: 13px; line-height: 1.7; }
.tree details { background: transparent; border: none; padding: 0; margin: 0; }
.tree details > summary { cursor: pointer; padding: 4px 0; list-style: none; outline: none; }
.tree details > summary::-webkit-details-marker { display: none; }
.tree details > summary::before { content: "▸"; display: inline-block; width: 1em; color: var(--fg-muted); transition: transform 0.15s; }
.tree details[open] > summary::before { transform: rotate(90deg); }
.tree .folder { font-weight: 600; color: var(--fg); }
.tree .folder-count { color: var(--fg-muted); font-weight: 400; font-size: 12px; margin-left: 6px; }
.tree ul { list-style: none; padding-left: 1.4em; margin: 0; border-left: 1px dashed var(--border); }
.tree li { padding: 2px 0; display: grid; grid-template-columns: 1fr auto auto; gap: 12px; align-items: center; }
.tree li a { color: var(--fg); text-decoration: none; }
.tree li a:hover { color: var(--accent); text-decoration: underline; }
.tree li .file-icon { color: var(--fg-muted); margin-right: 4px; }
.tree li .when { color: var(--fg-muted); font-size: 11px; font-variant-numeric: tabular-nums; }
.tree li .size { color: var(--fg-muted); font-size: 11px; font-variant-numeric: tabular-nums; }
@media (max-width: 720px) {
  .shell { padding: 24px 16px; }
  .hero { flex-direction: column; }
  .hero h1 { font-size: 26px; }
  .grid { grid-template-columns: 1fr; }
}
"""

JS = r"""
(function () {
  // Tabs.
  var tabs = document.querySelectorAll('.tabs button');
  tabs.forEach(function (btn) {
    btn.addEventListener('click', function () {
      var target = btn.getAttribute('data-tab');
      tabs.forEach(function (b) { b.setAttribute('aria-selected', b === btn ? 'true' : 'false'); });
      document.querySelectorAll('.tab-panel').forEach(function (p) {
        p.setAttribute('data-active', p.getAttribute('data-tab') === target ? 'true' : 'false');
      });
    });
  });
  // Search filter — works on cards (.card), recent rows (.recent-list li), and tree leaves (.tree li).
  var search = document.querySelector('.search input');
  if (search) {
    search.addEventListener('input', function () {
      var q = this.value.trim().toLowerCase();
      var active = '.tab-panel[data-active="true"] ';
      ['.card', '.recent-list li', '.tree li'].forEach(function (sel) {
        document.querySelectorAll(active + sel).forEach(function (el) {
          var hay = el.textContent.toLowerCase();
          el.style.display = (!q || hay.indexOf(q) !== -1) ? '' : 'none';
        });
      });
      // When searching, force-open tree folders so matches are visible.
      document.querySelectorAll(active + '.tree details').forEach(function (d) {
        if (q) d.setAttribute('open', '');
      });
    });
  }
})();
"""

SECTION_TITLES = {
    "knowledge": ("Knowledge base", "Conventions, patterns, domain rules — the project's accumulated wisdom."),
    "plans": ("Plans", "Feature plans from /planning."),
    "specs": ("Specs", "Specifications written before implementation."),
    "goals": ("Goals", "Objectives and evidence trails from /goal."),
    "qa": ("QA reports", "Test runs, regressions, and quality verdicts."),
    "reports": ("Status reports", "Stakeholder updates and project status."),
    "profile": ("Project profile", "Architecture and conventions snapshot from /calibrate."),
    "wikis": ("Topic wikis", "LLM-maintained knowledge bases via /wiki-knowledge-base."),
    "other": ("Other artifacts", "Additional HTML output discovered under .claude/."),
}

TAB_ORDER = ["overview", "recent", "tree", "knowledge", "plans", "specs", "goals", "qa", "reports", "wikis", "other"]
TAB_LABELS = {
    "overview": "Overview",
    "recent": "Recent",
    "tree": "Tree",
    "knowledge": "Knowledge base",
    "plans": "Plans & specs",
    "specs": "Specs",
    "goals": "Goals",
    "qa": "QA",
    "reports": "Reports",
    "wikis": "Wikis",
    "other": "Other",
}

KIND_LABELS = {
    "knowledge": "kb",
    "plans": "plan",
    "specs": "spec",
    "goals": "goal",
    "qa": "qa",
    "reports": "report",
    "profile": "profile",
    "wikis": "wiki",
    "other": "other",
}


def _format_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / 1024 / 1024:.1f} MB"


def _card(item: dict, kg_key: str | None, kg_links: dict[str, list[str]], kb_index: dict[str, str]) -> str:
    href = html.escape(item.get("html") or "#")
    name = html.escape(item.get("name", ""))
    summary = html.escape((item.get("summary") or "")[:240])
    mtime = html.escape(item.get("mtime") or "")
    size = _format_size(item.get("size", 0))
    pending = item.get("pending")
    cls = "card pending" if pending else "card"
    kg_html = ""
    if kg_key and kg_key in kg_links:
        bits = []
        for ref in kg_links[kg_key]:
            url = kb_index.get(ref)
            if url:
                bits.append(f'<a href="{html.escape(url)}">{html.escape(ref)}</a>')
        if bits:
            kg_html = '<div class="kg-links">↗ ' + " ".join(bits) + "</div>"
    if pending:
        return (
            f'<div class="{cls}" title="No HTML rendered yet">'
            f'<div class="name">{name}</div>'
            f'<div class="summary">{summary}</div>'
            f'<div class="meta"><span>{mtime}</span><span>{size}</span></div>'
            f'</div>'
        )
    return (
        f'<a class="{cls}" href="{href}">'
        f'<div class="name">{name}</div>'
        f'<div class="summary">{summary}</div>'
        f'<div class="meta"><span>{mtime}</span><span>{size}</span></div>'
        f'{kg_html}'
        f'</a>'
    )


def _section(kind: str, items: list[dict], kg_links: dict[str, list[str]], kb_index: dict[str, str]) -> str:
    title, desc = SECTION_TITLES.get(kind, (kind.title(), ""))
    if not items:
        return (
            f'<section class="section" id="section-{html.escape(kind)}">'
            f'<h2>{html.escape(title)} <span class="count">0</span></h2>'
            f'<p class="desc">{html.escape(desc)}</p>'
            f'<p class="empty">No artifacts yet — they\'ll appear here once a skill writes one.</p>'
            f'</section>'
        )
    cards = "\n".join(_card(it, f"{kind}/{it['name']}", kg_links, kb_index) for it in items)
    return (
        f'<section class="section" id="section-{html.escape(kind)}">'
        f'<h2>{html.escape(title)} <span class="count">{len(items)} item(s)</span></h2>'
        f'<p class="desc">{html.escape(desc)}</p>'
        f'<div class="grid">{cards}</div>'
        f'</section>'
    )


def _flatten_artifacts(sections: dict[str, list[dict]]) -> list[dict]:
    """Return every artifact across all sections, sorted by mtime descending."""
    flat: list[dict] = []
    for kind, items in sections.items():
        for item in items:
            entry = dict(item)
            entry["kind"] = kind
            flat.append(entry)
    flat.sort(key=lambda it: it.get("mtime_epoch", 0), reverse=True)
    return flat


def _recent_panel(flat: list[dict]) -> str:
    if not flat:
        return (
            '<section class="section">'
            '<h2>Recent activity</h2>'
            '<p class="empty">No artifacts yet.</p>'
            '</section>'
        )
    rows = []
    for it in flat:
        when = html.escape(it.get("mtime", "") or "")
        href = html.escape(it.get("html") or "#")
        name = html.escape(it.get("name", ""))
        kind = it.get("kind", "other")
        label = html.escape(KIND_LABELS.get(kind, kind))
        size = _format_size(it.get("size", 0))
        if not it.get("html"):
            link = f'<span title="No HTML rendered yet">{name} <em style="color:var(--fg-muted)">(md only)</em></span>'
        else:
            link = f'<a href="{href}">{name}</a>'
        rows.append(
            f'<li>'
            f'<span class="when">{when}</span>'
            f'<span>{link}</span>'
            f'<span class="label">{label}</span>'
            f'<span class="size">{size}</span>'
            f'</li>'
        )
    return (
        '<section class="section">'
        f'<h2>Recent activity <span class="count">{len(flat)} item(s)</span></h2>'
        '<p class="desc">Every HTML artifact across this project, newest first.</p>'
        f'<ul class="recent-list">{"".join(rows)}</ul>'
        '</section>'
    )


def _build_tree(flat: list[dict]) -> dict:
    """Group artifacts by their .claude/ sub-directory path. Returns a nested dict tree."""
    tree: dict = {"_files": [], "_dirs": {}}
    for it in flat:
        rel = it.get("html") or it.get("md") or ""
        if not rel:
            continue
        parts = rel.split("/")
        cursor = tree
        for part in parts[:-1]:
            cursor = cursor["_dirs"].setdefault(part, {"_files": [], "_dirs": {}})
        cursor["_files"].append(it)
    return tree


def _render_tree_node(node: dict, name: str | None = None, level: int = 0) -> str:
    """Recursively render a tree node. Each node returns a single <ul> of <li>s
    where each <li> is either a sub-folder (containing nested <details>) or a file."""
    list_items: list[str] = []

    # Sub-directories first (alphabetical).
    for dir_name in sorted(node.get("_dirs", {}).keys()):
        sub = node["_dirs"][dir_name]
        list_items.append(_render_tree_folder(sub, dir_name, level + 1))

    # Files within this folder (newest first).
    files_sorted = sorted(node.get("_files", []), key=lambda it: it.get("mtime_epoch", 0), reverse=True)
    for it in files_sorted:
        href = html.escape(it.get("html") or "#")
        nm = html.escape(it.get("name", ""))
        ext = ".html" if it.get("html") else ".md"
        when = html.escape(it.get("mtime", "") or "")
        size = _format_size(it.get("size", 0))
        if not it.get("html"):
            link_html = f'<span style="color:var(--fg-muted)" title="md-only — HTML not rendered yet">{nm}{ext}</span>'
        else:
            link_html = f'<a href="{href}"><span class="file-icon">📄</span>{nm}{ext}</a>'
        list_items.append(
            f'<li>{link_html}<span class="when">{when}</span><span class="size">{size}</span></li>'
        )

    if name is None:
        # Root call — return the <ul> directly without a folder wrapper.
        return f'<ul>{"".join(list_items)}</ul>' if list_items else ""

    return _wrap_folder(node, name, level, list_items)


def _render_tree_folder(node: dict, name: str, level: int) -> str:
    sub_items: list[str] = []
    for dir_name in sorted(node.get("_dirs", {}).keys()):
        sub_items.append(_render_tree_folder(node["_dirs"][dir_name], dir_name, level + 1))
    files_sorted = sorted(node.get("_files", []), key=lambda it: it.get("mtime_epoch", 0), reverse=True)
    for it in files_sorted:
        href = html.escape(it.get("html") or "#")
        nm = html.escape(it.get("name", ""))
        ext = ".html" if it.get("html") else ".md"
        when = html.escape(it.get("mtime", "") or "")
        size = _format_size(it.get("size", 0))
        if not it.get("html"):
            link_html = f'<span style="color:var(--fg-muted)" title="md-only — HTML not rendered yet">{nm}{ext}</span>'
        else:
            link_html = f'<a href="{href}"><span class="file-icon">📄</span>{nm}{ext}</a>'
        sub_items.append(
            f'<li>{link_html}<span class="when">{when}</span><span class="size">{size}</span></li>'
        )
    return _wrap_folder(node, name, level, sub_items)


def _wrap_folder(node: dict, name: str, level: int, items: list[str]) -> str:
    file_count = len(node.get("_files", []))
    dir_count = len(node.get("_dirs", {}))
    bits = []
    if dir_count:
        bits.append(f"{dir_count} dir(s)")
    if file_count:
        bits.append(f"{file_count} file(s)")
    count_text = f'<span class="folder-count">{" · ".join(bits)}</span>' if bits else ""
    open_attr = " open" if level <= 1 else ""
    inner_ul = f'<ul>{"".join(items)}</ul>' if items else ""
    return (
        f'<li><details{open_attr}>'
        f'<summary><span class="folder">📁 {html.escape(name)}/</span>{count_text}</summary>'
        f'{inner_ul}'
        f'</details></li>'
    )


def _tree_panel(flat: list[dict]) -> str:
    if not flat:
        return (
            '<section class="section">'
            '<h2>Folder tree</h2>'
            '<p class="empty">No artifacts yet.</p>'
            '</section>'
        )
    tree = _build_tree(flat)
    # Root: synthetic .claude/ folder containing the whole tree.
    body = _wrap_folder(tree, ".claude", level=0, items=_render_tree_items(tree))
    return (
        '<section class="section">'
        '<h2>Folder tree</h2>'
        '<p class="desc">All HTML artifacts arranged by their on-disk hierarchy under <code>.claude/</code>. Click folders to expand. Files within each folder are sorted newest first.</p>'
        f'<div class="tree"><ul>{body}</ul></div>'
        '</section>'
    )


def _render_tree_items(node: dict) -> list[str]:
    items: list[str] = []
    for dir_name in sorted(node.get("_dirs", {}).keys()):
        items.append(_render_tree_folder(node["_dirs"][dir_name], dir_name, level=1))
    files_sorted = sorted(node.get("_files", []), key=lambda it: it.get("mtime_epoch", 0), reverse=True)
    for it in files_sorted:
        href = html.escape(it.get("html") or "#")
        nm = html.escape(it.get("name", ""))
        ext = ".html" if it.get("html") else ".md"
        when = html.escape(it.get("mtime", "") or "")
        size = _format_size(it.get("size", 0))
        if not it.get("html"):
            link_html = f'<span style="color:var(--fg-muted)" title="md-only — HTML not rendered yet">{nm}{ext}</span>'
        else:
            link_html = f'<a href="{href}"><span class="file-icon">📄</span>{nm}{ext}</a>'
        items.append(
            f'<li>{link_html}<span class="when">{when}</span><span class="size">{size}</span></li>'
        )
    return items


def _arth_panel(arth: dict | None) -> str:
    if not arth:
        return ""
    path = html.escape(arth.get("path", ""))
    dashboard = html.escape(arth.get("dashboard", ""))
    return f"""
    <div class="arth-panel">
      <h3>Arth Intelligence detected</h3>
      <p>An Arth orchestrator install was detected at <code>{path}</code>. This index doubles as the Arth-ready knowledge surface for this project — open the dashboard to correlate these artifacts with the live tool-performance feed.</p>
      <p><a href="{dashboard}" target="_blank" rel="noopener">Open Arth dashboard →</a></p>
    </div>
    """


def _overview_panel(name: str, desc: str, total_artifacts: int, sections: dict, arth: dict | None) -> str:
    counts_html = "".join(
        f'<div class="card kb-card" style="cursor:default"><div class="name">{html.escape(SECTION_TITLES.get(k, (k.title(), ""))[0])}</div>'
        f'<div class="summary">{len(items)} artifact(s)</div></div>'
        for k, items in sections.items() if items
    )
    return f"""
    <section class="section">
      <h2>Project at a glance</h2>
      <p class="desc">{html.escape(desc) if desc else 'No description in project-profile.md or CLAUDE.md.'}</p>
      <div class="grid">{counts_html or '<p class="empty">No artifacts yet.</p>'}</div>
    </section>
    {_arth_panel(arth)}
    <section class="section">
      <h2>Getting around</h2>
      <p class="desc">Use the tabs above to browse by type, or search across everything.</p>
      <ul style="font-size: 14px; color: var(--fg-muted); line-height: 1.8;">
        <li><strong>Knowledge base</strong> — start here to learn the project's rules and conventions.</li>
        <li><strong>Plans &amp; specs</strong> — what's being built and why.</li>
        <li><strong>QA</strong> — what was tested, what failed, what shipped.</li>
        <li><strong>Goals</strong> — outcomes the project is driving toward.</li>
      </ul>
    </section>
    """


def render_index(project: Path) -> Path:
    name, desc = _project_summary(project)
    sections = _discover_artifacts(project)
    kb_index = {item["name"]: item["html"] for item in sections.get("knowledge", [])}
    kg_links = _build_kg_links(project, sections)
    arth = _detect_arth(project)
    total = sum(len(v) for v in sections.values())
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    tab_buttons = "".join(
        f'<button data-tab="{k}" aria-selected="{"true" if i == 0 else "false"}">{html.escape(TAB_LABELS[k])}</button>'
        for i, k in enumerate(TAB_ORDER)
    )

    flat = _flatten_artifacts(sections)
    overview_html = _overview_panel(name, desc, total, sections, arth)
    panel_overview = f'<div class="tab-panel" data-tab="overview" data-active="true">{overview_html}</div>'
    panels = [panel_overview]
    panels.append(f'<div class="tab-panel" data-tab="recent" data-active="false">{_recent_panel(flat)}</div>')
    panels.append(f'<div class="tab-panel" data-tab="tree" data-active="false">{_tree_panel(flat)}</div>')
    panel_map = {
        "knowledge": ["knowledge", "profile"],
        "plans": ["plans", "specs"],
        "specs": ["specs"],
        "goals": ["goals"],
        "qa": ["qa"],
        "reports": ["reports"],
        "wikis": ["wikis"],
        "other": ["other"],
    }
    for tab in TAB_ORDER[1:]:
        if tab in ("recent", "tree", "specs"):
            continue  # already handled / rolled into plans tab
        kinds = panel_map.get(tab, [])
        body = "\n".join(_section(k, sections.get(k, []), kg_links, kb_index) for k in kinds)
        panels.append(f'<div class="tab-panel" data-tab="{tab}" data-active="false">{body}</div>')

    arth_badge = ""
    if arth:
        arth_badge = f'<a class="arth-badge" href="{html.escape(arth.get("dashboard",""))}" target="_blank" rel="noopener">Open Arth ↗</a>'

    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<meta name="generator" content="claude-agents render-html-index v{VERSION}" />
<title>{html.escape(name)} — knowledge index</title>
<style>{CSS}</style>
</head>
<body>
<div class="shell">
  <header class="hero">
    <div>
      <div style="font-size:12px;text-transform:uppercase;letter-spacing:0.08em;color:var(--fg-muted)">Project knowledge index</div>
      <h1>{html.escape(name)}</h1>
      <p class="desc">{html.escape(desc) if desc else 'Browseable wiki of plans, goals, QA reports, knowledge entries, and decisions for this project.'}</p>
      <div class="meta">
        <span>{total} artifact(s)</span>
        <span>Updated {html.escape(generated)}</span>
      </div>
    </div>
    {arth_badge}
  </header>
  <div class="search"><input type="search" placeholder="Search this project's knowledge…" autofocus /></div>
  <nav class="tabs">{tab_buttons}</nav>
  {''.join(panels)}
  <footer class="footer">
    Index by <a href="https://github.com/ArthTech-AI/arth-sarathi">arth-sarathi</a> · render-html-index v{VERSION} · re-runs on every <code>.md</code> save
  </footer>
</div>
<script>{JS}</script>
</body>
</html>
"""
    out = project / ".claude" / "html-index.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")
    return out


def main(argv: list[str]) -> int:
    project = _resolve_project_dir(argv[1] if len(argv) > 1 else None)
    try:
        out = render_index(project)
    except Exception as exc:
        print(f"render-html-index: failed: {exc}", file=sys.stderr)
        return 1
    print(str(out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
