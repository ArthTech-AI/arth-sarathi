# AWS AI-PLC (AI-Driven Product Life Cycle)

> Reference note on an AWS sample project that uses Claude Code (or Kiro) to guide
> non-technical people through product discovery, strategy, and prototyping — entirely
> through natural-language conversation.

**Source:** https://github.com/aws-samples/sample-ai-plc

---

## What it is

AI-PLC is an AWS sample that turns an AI coding assistant into a **product
manager's workflow**. Instead of guiding an engineer through writing code, it guides
a PM or business leader through **product discovery, strategy, and prototyping** —
no coding required. The user converses in natural language; the assistant follows a
set of markdown workflow rules and produces structured product artifacts.

It runs on either:
- **Claude Code** — via a `CLAUDE.md` that points at the workflow rules
- **Kiro** — via `.kiro/steering`

The workflow rules themselves are plain markdown, so the whole thing is editable by
the user — same "rules-as-markdown" pattern our toolkit uses for skills.

## Three entry points

The workflow meets the user wherever their thinking is:

1. **Start from Customer Pain Points**
   Provide customer feedback, reviews, or URLs. The assistant writes a **PR/FAQ**
   (Amazon's Working Backwards format), analyzes candidate solutions, and generates
   prototype specs.

2. **Start from Use Cases**
   Document and score multiple use cases, prioritize the top 3, and generate
   `PROTOTYPE-*.md` specs from them.

3. **Build from Existing Prototype Specs**
   Skip discovery entirely and build prototypes directly from existing
   `PROTOTYPE-*.md` specs.

## Key features

- **PM-focused, no coding required** — the entire flow is natural-language conversation.
- **Markdown question files with `[Answer]:` tags** — the assistant asks structured
  questions; the user fills in answers inline.
- **Comprehensive Discovery Document** generated as output, covering:
  - Pain point analysis
  - PR/FAQ (Working Backwards)
  - Solution analysis
  - Use case prioritization
  - Prototype specs
  - Product strategy
  - Go-to-market plan
- **Audit trail** captured in `audit.md`.
- **Portable prototype specs** — `PROTOTYPE-*.md` files are shareable across teams,
  so discovery done in one place can be built anywhere.
- **Customizable** — the workflow rules are markdown files the user can edit.

## Repo structure

```
sample-ai-plc/
├── aiplc-rules/
│   ├── aws-aiplc-rules/
│   │   └── core-workflow.md       # Main workflow instructions
│   └── aws-aiplc-rule-details/    # Supporting rules
│       ├── common/
│       ├── discovery/
│       └── inception/
└── README.md
```

The split mirrors a skill's structure: a single entry-point file (`core-workflow.md`)
plus a directory of supporting detail rules organized by phase
(`common` / `discovery` / `inception`).

## Why this matters for our toolkit

AI-PLC is essentially **what claude-agents does, but for product management instead
of engineering.** The pattern is the same:

- Markdown-based rules/skills that guide Claude through a structured, multi-step workflow.
- A single orchestrating entry file plus supporting detail files by phase.
- Structured artifacts as output (Discovery Document, PR/FAQ, prototype specs) rather
  than ad-hoc chat.
- An audit trail of the work.
- User-editable rules so teams can adapt the workflow.

It's a useful external reference point for how we build **PM-facing skills** — our
`/planning`, `product-manager`, `gtm-expert`, and `user-researcher` surfaces cover
overlapping ground (PR/FAQ, use-case scoring, GTM plans). AI-PLC's three-entry-point
model (pain points / use cases / existing specs) and its portable `PROTOTYPE-*.md`
hand-off artifact are both ideas worth borrowing.
