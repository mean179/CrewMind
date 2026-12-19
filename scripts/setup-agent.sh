#!/usr/bin/env bash
# Configure Claude Code, Codex, or a manual DSH MCP entry for one identity.

set -Eeuo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/common.sh"

harness="" repo="" principal="" key_path=""
while (($# > 0)); do
  case "$1" in
    --harness) [[ $# -ge 2 ]] || die "--harness needs a value"; harness="$2"; shift 2 ;;
    --repo) [[ $# -ge 2 ]] || die "--repo needs a path"; repo="$(_expand_home "$2")"; shift 2 ;;
    --principal) [[ $# -ge 2 ]] || die "--principal needs a value"; principal="$2"; shift 2 ;;
    --key) [[ $# -ge 2 ]] || die "--key needs a path"; key_path="$(_expand_home "$2")"; shift 2 ;;
    -h|--help)
      cat <<'EOF'
usage: crewmind setup-agent --harness claude-code|codex|dsh --repo PATH [--principal NAME] [--key PATH]
EOF
      exit 0
      ;;
    *) die "unknown option: $1" ;;
  esac
done

case "$harness" in
  claude-code|codex|dsh) ;;
  *) die "--harness must be claude-code, codex, or dsh" ;;
esac
[[ -d "$repo" ]] || die "repository directory not found: ${repo}"
[[ -f "${repo}/.aries.yaml" ]] || die "${repo}/.aries.yaml not found; run: bin/crewmind repo-init ${repo}"

if [[ -z "$key_path" ]]; then
  [[ -n "$principal" ]] || die "give --principal (to use local identity metadata) or --key PATH"
  meta="${CREWMIND_IDENTITIES_DIR}/${principal}.env"
  [[ -f "$meta" ]] || die "no local metadata for ${principal}; pass --key PATH"
  # shellcheck disable=SC1090
  source "$meta"
  key_path="${KEY_PATH:-}"
  [[ -n "$key_path" ]] || die "identity ${principal} has no local private key path; pass --key PATH"
fi

[[ -f "$key_path" ]] || die "private key not found: ${key_path}"
mode="$(stat -c '%a' "$key_path" 2>/dev/null || stat -f '%Lp' "$key_path" 2>/dev/null || true)"
if [[ -n "$mode" && "${mode: -2}" != "00" ]]; then
  chmod 600 "$key_path"
  warn "tightened permissions on ${key_path} to 0600"
fi

aries_bin="$(resolve_aries || true)"
[[ -n "$aries_bin" && -x "$aries_bin" ]] || die "aries is not built or on PATH; run: bin/crewmind build"

export ARIES_KEY_FILE="$key_path"
export ARIES_HARNESS="$harness"

if ! whoami_out="$("$aries_bin" -C "$repo" whoami 2>&1)"; then
  printf '%s\n' "$whoami_out" >&2
  die "could not authenticate with ${key_path}"
fi
info "identity verified: $(printf '%s\n' "$whoami_out" | sed -n '1p')"

case "$harness" in
  claude-code|codex)
    info "running aries setup ${harness} --write in ${repo}"
    "$aries_bin" -C "$repo" setup "$harness" --write
    "$aries_bin" -C "$repo" setup "$harness" --check
    ;;
  dsh)
    json_escape() {
      local value="$1"
      value=${value//\\/\\\\}
      value=${value//\"/\\\"}
      printf '%s' "$value"
    }
    snippet="${CREWMIND_RUNTIME_DIR}/dsh-aries.mcp.json"
    cat > "$snippet" <<EOF
{
  "mcpServers": {
    "aries": {
      "type": "stdio",
      "command": "$(json_escape "$aries_bin")",
      "args": ["-C", "$(json_escape "$repo")", "mcp"],
      "env": {
        "ARIES_HARNESS": "dsh",
        "ARIES_KEY_FILE": "$(json_escape "$key_path")"
      }
    }
  }
}
EOF
    chmod 600 "$snippet"
    info "DSH MCP snippet: ${snippet}"
    if have python3 && python3 "${CREWMIND_ROOT}/scripts/onboarding.py" configure-dsh \
      --repo "$repo" --key "$key_path"; then
      info "updated DSH profile patch files that did not already define mcp-aries"
    else
      warn "could not update DSH profiles automatically; merge ${snippet} into cordis.patch.yml"
    fi
    ;;
esac

info "connectivity check:"
"$aries_bin" -C "$repo" ready -n 3

cat <<EOF

Session environment (keep per-instance keys out of the committed repo):
  export ARIES_KEY_FILE=${key_path}
  export ARIES_HARNESS=${harness}

For DSH, require every new session to call the Aries MCP "prime" tool first.
EOF

