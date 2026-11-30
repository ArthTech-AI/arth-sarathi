# Upgrade Arth Sarathi

<!-- version-stamp:start -->
Tested on Arth Sarathi 1.0.1 (commit 320e9cef) with Claude Code 2.1.154 or later, on 2026-11-29.
<!-- version-stamp:end -->

**What you'll get:** the newest version of the plugin and, if you run it, of the dashboard, with your settings and data kept. **Time:** about 2 minutes.

## Step 1: See which version you have

```bash
claude plugin list
```

Under `prime@arth-sarathi`, the `Version:` line is your version. Note it down in case you want to go back.

## Step 2: Update the plugin

```bash
claude plugin marketplace update arth-sarathi && claude plugin update prime@arth-sarathi
```

The first half fetches the newest catalogue, the second installs the newest version. Claude Code applies the update at its next start, so quit any open Claude Code session and start it again.

The next session start updates the toolkit block in each project's `CLAUDE.md` to the new version. Text outside the block is not changed.

Something went wrong? See [the update says nothing to update](troubleshooting.md#the-update-says-nothing-to-update).

## Step 3: Update the dashboard

Only if you run the local dashboard. Its updater container already replaces the dashboard image once a day. To update now:

```bash
docker compose -f ~/.arthai/docker-compose.yml pull
```

Then run `/otel-setup` again in Claude Code and choose **Local**. It restarts the containers with the new image, and only after its check that every port is on 127.0.0.1. Do not start the stack with a bare `docker compose up`, which skips that check.

Your sessions stay in the data volume. Never run `down -v`: the `-v` flag deletes the volume.

## Step 4: Check that your state survived

| What | Check |
|---|---|
| The plugin version | `claude plugin list` shows the new `Version:` |
| Your keys | `~/.arthai/.env` still exists (`ls -l ~/.arthai/.env`) |
| The dashboard and its data | `http://127.0.0.1:3100` opens and lists your earlier sessions |
| Arth Decisions | If you turned it on, the session briefing still shows its line |

## Roll back

The marketplace serves only its newest version, so going back means installing from a copy of the older release:

1. Download the older release of the repository from its releases page and unpack it, for example into `~/arth-sarathi-old`.
2. Replace the marketplace with that copy, and reinstall:

```bash
claude plugin uninstall prime@arth-sarathi && claude plugin marketplace remove arth-sarathi && claude plugin marketplace add ~/arth-sarathi-old && claude plugin install prime@arth-sarathi
```

3. Start Claude Code again, and check `claude plugin list` shows the older version.

Your settings in `~/.arthai/` and the dashboard data are not touched by any of this. To return to the newest version later, run the [install command](install-and-first-fix.md#step-2-install-the-plugin) again after removing the old marketplace.

## If something goes wrong

See [troubleshooting](troubleshooting.md). To leave completely, see [uninstall](uninstall.md).
