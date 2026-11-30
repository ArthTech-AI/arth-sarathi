# Wiki Knowledge Base — Future Ideas & Roadmap

Ideas for continuous ingestion, automation, and extensions to the `/wiki-knowledge-base` skill.

## Automated Ingestion Patterns

### What You Can Do Today (no new code)

**Session hooks** — Add a hook that checks for new files in `raw/` at session start and prompts to ingest:
```bash
# hooks/wiki-ingest-check.sh
# On SessionStart, check for unprocessed sources
ls .claude/wikis/*/raw/*.md 2>/dev/null | while read f; do
  grep -q "$(basename "$f")" .claude/wikis/*/wiki/log.md 2>/dev/null || echo "Unprocessed: $f"
done
```

**Obsidian Web Clipper + folder sync** — Clip articles throughout the day into a synced folder. Next session, `/wiki-knowledge-base ingest` picks them up.

**Git commit hook** — After every commit, scan changed files for domain keywords. If a new API, service, or dependency appears, suggest ingesting its docs.

### Scheduled Agents (using `/schedule`)

```
/schedule create --cron "0 9 * * 1" --prompt "Run /wiki-knowledge-base lint competitor-landscape && /wiki-knowledge-base status"
```
Weekly Monday morning lint + status check.

## Source Ideas by Wiki Type

### Competitor landscape wiki
- RSS feeds from competitor blogs (convert to markdown)
- G2/Capterra review alerts
- Crunchbase funding alerts
- Product Hunt launches in your category
- Their changelog/release notes pages

### Technology research wiki
- GitHub release notes for key dependencies
- Hacker News threads (clip the good ones)
- Conference talk transcripts
- Official docs changelogs (Stripe, AWS, etc.)
- Stack Overflow trending questions in your domain

### Domain/compliance wiki
- Regulatory body announcements
- Industry association newsletters
- Audit finding reports
- Internal incident postmortems (from `/incident`)
- Customer support ticket patterns

### Project domain wiki
- Slack thread summaries (export notable threads to markdown)
- Meeting transcript highlights
- Customer call notes
- Sales objection patterns
- Support ticket categories

## Future Integration Ideas

These would require new skill work but are natural extensions:

| Idea | How it would work |
|---|---|
| **Auto-ingest from `/incident`** | After SRE resolves an incident, auto-file the postmortem into a relevant wiki |
| **Auto-ingest from `/qa-learn`** | Bug patterns discovered by QA challenger filed as domain wiki pages |
| **Web watch** | Scheduled agent checks specific URLs for changes, clips + ingests deltas |
| **Slack MCP integration** | Pull threads tagged with a keyword, convert to source docs |
| **PR learnings** | After `/review-pr`, file domain insights back into wiki (already wired — just needs the wiki to exist) |
| **Meeting notes** | Paste transcript, LLM extracts decisions/action items, files into project wiki |
| **Auto-ingest from git** | New dependencies in package.json/requirements.txt trigger doc ingestion |
| **Batch ingest mode** | Process many sources at once with less supervision for catch-up sessions |

## The Compound Effect

The wiki gets smarter while you sleep. Every source makes every future query better. Every query that gets filed back makes the next planning session more informed. After a month of daily clips, your `/planning` runs have domain context that would take a new team member weeks to accumulate.

## Attribution

The `/wiki-knowledge-base` skill implements the "LLM Wiki" pattern by Andrej Karpathy:
https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f
