---
name: pr
description: Run QA, create a GitHub PR, and manage post-merge workflow. Never push directly to main. Optional flags --skip-qa and --decisions off|shadow|enforce.
user-invocable: true
arguments: "<--skip-qa> <--decisions off|shadow|enforce>"
priority: 40
verifier-hints: '{"input":["branch"],"output":["commit","PR"],"checks":["commit-exists","files-changed"]}'
trigger: "create pr|open pr|submit pr|ship it|ready to ship|ready to merge|make pr|push and pr"
---

# /pr — Ship Code Safely

## CRITICAL SAFETY RULE — Destructive Operations
**NEVER** delete projects, services, repos, databases, or large infrastructure sections on Railway, GitHub (your org), or any platform without asking the user **3 separate times** for explicit confirmation. This includes `railway delete`, `gh repo delete`, `rm -rf`, `DROP DATABASE`, service removal, etc. When in doubt, ASK.

## Project Context Discovery

Before creating any PR, understand the project's conventions. This ensures PRs match the team's
expectations regardless of platform.

### Step 1: Read existing context

Read in this order (context-loading.md tiered protocol):

**Tier 0:**
1. `CLAUDE.md` — Critical Rules, test commands, infrastructure
2. `.claude/project-profile.md` — Coding conventions, commit style, PR process

**Tier 0.5 — Knowledge Graph (fast, ranked):**
```bash
KG_SCRIPT="${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/kg-query.sh"   # plugin install: Claude Code substitutes the root at load
[ -f "$KG_SCRIPT" ] || KG_SCRIPT=".claude/skills/knowledge-graph/kg-query.sh"   # symlink install
if [ -f "$KG_SCRIPT" ]; then
    kg_result=$("$KG_SCRIPT" "commit convention PR process" --top 5 --threshold 0.3 2>/dev/null)
    # Surfaces: commit style conventions, past PR patterns
fi
```

**Tier 1 — KB files (always, KG supplements):**
3. `.claude/knowledge/shared/conventions.md` — Learned team conventions
4. `.claude/knowledge/skills/pr.md` — Past PR patterns for this project

### Step 2: Detect source control platform

| Signal | Platform | PR Command |
|--------|----------|-----------|
| `.git/config` contains `github.com` | GitHub | `gh pr create` |
| `.git/config` contains `gitlab.com` or GitLab self-hosted | GitLab | `glab mr create` |
| `.git/config` contains `bitbucket.org` | Bitbucket | Bitbucket API |
| `.git/config` contains `dev.azure.com` | Azure DevOps | `az repos pr create` |

Default: GitHub (most common). If platform can't be detected, ask user.

### Step 3: Detect commit and PR conventions

**From git history (most reliable — the team's actual practice):**
```bash
# Detect commit style from last 20 commits
git log --oneline -20 --format="%s"
# Look for patterns:
#   "feat: ..." / "fix: ..." → Conventional Commits
#   "Add feature X" / "Fix bug Y" → Freeform imperative
#   "[JIRA-123] Fix bug" → Ticket-prefixed
#   "#123 Fix bug" → Issue-prefixed
```

**From config files:**
- `commitlint.config.js` → Conventional Commits enforced
- `.czrc` / `.cz.json` → Commitizen configured (conventional)
- `.github/PULL_REQUEST_TEMPLATE.md` → Custom PR template exists (use it!)
- `.github/CODEOWNERS` → Auto-reviewer assignment rules

**From project-profile.md (if /calibrate has run):**
- Commit style: conventional | freeform | ticket-prefixed
- PR merge strategy: squash | merge commit | rebase
- Branch naming: feature/* | feat/* | JIRA-*

### Step 4: Detect PR requirements

```bash
# Check if branch protection requires reviews
gh api repos/{owner}/{repo}/branches/main/protection --jq '.required_pull_request_reviews.required_approving_review_count' 2>/dev/null

# Check if status checks are required
gh api repos/{owner}/{repo}/branches/main/protection --jq '.required_status_checks.contexts[]' 2>/dev/null

# Check if CODEOWNERS exists
test -f .github/CODEOWNERS && echo "CODEOWNERS found — auto-reviewers will be assigned"
```

### Step 5: Build PR template

Based on discovery, construct the right PR format:

**If `.github/PULL_REQUEST_TEMPLATE.md` exists:**
- Use it as the base template
- Fill in the sections from QA results and change analysis

**If project uses conventional commits:**
- PR title: `{type}({scope}): {description}` (match commit style)
- PR body: include breaking changes section if type is `feat!` or `fix!`

**If project uses ticket-prefixed commits:**
- PR title: `[TICKET-123] Description`
- PR body: include ticket link

**Default template (no conventions detected):**
- Summary (1-3 bullets)
- QA Results
- Test plan
- Closes #N

### Step 6: Recommend improvements

If missing, suggest:
```
PR process recommendations for {project}:
  ⚠ No PULL_REQUEST_TEMPLATE.md — consider adding one for consistent PRs
  ⚠ No CODEOWNERS file — PRs won't auto-assign reviewers
  ⚠ No branch protection on main — anyone can push directly
  ⚠ No required status checks — PRs can merge without CI passing
  ⚠ No commit convention detected — consider conventional commits for changelogs
```

This skill orchestrates the full pre-merge workflow: QA checks, PR creation, and post-merge cleanup.

## Argument Parsing

| Input | Action |
|-------|--------|
| `/pr` | Full workflow — QA + commit + push + PR |
| `/pr --skip-qa` | Skip QA step — used when called from `/fix` or `/implement` which already ran QA. Only runs a quick sanity check (lint + type check). |
| `/pr --decisions off\|shadow\|enforce` (legacy `--jev`) | Per-invocation override of the Arth Decisions mode (ladder: flag → `ARTH_DECISIONS_MODE` env → project `.claude/qa-config.json` → `.claude/.arth-decisions.env` → global `~/.arthai/config.json`; see `skills/_lib/decisions-guard.md` §3). Resolved once in A1-J via `decisions.sh mode`. `off` is byte-identical to today. Unknown value → warn and treat as unset. |

## A1-J Arth Decisions mode — resolve once, before the mode line

Resolve the Arth Decisions mode after the mode/arguments above are parsed and before the A1 mode line prints (ladder + semantics: `skills/_lib/decisions-guard.md` §3). `DECISIONS_FLAG` is the value of `--decisions` (empty when absent):

```bash
DECISIONS_MODE_RESOLVED=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions.sh" mode --decisions "${DECISIONS_FLAG:-}" 2>/dev/null || echo off)
```

This is the only Arth Decisions call in Phase 0 (a missing wrapper resolves to `off`); the gates arrive in later phases and must read `DECISIONS_MODE_RESOLVED` rather than re-resolving. The A1 mode line prints `· Arth Decisions: {DECISIONS_MODE_RESOLVED}` on every variant, and the routing trace's `Why:` line carries `Arth Decisions: {DECISIONS_MODE_RESOLVED}` whenever it is not `off`.

## A1 Mode line — print at start

Before any work, increment usage and print the mode line per
`skills/_lib/mode-line.md` v4 ladder spec. Compact 2-mode form (only two
modes — full and skip-qa — no overflow needed).

```bash
COUNT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/usage-counter.sh" increment pr)
TIER=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/usage-counter.sh" should-show-ladder pr)
```

**Case 1 — User passed `--skip-qa`** (typically from /fix or /implement):
```
⚙️ /pr skip-qa · --skip-qa from your input (or upstream skill) · Arth Decisions: {DECISIONS_MODE_RESOLVED}
```
Single line — explicit choice.

**Case 2 — Default fired AND `TIER=flashy`** (first 3 uses or after 30 days):
Render the compact 2-mode ladder:
```
╭─ ⚙️ /pr · full mode picked ──────────────────────────────────────
│  Why picked: standalone invocation (no upstream /fix or /implement) · Arth Decisions: {DECISIONS_MODE_RESOLVED}
│
│  Modes:  → full      QA + commit + push + PR             ~30u (picked)
│            skip-qa   sanity + commit + push + PR (QA ran upstream)  ~5u
│
│  Switch:  Ctrl-C, ↑, append --skip-qa, Enter
╰──────────────────────────────────────────────────────────────────
```

**Case 3 — Default fired AND `TIER=dim`** (steady-state):
```
⚙️ /pr full · QA + commit + push + PR · Arth Decisions: {DECISIONS_MODE_RESOLVED} · [?] modes
```

## Pre-Merge Workflow

### Step 0b: Tech-Debt Nudge (large diffs only)

Before QA, check whether this PR warrants a tech-debt reminder.

```bash
# Count changed lines and files
ADDITIONS=$(git diff main...HEAD --shortstat 2>/dev/null | grep -oE '[0-9]+ insertion' | grep -oE '[0-9]+' || echo 0)
DELETIONS=$(git diff main...HEAD --shortstat 2>/dev/null | grep -oE '[0-9]+ deletion' | grep -oE '[0-9]+' || echo 0)
CHANGED_FILES=$(git diff main...HEAD --name-only 2>/dev/null | wc -l | tr -d ' ')
TOTAL_LOC=$((ADDITIONS + DELETIONS))
```

Nudge conditions (SUGGEST — non-blocking, one-line note only):
- `TOTAL_LOC > 500` OR `CHANGED_FILES > 15`
- AND `.claude/tech-debt-config.json` does NOT have `"pr": "disabled"`

If condition met, append to the PR body (after QA results section):
```
💡 This PR changed {TOTAL_LOC} lines across {CHANGED_FILES} files. Consider running
   /tech-debt after merge to keep the debt baseline current.
   (Suppress with: {"triggers": {"pr": "disabled"}} in .claude/tech-debt-config.json)
```

If condition not met, or trigger is disabled: skip silently.

### Step 0a: Revert-check (catch accidental reverts of merged work)

Before any QA or mechanical tests, invoke the `/revert-check` skill in **advisory** mode:

1. Invoke `Skill { skill: "revert-check", args: "--advisory" }`
2. **If revert-check reports suspected reverts** — surface the warning to the user, ask
   whether to proceed. Reason: catching this here saves /qa from burning ~5 min of CI
   discovering it via test failures.
3. **If revert-check passes** OR **user confirms changes are intentional** — continue to Step 0

This catches stale-buffer / bad-stash-pop reverts before they cost a full QA cycle. The
check is read-only and adds ~2s.

### Step 0: Run /precheck (toolkit projects only)

If this is the claude-agents toolkit itself (check if `tests/run.sh` exists):

1. Invoke `/precheck` to run local mechanical tests
2. **If /precheck FAILS** — stop, fix failures, do NOT proceed
3. **If /precheck PASSES** — continue to Step 1

This catches CI failures in 30 seconds instead of a 4-minute remote round-trip.
Skip this step for non-toolkit projects (they don't have the test harness).

### Step 1: QA Gate

**If `--skip-qa` flag is set** (called from `/fix` or `/implement` which already ran QA):

Run a **quick sanity check only** — no full QA run:

```bash
# Read CLAUDE.md Test Commands table for lint and type check commands
# Examples:
#   Python: ruff check . && mypy .
#   Node:   npm run lint && npx tsc --noEmit
#   Go:     golangci-lint run && go vet ./...
#   Rust:   cargo clippy && cargo check
```

If sanity check fails → show failures, ask user to fix. Do NOT run full QA.
If sanity check passes → continue to Step 2.

**If no `--skip-qa` flag** (called standalone):

Run the full QA framework in commit mode:

1. Invoke the `/qa` skill (commit mode, passing `--invoked-by pr`) using the Skill tool — the flag suppresses /qa's own continuation prompt; /pr owns the next step
2. Wait for QA results
3. **If /qa FAILS** — stop immediately, show the failures, do NOT create PR
4. **If /qa PASSES** — continue to Step 2

**Why the split**: `/fix` and `/implement` both have their own QA step where the user
chooses the QA level. Running `/qa commit` again in `/pr` would be redundant. The quick
sanity check catches last-second issues (uncommitted lint errors, type mismatches from
a bad merge) without re-running the full test suite.

### Step 2: Stage and commit

1. Check `git status` for unstaged changes
2. Stage relevant files (never stage `.env`, credentials, or large binaries)
3. Create a commit with a descriptive message if there are uncommitted changes

### Step 3: Find or create GitHub issue

Before creating the PR, ensure a tracking issue exists:

1. **Check for existing issue** — search in this order:
   a. If a PR already exists for this branch (`gh pr list --head <branch> --json body --limit 1`),
      extract the issue number from `Closes #N` in the PR body
   b. Search open issues for the branch name: `gh issue list --search "Branch: <branch-name>" --state open --json number,title --limit 1`
   c. Search open issues by title keywords (derive from branch name, e.g., `fix/safari-audio` → "safari audio"):
      `gh issue list --search "<keywords> in:title" --state open --json number,title --limit 3`
      - If exactly 1 match, reuse it
      - If multiple matches, show them to the user and ask which to link (or create new)

2. **If no existing issue found** — create one with `gh issue create`:
   - Title: concise description of what the change does
   - Body: problem statement, solution summary, and a branch marker line:
     ```
     Branch: <branch-name>
     ```
     This marker enables reliable lookup on future `/pr` runs.

3. Note the issue number for the PR body

### Pre-Push Verification (MANDATORY)

After staging all files but before committing, verify the branch is complete:

1. **If frontend files are staged**: run `npx tsc --noEmit` to catch missing module imports
   (TS2307 errors indicate files that were staged on the source branch but not copied here).
2. **If backend files are staged**: run the backend lint command from CLAUDE.md Test Commands
   table (e.g., `ruff check .`) to catch lint issues introduced by the staged files.
3. **If either check fails**:
   - For TypeScript errors (`TS2307: Cannot find module`): run `git diff --name-only` on the
     source branch to find files that should have been included, add them, and re-verify.
   - For lint errors: fix or stage the missing/corrected files and re-verify.
   - Do NOT proceed to push until both checks pass on the PR branch.

### Step 3a: Generate compliance evidence reports (when extensions enabled)

**Skip this step if `.claude/extensions/.enabled.json` does not exist or has no enabled packs.** Zero overhead in the common case.

Otherwise, for each enabled extension pack:

1. Read the pack's rule list from `extensions/{pack_id}/<name>.md` (parse rules from `## Rule {PREFIX}-NN:` headers).
2. Invoke the helper `skills/_lib/evidence-writer.sh` to generate `.claude/extensions/{pack_id_kebab}/evidence-report.md`. The report contains:
   - Disclaimer header per LD-2: *"Generated by code-reviewer agent — not a substitute for human audit attestation."*
   - Pack ID + version + generation timestamp + verifier identity (code-reviewer + model tier)
   - One row per rule with `status` (`satisfied | waived | n/a | unsatisfied | pre-existing-violation`) and `evidence` (currently a stub: `"verified by code-reviewer during /implement on PR #N"` per Escalation #1 — file:line citations are v2)
3. Generate the PR-body compliance matrix:
   ```
   ## Compliance
   | Pack | Status |
   |------|--------|
   | security/baseline | 14/15 satisfied, 1 pre-existing-violation (SECURITY-01 — legacy DB encryption) |
   | testing/property-based | 8/10 satisfied, 2 waived |
   ```
4. Include the matrix in the PR body (between `## QA Results` and `## Test plan`).

If `code-reviewer` flagged any `[EXT:...] BLOCKING` findings in its review output and they are NOT waived, **halt PR creation** — the BLOCKING finding must be resolved or explicitly waived first.

### Step 3b: Constraint advisories (arth-memory — advisory only, never blocking)

Gated identically to the Tier 0.5 blocks elsewhere in the toolkit (each line below
is one trivial command — a compound block trips the Bash guard):

```bash
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-memory.sh" status                            # must print "configured" — anything else → skip this step entirely
grep -m1 '^ARTH_MEMORY_HEALTH=' .claude/.arth-memory.env 2>/dev/null   # must be ARTH_MEMORY_HEALTH=ok — anything else (or missing file) → skip this step entirely
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/arth-memory.sh" scope-key                          # → owner/repo; becomes the constraint_check scope_key arg
```

If both gates pass, derive the change descriptor:
- `files` — `git diff main...HEAD --name-only` (the changed paths; same list Step 0b already computes)
- `change` — the PR title plus the assembled `## Summary` text from Step 4 below

Call `mcp__arth-memory__constraint_check` with `scope_key` (from `scope-key`
above), `change`, and `files`.

If the tool is unavailable, errors, times out, or returns nothing (or the
gates above didn't pass) — skip this step silently, at most one debug line,
and fall through to Step 4 unchanged. This step is **advisory only**: it MUST
NEVER fail PR creation, exit non-zero, or trigger a confirmation prompt —
including in autopilot / non-interactive mode (see Continuation below; this
step never reaches an AskUserQuestion branch, it only renders text into the
PR body before Step 4 runs).

On success, if the result contains matches, render them into the PR body
between `## QA Results` and `## Test plan` (the same advisory slot as the
tech-debt nudge and the compliance matrix above):
```
## ⚠ Constraint Advisories (advisory — not blocking)
- [mem:con_42] <constraint text> — may apply: touches <path>
- [mem:con_17] <constraint text> — may apply: <reason>
```
`[mem:…]` citation tokens preserved verbatim. If `constraint_check` returns no
matches, omit the section entirely — never render an empty header.

Blocking enforcement on HARD constraint violations is out of scope here
(Phase 3); this step only ever adds advisory text.

### Step 4: Push and create PR

#### Optional evaluation correlation (only when explicitly prepared)

Before assembling the PR body, look for `.arthai-eval-attempt` at the repository
root. This file is created only by an evaluation handoff and contains one line:
the 64-character hexadecimal immutable attempt ID. Never infer an ID from the
branch, issue, title, or changed files.

```bash
ATTEMPT_FILE=.arthai-eval-attempt
ATTEMPT_ID=""
if [ -f "$ATTEMPT_FILE" ]; then
  ATTEMPT_ID=$(tr -d '[:space:]' < "$ATTEMPT_FILE")
  if ! printf '%s' "$ATTEMPT_ID" | grep -Eq '^[0-9A-Fa-f]{64}$'; then
    echo "✗ Invalid .arthai-eval-attempt; refusing PR correlation"; exit 1
  fi
fi
```

If `ATTEMPT_ID` is non-empty, append this exact hidden line to the PR body:

```html
<!-- arth-eval-attempt:ATTEMPT_ID -->
```

Do not stage `.arthai-eval-attempt`; delete it after a successful `gh pr create`.
When absent, create the PR normally with no evaluation marker.

1. **Sync with default branch before pushing** — avoids "push rejected, please pull" cycles
   and keeps the PR rebased on latest:
   ```bash
   git fetch origin
   DEFAULT_BRANCH=$(git symbolic-ref refs/remotes/origin/HEAD 2>/dev/null | sed 's@^refs/remotes/origin/@@')
   DEFAULT_BRANCH=${DEFAULT_BRANCH:-main}
   git rebase "origin/$DEFAULT_BRANCH" || {
     echo "✗ Rebase conflicts against origin/$DEFAULT_BRANCH"
     echo "  Resolve conflicts, then: git rebase --continue && re-run /pr"
     echo "  Or abort: git rebase --abort"
     exit 1
   }
   ```
   Fail loudly on conflicts — do not auto-resolve. The user should see the divergence
   before the PR opens against a base they didn't expect.
2. Push current branch to origin: `git push -u origin <branch>` (use `--force-with-lease`
   if the rebase rewrote history that was previously pushed)
3. Create a GitHub PR with:
   - A concise title (under 70 chars) summarizing the change
   - A body with:
     - `## Summary` — 1-3 bullet points of what changed and why
     - `## QA Results` — paste the /qa commit summary (pass/fail counts)
     - `## Test plan` — checklist of what to verify
     - `Closes #<issue-number>` — auto-closes the issue on merge
4. Return the PR URL to the user

### Step 5: Never push directly to main

If on main branch, refuse and ask user to create a feature branch first.

## Post-Merge Workflow

After the PR is merged (user confirms or asks to clean up):

0. **Arth Decisions review-outcome back-fill** — Monitor Integration → Review Activity Handling (a); a no-op when Arth Decisions is off
1. Verify the linked issue was auto-closed (the `Closes #N` in the PR body handles this)
2. If the issue wasn't auto-closed, close it manually: `gh issue close <number> --reason completed`
3. Delete the remote branch: `git push origin --delete <branch>`
4. Delete the local branch: `git branch -d <branch>`
5. Checkout main: `git checkout main`
6. Pull latest: `git pull origin main`
7. **Run `/onboard`** — invoke the onboard skill to present project status (open PRs, GH issues, memory context) and recommend what to work on next

## What Happens After Merge (automated by CI/CD)

The user doesn't need to do anything — GitHub Actions handles:

```
Merge to main
  → CI checks run again
  → Deploy to staging → smoke test staging
  → If staging healthy → deploy to production
  → Health check production → Discord notification
```

If Discord reports issues, tell the user to run `/sre` to investigate.

## Continuation (Workflow Chaining)

After the PR is created:

**If autopilot is active** (check `.claude/.workflow-state.json` mode == "autopilot"):
- Update workflow state: `phase: "awaiting_merge"`, `pr_number: N`
- Present PR summary with risk assessment
- **STOP HERE** — never merge without human approval
- When user says "merged", "continue", or "next": the post-git-state hook
  will reset phase to "assess" and the autopilot loop continues

**If guided mode** (no autopilot or mode != "autopilot"):
- Present: "PR #N created. After merge, run `/onboard` to see what's next."
- Offer the post-merge cleanup steps (delete branch, checkout main, pull)

## Knowledge Base Integration

**Protocol**: Read small files fully (Tier 1). Skip gracefully if missing.
Only write back when something NEW is discovered.

### Read (Tier 1 — on every /pr invocation):
- `knowledge/shared/conventions.md` — correct commit style
- `knowledge/skills/pr.md` — past PR patterns
- `.github/PULL_REQUEST_TEMPLATE.md` — project's own template

### Write back (after PR created):
- Append the PR record to `knowledge/skills/pr.md` (episodic per-skill log):
  ```
  ### {date} — PR #{number}
  **Branch**: {branch}
  **Type**: {bug fix | feature | refactor}
  **Files**: {count}
  **Reviewers**: {auto-assigned from CODEOWNERS or manual}
  **Template used**: {custom | default | conventional}
  ```
- **Durable dual-write for a genuinely new PR/commit convention only** (not routine
  PRs): append it to `shared/conventions.md` AND write the graph node. `knowledge/
  skills/pr.md` is not ingested by `kg-ingest` (only `shared/*.md` is), and a bare
  `kg-write` node is wiped on the next `kg-ingest --rebuild` — so a convention is
  durable + queryable only if it lands in `shared/conventions.md`:
  ```bash
  # only when a non-obvious commit/PR convention was learned this run
  CONV="PR convention: {terse rule}"
  # Heading form (### …) so kg-ingest extracts it as its OWN node (a flat bullet
  # would be absorbed into the previous convention's body and never be queryable).
  printf '\n### %s — %s\n' "$(date +%F)" "$CONV" >> .claude/knowledge/shared/conventions.md 2>/dev/null || true
  KG_WRITE="${CLAUDE_PLUGIN_ROOT}/skills/knowledge-graph/kg-write.sh"   # plugin install: Claude Code substitutes the root at load
  [ -f "$KG_WRITE" ] || KG_WRITE=".claude/skills/knowledge-graph/kg-write.sh"   # symlink install
  [ -x "$KG_WRITE" ] && "$KG_WRITE" convention "$CONV" "pr" 2>/dev/null || true
  ```

## Completion Verification

After the PR is created and before the post-merge workflow, run the completion-verifier gate — **skip this whole section if `--skip-qa` flag is set** (the verifier already ran inside the calling skill, e.g. `/implement` or `/fix`; no Arth Decisions call either, exactly as today).

### Verifier gate — `verifier_pr` (Arth Decisions Phase 1, item 1.1)

If `DECISIONS_MODE_RESOLVED` is `off`, skip this block — today's behaviour: go straight to the spawn below. Otherwise build the five input files (one trivial command per line; contract `skills/_lib/decisions-guard.md` §10; question file `skills/_lib/decisions/verifier.json`). The report is the `/pr` QA gate output — the qa report path from Step 1 when `/qa` wrote one, else the QA gate output saved to a file:

```bash
DECISIONS_DIR=$(mktemp -d)
cp "{qa report path from Step 1, or the saved QA gate output}" "$DECISIONS_DIR/report.txt"
sed -n '/^RESULT:/p' "$DECISIONS_DIR/report.txt" > "$DECISIONS_DIR/results.txt"
printf '%s\n' {every command run this turn, one per argument} > "$DECISIONS_DIR/commands.txt"
git diff --name-only "origin/{default-branch}...HEAD" > "$DECISIONS_DIR/changed.txt"
printf '%s\n' {every command in the CLAUDE.md Test Commands table, one per argument} > "$DECISIONS_DIR/required.txt"
DECISION=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" verifier_pr --mode "$DECISIONS_MODE_RESOLVED" --skill pr --step completion-verification --report "$DECISIONS_DIR/report.txt" --results "$DECISIONS_DIR/results.txt" --commands "$DECISIONS_DIR/commands.txt" --changed "$DECISIONS_DIR/changed.txt" --required "$DECISIONS_DIR/required.txt")
TOKEN="${DECISION%%$'\n'*}"
IDS="${DECISION#*ids=}"
```

`$DECISION` is exactly two lines: `decision=<token>` then `ids=<json qid→decision_id>`. Branch on `$TOKEN` (thresholds live only in the question file: act 0.85 / flag 0.15 per noul):

| `$TOKEN` | Meaning | Action |
|---|---|---|
| `decision=pass` | all five nouls ≥ act | print `COMPLETION CHECK: PASS (decisions, n=5)` — **no spawn**; continue to the post-merge workflow |
| `decision=gaps:<question_id>` | a noul ≤ flag | print `GAPS FOUND (decisions): <statement>` where `<statement>` is that question's `instructions` text from `verifier.json` — **no spawn**; do NOT block, the user decides whether to rerun |
| `decision=spawn` | a noul in the flag band (enforce) | spawn the completion-verifier exactly as below, then back-fill the outcome |
| `decision=shadow` | shadow mode (row logged with today's decision) | spawn exactly as below, then back-fill the outcome |
| `decision=fallback` | wrapper missing / failed / malformed | spawn exactly as below, then back-fill the outcome |
| `decision=off` | mode resolved to off inside the gate | spawn exactly as below; no outcome call (`ids={}`) |

### Spawn (today's path)

Spawn (subagent_type="completion-verifier", model="sonnet"):

```
SKILL_NAME: pr
FEATURE_NAME: {branch-name or pr-title-slug}
PLAN_PATH: .claude/plans/{feature-name}.md (if applicable)
SPEC_PATH: .claude/specs/{feature-name}.md (if applicable)
FAILURE_LOG: .claude/knowledge/shared/completion-failures.jsonl
AUTO_FIX: false
```

Wait for output. Display verbatim — PASS, GAPS FOUND, or INCONCLUSIVE.
Do NOT block on gaps. User decides whether to rerun.

### Outcome back-fill (only when the verifier was spawned and `$IDS` is not `{}`)

Never when `DECISIONS_MODE_RESOLVED` is `off` (the gate did not run, so there is no row). Right after the spawn returns, write the verifier's verdict back to the gate's rows — always the verdict token, never the report text (`PASS` → every noul true; `GAPS FOUND` → the nouls named in the gaps false, the rest true; `INCONCLUSIVE` → nothing written):

```bash
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" outcome verifier_pr --ids "$IDS" --verdict "{PASS|GAPS FOUND|INCONCLUSIVE}"
```

### /calibrate Integration

When `/calibrate` runs, it reads the project's git history and PR configuration.
The /pr skill contributes:
1. **Commit convention detection** → /calibrate writes to project profile
2. **PR template existence** → /calibrate notes in recommendations
3. **Branch protection rules** → /calibrate notes in recommendations
4. **CODEOWNERS rules** → /calibrate notes reviewer patterns

If `/calibrate` hasn't run, /pr does its own discovery and uses what it finds.
If `/calibrate` has run, /pr reads conventions from `project-profile.md` directly.

## Monitor Integration — PR Merge Detection

Instead of waiting for the user to say "merged", register a Monitor watcher that
**automatically detects the PR merge event and resumes the post-merge workflow**
(branch cleanup → checkout main → pull → /onboard).

### How the PR merge loop works

```
[PR created by /pr]
        │
        ▼
[Monitor registers single-fire PR watcher]
        │   (zero tokens while PR is open — waiting for review)
        ▼
[GitHub fires pull_request.closed + merged=true]
        │
        ▼
[/pr agent wakes — Post-Merge Workflow (Step 5+)]
        ├─► Verify issue auto-closed
        ├─► Delete remote + local branch
        ├─► git checkout main && git pull
        └─► Run /onboard for next priorities
```

### Setup: Register the PR merge Monitor

After `gh pr create`, /pr automatically registers a single-fire watcher:
```json
{
  "name": "pr-merge-watcher-{{pr_number}}",
  "description": "Single-fire: wake post-merge workflow when PR #{{pr_number}} is merged",
  "trigger": "webhook",
  "endpoint": "/webhooks/github",
  "filter": "$.action == 'closed' AND $.pull_request.merged == true AND $.pull_request.number == {{pr_number}}",
  "skill": "pr",
  "args": "post-merge {{pr_number}}",
  "fire_once": true
}
```

The `fire_once: true` flag ensures the watcher self-destructs after firing — no
duplicate post-merge runs if the webhook fires multiple times.

**GitHub webhook setup** (one-time per repo):
1. Repository Settings → Webhooks → Add webhook
2. Payload URL: Monitor endpoint
3. Events: `Pull requests` → closed

### Review Activity Handling

The ONE documented place for Arth Decisions' PR-review outcome and comment-size classification
(decisions-selectors Decisions d and g). `/autopilot` Phase 9 references this subsection for its
own PRs instead of restating it; an external PR steward shells out to the same two commands.
If `DECISIONS_MODE_RESOLVED` is `off`, skip this subsection entirely — today's behaviour (the
Post-Merge Workflow above and the harness's own review-comment rules; no Arth Decisions command runs,
no scratch file is written). Contract: `skills/_lib/decisions-guard.md` §11.

**(a) PR closed or merged — `pr_triage` outcome.** Runs once, as step 0 of the Post-Merge
Workflow, however it was triggered (Monitor event or the user saying "merged"). Map the human
review decision to the recognized token — never pass GitHub's raw string:

```bash
REVIEW_DECISION_RAW=$(gh pr view {N} --json reviewDecision --jq '.reviewDecision // ""')
REVIEW_DECISION=$(printf '%s\n' "$REVIEW_DECISION_RAW" | sed -e 's/^APPROVED$/approved/' -e 's/^CHANGES_REQUESTED$/changes_requested/' -e 's/^REVIEW_REQUIRED$/merged_without_review/' -e 's/^$/merged_without_review/')
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" outcome pr_triage --pr {N} --review-decision "$REVIEW_DECISION"
```

`APPROVED` → `approved`, `CHANGES_REQUESTED` → `changes_requested`, null / absent /
`REVIEW_REQUIRED` at merge time → `merged_without_review`. A caller that still holds the ids
in-session (an external steward that ran `/review-pr` itself) may pass them directly instead of
`--pr` — same command, same token:

```bash
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" outcome pr_triage --ids "$PR_TRIAGE_IDS" --review-decision "$REVIEW_DECISION"
```

The decision ids were persisted by
`/review-pr` Step 1 (`pr_triage --pr N`) in `.claude/.decisions-pending-outcomes.jsonl`, one line per
PR; the builder looks the line up by `--pr`, writes the outcome and deletes it, so whichever of
`/pr` or `/autopilot` fires first consumes it and the second call is a no-op. No line for this
PR (reviewed elsewhere, or never through `/review-pr`) → the command prints `outcome={}` and
exits 0. Stale lines (>30 days) are swept by the post-merge-cleanup hook, which never deletes by
PR number — this call runs after that hook.

**(b) Review comment event — `comment_size`.** When a review comment on the PR reaches this
session (a `pull_request_review_comment` Monitor watcher, `/autopilot` Phase 9, or any external
steward), classify it before acting. `AUTHOR_ROLE` is `self` for a comment this session or its
steward posted, `bot` for another automation (`[bot]` login or a known steward), `human`
otherwise; `COMMENT_HUNK` is the anchored diff hunk when the comment is line-anchored (empty
file otherwise):

```bash
DECISIONS_TMP=${DECISIONS_TMP:-$(mktemp -d)}
printf '%s\n' "$COMMENT_BODY" > "$DECISIONS_TMP/comment.txt"
printf '%s\n' "$COMMENT_HUNK" > "$DECISIONS_TMP/comment-hunk.diff"
DECISIONS_OUT=$(bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" comment_size --mode "$DECISIONS_MODE_RESOLVED" --skill pr --step review-activity --comment "$DECISIONS_TMP/comment.txt" --hunk "$DECISIONS_TMP/comment-hunk.diff" --author "$AUTHOR_ROLE")
DECISION=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^decision=//p')
COMMENT_IDS=$(printf '%s\n' "$DECISIONS_OUT" | sed -n 's/^ids=//p')
```

| `decision=` | Action | `--acted` |
|---|---|---|
| `nit` · `small_local` (act band ≥0.8) | implement the change on the PR branch, run the project's quick checks, push, reply with the commit | `pushed` |
| `large_design` | do NOT code; reply with a short proposal (what would change, why, cost) and wait for the human | `replied` |
| `question` | answer from the diff and the PR body — no code change | `replied` |
| `optional_bot_finding` | one-line reply (accepted as optional, or why not) and resolve the thread | `replied` |
| `echo` | skip — never escalate, never reply, regardless of confidence (a steward re-reading its own comment) | `skipped` |
| `uncertain` · `shadow` · `fallback` · `off` | today's steward rules (harness review-comment handling / Phase 9), unchanged | as acted |

Then, unless `COMMENT_IDS` is `{}`, back-fill (shadow exactly as enforce):

```bash
bash "$(echo "${CLAUDE_PLUGIN_ROOT}" | sed 's|^$|.claude|')/skills/_lib/decisions-state.sh" outcome comment_size --ids "$COMMENT_IDS" --acted "$ACTED"
```

`ACTED` ∈ `pushed|replied|skipped`. Off → nothing in (a) or (b) runs.

### Graceful fallback

If Monitor is not configured (`.claude/monitors/pr-merge.json` absent), the existing
manual flow applies: user says "merged" → post-merge workflow runs. No behavior change.

### Cost comparison

| Approach | Tokens spent waiting | Latency after merge |
|----------|---------------------|-------------------|
| Manual: user says "merged" | 0 (human waits) | Human reaction time |
| Monitor: event-driven | 0 tokens while PR open | <1s after merge |

---

## Context Hygiene

After PR creation (and after post-merge cleanup if merge just happened), print this block **verbatim**:

```
─────────────────────────────────────────────
💡 Context tip — a merged PR is the cleanest possible session boundary.

   PR merged + branch deleted?
     Best practice: /clear — previous task is fully closed. Write a one-line
     brief for the next task before opening a new session.

   PR open, waiting for review?
     No action needed yet — low context pressure. Come back after the review.
     If a reviewer requests changes: /clear + "Address review on PR #{pr_number} — {change summary}"
     gives the fix session a cleaner context than continuing this one.

   If something broke after merge (hotfix):
     New session for /fix — don't try to diagnose inline here.
     This session's context is stale relative to what's now on main.
─────────────────────────────────────────────
```

## Cost

Modeled at ~39 units per invocation (when /qa commit mode is chained). From toolkit cost audit (2026-05-06).

**With the `verifier_pr` gate enforced (Arth Decisions Phase 1, item 1.1): ~23 units per invocation — modeled, not measured.** The Sonnet completion-verifier (~7u) is skipped whenever all five nouls clear, and the chained `/qa commit` drops to ~17u once its own gates are enforced; the residual middle-band spawns keep it above the floor. Shadow mode changes nothing (~39u).

**Spawn ladder:**
- 1× /qa commit mode: 2 Haiku + 2 Sonnet = ~28 units
- 1× Sonnet completion-verifier
- Inline: commit + push + PR creation

× 1.1 KB factor (project conventions, CLAUDE.md, commit history).

**Typical flow:** Stage changes → /qa commit → Review results → Create PR. If /qa fails, route to /fix.

Tier weights: Haiku=1, Sonnet=7, Opus=50.
