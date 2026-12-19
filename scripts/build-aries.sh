#!/usr/bin/env bash
# Build the pinned Aries source checkout into .runtime/bin without installing
# anything system-wide.

set -Eeuo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/common.sh"

ensure_runtime_dirs

if [[ "$CREWMIND_SKIP_BUILD" == "1" ]]; then
  aries="$(resolve_aries || true)"
  ariesd="$(resolve_ariesd || true)"
  [[ -n "$aries" ]] || die "CREWMIND_SKIP_BUILD=1 but aries is not on PATH"
  [[ -n "$ariesd" ]] || die "CREWMIND_SKIP_BUILD=1 but ariesd is not on PATH"
  info "using existing aries: $aries"
  info "using existing ariesd: $ariesd"
  exit 0
fi

source_dir="$(_expand_home "${ARIES_SRC:-${CREWMIND_ROOT}/third_party/aries}")"
[[ -f "${source_dir}/go.mod" ]] || die "Aries source not found at ${source_dir}; set ARIES_SRC or CREWMIND_SKIP_BUILD=1"
[[ -d "${source_dir}/cmd/aries" && -d "${source_dir}/cmd/ariesd" ]] || die "${source_dir} does not look like an Aries 0.12 source tree"
need go "install Go 1.27 or set CREWMIND_SKIP_BUILD=1"

info "building aries from ${source_dir}"
(
  cd "$source_dir"
  go build -trimpath -o "${CREWMIND_ARIES_BIN}.tmp" ./cmd/aries
  go build -trimpath -o "${CREWMIND_ARIESD_BIN}.tmp" ./cmd/ariesd
)
mv "${CREWMIND_ARIES_BIN}.tmp" "$CREWMIND_ARIES_BIN"
mv "${CREWMIND_ARIESD_BIN}.tmp" "$CREWMIND_ARIESD_BIN"
chmod 755 "$CREWMIND_ARIES_BIN" "$CREWMIND_ARIESD_BIN"

info "built $("$CREWMIND_ARIES_BIN" version | head -n 1)"
info "binaries: ${CREWMIND_BIN_DIR}"

