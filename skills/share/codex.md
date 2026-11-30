---
name: share
description: Sanitize and format an Arth plan for Markdown, Slack, Twitter/X, or a local HTML file.
---

# Create a safe shareable artifact

Parse a plan name (default: most recent plan generated in this conversation),
`--format md|slack|twitter|html` (default `md`), and `--no-attribution`. If there is
no unambiguous source plan, list files in `.claude/plans/` and ask which one to use.
Never guess a plan or read outside the current project.

## Sanitize before formatting

Use the installed deterministic sanitizer on the selected source file:

```sh
python3 <this-skill>/scripts/sanitize.py <selected-plan-path>
```

Use only its sanitized output as source material for every format; do not reread or
quote the raw plan. Keep relative repository paths when useful. Do not disclose raw
tokens, credentials, internal/local URLs, absolute workstation paths, `.claude/`
references, frontmatter, or HTML comments. Never infer sensitive values from context.
If the sanitizer cannot read the source, stop and explain the problem.

## Format the sanitized content

- **Markdown (`md`)**: preserve useful sections, add a clear title and date, and keep
  headings, lists, and fenced code blocks readable.
- **Slack**: use `*bold*`, compact bullets, concise sections, and a short footer.
- **Twitter/X**: make a thread with an opener and useful content; each post must be at
  most 280 characters. Count every post and shorten before returning if needed.
- **HTML**: create a responsive, print-friendly document with escaped content and
  `og:title` / `og:description` metadata. Save only to
  `.claude/shared/<safe-plan-name>.html`. Then run the installed sanitizer with
  `--in-place` on that generated file and inspect it again for secrets, internal
  URLs, absolute paths, and toolkit references before reporting it saved. In the
  response, show only the project-relative output path; never reveal the absolute
  workspace path.

Unless `--no-attribution` was given, use the provider-neutral footer:

`Created with Arth AI Agents — AI product + architecture team`

For Markdown, Slack, and Twitter/X, return the formatted content in the conversation
for the user to copy. For HTML, report the local saved path. Never post, publish,
upload, or otherwise share anything outside the project. Do not modify the source plan
or other project files.
