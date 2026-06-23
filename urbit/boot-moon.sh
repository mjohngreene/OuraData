#!/usr/bin/env bash
# Boot the OuraData Urbit moon pier (first run only).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if [[ -f "${SCRIPT_DIR}/.env" ]]; then
  # shellcheck disable=SC1091
  source "${SCRIPT_DIR}/.env"
fi

MOON_NAME="${URBIT_MOON_NAME:-}"
MOON_KEY="${URBIT_MOON_KEY:-}"
MOON_KEY_FILE="${URBIT_MOON_KEY_FILE:-}"
PIER="${URBIT_PIER:-oura-moon}"
URBIT_BIN="${URBIT_BIN:-${SCRIPT_DIR}/urbit}"

if [[ -z "$MOON_NAME" ]]; then
  echo "Set URBIT_MOON_NAME in urbit/.env (moon name without ~)." >&2
  exit 1
fi

if [[ -z "$MOON_KEY" && -z "$MOON_KEY_FILE" ]]; then
  echo "Set URBIT_MOON_KEY or URBIT_MOON_KEY_FILE in urbit/.env." >&2
  exit 1
fi

if [[ ! -x "$URBIT_BIN" ]]; then
  echo "Urbit binary not found at ${URBIT_BIN}. Run: curl -L https://urbit.org/install/macos-aarch64/latest | tar xzk -s '/.*/urbit/'" >&2
  exit 1
fi

if [[ -d "$PIER" ]]; then
  echo "Pier ${PIER}/ already exists. Start it with: ${SCRIPT_DIR}/start-moon.sh" >&2
  exit 1
fi

BOOT_ARGS=(-w "$MOON_NAME" -c "$PIER" -t)
if [[ -n "$MOON_KEY_FILE" ]]; then
  BOOT_ARGS+=(-k "$MOON_KEY_FILE")
else
  BOOT_ARGS+=(-G "$MOON_KEY")
fi

if [[ -n "${URBIT_HTTP_PORT:-}" ]]; then
  BOOT_ARGS+=(--http-port "$URBIT_HTTP_PORT")
fi

echo "Booting moon ~${MOON_NAME} into pier ${PIER}/ (this takes several minutes)..."
exec "$URBIT_BIN" "${BOOT_ARGS[@]}"