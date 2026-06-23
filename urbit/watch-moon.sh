#!/usr/bin/env bash
# Keep the moon running in tmux (restart session if it dies). For launchd/systemd.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if [[ -f "${SCRIPT_DIR}/.env" ]]; then
  # shellcheck disable=SC1091
  source "${SCRIPT_DIR}/.env"
fi

SESSION="${URBIT_TMUX_SESSION:-oura-moon}"
INTERVAL="${URBIT_WATCH_INTERVAL_SEC:-30}"

cleanup() {
  "${SCRIPT_DIR}/stop-moon.sh" 2>/dev/null || true
  exit 0
}
trap cleanup TERM INT

while true; do
  if ! tmux has-session -t "$SESSION" 2>/dev/null; then
    echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) tmux session '${SESSION}' missing — starting moon"
    "${SCRIPT_DIR}/run-moon.sh" || true
  fi
  sleep "$INTERVAL" &
  wait $!
done