---
name: qa
description: "Run QA checks. Usage: /qa (commit), /qa full (comprehensive), /qa staging (deployed), /qa prod (read-only). See project QA documentation for full reference."
user-invocable: true
arguments: "<mode>"
---

# Universal QA Framework

## Mode Detection

Parse the mode from the argument:
- No argument / empty / "commit" → **commit** mode
- "full" → **full** mode
- "staging" → **staging** deployment verification
- "prod" / "production" → **prod** deployment verification

## Mode: {{ mode }}

You are the Chief QA Agent. Execute the QA framework in **{{ mode }}** mode.

### Quick Reference
- **commit mode**: Analyze `git diff HEAD~1`, run targeted checks on changed files only, spawn 2-4 agents, generate 5-8 test scenarios, produce targeted report (~1-3 min)
- **full mode**: Analyze `git diff main...HEAD`, run ALL checks across full codebase, spawn ALL agents, generate 10-15 test scenarios, full E2E + domain + code review, comprehensive report (~10-20 min)
- **staging mode**: Resolve staging URLs from qa-manifest.yml, run health checks + API smoke tests + critical E2E specs against deployed staging environment
- **prod mode**: Resolve production URLs from qa-manifest.yml, run READ-ONLY health checks + API smoke tests against production (NO mutations)

### Execution Steps

1. **Read configuration**: Load `qa-manifest.yml` from the project root for service config, journeys, quality rubrics, bug patterns, and environment URLs.

2. **Analyze changes**:
   - commit mode: `git diff HEAD~1 --name-only`
   - full mode: `git diff main...HEAD --name-only` + `git log --oneline -10`
   - staging/prod: `git log --oneline -1` (just for commit hash in report)

3. **Plan test strategy** using the directory heuristic. For each project directory changed, determine which specialized QA agents to spawn. Common patterns:
   | Changed files in... | Spawn agent... |
   |---------------------|----------------|
   | Backend code | backend-qa: linters, type checkers, unit tests |
   | Frontend code | frontend-qa: linters, type checkers, unit tests, build |
   | Frontend pages/E2E tests | e2e-qa: browser-based E2E tests |
   | API schemas/types | contract-qa: schema validation |
   | Database migrations | contract-qa: migration validation |
   | Domain logic | domain-qa: domain-specific checks |
   | 5+ files changed (commit) or full mode | code-review-qa: architectural review |

4. **Generate test scenarios**: Think like real users. What user-facing behavior changed? What edge cases matter? What could break elsewhere? Generate scenarios and assign to worker agents.

5. **Create team and spawn agents**: Use TeamCreate + TaskCreate + Task tool. Spawn ALL agents in ONE message for maximum parallelism.

6. **Collect results**: Monitor TaskList, collect SendMessage results from all agents.

7. **Run coverage audit**: Review if existing tests still match the codebase. Flag new code without tests, stale tests, dead tests, missing coverage.

8. **Cross-reference bug patterns**: Check qa-manifest.yml bug_patterns against the diff. Generate anti-regression scenarios for known bug-prone areas.

9. **Produce report**: Structured QA report with:
   - Change impact analysis
   - Check results matrix (pass/fail per check)
   - Failures with evidence (file:line, expected vs actual, fix suggestion)
   - Warnings
   - Coverage (full mode)
   - E2E results (if applicable)
   - Domain quality (full mode, advisory)
   - API contract validation
   - Generated scenario results
   - Coverage audit findings
   - Migration safety (if applicable)
   - Deployment verification (staging/prod)
   - Agent execution summary (model, duration, checks)
   - Actionable next steps (must fix / should fix / consider)

10. **Cleanup**: Shutdown all agents, delete team.

### Three-Layer Test Strategy
Every QA run uses three complementary layers:
1. **Baseline Tests** — existing test suites (regression anchor, same every run)
2. **Generated Scenarios** — fresh every run, thinks like real users based on diff
3. **Coverage Audit** — reviews if existing tests still match the codebase

### Important Notes
- Configure test runners, build commands, and environment details in qa-manifest.yml
- E2E tests should support configurable base URLs for deployed environments
- Generated scenarios are NOT persisted as test files — they're one-off explorations
- If a generated scenario catches a bug, recommend adding a permanent baseline test
- Domain-specific quality checks (if applicable) are ADVISORY ONLY — never gate deployment
