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
contains "$ROOT/web/index.html" "/api/snapshot" "web frontend reads the coordinator snapshot API"
contains "$ROOT/web/index.html" "new EventSource('/api/events')" "web frontend subscribes to coordinator events"
contains "$ROOT/web/index.html" "Aries 只读投影" "web requirements are an Aries read-only projection"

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
  python_files=(
    "$ROOT"/scripts/*.py
    "$ROOT"/scripts/lib/*.py
    "$ROOT"/tests/*.py
  )
  if "$python_bin" -m py_compile "${python_files[@]}"; then
    pass "Python helper syntax"
  else
    fail "Python helper syntax"
  fi
  if "$python_bin" -m unittest discover -s "$ROOT/tests" -p 'test_*.py' >/dev/null; then
    pass "onboarding, requirement, and web tests"
  else
    fail "onboarding, requirement, and web tests"
  fi
  if node_bin="$(command -v node 2>/dev/null)"; then
    "$python_bin" - "$ROOT/web/index.html" /tmp/crewmind-web-check.js <<'PY'
import re
import sys
from pathlib import Path

text = Path(sys.argv[1]).read_text(encoding="utf-8")
match = re.search(r"<script>\n(.*)\n</script>", text, re.S)
if not match:
    raise SystemExit(1)
Path(sys.argv[2]).write_text(match.group(1), encoding="utf-8")
PY
    if "$node_bin" --check /tmp/crewmind-web-check.js >/dev/null; then
      pass "web frontend JavaScript syntax"
    else
      fail "web frontend JavaScript syntax"
    fi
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

