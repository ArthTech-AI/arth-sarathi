# Wiki Knowledge Base — Obsidian Integration Guide

How to use Obsidian, Marp, and Dataview with your topic wikis.

## Setup

1. Open your project in Obsidian (File → Open Vault → select your project root)
2. Your wikis live in `.claude/wikis/{topic}/wiki/` — browse them directly
3. Install these community plugins (Settings → Community Plugins → Browse):
   - **Marp Slides** — render markdown as presentations
   - **Dataview** — query YAML frontmatter across pages
   - Both are optional — the wiki works without them

## Obsidian Graph View

The built-in graph view shows the shape of your wiki — what's connected, which pages are hubs, which are orphans.

Open it: `Ctrl+G` (or `Cmd+G` on Mac)

This is the best way to spot:
- **Hub pages** — entities/concepts with many inbound links (knowledge centers)
- **Orphan pages** — pages with no links to/from other pages (candidates for `/wiki-knowledge-base lint`)
- **Clusters** — groups of tightly connected pages (natural topic boundaries)

## Marp — Slide Decks from Wiki Content

Marp converts markdown into presentation slides. When you query your wiki and want the answer as a presentation:

```
/wiki-knowledge-base query stripe-payments -- "summarize our payment architecture for the board"
```

The LLM can output Marp-format markdown:

```markdown
---
marp: true
theme: default
paginate: true
---

# Payment Architecture Overview

---

## Current Stack

- Stripe Checkout for one-time payments
- Stripe Billing for subscriptions
- Webhook-driven event processing

---

## Cost Per Transaction

| Tier | Volume | Cost |
|------|--------|------|
| Starter | <1K/mo | 2.9% + 30c |
| Growth | 1K-10K/mo | 2.7% + 30c |

---

## Key Risks

1. Webhook delivery failures (see wiki/concepts/webhook-reliability.md)
2. PCI compliance gaps (see wiki/concepts/pci-scope.md)
```

### Marp in Obsidian

Install the "Marp Slides" community plugin. Open any `.md` file with `marp: true` in the frontmatter → preview as slides.

### Marp CLI (without Obsidian)

```bash
npm install -g @marp-team/marp-cli
marp wiki/pages/synthesis/board-summary.md --pdf
marp wiki/pages/synthesis/board-summary.md --pptx
marp wiki/pages/synthesis/board-summary.md --html
```

### When to Use Marp

- Board/stakeholder summaries from wiki research
- Vendor comparison presentations
- Architecture decision reviews
- Sprint retrospective summaries pulled from wiki synthesis pages

## Dataview — Query Your Wiki Like a Database

Dataview runs structured queries over YAML frontmatter across all wiki pages. Since our pages have frontmatter like:

```yaml
---
type: entity
created: 2026-04-01
updated: 2026-04-05
sources: ["stripe-docs.md", "pricing-page.md"]
---
```

You can create live dashboards that update automatically as the LLM adds/modifies pages.

### Example Queries

Add these to `wiki/dashboard.md` or `wiki/index.md`:

#### Recently Updated Pages

````markdown
```dataview
TABLE type, updated, length(sources) as "Sources"
FROM "wiki/pages"
SORT updated DESC
LIMIT 10
```
````

#### All Entity Pages

````markdown
```dataview
LIST
FROM "wiki/pages/entities"
SORT file.name ASC
```
````

#### Pages With Most Sources (knowledge hubs)

````markdown
```dataview
TABLE length(sources) as "Source Count", type
FROM "wiki/pages"
SORT length(sources) DESC
LIMIT 5
```
````

#### Stale Pages (not updated in 30+ days)

````markdown
```dataview
TABLE type, updated, (date(today) - updated).days as "Days Stale"
FROM "wiki/pages"
WHERE (date(today) - updated).days > 30
SORT updated ASC
```
````

#### Sources Used Most Across Pages

````markdown
```dataview
TABLE length(rows) as "Referenced By"
FROM "wiki/pages"
FLATTEN sources as source
GROUP BY source
SORT length(rows) DESC
LIMIT 10
```
````

#### Pages by Type

````markdown
```dataview
TABLE length(rows) as "Count"
FROM "wiki/pages"
GROUP BY type
SORT length(rows) DESC
```
````

### Creating a Wiki Dashboard

Create a `wiki/dashboard.md` that combines multiple Dataview queries:

```markdown
# Wiki Dashboard: {topic}

## Health at a Glance

| Metric | Query |
|--------|-------|
| Total pages | `= length(filter(pages, (p) => contains(p.file.path, "wiki/pages")))` |
| Stale (>30d) | see table below |
| Orphans | use graph view |

## Recently Updated
[Dataview query here]

## Stale Pages
[Dataview query here]

## Knowledge Hubs
[Dataview query here]

## By Type
[Dataview query here]
```

## Obsidian Web Clipper

Browser extension that converts web articles to clean markdown. The fastest way to get sources into your wiki.

### Setup

1. Install [Obsidian Web Clipper](https://obsidian.md/clipper) for your browser
2. Set the default vault to your project
3. Set the default folder to `.claude/wikis/{topic}/raw/`

### Usage

1. Find an article you want to research
2. Click the Web Clipper icon → Save
3. Article is saved as markdown in `raw/`
4. Run `/wiki-knowledge-base ingest {topic}` to process it

### Downloading Images

In Obsidian Settings → Files and Links:
- Set "Attachment folder path" to `.claude/wikis/{topic}/raw/assets/`
- In Settings → Hotkeys, bind "Download attachments for current file" to `Ctrl+Shift+D`
- After clipping an article, hit the hotkey to download all images locally

This lets the LLM view and reference images directly instead of relying on URLs that may break.

## How They All Work Together

```
                    ┌─────────────────┐
                    │   Web Clipper    │ ← clip articles from browser
                    └────────┬────────┘
                             ▼
                    ┌─────────────────┐
                    │   raw/ sources  │ ← immutable, LLM reads only
                    └────────┬────────┘
                             ▼
                    ┌─────────────────┐
                    │  /ingest        │ ← LLM processes sources
                    └────────┬────────┘
                             ▼
              ┌──────────────┼──────────────┐
              ▼              ▼              ▼
    ┌──────────────┐ ┌────────────┐ ┌────────────┐
    │  Wiki pages  │ │  index.md  │ │   log.md   │
    │  (YAML FM)   │ │  (catalog) │ │ (timeline) │
    └──────┬───────┘ └────────────┘ └────────────┘
           │
    ┌──────┼──────────────────┐
    ▼      ▼                  ▼
┌────────┐ ┌──────────┐ ┌──────────┐
│Dataview│ │Graph View│ │   Marp   │
│queries │ │ (links)  │ │ (slides) │
└────────┘ └──────────┘ └──────────┘
```

1. **Web Clipper** gets sources into `raw/`
2. **LLM** processes them into wiki pages with YAML frontmatter + cross-references
3. **Graph view** shows the link structure visually
4. **Dataview** queries frontmatter for dashboards, stale alerts, hub detection
5. **Marp** presents wiki content as slide decks

All three are read-only views of the wiki the LLM maintains. They don't modify anything — they just make the wiki more useful to browse and present.
