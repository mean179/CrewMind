#!/usr/bin/env bash
# Shared helpers for CrewMind's coordinator and workstation scripts.

if [[ -n "${_CREWMIND_COMMON_LOADED:-}" ]]; then
  return 0
fi
_CREWMIND_COMMON_LOADED=1

set -Eeuo pipefail

CREWMIND_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
export CREWMIND_ROOT

_expand_home() {
  local path="$1"
  case "$path" in
    "~/") path="${HOME}/" ;;
    "~"/*) path="${HOME}/${path#~/}" ;;
  esac
  printf '%s\n' "$path"
}

# Read simple KEY=VALUE lines without executing the file as shell code.
CREWMIND_ENV_FILE="${CREWMIND_ENV_FILE:-${CREWMIND_ROOT}/.env}"
if [[ -f "$CREWMIND_ENV_FILE" ]]; then
  while IFS= read -r line || [[ -n "$line" ]]; do
    line=${line%$'\r'}
    [[ "$line" =~ ^[[:space:]]*($|#) ]] && continue
    [[ "$line" == *=* ]] || continue
    key=${line%%=*}
    value=${line#*=}
    key=${key//[[:space:]]/}
    [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
    if [[ "$value" == \"*\" && "$value" == *\" && ${#value} -ge 2 ]]; then
      value=${value:1:${#value}-2}
    elif [[ "$value" == \'*\' && "$value" == *\' && ${#value} -ge 2 ]]; then
      value=${value:1:${#value}-2}
    fi
    if [[ ! -v "$key" ]]; then
      export "$key=$value"
    fi
  done < "$CREWMIND_ENV_FILE"
fi

info() { printf 'crewmind: %s\n' "$*"; }
warn() { printf 'crewmind: warning: %s\n' "$*" >&2; }
die() { printf 'crewmind: error: %s\n' "$*" >&2; exit 1; }

have() { command -v "$1" >/dev/null 2>&1; }
need() {
  local cmd="$1" fix="${2:-}"
  if ! have "$cmd"; then
    die "missing command '$cmd'${fix:+; fix: $fix}"
  fi
}

CREWMIND_RUNTIME_DIR="$(_expand_home "${CREWMIND_RUNTIME_DIR:-${CREWMIND_ROOT}/.runtime}")"
if [[ "$CREWMIND_RUNTIME_DIR" != /* ]]; then
  CREWMIND_RUNTIME_DIR="${CREWMIND_ROOT}/${CREWMIND_RUNTIME_DIR}"
fi

export CREWMIND_RUNTIME_DIR
export CREWMIND_RUN_DIR="${CREWMIND_RUNTIME_DIR}/run"
export CREWMIND_LOG_DIR="${CREWMIND_RUNTIME_DIR}/logs"
export CREWMIND_STATE_DIR="${CREWMIND_RUNTIME_DIR}/state"
export CREWMIND_BIN_DIR="${CREWMIND_RUNTIME_DIR}/bin"
export CREWMIND_AUTH_DIR="${CREWMIND_RUNTIME_DIR}/auth"
export CREWMIND_PG_DIR="${CREWMIND_RUNTIME_DIR}/pg"
export CREWMIND_IDENTITIES_DIR="${CREWMIND_RUNTIME_DIR}/identities"
export CREWMIND_ADMIN_REPO_DIR="${CREWMIND_RUNTIME_DIR}/admin-repo"
export CREWMIND_WEB_DIR="${CREWMIND_RUNTIME_DIR}/web"

export CREWMIND_PROJECT_NAME="${CREWMIND_PROJECT_NAME:-crewmind}"
export CREWMIND_PROJECT_PREFIX="${CREWMIND_PROJECT_PREFIX:-cm}"
export CREWMIND_ADMIN_PRINCIPAL="${CREWMIND_ADMIN_PRINCIPAL:-human-admin}"
export CREWMIND_BIND_HOST="${CREWMIND_BIND_HOST:-127.0.0.1}"
export CREWMIND_ARIES_PORT="${CREWMIND_ARIES_PORT:-8443}"
export CREWMIND_WEB_HOST="${CREWMIND_WEB_HOST:-127.0.0.1}"
export CREWMIND_WEB_PORT="${CREWMIND_WEB_PORT:-9443}"
export CREWMIND_PUBLIC_URL="${CREWMIND_PUBLIC_URL:-}"
export CREWMIND_TAILSCALE_SERVE="${CREWMIND_TAILSCALE_SERVE:-1}"
export CREWMIND_TAILSCALE_PORT="${CREWMIND_TAILSCALE_PORT:-443}"
export CREWMIND_PG_HOST="${CREWMIND_PG_HOST:-127.0.0.1}"
export CREWMIND_PG_PORT="${CREWMIND_PG_PORT:-55432}"
export CREWMIND_PG_DB="${CREWMIND_PG_DB:-crewmind}"
export CREWMIND_PG_ROLE="${CREWMIND_PG_ROLE:-crewmind_aries}"
export CREWMIND_PG_ADMIN_ROLE="${CREWMIND_PG_ADMIN_ROLE:-crewmind_pg_admin}"
export CREWMIND_SKIP_BUILD="${CREWMIND_SKIP_BUILD:-0}"
export CREWMIND_INHIBIT_SLEEP="${CREWMIND_INHIBIT_SLEEP:-1}"
export CREWMIND_AGENT_KEY_EXPIRY="${CREWMIND_AGENT_KEY_EXPIRY:-30d}"

if [[ -z "${CREWMIND_ADMIN_KEY:-}" ]]; then
  CREWMIND_ADMIN_KEY="${HOME}/.ssh/crewmind_${CREWMIND_ADMIN_PRINCIPAL}_ed25519"
fi
CREWMIND_ADMIN_KEY="$(_expand_home "$CREWMIND_ADMIN_KEY")"
export CREWMIND_ADMIN_KEY

export CREWMIND_ARIES_BIN="${CREWMIND_ARIES_BIN:-${CREWMIND_BIN_DIR}/aries}"
export CREWMIND_ARIESD_BIN="${CREWMIND_ARIESD_BIN:-${CREWMIND_BIN_DIR}/ariesd}"
export CREWMIND_ARIESD_CONFIG="${CREWMIND_RUNTIME_DIR}/ariesd.yaml"
export CREWMIND_PROJECT_ID_FILE="${CREWMIND_STATE_DIR}/project_id"
export CREWMIND_PUBLIC_URL_FILE="${CREWMIND_STATE_DIR}/public_url"
export CREWMIND_ADMIN_REPO_CONFIG="${CREWMIND_ADMIN_REPO_DIR}/.aries.yaml"
export CREWMIND_PGPASS="${CREWMIND_PG_DIR}/pgpass"
export CREWMIND_PG_PASSWORD_FILE="${CREWMIND_PG_DIR}/role_password"
export CREWMIND_PGDATA="${CREWMIND_PG_DIR}/data"
export CREWMIND_PGSOCKET="${CREWMIND_PG_DIR}/socket"
export CREWMIND_PGLOG="${CREWMIND_LOG_DIR}/postgres.log"
export CREWMIND_ARIESD_PID="${CREWMIND_RUN_DIR}/ariesd.pid"
export CREWMIND_ARIESD_LOG="${CREWMIND_LOG_DIR}/ariesd.log"
export CREWMIND_WEB_CONFIG="${CREWMIND_WEB_CONFIG:-${CREWMIND_WEB_DIR}/config.json}"
export CREWMIND_WEB_DATA="${CREWMIND_WEB_DATA:-${CREWMIND_WEB_DIR}/workbench.json}"
export CREWMIND_WEB_PID="${CREWMIND_RUN_DIR}/web.pid"
export CREWMIND_WEB_LOG="${CREWMIND_LOG_DIR}/web.log"

ensure_runtime_dirs() {
  umask 077
  mkdir -p \
    "$CREWMIND_RUN_DIR" \
    "$CREWMIND_LOG_DIR" \
    "$CREWMIND_STATE_DIR" \
    "$CREWMIND_BIN_DIR" \
    "$CREWMIND_AUTH_DIR" \
    "$CREWMIND_PG_DIR" \
    "$CREWMIND_IDENTITIES_DIR" \
    "$CREWMIND_ADMIN_REPO_DIR" \
    "$CREWMIND_WEB_DIR"
}

resolve_aries() {
  if [[ -n "${CREWMIND_ARIES_BIN:-}" && -x "$CREWMIND_ARIES_BIN" ]]; then
    printf '%s\n' "$CREWMIND_ARIES_BIN"
    return 0
  fi
  command -v aries 2>/dev/null
}

resolve_ariesd() {
  if [[ -n "${CREWMIND_ARIESD_BIN:-}" && -x "$CREWMIND_ARIESD_BIN" ]]; then
    printf '%s\n' "$CREWMIND_ARIESD_BIN"
    return 0
  fi
  command -v ariesd 2>/dev/null
}

pg_tool() {
  local tool="$1" dir major
  if [[ -n "${CREWMIND_PG_BINDIR:-}" && -x "${CREWMIND_PG_BINDIR}/${tool}" ]]; then
    printf '%s\n' "${CREWMIND_PG_BINDIR}/${tool}"
    return 0
  fi
  if command -v "$tool" >/dev/null 2>&1; then
    command -v "$tool"
    return 0
  fi
  for major in 18 17 16; do
    dir="/usr/lib/postgresql/${major}/bin"
    if [[ -x "${dir}/${tool}" ]]; then
      printf '%s\n' "${dir}/${tool}"
      return 0
    fi
  done
  return 1
}

project_id() {
  [[ -s "$CREWMIND_PROJECT_ID_FILE" ]] || return 1
  tr -d '[:space:]' < "$CREWMIND_PROJECT_ID_FILE"
}

valid_principal() {
  [[ "$1" =~ ^[a-z][a-z0-9._-]{0,63}$ ]]
}

valid_sql_name() {
  [[ "$1" =~ ^[a-z_][a-z0-9_]*$ ]]
}

valid_code_name() {
  [[ "$1" =~ ^[a-z][a-z0-9-]{0,63}$ ]] && [[ "$1" != *- ]] && [[ "$1" != *--* ]]
}

valid_issue_prefix() {
  [[ "$1" =~ ^[a-z][a-z0-9-]{0,31}$ ]] && [[ "$1" != *- ]] && [[ "$1" != *--* ]]
}

tailscale_bin() {
  command -v tailscale 2>/dev/null
}

tailscale_running() {
  local ts
  ts="$(tailscale_bin || true)"
  [[ -n "$ts" ]] || return 1
  "$ts" status --json >/dev/null 2>&1
}

tailscale_dns_name() {
  local ts raw
  ts="$(tailscale_bin || true)"
  [[ -n "$ts" ]] || return 1
  raw="$("$ts" status --json 2>/dev/null)" || return 1
  if have jq; then
    printf '%s' "$raw" | jq -r '.Self.DNSName // empty'
  elif have python3; then
    printf '%s' "$raw" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("Self", {}).get("DNSName", ""))'
  else
    printf '%s' "$raw" | sed -n 's/.*"DNSName":"\([^"]*\)".*/\1/p' | head -n 1
  fi
}

resolved_public_url() {
  if [[ -n "${CREWMIND_PUBLIC_URL:-}" ]]; then
    printf '%s\n' "${CREWMIND_PUBLIC_URL%/}"
    return 0
  fi
  if [[ -s "$CREWMIND_PUBLIC_URL_FILE" ]]; then
    tr -d '\r\n' < "$CREWMIND_PUBLIC_URL_FILE"
    return 0
  fi
  local dns
  dns="$(tailscale_dns_name || true)"
  dns=${dns%.}
  [[ -n "$dns" ]] || return 1
  printf 'https://%s\n' "$dns"
}

port_open() {
  local host="$1" port="$2"
  timeout 1 bash -c "exec 3<>/dev/tcp/${host}/${port}" >/dev/null 2>&1
}

admin_aries() {
  local aries
  aries="$(resolve_aries)" || die "aries is not built or on PATH; run: bin/crewmind build"
  ARIES_KEY_FILE="$CREWMIND_ADMIN_KEY" "$aries" -C "$CREWMIND_ADMIN_REPO_DIR" "$@"
}

