#!/usr/bin/env bash
# Register the read-only Aries service identity and initialize the web BFF.

set -Eeuo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/common.sh"

repo=""
owner="${CREWMIND_ADMIN_PRINCIPAL}"
port="${CREWMIND_WEB_PORT}"
principal="crewmind-web-reader"

while (($# > 0)); do
  case "$1" in
    --repo) [[ $# -ge 2 ]] || die "--repo needs a path"; repo="$(_expand_home "$2")"; shift 2 ;;
    --owner) [[ $# -ge 2 ]] || die "--owner needs a principal"; owner="$2"; shift 2 ;;
    --port) [[ $# -ge 2 ]] || die "--port needs a number"; port="$2"; shift 2 ;;
    -h|--help)
      cat <<'EOF'
usage: crewmind web-init --repo PATH [--owner PRINCIPAL] [--port 9443]
EOF
      exit 0
      ;;
    *) die "unknown option: $1" ;;
  esac
done

[[ -n "$repo" ]] || die "give --repo PATH"
[[ -f "${repo}/.aries.yaml" ]] || die "${repo} has no .aries.yaml"
[[ "$port" =~ ^[0-9]+$ ]] && (( port > 0 && port <= 65535 )) || die "invalid --port: ${port}"
valid_principal "$owner" || die "invalid --owner principal: ${owner}"
need python3 "install python3"
[[ -s "$CREWMIND_WEB_PID" ]] && pid="$(tr -d '[:space:]' < "$CREWMIND_WEB_PID")" || pid=""
[[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null && die "web workbench is running; stop it before changing its configuration"
port_open "$CREWMIND_WEB_HOST" "$port" && die "${CREWMIND_WEB_HOST}:${port} is already in use"

task_aries="$(resolve_aries || true)"
[[ -n "$task_aries" && -x "$task_aries" ]] || die "aries is not built or on PATH; run: bin/crewmind build"
port_open "$CREWMIND_BIND_HOST" "$CREWMIND_ARIES_PORT" || die "ariesd is not running; run: bin/crewmind up"

info "registering read-only Aries service principal '${principal}'"
"${CREWMIND_ROOT}/scripts/manage-identity.sh" create "$principal" --kind service --owner "$owner"
reader_key="${HOME}/.ssh/crewmind_${principal}_ed25519"
[[ -f "$reader_key" ]] || die "reader private key was not created: ${reader_key}"

python3 "${CREWMIND_ROOT}/scripts/web_server.py" init-config \
  --repo "$repo" \
  --reader-principal "$principal" \
  --reader-key "$reader_key" \
  --host "$CREWMIND_WEB_HOST" \
  --port "$port" \
  --config "$CREWMIND_WEB_CONFIG" \
  --data "$CREWMIND_WEB_DATA"

cat <<EOF

Next:
  bin/crewmind web start
  bin/crewmind web status
EOF
