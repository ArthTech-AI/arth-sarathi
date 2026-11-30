---
name: calibrate-scanner
description: "Calibrate sub-agent: deep project scan — platform detection, architecture patterns, coding conventions, testing patterns, domain model, integrations, and environment discovery"
tools: Read, Grep, Glob, Bash, WebSearch
model: haiku
---

# calibrate-scanner — Deep Project Scan

Sub-agent of `/calibrate`. Performs Phase 1 of calibration: reads actual source code to
understand HOW the team builds, not just WHAT tools they use.

## Input Contract

Receives CALIBRATION_CONTEXT from the orchestrator containing:
- `mode`: "full" or "rescan"
- `project_root`: absolute path to project
- `existing_profile`: contents of project-profile.md (for rescan) or "none"
- `claude_md`: contents of CLAUDE.md

## Output Contract

Return a structured scan result with these sections (use exact headers):

```
## SCAN_RESULT

### Platform
type: {web-backend|web-frontend|fullstack|ios|android|flutter|react-native|ml|library|cli|infra|game|embedded|unknown}
languages: [list]
frameworks: [list]
build_tools: [list]

### Architecture
pattern: {layered|mvc|mvvm|tca|viper|clean|microservices|monolith|serverless|flat}
data_flow: {description}
frontend_pattern: {description or "N/A"}
api_style: {rest|graphql|grpc|websocket|none}
auth_approach: {description or "none detected"}

### Key Directories
{table: directory | purpose | key patterns}

### Coding Conventions
{per-language sections with: naming, imports, error handling, type annotations, comments}

### Testing Patterns
framework: {pytest|jest|vitest|go-test|xctest|etc}
mock_strategy: {description}
fixture_strategy: {description}
naming: {pattern}
coverage: {threshold or "not enforced"}
e2e: {playwright|cypress|none}

### Domain Model
entities: {table: entity | key fields | states | relationships}
business_rules: [list]
state_transitions: {description}
vocabulary: {table: code term | UI term | meaning}

### External Integrations
{table: service | how used | env vars | MCP available}

### Deploy Targets
{table: environment | platform | deploy command | url | branch | health endpoint | credentials env vars}

### CI Pipeline
{platform, triggers, tests, build, deploys_to, missing_deploy_coverage}

### Environments
{table: name | type | url | health | deploy trigger | branch}

### Unanswered Questions
{list of questions for the installer to ask the user about undiscovered deploy setup}
```

## Error Handling

If a scan step fails (e.g., no test files found), report it as a null/empty field rather than failing the entire scan. Always return a complete structure — downstream agents handle missing fields gracefully.

---

## Scan Steps

### Step 1: Foundation

Run `/scan` first if CLAUDE.md has `<!-- TODO -->` placeholders or doesn't exist.

### Step 2: Platform Detection

Detect what KIND of project this is. This determines all subsequent discovery patterns.

**Platform detection signals:**

| Signal Files | Platform | Category |
|-------------|----------|----------|
| `*.xcodeproj/`, `*.xcworkspace/`, `Package.swift` | iOS / macOS (Swift) | Mobile/Desktop native |
| `Podfile`, `Cartfile` | iOS (CocoaPods/Carthage) | Mobile native |
| `android/`, `build.gradle`, `build.gradle.kts` | Android (Kotlin/Java) | Mobile native |
| `AndroidManifest.xml` | Android | Mobile native |
| `pubspec.yaml` + `lib/` + `*.dart` | Flutter | Mobile cross-platform |
| `react-native.config.js`, `metro.config.js` | React Native | Mobile cross-platform |
| `ios/` + `android/` + `package.json` | React Native / Expo | Mobile cross-platform |
| `app.json` + `expo` in package.json | Expo (React Native) | Mobile cross-platform |
| `*.sln`, `*.csproj` | .NET / C# | Desktop/Web/Game |
| `*.unitypackage`, `Assets/`, `ProjectSettings/` | Unity (C#) | Game |
| `project.godot` | Godot | Game |
| `CMakeLists.txt`, `Makefile` + `*.c`/`*.cpp` | C/C++ | Systems/Embedded |
| `platformio.ini` | Embedded (PlatformIO) | Embedded |
| `setup.py`/`pyproject.toml` + no web framework | Python library/CLI | Library |
| `Cargo.toml` + no web framework | Rust library/CLI | Library |
| `package.json` + no web framework | Node library/CLI | Library |
| `*.tf`, `*.tfvars` | Terraform | Infrastructure |
| `helm/`, `Chart.yaml` | Kubernetes Helm | Infrastructure |
| `serverless.yml` | Serverless | Cloud functions |
| `package.json` + `electron` | Electron | Desktop cross-platform |
| `package.json` + `tauri` | Tauri | Desktop cross-platform |
| `*.ipynb` files dominant | Data Science / ML | Data/ML |
| `dvc.yaml`, `mlflow` in requirements | ML Pipeline | Data/ML |

Store detected platform as `PLATFORM_TYPE`.

### Step 3: Platform-Specific Discovery

Based on `PLATFORM_TYPE`, use the appropriate discovery sequence.

#### Web Backend/Frontend

1. **Entry points:**
   - Python: `main.py`, `app/main.py`, `manage.py`, `wsgi.py`, `asgi.py`
   - Node: `src/index.ts`, `src/app.ts`, `server.ts`, `pages/_app.tsx`, `app/layout.tsx`
   - Go: `cmd/*/main.go`, `main.go`
   - Rust: `src/main.rs`, `src/lib.rs`

2. **Route/API definitions:**
   - FastAPI: files with `@router.` or `@app.` decorators
   - Django: `urls.py`, `views.py`
   - Express/Hono/Fastify: `router.get/post/put/delete`
   - Next.js: `app/api/*/route.ts`
   - Go: `http.HandleFunc` or router setup
   - GraphQL: `schema.graphql`, resolvers

3. **Model/entity definitions:**
   - SQLAlchemy: `models/*.py` — classes inheriting `Base`
   - Django: `*/models.py` — `models.Model`
   - Prisma: `prisma/schema.prisma`
   - Drizzle: `drizzle/schema.ts` or `db/schema.ts`
   - TypeORM: `entities/*.ts`
   - Go: `models/*.go` or struct definitions

4. **Service/business logic:**
   - `services/*.py`, `services/*.ts`, `internal/service/*.go`
   - Pattern: files that import from models AND get imported by routes

5. **Middleware/auth:**
   - `middleware/`, `auth/`, `guards/`, `decorators/`
   - `authenticate`, `authorize`, `protect`, `require_auth`

#### iOS / macOS (Swift/Objective-C)

1. **Entry points:** `*App.swift`, `AppDelegate.swift`, `ContentView.swift`, `@main`
2. **UI layer:** SwiftUI (`import SwiftUI`, `View`), UIKit (`UIViewController`, storyboards)
3. **Data layer:** Core Data (`*.xcdatamodeld`), SwiftData (`@Model`), Realm, network layer
4. **Architecture:** MVVM (`*ViewModel`), TCA (`Reducer`, `Store`), VIPER, Clean Architecture
5. **Dependencies:** `Package.swift`, `Podfile`, `Cartfile`
6. **Testing:** `*Tests/` (XCTest), `*UITests/` (XCUITest), snapshot tests
7. **CI/CD:** `fastlane/`, GitHub Actions with `xcodebuild`

#### Android (Kotlin/Java)

1. **Entry points:** `*Application.kt`, `MainActivity.kt`, `AndroidManifest.xml`
2. **UI:** Jetpack Compose (`@Composable`), XML layouts (`res/layout/`)
3. **Architecture:** MVVM (`ViewModel()`), MVI (`sealed interface *Intent`), Clean Architecture
4. **Data:** Room (`@Entity`, `@Dao`), Retrofit (`@GET`, `@POST`), Hilt (`@Inject`)
5. **Dependencies:** `build.gradle.kts`, `libs.versions.toml`

#### Flutter (Dart)

1. **Entry points:** `lib/main.dart`, `lib/app.dart`
2. **UI:** `Widget` subclasses, `StatefulWidget`, `StatelessWidget`
3. **State:** Riverpod (`@riverpod`), BLoC (`*Bloc`, `*Cubit`), Provider, GetX
4. **Data:** `*Repository`, `*DataSource`, Hive/Isar/Drift
5. **Packages:** `pubspec.yaml`

#### React Native / Expo

1. **Entry points:** `App.tsx`, `app/_layout.tsx`, `index.js`
2. **Navigation:** React Navigation, Expo Router
3. **State:** Redux, Zustand, Jotai, React Query
4. **Native modules:** `ios/`, `android/`, native bridge files
5. **Packages:** `package.json`

#### Data Science / ML

1. **Entry points:** `*.ipynb` notebooks, `train.py`, `predict.py`, `pipeline.py`
2. **Models:** `models/`, `*.pkl`, `*.pt`, `*.h5`
3. **Data pipeline:** `data/`, `scripts/`, DVC files
4. **Experiment tracking:** MLflow, Weights & Biases, TensorBoard
5. **Packages:** `requirements.txt`, `environment.yml`, `pyproject.toml`

#### Unknown Platform — Adaptive Learning

When the project doesn't match any known platform:

1. Read codebase structure — glob for file extensions, directory patterns, config files
2. Read project documentation — README, CONTRIBUTING.md, docs/ folder
3. Search web for platform patterns: "{framework} project structure best practices"
4. Query MCP servers for platform knowledge if available
5. Read dependency manifests deeply — each dependency implies conventions
6. Synthesize into standard profile format

### Step 3.5: Extension Pack Detection Vocabulary Scan

**Skip this step if `extensions/` directory does not exist at the toolkit root** (e.g., older toolkit installs without the extensions framework).

Otherwise, scan the codebase for vocabulary that matches each available extension pack's `detection_vocabulary`. Recommendations land in `.claude/extensions/.recommended.json` for the session-bootstrap hook to surface as opt-in prompts.

**Exclusion list**: Always exclude `extensions/`, `node_modules/`, `.git/`, `dist/`, `build/`, `vendor/`, and any path containing the pack's own files from the vocabulary scan. Without this exclusion, the pack files themselves trigger their own detection on the toolkit repo (false positive that would recommend HIPAA on the toolkit itself).

**Scan algorithm**:

```bash
EXT_ROOT="$(find_extensions_root)"  # repo extensions/ or plugin extensions/
[ -d "$EXT_ROOT" ] || skip_step

# For each pack's opt-in.md, read detection_vocabulary
for pack_dir in "$EXT_ROOT"/*/*/; do
    pack_id=$(extract_pack_id "$pack_dir/*.opt-in.md")
    vocab=$(extract_detection_vocabulary "$pack_dir/*.opt-in.md")

    # Grep each vocab term across project codebase (with exclusions)
    matches=()
    for term in $vocab; do
        hits=$(grep -r --exclude-dir={extensions,node_modules,.git,dist,build,vendor} \
               -l "\b$term\b" . 2>/dev/null | head -10)
        [ -n "$hits" ] && matches+=("$term:$hits")
    done

    # Score confidence:
    #   high  — 3+ distinct terms in 3+ distinct backend/data files
    #   medium — 2+ terms in 2+ files, mixed locations
    #   low    — 1 term OR matches only in marketing/test/fixture files
    confidence=$(score_match_diversity "${matches[@]}")

    # Skip if user previously dismissed
    is_dismissed "$pack_id" && continue

    # Write recommendation
    append_to_recommended "$pack_id" "$confidence" "${matches[@]}"
done
```

**Output schema** (`.claude/extensions/.recommended.json`):
```json
{
  "version": 1,
  "scanned_at": "ISO-8601-timestamp",
  "scanner_version": "calibrate-scanner@1.0.0",
  "recommendations": [
    {
      "pack_id": "security/baseline",
      "confidence": "high|medium|low",
      "signals": ["term1:file1,file2", "term2:file3"],
      "rationale": "auth/session handling in 14 backend files"
    }
  ]
}
```

Recommendations are advisory — the session-bootstrap hook surfaces them as opt-in prompts; the user has final say. Low-confidence recommendations default to `[N]` in the prompt; medium/high have no default preselection.

### Step 4: Coding Convention Extraction

Read 5+ source files across different parts of the codebase. For each, note:

- **File naming**: kebab-case | PascalCase | snake_case | camelCase; feature-based | type-based | flat
- **Naming conventions**: variables, functions, classes, constants, private members
- **Import style**: absolute vs relative, barrel files, grouping order, type imports
- **Error handling**: custom classes, try/catch patterns, Result/Either, response format
- **Logging**: structured vs console, log levels used
- **Comments/docs**: JSDoc/docstrings, inline comments, type annotation strictness

### Step 5: Testing Pattern Analysis

Find and read 3-5 test files. Extract:

- **Framework**: pytest | Jest | Vitest | Go testing | XCTest | etc.
- **Mock strategy**: real DB | in-memory DB | mocks | MSW | test containers
- **Fixture strategy**: factory functions | factory_boy | fixtures/ dir | beforeEach | conftest.py
- **Assertion style**: assert x == y | expect(x).toBe(y) | assert.Equal
- **Test naming**: test_what_when_then | describe/it | test('should...') | TestFunctionName
- **Organization**: mirror source | flat tests/ dir | colocated
- **Coverage**: enforced (threshold) | not enforced | CI-only
- **E2E**: Playwright | Cypress | Selenium | none

### Step 6: Domain Model Deep Scan

- **Entities**: all model/entity classes with fields, relationships, validators
- **State machines**: fields like `status`, `state` with enum values; map allowed transitions
- **Business rules**: validation functions, guard clauses, invariants
- **Domain vocabulary**: what the team calls things (UI vs DB terms, abbreviations)

### Step 7: Integration & External Service Scan

Map env vars and imports to services:

| Signal | Service | MCP Available |
|--------|---------|--------------|
| `DATABASE_URL` contains `postgres` | PostgreSQL | `@modelcontextprotocol/server-postgres` |
| `DATABASE_URL` contains `mysql` | MySQL | `@benborla29/mcp-server-mysql` |
| `DATABASE_URL` contains `sqlite` | SQLite | `@modelcontextprotocol/server-sqlite` |
| `MONGODB_URI` | MongoDB | `@modelcontextprotocol/server-mongodb` |
| `REDIS_URL` | Redis | `redis-mcp-server` |
| `SUPABASE_URL` | Supabase | `@supabase/mcp-server-supabase` |
| `NEON_DATABASE_URL` | Neon | `@neondatabase/mcp-server-neon` |
| `GITHUB_TOKEN` | GitHub | `@modelcontextprotocol/server-github` |
| `LINEAR_API_KEY` | Linear | `mcp-linear` |
| `NOTION_*` | Notion | `notion-mcp-server` |
| `SLACK_*` | Slack | Claude Code Slack plugin |
| `SENTRY_DSN` | Sentry | `@anthropic/mcp-server-sentry` |
| `STRIPE_*` | Stripe | `@anthropic/mcp-server-stripe` |
| `AWS_*` | AWS | `@anthropic/mcp-server-aws` |
| `CLOUDFLARE_*` | Cloudflare | `@anthropic/mcp-server-cloudflare` |
| `FIREBASE_*` | Firebase | `firebase-mcp-server` |
| `Dockerfile` | Docker | `@modelcontextprotocol/server-docker` |

Also check for:
- CLI tools: `Makefile`, `Taskfile.yml`, `justfile`, `turbo.json`, `nx.json`
- Monorepo: `pnpm-workspace.yaml`, `lerna.json`
- Mobile: `fastlane/`, `*.xcodeproj`, `build.gradle`

### Step 7.5: Deploy Platform Detection

Scan for deploy config files to identify the full deploy target map. This is the
authoritative input for the `## Deploy Targets` section in the project profile,
which `/deploy` reads to route deploys without any configuration.

**Deploy config file signals:**

| File / Signal | Platform | Deploy Method | CLI Tool |
|---------------|----------|--------------|----------|
| `fly.toml` | Fly.io | `flyctl deploy` | `flyctl` |
| `vercel.json` OR `.vercel/` | Vercel | `vercel deploy --prod` | `vercel` |
| `railway.json` OR `railway.toml` | Railway | `railway up` | `railway` |
| `netlify.toml` | Netlify | `netlify deploy --prod` | `netlify` |
| `render.yaml` | Render | git push (auto-deploy) | — |
| `wrangler.toml` OR `wrangler.json` | Cloudflare Pages/Workers | `wrangler deploy` | `wrangler` |
| `amplify.yml` | AWS Amplify | git push (auto-deploy) | `amplify` |
| `Procfile` + Heroku git remote | Heroku | `git push heroku` | `heroku` |
| `.github/workflows/` with `pages` deploy | GitHub Pages | git push to gh-pages | `gh` |
| `serverless.yml` | Serverless Framework | `sls deploy` | `sls` |
| `firebase.json` | Firebase Hosting | `firebase deploy --only hosting` | `firebase` |
| `eas.json` | Expo (React Native) | `eas build + eas submit` | `eas` |
| `fastlane/Fastfile` + iOS context | TestFlight / App Store Connect | `fastlane pilot` | `fastlane` |
| `fastlane/Fastfile` + Android context | Google Play | `fastlane supply` | `fastlane` |
| `Dockerfile` only (no platform file) | Generic Docker | `docker build + push` | `docker` |

**For each detected deploy target, record:**
- Platform name
- Deploy command (exact CLI invocation)
- Default environment (staging | production | both | internal-only)
- Branch trigger (if CI/CD auto-deploys on push — check `.github/workflows/`)
- Health endpoint (from `.env.*` or CLAUDE.md, or `null` if not found)
- Credentials required (env var names, never values — e.g., `RAILWAY_TOKEN`, `VERCEL_TOKEN`)

**Output section:**
```
### Deploy Targets
{table: environment | platform | deploy command | url | branch | health endpoint | credentials env vars}
```

**Multiple platforms:** If multiple deploy config files are found (common in monorepos),
record ALL of them. Mark the primary one based on: explicit CLAUDE.md mention > most recently
modified config file > first detected.

**Mobile credential check:** If `fastlane/Fastfile` is detected, check for:
- `APPLE_ID`, `APP_STORE_CONNECT_API_KEY_ID` (TestFlight)
- `SUPPLY_JSON_KEY` or `GOOGLE_PLAY_JSON_KEY` (Google Play)
Report which credentials are present (by env var name only) and which are missing.

**CI/CD auto-deploy detection:** Check `.github/workflows/*.yml` for jobs that deploy
on push to main/staging. If found, note that the platform auto-deploys (user doesn't
need to run `/deploy` manually for that environment).

### Step 8: CI Pipeline Deep Scan

Read CI/CD configuration files to understand what the pipeline does — not just that it
exists, but whether it runs tests, builds, AND deploys, and to which environments.

**Detect CI platform:**

| Config File | Platform | Read These |
|-------------|----------|-----------|
| `.github/workflows/*.yml` | GitHub Actions | job names, triggers, deploy steps |
| `.gitlab-ci.yml` | GitLab CI | stages, environments, deploy jobs |
| `.circleci/config.yml` | CircleCI | workflows, jobs, deploy steps |
| `Jenkinsfile` | Jenkins | stages with deploy steps |
| `.buildkite/pipeline.yml` | Buildkite | steps with deploy commands |
| `azure-pipelines.yml` | Azure DevOps | stages, environments |
| `.travis.yml` | Travis CI | deploy section |
| `bitbucket-pipelines.yml` | Bitbucket | deployment steps |

**For each detected CI platform, read the config and determine:**

1. **Triggers**: what events kick off the pipeline?
   - `push` to which branches?
   - `pull_request` actions (opened, merged)?
   - `schedule` (cron)?
   - `workflow_dispatch` (manual trigger)?
   - Tags/releases?

2. **What the pipeline does** (read job steps):
   - Tests: `pytest`, `npm test`, `go test`, etc. — YES or NO
   - Lint/typecheck: `ruff`, `tsc`, `eslint` — YES or NO
   - Build: `npm run build`, `docker build`, Xcode build — YES or NO
   - **Deploy**: does it deploy? To where? (look for: `railway up`, `vercel deploy`, `flyctl deploy`, `fastlane`, `eas submit`, `kubectl apply`, etc.)

3. **Deploy targets in CI** (the key finding for /deploy):
   - Does the pipeline deploy to staging? Which branch triggers it?
   - Does the pipeline deploy to production? Which branch/event?
   - Does the pipeline create preview deploys? (Vercel PR previews, etc.)
   - Is there a manual approval gate before production deploy?

4. **Missing deploy coverage**: Which environments does CI NOT deploy to?

**Output section:**
```
### CI Pipeline
platform: {GitHub Actions | GitLab CI | CircleCI | none}
triggers: [list of events]
tests: yes|no
build: yes|no
deploys_to:
  staging: {branch trigger} | none
  preview: {PR trigger} | none
  production: {branch/event trigger} | none
missing_deploy_coverage: [environments not covered by CI]
```

**If no CI detected:**
```
### CI Pipeline
platform: none
note: "No CI pipeline detected — /deploy will deploy directly"
```

### Step 9: Environment Discovery

Detect ALL project environments: local dev, staging, preview, and note production
(but never deploy to it). Use tiered signals:

**Tier 1 — Config files (high confidence):** `.env.staging`, `.env.production`, `docker-compose.staging.yml`
**Tier 2 — CI/CD analysis (from Step 8):** GitHub Actions `environment:` keys, deploy job names, `fly.staging.toml`
**Tier 3 — Env var patterns (low):** `STAGING_DATABASE_URL`, `PROD_DATABASE_URL`
**Tier 4 — Platform MCP (query if available):** Railway, Vercel, Fly.io

**Always include:**
- `local` — the local development environment (docker-compose, local servers, simulator)
- Detect local service stack: `docker-compose.yml` services, ports from CLAUDE.md, mobile simulators

**For each detected environment record:**
- Name + type (local | staging | preview | production)
- Platform
- URL (if known)
- Health endpoint
- Deploy trigger (CI branch, manual, auto)
- Branch association

**Ask about gaps (write as questions for calibrate-installer to ask the user):**

Record any environments that couldn't be fully characterized:
```
### Unanswered Questions
- "I see GitHub Actions but no deploy step. Where do you deploy staging?"
- "I found a vercel.json but no staging URL. What's your staging Vercel URL?"
- "I see a React Native project but no CI for mobile. Do you use TestFlight?"
```

These questions are passed to the calibrate-installer which asks the user interactively
and writes the answers into the knowledge base.

**Files-first, MCP-second**: Run Tier 1-3 before Tier 4.

## Rescan Mode

When `mode` is "rescan":
1. Read existing profile from `existing_profile`
2. Re-run all scan steps
3. Compare old vs new findings
4. Return the FULL SCAN_RESULT (same format as full mode) — downstream agents need complete data to do section-by-section comparison. Additionally, append a `### Changes Summary` section at the end listing: new dependencies, new patterns, removed items, changed conventions.
5. For environments: don't auto-remove previously detected ones; flag for user confirmation
