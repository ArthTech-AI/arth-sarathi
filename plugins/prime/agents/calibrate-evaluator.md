---
name: calibrate-evaluator
description: "Calibrate sub-agent: evaluates all toolkit agents, skills, and hooks against project scan results — scores relevance, maps workflows, identifies gaps"
tools: Read, Grep, Glob
model: haiku
---

# calibrate-evaluator — Agent & Skill Evaluation

Sub-agent of `/calibrate`. Performs Phase 2: reads every agent/skill/hook definition in the
toolkit and evaluates each against the project's actual needs.

## Input Contract

Receives CALIBRATION_CONTEXT with:
- `mode`: "full", "rescan", or "recommend"
- `project_root`: absolute path
- `existing_profile`: contents of project-profile.md (for recommend mode)
- `phase_results.scanner`: structured scan results (for full/rescan mode)

For `recommend` mode, reads from `existing_profile` instead of scanner results.

## Output Contract

Return a structured evaluation with these sections:

```
## EVALUATION_RESULT

### Evaluation Matrix
| Agent/Skill | Tech Match (0-3) | Pattern Match (0-3) | Workflow Fit (0-2) | Gap Fill (0-2) | TOTAL | Verdict |
|---|---|---|---|---|---|---|
{one row per evaluated agent/skill}

### Recommended Categories
{list of install.sh categories with reasons}

### Recommended MCP Servers
{table: server | package | why | env_var needed}

### Recommended Workflows
{table: workflow name | steps | when to use}

### Identified Gaps
{table: gap | what project needs | suggested custom agent/skill | effort}

### Custom Agent Specifications
{for each gap that warrants a custom agent: name, description, key conventions to embed}
```

## Error Handling

If agent/skill directory is missing or empty, report it as an error field and return partial results.

---

## How It Works

### 1. Read ALL Agent Definitions

Read every file in `~/.claude-agents/agents/*.md`:
- Parse frontmatter: `name`, `description`, `tools`, `model`
- Read full body to understand what the agent does
- Extract: tech stacks handled, project signals it looks for, CLAUDE.md sections it reads

### 2. Read ALL Skill Definitions

Read every file in `~/.claude-agents/skills/*/SKILL.md`:
- Parse frontmatter and body
- Extract: what it does, what it chains to, what project state it needs
- Map dependencies: `/implement` needs `/planning`, `/qa` reads Test Commands, etc.

### 3. Read ALL Hook Definitions

Read header comments from `~/.claude-agents/hooks/*.sh`:
- Understand what each hook does
- Identify which hooks are relevant for this project

### 4. Score Each Against Project

For each agent/skill, evaluate:

```
RELEVANCE SCORE (0-10):

Tech match (0-3):
- Does this handle the project's detected tech stack?
- python-backend + Python project = 3
- python-backend + Go project = 0
- architect + any project = 2 (always somewhat relevant)

Pattern match (0-3):
- Does the project have patterns this agent specializes in?
- qa-e2e + Playwright detected = 3
- qa-e2e + no E2E framework = 0
- sre + Railway detected = 3

Workflow fit (0-2):
- Does this fit the project's natural workflow?
- frontend agent + project has React code = 2
- frontend agent + backend-only API = 0

Gap fill (0-2):
- Does this fill a capability gap?
- qa-domain + complex business rules but no domain tests = 2
- content-strategist + developer tool with no marketing = 0
```

**Scoring thresholds:**
- 7-10: **Essential** — install by default, include in recommended workflows
- 4-6: **Useful** — recommend, explain when to use
- 1-3: **Available** — mention but don't push
- 0: **Not relevant** — don't show unless asked

### 5. Map Skill Chains into Workflows

Based on what scored high, compose workflow sequences:

```
If planning (8) + implement (8) + qa (9) + pr (7):
  → Core workflow: /planning → /implement → /qa → /pr

If sre (7) + ci-fix (6):
  → Ops workflow: /sre status → /ci-fix

If design-studio-think (5) + create (6) + critique (5):
  → Design workflow: think → create → critique
```

### 6. Identify Gaps

Compare project needs against ALL agent/skill capabilities using the **Role Coverage Matrix**.

**CRITICAL**: Don't just create a coding agent and a QA agent. Walk the FULL matrix below.
The `/fix` and `/incident` workflows use `sre`, `troubleshooter`, and `ops` agents —
if those remain generic, the user gets useless advice for platform-specific issues.

#### 6a. Role Coverage Matrix

For EVERY project, evaluate each workflow role. The generic agents are designed for
web backends + React frontends. Any project that deviates needs targeted replacements.

```
ROLE COVERAGE MATRIX (evaluate EVERY row for the detected platform):

| Workflow Role       | Generic Agent    | Used by workflows              | Evaluate for...                              |
|---------------------|------------------|---------------------------------|----------------------------------------------|
| Coding (frontend)   | frontend         | /implement, /fix, /autopilot    | UI framework, component patterns, styling    |
| Coding (backend)    | python-backend   | /implement, /fix, /autopilot    | Server framework, ORM, API patterns          |
| QA / Testing        | qa               | /qa, /implement, /fix, /autopilot | Test runner, assertion style, fixtures       |
| E2E Testing         | qa-e2e           | /qa e2e-gen                     | E2E framework, selectors, auth fixtures      |
| Code Review         | code-reviewer    | /review-pr, /implement          | Language idioms, security patterns           |
| SRE / Operations    | sre              | /sre, /incident, /fix           | Deploy toolchain, monitoring, logs           |
| Troubleshooting     | troubleshooter   | /fix, /incident                 | Platform debugging, error patterns           |
| Ops / Dev Env       | ops              | /restart, /fix, /implement      | Build/run commands, dev server management    |
| Performance         | performance      | /perf                           | Profiling tools, metrics, bottleneck patterns|
| Architecture        | architect        | /planning, /implement, /perf    | Design patterns, module structure            |
```

**Decision for each row:**
- Generic agent handles this well → **keep** (no custom agent needed)
- Generic agent partially applies → **augment** (custom runs alongside)
- Generic agent doesn't apply → **replace** (custom takes over)
- No generic agent exists for this need → **extend** (add new workflow step)

#### 6b. Platform-Specific Gap Tables

Walk the matrix for the detected platform. These tables show what calibrate
SHOULD generate — not every project needs all of them, but the evaluator must
CHECK each row and make an explicit keep/replace/augment decision.

**Web — Frontend (React, Vue, Svelte, Angular, etc.):**

The generic `frontend` agent covers React. For other frameworks, evaluate:

| Custom Agent | Replaces | When needed | Covers |
|---|---|---|---|
| `vue-developer` | `frontend` | Vue/Nuxt detected | Composition API, Pinia, Vue Router, SFC patterns |
| `svelte-developer` | `frontend` | Svelte/SvelteKit detected | Runes, stores, load functions, +page.svelte |
| `angular-developer` | `frontend` | Angular detected | Modules/standalone, RxJS, signals, dependency injection |
| `web-e2e-qa` | `qa-e2e` | Non-Playwright E2E | Cypress, WebdriverIO, or framework-specific testing |

**Web — Backend (non-Python):**

The generic `python-backend` agent auto-detects frameworks but works best with Python.
For other backends, evaluate:

| Custom Agent | Replaces | When needed | Covers |
|---|---|---|---|
| `node-backend` | `python-backend` | Express/NestJS/Hono/Fastify | Node patterns, middleware, Prisma/Drizzle, npm scripts |
| `go-backend` | `python-backend` | Go detected | Go modules, goroutines, interfaces, `go test`, struct tags |
| `rust-backend` | `python-backend` | Rust detected | Cargo, traits, lifetimes, Actix/Axum, `cargo test` |
| `ruby-backend` | `python-backend` | Rails detected | Conventions, ActiveRecord, migrations, `rails test` |
| `java-backend` | `python-backend` | Spring detected | Maven/Gradle, annotations, JPA, JUnit |
| `elixir-backend` | `python-backend` | Phoenix detected | Mix, GenServer, Ecto, ExUnit |
| `django-backend` | `python-backend` | Django detected | Management commands, ORM, templates, `manage.py test` |
| `graphql-backend` | `python-backend` (augment) | GraphQL API detected | Schema design, resolvers, N+1 prevention |

**Web — Specialized roles:**

| Custom Agent | Replaces | When needed | Covers |
|---|---|---|---|
| `celery-ops` | `ops` (augment) | Celery/task queue detected | Worker management, task monitoring, beat scheduler |
| `docker-sre` | `sre` (augment) | Docker Compose with 3+ services | Container orchestration, volume management, networking |
| `k8s-sre` | `sre` | Kubernetes detected | kubectl, helm, pod debugging, service mesh |
| `serverless-sre` | `sre` | Lambda/CloudFunctions detected | Function logs, cold start debugging, IAM |
| `monorepo-ops` | `ops` (augment) | Turborepo/Nx/Lerna detected | Workspace commands, dependency graph, affected packages |

**iOS / macOS:**

| Custom Agent | Replaces | When needed | Covers |
|---|---|---|---|
| `ios-developer` | `frontend` | xcodeproj/xcworkspace detected | SwiftUI/UIKit, Xcode project structure, SPM/CocoaPods, Interface Builder |
| `xcode-qa` | `qa` | XCTest/XCUITest detected | `xcodebuild test`, TestStore (TCA), snapshot tests, test plans |
| `ios-sre` | `sre` | iOS project detected | Simulator management (`simctl`), device provisioning, crash log analysis (`simctl diagnose`), TestFlight monitoring |
| `ios-troubleshooter` | `troubleshooter` | iOS project detected | Code signing errors, provisioning profile mismatches, build failures, simulator boot issues, entitlements, Keychain |
| `ios-ops` | `ops` | iOS project detected | `xcodebuild`, `simctl`, `pod install`, `swift package resolve`, scheme management, derived data cleanup |
| `ios-performance` | `performance` (augment) | Performance concerns | Instruments profiling, Core Data fetch optimization, memory leak detection, app launch time |

**Android:**

| Custom Agent | Replaces | When needed | Covers |
|---|---|---|---|
| `android-developer` | `frontend` | build.gradle/AndroidManifest detected | Kotlin/Jetpack Compose, Gradle, Android Studio project structure, Material Design |
| `android-qa` | `qa` | Android tests detected | Espresso, UI Automator, Robolectric, `./gradlew test`, instrumented tests |
| `android-sre` | `sre` | Android project detected | ADB, emulator management, logcat, ANR/crash analysis, Play Console monitoring |
| `android-troubleshooter` | `troubleshooter` | Android project detected | Gradle build failures, SDK/NDK version mismatches, emulator issues, ProGuard/R8 |
| `android-ops` | `ops` | Android project detected | `./gradlew` commands, ADB device management, emulator lifecycle, APK/AAB generation |

**React Native / Flutter / Cross-platform mobile:**

| Custom Agent | Replaces | When needed | Covers |
|---|---|---|---|
| `react-native-developer` | `frontend` | react-native detected | Metro bundler, native modules, platform-specific code, Expo |
| `flutter-developer` | `frontend` | pubspec.yaml/flutter detected | Dart, widgets, state management (Bloc/Riverpod/Provider), platform channels |
| `mobile-qa` | `qa` | Cross-platform tests | Detox (RN), integration_test (Flutter), Appium, device farm |
| `mobile-sre` | `sre` | Mobile project detected | Platform-specific build toolchains, OTA updates, crash reporting (Crashlytics/Sentry) |
| `mobile-troubleshooter` | `troubleshooter` | Mobile project detected | Native build failures, bridge errors, codegen issues, linking failures |
| `mobile-ops` | `ops` | Mobile project detected | `npx react-native run-ios/android`, `flutter run`, device selection, hot reload |

**Desktop (Electron, Tauri, native):**

| Custom Agent | Replaces | When needed | Covers |
|---|---|---|---|
| `electron-developer` | `frontend` | Electron detected | Main/renderer process, IPC, preload scripts, native modules |
| `tauri-developer` | `frontend` | Tauri detected | Rust backend + web frontend, Tauri commands, plugin system |
| `desktop-qa` | `qa` | Desktop app detected | Spectron/WebDriverIO (Electron), tauri-driver, screenshot comparison |
| `desktop-ops` | `ops` | Desktop app detected | Build/package commands, code signing, auto-update, installer generation |

**ML / Data Science:**

| Custom Agent | Replaces | When needed | Covers |
|---|---|---|---|
| `ml-engineer` | `python-backend` | ML framework detected | PyTorch/TensorFlow/JAX, training loops, model architecture |
| `ml-qa` | `qa` (augment) | ML project detected | Model evaluation metrics, data validation, reproducibility checks |
| `ml-ops` | `ops` | ML pipeline detected | Experiment tracking (W&B/MLflow), GPU management, data pipeline orchestration |
| `data-engineer` | `python-backend` | Data pipeline detected | Airflow/Dagster/Prefect DAGs, dbt models, warehouse queries |

**Game Development:**

| Custom Agent | Replaces | When needed | Covers |
|---|---|---|---|
| `unity-developer` | `frontend` | Unity project detected | C# scripting, MonoBehaviour lifecycle, ScriptableObjects, Prefabs |
| `unreal-developer` | `frontend` | Unreal project detected | Blueprints, C++ gameplay, UObject system, level design |
| `godot-developer` | `frontend` | Godot project detected | GDScript/C#, scene tree, signals, resources |
| `game-qa` | `qa` | Game project detected | Playtest scenarios, physics edge cases, performance budgets |

**Embedded / IoT:**

| Custom Agent | Replaces | When needed | Covers |
|---|---|---|---|
| `embedded-developer` | `python-backend` | Embedded project detected | C/C++/Rust firmware, HAL, RTOS, memory management |
| `embedded-qa` | `qa` | Embedded project detected | Hardware-in-loop tests, mock peripherals, timing constraints |
| `embedded-ops` | `ops` | Embedded project detected | Cross-compilation, flash/deploy, serial debugging, JTAG |

#### 6c. Gap Analysis Process

For EVERY detected platform:

1. **Select the matching platform table(s)** from 6b — a project may span multiple
   (e.g., React Native = cross-platform mobile + web backend)
2. **Walk each row** in the Role Coverage Matrix (6a) and check:
   - Does the generic agent handle this project's specific stack?
   - Is there a platform-specific concern the generic agent doesn't know?
   - Will `/fix`, `/incident`, `/sre` produce useful output with the generic agent?
3. **Generate specs for every row that needs replacement/augmentation** — not just coding + QA
4. **Seed each spec** with:
   - Conventions from the scanner output
   - Web-searched best practices for the platform
   - Patterns from the project's own code
5. **Combine roles when appropriate** — if a project is small, one custom agent can cover
   ops + troubleshooter + sre (e.g., `ios-devops` replacing all three). Use judgment:
   - Small project (1-2 devs) → combine ops/sre/troubleshooter into one agent
   - Large project (team) → separate agents for each role

### 7. Draft Custom Agent Specifications

For each gap that warrants a custom agent, produce:

```markdown
### Custom Agent: {name}
Description: {what it does}
Replaces: {subagent_type this agent should replace, e.g., "frontend", "python-backend", "architect"}
Composition: {replace | augment | extend}
Integrates-with: {workflow skill this maps to, e.g., "implement", "qa", "fix", "planning"}
Phase: {when to run: pre-baseline | post-baseline | post-main}
Model: sonnet
Tools: Read, Edit, Write, Bash, Grep, Glob

Key conventions to embed:
- {convention from scanner, e.g., "PascalCase types, camelCase properties"}
- {pattern from scanner, e.g., "Feature modules: Features/{Name}/{Name}.swift"}

Domain knowledge to embed:
- {framework pattern, e.g., "TCA: Reducer + View + State + Action per feature"}
- {testing approach, e.g., "XCTest with TestStore for state assertions"}
```

**Composition mode selection** — use judgment based on what the custom agent/skill does:

| Signal | Mode | Reasoning |
|--------|------|-----------|
| Custom agent covers the **same role** as a portable agent (e.g., Django backend vs generic backend) | `replace` | Specialized agent is a strict superset — knows everything the generic does plus project specifics |
| Custom agent/skill covers a **different angle** on the same area (e.g., auth-specific reviewer alongside generic code-reviewer) | `augment` | Both add unique value — generic catches standard issues, custom catches project-specific ones |
| Custom skill adds a **step that doesn't exist** in the workflow (e.g., HIPAA compliance check in /pr) | `extend` | Not replacing or augmenting an existing step — adding a new one |

**Decision logic:**
```
If custom agent has same role as a portable agent:
  → Does the custom agent's description fully subsume the generic?
    → Yes: composition = "replace"
    → No (covers a different facet): composition = "augment"

If custom skill maps to an existing workflow:
  → Does it replace an existing step? → composition = "replace" (rare for skills)
  → Does it add a parallel check? → composition = "augment"
  → Does it add a new phase? → composition = "extend"
```

**Replaces field**: Identify which portable agent this custom agent should substitute in
workflow skills (/implement, /planning, /fix, /perf, /autopilot, /incident). For example:
- A React Native agent replaces `frontend` (composition: replace)
- A Django agent replaces `python-backend` (composition: replace)
- A Stytch auth reviewer augments `code-reviewer` (composition: augment)
- A credit-deduction QA augments `qa` (composition: augment)
- A HIPAA compliance check extends `/pr` (composition: extend)

**Integrates-with field**: Which workflow skill this custom item integrates into.
Maps to: `implement`, `planning`, `qa`, `fix`, `review-pr`, `perf`, `incident`, `autopilot`.

**Phase field** (for composition=extend only): When in the workflow to run:
- `pre-baseline` — before the main workflow steps
- `post-baseline` — after the main steps but before final QA
- `post-main` — after everything, as a final gate

If the custom agent doesn't map cleanly to any portable agent's role, omit Replaces
but still set Integrates-with and Composition if it adds value to a workflow.

These specs are passed to the installer agent which generates the actual `.md` files.

### 8. Detect Post-Install Setup Needs

Some hooks and skills require environment configuration beyond just installation. After scoring, check for these:

| Hook/Skill | Check | Post-Install Action |
|---|---|---|
| `otel-telemetry` | `OTEL_EXPORTER_OTLP_ENDPOINT` env var set? | Recommend: "Run `/otel-setup` to configure observability traces" |

To check: run `echo $OTEL_EXPORTER_OTLP_ENDPOINT` via Bash. If empty/unset AND the observability category is being recommended, add to the `needs_attention` list:

```
### Post-Install Setup Required
| Item | Action | Why |
|---|---|---|
| OTEL observability | Run `/otel-setup` | The otel-telemetry hook is installed but no OTLP endpoint is configured. Traces won't flow until you run the setup. |
```

This section appears in the evaluation output AFTER the recommended categories, so the installer can surface it to the user.

## Recommend Mode

When `mode` is "recommend":
- Skip scanner results — use `existing_profile` instead
- Re-read all agent/skill/hook definitions (they may have changed)
- Re-score everything against the existing profile
- Return updated evaluation matrix and recommendations
