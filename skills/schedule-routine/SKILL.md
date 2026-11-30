---
name: schedule-routine
description: "Walk through setting up a Claude Code cloud-hosted scheduled routine — cron, GitHub webhook, or API trigger. Usage: /schedule-routine [--list] [--delete <name>]"
user-invocable: true
arguments: "<--list> <--delete <name>>"
priority: 65
trigger: "schedule.routine|scheduled.task|cloud.routine|automate.with.claude|routine|cron.claude|webhook.trigger|claude.schedule|recurring.task|automated.routine|set.up.routine"
cost: "0x"
---

# Schedule Routine Skill — Guided Claude Code Routine Setup

Walks you through configuring a cloud-hosted Claude Code routine step by step.
Routines run on Anthropic infrastructure — no server required, no polling, no local process.

**Supported triggers:**
- **Cron schedule** — e.g., daily at 9am, every Monday, every 15 minutes
- **GitHub webhook** — PR opened/merged/closed, issue opened, release published
- **External API call** — invoke via the RemoteTrigger API from any system

**Available connectors** (data sources the routine can read):
- GitHub — repos, issues, PRs, releases
- Linear — issues, projects, cycles
- Slack — messages, channels (read)
- Google Drive — documents, sheets

## Argument Parsing

| Input | Action |
|---|---|
| `/schedule-routine` | Start guided setup |
| `/schedule-routine --list` | List existing routines for this repo |
| `/schedule-routine --delete <name>` | Delete a named routine |

## State

Progress is saved in `.claude/.routine-draft.json` so you can resume across sessions.

**State schema:**
```json
{
  "step": 1,
  "routine_name": "",
  "repo": "",
  "prompt": "",
  "trigger_type": "",
  "trigger_config": {},
  "connectors": [],
  "validated": false,
  "created_at": ""
}
```

Read state at start. If `step > 1`, ask the user with AskUserQuestion:
"Found an in-progress routine draft (step {N}/6). Resume from where you left off, or start fresh?"
- "Resume" → continue from saved step
- "Start fresh" → delete `.claude/.routine-draft.json`, start from Step 1

---

## --list Mode

Fetch and display existing routines:

```bash
# Check Claude Code CLI is available
which claude 2>/dev/null || echo "not-found"
```

If `claude` CLI not found, show:
```
Claude Code CLI not found. Install it from https://claude.ai/code
then run /schedule-routine again.
```

Run:
```bash
claude routines list 2>&1
```

If the command returns output, display it formatted as:
```
Existing routines:
  <name>   <trigger>   <last-run>   <status>
  ...

To delete: /schedule-routine --delete <name>
To add a new one: /schedule-routine
```

If no routines exist: "No routines configured yet. Run /schedule-routine to create one."

**Known issue:** If the CLI returns a 500 error on list/update/delete, this is a reported bug
(issue #43440) in the RemoteTrigger API. Routines still execute correctly — only management
operations are affected. Check https://github.com/anthropics/claude-code/issues for status.

---

## --delete Mode

```bash
claude routines delete "<name>" 2>&1
```

Confirm success or surface the error. If 500 error, show the known-bug note above.

---

## Guided Setup (6 Steps)

Show this header before starting:

```
Schedule Routine Setup
══════════════════════
This walks you through 6 steps to set up a cloud-hosted Claude Code routine.
Routines run on Anthropic infrastructure — no server needed.

  Step 1: Name your routine
  Step 2: Select repository
  Step 3: Write the prompt
  Step 4: Choose a trigger
  Step 5: Add connectors (optional)
  Step 6: Validate and deploy

Let's get started.
```

---

### Step 1: Name

Use AskUserQuestion:
```
What do you want to call this routine?
Give it a short, descriptive name (kebab-case, e.g., daily-pr-digest, weekly-issue-triage).
```

Validate: name must match `^[a-z][a-z0-9-]{0,49}$`. If invalid, ask again with the rule.

Save to state: `routine_name`.

---

### Step 2: Repository

**Detect repos automatically:**
```bash
gh repo list --limit 20 --json nameWithOwner --jq '.[].nameWithOwner' 2>/dev/null | head -20
```

If gh CLI is authenticated and returns repos, present them as a numbered list via AskUserQuestion:
```
Which repository should this routine have access to?

  1. org/repo-one
  2. org/repo-two
  3. org/repo-three
  [Enter the number, or type a full repo name (org/repo) if yours isn't listed]
```

If gh CLI is not available or returns nothing, ask directly:
```
Enter the repository this routine should access (format: org/repo):
```

Save to state: `repo`.

---

### Step 3: Write the Prompt

This is the most important step. A good routine prompt is **self-contained and deterministic**.

Show the user this guide before asking:

```
Step 3: Write the Prompt
─────────────────────────
Your prompt must be SELF-CONTAINED — the routine runs without any human present.

Rules for a good routine prompt:
  ✓ State exactly what to check, do, or produce
  ✓ Include clear success criteria ("post a Slack message", "open a GitHub issue")
  ✓ Handle the "nothing to do" case explicitly
  ✗ Don't rely on conversation context — there is none
  ✗ Don't say "as discussed" or "like last time"
  ✗ Don't leave ambiguous outcomes

Examples:
  Good: "Check if any open PRs have been waiting for review for more than 3 days. 
         If yes, post a Slack message to #engineering listing them with links.
         If none, do nothing."

  Good: "Every Monday, summarize the GitHub issues closed in the past 7 days
         and create a Linear issue titled 'Weekly Closed Summary — {date}'
         with the list as the description."

  Bad:  "Review the PRs and let me know what's happening."
```

Then use AskUserQuestion:
```
Write your routine prompt below.
(Be specific: what to check, what action to take, what "done" looks like)
```

Validate the prompt:
- Length: at minimum 30 characters (too short = vague)
- Contains at least one action verb (post, create, open, comment, summarize, check, send, update)
- If it contains phrases like "as we discussed", "like before", "you know what to do" → warn:
  "This phrase suggests context that won't be available at runtime. Routines have no memory 
   of past conversations. Rewrite to be fully self-contained."

Save to state: `prompt`.

---

### Step 4: Choose a Trigger

Use AskUserQuestion:
```
How should this routine be triggered?

  1. Cron schedule    — runs at a fixed time (daily, weekly, etc.)
  2. GitHub event     — fires when a PR or issue event happens
  3. API call         — you trigger it manually via the RemoteTrigger API

Pick a number (1, 2, or 3):
```

#### Option 1 — Cron Schedule

Use AskUserQuestion:
```
When should the routine run?

Common schedules:
  every-day-9am      → "0 9 * * *"
  every-monday-9am   → "0 9 * * 1"
  every-hour         → "0 * * * *"
  every-15-minutes   → "*/15 * * * *"
  first-of-month     → "0 9 1 * *"

Enter a cron expression, or describe the schedule in plain English
(e.g., "every weekday at 8am", "first Monday of each month at noon"):
```

If the user enters plain English, convert it to a cron expression and confirm:
```
I'll use this cron expression: "0 8 * * 1-5" (every weekday at 8am)
Is that correct? (yes/no)
```

Save to state: `trigger_type: "cron"`, `trigger_config: { "cron": "<expression>" }`.

#### Option 2 — GitHub Event

Use AskUserQuestion:
```
Which GitHub event should trigger this routine?

  1. pull_request.opened    — a new PR is opened
  2. pull_request.merged    — a PR is merged
  3. pull_request.closed    — a PR is closed (includes merged)
  4. issues.opened          — a new issue is created
  5. release.published      — a new release is published

Pick a number (1-5):
```

Map selection to event name. Ask for a filter (optional):
```
(Optional) Filter by label, branch, or author? 
Example: "label:bug" or "branch:main" or press Enter to skip:
```

Save to state: `trigger_type: "github_event"`, `trigger_config: { "event": "<event-name>", "filter": "<filter-or-empty>" }`.

#### Option 3 — API Call

Show:
```
RemoteTrigger API — your routine will be callable via HTTP POST.
After deployment, Claude Code provides an endpoint and API key.

Invoke with:
  curl -X POST https://api.anthropic.com/v1/claude-code/routines/<id>/trigger \
    -H "x-api-key: <your-routine-key>" \
    -d '{"payload": {"context": "any JSON you want"}}'

KNOWN BUG: The RemoteTrigger list/update/delete API has a reported 500 error (issue #43440).
Invocation (actually running the routine) works correctly.

Press Enter to continue.
```

Save to state: `trigger_type: "api"`, `trigger_config: {}`.

---

### Step 5: Connectors (Optional)

Use AskUserQuestion:
```
Step 5: Connectors
───────────────────
Connectors give your routine access to external services.
Add only what your prompt actually needs.

  1. GitHub     — read issues, PRs, releases (the selected repo is already connected)
  2. Linear     — read/write issues and projects
  3. Slack      — post messages to channels
  4. Google Drive — read documents and sheets
  5. None / skip

Which connectors do you need? (comma-separated numbers, e.g., "1,3" or press Enter to skip):
```

For each selected connector, show setup notes:

**GitHub** (if repo already has GitHub access, confirm it's sufficient):
```
GitHub connector: Access to {repo} is included automatically.
If you need access to additional repos, you'll add them in the Claude Code web UI after deployment.
```

**Linear:**
```
Linear connector: You'll need to authorize Claude Code to access your Linear workspace
in the Claude Code web UI (claude.ai/code → Integrations) before this routine can use it.
```

**Slack:**
```
Slack connector: You'll need to authorize the Claude Code Slack app in the Claude Code web UI.
Your prompt should reference channels by name (e.g., "post to #engineering").
```

**Google Drive:**
```
Google Drive connector: You'll need to authorize Google Drive access in the Claude Code web UI.
Your prompt should reference specific document names or IDs.
```

Save to state: `connectors: [<list>]`.

---

### Step 6: Validate and Deploy

Display the full configuration summary:

```
Routine Configuration Summary
══════════════════════════════
Name:       {routine_name}
Repo:       {repo}
Trigger:    {trigger_type} — {trigger_description}
Connectors: {connector_list or "none"}

Prompt:
───────
{prompt}
───────

Validation Checklist:
  ✓ Name is valid (kebab-case, ≤50 chars)
  ✓ Repository selected
  {✓ or ✗} Prompt is self-contained (no reliance on past context)
  {✓ or ✗} Prompt has a clear success condition
  {✓ or ✗} Prompt handles the "nothing to do" case
  ✓ Trigger configured
```

Run the validation checks:
1. Re-check prompt for context-dependent phrases (flag if found)
2. Check for clear action verb
3. Check for explicit "do nothing" or "skip" case in the prompt — if missing, warn:
   "Your prompt doesn't explicitly handle the 'nothing to do' case. Without this,
    the routine may produce unnecessary output on empty runs. Consider adding:
    'If there is nothing to do, exit silently.'"

If warnings exist, ask via AskUserQuestion:
```
There are warnings above. How do you want to proceed?

  1. Fix the prompt before deploying (recommended)
  2. Deploy anyway (I understand the risks)
```

If user picks (1), return to Step 3 (prompt editing).

**Pre-flight: CLI check**
```bash
which claude 2>/dev/null && claude --version 2>/dev/null || echo "cli-missing"
```

If CLI is missing:
```
Claude Code CLI not found. To deploy:

  1. Install: npm install -g @anthropic-ai/claude-code (or follow https://claude.ai/code)
  2. Authenticate: claude auth login
  3. Re-run /schedule-routine to deploy

Your draft is saved in .claude/.routine-draft.json — nothing is lost.
```
Stop here.

**Deploy:**
```bash
claude routines create \
  --name "{routine_name}" \
  --repo "{repo}" \
  --trigger "{trigger_type}" \
  --trigger-config '{trigger_config_json}' \
  --prompt-file .claude/.routine-prompt.tmp \
  2>&1
```

Write the prompt to `.claude/.routine-prompt.tmp` first:
```bash
cat > .claude/.routine-prompt.tmp << 'PROMPT_EOF'
{prompt}
PROMPT_EOF
```

Adjust CLI flags to match the actual `claude routines create` interface if it differs from the above.
If the CLI syntax is unknown, show the user the manual steps via the Claude Code web UI instead:

```
Manual deployment via Claude Code web UI:
  1. Go to claude.ai/code → Your project → Routines
  2. Click "New Routine"
  3. Name: {routine_name}
  4. Repository: {repo}
  5. Prompt: (paste the text below)
  6. Trigger: {trigger_description}
  7. Connectors: {connector_list}
  8. Click "Deploy"

Prompt to paste:
─────────────────
{prompt}
─────────────────
```

**After successful deployment:**

```
Routine deployed.
  Name:    {routine_name}
  Trigger: {trigger_description}
  Repo:    {repo}

Post-deployment checklist:
  [ ] Test the routine manually once (Claude Code UI → Routines → Run now)
  [ ] Verify connector authorizations in Claude Code → Integrations
  [ ] Confirm the routine appears in /schedule-routine --list
  [ ] Set up a /monitor ci watcher if you want to be notified of routine failures

Note: If /schedule-routine --list returns a 500 error, this is a known API bug (#43440)
that does not affect routine execution. Your routine is running — just management is impacted.
```

Clean up: delete `.claude/.routine-draft.json` and `.claude/.routine-prompt.tmp`.

---

## Error Handling

| Situation | Action |
|---|---|
| `claude` CLI not installed | Show install instructions, save draft, stop |
| `gh` CLI not authenticated | Prompt for manual repo entry, continue |
| 500 error on list/delete | Show known-bug note (#43440), do not retry |
| Prompt too short or vague | Re-ask with specific guidance |
| Invalid cron expression | Show cron format, ask again |
| Deployment fails (non-500) | Show error, offer to retry or show manual steps |

## Integration with /monitor

After deployment, suggest pairing the routine with a CI monitor to catch failures:

```
To get notified if your routine fails:
  /monitor ci --repo {repo}
```

This wakes the agent when CI runs complete, catching routine execution errors.

## Cost

Negligible — inline tools only (AskUserQuestion, JSON I/O). No agent spawns. Routine deployment is via Claude Code Routines API (external).
