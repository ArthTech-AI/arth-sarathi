#!/bin/sh
# Arth CLI installer — token-gated download from the private Arth distribution repo.
#
# Usage (you need read access to the repo + a GitHub token in ARTH_GITHUB_TOKEN):
#   curl -fsSL -H "Authorization: Bearer $ARTH_GITHUB_TOKEN" \
#     https://raw.githubusercontent.com/__ARTH_DIST_REPO__/main/cli/install.sh | sh
#
# It downloads the self-contained `arth` CLI (one file, no node_modules) into
# ~/.arthai/cli and puts `arth` on your PATH. Access is gated by repo permission:
# without a token that can read __ARTH_DIST_REPO__, the download 404s.
set -eu

REPO="__ARTH_DIST_REPO__"            # substituted at publish time (marketplace or plugins)
BRANCH="main"
INSTALL_DIR="${HOME}/.arthai/cli"
BIN_DIR="${HOME}/.local/bin"
TOKEN="${ARTH_GITHUB_TOKEN:-}"

say()  { printf '%s\n' "$*"; }
warn() { printf '\033[33m%s\033[0m\n' "$*"; }
die()  { printf '\033[31m%s\033[0m\n' "$*" >&2; exit 1; }

# ── Prereqs ───────────────────────────────────────────────────────────────
command -v node >/dev/null 2>&1 || die "Node.js is required (>=22). Install Node, then re-run."
NODE_MAJOR=$(node -p 'process.versions.node.split(".")[0]' 2>/dev/null || echo 0)
[ "$NODE_MAJOR" -ge 22 ] 2>/dev/null || warn "⚠ Node $(node -v) detected; the Arth CLI targets Node >=22."

# Token: try ARTH_GITHUB_TOKEN, else fall back to the gh CLI if present.
if [ -z "$TOKEN" ] && command -v gh >/dev/null 2>&1; then
  TOKEN="$(gh auth token 2>/dev/null || true)"
fi
[ -n "$TOKEN" ] || die "No GitHub token. Set ARTH_GITHUB_TOKEN (a token with read access to $REPO) and re-run."

# ── Download the self-contained bundle (private repo → GitHub contents API, raw) ──
api="https://api.github.com/repos/${REPO}/contents/cli"
fetch() { # $1=path under cli/  $2=dest
  curl -fsSL \
    -H "Authorization: Bearer ${TOKEN}" \
    -H "Accept: application/vnd.github.raw" \
    "${api}/$1?ref=${BRANCH}" -o "$2"
}

mkdir -p "$INSTALL_DIR" "$BIN_DIR"
say "Downloading the Arth CLI from ${REPO}…"
fetch "arth.mjs" "${INSTALL_DIR}/arth.mjs" \
  || die "Download failed (HTTP error). Does your token have read access to ${REPO}? (404 = no access.)"

# ── Verify checksum if published ──────────────────────────────────────────
if fetch "arth.mjs.sha256" "${INSTALL_DIR}/arth.mjs.sha256" 2>/dev/null; then
  expected=$(tr -d ' \n' < "${INSTALL_DIR}/arth.mjs.sha256")
  actual=$(shasum -a 256 "${INSTALL_DIR}/arth.mjs" 2>/dev/null | awk '{print $1}' \
           || sha256sum "${INSTALL_DIR}/arth.mjs" | awk '{print $1}')
  [ "$expected" = "$actual" ] || die "Checksum mismatch — refusing to install. Re-run, or report this."
  say "✓ Checksum verified."
fi

# ── Put `arth` on PATH via a tiny wrapper ─────────────────────────────────
cat > "${BIN_DIR}/arth" <<WRAP
#!/bin/sh
exec node "${INSTALL_DIR}/arth.mjs" "\$@"
WRAP
chmod +x "${BIN_DIR}/arth"
say "✓ Installed: ${BIN_DIR}/arth"

case ":${PATH}:" in
  *":${BIN_DIR}:"*) : ;;
  *) warn "⚠ ${BIN_DIR} is not on your PATH. Add it:  export PATH=\"${BIN_DIR}:\$PATH\"" ;;
esac

say ""
say "Done. Next:"
say "  arth otel-setup     # stand up Arth Intelligence + telemetry (no toolkit needed)"
say "  arth cloud-setup    # Explain this session + the experimental Cloud Orchestrator"
