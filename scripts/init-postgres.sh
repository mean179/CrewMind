#!/usr/bin/env bash
# Initialize, start, and verify a user-owned local PostgreSQL cluster for Aries.
# The ariesd role is deliberately restricted: no superuser, CREATEDB,
# CREATEROLE, REPLICATION, or BYPASSRLS rights.

set -Eeuo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/common.sh"

ensure_runtime_dirs

initdb_bin="$(pg_tool initdb || true)"
pg_ctl_bin="$(pg_tool pg_ctl || true)"
psql_bin="$(pg_tool psql || true)"
pg_isready_bin="$(pg_tool pg_isready || true)"

[[ -n "$initdb_bin" && -n "$pg_ctl_bin" && -n "$psql_bin" && -n "$pg_isready_bin" ]] || \
  die "PostgreSQL tools not found; on CachyOS run: sudo pacman -S --needed postgresql"

for name in "$CREWMIND_PG_DB" "$CREWMIND_PG_ROLE" "$CREWMIND_PG_ADMIN_ROLE"; do
  valid_sql_name "$name" || die "invalid PostgreSQL identifier: $name"
done
[[ "$CREWMIND_PG_PORT" =~ ^[0-9]+$ ]] || die "CREWMIND_PG_PORT must be numeric"

pg_version="$("$initdb_bin" --version | awk '{print $3}')"
pg_major="${pg_version%%.*}"
(( pg_major >= 16 )) || die "PostgreSQL ${pg_version} is too old; Aries requires 16 or newer"

mkdir -p "$CREWMIND_PG_DIR" "$CREWMIND_PGDATA" "$CREWMIND_PGSOCKET"
chmod 700 "$CREWMIND_PG_DIR" "$CREWMIND_PGSOCKET"

if [[ ! -f "${CREWMIND_PGDATA}/PG_VERSION" ]]; then
  info "initializing a user-owned PostgreSQL ${pg_version} cluster"
  "$initdb_bin" \
    -D "$CREWMIND_PGDATA" \
    -U "$CREWMIND_PG_ADMIN_ROLE" \
    --encoding=UTF8 \
    --locale=C \
    --auth-local=trust \
    --auth-host=scram-sha-256 >/dev/null

  cat >> "${CREWMIND_PGDATA}/postgresql.conf" <<EOF

# CrewMind local coordinator overrides
listen_addresses = '127.0.0.1'
port = ${CREWMIND_PG_PORT}
unix_socket_directories = '${CREWMIND_PGSOCKET}'
password_encryption = 'scram-sha-256'
max_connections = 64
EOF

  cat > "${CREWMIND_PGDATA}/pg_hba.conf" <<'EOF'
# Local socket is private to this OS user (directory mode 0700).
local all all trust
host all all 127.0.0.1/32 scram-sha-256
host all all ::1/128 scram-sha-256
EOF
fi

if ! "$pg_ctl_bin" -D "$CREWMIND_PGDATA" status >/dev/null 2>&1; then
  if "$pg_isready_bin" -h "$CREWMIND_PG_HOST" -p "$CREWMIND_PG_PORT" >/dev/null 2>&1; then
    die "port ${CREWMIND_PG_PORT} is already used by another PostgreSQL server"
  fi
  info "starting PostgreSQL on ${CREWMIND_PG_HOST}:${CREWMIND_PG_PORT}"
  "$pg_ctl_bin" -D "$CREWMIND_PGDATA" -l "$CREWMIND_PGLOG" -w -t 30 start >/dev/null
fi

"$pg_isready_bin" -h "$CREWMIND_PG_HOST" -p "$CREWMIND_PG_PORT" >/dev/null || \
  die "PostgreSQL did not become ready; check ${CREWMIND_PGLOG}"

random_hex() {
  if have openssl; then
    openssl rand -hex 24
  else
    od -An -N24 -tx1 /dev/urandom | tr -d ' \n'
  fi
}

if [[ -s "$CREWMIND_PG_PASSWORD_FILE" ]]; then
  pg_password="$(tr -d '\r\n' < "$CREWMIND_PG_PASSWORD_FILE")"
else
  pg_password="$(random_hex)"
fi
[[ "$pg_password" =~ ^[0-9a-f]{32,}$ ]] || die "invalid stored PostgreSQL password; remove ${CREWMIND_PG_PASSWORD_FILE} to regenerate"

umask 077
printf '%s\n' "$pg_password" > "$CREWMIND_PG_PASSWORD_FILE"
printf '127.0.0.1:%s:%s:%s:%s\n' \
  "$CREWMIND_PG_PORT" "$CREWMIND_PG_DB" "$CREWMIND_PG_ROLE" "$pg_password" > "$CREWMIND_PGPASS"
chmod 600 "$CREWMIND_PG_PASSWORD_FILE" "$CREWMIND_PGPASS"

local_psql() {
  "$psql_bin" -X -v ON_ERROR_STOP=1 \
    -h "$CREWMIND_PGSOCKET" -p "$CREWMIND_PG_PORT" \
    -U "$CREWMIND_PG_ADMIN_ROLE" -d postgres "$@"
}

role_exists="$(local_psql -tAc "SELECT 1 FROM pg_roles WHERE rolname = '${CREWMIND_PG_ROLE}'")"
if [[ "$role_exists" != "1" ]]; then
  info "creating restricted PostgreSQL role ${CREWMIND_PG_ROLE}"
  local_psql -c "CREATE ROLE ${CREWMIND_PG_ROLE} LOGIN NOSUPERUSER NOCREATEROLE NOCREATEDB NOREPLICATION NOBYPASSRLS PASSWORD '${pg_password}'" >/dev/null
else
  local_psql -c "ALTER ROLE ${CREWMIND_PG_ROLE} NOSUPERUSER NOCREATEROLE NOCREATEDB NOREPLICATION NOBYPASSRLS PASSWORD '${pg_password}'" >/dev/null
fi

db_exists="$(local_psql -tAc "SELECT 1 FROM pg_database WHERE datname = '${CREWMIND_PG_DB}'")"
if [[ "$db_exists" != "1" ]]; then
  info "creating database ${CREWMIND_PG_DB} owned by ${CREWMIND_PG_ROLE}"
  local_psql -c "CREATE DATABASE ${CREWMIND_PG_DB} OWNER ${CREWMIND_PG_ROLE}" >/dev/null
else
  local_psql -c "ALTER DATABASE ${CREWMIND_PG_DB} OWNER TO ${CREWMIND_PG_ROLE}" >/dev/null
fi

dsn="postgres://${CREWMIND_PG_ROLE}@${CREWMIND_PG_HOST}:${CREWMIND_PG_PORT}/${CREWMIND_PG_DB}?sslmode=disable&passfile=${CREWMIND_PGPASS}"
identity="$("$psql_bin" "$dsn" -X -tAc "SELECT current_user || '@' || current_database()")"
[[ "$identity" == "${CREWMIND_PG_ROLE}@${CREWMIND_PG_DB}" ]] || die "database verification failed: got '${identity}'"

info "PostgreSQL ready as ${identity} (runtime data: ${CREWMIND_PGDATA})"

