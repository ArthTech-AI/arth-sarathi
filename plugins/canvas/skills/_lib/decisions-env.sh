# decisions-env.sh — sourced by the Arth Decisions wrapper only (never run on
# its own, never used by the hook pre-gates). It applies the rename's env-file
# rule and the enumerated name aliases (plan arth-decisions-rename, M1, EC-2):
#
#   * The new env file wins as a WHOLE file when it exists; the legacy file is
#     then ignored. Values never merge across the two files.
#   * Inside the chosen file a key is read new name first, then its alias.
#   * The process environment wins over the file (either name; the Python side
#     resolves new-before-old and prints the one conflict warning).
#
# The file is untrusted input: it is NEVER dot-sourced or eval'd, only read
# with grep + cut. Expects PROJECT_DIR. Sets and exports the file's values for
# backend / URL / model / outage fallback / health, and hands the file's mode
# to the Python side as the internal ENVFILE_MODE value. Aliases are removed in
# 1.2.0.

_decisions_env_get() {
  local file="$1" key="$2"
  [ -f "$file" ] || return 1
  grep -q "^${key}=" "$file" 2>/dev/null || return 1
  grep -m1 "^${key}=" "$file" 2>/dev/null | cut -d= -f2-
}

# First defined of: new name, legacy name (value may be empty only if set).
_decisions_env_pick() {
  local file="$1" new="$2" old="$3"
  _decisions_env_get "$file" "$new" || _decisions_env_get "$file" "$old" || true
}

_DECISIONS_STATE_REL="${ARTH_DECISIONS_STATE_DIR:-${JEV_STATE_DIR:-.claude}}"   # legacy alias
_DECISIONS_ENV_NEW="$PROJECT_DIR/$_DECISIONS_STATE_REL/.arth-decisions.env"
_DECISIONS_ENV_OLD="$PROJECT_DIR/$_DECISIONS_STATE_REL/.arth-jev.env"           # legacy alias
if [ -f "$_DECISIONS_ENV_NEW" ]; then
  _DECISIONS_ENV_FILE="$_DECISIONS_ENV_NEW"
  [ -f "$_DECISIONS_ENV_OLD" ] && echo "Arth Decisions: using ${_DECISIONS_ENV_NEW##*/}; ${_DECISIONS_ENV_OLD##*/} is ignored while both exist" >&2
else
  _DECISIONS_ENV_FILE="$_DECISIONS_ENV_OLD"
fi

_DECISIONS_LEGACY_MODE_KEY=JEV_MODE                                            # legacy alias
ARTH_DECISIONS_ENVFILE_MODE="$(_decisions_env_pick "$_DECISIONS_ENV_FILE" ARTH_DECISIONS_MODE "$_DECISIONS_LEGACY_MODE_KEY")"
# Fail-secure: an explicit off under either key in the chosen file wins.
_decisions_old_mode="$(_decisions_env_get "$_DECISIONS_ENV_FILE" "$_DECISIONS_LEGACY_MODE_KEY" || true)"
case "$_decisions_old_mode" in [Oo][Ff][Ff]) ARTH_DECISIONS_ENVFILE_MODE=off ;; esac
unset _decisions_old_mode
export ARTH_DECISIONS_ENVFILE_MODE

# Each pair: new name, legacy name. When neither is set in the process, the
# file's value is exported under the NEW name (the Python side reads new first).
while read -r _decisions_new _decisions_old _; do
  [ -n "$_decisions_new" ] || continue
  if [ -z "${!_decisions_new:-}" ] && [ -z "${!_decisions_old:-}" ]; then
    _decisions_val="$(_decisions_env_pick "$_DECISIONS_ENV_FILE" "$_decisions_new" "$_decisions_old")"
    if [ -n "$_decisions_val" ]; then
      printf -v "$_decisions_new" '%s' "$_decisions_val"
      export "${_decisions_new?}"
    fi
  fi
done <<'PAIRS'
ARTH_DECISIONS_BACKEND JEV_BACKEND legacy alias
ARTH_DECISIONS_BASE_URL JEV_BASE_URL legacy alias
ARTH_DECISIONS_MODEL JEV_MODEL legacy alias
ARTH_DECISIONS_OUTAGE_FALLBACK JEV_OUTAGE_FALLBACK legacy alias
PAIRS
unset _decisions_new _decisions_old _decisions_val
