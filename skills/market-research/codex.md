# Research a client's market

Use live web research to produce industry, competitor, and/or trend intelligence for
one client. Separate client-provided facts, sourced market evidence, inference, and
unknowns. Never claim searches ran, cite a result, or report a finding unless you
actually used an available browsing/search tool and opened the cited source page.
This is one Codex session; do not imply agent delegation, subscription databases,
interviews, or other external systems were used unless they actually were.

## Validate inputs and prerequisites

Accept `<client-name>` and optional `--focus industry|competitors|trends`. With no
focus, run all three modes in order. Reject extra arguments, an unknown focus, or a
client name that is not a lowercase slug of letters/digits with internal hyphens.
Work from the current project root; reject symlinks and paths outside it. Read only
the selected client's files.

Require `clients/<client>/profile.json`. It must parse as a JSON object and contain
non-empty `industry` and `company_name`. Read `competitors`, `geography`, and
`current_ai_maturity` when present. If the profile is absent, invalid, or lacks
either required value, stop and recommend completing client discovery; do not
silently infer a profile or run another skill.

Before research, confirm that this Codex session has an actual live browsing/search
tool that can retrieve web sources and expose their direct URLs. If not, stop before
making market claims. Explain that live research is unavailable in this session;
offer to continue only if the user provides source material or a browsing tool is
made available. Model memory, guessed URLs, stale prior context, and search-result
snippets are not substitutes for opened sources.

Use the actual current date from the runtime as the research/access date and include
it in every report. Do not hard-code a year from this instruction. Search and open
direct pages, favor original company announcements, filings, official data and
regulator publications for primary facts, then reputable reporting or research for
context. Search pages and snippets may help discover a source but are never evidence
or a report citation. Record each page's exact title, publisher, direct HTTPS URL,
publication/update date (or `unknown`), and access date. Do not state an undated
source is recent.

## Research focus

Run up to eight targeted queries for each requested mode, tailored to the client's
industry, known competitors, geography and current maturity. Use current-date terms
where they improve freshness; never claim a fixed year is the current year.

- **Industry:** adoption rates and trends, enterprise use cases, named case studies
  and measured results, ROI benchmarks, implementation challenges, regional impact,
  AI maturity frameworks and budget/spending trends. Find original case studies and
  sources behind quantitative claims; distinguish sample/population from a broad
  industry rate.
- **Competitors:** AI strategy, announced product capabilities, public investment,
  acquisitions or partnerships, dated hiring signals, public statements, and
  client-versus-competitor capabilities. Use known competitors from the profile; if
  none are provided, label any sourced shortlist as candidate competitors for user
  validation. Do not infer private investment, capability, headcount or strategy.
- **Trends:** emerging technology, enterprise agent/workflow developments,
  regulation and governance, vendor landscape, and open-source models. Use official
  regulatory sources for legal/regulatory status. Organize into source-defined
  near-term (0–12 months), mid-term (1–2 years), and long-term (3–5 years) horizons;
  label the horizon as analysis, not source fact.

For statements about current competitor capability, require a source published or
updated within the past 12 months. Older evidence may appear only as explicitly
dated historical context. If publication date is unknown, label the claim undated
and do not use it to assert a current capability. If the evidence does not support
the requested fact, mark it unknown instead of stretching a source.

## Evidence and claim ledger gate

Maintain a ledger before drafting. Classify each report assertion as exactly one of:

- **client fact** — from `clients/<client>/profile.json` or another identified local
  client file, with exact path and JSON key/heading;
- **market evidence** — a statement directly supported by one or more actually
  opened web sources;
- **inference** — a recommendation, interpretation, Porter rating, or forecast
  derived from named evidence, clearly phrased as analysis;
- **unknown** — a missing or unsupported item visibly marked `[DATA NEEDED: ...]`.

Do not blend these classes in one sentence. Client facts cite the local file; market
evidence cites source IDs and direct URLs; inferences cite the evidence they rely on
and explain the reasoning; unknowns have no evidence citation and remain visibly
qualified. Give each substantive insight a confidence rating: HIGH only for multiple
credible, directly relevant sources with consistent evidence; MEDIUM for one or two
credible sources or qualitative evidence; LOW for a single, indirect or anecdotal
source requiring validation. Do not inflate confidence because sources repeat the
same underlying press release.

For every opened source, record `id` (`S1`...), exact `title`, `publisher`, direct
`url`, `published_date` (ISO date or `unknown`), and `accessed_date` (the actual
research date). For every material claim record `id` (`C1`...), exact assertion,
`kind` (`client_fact`, `market_evidence`, `inference`, or `unknown`), `source_ids`,
`client_ref` when applicable, confidence (`high`, `medium`, `low`), and temporal
status (`current`, `historical`, `undated`, or `not_applicable`). Use the local
validator on a temporary ledger before drafting/finalizing:

```sh
python3 skills/market-research/scripts/evidence-ledger.py /path/to/temporary-ledger.json --client <client>
```

The validator must pass before any report is presented as complete. Fix missing
citations, bad references, wrong dates, unsupported unknowns, or stale “current”
claims; do not waive errors. Keep sources in the ledger even if a cited claim is
later removed. The temporary ledger is working data only; do not put it in a client
output or retain unrelated browsing data.

In each report cite market claims inline as `[S1]`, matching the numbered Sources
section. Provide descriptive Markdown source links with publisher/title, publication
date (or “date unavailable”), and access date. Ensure every quantitative claim,
case study, competitor feature, regulatory statement, and rating is traceable to a
specific source or marked as inference/unknown. A source list alone does not repair
an uncited claim. Report contradictory sources and their dates explicitly. Do not
restate model estimates, generated snippets, or unsourced facts as research.

## Synthesize Porter and recommendations

For industry analysis, include the source's AI-specific Porter's Five Forces ASCII
canvas. Cover threat of AI-powered entrants, AI vendor bargaining power,
AI-enabled customer bargaining power, AI-driven rivalry, and AI substitutes. Give
each force 3–5 specific sourced observations, a HIGH/MEDIUM/LOW rating with cited
reasoning, and a client-specific strategic implication. Label each rating as
inference, not market data. If there are too few sources to rate a force, mark it
unknown instead of guessing.

For every key finding include the insight, source evidence, client relevance,
recommended action, and confidence. Compare sources for convergent signals,
contradictions, possible white spaces and urgent threats. A “white space” means no
relevant evidence found in the searches performed, not proof that no competitor acts
there. State relevant search limits and unsearched markets. Keep recommendations
specific to sourced client needs; mark speculative actions as options to validate.

## Preserve the three output formats

Run only the requested focus mode, or all three in this order if none is specified.
Keep the source layouts and these paths:

1. **industry** → `clients/<client>/discovery/market-research.md`: title, research
   date, industry, analyst label `Codex research adapter`; 3–5 sentence executive
   summary; AI Adoption Landscape with sourced adoption rate and trend; Leading Use
   Cases table; Case Studies; ROI Benchmarks table; Porter's Five Forces canvas;
   Strategic Implications for <Company Name>; numbered Sources.
2. **competitors** → `clients/<client>/discovery/competitive-landscape.md`: title,
   date; Competitor AI Capability Matrix; sourced profiles (strategy, capabilities,
   dated moves, strengths and weaknesses); client-versus-competitor gap table;
   sourced opportunities and threats; numbered sources.
3. **trends** → `clients/<client>/discovery/industry-trends.md`: title, date,
   industry; Trend Timeline with three horizon tables (trend, evidence-based impact, readiness,
   recommended action); regulatory landscape; technology watch list; strategic
   Strategic Recommendations; numbered sources.

Include only data supported by evidence. Retain table columns from the source format;
use `[DATA NEEDED: ...]` for unavailable values rather than fabricated adoption
rates, ROI, investments, threat ratings, or capabilities. Add methodology/provenance
notes with mode, search/access date, regions and material limitations. Use no false
analyst identity.

## Review and explicitly save

Before showing a result as complete, run the ledger validator and check each market
claim against its opened source, publication date, inline citation and source-list
entry. Reconcile repeated figures and conflicting sources. Check the exact client
profile fields, focus coverage, confidence ratings, search limits, and target path.
No validated ledger means no completed market-research report.

Show the complete report draft(s) in chat and list every exact target path. Ask for
direct approval to save that reviewed set; invoking this workflow alone is not save
authorization. If approval is absent, leave drafts in chat and make no client-file
changes. After approval, inspect each exact target. For a new report, use exclusive
create semantics (`open(..., "x")` or `O_CREAT|O_EXCL|O_NOFOLLOW`) so a newly
appeared file cannot be replaced; if that is unavailable, stop. For an existing
report, show its contents or a focused diff and require separate explicit approval
to replace that exact file. After approval, open without following symlinks, verify
the approved content hash on the same regular-file descriptor, then write through
that descriptor. If the file changed, or the environment cannot safely recheck it,
stop and request review. Write only the requested focus output paths, never stage,
commit, or contact anyone. Report precisely which files were created or replaced.
