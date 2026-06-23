#!/usr/bin/env bash
# Install auto-start for the Urbit moon (tmux watchdog).
# macOS headless: LaunchDaemon (boot, no GUI login). macOS GUI: LaunchAgent.
# Linux: systemd user unit.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
URBIT_DIR="$SCRIPT_DIR"
LABEL="com.ouradata.oura-moon"
SERVICE_NAME="oura-moon.service"
MODE="daemon"

usage() {
  echo "Usage: $0 [--daemon | --agent]" >&2
  echo "  --daemon  Headless Mac / server: /Library/LaunchDaemons (default)" >&2
  echo "  --agent   Mac with GUI login: ~/Library/LaunchAgents" >&2
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --daemon) MODE="daemon"; shift ;;
    --agent) MODE="agent"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage; exit 1 ;;
  esac
done

chmod +x "${URBIT_DIR}/run-moon.sh" "${URBIT_DIR}/start-moon.sh" \
  "${URBIT_DIR}/stop-moon.sh" "${URBIT_DIR}/watch-moon.sh" 2>/dev/null || true

substitute() {
  local src="$1" dst="$2"
  sed -e "s|@OURADATA_URBIT_DIR@|${URBIT_DIR}|g" \
      -e "s|@OURADATA_USER@|$(id -un)|g" \
      -e "s|@OURADATA_HOME@|${HOME}|g" \
      "$src" >"$dst"
}

OS="$(uname -s)"
case "$OS" in
  Darwin)
    mkdir -p "${URBIT_DIR}/logs"
    UID_NUM="$(id -u)"

    if [[ "$MODE" == "daemon" ]]; then
      PLIST_SRC="${URBIT_DIR}/launchd/${LABEL}.daemon.plist"
      PLIST_DST="/Library/LaunchDaemons/${LABEL}.plist"
      DOMAIN="system"

      echo "Installing headless LaunchDaemon (requires sudo)..."
      TMP_PLIST="$(mktemp)"
      substitute "$PLIST_SRC" "$TMP_PLIST"
      sudo cp "$TMP_PLIST" "$PLIST_DST"
      rm -f "$TMP_PLIST"
      sudo chown root:wheel "$PLIST_DST"
      sudo chmod 644 "$PLIST_DST"

      # Remove GUI agent if present (avoid duplicate watchdogs)
      AGENT_DST="${HOME}/Library/LaunchAgents/${LABEL}.plist"
      launchctl bootout "gui/${UID_NUM}/${LABEL}" 2>/dev/null || true
      rm -f "$AGENT_DST" 2>/dev/null || true

      sudo launchctl bootout "${DOMAIN}/${LABEL}" 2>/dev/null || true
      if sudo launchctl bootstrap "${DOMAIN}" "$PLIST_DST" 2>/dev/null; then
        sudo launchctl enable "${DOMAIN}/${LABEL}" 2>/dev/null || true
        sudo launchctl kickstart -k "${DOMAIN}/${LABEL}" 2>/dev/null || true
        LOADED=1
      elif sudo launchctl load -w "$PLIST_DST" 2>/dev/null; then
        LOADED=1
      else
        LOADED=0
      fi

      echo "Installed: ${PLIST_DST}"
      echo "Logs: ${URBIT_DIR}/logs/oura-moon-watch.log"
      if [[ "${LOADED}" -eq 1 ]]; then
        echo "Status: sudo launchctl print ${DOMAIN}/${LABEL}"
        echo "Stop:   sudo launchctl bootout ${DOMAIN}/${LABEL}"
      else
        echo "Plist installed; bootstrap failed in this shell — on the Mac run:"
        echo "  sudo launchctl bootstrap system ${PLIST_DST}"
      fi
    else
      PLIST_SRC="${URBIT_DIR}/launchd/${LABEL}.plist"
      PLIST_DST="${HOME}/Library/LaunchAgents/${LABEL}.plist"
      DOMAIN="gui/${UID_NUM}"
      substitute "$PLIST_SRC" "$PLIST_DST"

      launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
      if launchctl bootstrap "$DOMAIN" "$PLIST_DST" 2>/dev/null; then
        launchctl enable "$DOMAIN/$LABEL" 2>/dev/null || true
        launchctl kickstart -k "$DOMAIN/$LABEL" 2>/dev/null || true
        LOADED=1
      elif launchctl load -w "$PLIST_DST" 2>/dev/null; then
        LOADED=1
      else
        LOADED=0
      fi

      echo "Installed LaunchAgent: ${PLIST_DST}"
      echo "Logs: ${URBIT_DIR}/logs/oura-moon-watch.log"
      if [[ "${LOADED}" -eq 1 ]]; then
        echo "Status: launchctl print ${DOMAIN}/${LABEL}"
      else
        echo "Load after GUI login: launchctl bootstrap ${DOMAIN} ${PLIST_DST}"
      fi
    fi
    echo ""
    echo "Headless Macs should use --daemon (default). systemd units: urbit/systemd/ (Linux)."
    ;;
  Linux)
    if ! command -v systemctl >/dev/null 2>&1; then
      echo "systemctl not found." >&2
      exit 1
    fi
    UNIT_DIR="${HOME}/.config/systemd/user"
    mkdir -p "$UNIT_DIR"
    substitute "${URBIT_DIR}/systemd/${SERVICE_NAME}" "${UNIT_DIR}/${SERVICE_NAME}"
    systemctl --user daemon-reload
    systemctl --user enable --now "${SERVICE_NAME}"
    echo "Installed systemd user unit: ${UNIT_DIR}/${SERVICE_NAME}"
    echo "Status: systemctl --user status ${SERVICE_NAME}"
    echo "Logs:   journalctl --user -u ${SERVICE_NAME} -f"
    ;;
  *)
    echo "Unsupported OS: ${OS}. Add units manually from urbit/systemd/ or urbit/launchd/." >&2
    exit 1
    ;;
esac