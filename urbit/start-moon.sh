#!/usr/bin/env bash
# Start an already-booted moon pier.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if [[ -f "${SCRIPT_DIR}/.env" ]]; then
  # shellcheck disable=SC1091
  source "${SCRIPT_DIR}/.env"
fi

PIER="${URBIT_PIER:-oura-moon}"
RUN="${PIER}/.run"

if [[ ! -x "$RUN" ]]; then
  echo "Pier not booted yet. Run ${SCRIPT_DIR}/boot-moon.sh first." >&2
  exit 1
fi

ARGS=()
if [[ -n "${URBIT_HTTP_PORT:-}" ]]; then
  ARGS+=(--http-port "$URBIT_HTTP_PORT")
fi

exec "$RUN" "${ARGS[@]}"