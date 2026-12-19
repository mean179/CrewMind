#!/usr/bin/env bash
# Show the current state of the CrewMind coordinator.

set -Eeuo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/common.sh"

failures=0
ok() { printf '  [ok]   %s\n' "$*"; }
bad() { printf '  [fail] %s\n' "$*" >&2; failures=$((failures + 1)); }
note() { printf '  [info] %s\n' "$*"; }

printf 'CrewMind coordinator\n'

if pid="$(project_id 2>/dev/null)"; then
  ok "project: ${pid}"
else
  bad "project is not initialized"
fi

if url="$(resolved_public_url 2>/dev/null)"; then
  ok "public URL: ${url}"
else
  bad "public URL is unknown"
fi

if [[ -s "$CREWMIND_ARIESD_CONFIG" ]]; then
  ok "ariesd config: ${CREWMIND_ARIESD_CONFIG}"
else
  bad "ariesd config missing: ${CREWMIND_ARIESD_CONFIG}"
fi

pg_ctl_bin="$(pg_tool pg_ctl || true)"
pg_isready_bin="$(pg_tool pg_isready || true)"
if [[ -n "$pg_ctl_bin" && -f "${CREWMIND_PGDATA}/PG_VERSION" ]] && "$pg_ctl_bin" -D "$CREWMIND_PGDATA" status >/dev/null 2>&1; then
  ok "local PostgreSQL is running on port ${CREWMIND_PG_PORT}"
elif [[ -n "$pg_isready_bin" ]] && "$pg_isready_bin" -h "$CREWMIND_PG_HOST" -p "$CREWMIND_PG_PORT" >/dev/null 2>&1; then
  note "a PostgreSQL server is reachable on ${CREWMIND_PG_HOST}:${CREWMIND_PG_PORT}"
else
  bad "PostgreSQL is not running"
fi

if [[ -s "$CREWMIND_ARIESD_PID" ]] && kill -0 "$(tr -d '[:space:]' < "$CREWMIND_ARIESD_PID")" 2>/dev/null; then
  ok "ariesd process is running (pid $(tr -d '[:space:]' < "$CREWMIND_ARIESD_PID"))"
elif port_open "$CREWMIND_BIND_HOST" "$CREWMIND_ARIES_PORT"; then
  note "${CREWMIND_BIND_HOST}:${CREWMIND_ARIES_PORT} is listening (not started by this pidfile)"
else
  bad "ariesd is not listening on ${CREWMIND_BIND_HOST}:${CREWMIND_ARIES_PORT}"
fi

if tailscale_running; then
  dns="$(tailscale_dns_name || true)"
  ok "Tailscale is connected${dns:+ as ${dns%.}}"
  ts="$(tailscale_bin)"
  serve_status="$("$ts" serve status 2>/dev/null || true)"
  if [[ -n "$serve_status" ]]; then
    ok "Tailscale Serve is configured"
    printf '%s\n' "$serve_status" | sed 's/^/         /'
  else
    bad "Tailscale Serve is not configured"
  fi
else
  bad "Tailscale is not connected"
fi

if [[ -f "$CREWMIND_ADMIN_REPO_CONFIG" && -f "$CREWMIND_ADMIN_KEY" ]] && port_open "$CREWMIND_BIND_HOST" "$CREWMIND_ARIES_PORT"; then
  if whoami_out="$(admin_aries whoami 2>/dev/null)"; then
    whoami_line="${whoami_out%%$'\n'*}"
    ok "bootstrap admin authentication: ${whoami_line}"
  else
    bad "bootstrap admin could not authenticate through the public endpoint"
  fi
fi

if [[ -s "$CREWMIND_WEB_CONFIG" ]]; then
  web_port="$(python3 - "$CREWMIND_WEB_CONFIG" <<'PY'
import json, sys
print(json.load(open(sys.argv[1], encoding='utf-8'))['port'])
PY
)"
  if [[ -s "$CREWMIND_WEB_PID" ]] && kill -0 "$(tr -d '[:space:]' < "$CREWMIND_WEB_PID")" 2>/dev/null; then
    ok "release workbench is running (pid $(tr -d '[:space:]' < "$CREWMIND_WEB_PID"), port ${web_port})"
  elif port_open "$CREWMIND_WEB_HOST" "$web_port"; then
    note "release workbench port ${web_port} is listening (not started by this pidfile)"
  else
    bad "release workbench is not listening on port ${web_port}"
  fi
fi

if (( failures > 0 )); then
  printf '\n%d coordinator check(s) failed.\n' "$failures" >&2
  exit 1
fi
info "coordinator status is healthy"

