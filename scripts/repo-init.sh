#!/usr/bin/env bash
# Write the Aries project config, PR template, and workflow into a code repo.

set -Eeuo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/common.sh"

force=0
repo=""
while (($# > 0)); do
  case "$1" in
    --force) force=1 ;;
    -h|--help)
      printf 'usage: crewmind repo-init REPO_PATH [--force]\n'
      exit 0
      ;;
    -*) die "unknown option: $1" ;;
    *)
      [[ -z "$repo" ]] || die "repo-init takes one repository path"
      repo="$(_expand_home "$1")"; shift
      ;;
  esac
done

[[ -n "$repo" ]] || die "usage: crewmind repo-init REPO_PATH [--force]"
project_id_value="$(project_id)" || die "coordinator is not initialized; run: bin/crewmind init"
public_url="$(resolved_public_url 2>/dev/null)" || die "public URL is unknown; run: bin/crewmind init"

mkdir -p "$repo" "${repo}/.github" "${repo}/.aries"

write_file() {
  local target="$1" source_file="$2"
  if [[ -e "$target" && "$force" != "1" ]]; then
    warn "leaving existing file unchanged: ${target}"
    return
  fi
  cp "$source_file" "$target"
  info "wrote ${target}"
}

aries_cfg="${repo}/.aries.yaml"
if [[ -e "$aries_cfg" && "$force" != "1" ]]; then
  warn "leaving existing file unchanged: ${aries_cfg}"
else
  cat > "$aries_cfg" <<EOF
project: ${project_id_value}
server:
  url: ${public_url}
forge:
  kind: github
EOF
  info "wrote ${aries_cfg}"
fi

write_file "${repo}/.github/PULL_REQUEST_TEMPLATE.md" "${CREWMIND_ROOT}/deploy/github/PULL_REQUEST_TEMPLATE.md"
write_file "${repo}/.aries/workflow.yaml" "${CREWMIND_ROOT}/config/workflow.yaml"

cat <<EOF

Next steps in ${repo}:
  1. Review and commit .aries.yaml, .github/PULL_REQUEST_TEMPLATE.md, and
     .aries/workflow.yaml.
  2. Push to GitHub.
  3. As the project admin, apply the workflow:
       ARIES_KEY_FILE=${CREWMIND_ADMIN_KEY} aries -C ${repo} workflow diff .aries/workflow.yaml
       ARIES_KEY_FILE=${CREWMIND_ADMIN_KEY} aries -C ${repo} workflow set .aries/workflow.yaml
  4. For another machine, run on the coordinator:
       bin/crewmind invite --harness codex --principal agent-codex
     then on that machine:
       bin/crewmind join '<invite-url>' --repo ${repo}
  5. The manual identity fallback remains available with:
       bin/crewmind setup-agent --harness codex --repo ${repo} --principal agent-codex --key ~/.ssh/<agent-key>
EOF

