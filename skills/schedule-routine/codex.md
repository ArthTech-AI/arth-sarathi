# Schedule an Arth routine from Codex

Preserve the shared routine procedure's six steps: name, repository, prompt,
trigger, connectors and validation. Read `references/arth-source.md` for the
business requirements and draft schema, with `references/codex-runtime.md` applied.
Use `.claude/.routine-draft.json` for resumable drafts across both hosts. Preserve
unknown fields and the existing draft; do not silently replace another routine.
A draft is not an active scheduled task.

Discover the actual scheduler capability exposed in this session before creating,
listing, updating or deleting anything. Read its current schema and existing task
state. Do not invoke Claude routines or assume a `codex schedule` command exists.
Codex CLI has no Scheduled management interface; supported task management lives in
ChatGPT's web/desktop surfaces. See the [official scheduling documentation](https://learn.chatgpt.com/docs/automations).

For local-project work, select a scheduler that can access that project and its
installed Arth skills. A web task cannot directly access a local folder. Confirm
that a local runner can remain available at the requested time. Preserve the
user's timezone, recurrence and intended project/worktree. Describe missed-run
behavior only if the actual scheduler establishes it. For GitHub/event/API triggers,
require an actual supported connector/trigger rather than translating it to polling
without the user's instruction.

The scheduled prompt must name its objective, project, relevant installed skills,
acceptance checks, allowed writes/publication, failure reporting and stop conditions.
Keep credentials out of the prompt/draft. Reuse already connected services only
within the user's authorized scope. A setup request does not authorize unrelated
outbound messages. Test the bounded prompt when its side effects are authorized;
record actual results and unresolved dependencies.

When the scheduler tool is available and creation is authorized, check for an
existing matching task, submit once and verify its returned identity and enabled
state. Persist the provider and task ID alongside the shared draft only after a
confirmed result. On ambiguous failure, list/read before retrying. `--list` must
report observed provider tasks, not saved drafts. `--delete NAME` must resolve the
exact project/provider/task and confirm the deletion result; never delete by an
ambiguous display name across projects.

If no management capability exists, finish the reusable draft and show the exact
prompt, trigger/timezone and project selection for the supported Scheduled UI.
Report `draft-ready; scheduler unavailable` and keep activation pending. Do not
claim a task exists, edit private scheduler databases, create an unrequested cron
service or change trust/approval settings to simulate scheduling support.
