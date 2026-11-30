#!/usr/bin/env bash
# arth-memory.sh — shared helpers for the arth-memory integration.
#
# Encapsulates every arth-memory operation the /calibrate and memory-setup
# skills need, so the skill bodies stay thin. Subcommands that need the
# arth-memory engine degrade gracefully (no-op exit 0) when it isn't installed —
# the toolkit then behaves exactly as today.
#
# ── The local knowledge store (consistent, memory on OR off) ──────────────────
# There is ONE local store per machine, holding knowledge for ALL repos/scopes
# the dev works on ("more than the repo"):
#
#   <store>/<safe-scope>/knowledge/**        ← the .claude/knowledge tree
#   <store>/<safe-scope>/project-profile.md  ← the profile
#   <store>/<safe-scope>/okf/**              ← the OKF bundle (derived)
#
# In every repo, .claude/{knowledge,project-profile.md,okf} are GITIGNORED
# SYMLINKS into the store — ALWAYS, whether or not central memory is configured.
# So every existing skill/hook that reads .claude/knowledge keeps working, the
# location is consistent, and knowledge is never committed per-repo.
#
#   store root:  $ARTH_MEMORY_DIR  >  ~/.arthai/config.json .memory_dir  >  ~/.arthai/memory
#
# Memory on/off changes ONLY whether the store SYNCS with a central server
# (push/pull) — not where files live or how skills read them.
#
# ── Tiers: off | local | cloud (the single gate) ─────────────────────────────
# off   — not configured (or forced off). Toolkit behaves EXACTLY as before
#         arth-memory: no store, no symlinks, no network. Every active command no-ops.
# local — on-disk store + .claude symlinks, fully offline. No central/AWS calls.
# cloud — talks to a deployed central server (AWS). The full integration.
# (memory-setup's "remote" — offline replica of a central server — maps to cloud.)
#
# Easy on/off: ARTH_MEMORY={off|local|cloud} is the HIGHEST-priority override, so a
# dev/CI can force classic behavior (ARTH_MEMORY=off) without touching config, or
# force a tier for a single run. Resolve the tier with: arth-memory.sh mode
#
# Config sources (override > marker > config.json > off):
#   ARTH_MEMORY                        — env override {off|local|cloud} (also none/0/false→off, remote→cloud)
#   ~/.arthai/memory-configured        — marker; contents "local" | "cloud" | "remote"
#   ~/.arthai/config.json              — { "memory_dir": "...", "mode": "local|cloud|remote", "dual_write": true|false }
#   <repo>/.claude/settings.local.json — arth-memory MCP env (ARTH_GROUP_ID/SERVER_URL/TOKEN/API_URL)
#
# ── .claude/.arth-memory.env schema (F6-namespaced, session-bootstrap-owned) ──
# Written by hooks/session-bootstrap.sh's memory probe (block 5c) at the start of
# every session for a configured (non-off) repo; rewritten every session start so
# it self-heals a stale/dead pointer. Plain `KEY=value` lines. SECURITY: this file
# is untrusted input (a repo can commit a poisoned copy) — it is NEVER dot-sourced
# or eval'd. Every reader uses `_env_file_get` (grep+cut line parsing only, no
# code execution). Consumers: cmd_health (fallback URL source), skills reading
# cached health without re-probing.
#
# THIS FILE ONLY — never read or write .arth-otel.env from here (F6 namespacing;
# OTEL and arth-memory are separate integrations with separate env files).
#
#   ARTH_MEMORY_MODE       — off|local|cloud, mirrors `cmd_mode` at probe time
#   ARTH_MEMORY_SCOPE_KEY  — owner/repo, mirrors `cmd_scope_key`
#   ARTH_MEMORY_HEALTH     — ok|down, mirrors `cmd_health`
#   ARTH_MEMORY_ITEMS      — scope item count; always an integer, 0 when unavailable
#                            (off, tooling missing, or genuinely empty — all three
#                            collapse to 0 so the briefing has exactly one healthy
#                            format, see cmd_scope_count)
#   ARTH_MEMORY_API_URL    — resolved API base URL, fallback source for cmd_health
#                            when settings.local.json has no ARTH_API_URL
#
# (No PROBED_AT field — nothing reads it; cut in planning to keep the schema lean.)
#
# ── Dual-write opt-in (shadow-write third leg) ───────────────────────────────
# `dual-write-enabled` gates the OPT-IN third leg of the KB+KG write-back
# protocol (typed MCP writes to arth-memory alongside the markdown + graph
# writes — see wiki-knowledge-base/context-loading.md). Prints "on" iff the
# tier is not off AND (env ARTH_MEMORY_DUAL_WRITE is 1|true, OR
# ~/.arthai/config.json has "dual_write": true). Prints "off" otherwise.
# Pure local resolution — no network, always exit 0.
#
# Usage: arth-memory.sh {mode|status|scope-key|health|api-url|ensure-gitignore|scope-count|ensure-store|context-dir|hydrate|sync|push|emit-okf|group-id|dual-write-enabled|constraint-check|store-port|store-data-path} ...

set -euo pipefail

# Load the shared platform token (single source of truth) if present, so the
# token resolvers below can fall back to ARTH_PLATFORM_TOKEN. Guarded so the
# `. env` never trips `set -e` when the file is absent or unreadable.
set -a; [ -f "$HOME/.arthai/.env" ] && . "$HOME/.arthai/.env" 2>/dev/null || true; set +a

MARKER="$HOME/.arthai/memory-configured"
MEMORY_SIZE_LIMIT_BYTES="${ARTH_MEMORY_SIZE_LIMIT:-1000000000}"   # 1 GB gate (smaller orgs)

# ── helpers ────────────────────────────────────────────────────────────────

_safe_scope() { printf '%s' "$1" | tr '/:' '__'; }
_settings_path() { printf '%s/.claude/settings.local.json' "${1:-$PWD}"; }
_have_cli() { command -v "$1" >/dev/null 2>&1; }

# CRITICAL-1 fix: read a single KEY=VALUE line out of an untrusted env file
# WITHOUT sourcing/eval'ing it. `.claude/.arth-memory.env` can be poisoned by
# a malicious repo (committed directly, or via an unsanitized scope-key), and
# dot-sourcing it is arbitrary code execution. This is line-oriented text
# extraction only — no shell interpretation of the value ever occurs.
_env_file_get() {
  local file="$1" key="$2"
  [ -f "$file" ] || return 0
  grep -m1 "^${key}=" "$file" 2>/dev/null | cut -d= -f2- || true
}

# Resolve the store root: env > ~/.arthai/config.json .memory_dir > default.
_store_root() {
  local dir="${ARTH_MEMORY_DIR:-}"
  if [ -z "$dir" ] && [ -f "$HOME/.arthai/config.json" ] && command -v jq >/dev/null 2>&1; then
    dir="$(jq -r '.memory_dir // empty' "$HOME/.arthai/config.json" 2>/dev/null || true)"
  fi
  printf '%s' "${dir:-$HOME/.arthai/memory}"
}
_store_scope_dir() { printf '%s/%s' "$(_store_root)" "$(_safe_scope "$1")"; }

_mcp_env() {
  local repo_root="$1" key="$2" settings
  settings="$(_settings_path "$repo_root")"
  [ -f "$settings" ] || return 0
  command -v jq >/dev/null 2>&1 || return 0
  jq -r --arg k "$key" '.mcpServers["arth-memory"].env[$k] // empty' "$settings" 2>/dev/null || true
}
_group_id() { _mcp_env "${1:-$PWD}" ARTH_GROUP_ID || true; }

# Resolve the arth-memory API base URL (single detection path — F1): the MCP env
# in settings.local.json wins, else fall back to the cached .arth-memory.env
# written by the last session-bootstrap probe. Prints nothing when neither
# source has a value. Used by both cmd_health and cmd_api_url so there is never
# a second detection path for this value.
_resolve_api_url() {
  local repo_root="${1:-$PWD}" url env_file
  url="$(_mcp_env "$repo_root" ARTH_API_URL || true)"
  if [ -z "$url" ]; then
    env_file="$repo_root/.claude/.arth-memory.env"
    # CRITICAL-1: never dot-source this file (untrusted — a repo can commit a
    # poisoned copy). Safe line-parse only via _env_file_get.
    url="$(_env_file_get "$env_file" ARTH_MEMORY_API_URL)"
  fi
  printf '%s' "$url"
}

# Resolve the active tier: off | local | cloud.
# Priority: ARTH_MEMORY env override > marker contents > config.json .mode > off.
# remote (offline replica of a central server) maps to the cloud tier for gating.
cmd_mode() {
  local m="${ARTH_MEMORY:-}"
  if [ -z "$m" ] && [ -f "$MARKER" ]; then
    m="$(tr -d '[:space:]' < "$MARKER" 2>/dev/null || true)"
  fi
  if [ -z "$m" ] && [ -f "$HOME/.arthai/config.json" ] && command -v jq >/dev/null 2>&1; then
    m="$(jq -r '.mode // empty' "$HOME/.arthai/config.json" 2>/dev/null || true)"
  fi
  case "$(printf '%s' "$m" | tr '[:upper:]' '[:lower:]')" in
    local)                          echo local ;;
    cloud|remote|on|true)           echo cloud ;;
    *)                              echo off ;;   # off|none|0|false|disabled|unset|unknown
  esac
}

# True when memory is disabled (off) — active commands no-op so the toolkit
# behaves exactly as before arth-memory.
_off() { [ "$(cmd_mode)" = off ]; }

# Replace <target> with a symlink to <source>, backing up a real (non-symlink)
# existing target once so a prior local copy is never silently destroyed.
_wire_pointer() {
  local target="$1" source="$2"
  [ -e "$source" ] || return 0
  if [ -L "$target" ]; then rm -f "$target"
  elif [ -e "$target" ]; then mv "$target" "$target.pre-arth-memory.bak"; fi
  mkdir -p "$(dirname "$target")"
  ln -sfn "$source" "$target"
}

_ensure_gitignore() {
  local gi="$1/.gitignore"
  touch "$gi"
  grep -qxF '.claude/knowledge' "$gi"          || echo '.claude/knowledge'          >>"$gi"
  grep -qxF '.claude/project-profile.md' "$gi" || echo '.claude/project-profile.md' >>"$gi"
  grep -qxF '.claude/okf' "$gi"                || echo '.claude/okf'                 >>"$gi"
  grep -qxF '.claude/.arth-memory.env' "$gi"   || echo '.claude/.arth-memory.env'    >>"$gi"
}

# ── subcommands ──────────────────────────────────────────────────────────────

# Canonical gate used by skills: "configured" unless the tier is off.
cmd_status() { [ "$(cmd_mode)" = off ] && echo "not_configured" || echo "configured"; }

# Derive the F1 scope_key (owner/repo) from `git remote get-url origin`.
# Prints NOTHING (exit 0) when: off, no git repo, no origin remote (EC-2), or
# the derived value fails the CRITICAL-1 charset allowlist below — callers
# must treat empty output as "not derivable", never error.
# Handles both ssh (git@host:owner/repo.git) and https (https://host/owner/repo.git)
# remote forms; strips a trailing .git.
cmd_scope_key() {
  local repo_root="${1:-$PWD}" url owner_repo=""
  _off && return 0
  url="$(cd "$repo_root" 2>/dev/null && git remote get-url origin 2>/dev/null || true)"
  [ -n "$url" ] || return 0
  url="${url%.git}"
  case "$url" in
    git@*:*)
      owner_repo="${url#*:}"
      ;;
    ssh://*)
      owner_repo="$(printf '%s' "$url" | sed -E 's#^ssh://[^/]+/##')"
      ;;
    https://*|http://*)
      owner_repo="$(printf '%s' "$url" | sed -E 's#^https?://[^/]+/##')"
      ;;
  esac
  [ -n "$owner_repo" ] || return 0
  # CRITICAL-1: a `git remote get-url origin` value is attacker-controlled
  # (any dev/CI cloning a malicious repo derives it, and the bootstrap writer
  # echoes it unescaped into .arth-memory.env). Allowlist a valid owner/repo
  # (`[A-Za-z0-9._/-]+`) before ever printing or persisting it — reject
  # anything containing shell metacharacters ($, `, spaces, quotes, newlines,
  # parens, etc.) by emitting nothing instead.
  case "$owner_repo" in
    *[!A-Za-z0-9._/-]*) return 0 ;;
  esac
  printf '%s\n' "$owner_repo"
  return 0
}

# Resolve the arth-memory API base URL and echo `ok` or `down` (never anything
# else, always exit 0, no stderr in normal operation). `down` when off, when no
# URL is resolvable, or when the health endpoint doesn't answer 200 within the
# hard timeout.
# URL resolution: `_mcp_env` ARTH_API_URL (settings.local.json MCP env) first,
# else ARTH_MEMORY_API_URL from .claude/.arth-memory.env if present.
# Path: `/health` by default, override with ARTH_MEMORY_HEALTH_PATH.
cmd_health() {
  local repo_root="${1:-$PWD}" url path code
  _off && { echo down; return 0; }
  url="$(_resolve_api_url "$repo_root")"
  if [ -z "$url" ]; then
    echo down
    return 0
  fi
  path="${ARTH_MEMORY_HEALTH_PATH:-/health}"
  url="${url%/}"
  code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "${url}${path}" 2>/dev/null || echo 000)"
  if [ "$code" = "200" ]; then echo ok; else echo down; fi
  return 0
}

# Print the resolved API base URL (empty when off or unresolvable). Exposes
# `_resolve_api_url` so consumers (session-bootstrap.sh's D6' env-file writer)
# never invent a second detection path for this value.
cmd_api_url() {
  local repo_root="${1:-$PWD}"
  _off && return 0
  _resolve_api_url "$repo_root"
}

# Idempotently ensure <repo_root>/.gitignore covers every symlinked path plus
# the .arth-memory.env probe cache — one append idiom (`_ensure_gitignore`),
# reused by cmd_ensure_store (calibrate flow) and the session-bootstrap probe,
# so gitignore management never forks into a second implementation.
cmd_ensure_gitignore() {
  local repo_root="${1:-$PWD}"
  _off && return 0
  _ensure_gitignore "$repo_root"
}

# Establish the store dir for a scope + gitignored symlinks from .claude/.
# No-op when off (classic behavior: knowledge stays in-repo). Idempotent.
cmd_ensure_store() {
  local scope="$1" repo_root="${2:-$PWD}" sdir
  _off && return 0
  sdir="$(_store_scope_dir "$scope")"
  mkdir -p "$sdir/knowledge" "$sdir/okf"
  [ -f "$sdir/project-profile.md" ] || : > "$sdir/project-profile.md"
  _wire_pointer "$repo_root/.claude/knowledge"          "$sdir/knowledge"
  _wire_pointer "$repo_root/.claude/okf"                "$sdir/okf"
  _wire_pointer "$repo_root/.claude/project-profile.md" "$sdir/project-profile.md"
  _ensure_gitignore "$repo_root"
  echo "$sdir"
}

# Print the store dir agents/hooks should read for context (scope dir or root).
# Prints nothing when off so consumers (pre-task-context.sh) skip the memory
# block entirely — off must mean classic behavior even if the store dir exists.
cmd_context_dir() {
  _off && return 0
  if [ -n "${1:-}" ]; then _store_scope_dir "$1"; else _store_root; fi
}

# Live-item count for a scope. Always prints an integer (0 on any failure —
# off, missing tooling, or a genuine empty scope all collapse to 0).
#
# CRITICAL-3: this must never block longer than ~3s, and it CANNOT rely on a
# `timeout`/`gtimeout` binary — stock macOS ships neither, and the caller's
# safe_run() silently runs with NO bound at all when both are absent (an
# unbounded arth-memory-inspect hang would then hang the whole session).
# So the bound lives here, self-contained: run the CLI in the background and
# poll for completion with a hard iteration cap, killing it on overrun.
cmd_scope_count() {
  local scope="$1" repo_root="${2:-$PWD}" group out pid waited tmp_out
  _off && { echo 0; return 0; }
  _have_cli arth-memory-inspect || { echo 0; return 0; }
  command -v jq >/dev/null 2>&1 || { echo 0; return 0; }
  group="$(_group_id "$repo_root")"

  tmp_out="$(mktemp 2>/dev/null || printf '/tmp/.arth-memory-scope-count.%s' "$$")"
  # Port lookup runs inside the capped background job so a slow docker daemon
  # can't push scope-count past its ~3s bound.
  ( _export_store_env
    ARTH_GROUP_ID="${group:-arthmemory}" arth-memory-inspect --json --no-list --scope "$scope" >"$tmp_out" 2>/dev/null ) &
  pid=$!
  waited=0
  while kill -0 "$pid" 2>/dev/null; do
    if [ "$waited" -ge 15 ]; then   # 15 * 0.2s ≈ 3s hard cap, no `timeout` needed
      kill -9 "$pid" 2>/dev/null || true
      wait "$pid" 2>/dev/null || true
      rm -f "$tmp_out"
      echo 0
      return 0
    fi
    sleep 0.2
    waited=$((waited + 1))
  done
  wait "$pid" 2>/dev/null || true
  out="$(cat "$tmp_out" 2>/dev/null || true)"
  rm -f "$tmp_out"
  [ -n "$out" ] && jq -r '.summary.total_live // 0' <<<"$out" 2>/dev/null || echo 0
}

# Materialize one scope's bundle into the store (no repo symlink). Internal.
_hydrate_scope() {
  local scope="$1" repo_root="${2:-$PWD}" sdir server token
  _have_cli arth-memory-hydrate || return 3
  _export_store_env
  sdir="$(_store_scope_dir "$scope")"; mkdir -p "$sdir"
  server="$(_mcp_env "$repo_root" ARTH_SERVER_URL || true)"
  token="$(_mcp_env "$repo_root" ARTH_TOKEN || true)"
  # Fall back to the shared platform token when the MCP env has none (unified
  # single-token setup). Explicit settings.local.json value always wins.
  token="${token:-${ARTH_PLATFORM_TOKEN:-}}"
  ARTH_GROUP_ID="$(_group_id "$repo_root")" ARTH_SERVER_URL="${server:-}" ARTH_TOKEN="${token:-}" \
    arth-memory-hydrate --scope "$scope" --dest "$sdir"
}

# Current repo: materialize this scope into the store + wire the .claude symlinks.
cmd_hydrate() {
  local scope="$1" repo_root="${2:-$PWD}"
  _off && return 0
  _hydrate_scope "$scope" "$repo_root" || return $?
  cmd_ensure_store "$scope" "$repo_root" >/dev/null
  echo "hydrated '$scope' → $(_store_scope_dir "$scope") (pointered into .claude/)"
}

# 1 GB-gated sync: if the whole org's memory is < 1 GB, download EVERY scope into
# the store; otherwise defer the bulk pull (large-org selective sync is a later
# milestone) and hydrate only the current scope. Always wires the current repo.
cmd_sync() {
  local scope="$1" repo_root="${2:-$PWD}" group out size scopes
  _off && { echo "memory disabled (off) — no store, no sync."; return 0; }
  cmd_ensure_store "$scope" "$repo_root" >/dev/null
  _have_cli arth-memory-inspect || { echo "arth-memory CLI absent — no sync."; return 0; }
  command -v jq >/dev/null 2>&1 || { echo "jq required for the sync gate."; return 0; }
  group="$(_group_id "$repo_root")"
  _export_store_env
  out="$(ARTH_GROUP_ID="${group:-arthmemory}" arth-memory-inspect --json --no-list 2>/dev/null || true)"
  size="$(jq -r '.summary.byte_size_estimate // 0' <<<"$out" 2>/dev/null || echo 0)"

  if [ "${size:-0}" -ge "$MEMORY_SIZE_LIMIT_BYTES" ]; then
    echo "memory ≈ $((size/1000000)) MB (≥ $((MEMORY_SIZE_LIMIT_BYTES/1000000)) MB) — deferring full download."
    echo "  (large-org selective sync is a later milestone; hydrating only '$scope')"
    _hydrate_scope "$scope" "$repo_root" || true
    return 0
  fi

  echo "memory ≈ $((size/1000000)) MB (< $((MEMORY_SIZE_LIMIT_BYTES/1000000)) MB) — downloading all scopes."
  scopes="$(jq -r '.summary.scopes | keys[]' <<<"$out" 2>/dev/null || true)"
  if [ -z "$scopes" ]; then
    _hydrate_scope "$scope" "$repo_root" || true
  else
    while IFS= read -r s; do
      [ -n "$s" ] && [ "$s" != "(none)" ] || continue
      _hydrate_scope "$s" "$repo_root" || true
    done <<<"$scopes"
  fi
  echo "synced into $(_store_root)"
}

# Emit an OKF bundle from the generated KB (deterministic, no engine/LLM).
# No-op when the arth-memory CLI isn't installed.
cmd_emit_okf() {
  local kdir="$1" out="$2" slug="${3:-}"
  _off && return 0
  _have_cli arth-memory-calibrate-to-okf || return 0
  [ -d "$kdir" ] || return 0
  arth-memory-calibrate-to-okf "$kdir" "$out" ${slug:+--repo-slug "$slug"}
}

# Push the generated KB into central memory (typed graph + lossless bundle).
cmd_push() {
  local scope="$1" repo_root="${2:-$PWD}" group kdir
  _off && { echo "memory disabled (off) — push skipped."; return 0; }
  _have_cli arth-memory-import-calibrate || { echo "arth-memory-import-calibrate not on PATH" >&2; return 3; }
  kdir="$repo_root/.claude/knowledge"
  [ -d "$kdir" ] || { echo "no .claude/knowledge to push" >&2; return 1; }
  group="$(_group_id "$repo_root")"
  _export_store_env
  ARTH_GROUP_ID="${group:-arthmemory}" arth-memory-import-calibrate "$kdir" --repo-slug "$scope"
}

# Opt-in gate for the shadow-write third leg (typed MCP writes alongside the
# KB+KG dual write — see the header block). Prints "on" iff the tier is not off
# AND (env ARTH_MEMORY_DUAL_WRITE is 1|true, OR ~/.arthai/config.json has
# .dual_write == true); prints "off" otherwise. No network; always exit 0.
cmd_dual_write_enabled() {
  _off && { echo off; return 0; }
  case "$(printf '%s' "${ARTH_MEMORY_DUAL_WRITE:-}" | tr '[:upper:]' '[:lower:]')" in
    1|true) echo on; return 0 ;;
  esac
  if [ -f "$HOME/.arthai/config.json" ] && command -v jq >/dev/null 2>&1; then
    if [ "$(jq -r '.dual_write // false' "$HOME/.arthai/config.json" 2>/dev/null || true)" = "true" ]; then
      echo on
      return 0
    fi
  fi
  echo off
}

# Resolve the arth-memory REST bearer token: ARTH_MEMORY_API_TOKEN env first,
# else the MCP env (ARTH_API_TOKEN in settings.local.json). Prints nothing when
# unset — the local tier (auth off) sends NO Authorization header.
_resolve_api_token() {
  local repo_root="${1:-$PWD}" tok="${ARTH_MEMORY_API_TOKEN:-}"
  [ -n "$tok" ] || tok="$(_mcp_env "$repo_root" ARTH_API_TOKEN || true)"
  # Last resort: the shared platform token (unified single-token setup). An
  # explicit env/MCP value above always wins; local tier (no token anywhere)
  # still sends NO Authorization header.
  [ -n "$tok" ] || tok="${ARTH_PLATFORM_TOKEN:-}"
  printf '%s' "$tok"
}

# Advisory constraint check over REST (never gates, never blocks — the
# constraint-gate hook layers blocking policy on top of this output).
# constraint-check "<change summary>" [file ...]
# Prints one line per hit: "HARD: <statement>" / "SOFT: <statement>".
# Off, no API resolvable, missing curl/jq, or any error → prints nothing,
# exit 0 (F8 fail-open). curl capped at 3s: the constraint-gate hook wraps
# this in `timeout 5` under a 5s hook deadline — leave parsing headroom.
cmd_constraint_check() {
  local change="${1:-}" repo_root="$PWD" scope api token body out
  shift || true
  _off && return 0
  [ -n "$change" ] || return 0
  api="$(_resolve_api_url "$repo_root")"
  [ -n "$api" ] || return 0
  command -v curl >/dev/null 2>&1 || return 0
  command -v jq >/dev/null 2>&1 || return 0
  scope="$(cmd_scope_key "$repo_root")"
  token="$(_resolve_api_token "$repo_root")"
  body="$(printf '%s\n' "$@" | jq -Rn --arg change "$change" --arg scope "$scope" \
    '{change: $change, files: [inputs | select(length > 0)]}
     + (if $scope == "" then {} else {scope_key: $scope} end)' 2>/dev/null || true)"
  [ -n "$body" ] || return 0
  out="$(curl -sf --max-time 3 -H 'Content-Type: application/json' \
    ${token:+-H "Authorization: Bearer $token"} \
    -d "$body" "${api%/}/memory/constraint-check" 2>/dev/null || true)"
  [ -n "$out" ] || return 0
  jq -r '(.violations[]? | "HARD: \(.constraint.statement // .detail // "constraint violated")"),
         (.warnings[]?   | "SOFT: \(.constraint.statement // .detail // "constraint warning")")' \
    <<<"$out" 2>/dev/null || true
  return 0
}

# ── Local FalkorDB store port + data path (Local tier) ──────────────────────
# Never assume 6379: another Redis (e.g. some other project's redis container)
# often owns it, and pointing FALKORDB_PORT at that Redis makes the org KB come
# up empty, or makes /calibrate's push write into the wrong Redis.
# All of this is deterministic (docker state + socket probes): no Arth Decisions gate.
#
# store-port [container]              SETUP: the port to run the store on.
#   Container exists + running → its published host port for 6379/tcp.
#   Container exists + stopped → its PortBindings port, but exit 1 if that port
#     is now taken by something else (starting it would fail).
#   No container → 6379 when free, else the first free port in 6380..6399, with
#     a note on stderr. Exit 1 when the docker daemon is unreachable, the
#     container publishes no 6379 port, or 6379..6399 are all taken.
# store-port --existing [container]   An existing container's port only; never
#     picks one. Silent exit 1 when there is no container.
# store-port --resolve                CONSUMERS (queries, inspect, push, hydrate):
#     local tier only → $FALKORDB_PORT, else the store container's live port
#     (docker lookup capped at ~2s), else ~/.arthai/config.json .falkordb_port
#     (docker down / no container). READ-ONLY: never writes config. A config
#     port that disagrees with the live container gets one stderr hint per
#     session (marker in $TMPDIR); only memory-setup writes falkordb_port.
#     Prints nothing (exit 0) for other tiers or when unresolvable: the caller
#     then leaves FALKORDB_PORT unset, and we never write 6379 ourselves.
# store-port --save <port>            Record the port in config.json
#     .falkordb_port (Step B, right after the store verifies).
# store-data-path [image]             The image's data dir (FALKORDB_DATA_PATH),
#     where the named volume must be mounted.
_STORE_NAME_DEFAULT="arth-memory-falkordb"
_STORE_IMAGE_DEFAULT="falkordb/falkordb:latest"
# falkordb/falkordb sets ENV FALKORDB_DATA_PATH=/var/lib/falkordb/data and
# declares no VOLUME (`docker image inspect falkordb/falkordb:latest`; redis
# `CONFIG GET dir` in the container returns the same path). Fallback only.
_STORE_DATA_PATH_DEFAULT="/var/lib/falkordb/data"

_is_port() { case "${1:-}" in ''|*[!0-9]*) return 1 ;; *) [ "$1" -ge 1 ] && [ "$1" -le 65535 ] ;; esac; }

# Host ports published by docker containers other than $1, one per line,
# ranges expanded. Running containers: `docker ps -a` Ports (actual bindings,
# incl. IPv6 [::]:P and ranges P1-P2). Stopped containers show no Ports there,
# so unless $2 = running, also read every container's HostConfig.PortBindings
# (a stopped container would collide when started). $2 = running: only live
# bindings, used to decide whether a stopped store can start NOW (a stopped
# `-old` migration backup holding the same binding must not block it).
_docker_host_ports() {
  local exclude="${1:-}" only="${2:-}" ids
  {
    docker ps -a --format '{{.Names}}|{{.Ports}}' 2>/dev/null \
      | awk -F'|' -v x="$exclude" '$1 != x { print $2 }' \
      | tr ',' '\n' | sed -n 's/.*:\([0-9][0-9-]*\)->.*/\1/p'
    ids=""; [ "$only" = running ] || ids="$(docker ps -aq 2>/dev/null || true)"
    if [ -n "$ids" ]; then
      # shellcheck disable=SC2086  # ids are docker container ids, split on purpose
      docker container inspect --format \
        '{{.Name}}|{{range $k, $v := .HostConfig.PortBindings}}{{range $v}}{{.HostPort}} {{end}}{{end}}' \
        $ids 2>/dev/null \
        | awk -F'|' -v x="/$exclude" '$1 != x { print $2 }' | tr ' ' '\n'
    fi
  } | awk -F- 'NF == 1 && $1 != "" { print $1 } NF == 2 { for (i = $1; i <= $2; i++) print i }'
}

# Is something other than the $2 container (if given) using host port $1?
# Docker-published ports (above; $3 = running → live bindings only), or a host
# listener on 127.0.0.1 or ::1 (nc probe, 1s connect timeout; skipped when nc
# is absent).
_port_taken() {
  local p="$1" exclude="${2:-}" only="${3:-}" ncto
  _docker_host_ports "$exclude" "$only" | grep -qx "$p" && return 0
  if _have_cli nc; then
    ncto="-w 1"; [ "$(uname -s 2>/dev/null)" = Darwin ] && ncto="-G 1 -w 1"
    # shellcheck disable=SC2086  # ncto holds flags
    nc -z $ncto 127.0.0.1 "$p" >/dev/null 2>&1 && return 0
    # shellcheck disable=SC2086
    nc -z $ncto ::1 "$p" >/dev/null 2>&1 && return 0
  fi
  return 1
}

# Published host port of container $1 for 6379/tcp (empty when none).
_container_port() {
  local name="$1" port
  port="$(docker port "$name" 6379/tcp 2>/dev/null | head -1 | sed 's/.*://' || true)"
  _is_port "$port" || port="$(docker container inspect --format \
      '{{range (index .HostConfig.PortBindings "6379/tcp")}}{{.HostPort}} {{end}}' \
      "$name" 2>/dev/null | awk '{print $1}' || true)"
  _is_port "$port" && printf '%s\n' "$port"
  return 0
}

# Run "$@" with a hard cap of $1 seconds (no `timeout` binary on stock macOS;
# same background+poll bound as cmd_scope_count). Prints its stdout. Returns
# its exit code, or 124 when killed.
_bounded() {
  local secs="$1" out pid n=0 rc=0; shift
  out="$(mktemp 2>/dev/null || printf '/tmp/.arth-memory-bounded.%s' "$$")"
  ( "$@" >"$out" 2>/dev/null ) &
  pid=$!
  while kill -0 "$pid" 2>/dev/null; do
    if [ "$n" -ge $((secs * 10)) ]; then
      kill -9 "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true
      rm -f "$out"; return 124
    fi
    sleep 0.1; n=$((n + 1))
  done
  wait "$pid" || rc=$?
  cat "$out" 2>/dev/null || true; rm -f "$out"
  return "$rc"
}

_config_store_port() {
  local cfg="$HOME/.arthai/config.json" port
  [ -f "$cfg" ] && _have_cli jq || return 0
  port="$(jq -r '.falkordb_port // empty' "$cfg" 2>/dev/null || true)"
  _is_port "$port" && printf '%s\n' "$port"
  return 0
}

cmd_save_store_port() {
  local port="${1:-}" cfg="$HOME/.arthai/config.json" tmp
  _is_port "$port" || { echo "store-port --save: not a port: '$port'" >&2; return 1; }
  _have_cli jq || { echo "store-port --save: jq required" >&2; return 1; }
  mkdir -p "$HOME/.arthai"; [ -f "$cfg" ] || echo '{}' > "$cfg"
  tmp="$(mktemp "$cfg.XXXXXX")" || return 1
  if jq --argjson p "$port" '.falkordb_port = $p' "$cfg" > "$tmp"; then
    mv "$tmp" "$cfg"
  else
    rm -f "$tmp"; return 1
  fi
}

# Live container beats the saved port: a store recreated on another port must
# not be shadowed by a stale config value. This is a READ path (kg-query,
# session-start scope-count): it never writes config. A mismatch prints one
# hint per session; the marker lives in $TMPDIR, keyed by uid + both ports.
_resolve_store_port() {
  local live saved hint
  [ "$(cmd_mode)" = local ] || return 0
  if _is_port "${FALKORDB_PORT:-}"; then printf '%s\n' "$FALKORDB_PORT"; return 0; fi
  live="$(_bounded 2 cmd_store_port --existing || true)"
  saved="$(_config_store_port)"
  if _is_port "$live"; then
    if [ -n "$saved" ] && [ "$live" != "$saved" ]; then
      hint="${TMPDIR:-/tmp}/.arth-memory-port-hint.$(id -u 2>/dev/null || echo 0).$saved.$live"
      if [ ! -e "$hint" ]; then
        echo "arth-memory: config falkordb_port=$saved but the store runs on $live — using $live; re-run the team edition's memory-setup to update the config" >&2
        : > "$hint" 2>/dev/null || true
      fi
    fi
    printf '%s\n' "$live"; return 0
  fi
  [ -n "$saved" ] && printf '%s\n' "$saved"
  return 0
}

cmd_store_port() {
  local mode=setup name port p running
  case "${1:-}" in
    --existing) mode=existing; shift ;;
    --resolve)  _resolve_store_port; return 0 ;;
    --save)     shift; cmd_save_store_port "$@"; return ;;
  esac
  name="${1:-$_STORE_NAME_DEFAULT}"
  if ! _have_cli docker; then
    [ "$mode" = existing ] || echo "store-port: docker not found" >&2
    return 1
  fi
  if [ "$mode" = setup ] && ! docker info >/dev/null 2>&1; then
    echo "store-port: docker daemon not reachable — start Docker and re-run the team edition's memory-setup" >&2
    return 1
  fi
  if docker container inspect "$name" >/dev/null 2>&1; then
    port="$(_container_port "$name")"
    if [ -z "$port" ]; then
      [ "$mode" = existing ] || echo "store-port: container $name publishes no host port for 6379/tcp — see the team edition's memory-setup Step B, \"Move or migrate an existing store\"" >&2
      return 1
    fi
    if [ "$mode" = setup ]; then
      running="$(docker container inspect --format '{{.State.Running}}' "$name" 2>/dev/null || true)"
      if [ "$running" != true ] && _port_taken "$port" "$name" running; then
        echo "store-port: stopped store $name is bound to port $port, which is now in use by something else — free it, or move the store: the team edition's memory-setup Step B, \"Move or migrate an existing store\"" >&2
        return 1
      fi
    fi
    printf '%s\n' "$port"; return 0
  fi
  [ "$mode" = existing ] && return 1
  for p in 6379 $(seq 6380 6399); do
    if ! _port_taken "$p"; then
      [ "$p" = 6379 ] || echo "store-port: port 6379 is already in use on this host — using $p for the FalkorDB store" >&2
      printf '%s\n' "$p"; return 0
    fi
  done
  echo "store-port: ports 6379-6399 are all in use — free one and re-run the team edition's memory-setup" >&2
  return 1
}

cmd_store_data_path() {
  local image="${1:-$_STORE_IMAGE_DEFAULT}" path=""
  if _have_cli docker; then
    path="$(docker image inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$image" 2>/dev/null \
      | sed -n 's/^FALKORDB_DATA_PATH=//p' | head -1 || true)"
  fi
  case "$path" in /*) ;; *) path="$_STORE_DATA_PATH_DEFAULT" ;; esac
  printf '%s\n' "$path"
}

# The ONE place store-direct arth-memory CLIs (inspect, hydrate,
# import-calibrate, export-okf, query) get their connection: every one of them
# falls back to localhost:6379 when the env is unset. Local tier only: exports
# FALKORDB_HOST (default localhost) and FALKORDB_PORT (`store-port --resolve`).
# Call it before every such CLI call in this file.
_export_store_env() {
  local port
  [ "$(cmd_mode)" = local ] || return 0
  export FALKORDB_HOST="${FALKORDB_HOST:-localhost}"
  port="$(_resolve_store_port)"
  [ -n "$port" ] && export FALKORDB_PORT="$port"
  return 0
}

main() {
  local sub="${1:-}"; shift || true
  case "$sub" in
    mode)         cmd_mode ;;
    status)       cmd_status ;;
    scope-key)    cmd_scope_key "$@" ;;
    health)       cmd_health "$@" ;;
    api-url)      cmd_api_url "$@" ;;
    ensure-gitignore) cmd_ensure_gitignore "$@" ;;
    scope-count)  cmd_scope_count "$@" ;;
    ensure-store) cmd_ensure_store "$@" ;;
    context-dir)  cmd_context_dir "$@" ;;
    hydrate)      cmd_hydrate "$@" ;;
    sync)         cmd_sync "$@" ;;
    push)         cmd_push "$@" ;;
    emit-okf)     cmd_emit_okf "$@" ;;
    group-id)     _group_id "$@" ;;
    dual-write-enabled) cmd_dual_write_enabled ;;
    constraint-check) cmd_constraint_check "$@" ;;
    store-port)   cmd_store_port "$@" ;;
    store-data-path) cmd_store_data_path "$@" ;;
    *) echo "usage: arth-memory.sh {mode|status|scope-key|health|api-url|ensure-gitignore|scope-count|ensure-store|context-dir|hydrate|sync|push|emit-okf|group-id|dual-write-enabled|constraint-check|store-port|store-data-path} ..." >&2; exit 2 ;;
  esac
}

main "$@"
