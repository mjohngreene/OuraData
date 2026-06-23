#!/usr/bin/env bash
# Install Obelisk and initialize the oura database schema on a running moon.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if [[ -f "${SCRIPT_DIR}/.env" ]]; then
  # shellcheck disable=SC1091
  source "${SCRIPT_DIR}/.env"
fi

SESSION="${URBIT_TMUX_SESSION:-oura-moon}"
DB="${OBELISK_DATABASE:-oura}"
SCHEMA_FILE="${SCRIPT_DIR}/obelisk/schema.urql"
WAIT_SECS="${URBIT_DOJO_WAIT_SECS:-5}"

if ! tmux has-session -t "$SESSION" 2>/dev/null; then
  echo "Moon is not running. Start it with ${SCRIPT_DIR}/run-moon.sh" >&2
  exit 1
fi

if [[ ! -f "$SCHEMA_FILE" ]]; then
  echo "Schema file missing: ${SCHEMA_FILE}" >&2
  exit 1
fi

send() {
  tmux send-keys -t "$SESSION" "$1" Enter
  sleep "$WAIT_SECS"
}

echo "Installing Obelisk desk from ~dister-nomryg-nilref..."
send "|install ~dister-nomryg-nilref %obelisk"
send "|install ~dister-nomryg-nilref %hawk"

echo "Waiting for desk install to complete..."
sleep 30

echo "Creating Obelisk database '${DB}' and tables..."
while IFS= read -r statement || [[ -n "$statement" ]]; do
  [[ -z "${statement// }" ]] && continue
  send ":obelisk &obelisk-action [%tape %${DB} ${statement}]"
done < "$SCHEMA_FILE"

echo "Verifying tables..."
send ":obelisk &obelisk-action [%tape-print %${DB} \"FROM ${DB}..sync-metadata SELECT *;\"]"

echo "Done. Open Landscape -> Obelisk (%hawk) to run queries, or use urbit/dojo.sh."