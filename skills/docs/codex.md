# Arth toolkit documentation lifecycle — native Codex adapter

This workflow audits or writes Arth's own skill/agent/hook documentation. Preserve
`audit`, `write NAME`, or `check` and read the full contract in
[references/arth-source.md](references/arth-source.md). For ordinary application
documentation, handle that request in its actual project without treating the
application as the Arth catalog.

First run the bundled helper relative to this skill directory:

```sh
python3 scripts/toolkit-workspace.py docs --project PROJECT
```

Use `--toolkit-root CHECKOUT` or `ARTH_TOOLKIT_ROOT` for an explicitly selected Arth
checkout. Otherwise the helper examines the invocation project, the real `arthai`
CLI/package origin, and its own source location. It verifies package identity,
required files and the toolkit's own committed Git root. A surrounding application's
Git repository does not make an npm package a source checkout.

Use the returned `toolkit_root` for every catalog, template, generator and Git diff
in the shared procedure. Keep `invocation_project` distinct. Read that checkout's
`portable.manifest`, actual skill sources, required-sections list and page template;
do not substitute an installed snapshot or copy a stale toolkit catalog into the
application. If the checkout differs from the requested documentation target,
resolve that scope before writes. Existing authorization to edit that checkout
carries forward; mere skill invocation does not authorize unrelated repositories.

An unavailable/missing-prerequisites result is an incomplete prerequisite check,
not a successful audit. Report the exact missing paths and request a real toolkit
checkout only if none is available. The npm package does not currently distribute
all customer documentation and generator sources. Do not create placeholders.

Follow the complete source procedure against that verified checkout. Use Codex
native agents only when available and authorized; their configured models replace
Claude model aliases. In audit/check modes preserve files. For write mode, use the
actual template, cite current source behavior, verify links/required sections and
run the checkout's documentation checks. Report generated documents and remaining
gaps separately. A live source-checkout fixture qualifies audit, check and write for a
new skill page, including both documentation generators. If the workspace helper
reports missing prerequisites, stop before the audit/write and report the exact gaps;
the published npm package does not contain all maintainer documentation sources.
