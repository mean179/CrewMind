#!/usr/bin/env bash
# Check the coordinator machine before initializing a demo.

set -Eeuo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/common.sh"

failures=0
warnings=0

ok() { printf '[ok]   %s\n' "$*"; }
fail() { printf '[fail] %s\n' "$*" >&2; failures=$((failures + 1)); }
warn_check() { printf '[warn] %s\n' "$*" >&2; warnings=$((warnings + 1)); }

uname -s | grep -qx Linux && ok "Linux host" || fail "Aries server requires Linux"

if have go; then
  ok "Go: $(go version | awk '{print $3}')"
else
  if [[ "$CREWMIND_SKIP_BUILD" == "1" ]]; then
    warn_check "Go not found; using prebuilt Aries binaries"
  else
    fail "Go not found (needed by bin/crewmind build)"
  fi
fi

source_dir="$(_expand_home "${ARIES_SRC:-${CREWMIND_ROOT}/third_party/aries}")"
if [[ -f "${source_dir}/go.mod" ]]; then
  ok "Aries source: ${source_dir}"
else
  if [[ "$CREWMIND_SKIP_BUILD" == "1" ]]; then
    warn_check "Aries source not found at ${source_dir}; prebuilt binaries required"
  else
    fail "Aries source not found at ${source_dir}; set ARIES_SRC"
  fi
fi

if [[ -x "$CREWMIND_ARIES_BIN" && -x "$CREWMIND_ARIESD_BIN" ]]; then
  ok "CrewMind Aries binaries already built"
elif [[ "$CREWMIND_SKIP_BUILD" == "1" ]]; then
  [[ -n "$(resolve_aries || true)" ]] && ok "aries found on PATH" || fail "aries not found on PATH"
  [[ -n "$(resolve_ariesd || true)" ]] && ok "ariesd found on PATH" || fail "ariesd not found on PATH"
else
  ok "Aries binaries will be built by bin/crewmind build"
fi

initdb_bin="$(pg_tool initdb || true)"
pg_ctl_bin="$(pg_tool pg_ctl || true)"
psql_bin="$(pg_tool psql || true)"
pg_isready_bin="$(pg_tool pg_isready || true)"
if [[ -n "$initdb_bin" && -n "$pg_ctl_bin" && -n "$psql_bin" && -n "$pg_isready_bin" ]]; then
  pg_version="$("$initdb_bin" --version 2>/dev/null | awk '{print $3}')"
  pg_major="${pg_version%%.*}"
  if [[ "$pg_major" =~ ^[0-9]+$ ]] && (( pg_major >= 16 )); then
    ok "PostgreSQL ${pg_version}"
  else
    fail "PostgreSQL ${pg_version:-unknown} found; Aries requires 16 or newer"
  fi
else
  fail "PostgreSQL initdb/pg_ctl/psql/pg_isready not found; on CachyOS run: sudo pacman -S --needed postgresql"
fi

if have ssh-keygen; then
  ok "OpenSSH ssh-keygen available"
else
  fail "ssh-keygen not found; install openssh"
fi

if have python3; then
  python_version="$(python3 -c 'import sys; print(".".join(map(str, sys.version_info[:3])))' 2>/dev/null || true)"
  if python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
    ok "Python ${python_version} available"
  else
    fail "Python ${python_version:-unknown} found; CrewMind's simplified commands require 3.10 or newer"
  fi
else
  fail "python3 not found; needed by invite/join/request/plan/review"
fi

if [[ "$CREWMIND_TAILSCALE_SERVE" == "1" ]]; then
  if have tailscale; then
    if tailscale_running; then
      ok "Tailscale is running"
    else
      fail "Tailscale is installed but not connected; fix: sudo tailscale up"
    fi
  else
    fail "tailscale not found; install it or set CREWMIND_TAILSCALE_SERVE=0 with an external TLS proxy"
  fi
else
  warn_check "Tailscale Serve disabled; an external HTTPS reverse proxy is required"
fi

if have curl; then
  ok "curl available"
else
  fail "curl not found; needed by bin/crewmind verify"
fi

if have systemd-inhibit; then
  ok "systemd-inhibit available"
else
  warn_check "systemd-inhibit not found; disable sleep manually during the demo"
fi

if public_url="$(resolved_public_url 2>/dev/null)"; then
  ok "Public URL: ${public_url}"
else
  fail "No public HTTPS URL; connect Tailscale with MagicDNS or set CREWMIND_PUBLIC_URL"
fi

if (( failures > 0 )); then
  printf '\n%d required check(s) failed' "$failures" >&2
  (( warnings > 0 )) && printf ', %d warning(s)' "$warnings" >&2
  printf '.\nOn CachyOS, a typical install is:\n  sudo pacman -S --needed postgresql go tailscale openssh curl jq python git\n' >&2
  exit 1
fi

info "coordinator prerequisites look ready"

