# Troubleshooting

<!-- version-stamp:start -->
Tested on Arth Sarathi 1.0.1 (commit 320e9cef) with Claude Code 2.1.154 or later, on 2026-11-29.
<!-- version-stamp:end -->

**What you'll get:** a fix for each step of these pages that can go wrong. Each entry gives what you see, why, and what to do. **Time:** a minute per entry.

If your problem is not here, ask `/arth-help <your question>` in Claude Code, or open an issue on the repository with the command you ran and its output. Remove keys and personal paths before you paste output.

## Install

### Claude Code is too old or missing

**You see:** `command not found: claude`, or `claude --version` prints a version below 2.1.154.

**Why:** Arth Sarathi needs the plugin commands and hook events of Claude Code 2.1.154 or later.

**Do:** install or update Claude Code by following its own install guide, then open a new terminal and run `claude --version` again.

### The install command fails

**You see:** `claude plugin marketplace add` fails with a "not found" or network error.

**Why:** the marketplace is a GitHub repository, so Claude Code needs to reach GitHub. A proxy or firewall can block it.

**Do:** check that `git ls-remote https://github.com/ArthTech-AI/arth-sarathi` prints lines. If it does, run the install command again. If the marketplace was already added, the second half alone is enough: `claude plugin install prime@arth-sarathi`.

### The sample project steps fail

**You see:** `error: unknown switch 'b'` from `git init -b main`.

**Why:** git is older than 2.28.

**Do:** update git, or run `git init -q` and then `git checkout -q -b main` instead.

### No briefing at the start of the session

**You see:** Claude Code starts, but no line starting with `📋` appears at the top.

**Why:** Claude Code loads plugins when it starts. A session that was already open when you installed does not have the hooks.

**Do:** quit Claude Code and start it again. Check `claude plugin list` shows `prime@arth-sarathi` as enabled; if it shows disabled, run `claude plugin enable prime@arth-sarathi`.

## Setup

### The setup asks for a key or a login

**You see:** `/arth-setup` asks for an API key, or for a sign-in.

**Why:** you picked an option that needs one: a cloud provider for **Where should AI models run?**, or **Arth Decisions** with Online.

**Do:** run `/arth-setup` again, pick **Claude only**, and leave **Arth Decisions** unticked, or run `/arth-setup local`. Nothing on the [install page](install-and-first-fix.md) needs a key.

## First fix

### /fix stops before it starts

**You see:** `✗ Uncommitted changes present — commit, stash, or discard before /fix`, or a message that it cannot sync with `origin`.

**Why:** `/fix` starts from a clean, up-to-date tree so that the change it makes is the only change. On the first session start in a project, the plugin adds a block to `.gitignore` and `CLAUDE.md`, and if those files are tracked, the tree is no longer clean.

**Do:** commit or stash your changes (`git add CLAUDE.md .gitignore && git commit -m "Add Arth Sarathi project files"`), then run `/fix` again. If the project has no `origin` remote, add one, as in [step 3](install-and-first-fix.md#step-3-make-a-sample-project-with-a-bug).

### The test still fails after /fix

**You see:** `python3 -m unittest -q` still ends in `FAILED`.

**Why:** the fix did not finish, for example because a question from `/fix` was left unanswered, or the session was closed early.

**Do:** start Claude Code in `arth-demo` again, and run `/fix "add(2, 3) returns -1 instead of 5"` without `--lite`, so that it uses its full team.

## Uninstall

### /arth-setup uninstall did not remove a file

**You see:** a file such as `.claude/.arth-otel.env` is still there after `/arth-setup uninstall`.

**Why:** the uninstall works on the project where Claude Code is running. Setup files live in the project where you ran the setup.

**Do:** start Claude Code in that project and run `/arth-setup uninstall all` there.

### The containers are still running

**You see:** `docker ps --filter name=arthai` still lists containers after `/arth-setup uninstall`, besides the header row.

**Why:** the uninstall prints the stop command and never runs it.

**Do:** run `docker compose -p arthai down`.

### jq is not installed

**You see:** `command not found: jq`.

**Why:** `jq` is a small JSON tool that does not come with macOS or most Linux systems.

**Do:** install it (`brew install jq` on macOS, `sudo apt-get install jq` on Debian or Ubuntu), or edit `~/.claude/settings.json` by hand and delete the `OTEL_` keys and `CLAUDE_CODE_ENABLE_TELEMETRY` from its `env` block.

### The plugin is still listed

**You see:** `claude plugin list` still shows `prime@arth-sarathi`.

**Why:** the plugin was also installed with another scope, for example for one project.

**Do:** run `claude plugin uninstall prime@arth-sarathi --scope project` in that project, then check again.

## Upgrade

### The update says nothing to update

**You see:** `prime is already at the latest version`.

**Why:** the marketplace catalogue on your machine is older than the release.

**Do:** run `claude plugin marketplace update arth-sarathi` first, then the update again.
