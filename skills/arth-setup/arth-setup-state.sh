#!/usr/bin/env bash
# arth-setup-state.sh — state detection for /arth-setup. Read-only, fail-open:
# every probe has a short timeout, prints one line, and exits 0.
#
# Usage:
#   arth-setup-state.sh edition        -> "open" | "pro"
#   arth-setup-state.sh intelligence   -> "<status> endpoint=<url|none> reason=<text>"
#   arth-setup-state.sh router         -> "<status> endpoint=<url|none> reason=<text>"   (pro only)
#   arth-setup-state.sh dashboard      -> "http://127.0.0.1:<port>" or nothing: the host
#                                         port the container publishing the configured
#                                         engine port maps to the dashboard (:3000)
#
# Edition: the open build does not ship skills/memory-setup or
# skills/router-setup (pro.manifest drops both), so "open" means BOTH are
# absent next to this skill; either one present means "pro". Two layouts:
#   clone / repo:  <root>/skills/arth-setup/arth-setup-state.sh  -> <root>/skills/<name>/SKILL.md
#   plugin:        <plugin>/commands/arth-setup-state.sh         -> <plugin>/commands/<name>.md
#
# Status for intelligence:
#   unconfigured  this HOME has no OTEL endpoint configured (nothing probed)
#   down          configured, but the endpoint's /api/health is not {"ok": true}
#   foreign       something healthy answers on a loopback endpoint, but it is
#                 not the Arth stack from THIS HOME's ~/.arthai/docker-compose.yml
#   up            configured, healthy and (loopback) our container
#
# The endpoint is the CONFIGURED one: OTEL_EXPORTER_OTLP_ENDPOINT from the env
# block of ~/.claude/settings.json, else from <repo>/.claude/settings.local.json,
# else from <repo>/.claude/.arth-otel.env. Never a hard-coded localhost:4319.
set -u

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)"
REPO_ROOT="${ARTH_SETUP_REPO_ROOT:-$(git rev-parse --show-toplevel 2>/dev/null || pwd)}"
SETTINGS="$HOME/.claude/settings.json"

edition() {
    local n
    for n in memory-setup router-setup; do
        if [ -f "$HERE/../$n/SKILL.md" ] || [ -f "$HERE/$n.md" ]; then echo pro; return; fi
    done
    echo open
}

# json_env_key FILE KEY -> value of .env[KEY] in a JSON settings file, or empty.
json_env_key() {
    [ -f "$1" ] || return 0
    python3 - "$1" "$2" <<'PY' 2>/dev/null || true
import json, sys
try:
    v = json.load(open(sys.argv[1])).get("env", {}).get(sys.argv[2], "")
    print(v if isinstance(v, str) else "")
except Exception:
    pass
PY
}

# env_file_key FILE KEY -> value of KEY=... in a dotenv file (quotes stripped).
env_file_key() {
    [ -f "$1" ] || return 0
    grep -E "^(export )?$2=" "$1" 2>/dev/null | head -1 | sed -E "s/^(export )?$2=//; s/^[\"']//; s/[\"']$//"
}

# health_ok URL -> 0 when GET URL returns a JSON object with "ok": true.
health_ok() {
    local body
    body="$(curl -fsS --max-time 3 "$1" 2>/dev/null)" || return 1
    python3 -c 'import json,sys; d=json.loads(sys.argv[1]); sys.exit(0 if isinstance(d,dict) and d.get("ok") is True else 1)' "$body" 2>/dev/null
}

# url_host_port URL -> "host port" (port defaults from the scheme).
url_host_port() {
    python3 - "$1" <<'PY' 2>/dev/null || true
import sys, urllib.parse
u = urllib.parse.urlparse(sys.argv[1])
print(u.hostname or "", u.port or (443 if u.scheme == "https" else 80))
PY
}

# ours_on_port PORT -> 0 when a running container that publishes PORT was
# started from THIS HOME's ~/.arthai/docker-compose.yml (compose labels).
ours_on_port() {
    command -v docker >/dev/null 2>&1 || return 1
    local want files
    want="$(cd "$HOME/.arthai" 2>/dev/null && pwd -P)/docker-compose.yml"
    files="$(docker ps --filter "publish=$1" --format '{{.Label "com.docker.compose.project.config_files"}}' 2>/dev/null)" || return 1
    [ -n "$files" ] || return 1
    printf '%s\n' "$files" | tr ',' '\n' | while IFS= read -r f; do
        [ -n "$f" ] || continue
        [ "$(cd "$(dirname "$f")" 2>/dev/null && pwd -P)/$(basename "$f")" = "$want" ] && echo yes
    done | grep -q yes
}

# configured_ep -> "<endpoint>\t<source file>" for the configured OTEL endpoint, or nothing.
configured_ep() {
    local ep src
    ep="$(json_env_key "$SETTINGS" OTEL_EXPORTER_OTLP_ENDPOINT)"; src="$SETTINGS"
    if [ -z "$ep" ]; then ep="$(json_env_key "$REPO_ROOT/.claude/settings.local.json" OTEL_EXPORTER_OTLP_ENDPOINT)"; src="$REPO_ROOT/.claude/settings.local.json"; fi
    if [ -z "$ep" ]; then ep="$(env_file_key "$REPO_ROOT/.claude/.arth-otel.env" OTEL_EXPORTER_OTLP_ENDPOINT)"; src="$REPO_ROOT/.claude/.arth-otel.env"; fi
    [ -n "$ep" ] && printf '%s\t%s\n' "$ep" "$src"
    return 0
}

intelligence() {
    local ep src host port
    IFS=$'\t' read -r ep src <<<"$(configured_ep)"
    if [ -z "$ep" ]; then
        echo "unconfigured endpoint=none reason=no OTEL endpoint in this HOME's settings"
        return
    fi
    ep="${ep%/}"
    if ! health_ok "$ep/api/health"; then
        echo "down endpoint=$ep reason=$ep/api/health is not {\"ok\": true} (from $src)"
        return
    fi
    read -r host port <<<"$(url_host_port "$ep")"
    case "$host" in
        127.0.0.1|localhost|::1)
            if [ ! -f "$HOME/.arthai/docker-compose.yml" ]; then
                echo "foreign endpoint=$ep reason=no ~/.arthai/docker-compose.yml in this HOME; the service on :$port is not this setup's"
            elif ! docker info >/dev/null 2>&1; then
                echo "foreign endpoint=$ep reason=docker is not reachable, so the service on :$port cannot be confirmed as this HOME's stack"
            elif ours_on_port "$port"; then
                echo "up endpoint=$ep reason=arth stack from ~/.arthai/docker-compose.yml"
            else
                echo "foreign endpoint=$ep reason=the service on :$port was not started from this HOME's ~/.arthai/docker-compose.yml"
            fi ;;
        *)
            echo "up endpoint=$ep reason=configured remote endpoint is healthy" ;;
    esac
}

# The dashboard is published by the same container as the engine (compose
# service `intelligence`: engine :4319, dashboard :3000). Read the host port
# Docker actually maps to container :3000 on the container that publishes the
# configured engine port, so a stack moved off the defaults (e.g. engine 4329,
# dashboard 3110) prints its real URL. Prints nothing when it cannot tell.
dashboard() {
    local ep src host port ports
    IFS=$'\t' read -r ep src <<<"$(configured_ep)"
    [ -n "$ep" ] || return 0
    read -r host port <<<"$(url_host_port "${ep%/}")"
    case "$host" in 127.0.0.1|localhost|::1) ;; *) return 0 ;; esac
    command -v docker >/dev/null 2>&1 || return 0
    ports="$(docker ps --filter "publish=$port" --format '{{.Ports}}' 2>/dev/null)" || return 0
    printf '%s\n' "$ports" | tr ',' '\n' | sed -nE 's#^ *(127\.0\.0\.1|0\.0\.0\.0|\[?::1?\]?):([0-9]+)->3000/tcp *$#http://127.0.0.1:\2#p' | head -1
}

router() {
    local ep
    ep="$(json_env_key "$SETTINGS" ARTH_ROUTER_URL)"
    if [ -z "$ep" ]; then
        echo "unconfigured endpoint=none reason=no ARTH_ROUTER_URL in ~/.claude/settings.json"
        return
    fi
    ep="${ep%/}"
    if curl -fsS --max-time 2 "$ep/health" >/dev/null 2>&1; then
        echo "up endpoint=$ep reason=configured router answers /health"
    else
        echo "down endpoint=$ep reason=$ep/health did not answer"
    fi
}

case "${1:-}" in
    edition)      edition ;;
    intelligence) intelligence ;;
    router)       router ;;
    dashboard)    dashboard ;;
    *) echo "usage: arth-setup-state.sh edition|intelligence|router|dashboard" >&2; exit 2 ;;
esac
exit 0
