#!/usr/bin/env bash
# Send one or more dojo commands to a running moon via tmux.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ -f "${SCRIPT_DIR}/.env" ]]; then
  # shellcheck disable=SC1091
  source "${SCRIPT_DIR}/.env"
fi

SESSION="${URBIT_TMUX_SESSION:-oura-moon}"
WAIT_SECS="${URBIT_DOJO_WAIT_SECS:-3}"
# Paste via buffer when a single command exceeds this (Oura raw_json UPSERTs).
MAX_SEND_KEYS_LEN="${URBIT_DOJO_MAX_LEN:-3500}"

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 'dojo command' ['another command' ...]" >&2
  echo "       $0 @file:/path/to/command.txt" >&2
  exit 1
fi

if ! tmux has-session -t "$SESSION" 2>/dev/null; then
  echo "No tmux session '${SESSION}'. Start the moon with ${SCRIPT_DIR}/run-moon.sh" >&2
  exit 1
fi

send_dojo_cmd() {
  local cmd="$1"
  if ((${#cmd} > MAX_SEND_KEYS_LEN)); then
    local tmp
    tmp="$(mktemp "${TMPDIR:-/tmp}/oura-dojo.XXXXXX")"
    printf '%s' "$cmd" >"$tmp"
    tmux load-buffer -b oura_dojo_cmd "$tmp"
    rm -f "$tmp"
    tmux paste-buffer -b oura_dojo_cmd -t "$SESSION"
  else
    tmux send-keys -t "$SESSION" -l "$cmd"
  fi
  tmux send-keys -t "$SESSION" Enter
}

for arg in "$@"; do
  if [[ "$arg" == @file:* ]]; then
    cmd="$(cat "${arg#@file:}")"
  else
    cmd="$arg"
  fi
  send_dojo_cmd "$cmd"
  sleep "$WAIT_SECS"
done

tmux capture-pane -t "$SESSION" -p | tail -n 40