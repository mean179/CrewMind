#!/usr/bin/env bash
# Preflight and optional lifecycle smoke test for the CrewMind demo.

set -Eeuo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/common.sh"

principal="" key_path="" repo="$CREWMIND_ADMIN_REPO_DIR" smoke=0
while (($# > 0)); do
  case "$1" in
    --principal) [[ $# -ge 2 ]] || die "--principal needs a value"; principal="$2"; shift 2 ;;
    --key) [[ $# -ge 2 ]] || die "--key needs a path"; key_path="$(_expand_home "$2")"; shift 2 ;;
    --repo) [[ $# -ge 2 ]] || die "--repo needs a path"; repo="$(_expand_home "$2")"; shift 2 ;;
    --smoke) smoke=1 ;;
    -h|--help)
      cat <<'EOF'
usage: crewmind verify [--principal NAME [--key PATH]] [--repo PATH] [--smoke]

  --principal  also verify that an independent agent identity can run whoami,
               ready, and prime
  --repo       checkout whose .aries.yaml the principal/connectivity checks use
  --smoke      create and clean up a temporary Aries chore issue (writes state)
EOF
      exit 0
      ;;
    *) die "unknown option: $1" ;;
  esac
done

failures=0
pass() { printf '[pass] %s\n' "$*"; }
fail() { printf '[fail] %s\n' "$*" >&2; failures=$((failures + 1)); }

project_id_value="$(project_id 2>/dev/null || true)"
[[ -n "$project_id_value" ]] && pass "project config exists (${project_id_value})" || fail "project is not initialized"

public_url="$(resolved_public_url 2>/dev/null || true)"
[[ "$public_url" == https://* ]] && pass "public HTTPS URL: ${public_url}" || fail "public HTTPS URL is unknown"

psql_bin="$(pg_tool psql || true)"
pg_isready_bin="$(pg_tool pg_isready || true)"
if [[ -n "$pg_isready_bin" ]] && "$pg_isready_bin" -h "$CREWMIND_PG_HOST" -p "$CREWMIND_PG_PORT" >/dev/null 2>&1; then
  pass "PostgreSQL is accepting connections"
else
  fail "PostgreSQL is not reachable on ${CREWMIND_PG_HOST}:${CREWMIND_PG_PORT}"
fi

if [[ -n "$psql_bin" && -s "$CREWMIND_PGPASS" ]]; then
  dsn="postgres://${CREWMIND_PG_ROLE}@${CREWMIND_PG_HOST}:${CREWMIND_PG_PORT}/${CREWMIND_PG_DB}?sslmode=disable&passfile=${CREWMIND_PGPASS}"
  rights="$("$psql_bin" "$dsn" -X -tAc "SELECT concat(rolsuper::int, rolcreatedb::int, rolcreaterole::int, rolreplication::int, rolbypassrls::int) FROM pg_roles WHERE rolname = current_user" 2>/dev/null || true)"
  if [[ "$rights" == "00000" ]]; then
    pass "ariesd PostgreSQL role is restricted"
  else
    fail "ariesd PostgreSQL role has unexpected rights (${rights:-query failed})"
  fi
fi

if [[ -s "$CREWMIND_ARIESD_PID" ]] && kill -0 "$(tr -d '[:space:]' < "$CREWMIND_ARIESD_PID")" 2>/dev/null; then
  pass "ariesd process is running"
else
  fail "ariesd process is not running"
fi

if port_open "$CREWMIND_BIND_HOST" "$CREWMIND_ARIES_PORT"; then
  pass "ariesd proxy listener is open on ${CREWMIND_BIND_HOST}:${CREWMIND_ARIES_PORT}"
else
  fail "ariesd proxy listener is closed"
fi

if [[ "$CREWMIND_TAILSCALE_SERVE" == "1" ]]; then
  if tailscale_running; then
    pass "Tailscale is connected"
    ts="$(tailscale_bin)"
    if "$ts" serve status 2>/dev/null | grep -Fq "127.0.0.1:${CREWMIND_ARIES_PORT}"; then
      pass "Tailscale Serve forwards to ariesd"
    else
      fail "Tailscale Serve does not forward to 127.0.0.1:${CREWMIND_ARIES_PORT}"
    fi
  else
    fail "Tailscale is not connected"
  fi
else
  pass "Tailscale Serve disabled; using configured external HTTPS proxy"
fi

if [[ -n "$public_url" ]] && have curl; then
  if curl -fsS --max-time 10 "${public_url}/.well-known/aries" >/dev/null 2>&1; then
    pass "public HTTPS discovery endpoint answers"
  else
    fail "${public_url}/.well-known/aries is not reachable"
  fi
fi

aries_bin="$(resolve_aries || true)"
if [[ -n "$aries_bin" && -f "$CREWMIND_ADMIN_KEY" ]] && admin_aries whoami >/dev/null 2>&1; then
  pass "bootstrap admin can authenticate"
  if admin_aries ready -n 1 >/dev/null 2>&1; then
    pass "bootstrap admin can list ready work"
  else
    fail "bootstrap admin could not query ready work"
  fi
else
  fail "bootstrap admin authentication failed"
fi

if [[ -n "$principal" ]]; then
  if [[ -z "$key_path" && -f "${CREWMIND_IDENTITIES_DIR}/${principal}.env" ]]; then
    # shellcheck disable=SC1090
    source "${CREWMIND_IDENTITIES_DIR}/${principal}.env"
    key_path="${KEY_PATH:-}"
  fi
  if [[ -z "$key_path" || ! -f "$key_path" ]]; then
    fail "no private key for principal ${principal}; pass --key PATH"
  elif [[ -n "$aries_bin" ]]; then
    if ARIES_KEY_FILE="$key_path" "$aries_bin" -C "$repo" whoami >/dev/null 2>&1; then
      pass "principal ${principal} can authenticate from ${repo}"
    else
      fail "principal ${principal} cannot authenticate from ${repo}"
    fi
    if ARIES_KEY_FILE="$key_path" "$aries_bin" -C "$repo" ready -n 1 >/dev/null 2>&1; then
      pass "principal ${principal} can query ready work"
    else
      fail "principal ${principal} could not query ready work"
    fi
    if ARIES_KEY_FILE="$key_path" "$aries_bin" -C "$repo" prime >/dev/null 2>&1; then
      pass "principal ${principal} can run prime"
    else
      fail "principal ${principal} could not run prime"
    fi
  fi
fi

if [[ "$smoke" == "1" ]] && [[ -n "$aries_bin" ]] && admin_aries whoami >/dev/null 2>&1; then
  stamp="$(date -u +%Y%m%dT%H%M%SZ)"
  title="CrewMind smoke ${stamp}"
  memory_key="crewmind-smoke-${stamp}"
  if issue_id="$(admin_aries create "$title" -t chore --body "Automated lifecycle smoke; safe to close." --acceptance "- smoke lifecycle verified" 2>/dev/null)"; then
    pass "created temporary issue ${issue_id}"
  else
    fail "could not create temporary issue"
    issue_id=""
  fi
  if [[ -n "$issue_id" ]]; then
    admin_aries start "$issue_id" --for 5m >/dev/null 2>&1 && pass "claimed temporary issue" || fail "could not claim temporary issue"
    admin_aries handoff "$issue_id" "Automated smoke handoff" --state partial --next "clean up" >/dev/null 2>&1 && pass "recorded handoff" || fail "could not record handoff"
    admin_aries remember "$memory_key" "Automated CrewMind smoke memory" --tag smoke --issue "$issue_id" >/dev/null 2>&1 && pass "wrote shared memory" || fail "could not write shared memory"
    admin_aries recall --key "$memory_key" >/dev/null 2>&1 && pass "recalled shared memory" || fail "could not recall shared memory"
    admin_aries close "$issue_id" --force --reason "Automated smoke cleanup" >/dev/null 2>&1 && pass "closed temporary issue" || fail "could not close temporary issue"
    admin_aries forget "$memory_key" >/dev/null 2>&1 || true
  fi
fi

if (( failures > 0 )); then
  printf '\n%d verification step(s) failed.\n' "$failures" >&2
  exit 1
fi
info "all verification steps passed"

