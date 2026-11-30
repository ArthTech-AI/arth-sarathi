---
name: ci-fix
description: Diagnose and fix CI/CD failures automatically. Reads GitHub Actions logs, identifies failures, applies fixes, and pushes.
user-invocable: true
---

# /ci-fix — Automated CI Failure Remediation

This skill diagnoses CI/CD failures from GitHub Actions, applies fixes, and pushes them.

## Workflow

### Step 1: Identify the failure

1. Run `gh run list --limit 3 --json databaseId,headBranch,conclusion,status,name,event` to find the latest failed run
2. If no failures found, report "All CI checks passing" and stop
3. Run `gh run view <run_id> --log-failed 2>&1 | tail -200` to get failure logs
4. Parse the logs to identify which job(s) and step(s) failed

### Step 2: Classify the failure

Determine the failure category:

| Category | Indicators | Fix Strategy |
|----------|-----------|--------------|
| **Lint (Python)** | `ruff check` errors, `flake8` errors, E501, F401, etc. | Auto-fix with linter, then manual fixes for unfixable |
| **Lint (JavaScript)** | `eslint` errors, lint failures | Auto-fix with eslint |
| **Type errors** | `tsc --noEmit` failures, `mypy` errors | Read the error, fix the type annotation |
| **Test failures** | `pytest`, `jest`, `vitest`, `mocha` failures | Read the failing test, identify root cause, fix |
| **Build failures** | Build command errors, module not found | Read error, fix import/export/config |
| **Migration** | Database migration errors, duplicate heads, non-idempotent SQL | Fix migration file |
| **Dependency** | Package install failures | Check dependency manifest files |
| **Deploy** | Deployment errors, health check failures | Invoke deployment debugging workflow |

### Step 3: Apply fixes

Based on the category:

**For lint errors (most common):**
```bash
# Python projects - adjust linter and paths as needed
cd <python-dir> && source <venv>/bin/activate && <linter> check --fix .

# JavaScript projects - adjust linter as needed
cd <js-dir> && npx <linter> --fix
```

**For type errors:**
- Read the specific file and line from the error
- Fix the type annotation or add proper typing
- Re-run type checker to verify

**For test failures:**
- Read the failing test file
- Read the source code it's testing
- Determine if the test is stale or the code has a bug
- Fix whichever is wrong
- Re-run the specific test to verify

**For migration errors:**
- Use idempotent patterns (e.g., `IF NOT EXISTS`, conditional DDL)
- Verify migration tool reports single head/clean state

**For deploy/health failures:**
- Invoke deployment debugging workflow

### Step 4: Verify locally

Run the same checks that CI runs based on your project's CI configuration. Common examples:

```bash
# Python
cd <python-dir> && source <venv>/bin/activate && <linter> check . && <test-runner> <test-dir>

# JavaScript/TypeScript
cd <js-dir> && npx <linter> && npx tsc --noEmit && <test-runner> && <build-command>
```

### Step 5: Commit and push

1. `git add` only the files you changed (never `git add -A`)
2. Commit with message: `fix: [category] — [what was fixed]`
3. Push to the current branch: `git push`
4. Report what was fixed and the push status

### Step 6: Monitor

1. Run `gh run list --limit 1` to confirm a new CI run was triggered
2. Report the run URL so the user can monitor

## Rules

- **NEVER** run linters on the entire repo without scoping to specific directories
- **NEVER** modify dependency files unless that's the actual failure
- **NEVER** add lint suppressions (e.g., `# noqa`, `// eslint-disable`) to hide errors — fix them properly
- **NEVER** delete or skip tests — fix the underlying issue
- **NEVER** use `continue-on-error` in CI — failures should block deployment
- If the fix requires architectural changes, report the issue and stop — don't attempt large refactors
- If you can't fix it in 3 attempts, report what you tried and ask for human guidance

## Common CI Failures and Quick Fixes

| Error | Quick Fix |
|-------|-----------|
| Unused import | Auto-removable with linter |
| Line too long | Check if it's in ignore list or split line |
| Module not found | Check import path, may need package index file |
| Type not assignable | Add proper type annotation or cast |
| Test assertion failed | Compare expected vs actual, fix source or update test |
| Migration multiple heads | Merge heads using migration tool |
| Build error: missing export | Check the component/function export |
| Health check failed | Debug deployment environment |
