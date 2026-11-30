<!-- Backfilled 2026-05-30 from SKILL.md; maintainer review recommended. -->

# `continue` — architecture guide

## Overview

**Problem:** When a developer returns to a project after a break (even minutes), git shows *what* changed but not *why*, what was being debugged, or what decisions were made. The transcript (JSONL session record) contains the rich context—what was tried, what failed, what decisions were made—but reading it manually is tedious.

**Solution:** Parse the previous session's transcript and extract a structured briefing (completed tasks, key decisions, problems, files modified, pending work, next steps), written to `.claude/session-state/latest.md` for reference and presented inline.

**Layer:** Session lifecycle (triggered at session start or manually via `/continue`). Sits between git state and the live session context.

## Data flow

```
~/.claude/projects/{PROJECT_DIR_HASH}/*.jsonl
    |
    |-- (find newest; compare mtime to current time)
    |-- (if < 2 min old, use 2nd; else use 1st)
    |
    +----> Haiku agent (explore-light)
            |
            |-- (read first 100 lines — session intent)
            |-- (read last 300 lines — recent work)
            |-- (read middle ~100 lines if file > 1000 lines)
            |-- (grep for patterns: role:human, Edit/Write, git, errors, TODO, PR, commit)
            |
            +----> Structured summary
                   (What Was Done, Key Decisions, Problems, Files Modified,
                    Pending / Not Finished, Suggested Next Steps)
    |
    +----> Write to {PROJECT_DIR}/.claude/session-state/latest.md
    |       with YAML frontmatter (source_transcript, generated_at)
    |
    +----> Archive to .claude/session-state/history/
    |       (keep last 5; clean older via ls -t | tail -n +6)
    |
    +----> Present briefing to user
            (show summary + "Type a task to continue, or run `/onboard`")
```

## Component layout

```
skills/continue/
├── SKILL.md                          # Full design spec (6.6 KB)
                                      # Contains: invocation algorithm, Haiku prompt,
                                      # transcript selection logic, edge cases, cost model
```

**TBD — maintainer to confirm:**
- Implementation would add:
  - `continue.sh` — driver script (transcript discovery, Haiku spawning, session-state write)
  - `parse-transcript-prompt.txt` — extracted Haiku agent prompt (for version control)
  - Integration into CLI invocation harness (currently spec-only)

## Key design decisions

### Decision: Haiku for parsing, not inline Claude
**Why:** Haiku is cheap (~1 unit) and fast. Parsing a large transcript inline (in this session) would burn context and slow the transition. Spawning a separate Haiku agent keeps the session clean and the cost low.

**Trade-offs:** Adds latency (spawn delay) and requires Haiku to have Bash access to `grep` and `wc`. If spawning is unreliable or Haiku loses Bash perms, the entire flow breaks. Mitigation: fallback to reading session-state file directly if Haiku spawn fails.

### Decision: Three-part sampling (first 100 + last 300 + middle 100) for large transcripts
**Why:** First 100 lines capture session intent and user's initial request. Last 300 capture recent/most relevant work and pending items. Middle 100 sample the middle of long sessions to catch decisions that happened early-to-mid. Grep for patterns minimizes noise.

**Trade-offs:** Doesn't capture every decision or detail; may miss rare but important work if it's sandwiched between long tool outputs. Mitigates by prioritizing human role entries and explicit keywords (TODO, pending, PR, commit). For most sessions, the summary should be 80%+ accurate.

### Decision: Write to `.claude/session-state/latest.md`, not to git
**Why:** Session state is ephemeral and user-specific. Committing it would pollute the repo and create merge conflicts. Writing to `.claude/` keeps it local and off the critical path.

**Trade-offs:** Summary is lost if user deletes `.claude/`. Team members don't see each other's session context. Mitigation: could layer in shared `.claude-team/` or Slack integration later, but not in MVP.

### Decision: Mtime < 2 min logic to detect "am I in the current session?"
**Why:** If the newest transcript was just modified (< 2 min), we're likely in it now, so use the 2nd-newest as "previous." If it's older (> 2 min), we've started fresh, so it's the previous session.

**Trade-offs:** Brittle if the user leaves the session idle for 1 min 59 sec then invokes `/continue` (may pick current session by mistake). Also fails if transcript isn't flushed immediately (async write delay). Mitigated by: (a) if 2nd-newest is also < 5 min, check 3rd; (b) user can manually specify transcript path if auto-detection fails.

## Gotchas

- **JSONL file location depends on project path hash.** The directory `~/.claude/projects/` uses the *full project path* with `/` → `-`. If the user moves the project or symlinks it differently, the hash changes and the old transcript is orphaned. No automatic migration.
- **Transcript selection is time-sensitive.** Rapid session restarts (within 2 min) can pick the wrong file. If troubleshooting, check `ls -t ~/.claude/projects/{HASH}/*.jsonl` manually.
- **Haiku agent must accept Bash for grep/wc.** If the spawned agent is in a read-only or no-Bash mode, sampling fails. The spec doesn't detail the fallback; implement gracefully (e.g., read entire file if grep not available).
- **Session-state frontmatter format matters.** `source_transcript` and `generated_at` in YAML block; if not parsed correctly downstream, the briefing looks orphaned.
- **History cleanup is destructive and silent.** `ls -t | tail -n +6 | xargs rm -f` deletes without confirmation. If a user wants to keep 5 but needs more, they have to manually backup before cleanup runs.
- **Very long transcripts (> 10 MB) may be slow to read.** No size check or timeout; a pathological 10 MB+ transcript could cause Haiku to time out or hit token limits. Mitigated by: sampling + grep (skip non-matching lines), but validate on real data.

## Extension points

1. **Slack integration:** Archive session summaries to a Slack channel (#session-log) for team context. Add a Slack message when `/continue` is invoked. Requires: Slack MCP client, message formatting, opt-in flag.
2. **Multi-session jump-back:** Allow `/continue N` to jump back N sessions, not just the previous one. Requires: history directory traversal, user selection UI.
3. **Diff-based suggestions:** Use git diff to highlight *which* files changed since the last session, crosscheck against transcript. Requires: git integration, diff parsing.
4. **CI status in briefing:** If the previous session ended with a failing CI check, hint at that. Requires: GitHub/GitLab API, commit status lookup.
5. **Persistent session notes:** Allow user to add manual notes to session-state (e.g., "paused on bug X, will resume tomorrow"). Requires: `.claude/session-state/notes.md` file and merge logic on overwrite.

## Dependencies

**Tools:**
- `wc -l` — to detect transcript size (POSIX standard, always available).
- `grep` (with basic regex) — to find high-signal lines (POSIX standard).
- `sed` — for `/` → `-` path hashing (POSIX standard).
- `ls -t` — to sort transcripts by mtime (POSIX standard).
- Haiku agent (explore-light type) — for parsing; must have Bash.
- `mkdir -p` and `cp` — for session-state file and history management.
- `date` — for ISO timestamp and history archive names.

**Environment:**
- `$HOME/.claude/projects/` — location of session JSONL files (Claude Code internal).
- `$CLAUDE_PROJECT_DIR` or `$(pwd)` — to compute transcript dir name.
- `.claude/session-state/` — writable directory in project root (created on demand).

**Other skills:**
- `/onboard` — complementary; `/continue` feeds into it for rich context. No direct dependency.
- `session-bootstrap.sh` hook — auto-hints at `/continue` if a recent session-state exists. Dependency: one-way (hook calls continue, not vice versa).

**Known compatibility:**
- Assumes Claude Code >= [TBD — version that introduced JSONL transcripts].
- Requires Haiku model support.
