#!/usr/bin/env bash
# arth-keys.sh — store, list and remove provider keys in ~/.arthai/.env
# WITHOUT the value ever passing through a Claude Code chat.
#
# Why this exists: /arth-setup (decisions-setup, provider-setup) used to prompt for a
# key with a non-echoing `read -rs` from inside the assistant's Bash tool. That
# tool has no TTY, so the read never happened and people pasted keys into the
# chat — where they land in the transcript, logs and any LLM prompt. The setup
# skills now print the exact command below for the USER to run in their own
# terminal; the assistant only ever detects the key by NAME afterwards.
#
# Usage (run in your own terminal, never inside the chat):
#   bash ~/.claude-agents/scripts/arth-keys.sh set   <NAME>   # symlink install
#   bash "$CLAUDE_PLUGIN_ROOT/scripts/arth-keys.sh" set <NAME> # plugin install
#   … wizard | list | unset <NAME> | --help
#
# Contract:
#   wizard [NAME…] walks the known names (online decisions, Cloudflare pair, Vercel,
#                 Fireworks, … or the names given) one at a time: shows which
#                 are already stored, prompts for each with hidden input, an
#                 empty answer skips that name. Same storage rules as `set`.
#   set   <NAME>  prompts with `read -rs` (hidden input) on a terminal; with no
#                 terminal (a pipe, a test) it reads ONE line from stdin — still
#                 never echoed. Rejects an empty value. Writes/replaces the
#                 `NAME=value` line in ~/.arthai/.env (umask 177, chmod 600,
#                 grep -v + append + mv) and prints `stored NAME (value hidden)`.
#   list          prints the NAMES present in ~/.arthai/.env, never values.
#   unset <NAME>  removes the line.
#   Exit 0 on success, 2 on usage/validation errors. No value is ever printed.
set -euo pipefail

ARTHAI_DIR="${HOME}/.arthai"
ENV_FILE="${ARTHAI_DIR}/.env"

usage() {
    cat <<'EOF'
arth-keys.sh — put a provider key in ~/.arthai/.env without pasting it into a chat

USAGE (run this in your own terminal — never as a chat message)
  bash ~/.claude-agents/scripts/arth-keys.sh set <NAME>           # symlink install
  bash "$CLAUDE_PLUGIN_ROOT/scripts/arth-keys.sh" set <NAME>      # plugin install
  bash ~/.claude-agents/scripts/arth-keys.sh wizard                # all known keys, one after another
  bash ~/.claude-agents/scripts/arth-keys.sh list
  bash ~/.claude-agents/scripts/arth-keys.sh unset <NAME>

SUBCOMMANDS
  set <NAME>    prompt for the value with hidden input (read -rs), validate it is
                non-empty, write or replace NAME=value in ~/.arthai/.env (mode 600).
                Prints "stored NAME (value hidden)". The value is never echoed.
  wizard [NAME…]
                the easy way to enter several keys: walks TYPESAFE_API_KEY,
                CLOUDFLARE_API_TOKEN, CLOUDFLARE_ACCOUNT_ID, AI_GATEWAY_API_KEY and
                FIREWORKS_API_KEY (or the names you list) one at a time, shows
                which are already stored, prompts for each with hidden input;
                press Enter to skip a name. Ends with the `list` view.
  list          print the names present in ~/.arthai/.env (never the values)
  unset <NAME>  remove NAME from ~/.arthai/.env
  --help        this text

KNOWN NAMES (the setup skills tell you which one they need)
  TYPESAFE_API_KEY         decisions (Arth Decisions) — the direct online backend, the primary
                           get it: https://typesafe.ai → API keys
  CLOUDFLARE_API_TOKEN     decisions — Cloudflare Workers AI backup (needs both)
                           get it: dash.cloudflare.com → My Profile → API Tokens → Create Token
                           → "Workers AI" template (Account · Workers AI · Read); shown once
  CLOUDFLARE_ACCOUNT_ID    decisions — Cloudflare Workers AI backup (needs both)
                           get it: the 32-hex id after dash.cloudflare.com/ in any dashboard
                           URL, or "Account ID" in the Workers & Pages overview sidebar
  AI_GATEWAY_API_KEY       decisions — Vercel AI Gateway backup
                           get it: vercel.com → your team → AI Gateway → API keys
  FIREWORKS_API_KEY        execution lane via Fireworks (DeepSeek, Qwen, Kimi, GLM)
                           get it: fireworks.ai → API keys
  DEEPSEEK_API_KEY         execution lane — DeepSeek direct
  DASHSCOPE_API_KEY        execution lane — Qwen direct (DashScope)
  MOONSHOT_API_KEY         execution lane — Kimi direct (Moonshot)
  GLM_API_KEY              execution lane — GLM direct (Zhipu)
  NEXUS_FIREWORKS_API_KEY  eval arm C only — Fireworks Nexus Auto (a Nexus key; a Fireworks platform key is refused)
                           get it: your Nexus account. The Phase 4 launcher reads it from Keychain, not this file
  Any other `auth_env` named in providers/*.yml works the same way.

NOTES
  A NAME is [A-Z][A-Z0-9_]*. Nothing here reads a value back out: the setup
  skills, the Arth Decisions wrapper and the provider registry read ~/.arthai/.env
  themselves and only ever mention the name. A new Claude Code session is
  needed for `printenv NAME` to see it; the skills detect it in the file at once.
EOF
}

die() {
    echo "arth-keys: $*" >&2
    exit 2
}

valid_name() {
    [[ "$1" =~ ^[A-Z][A-Z0-9_]*$ ]]
}

ensure_env_file() {
    # The directory needs its execute bit (700) or a non-root user cannot
    # enter it — umask 177 would create it as 600. Files are created at 600.
    umask 077
    mkdir -p "$ARTHAI_DIR"
    umask 177
    [ -e "$ENV_FILE" ] || : > "$ENV_FILE"
    [ -L "$ENV_FILE" ] && die "$ENV_FILE is a symlink — refusing to write through it"
    chmod 600 "$ENV_FILE"
}

cmd_set() {
    local name="${1:-}"
    [ -n "$name" ] || die "set needs a NAME (see --help)"
    valid_name "$name" || die "invalid NAME '$name' — use [A-Z][A-Z0-9_]*"
    [ "$#" -le 1 ] || die "set takes exactly one argument, the NAME — never pass the value on the command line (it would land in shell history)"

    local value=""
    if [ -t 0 ]; then
        # Terminal: hidden input, no echo, no history.
        printf 'Paste your %s (input hidden): ' "$name" > /dev/tty
        IFS= read -rs value < /dev/tty || true
        printf '\n' > /dev/tty
    else
        # No terminal (a pipe, a test harness): one line from stdin, still never echoed.
        IFS= read -r value || true
    fi
    # Strip a trailing CR (Windows terminals / pasted text) and surrounding whitespace.
    value="${value%$'\r'}"
    value="${value#"${value%%[![:space:]]*}"}"
    value="${value%"${value##*[![:space:]]}"}"
    [ -n "$value" ] || die "empty value — nothing stored for $name"
    case "$value" in
        *$'\n'*) die "value contains a newline — nothing stored for $name" ;;
    esac

    ensure_env_file
    umask 177
    # Same read-merge-write sequence the setup skills documented: drop any
    # existing line for NAME (plain or `export NAME=`), append the new one.
    grep -vE "^(export +)?${name}=" "$ENV_FILE" > "$ENV_FILE.tmp" || true
    printf '%s=%s\n' "$name" "$value" >> "$ENV_FILE.tmp"
    mv "$ENV_FILE.tmp" "$ENV_FILE"
    chmod 600 "$ENV_FILE"
    unset value
    echo "stored $name (value hidden)"
}

cmd_list() {
    [ "$#" -eq 0 ] || die "list takes no arguments"
    if [ ! -f "$ENV_FILE" ]; then
        echo "no keys stored (no $ENV_FILE yet)"
        return 0
    fi
    # Names only: strip an optional `export `, keep everything before the first '='.
    local names
    names="$(grep -E '^(export +)?[A-Za-z_][A-Za-z0-9_]*=' "$ENV_FILE" 2>/dev/null \
        | sed -E 's/^export +//; s/=.*$//' || true)"
    if [ -z "$names" ]; then
        echo "no keys stored"
    else
        printf '%s\n' "$names"
    fi
}

cmd_unset() {
    local name="${1:-}"
    [ -n "$name" ] || die "unset needs a NAME (see --help)"
    [ "$#" -le 1 ] || die "unset takes exactly one argument, the NAME"
    valid_name "$name" || die "invalid NAME '$name' — use [A-Z][A-Z0-9_]*"
    if [ ! -f "$ENV_FILE" ] || ! grep -qE "^(export +)?${name}=" "$ENV_FILE"; then
        echo "$name not present"
        return 0
    fi
    [ -L "$ENV_FILE" ] && die "$ENV_FILE is a symlink — refusing to write through it"
    umask 177
    grep -vE "^(export +)?${name}=" "$ENV_FILE" > "$ENV_FILE.tmp" || true
    mv "$ENV_FILE.tmp" "$ENV_FILE"
    chmod 600 "$ENV_FILE"
    echo "removed $name"
}

# The names the wizard walks by default — the primary decisions key, its two
# backups, and the execution-lane vendor the descriptors share most.
WIZARD_NAMES="TYPESAFE_API_KEY CLOUDFLARE_API_TOKEN CLOUDFLARE_ACCOUNT_ID AI_GATEWAY_API_KEY FIREWORKS_API_KEY"

wizard_hint() {
    case "$1" in
        TYPESAFE_API_KEY)      echo "decisions (Arth Decisions) primary — https://typesafe.ai → API keys" ;;
        CLOUDFLARE_API_TOKEN)  echo "decisions backup — dash.cloudflare.com → My Profile → API Tokens → Create → 'Workers AI' template" ;;
        CLOUDFLARE_ACCOUNT_ID) echo "decisions backup — the 32-hex id after dash.cloudflare.com/ in any dashboard URL (not a secret)" ;;
        AI_GATEWAY_API_KEY)    echo "decisions backup — vercel.com → team → AI Gateway → API keys" ;;
        FIREWORKS_API_KEY)     echo "execution lane — fireworks.ai → API keys (DeepSeek, Qwen, Kimi, GLM)" ;;
        *)                     echo "provider key" ;;
    esac
}

cmd_wizard() {
    local names="${*:-$WIZARD_NAMES}" name status value stored=0 skipped=0
    for name in $names; do
        valid_name "$name" || die "invalid NAME '$name' — use [A-Z][A-Z0-9_]*"
    done
    echo "arth-keys wizard — press Enter to skip a name; input is hidden; values are never shown."
    for name in $names; do
        if [ -f "$ENV_FILE" ] && grep -qE "^(export +)?${name}=" "$ENV_FILE"; then status="stored"; else status="missing"; fi
        value=""
        if [ -t 0 ]; then
            printf '%-22s %-8s %s\n' "$name" "[$status]" "$(wizard_hint "$name")" > /dev/tty
            printf '  paste value (Enter = skip): ' > /dev/tty
            IFS= read -rs value < /dev/tty || true
            printf '\n' > /dev/tty
        else
            IFS= read -r value || true
        fi
        value="${value%$'\r'}"
        value="${value#"${value%%[![:space:]]*}"}"
        value="${value%"${value##*[![:space:]]}"}"
        if [ -z "$value" ]; then
            echo "skipped $name ($status)"
            skipped=$((skipped + 1))
            continue
        fi
        case "$value" in *$'\n'*) die "value contains a newline — nothing stored for $name" ;; esac
        ensure_env_file
        umask 177
        grep -vE "^(export +)?${name}=" "$ENV_FILE" > "$ENV_FILE.tmp" || true
        printf '%s=%s\n' "$name" "$value" >> "$ENV_FILE.tmp"
        mv "$ENV_FILE.tmp" "$ENV_FILE"
        chmod 600 "$ENV_FILE"
        unset value
        echo "stored $name (value hidden)"
        stored=$((stored + 1))
    done
    echo "done: $stored stored, $skipped skipped. Names now in ~/.arthai/.env:"
    cmd_list
}

main() {
    local cmd="${1:-}"
    [ "$#" -gt 0 ] && shift
    case "$cmd" in
        set)   cmd_set "$@" ;;
        wizard|all) cmd_wizard "$@" ;;
        list)  cmd_list "$@" ;;
        unset) cmd_unset "$@" ;;
        -h|--help|help|"") usage; [ "$cmd" = "" ] && exit 2 || exit 0 ;;
        *) die "unknown subcommand '$cmd' (see --help)" ;;
    esac
}

main "$@"
