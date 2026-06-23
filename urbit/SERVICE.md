# Auto-start (tmux watchdog)

The moon must run inside **tmux** so `dojo.sh` and Obelisk sync work (`URBIT_TMUX_SESSION`, default `oura-moon`).

## Headless macOS (recommended here)

No GUI login — use a **LaunchDaemon** (starts at boot, runs as your user):

```bash
cd /Users/nc1/Projects/OuraData/urbit
./install-service.sh          # default: --daemon
# or explicitly:
./install-service.sh --daemon
```

- Plist: `/Library/LaunchDaemons/com.ouradata.oura-moon.plist`
- Watchdog: `watch-moon.sh` (re-creates tmux if the session dies)
- Logs: `urbit/logs/oura-moon-watch.log`

```bash
sudo launchctl print system/com.ouradata.oura-moon
sudo launchctl bootout system/com.ouradata.oura-moon   # disable auto-start
./stop-moon.sh                                          # stop moon only
```

**Not systemd** — Apple uses launchd. `urbit/systemd/` is for Linux hosts only.

## macOS with GUI login

If you use a desktop session and want start-at-login instead of boot:

```bash
./install-service.sh --agent
```

Agent: `~/Library/LaunchAgents/com.ouradata.oura-moon.plist`

## Linux (systemd)

```bash
cd /path/to/OuraData/urbit
./install-service.sh
systemctl --user status oura-moon.service
journalctl --user -u oura-moon.service -f
```

## Scripts

| Script | Role |
|--------|------|
| `run-moon.sh` | One-shot: detached tmux + `start-moon.sh` |
| `watch-moon.sh` | Loop: ensure tmux session exists |
| `stop-moon.sh` | `\|exit` then kill tmux session |
| `install-service.sh` | `--daemon` (headless) or `--agent` (GUI Mac) |