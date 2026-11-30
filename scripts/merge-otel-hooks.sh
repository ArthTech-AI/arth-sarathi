#!/usr/bin/env bash
# merge-otel-hooks.sh — merge otel-telemetry hook-defs into a project's .claude/settings.json
#
# Works around bug #185 (install.sh sync doesn't auto-merge new hook-defs).
# Idempotent: running twice is a no-op.
#
# Usage:
#   scripts/merge-otel-hooks.sh <project-root>
#   scripts/merge-otel-hooks.sh ~/projects/shop
#
# Exit codes:
#   0 — success (merged or already present)
#   1 — usage error
#   2 — target missing or not a Claude project
#   3 — hook-defs.json or otel-telemetry.sh missing in toolkit
#   4 — settings.json write failed

set -euo pipefail

# Resolve toolkit root from this script's location
TOOLKIT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HOOK_DEFS="$TOOLKIT_ROOT/hook-defs.json"
OTEL_HOOK_SRC="$TOOLKIT_ROOT/hooks/otel-telemetry.sh"

# Colors (match install.sh)
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[0;33m'
CYAN='\033[0;36m'
NC='\033[0m'

log()  { printf "%b\n" "$*"; }
info() { log "${CYAN}→${NC} $*"; }
ok()   { log "${GREEN}✓${NC} $*"; }
warn() { log "${YELLOW}!${NC} $*"; }
err()  { log "${RED}✗${NC} $*" >&2; }

# --- Arg parsing ---
if [ $# -lt 1 ]; then
    err "usage: $0 <project-root>"
    err "example: $0 ~/projects/shop"
    exit 1
fi

TARGET="$1"
# Expand ~ manually (bash doesn't expand it in positional args)
TARGET="${TARGET/#\~/$HOME}"
TARGET="$(cd "$TARGET" 2>/dev/null && pwd || echo "$TARGET")"

if [ ! -d "$TARGET" ]; then
    err "target directory does not exist: $TARGET"
    exit 2
fi

if [ ! -d "$TARGET/.claude" ]; then
    err "target is not a Claude Code project (no .claude/ dir): $TARGET"
    err "run: claude-agents/install.sh --init $TARGET  (to bootstrap)"
    exit 2
fi

if [ ! -f "$HOOK_DEFS" ]; then
    err "toolkit hook-defs.json missing: $HOOK_DEFS"
    exit 3
fi

if [ ! -f "$OTEL_HOOK_SRC" ]; then
    err "toolkit otel-telemetry.sh missing: $OTEL_HOOK_SRC"
    exit 3
fi

SETTINGS="$TARGET/.claude/settings.json"
HOOKS_DIR="$TARGET/.claude/hooks"
OTEL_HOOK_DST="$HOOKS_DIR/otel-telemetry.sh"

info "target:   $TARGET"
info "settings: $SETTINGS"

# --- Step 1: Symlink the hook script into target/.claude/hooks/ ---
mkdir -p "$HOOKS_DIR"
if [ -L "$OTEL_HOOK_DST" ]; then
    existing_target="$(readlink "$OTEL_HOOK_DST")"
    if [ "$existing_target" = "$OTEL_HOOK_SRC" ]; then
        ok "hook already symlinked: $OTEL_HOOK_DST → $OTEL_HOOK_SRC"
    else
        warn "hook symlink points elsewhere ($existing_target); replacing"
        ln -sf "$OTEL_HOOK_SRC" "$OTEL_HOOK_DST"
        ok "hook relinked: $OTEL_HOOK_DST → $OTEL_HOOK_SRC"
    fi
elif [ -f "$OTEL_HOOK_DST" ]; then
    warn "hook file exists as regular file (not a symlink); leaving user override in place"
else
    ln -s "$OTEL_HOOK_SRC" "$OTEL_HOOK_DST"
    ok "hook symlinked: $OTEL_HOOK_DST → $OTEL_HOOK_SRC"
fi

# --- Step 2: Ensure settings.json exists with baseline structure ---
if [ ! -f "$SETTINGS" ]; then
    info "settings.json missing; creating baseline"
    echo '{"hooks": {}}' > "$SETTINGS"
fi

# Validate JSON is parseable before we touch it
if ! python3 -c "import json; json.load(open('$SETTINGS'))" 2>/dev/null; then
    err "settings.json is not valid JSON: $SETTINGS"
    err "fix manually or restore from backup before re-running"
    exit 4
fi

# --- Step 3: Merge otel-telemetry hook-defs into settings.json ---
# Python does the JSON surgery. Idempotent: only adds entries that don't exist.
# Written to a tmp file then atomically moved so a partial write can't corrupt.

TMP_SETTINGS="$(mktemp)"
# shellcheck disable=SC2064
trap "rm -f '$TMP_SETTINGS'" EXIT

python3 - "$HOOK_DEFS" "$SETTINGS" "$TMP_SETTINGS" <<'PY'
import json
import sys
from pathlib import Path

hook_defs_path, settings_path, tmp_path = sys.argv[1:]

with open(hook_defs_path) as f:
    hook_defs = json.load(f)

with open(settings_path) as f:
    settings = json.load(f)

otel_def = hook_defs.get("otel-telemetry")
if not otel_def:
    print("ERROR: hook-defs.json has no otel-telemetry entry", file=sys.stderr)
    sys.exit(3)

script_rel = otel_def["script"]          # "otel-telemetry.sh"
entries = otel_def["entries"]             # list of {event, matcher, timeout}
# The actual command Claude Code runs, per the toolkit convention:
command = f"$CLAUDE_PROJECT_DIR/.claude/hooks/{script_rel}"

settings.setdefault("hooks", {})
hooks = settings["hooks"]

added = 0
skipped = 0
events_touched = set()

for entry in entries:
    event = entry["event"]
    matcher = entry.get("matcher", "")
    timeout = entry.get("timeout", 2)

    # Claude Code settings.json hook shape:
    #   hooks[EventName] = [
    #     { "matcher": "...", "hooks": [ { "type": "command", "command": "...", "timeout": N } ] }
    #   ]
    event_list = hooks.setdefault(event, [])
    events_touched.add(event)

    # Is there already an entry for this matcher?
    matcher_entry = None
    for ent in event_list:
        if ent.get("matcher", "") == matcher:
            matcher_entry = ent
            break

    if matcher_entry is None:
        matcher_entry = {"matcher": matcher, "hooks": []}
        event_list.append(matcher_entry)

    hook_list = matcher_entry.setdefault("hooks", [])

    # Is our otel-telemetry command already registered under this matcher?
    already_present = any(
        h.get("type") == "command" and h.get("command") == command
        for h in hook_list
    )
    if already_present:
        skipped += 1
        continue

    hook_list.append({
        "type": "command",
        "command": command,
        "timeout": timeout,
    })
    added += 1

with open(tmp_path, "w") as f:
    json.dump(settings, f, indent=2)
    f.write("\n")

print(f"MERGE_RESULT added={added} skipped={skipped} events={len(events_touched)}")
PY

merge_exit=$?
if [ $merge_exit -ne 0 ]; then
    err "settings merge failed (exit $merge_exit)"
    exit 4
fi

# Validate the tmp file is still valid JSON
if ! python3 -c "import json; json.load(open('$TMP_SETTINGS'))" 2>/dev/null; then
    err "merged settings produced invalid JSON; refusing to overwrite"
    exit 4
fi

# Backup existing settings.json, then atomic move
cp "$SETTINGS" "${SETTINGS}.bak.$(date +%Y%m%d-%H%M%S)" 2>/dev/null || true
mv "$TMP_SETTINGS" "$SETTINGS"
trap - EXIT  # unset the cleanup trap (tmp already consumed)

ok "settings.json updated (backup: ${SETTINGS}.bak.*)"

# --- Step 4: Summary ---
log ""
ok "OTEL hook registration complete for: $TARGET"
log ""
log "${CYAN}Next steps:${NC}"
log "  1. export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4319"
log "  2. (optional) export CLAUDE_CODE_ENABLE_TELEMETRY=1   # for token/cost"
log "  3. open a Claude Code session in: $TARGET"
log "  4. visit your dashboard — spans should appear in real time"
log ""
