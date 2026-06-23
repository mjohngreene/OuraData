#!/usr/bin/env bash
# Run the moon in a detached tmux session for background operation.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if [[ -f "${SCRIPT_DIR}/.env" ]]; then
  # shellcheck disable=SC1091
  source "${SCRIPT_DIR}/.env"
fi

SESSION="${URBIT_TMUX_SESSION:-oura-moon}"
PIER="${URBIT_PIER:-oura-moon}"
RUN="${PIER}/.run"

if [[ ! -x "$RUN" ]]; then
  echo "Pier not booted. Run ${SCRIPT_DIR}/boot-moon.sh first." >&2
  exit 1
fi

if tmux has-session -t "$SESSION" 2>/dev/null; then
  echo "tmux session '${SESSION}' already running. Attach with: tmux attach -t ${SESSION}"
  exit 0
fi

START_CMD="${SCRIPT_DIR}/start-moon.sh"
tmux new-session -d -s "$SESSION" "$START_CMD"
echo "Started moon in tmux session '${SESSION}'."
echo "Attach: tmux attach -t ${SESSION}"
echo "Landscape: http://localhost:${URBIT_HTTP_PORT:-8080} (run +code in dojo for login code)"