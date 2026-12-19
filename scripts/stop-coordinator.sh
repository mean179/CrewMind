#!/usr/bin/env bash
# Stop the local coordinator processes. Tailscale itself stays connected.

set -Eeuo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/common.sh"

clear_tailscale=0
keep_postgres=0
while (($# > 0)); do
  case "$1" in
    --clear-tailscale) clear_tailscale=1 ;;
    --keep-postgres) keep_postgres=1 ;;
    -h|--help)
      printf 'usage: crewmind down [--keep-postgres] [--clear-tailscale]\n'
      exit 0
      ;;
    *) die "unknown option: $1" ;;
  esac
  shift
done

if [[ -s "$CREWMIND_WEB_CONFIG" ]]; then
  script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  web_args=()
  [[ "$clear_tailscale" == "1" ]] && web_args+=(--clear-tailscale)
  "${script_dir}/stop-web.sh" "${web_args[@]}"
fi

if [[ -s "$CREWMIND_ARIESD_PID" ]]; then
  pid="$(tr -d '[:space:]' < "$CREWMIND_ARIESD_PID")"
  if kill -0 "$pid" 2>/dev/null; then
    info "stopping ariesd (pid ${pid})"
    kill -TERM "$pid" 2>/dev/null || true
    for _ in $(seq 1 30); do
      kill -0 "$pid" 2>/dev/null || break
      sleep 0.2
    done
    if kill -0 "$pid" 2>/dev/null; then
      kill -KILL "$pid" 2>/dev/null || true
    fi
  fi
  rm -f "$CREWMIND_ARIESD_PID"
else
  info "ariesd is not running"
fi

if [[ "$clear_tailscale" == "1" ]]; then
  ts="$(tailscale_bin || true)"
  if [[ -n "$ts" ]]; then
    info "removing Tailscale Serve on HTTPS port ${CREWMIND_TAILSCALE_PORT}"
    "$ts" serve --https="$CREWMIND_TAILSCALE_PORT" off || warn "could not remove Tailscale Serve configuration"
  fi
else
  info "Tailscale Serve configuration left in place; use --clear-tailscale to remove it"
fi

if [[ "$keep_postgres" == "1" ]]; then
  info "leaving PostgreSQL running"
else
  pg_ctl_bin="$(pg_tool pg_ctl || true)"
  if [[ -n "$pg_ctl_bin" && -f "${CREWMIND_PGDATA}/PG_VERSION" ]] && "$pg_ctl_bin" -D "$CREWMIND_PGDATA" status >/dev/null 2>&1; then
    info "stopping local PostgreSQL"
    "$pg_ctl_bin" -D "$CREWMIND_PGDATA" -m fast -w stop >/dev/null
  else
    info "local PostgreSQL is not running"
  fi
fi

info "coordinator is down"

