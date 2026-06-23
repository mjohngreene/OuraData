#!/usr/bin/env bash
# Stop the moon tmux session (used by systemd / launchd).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if [[ -f "${SCRIPT_DIR}/.env" ]]; then
  # shellcheck disable=SC1091
  source "${SCRIPT_DIR}/.env"
fi

SESSION="${URBIT_TMUX_SESSION:-oura-moon}"

if ! tmux has-session -t "$SESSION" 2>/dev/null; then
  echo "No tmux session '${SESSION}' — nothing to stop."
  exit 0
fi

# Graceful Urbit shutdown when dojo is responsive; fall back to killing the session.
tmux send-keys -t "$SESSION" '|exit' Enter 2>/dev/null || true
sleep 3
if tmux has-session -t "$SESSION" 2>/dev/null; then
  tmux kill-session -t "$SESSION"
fi
echo "Stopped tmux session '${SESSION}'."