# Client discovery and AI readiness assessment

Follow the complete shared workflow in [references/arth-source.md](references/arth-source.md)
for the intake schema, analysis requirements, scoring rubrics, research topics, and five
deliverables. This adapter defines how to run it in Codex.

## Intake

Parse `/client-discovery <client-name> <-- brief>` from the user's request. A brief is
optional. Use it and any other supplied information to fill the source workflow's 13
intake answers. Keep supplied statements verbatim in `discovery/intake.md`; do not
rewrite them as established facts when they are opinions or estimates. A user-declined
answer is `Not disclosed`; an unanswered fact is unknown, never inferred.

Ask for only the missing answers, in the source workflow's three groups and one group
per turn. Include all currently missing questions from that group together. Do not ask
the user to repeat answers already supplied in a brief or earlier message, and do not
ask for confirmation of facts already provided. Continue with the next missing group
after the user replies. Treat an explicit decline as `Not disclosed` and continue. Do
not begin scoring or write artifacts until each of the 13 questions has either an
answer or an explicit decline. Use the bundled helper's `missing_intake` function if
needed to check completeness.

## Evidence and analysis

Read applicable `AGENTS.md`, the shared `CLAUDE.md` when present, and project material
that directly supports the requested analysis. Keep client confidential information
inside this project. Do not read credentials or `.env` values. Separate supplied
client statements, independently verified information, professional judgment, and
unknowns. Never invent company facts, contacts, technology, metrics, stakeholders,
competitors, case studies, or sources.

Use the complete source procedure and its exact data-readiness dimensions, team
capability matrix, AI maturity rubric, composite calculation, readiness bands, and
required report structure. Justify every score with intake evidence. When information
does not support a numeric score, write `Not assessed — insufficient information` for
that dimension. Calculate a composite only when every required component has a score;
otherwise state that it cannot yet be calculated. Do not turn missing data into a low
score. Mark missing layers in the Mermaid diagram as unknown rather than fabricating
an architecture. For missing stakeholders, retain every stakeholder-map section with
a clear follow-up placeholder.

For the competitive landscape, use the active web/search capability only if available.
Run the searches specified by the source workflow, using competitors actually named
by the client or established by cited research. Cite source names, URLs, and access
dates in the brief; distinguish industry estimates from client-specific facts. If web
research is unavailable, say so and leave the research-dependent claims unverified.
Never imply that a search happened when it did not.

Do all synthesis in the current Codex session. Do not claim to spawn, consult, or
receive findings from a specialist or sub-agent. Ask for no new intake fields beyond
the source's 13 questions; optional gaps can be marked for follow-up.

## Write the client artifacts

Use the active project Git root as the project root. The canonical client store is
`clients/<client-name>/`, shared by Claude and Codex workflows. Never create a parallel
`consulting-toolkit/clients/` copy. Preserve the source workflow's five Markdown
outputs and add one versioned JSON companion profile for downstream tools:

- `clients/<client-name>/profile.md`
- `clients/<client-name>/profile.json`
- `clients/<client-name>/discovery/intake.md`
- `clients/<client-name>/discovery/current-state.md`
- `clients/<client-name>/discovery/maturity-assessment.md`
- `clients/<client-name>/discovery/stakeholder-map.md`

Generate all five Markdown documents from the complete intake and analysis. The intake
record must include all 13 source questions with verbatim answers, additional context,
and intake date. Preserve the remaining schemas and sections from the shared source.
Generate `profile.json` with schema version 1 and the fields `company_name`, `industry`,
`company_size`, `revenue_range`, `business_model`, `technology_stack`, `competitors`,
`geography`, `current_ai_maturity`, and `readiness_level`. Populate only values evidenced
by intake or assessment; use JSON `null` for unknown scalars. For list fields, use an
empty list only when the source establishes that no values were supplied. Downstream
market research requires non-empty company name and industry; if either is unknown or
undisclosed, that workflow must stop and request the missing input. Do not create other
files or modify existing project documents.

Before writing, inspect the destination. If the client directory or any target artifact
already exists, stop before writing and tell the user which path exists. Ask whether to
authorize replacing that client's artifacts or to use a new versioned client name. Do
not overwrite or silently choose a version. If the user authorizes a versioned name,
use that exact name and check its destination too.

For a new destination, call the installed `scripts/safe_outputs.py` helper with the
project root, client name, and exactly the six relative document names above. Pass a
JSON object on standard input whose keys are those six relative names and whose values
are the complete artifact contents. The helper validates the client name and fixed
output set, rejects symlinked path components, and creates only these six files under
the project root. If the user explicitly authorizes replacing the existing artifacts,
pass `--allow-overwrite`; this replaces only the six generated files and preserves
other client files. Never pass that flag before the user's authorization. Do not
bypass the helper with shell redirection or direct writes. If it refuses, report the
reason and leave the files untouched. Report the final six paths and any unavailable
research or unassessed dimensions after a successful write.
