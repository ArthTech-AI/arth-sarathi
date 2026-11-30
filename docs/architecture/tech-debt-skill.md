# /tech-debt — Holistic AI-Code-Rot Audit

> **Attribution**: Inspired by [`ksimback/tech-debt-skill`](https://github.com/ksimback/tech-debt-skill) by Kevin Simback ([@KSimback](https://twitter.com/KSimback)). Original idea, problem framing, and the AI-code-rot insight come from his work. This is a toolkit-native adaptation with phased output, severity caps, cross-skill conditional hooks, and OTEL trend tracking. Related prior art: [`fastruby/tech-debt-skill`](https://github.com/fastruby/tech-debt-skill).

## What

A new standalone skill that audits the codebase for accumulated technical debt: DRY
violations, dead code, design pattern decay, code smells, and deprecated patterns.
Produces a file-cited, severity-tiered report and writes a stable JSON + Markdown
baseline to `.claude/knowledge/shared/` for trend tracking. Integrates with calibrate
rescan, /pr, /implement, /onboard, and /autopilot via lightweight conditional hooks,
and emits `tech_debt.*` attributes on OTEL Stop spans.

## Why

Source: tweet by @KSimback (Apr 25 2026, 24.2K views, 380 likes, 620 bookmarks). The
argument: AI-generated code accumulates technical debt fast because it is incrementally
built — patterns drift, duplication appears, dead code piles up, abstractions decay.
The toolkit has code-reviewer (security/correctness), /qa (test correctness), /perf
(performance), and /review-pr (diff-scoped review), but no holistic cruft audit. This
skill fills that gap.

## How

### Data flow

```
/tech-debt [scope] [--audit-only]
  │
  ├─ Step 1: Load context (CLAUDE.md, project-profile.md, KB, prior baseline)
  ├─ Step 2: explore-light (Haiku) — cheap structural scan, find hotspots
  ├─ Step 3: 3 parallel sonnet/haiku agents
  │     ├─ agent-dry-dead (sonnet): DRY violations + dead code
  │     ├─ agent-smells-coupling (sonnet): code smells + pattern decay
  │     └─ agent-deprecated-patterns (haiku): outdated/deprecated patterns
  ├─ Step 4: Collect, deduplicate (against QA incidents), apply severity caps, delta
  ├─ Step 5: Build report (Markdown, severity-tiered, file-cited)
  ├─ Step 6: Write .claude/knowledge/shared/tech-debt-baseline.{md,json}
  └─ Step 7: Present + continuation prompt
```

### Files changed

| File | Change |
|------|--------|
| `skills/tech-debt/SKILL.md` | New skill (core implementation) |
| `skills/calibrate/SKILL.md` | Added Phase 3c: conditional tech-debt audit on rescan |
| `skills/pr/SKILL.md` | Added Step 0b: nudge for large PRs (>500 LOC or >15 files) |
| `skills/implement/SKILL.md` | Added Step 8.0b: nudge when >=10 files touched |
| `skills/onboard/SKILL.md` | Added Step 1b: staleness check (>14d old baseline) |
| `skills/autopilot/SKILL.md` | Added Step 3 in Phase 9: auto-run every 3 items if >300 LOC |
| `hooks/otel-telemetry.sh` | Added tech_debt.* attrs enrichment in handle_stop() |
| `portable.manifest` | Registered skill-dir, count 39→40 |
| `install.sh` | 5 touchpoints: quality items, label, desc, --help (x2) |
| `bundles/forge.json` | Added "skills/tech-debt" |
| `bundles/prism.json` | Added "skills/tech-debt" |

### Reference implementations used

- `skills/perf/SKILL.md` — YAML frontmatter structure, optional scope arg, parallel
  agent fan-out, audit mode, KB output pattern. The /tech-debt skill mirrors this shape.
- `hooks/otel-telemetry.sh handle_stop()` — skill.current.json → read state file →
  enrich attrs dict before emit_span. The tech_debt enrichment follows the exact same
  pattern established by commits f7e8271 (#284) and c5645b1 (#285): read state file,
  b64-encode payload, enrich attrs via python3 heredoc, emit once.
- `tests/suites/mechanical/23-schedule-routine-skill.sh` — test structure for
  new skills: frontmatter validation, manifest check, install.sh touchpoints.

## Existing overlap

| Existing skill | What it covers | Why /tech-debt is separate |
|----------------|----------------|---------------------------|
| code-reviewer | Security, correctness, OWASP | Diff-scoped. Does not audit accumulated cruft holistically. |
| /qa | Test failures, coverage | Correctness-focused. Does not find DRY violations or dead code. |
| /perf | Performance bottlenecks | Performance-focused. Not debt-focused. |
| /review-pr | PR diff review | Scoped to a single PR diff. Cannot see cross-codebase patterns. |
| Issue #241 | AI-agent codebase comprehensibility | Separate concern: #241 = "can agents understand this?", /tech-debt = "what cruft accumulated?" |

Extension was not chosen for any of the above because their scope and output format
are fundamentally different. A holistic codebase scan requires its own invocation
context, output paths, and severity model.

## Test plan

- SKILL.md file/frontmatter/frontmatter-safety validation
- manifest registration with count update
- 5 install.sh touchpoints (items, label, desc, help x2)
- forge.json and prism.json bundle entries
- output path documentation in SKILL.md
- no-auto-fix constraint documented
- severity caps documented
- calibrate Phase 3c with override flags (--skip-debt, --force-debt)
- OTEL hook has tech_debt.* attrs AND they are emitted BEFORE emit_span
- All 4 cross-skill hooks contain tech-debt references
- All 4 cross-skill hooks document the .claude/tech-debt-config.json mute flag

35 test assertions in `tests/suites/mechanical/28-tech-debt-skill.sh`, all passing.

## Out of scope

- Auto-fixing findings
- IDE integration
- Real-time monitoring
- Security auditing (code-reviewer owns that)
- Performance analysis (/perf owns that)
- AI-agent codebase comprehensibility (issue #241 covers that separately)
- Arth intelligence debt-trend signal (delta_vs_baseline.* attrs are emitted but
  arth M-series consumption is future work)
