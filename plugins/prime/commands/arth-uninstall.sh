#!/usr/bin/env bash
# arth-uninstall.sh — the mechanical parts of `/arth-setup uninstall`.
# The skill confirms with the user first; this script only does what it is told.
#
# Usage:
#   arth-uninstall.sh down                 stop the ~/.arthai stack (keeps data; never -v)
#   arth-uninstall.sh volumes              list the stack's REAL volume names, one per line
#   arth-uninstall.sh purge-volumes        remove those volumes and verify each is gone
#   arth-uninstall.sh settings <product>   remove the keys setup added to ~/.claude/settings.json
#                                          (product: intelligence | router | memory | all),
#                                          after a timestamped backup
#
# Volumes: Compose prefixes volume names with the project name (the directory
# name of ~/.arthai, i.e. "arthai"), so the volume declared as `arthai_data` is
# really `arthai_arthai_data`. The real names come from the volumes labelled
# with this stack's compose project, never from a hard-coded name.
#
# Settings: intelligence keys are removed only when the block is ours:
# OTEL_EXPORTER_OTLP_ENDPOINT is a loopback :4319 endpoint, or equals the
# endpoint in <repo>/.claude/.arth-otel.env. Each fixed-value key is removed
# only if it still holds the value /otel-setup writes. Any other key is kept.
set -euo pipefail

ARTHAI_DIR="$HOME/.arthai"
COMPOSE="$ARTHAI_DIR/docker-compose.yml"
SETTINGS="$HOME/.claude/settings.json"
REPO_ROOT="${ARTH_SETUP_REPO_ROOT:-$(git rev-parse --show-toplevel 2>/dev/null || pwd)}"

# Compose file arguments (bash 3.2 compatible: no mapfile).
CF=(-f "$COMPOSE")
[ -f "$ARTHAI_DIR/docker-compose.override.yml" ] && CF+=(-f "$ARTHAI_DIR/docker-compose.override.yml")

project_name() {
    local name
    name="$(docker compose --project-directory "$ARTHAI_DIR" "${CF[@]}" config --format json 2>/dev/null \
        | python3 -c 'import json,sys; print(json.load(sys.stdin).get("name",""))' 2>/dev/null || true)"
    # Fallback: Compose's default project name is the directory name, lowercased,
    # without characters other than [a-z0-9_-] (".arthai" -> "arthai").
    [ -n "$name" ] || name="$(basename "$ARTHAI_DIR" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9_-')"
    printf '%s\n' "$name"
}

cmd_down() {
    if [ ! -f "$COMPOSE" ]; then echo "no $COMPOSE: nothing to stop"; return 0; fi
    command -v docker >/dev/null 2>&1 || { echo "docker not found: nothing to stop"; return 0; }
    docker compose --project-directory "$ARTHAI_DIR" "${CF[@]}" down
    echo "stopped the ~/.arthai stack (data volumes kept)"
}

cmd_volumes() {
    command -v docker >/dev/null 2>&1 || return 0
    [ -f "$COMPOSE" ] || return 0
    local p declared v logical
    p="$(project_name)"
    # Only volumes this compose file declares (logical names), so a volume some
    # other "arthai"-named project created is never listed.
    declared="$(docker compose --project-directory "$ARTHAI_DIR" "${CF[@]}" config --volumes 2>/dev/null || true)"
    [ -n "$declared" ] || return 0
    docker volume ls -q --filter "label=com.docker.compose.project=$p" 2>/dev/null | sort -u | while IFS= read -r v; do
        [ -n "$v" ] || continue
        logical="$(docker volume inspect --format '{{index .Labels "com.docker.compose.volume"}}' "$v" 2>/dev/null || true)"
        if printf '%s\n' "$declared" | grep -qxF -- "$logical"; then printf '%s\n' "$v"; fi
    done
}

cmd_purge_volumes() {
    local vols v left=0
    vols="$(cmd_volumes)"
    if [ -z "$vols" ]; then echo "no volumes found for the ~/.arthai stack"; return 0; fi
    while IFS= read -r v; do
        [ -n "$v" ] || continue
        docker volume rm "$v" >/dev/null 2>&1 || true
        if docker volume inspect "$v" >/dev/null 2>&1; then
            echo "NOT removed: $v (still exists; is a container still using it?)"; left=1
        else
            echo "removed: $v"
        fi
    done <<<"$vols"
    return "$left"
}

cmd_settings() {
    local product="${1:-}"
    case "$product" in intelligence|router|memory|all) ;; *)
        echo "usage: arth-uninstall.sh settings intelligence|router|memory|all" >&2; return 2 ;; esac
    [ -f "$SETTINGS" ] || { echo "no $SETTINGS: nothing to remove"; return 0; }
    local env_ep=""
    if [ -f "$REPO_ROOT/.claude/.arth-otel.env" ]; then
        env_ep="$(grep -E '^(export )?OTEL_EXPORTER_OTLP_ENDPOINT=' "$REPO_ROOT/.claude/.arth-otel.env" | head -1 \
            | sed -E 's/^(export )?OTEL_EXPORTER_OTLP_ENDPOINT=//; s/^["'\'']//; s/["'\'']$//' || true)"
    fi
    python3 - "$SETTINGS" "$product" "$env_ep" <<'PY'
import json, os, shutil, sys, time, urllib.parse
path, product, env_ep = sys.argv[1], sys.argv[2], sys.argv[3].rstrip("/")
with open(path) as f:
    data = json.load(f)
env = data.get("env")
if not isinstance(env, dict):
    print("no env block: nothing to remove"); sys.exit(0)

def ours(ep):
    if not isinstance(ep, str) or not ep:
        return False
    ep = ep.rstrip("/")
    if env_ep and ep == env_ep:
        return True
    u = urllib.parse.urlparse(ep)
    return u.hostname in ("localhost", "127.0.0.1", "::1") and u.port == 4319

remove = []
if product in ("intelligence", "all") and ours(env.get("OTEL_EXPORTER_OTLP_ENDPOINT")):
    fixed = {
        "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
        "OTEL_EXPORTER_OTLP_PROTOCOL": "http/json",
        "OTEL_METRICS_EXPORTER": "otlp",
        "OTEL_LOGS_EXPORTER": "otlp",
        "OTEL_TRACES_EXPORTER": "otlp",
    }
    remove.append("OTEL_EXPORTER_OTLP_ENDPOINT")
    remove += [k for k, v in fixed.items() if env.get(k) == v]
    h = env.get("OTEL_EXPORTER_OTLP_HEADERS")
    if isinstance(h, str) and h.startswith("Authorization=Bearer"):
        remove.append("OTEL_EXPORTER_OTLP_HEADERS")
if product in ("router", "all"):
    remove += [k for k in ("ARTH_ROUTER_URL", "ARTH_ROUTER_API_TOKEN", "ARTH_ORG") if k in env]
if product in ("memory", "all"):
    remove += [k for k in ("FALKORDB_PORT",) if k in env]

if not remove:
    print("nothing of ours in " + path); sys.exit(0)

stamp = time.strftime("%Y%m%d-%H%M%S")
bak = f"{path}.bak-arth-uninstall-{stamp}"
n = 1
while os.path.exists(bak):
    bak = f"{path}.bak-arth-uninstall-{stamp}-{n}"; n += 1
shutil.copy2(path, bak)
for k in remove:
    env.pop(k, None)
tmp = path + ".tmp-arth-uninstall"
with open(tmp, "w") as f:
    json.dump(data, f, indent=2)
    f.write("\n")
os.chmod(tmp, os.stat(path).st_mode & 0o777)
os.replace(tmp, path)
print("backup: " + bak)
for k in remove:
    print("removed: " + k)
PY
}

case "${1:-}" in
    down)          cmd_down ;;
    volumes)       cmd_volumes ;;
    purge-volumes) cmd_purge_volumes ;;
    settings)      shift; cmd_settings "$@" ;;
    *) echo "usage: arth-uninstall.sh down|volumes|purge-volumes|settings <product>" >&2; exit 2 ;;
esac
