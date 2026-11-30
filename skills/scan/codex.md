# Scan shared project knowledge

Read `references/arth-source.md` for all section modes, evidence sources, table formats
and update rules. Run in the actual project. Use repository manifests, scripts,
configuration and observed processes; prefer explicit ports/commands over framework
defaults or stale prose. Preserve authored sections and mark unavailable facts unknown.
Do not start services or install dependencies merely to discover them.

CLAUDE.md remains the shared project context consumed by both hosts. Update only the
requested missing/placeholder sections; preserve all other content and AGENTS.md.
If CLAUDE.md does not exist, the actual shared template is installed alongside this
entry at `templates/CLAUDE.md.template`. Read that template, replace placeholders only
with inspected project facts, and retain unresolved placeholders rather than guessing.
Do not require a global Claude installation or copy configuration from another project.

For an existing authored section, show actual discrepancies and reconcile within the
user's requested scope; never replace their corrections wholesale. Independently reread
the diff and verify each reported command/port/path against the source used. Report
changed sections, evidence and unknowns. Updating a document does not prove service health.
