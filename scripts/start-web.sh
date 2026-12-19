#!/usr/bin/env bash
# Start the release workbench BFF and expose it on its own Tailscale Serve port.

set -Eeuo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/common.sh"

ensure_runtime_dirs
[[ -s "$CREWMIND_WEB_CONFIG" ]] || die "web workbench is not initialized; run: bin/crewmind web-init --repo PATH"
[[ -f "${CREWMIND_ROOT}/web/index.html" ]] || die "web frontend is missing: ${CREWMIND_ROOT}/web/index.html"
need python3 "install python3"

read -r web_host web_port web_public_url < <(python3 - "$CREWMIND_WEB_CONFIG" <<'PY'
import json, sys
cfg=json.load(open(sys.argv[1], encoding='utf-8'))
print(cfg['host'], cfg['port'], cfg.get('public_url', ''))
PY
)

web_running=0
if [[ -s "$CREWMIND_WEB_PID" ]]; then
  pid="$(tr -d '[:space:]' < "$CREWMIND_WEB_PID")"
  if kill -0 "$pid" 2>/dev/null; then
    web_running=1
    info "web workbench is already running (pid ${pid})"
  else
    rm -f "$CREWMIND_WEB_PID"
  fi
fi

if [[ "$web_running" != "1" ]]; then
  if port_open "$web_host" "$web_port"; then
    die "${web_host}:${web_port} is already in use by another process"
  fi

  : >> "$CREWMIND_WEB_LOG"
  chmod 600 "$CREWMIND_WEB_LOG"
  info "starting web workbench on ${web_host}:${web_port}"
  detach=()
  have setsid && detach=(setsid)
  nohup "${detach[@]}" bash -c 'echo "$$" > "$1"; exec "$2" "$3" serve --config "$4"' _ \
    "$CREWMIND_WEB_PID" "$(command -v python3)" "${CREWMIND_ROOT}/scripts/web_server.py" "$CREWMIND_WEB_CONFIG" \
    </dev/null >> "$CREWMIND_WEB_LOG" 2>&1 &

  started=0
  for _ in $(seq 1 50); do
    if [[ -s "$CREWMIND_WEB_PID" ]]; then
      pid="$(tr -d '[:space:]' < "$CREWMIND_WEB_PID")"
      if kill -0 "$pid" 2>/dev/null && port_open "$web_host" "$web_port"; then
        started=1
        break
      fi
      if ! kill -0 "$pid" 2>/dev/null; then
        break
      fi
    fi
    sleep 0.2
  done
  if [[ "$started" != "1" ]]; then
    tail -n 40 "$CREWMIND_WEB_LOG" >&2 || true
    die "web workbench failed to start; log: ${CREWMIND_WEB_LOG}"
  fi
  info "web workbench is listening (pid ${pid})"
fi

if [[ "$CREWMIND_TAILSCALE_SERVE" == "1" ]]; then
  ts="$(tailscale_bin || true)"
  [[ -n "$ts" ]] || die "tailscale not found"
  tailscale_running || die "Tailscale is not connected; run: sudo tailscale up"
  info "configuring Tailscale Serve on HTTPS port ${web_port}"
  "$ts" serve --bg --https="$web_port" "http://${web_host}:${web_port}" \
    || die "tailscale serve failed for port ${web_port}"
  [[ -n "$web_public_url" ]] && info "release workbench: ${web_public_url}"
else
  warn "Tailscale Serve is disabled; expose http://${web_host}:${web_port} through your own proxy"
fi
