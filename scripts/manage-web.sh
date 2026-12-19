#!/usr/bin/env bash
# Start, stop, inspect, or foreground-run the release workbench BFF.

set -Eeuo pipefail
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

action="${1:-}"
[[ -n "$action" ]] || action="status"
shift || true

case "$action" in
  start) exec "${script_dir}/start-web.sh" "$@" ;;
  stop) exec "${script_dir}/stop-web.sh" "$@" ;;
  status) exec "${script_dir}/status-web.sh" "$@" ;;
  serve)
    source "${script_dir}/lib/common.sh"
    [[ -s "$CREWMIND_WEB_CONFIG" ]] || die "web workbench is not initialized; run: bin/crewmind web-init --repo PATH"
    exec python3 "${script_dir}/web_server.py" serve --config "$CREWMIND_WEB_CONFIG"
    ;;
  -h|--help|help)
    printf 'usage: crewmind web [start|stop|status|serve]\n'
    ;;
  *) printf 'crewmind: error: unknown web action: %s\n' "$action" >&2; exit 1 ;;
esac
