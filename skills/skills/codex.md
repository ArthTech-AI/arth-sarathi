# Installed Arth skills in Codex

Run the bundled catalog reader against the project root, with the requested
category or keyword if provided:

```sh
python3 <this-skill>/scripts/catalog.py <project-root> --filter "<category-or-keyword>"
```

Present the helper's complete Markdown output verbatim. Do not omit matches, including
cross-category matches caused by a query found in a description; do not paraphrase
names, descriptions, adapter statuses, or entrypoint integrity. The installation
manifest, not a global toolkit checkout, determines availability. Do not present
preview compatibility as validated behavior. If nothing matches, show the available
categories; if Arth is not installed, say so without installing or modifying anything.
This workflow is read-only.
