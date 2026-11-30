---
name: deploy
description: "Deploy to local or staging environments. Reads deployment knowledge from /calibrate. Refuses production — those go through your team's review process. Usage: /deploy <local|staging|preview|testflight-internal|google-play-internal> <service> [--dry-run]"
user-invocable: true
arguments: "<local|staging|preview|testflight-internal|google-play-internal> <service> [--dry-run]"
priority: 50
trigger: "deploy|ship it|make it live|launch|go live|publish|upload to testflight|google play internal|release to staging|deploy staging|deploy local"
---

# Deploy Skill

Deploys to **local** or **staging/preview** environments. Reads from the deployment
knowledge base that `/calibrate` populated. Works with — not around — your CI pipeline.

**Not for production.** Production deployments should go through your team's review
process, not an AI tool. This skill will refuse production deploys and explain why.

**Requires calibrate.** If `/calibrate` hasn't run yet, this skill tells you to run it
first so it can understand your full deployment landscape before attempting anything.

**Non-developer-first**: Plain English at every step. No infrastructure jargon. Every
interaction reads like guidance from a knowledgeable colleague.

---

## Step 1: Read Deployment Knowledge Base

Read in this order (skip gracefully if missing):

1. `.claude/project-profile.md` → `## Deploy Targets` and `## CI Pipeline` sections
2. `.claude/knowledge/shared/deployment.md` → environments, CI pipeline, deploy commands
3. `.claude/knowledge/agents/sre.md` → past deploy incidents, platform patterns
4. `CLAUDE.md` → `## Environments` table, `## Local Dev Services` table

Set these variables from the knowledge base:
- `KNOWN_ENVIRONMENTS`: list of environment names and their types
- `CI_CONFIGURED`: whether a CI pipeline is detected and what it does
- `CALIBRATED`: whether the knowledge base has meaningful deploy data

**If NOT CALIBRATED** (knowledge base missing or empty deploy section):
```
I need to understand your deployment setup before I can deploy.

Run /calibrate first — it takes 2-3 minutes and will:
  • Find all your environments (local, staging, preview)
  • Understand your CI pipeline
  • Detect your deployment platforms (Railway, Vercel, TestFlight, etc.)
  • Ask you about anything it can't auto-detect

After /calibrate runs, /deploy will work automatically.

Ready? Type: /calibrate
```
**STOP** — do not proceed without calibrate data.

---

## Step 2: Parse Arguments

From the argument string:

- `ENV_NAME`: `local` | `staging` | `preview` | `testflight-internal` | `google-play-internal` | `""` (show environment menu)
- `SERVICE`: optional — specific service name for multi-service projects
- `DRY_RUN`: `--dry-run` flag → show what would happen, don't deploy

**If `ENV_NAME` not provided**, show environment menu:
```
Which environment do you want to deploy to?

{list from knowledge base, e.g.:}
  [1] Local — run on your machine (docker-compose + local servers)
  [2] Staging — shared test environment on Railway
  [3] Preview — temporary Vercel preview for this branch
  [4] TestFlight Internal — build + upload to TestFlight (internal testers only)

Type a number or the environment name.
```

---

## Step 3: Production Safety Gate

If `ENV_NAME` is `production`, `prod`, `live`, or any environment marked `type: production`
in the knowledge base:

```
I won't deploy to production — and that's intentional.

Production deployments should go through your team's review process:
  1. Create a PR (or merge one) — /pr
  2. Let CI run tests and checks automatically
  3. Have someone review and approve the changes
  4. Your CI pipeline or platform auto-deploys on merge

This protects your users from accidental changes and makes deployments auditable.

What I CAN help with:
  • Deploy to staging to test your changes → /deploy staging
  • Create and review a PR → /pr
  • Check CI status → /sre ci
  • Monitor staging health → /sre watch
```

**STOP** — do not deploy to production under any circumstances. If the user insists,
repeat the explanation and offer alternatives. Never deploy to production.

---

## Step 4: CI Pipeline Check

Read `CI_CONFIGURED` from the knowledge base.

### If CI handles this environment's deployment:

```
Your CI pipeline handles {ENV_NAME} deployments automatically.

Pipeline: {CI platform — GitHub Actions / GitLab CI / CircleCI / etc.}
Trigger: {push to {branch} / PR merge / manual}
What it does: {runs tests → builds → deploys to {ENV_NAME}}

Current pipeline status:
{check: gh run list --branch {current-branch} --limit 3}

Options:
  [1] Trigger the pipeline now (push current branch)
  [2] Watch the pipeline run — /sre ci
  [3] Deploy directly, bypassing CI (staging only, with confirmation)
  [4] Show me what the pipeline does

What would you like to do?
```

If the user selects **Trigger pipeline**: push current branch and then watch with Monitor.
If the user selects **Bypass CI** (staging only): confirm once, then proceed to Step 6.

### If CI does NOT cover this environment:

Proceed directly to Step 5 (pre-deploy checks) and Step 6 (deploy).

### If CI is configured but not covering deploy (CI runs tests, no deploy step):

```
Your CI pipeline runs tests but doesn't deploy automatically.

Pipeline: {GitHub Actions / etc.}
CI does: runs tests + lint + type-check
CI does NOT: deploy to {ENV_NAME}

I'll deploy directly using {platform CLI}. First let me verify the CI checks pass on
this commit.

{check gh run list for latest status — if failed, warn before proceeding}
```

---

## Step 5: Pre-Deploy Checks

Verify the project is ready to deploy. These are fast checks, not a full test suite.

**Always:**
- [ ] Git working tree clean: `git status --porcelain`
  If not: "You have uncommitted changes. Commit them first or stash them."
- [ ] On correct branch for this environment (from knowledge base)
- [ ] Latest CI run passed (if CI exists): `gh run list --commit $(git rev-parse HEAD) --limit 1`

**Platform-specific verification** (read from knowledge base):
- [ ] Platform CLI installed and authenticated
- [ ] Project linked to the right service/environment
- [ ] Required env vars configured in the target environment

**Report:**
```
Pre-deploy check:
  ✓ Working tree clean
  ✓ On staging branch
  ✓ CI passing (last run: 4 min ago)
  ✓ Railway CLI authenticated (you@email.com)
  ✓ Project linked to "my-app-staging"

Everything looks good. Deploying to staging...
```

**On failure:**
```
Cannot deploy — fix this first:

  ✗ CI is failing on this commit
    Fix: /ci-fix — then retry /deploy staging

  ✗ Railway not authenticated
    Fix: railway login (opens browser) — then retry
```

---

## Step 6: Environment-Specific Deploy

Read the deploy command from the knowledge base `## Deploy Targets` section.
Route to the right sequence based on the platform recorded by calibrate.

### Local Environment

Deploy to the local development environment (start/restart local services).

```
subagent_type: "sre"
model: "sonnet"
prompt: "Start or restart the local development environment.

Read CLAUDE.md ## Local Dev Services table and knowledge base deployment.md.

Steps:
1. Check what services are in the local stack (from CLAUDE.md)
2. Check if services are already running:
   - Docker services: docker compose ps
   - Local processes: check ports from CLAUDE.md
3. Start or restart as appropriate:
   - If docker-compose: docker compose up -d (or down && up if restarting)
   - If native processes: use start commands from CLAUDE.md
4. Run database migrations if any (check CLAUDE.md for migration command)
5. Verify all services healthy:
   - Hit each health endpoint from CLAUDE.md
   - Check database connection
6. For mobile: start iOS Simulator or Android emulator if configured

Report: which services started, which ports they're on, any errors."
```

**Output to user:**
```
Your local environment is running!

  Frontend: http://localhost:3000
  Backend API: http://localhost:8000
  Database: postgres on localhost:5432

Everything is healthy. You can start testing locally.
```

### Staging Environment (Platform-Routed)

Read `platform` from knowledge base `## Deploy Targets` for this environment.
Spawn SRE agent with platform-specific prompt:

**Railway:**
```
subagent_type: "sre"
model: "sonnet"
prompt: "Deploy to Railway staging environment.

Knowledge base context:
{paste Deploy Targets section for staging}

Steps:
1. Confirm Railway CLI authenticated: railway whoami
2. Run: railway up --environment staging (or the environment name from knowledge base)
3. Stream status: railway status --json
4. Wait for ACTIVE status (max 5 min)
5. Hit health endpoint from knowledge base to confirm healthy

Return: {status, url, duration_seconds, error}"
```

**Vercel:**
```
subagent_type: "sre"
model: "sonnet"
prompt: "Deploy Vercel preview/staging.

Knowledge base context:
{paste Deploy Targets section}

For staging/preview: vercel deploy (creates branch preview URL, not production)
Wait for 'Ready' status, capture URL.
Hit health endpoint if known.

Return: {status, url, duration_seconds, error}"
```

**Fly.io:**
```
subagent_type: "sre"
model: "sonnet"
prompt: "Deploy to Fly.io staging.

Knowledge base context:
{paste Deploy Targets section}

Steps: flyctl deploy --config fly.staging.toml (or fly.toml if single config)
Wait for completion, check: flyctl status --app {staging-app-name}
Hit health endpoint.

Return: {status, url, duration_seconds, error}"
```

**Netlify (preview):**
```
subagent_type: "sre"
model: "sonnet"
prompt: "Deploy Netlify preview (draft URL, not production).

netlify deploy --dir={build_dir} (no --prod flag — creates draft/preview URL)
Capture preview URL from output.
Verify URL accessible.

Return: {status, preview_url, duration_seconds, error}"
```

**Cloudflare Pages (preview):**
```
subagent_type: "sre"
model: "sonnet"
prompt: "Deploy Cloudflare Pages preview.

wrangler pages deploy {build_dir} --branch {current_branch}
(Preview deploy — not production publish)
Capture preview URL.

Return: {status, preview_url, duration_seconds, error}"
```

**GitHub Pages (staging branch):**
```
subagent_type: "sre"
model: "sonnet"
prompt: "Push to staging branch to trigger GitHub Pages deploy.

Push current branch to the staging branch configured in knowledge base.
Watch GitHub Actions: gh run watch --exit-status
Capture Pages URL: gh api repos/{owner}/{repo}/pages

Return: {status, url, duration_seconds, error}"
```

**Render:**
```
subagent_type: "sre"
model: "sonnet"
prompt: "Trigger Render staging deploy.

Render auto-deploys on push. Check if already deploying via Render API (RENDER_API_KEY).
If deploy hook configured: curl -X POST {deploy_hook_url}
Monitor status via Render API until LIVE.

Return: {status, url, duration_seconds, error}"
```

### Mobile — Internal Testing Tracks

**TestFlight Internal (via Expo EAS):**
```
subagent_type: "sre"
model: "sonnet"
prompt: "Upload iOS build to TestFlight internal testing via Expo EAS.

Knowledge base context:
{paste Deploy Targets section for testflight}

Steps:
1. Confirm EAS authenticated: eas whoami
2. Build for iOS internal: eas build --platform ios --profile preview --non-interactive
   (Use 'preview' or 'staging' profile from eas.json, NOT 'production')
3. Submit to TestFlight: eas submit --platform ios --latest
4. Report: build number, estimated TestFlight processing time (~15 min)

Note to user: internal testing track only — testers you've already added.
This does NOT submit for App Store review.

Return: {status, build_number, processing_eta, error}"
```

**TestFlight Internal (via fastlane):**
```
subagent_type: "sre"
model: "sonnet"
prompt: "Upload iOS build to TestFlight internal testing via fastlane.

Knowledge base context:
{paste Deploy Targets section}

Steps:
1. Confirm fastlane configured and credentials available
2. Increment build number: agvtool next-version -all
3. fastlane pilot upload --skip_submission true --skip_waiting_for_build_processing true
   (internal testing only — no external tester submission)
4. Report: build number, TestFlight link

Return: {status, build_number, error}"
```

**Google Play Internal Testing (via Expo EAS):**
```
subagent_type: "sre"
model: "sonnet"
prompt: "Upload Android build to Google Play internal testing track via Expo EAS.

Steps:
1. eas build --platform android --profile preview --non-interactive
2. eas submit --platform android --latest (submits to internal track)

Internal track = only specific testers you've already added in Play Console.
Does NOT publish to any public track.

Return: {status, version_code, track: internal, error}"
```

**Google Play Internal Testing (via fastlane):**
```
subagent_type: "sre"
model: "sonnet"
prompt: "Upload Android build to Google Play internal testing track.

Steps:
1. ./gradlew bundleRelease
2. fastlane supply --track internal (internal track only)

Return: {status, version_code, track: internal, error}"
```

---

## Step 7: Monitor CI Pipeline (if triggered)

If the deploy was triggered via CI pipeline (Step 4), register a Monitor watcher:

```json
{
  "name": "deploy-staging-watcher",
  "description": "Wake on staging deploy completion to verify health",
  "trigger": "webhook",
  "endpoint": "/webhooks/deploy-status",
  "filter": "$.environment == 'staging' AND ($.status == 'SUCCESS' OR $.status == 'FAILED')",
  "skill": "deploy",
  "args": "staging --verify-only"
}
```

While waiting:
```
Your changes are going through the CI pipeline now.

  Pipeline: GitHub Actions → "Deploy to Staging"
  I'm watching for it to complete — I'll let you know when staging is updated.

  You can also check manually: /sre ci
```

---

## Step 8: Post-Deploy Verification

After deploy completes (direct or CI), verify:

1. **Health check** (web/backend): hit health endpoint from knowledge base, retry 3× with 15s backoff
2. **Mobile**: report build number + processing time estimate + link to TestFlight/Play Console
3. **Smoke test** (if smoke test commands in knowledge base): run them

**Write back to knowledge base** after every deploy:
```
Append to .claude/knowledge/shared/deployment.md:
### {date} — /deploy {ENV_NAME}
Platform: {platform}
Duration: {n}s
Status: success|failed
URL: {url}
Notes: {any discoveries or issues}
```

---

## Step 9: Non-Developer Output

### Success (web/backend):
```
{Project} is now on staging!

  URL: {staging URL}
  Status: Healthy ✓
  Time: {n}s

Your team can test at that link. Changes are NOT live to real users yet
— that happens when your PR is reviewed and merged.

What's next?
  [1] Share this link — /share
  [2] Check all services — /sre status
  [3] Watch for issues — /sre watch
  [4] Create a PR when ready — /pr
```

### Success (TestFlight internal):
```
Build {build_number} is uploading to TestFlight!

  Track: Internal testing only
  Testers: only people you've already added in App Store Connect
  Processing time: ~15 minutes, then testers get an email

This is NOT on the App Store and is NOT visible to the public.

What's next?
  [1] Check TestFlight status — App Store Connect → TestFlight
  [2] Add more testers — go to App Store Connect
```

### Success (Google Play internal):
```
Version {version_code} is on Google Play Internal Testing!

  Track: Internal — only testers you've specifically added
  Available: immediately after Google processes it (~a few minutes)

This is NOT on the public Play Store.
```

### Production refusal:
```
I won't deploy to production — and that's intentional.

Production deployments should go through your team's review process so that:
  • Changes are tested in staging first
  • Someone reviews the code
  • There's an audit trail

What I can do instead:
  • Test in staging: /deploy staging
  • Create a PR for review: /pr
  • Check CI status: /sre ci
```

### Not calibrated:
```
Run /calibrate first so I understand your deployment setup.

/calibrate will:
  • Find your environments (local, staging, preview)
  • Understand your CI pipeline
  • Detect your platforms (Railway, Vercel, TestFlight, etc.)
  • Ask about anything it can't detect

Type: /calibrate
```

---

## Knowledge Base Integration

### Reads (every /deploy invocation):
- **Primary**: `.claude/knowledge/shared/deployment.md` (calibrate's findings)
- **Secondary**: `.claude/project-profile.md` → `## Deploy Targets`, `## CI Pipeline`
- **Context**: `.claude/knowledge/agents/sre.md` (past incidents)
- **Context**: `CLAUDE.md` (environments, local services)

### Writes (after every deploy):
- Append to `.claude/knowledge/shared/deployment.md`: deploy log entry
- Append to `.claude/knowledge/agents/sre.md`: if new platform patterns discovered

### What /deploy NEVER does:
- Re-discover infrastructure (that's calibrate's job)
- Ask the user what their stack is (read from KB)
- Deploy to production (refused unconditionally)
- Modify CLAUDE.md or project-profile.md (read-only for /deploy)

---

## Claude Code Routines — Auto-Deploy Setup

After a successful staging deploy, offer to set up a **Claude Code Routine** for
automated future deploys. Routines run in Anthropic's cloud infrastructure — they
don't require your laptop to be open.

### When to offer (after successful staging deploy):

```
Staging is live! 

Want me to set up auto-deploy so this happens automatically?

I can create a Routine that deploys to staging whenever a PR merges to develop.
No more manual deploys — it just happens, even when you're not at your computer.

[1] Yes, set up auto-deploy to staging on PR merge
[2] Yes, set up auto-deploy on push to develop branch
[3] No thanks, I'll deploy manually

(Routines run in Anthropic's cloud — your laptop doesn't need to be open.)
```

### If user selects yes — create the Routine:

Read the user's preferred trigger, then use the `/schedule` skill (which wraps
the Claude Code Routines API) to create a cloud-hosted auto-deploy routine:

**Example: PR merged to develop → deploy to staging**
```
Use /schedule to create:

name: "Auto-deploy to staging"
trigger: github.pull_request.closed (merged=true, base=develop)
action: /deploy staging
platform: {from knowledge base}

This creates a Routine in Anthropic's cloud that:
  1. Watches GitHub for PRs merged to develop
  2. When one merges, runs /deploy staging automatically
  3. Verifies health after deploy
  4. Notifies via Discord if deploy fails
```

**Example: Push to main → deploy to preview**
```
name: "Preview on push to main"
trigger: github.push (branch=main)
action: /deploy preview
```

**Example: Tag created → deploy to staging for QA sign-off**
```
name: "Stage on release tag"
trigger: github.create (ref_type=tag, ref_pattern=v*.*.*)
action: /deploy staging
```

### Trigger Map (GitHub events → Deploy actions):

| GitHub Event | Suggested Deploy Action |
|-------------|------------------------|
| PR merged to develop/staging | `/deploy staging` |
| PR merged to main | `/deploy preview` (never production) |
| Push to develop branch | `/deploy staging` |
| Push to staging branch | `/deploy staging` |
| Release tag created (v*.*.*) | `/deploy staging` (for QA sign-off) |
| PR opened (preview builds) | `/deploy preview` (Vercel/Netlify preview URL) |

### Integration with /schedule:

When the user approves, call the `/schedule` skill which creates the Claude Code
Routine in Anthropic's cloud infrastructure:

```
Spawn /schedule with:
  - Routine name: "Auto-deploy {ENV} on {trigger}"
  - Trigger: {GitHub event from user's choice}
  - Action: /deploy {ENV}
  - Context: deployment knowledge base (so the routine knows the platform)
  - Notification: Discord on failure (if discord-ops configured)
```

After creation:
```
Auto-deploy routine created!

  Name: "Auto-deploy to staging on PR merge"
  Trigger: When a PR merges to develop
  Action: /deploy staging → health check → Discord alert if fails
  Hosted: Anthropic's cloud (runs even when your laptop is off)

From now on, just merge your PR — staging updates automatically.

To manage this routine: /schedule list
To remove it: /schedule delete "Auto-deploy to staging on PR merge"
```

### Write routine info to knowledge base:

After creating a routine, update `.claude/knowledge/shared/deployment.md`:
```
## Automated Routines
| Routine | Trigger | Action | Created |
|---------|---------|--------|---------|
| Auto-deploy to staging | PR merged to develop | /deploy staging | {date} |
```

## Integration with Other Skills

| Skill | How /deploy data helps it |
|-------|--------------------------|
| `/sre` | Reads same deployment.md — knows all environments, can check health of each |
| `/ci-fix` | Reads CI pipeline info — knows which platform to check, which workflow to fix |
| `/planning` | Reads deploy targets — can tell planner "we deploy to Railway, design accordingly" |
| `/pr` | After PR, can suggest "deploy to staging? /deploy staging" |
| `/qa staging` | Knows staging URL from deployment.md — can run health checks automatically |

---

## Error Escalation

| Situation | Action |
|-----------|--------|
| Not calibrated | Hard stop — guide to /calibrate |
| Production requested | Hard stop — explain, offer alternatives |
| Platform CLI not installed | Guide installation (one-liner) |
| Not authenticated | Guide auth flow for that platform |
| CI failing | Route to /ci-fix |
| Deploy succeeded but health check failed | Spawn /sre debug |
| 3 consecutive deploy failures | Route to /incident |

## Cost

~25-40 units per invocation (environment-dependent).

**Spawn ladder:** 1 Sonnet SRE agent per environment deployment (Railway / Vercel / Fly / Netlify / Cloudflare / GitHub Pages / Render / mobile).
**Optional:** Monitor watcher registration (0 cost, async).

× 1 turn factor (single deploy phase) × 1.2 KB factor.

Local deploy variant (`/deploy local`) is ~5 units (no spawn for monitoring).

Tier weights: Haiku=1, Sonnet=7, Opus=50.
