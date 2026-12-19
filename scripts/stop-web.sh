#!/usr/bin/env bash
# Stop the release workbench BFF.

set -Eeuo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/common.sh"

clear_tailscale=0
while (($# > 0)); do
  case "$1" in
    --clear-tailscale) clear_tailscale=1 ;;
    -h|--help) printf 'usage: crewmind web stop [--clear-tailscale]\n'; exit 0 ;;
    *) die "unknown option: $1" ;;
  esac
  shift
done

if [[ -s "$CREWMIND_WEB_PID" ]]; then
  pid="$(tr -d '[:space:]' < "$CREWMIND_WEB_PID")"
  if kill -0 "$pid" 2>/dev/null; then
    info "stopping web workbench (pid ${pid})"
    kill -TERM "$pid" 2>/dev/null || true
    for _ in $(seq 1 30); do
      kill -0 "$pid" 2>/dev/null || break
      sleep 0.2
    done
    if kill -0 "$pid" 2>/dev/null; then
      kill -KILL "$pid" 2>/dev/null || true
    fi
  fi
  rm -f "$CREWMIND_WEB_PID"
else
  info "web workbench is not running"
fi

if [[ "$clear_tailscale" == "1" && -s "$CREWMIND_WEB_CONFIG" ]]; then
  web_port="$(python3 - "$CREWMIND_WEB_CONFIG" <<'PY'
import json, sys
print(json.load(open(sys.argv[1], encoding='utf-8'))['port'])
PY
)"
  ts="$(tailscale_bin || true)"
  if [[ -n "$ts" && -n "$web_port" ]]; then
    info "removing Tailscale Serve on HTTPS port ${web_port}"
    "$ts" serve --https="$web_port" off || warn "could not remove web Tailscale Serve configuration"
  fi
fi
