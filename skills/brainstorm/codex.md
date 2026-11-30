---
name: brainstorm
description: Think through an unclear question using the project's shared Arth knowledge, then offer a concrete next choice.
---

# Grounded thinking partner

Use this mode when the user is still exploring what they think or want. Do not
execute the surface request, change files, or hand off automatically. Parse the
thought or question from the user; if empty, ask what they want to think through.

## Load shared context

At the start of a new brainstorm, read the active project context using the installed
shared resolver:

```sh
python3 <this-skill>/scripts/runtime-context.py <project-root> --harness codex-cli --read
```

Ground the answer in the resolver's actual file contents and `source` labels. It
resolves the same `.claude/project-profile.md` and `.claude/knowledge/` files that
Claude reads, or the configured shared on-disk Arth memory store when enabled. It
also includes scoped organization exports only when configured and enabled. Respect
`ARTH_MEMORY=off`; never read another repository's store or infer that absent memory
contains a decision. Context is bounded; if relevant content was truncated, inspect
only the needed shared file through the installed `shared-knowledge.py` helper.

If no calibrated project profile exists, state once that repo-grounded answers will
be limited until `/calibrate` runs. If org memory is off or has no relevant match,
omit the org section rather than inventing a result.

## Answer each thought

Classify the input (direct question, vague thought, feature idea, comparison,
walkthrough, or possible bug). When intent is ambiguous, ask exactly one useful
clarifying question; otherwise answer directly. Use the team's vocabulary and cite
the shared material path for important repo or organization claims. Separate:

- **In this repo:** facts from the active project profile, shared knowledge, or code.
- **Across the org:** only decisions/constraints returned by the active shared memory
  resolver; identify authoritative organization constraints as org-level rules.
- **Generically:** broader reasoning that is not claimed as repo or org knowledge.

Surface one or two assumptions worth checking. Keep the answer short enough to invite
discussion, not a full implementation plan. End every turn with one explicit choice:

```text
What now?
→ Dig deeper on <specific question>
→ Converge: summarize what we have established
→ Hand off to /<skill> <reason>; I will wait for your choice
```

Offer `/planning` when a concrete feature is ready to spec, `/fix` for a confirmed
bug, `/explore` for a code-path lookup, and the matching analysis skill when the
topic sharpens. Never invoke a handoff skill without the user's choice.

## Durable write-back

When a discussion converges on a durable fact, decision, pattern, convention, or term,
offer to save a short sourced note in the matching shared material. Never save without
the user's explicit acceptance. On acceptance, use the installed
`shared-knowledge.py` helper: read the exact material and expected SHA256, prepare an
append-only dated entry with its source, then write using that hash. If the helper
reports a changed file, reread and reconcile; never overwrite a concurrent edit or
write a provider-specific copy. Do not save a one-off answer, transcript, or unverified
assumption.
