# Incident response

Triage the reported incident, gather evidence, challenge the leading diagnosis,
route to the matching installed workflow, and record verified outcomes. Preserve the
source severity/type tables and decision matrix in `SKILL.md`; use
`python3 <skill-directory>/triage.py "<description>"` for its deterministic keyword
classification. Parse `--decisions off|shadow|enforce` separately from the description and,
when the packaged scripts exist, resolve mode once with
`bash <skill-directory>/scripts/decisions.sh mode --decisions "<flag-or-empty>"`. In `off`, use
the keyword result and make no Arth Decisions call or scratch file. In `shadow` or `enforce`,
write the description to a temporary file and call the packaged
`scripts/decisions-state.sh incident_classify` with the resolved mode, skill `incident`,
step `1`, and description path. If the description contains a pasted error or names
production/staging/local, include its error file or `--env` as the source workflow
specifies. Only an actual enforce result `<severity> <type> <confidence>` replaces
the keyword result; `table`, `shadow`, `fallback`, or `off` uses the keyword result.
Retain returned decision IDs. After correlation, when Arth Decisions is enabled, pass the
written evidence block to `incident_consistency`; skip the challenge only for its
actual enforce result `consistent <confidence>`, otherwise use the in-session
challenge. Once final routing is selected, back-fill `incident_classify` outcomes
only when actual decision IDs were returned. Missing scripts, assets, or failed calls
mean Arth Decisions is unavailable: report that and use keyword classification. Never claim a
Arth Decisions decision was made without its actual result.

For `/incident` without arguments, use only safe read-only checks: configured health
GETs, recent local commits, and CI status when a real CLI/integration is available.
For a described incident, classify severity (CRITICAL/HIGH/MEDIUM/LOW) and type
(CI, infrastructure, code bug, performance, local ops, data, auth, or ambiguous),
then gather available health, deploy/CI, error/log and past-incident evidence. Read
the project's `CLAUDE.md`, `.claude/project-profile.md`, `.claude/registry.json`,
shared `.claude/knowledge/` and `.claude/qa-knowledge/` only when they exist. Treat
missing services and evidence as unknown, not healthy. Do not run secret-bearing
environment dumps or expose credentials.

Correlate signals using the source workflow's decision matrix. State each signal,
the root-cause hypothesis, confidence and dissenting evidence. Use a competing
hypothesis check in this session; Codex does not provide the source's four parallel
specialists, agent team debate, Claude model/cost guarantees, or completion-verifier
spawn. Never claim those workers ran. If a required signal is absent or the diagnosis
is ambiguous, say so and request the missing evidence or recommend the source route
without inventing results.

Route by evidence: infrastructure/performance/data to an available SRE workflow;
CI failures to CI-fix; code bugs to fix; local service problems to restart; auth or
ambiguous cases to investigation before selecting a route. Check actual installed
skills/integrations first. Invoke the route only when it is available in this
runtime; otherwise give the exact handoff and gathered context. Do not redo a
specialist workflow that has already completed.

All diagnosis and verification of production systems must remain read-only unless
the user explicitly authorizes the specific live action and target. CRITICAL
severity changes urgency, not authorization. This gate applies to deploys, rollbacks,
restarts, config/secret changes, database writes, incident escalation, and other
production mutations. A broad request to investigate or fix an outage does not by
itself authorize those operations. State the proposed action, environment/resource,
and expected effect, then wait for explicit approval before executing it. Never
recommend or run `git revert` plus push as an automatic step.

PagerDuty, OpsGenie, Slack/Discord/Teams webhooks, GitHub comments, Notion and Linear
are available only when their real connected tools are exposed and configured. Do
not send a message or create/update a remote record unless the user explicitly
authorizes the destination and content. Otherwise prepare a concise update draft and
mark the integration unavailable or unapproved; never claim notification occurred.
Use GitHub CLI only for read-only issue/CI inspection unless a specific write is
authorized. Never print webhook tokens or secret values.

After a routed workflow actually finishes, verify the relevant health/error signals
again when available. Report the resolution state honestly; a recommendation or
unverified handoff is not a resolved incident. For a resolved incident, write the
source-format report under `.claude/qa-knowledge/incidents/<date>-<slug>.md`,
including severity/type, affected services, duration, timeline, root cause,
prevention, similar incidents and challenge result. Never overwrite an existing
report: choose a unique filename. Update shared learning notes only with confirmed
facts, by appending rather than replacing unrelated content. Use the Knowledge Graph
only if its local helper exists and succeeds. Do not duplicate QA, restart, or user
testing owned by the routed workflow. End with unresolved evidence, missing
integrations and next steps, and retain the source context-hygiene reminder.
