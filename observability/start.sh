#!/bin/bash
# start.sh: start the local Grafana/OTLP stack with a generated admin password.
#
# Grafana's built-in default is admin/admin. On first run this writes a random
# GF_SECURITY_ADMIN_PASSWORD to observability/.env (mode 600, gitignored) and
# never prints it. Read it with: grep GF_SECURITY_ADMIN_PASSWORD observability/.env
#
# Grafana applies that variable only when its database is first created. If the
# otel_data volume already exists (an older install, or .env was deleted), the
# new password is written into the existing database with
# `grafana cli admin reset-admin-password`, so the password in .env always works.
#
# The stack is started through the start gate (skills/otel-setup/compose-loopback.py
# up), which refuses anything published beyond 127.0.0.1.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
HERE="$(pwd -P)"
umask 077

CL=""
for c in "$HERE/../skills/otel-setup/compose-loopback.py" \
         "${CLAUDE_PLUGIN_ROOT:+$CLAUDE_PLUGIN_ROOT/commands/compose-loopback.py}" \
         "$HOME/.claude-agents/skills/otel-setup/compose-loopback.py"; do
    [ -n "$c" ] && [ -f "$c" ] && { CL="$c"; break; }
done
if [ -z "$CL" ]; then
    echo "BLOCKED: compose-loopback.py (the start gate) not found; not starting." >&2
    exit 127
fi

generated=0
if ! grep -qE '^GF_SECURITY_ADMIN_PASSWORD=.+' .env 2>/dev/null; then
    pw="$(od -An -tx1 -N16 /dev/urandom | tr -d ' \n')"   # 128 random bits, 32 hex chars
    [ "${#pw}" -eq 32 ] || { echo "could not generate a password" >&2; exit 1; }
    # Don't glue our line onto a last line that has no newline.
    if [ -s .env ] && [ "$(tail -c 1 .env | od -An -c | tr -d ' ')" != '\n' ]; then
        printf '\n' >> .env
    fi
    printf 'GF_SECURITY_ADMIN_PASSWORD=%s\n' "$pw" >> .env
    chmod 600 .env
    generated=1
    echo "Generated a Grafana admin password in observability/.env (user: admin)."
fi

# Did Grafana's database already exist before this start?
vol="$(docker compose -f "$HERE/docker-compose.yml" config --format json 2>/dev/null \
    | python3 -c 'import json,sys; print(json.load(sys.stdin)["volumes"]["otel_data"]["name"])' 2>/dev/null || true)"
existed=0
[ -n "$vol" ] && docker volume inspect "$vol" >/dev/null 2>&1 && existed=1

python3 "$CL" up "$HERE/docker-compose.yml" "$@"

if [ "$generated" = 1 ] && [ "$existed" = 1 ]; then
    pw="$(sed -n 's/^GF_SECURITY_ADMIN_PASSWORD=//p' .env | tail -1)"
    for _ in $(seq 1 30); do
        if printf '%s' "$pw" | docker exec -i -e GF_PATHS_DATA=/data/grafana/data claude-agents-otel \
            /otel-lgtm/grafana/bin/grafana cli --homepath /otel-lgtm/grafana \
            admin reset-admin-password --password-from-stdin >/dev/null 2>&1; then
            echo "Existing Grafana data found: the admin password was changed to the new one in observability/.env."
            exit 0
        fi
        sleep 2
    done
    echo "WARNING: could not set the new admin password in the existing Grafana database." >&2
    echo "  Run: grep GF_SECURITY_ADMIN_PASSWORD observability/.env | cut -d= -f2- | docker exec -i -e GF_PATHS_DATA=/data/grafana/data claude-agents-otel /otel-lgtm/grafana/bin/grafana cli --homepath /otel-lgtm/grafana admin reset-admin-password --password-from-stdin" >&2
    exit 1
fi
