# Extension Points v2 — Test Instructions (PR #394)

Audience: reviewers validating the `extension-points-v2` branch.
Time: ~10 min (5 automated + 5 manual).

**What you're verifying:** projects can override an agent/skill's frontmatter (e.g.
`model: haiku`) or skip a section *without* hard-forking the file — and these tweaks
re-apply on top of fresh upstream on every sync. Plus two read-only migration commands.

---

## 0. Setup

```bash
git fetch origin
git checkout extension-points-v2
REPO="$(pwd)"          # your claude-agents checkout
```

> **Env note.** In a *dev checkout*, installed symlinks point at `$REPO`, not
> `~/.claude-agents/`. A few harness tests (`01-install-greenfield`, `04-uninstall-clean`,
> `13-destructive-behavior`, `15-manifest-coverage`, `33-status-report-baseline`) fail for
> that reason **on `main` too** — they are not v2 regressions. Ignore them; focus on the
> `Render:` / `Tooling:` / `Uninstall:` results below.

---

## 1. Automated suite (the fast path)

```bash
bash tests/run.sh --suite 34 --scenario a
```

**Expect:** `34-extension-render` → **11 passed, 0 failed**. The 11:

```
Render: frontmatter_override rewrites model and re-points symlink
Render: skip_section strips the declared block
Render: runtime {{ext:}} marker preserved in rendered file
Render: idempotent across repeated sync
Render: runtime-only extension does not render
Render: off-whitelist frontmatter_override (name) refused
Render: skills path renders frontmatter_override + skip_section
Tooling: --diff-override differs (exit 1) then identical (exit 0)
Tooling: --diff-override on a symlink reports nothing to diff
Tooling: --audit-forks detects a forked-from override
Uninstall: removes .claude/.rendered build artifacts
```

Regression check (v1 still green): `bash tests/run.sh --suite 33 --scenario a` → 9 `Extension:` tests pass.

---

## 2. Manual end-to-end (the real workflow)

Install the toolkit into a throwaway project, then customize the `ops` agent.

```bash
SCRATCH=/tmp/ep2-manual && rm -rf "$SCRATCH" && mkdir -p "$SCRATCH" && (cd "$SCRATCH" && git init -q)
"$REPO/install.sh" --categories core,development,operations "$SCRATCH"

# Confirm ops is a managed symlink to upstream (not yet customized)
readlink "$SCRATCH/.claude/agents/ops.md"        # → .../agents/ops.md (upstream)
grep '^model:' "$SCRATCH/.claude/agents/ops.md"   # → model: sonnet
```

### 2a. Add a customization and sync

```bash
cat > "$SCRATCH/.claude/agents/ops.extensions.yml" <<'YML'
spec_version: 1
extensions:
  model_choice: haiku                  # frontmatter_override
  skip_default_service_patterns: true  # skip_section
  pre_test_hook: |                     # runtime marker (left for the agent to fill)
    Activate .venv before running tests.
YML

"$REPO/install.sh" --categories core,development,operations "$SCRATCH"
```

**Expect** in the install summary: `Rendered: 1 (extension points applied)`.

### 2b. Verify the render

```bash
R="$SCRATCH/.claude/.rendered/agents/ops.md"
grep '^model:' "$R"                                  # ✅ model: haiku
grep '^name:'  "$R"                                  # ✅ name: ops   (identity NEVER overridden)
grep -c '## Default Service Patterns' "$R"           # ✅ 0  (section stripped)
grep -c '{{ext:pre_test_hook}}' "$R"                 # ✅ 1  (runtime marker preserved, not substituted)
readlink "$SCRATCH/.claude/agents/ops.md"            # ✅ → .../.claude/.rendered/agents/ops.md
```

### 2c. Verify "update-flowing" + idempotency

```bash
md5 -q "$R" 2>/dev/null || md5sum "$R"               # note the checksum
"$REPO/install.sh" --categories core,development,operations "$SCRATCH"   # sync again
md5 -q "$R" 2>/dev/null || md5sum "$R"               # ✅ identical checksum (idempotent)
grep '^model:' "$R"                                  # ✅ still model: haiku after re-sync
```

### 2d. Verify the "runtime-only = no render" gate

```bash
rm -f "$SCRATCH/.claude/agents/ops.extensions.yml"
rm -rf "$SCRATCH/.claude/.rendered"
"$REPO/install.sh" --categories core,development,operations "$SCRATCH"   # reset ops → upstream

cat > "$SCRATCH/.claude/agents/ops.extensions.yml" <<'YML'
spec_version: 1
extensions:
  pre_test_hook: "activate venv"       # ONLY a runtime extension
YML
"$REPO/install.sh" --categories core,development,operations "$SCRATCH"

readlink "$SCRATCH/.claude/agents/ops.md"            # ✅ still → upstream (NOT .rendered)
[ -e "$SCRATCH/.claude/.rendered/agents/ops.md" ] && echo "FAIL: rendered" || echo "✅ no render"
```

---

## 3. Discovery + validation commands

```bash
"$REPO/install.sh" --list-extensions agents/ops      # ✅ lists model_choice, pre_test_hook, skip_default_service_patterns
"$REPO/install.sh" --validate-extensions "$SCRATCH"  # ✅ exit 0, "all declared"

# Orphan detection (negative test) — one valid key + one undeclared key
cat > "$SCRATCH/.claude/agents/ops.extensions.yml" <<'YML'
spec_version: 1
extensions:
  model_choice: haiku       # declared upstream → OK
  bogus_key: true           # NOT declared → orphan
YML
"$REPO/install.sh" --validate-extensions "$SCRATCH"  # ✅ exit 1, flags "bogus_key" as orphan
```

---

## 4. Migration / audit tooling (read-only)

```bash
# diff-override: make architect a frozen copy that differs, then diff it
cp "$REPO/agents/architect.md" "$SCRATCH/.claude/agents/architect.md"
printf '\n## Local note\nx\n' >> "$SCRATCH/.claude/agents/architect.md"
"$REPO/install.sh" --diff-override architect "$SCRATCH"; echo "exit=$?"   # ✅ shows diff, exit 1

cp "$REPO/agents/architect.md" "$SCRATCH/.claude/agents/architect.md"     # make identical
"$REPO/install.sh" --diff-override architect "$SCRATCH"; echo "exit=$?"   # ✅ "identical", exit 0
rm -f "$SCRATCH/.claude/agents/architect.md"

# audit-forks: seed a forked-from override and report drift
python3 - "$REPO/agents/architect.md" "$SCRATCH/.claude/agents/architect.md" <<'PY'
import sys; c=open(sys.argv[1]).read().split("\n")
c.insert(1,'forked-from: ~/.claude-agents/agents/architect.md'); c.insert(2,'forked-on: 2026-05-01')
open(sys.argv[2],"w").write("\n".join(c)+"\n## extra\nx\n")
PY
"$REPO/install.sh" --audit-forks "$SCRATCH"           # ✅ table names "architect" with a drift count
rm -f "$SCRATCH/.claude/agents/architect.md"
```

---

## 5. Uninstall cleanup

```bash
cat > "$SCRATCH/.claude/agents/ops.extensions.yml" <<'YML'
spec_version: 1
extensions: {model_choice: haiku}
YML
"$REPO/install.sh" --categories core,development,operations "$SCRATCH"
[ -d "$SCRATCH/.claude/.rendered" ] && echo "rendered present (good)"

echo "y" | "$REPO/install.sh" --uninstall "$SCRATCH"
[ -d "$SCRATCH/.claude/.rendered" ] && echo "FAIL: .rendered survived" || echo "✅ .rendered removed"
[ -f "$SCRATCH/.claude/agents/ops.extensions.yml" ] && echo "✅ your extensions.yml preserved (project file)"
```

> In a dev checkout, uninstall reports `Symlinks removed: 0` (the pre-existing env issue
> from §0) — that's expected here. The v2-specific behavior to confirm is **`.rendered/`
> removed** and **your `extensions.yml` preserved**.

```bash
rm -rf "$SCRATCH"   # cleanup
```

---

## Pass criteria

- [ ] §1 — `34-extension-render`: 11/11; `33-extension-points`: 9/9
- [ ] §2b — model→haiku, name unchanged, section stripped, marker preserved, symlink → `.rendered`
- [ ] §2c — checksum stable across re-sync
- [ ] §2d — runtime-only extension produces no `.rendered` file
- [ ] §3 — list shows 3 points; validate passes clean, exit 1 on orphan
- [ ] §4 — diff-override exit 1/0; audit-forks names the fork
- [ ] §5 — uninstall removes `.rendered/`, keeps your `extensions.yml`

Found a gap? Comment on PR #394 with the failing step + output.
