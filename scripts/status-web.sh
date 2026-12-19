#!/usr/bin/env bash
# Show release workbench process and connectivity state.

set -Eeuo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/common.sh"

failures=0
ok() { printf '  [ok]   %s\n' "$*"; }
bad() { printf '  [fail] %s\n' "$*" >&2; failures=$((failures + 1)); }

printf 'CrewMind release workbench\n'
if [[ ! -s "$CREWMIND_WEB_CONFIG" ]]; then
  bad "not initialized; run: bin/crewmind web-init --repo PATH"
  exit 1
fi
web_host="$(python3 - "$CREWMIND_WEB_CONFIG" <<'PY'
import json, sys
print(json.load(open(sys.argv[1], encoding='utf-8'))['host'])
PY
)"
web_port="$(python3 - "$CREWMIND_WEB_CONFIG" <<'PY'
import json, sys
print(json.load(open(sys.argv[1], encoding='utf-8'))['port'])
PY
)"
web_url="$(python3 - "$CREWMIND_WEB_CONFIG" <<'PY'
import json, sys
print(json.load(open(sys.argv[1], encoding='utf-8')).get('public_url', ''))
PY
)"

ok "config: ${CREWMIND_WEB_CONFIG}"
[[ -n "$web_url" ]] && ok "URL: ${web_url}"
if [[ -s "$CREWMIND_WEB_PID" ]] && kill -0 "$(tr -d '[:space:]' < "$CREWMIND_WEB_PID")" 2>/dev/null; then
  ok "process is running (pid $(tr -d '[:space:]' < "$CREWMIND_WEB_PID"))"
elif port_open "$web_host" "$web_port"; then
  ok "${web_host}:${web_port} is listening (not started by this pidfile)"
else
  bad "not listening on ${web_host}:${web_port}"
fi

if [[ -n "$web_url" ]] && have curl; then
  if curl --noproxy '*' -fsS --max-time 3 "${web_url}/api/health" >/dev/null 2>&1; then
    ok "public health endpoint is reachable"
  else
    bad "public health endpoint did not answer: ${web_url}/api/health"
  fi
fi

if (( failures > 0 )); then
  printf '\n%d workbench check(s) failed.\n' "$failures" >&2
  exit 1
fi
info "release workbench is healthy"
