#!/usr/bin/env bash
# Start local PostgreSQL, ariesd, and the Tailscale Serve HTTPS proxy.

set -Eeuo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/common.sh"

ensure_runtime_dirs

[[ -s "$CREWMIND_ARIESD_CONFIG" ]] || die "coordinator is not initialized; run: bin/crewmind init"
ariesd_bin="$(resolve_ariesd || true)"
[[ -n "$ariesd_bin" && -x "$ariesd_bin" ]] || die "ariesd is not built or on PATH; run: bin/crewmind build"

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
"${script_dir}/init-postgres.sh"

aries_pid=""
if [[ -s "$CREWMIND_ARIESD_PID" ]]; then
  aries_pid="$(tr -d '[:space:]' < "$CREWMIND_ARIESD_PID")"
fi

if [[ -n "$aries_pid" ]] && kill -0 "$aries_pid" 2>/dev/null; then
  info "ariesd is already running (pid ${aries_pid})"
else
  rm -f "$CREWMIND_ARIESD_PID"
  if port_open "$CREWMIND_BIND_HOST" "$CREWMIND_ARIES_PORT"; then
    die "${CREWMIND_BIND_HOST}:${CREWMIND_ARIES_PORT} is already in use by another process"
  fi

  info "starting ariesd on ${CREWMIND_BIND_HOST}:${CREWMIND_ARIES_PORT}"
  : >> "$CREWMIND_ARIESD_LOG"
  chmod 600 "$CREWMIND_ARIESD_LOG"

  if [[ "$CREWMIND_INHIBIT_SLEEP" == "1" ]] && have systemd-inhibit && systemd-inhibit --list >/dev/null 2>&1; then
    nohup systemd-inhibit \
      --what=idle:sleep \
      --who=CrewMind \
      --why="CrewMind hackathon coordinator" \
      bash -c 'echo "$$" > "$1"; exec "$2" serve --config "$3"' _ \
      "$CREWMIND_ARIESD_PID" "$ariesd_bin" "$CREWMIND_ARIESD_CONFIG" \
      >> "$CREWMIND_ARIESD_LOG" 2>&1 &
  else
    [[ "$CREWMIND_INHIBIT_SLEEP" == "1" ]] && warn "systemd-inhibit is unavailable; disable idle sleep manually during the demo"
    nohup bash -c 'echo "$$" > "$1"; exec "$2" serve --config "$3"' _ \
      "$CREWMIND_ARIESD_PID" "$ariesd_bin" "$CREWMIND_ARIESD_CONFIG" \
      >> "$CREWMIND_ARIESD_LOG" 2>&1 &
  fi

  started=0
  for _ in $(seq 1 40); do
    if [[ -s "$CREWMIND_ARIESD_PID" ]]; then
      aries_pid="$(tr -d '[:space:]' < "$CREWMIND_ARIESD_PID")"
      if kill -0 "$aries_pid" 2>/dev/null && port_open "$CREWMIND_BIND_HOST" "$CREWMIND_ARIES_PORT"; then
        started=1
        break
      fi
      if ! kill -0 "$aries_pid" 2>/dev/null; then
        break
      fi
    fi
    sleep 0.25
  done

  if [[ "$started" != "1" ]]; then
    tail -n 40 "$CREWMIND_ARIESD_LOG" >&2 || true
    die "ariesd failed to start; log: ${CREWMIND_ARIESD_LOG}"
  fi
  info "ariesd is listening (pid ${aries_pid})"
fi

if [[ "$CREWMIND_TAILSCALE_SERVE" == "1" ]]; then
  [[ "$CREWMIND_BIND_HOST" == "127.0.0.1" || "$CREWMIND_BIND_HOST" == "localhost" ]] || \
    die "Tailscale Serve expects CREWMIND_BIND_HOST=127.0.0.1 (or localhost)"
  ts="$(tailscale_bin || true)"
  [[ -n "$ts" ]] || die "tailscale not found; install it or set CREWMIND_TAILSCALE_SERVE=0"
  "$ts" status --json >/dev/null 2>&1 || die "Tailscale is not connected; run: sudo tailscale up"

  info "configuring Tailscale Serve on HTTPS port ${CREWMIND_TAILSCALE_PORT}"
  if ! "$ts" serve --bg --https="$CREWMIND_TAILSCALE_PORT" "http://127.0.0.1:${CREWMIND_ARIES_PORT}"; then
    die "tailscale serve failed; grant operator access with: sudo tailscale set --operator=\$USER"
  fi

  public_url="$(resolved_public_url 2>/dev/null || true)"
  if [[ -n "$public_url" ]] && have curl; then
    public_ok=0
    for _ in $(seq 1 20); do
      if curl -fsS --max-time 3 "${public_url}/.well-known/aries" >/dev/null 2>&1; then
        public_ok=1
        break
      fi
      sleep 0.5
    done
    if [[ "$public_ok" != "1" ]]; then
      warn "ariesd is running, but ${public_url}/.well-known/aries did not answer yet"
      warn "check that HTTPS certificates are enabled for the tailnet and MagicDNS resolves the coordinator"
    else
      info "public HTTPS endpoint is reachable: ${public_url}"
    fi
  fi
else
  warn "Tailscale Serve is disabled; expose 127.0.0.1:${CREWMIND_ARIES_PORT} through your own HTTPS proxy"
fi

if [[ -s "$CREWMIND_WEB_CONFIG" ]]; then
  "${script_dir}/start-web.sh"
fi

info "coordinator is up"

