#!/usr/bin/env bash
# Fast checks that need no running coordinator, Tailscale, or PostgreSQL.

set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
failures=0

pass() { printf '[pass] %s\n' "$*"; }
fail() { printf '[fail] %s\n' "$*"; failures=$((failures + 1)); }
contains() {
  local file="$1" needle="$2" label="$3"
  if grep -Fq -- "$needle" "$file"; then
    pass "$label"
  else
    fail "$label (missing '$needle' in $file)"
  fi
}

for script in "$ROOT"/bin/crewmind "$ROOT"/scripts/*.sh "$ROOT"/scripts/lib/*.sh "$ROOT"/tests/*.sh; do
  if bash -n "$script"; then
    pass "shell syntax: ${script#${ROOT}/}"
  else
    fail "shell syntax: ${script#${ROOT}/}"
  fi
done

contains "$ROOT/config/ariesd.yaml.template" "control_schema: crewmind_control" "coordinator uses multi-project control store"
contains "$ROOT/config/ariesd.yaml.template" "mode: proxy" "coordinator runs Aries behind TLS proxy"
contains "$ROOT/config/ariesd.yaml.template" "public_urls:" "coordinator pins public HTTPS URL"
if grep -Fq 'coordinators:' "$ROOT/config/ariesd.yaml.template"; then
  fail "multi-project config must not set one-project coordinators:"
else
  pass "multi-project config omits one-project coordinators:"
fi

contains "$ROOT/config/aries.yaml.template" "server:" "client config has server URL"
contains "$ROOT/config/aries.yaml.template" "kind: github" "client config names GitHub forge"
contains "$ROOT/config/workflow.yaml" "check: landed" "workflow requires landed evidence"
contains "$ROOT/deploy/github/PULL_REQUEST_TEMPLATE.md" "Aries: cm-..." "PR template contains Aries trailer"

contains "$ROOT/prompts/split-task-plan.md" "\`dep\`" "planner prompt uses Aries dep tool"
contains "$ROOT/prompts/split-task-plan.md" "\`gate\`" "planner prompt can add human gates"
contains "$ROOT/prompts/split-task-plan.md" "不要写实现代码" "planner prompt keeps planning and execution separate"
contains "$ROOT/prompts/worker-protocol.md" "git commit --trailer \"Aries:" "worker protocol requires Aries commit trailer"

if [[ -f "$ROOT/third_party/aries/go.mod" && -f "$ROOT/third_party/aries/LICENSE" && -d "$ROOT/third_party/aries/cmd/aries" && -d "$ROOT/third_party/aries/cmd/ariesd" ]]; then
  pass "Aries 0.12.0 source and license are vendored"
else
  fail "vendored Aries source is incomplete"
fi
contains "$ROOT/scripts/build-aries.sh" "third_party/aries" "build defaults to vendored Aries source"

if python_bin="$(command -v python3 2>/dev/null)"; then
  if "$python_bin" -m json.tool "$ROOT/deploy/mcp/aries.mcp.json" >/dev/null; then
    pass "DSH MCP template is valid JSON"
  else
    fail "DSH MCP template is invalid JSON"
  fi
fi

if grep -Fq '.runtime/' "$ROOT/.gitignore"; then
  pass ".runtime is ignored by git"
else
  fail ".gitignore does not exclude .runtime/"
fi

if (( failures > 0 )); then
  printf '\n%d static check(s) failed.\n' "$failures" >&2
  exit 1
fi

printf '\nall static checks passed\n'

