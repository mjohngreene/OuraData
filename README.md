# Oura Sync

A personal CLI tool to sync [Oura API v2](https://api.ouraring.com/v2/docs) data to a local SQLite database, with optional CSV export and optional mirroring to **Obelisk** on a local Urbit moon.

Fetched data types:

- **Sleep** — `/v2/usercollection/sleep`
- **Readiness** — `/v2/usercollection/daily_readiness`
- **Activity** — `/v2/usercollection/daily_activity`

## Requirements

- Python 3.11+
- Oura developer application ([developer.ouraring.com](https://developer.ouraring.com)) for OAuth2, **or** an existing Personal Access Token

## Setup

```bash
cd OuraData
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

Copy the example environment file and fill in your credentials:

```bash
cp .env.example .env
```

Default storage locations:

| Item | Path |
|------|------|
| Tokens | `~/.config/oura_sync/tokens.json` |
| Database | `~/.config/oura_sync/data/oura.db` |
| CSV exports | `~/.config/oura_sync/data/exports/` |

Override with `OURA_CONFIG_DIR` and `OURA_DATA_DIR`.

## Authentication

### Personal Access Token (simplest)

```bash
oura-sync auth pat
# or set OURA_PAT in .env
```

### OAuth2 (recommended for new integrations)

1. Register an app and set `OURA_CLIENT_ID`, `OURA_CLIENT_SECRET`, and `OURA_REDIRECT_URI` (e.g. `http://localhost:8080/callback`).
2. Run one of:

```bash
# Print authorization URL, then exchange code manually
oura-sync auth oauth

# Automatic local callback server + browser
oura-sync auth oauth --listen

# Exchange a code you already received (include state from redirect URL)
oura-sync auth oauth --code "YOUR_CODE" --state "YOUR_STATE" --redirect-uri "http://localhost:8080/callback"
```

OAuth tokens (including refresh tokens) are stored in `tokens.json` with restrictive Unix permissions (`0600`, written atomically). Refresh tokens are single-use; the tool rotates them automatically on API `401` responses when `OURA_CLIENT_ID` and `OURA_CLIENT_SECRET` are set.

`.env` is loaded from the current directory, the project root, and your config dir (`~/.config/oura_sync/` by default, or `$OURA_CONFIG_DIR`).

## Usage

```bash
# Sync all data types (incremental by default)
oura-sync sync

# Sync a date range
oura-sync sync --start 2024-01-01 --end 2024-12-31

# Sync one data type
oura-sync sync --type sleep

# Show local sync status and record counts
oura-sync status

# Optionally probe the live API
oura-sync status --check-api

# Export to CSV (one file per type)
oura-sync export

# Export a single combined file
oura-sync export --combined --output ./exports
```

### Storage backends

| `OURA_STORAGE` | Behavior |
|----------------|----------|
| `sqlite` (default) | Local SQLite only |
| `obelisk` | Obelisk on the moon only (via `urbit/dojo.sh`) |
| `both` | SQLite first, then mirror each sync to Obelisk |

Set in project `.env` (see `.env.example`). Obelisk requires a **running moon in tmux** — see [Urbit moon](#urbit-moon-optional) below.

Copy existing SQLite into Obelisk without re-fetching from Oura:

```bash
oura-sync push-obelisk
```

`oura-sync status` shows SQLite counts; with `obelisk` or `both` it also prints Obelisk record counts when the moon is reachable.

## Urbit moon (optional)

The `urbit/` directory holds scripts for a **moon pier** (Obelisk host). The ship must run inside **tmux** so `dojo.sh` can send dojo commands for sync and `push-obelisk`.

**First-time boot** (once per pier):

```bash
cp urbit/.env.example urbit/.env   # moon name, key, pier name
cd urbit
# macOS arm64 binary (if missing):
# curl -L https://urbit.org/install/macos-aarch64/latest | tar xzk -s '/.*/urbit/'
./boot-moon.sh                     # only if pier/ does not exist yet
```

**Manual start:**

```bash
cd urbit
./run-moon.sh                      # detached tmux session (default: oura-moon)
tmux attach -t oura-moon           # optional: interactive dojo
./dojo.sh "+hi"
```

**Obelisk setup** (after moon is running): `./setup-obelisk.sh`

**Auto-start (headless Mac):** launchd LaunchDaemon keeps a watchdog that recreates the tmux session if it dies. Linux uses a systemd user unit in `urbit/systemd/`.

```bash
cd urbit
./install-service.sh               # macOS default: --daemon (sudo)
```

Full details, logs, and stop/disable commands: **[urbit/SERVICE.md](urbit/SERVICE.md)**.

## GitHub on this Mac (once)

Machine-wide setup (works for OuraData and any other repo):

```bash
export GIT_AUTHOR_NAME="Your Name"
export GIT_AUTHOR_EMAIL="you@example.com"   # or GitHub noreply: ID+username@users.noreply.github.com
bash scripts/setup-github-machine.sh
```

That sets **global** `git user.name` / `user.email`, ensures an SSH key, and runs `gh auth login` + `gh auth setup-git`. Add the printed SSH key at https://github.com/settings/keys if you have not already.

**Push this project** (after setup):

```bash
cd /Users/nc1/Projects/OuraData
bash scripts/push-to-github.sh
```

With no arguments, `gh` creates a private `OuraData` repo under your account and pushes. Or pass any remote: `bash scripts/push-to-github.sh git@github.com:YOU/OuraData.git`.

Secrets (`.env`, `urbit/.env`, keys, pier, `urbit/urbit` binary) are in `.gitignore` and are not committed.

## Incremental sync

Each data type tracks `last_sync_date` in SQLite. When you run `oura-sync sync` without `--start`, the tool fetches from the last synced date through today (UTC calendar date). On the first run, it defaults to the last 30 days.

`last_sync_date` only advances forward for normal backfills. The one exception: when some records are skipped (missing `id`) on days before the latest stored day, the pointer can regress to the earliest skipped `day` so those records are retried on the next sync. The CLI prints a `gap_warning` when this happens.

Records are upserted by Oura document `id`, so re-syncing the same range is safe. Records missing `id` are skipped with a warning.

Use `--start` to re-fetch an earlier range explicitly; partial-skip hold logic also applies when re-syncing a wider window after prior incremental progress.

Multi-type sync reports partial success if one type fails after others complete (including any `gap_warning` from completed types).

Future dates (`--start` / `--end` beyond UTC today) are rejected to avoid advancing the incremental pointer ahead of available data.

## Tests

```bash
python -m unittest discover -s tests -v
```

## Error handling

- **Rate limits (429)** — retries with exponential backoff and `Retry-After` when present
- **Network errors** — retries up to 5 times
- **Expired OAuth tokens** — automatic refresh when client credentials are configured
- **Invalid tokens** — clear CLI error messages

## Project layout

```
oura_sync/
  api.py        # Oura API client (pagination, retries)
  auth.py       # OAuth2 helpers
  cli.py        # Click CLI
  config.py     # Paths and token storage
  database.py   # SQLite schema and upserts
  export.py     # CSV export
  obelisk.py    # Obelisk / urQL backend (dojo.sh)
  storage.py    # sqlite | obelisk | both
  sync.py       # Incremental sync logic
urbit/
  boot-moon.sh, run-moon.sh, start-moon.sh, stop-moon.sh
  dojo.sh       # send dojo commands via tmux
  watch-moon.sh, install-service.sh
  SERVICE.md    # launchd (macOS) / systemd (Linux) auto-start
  obelisk/      # urQL schema for Oura tables
```

## License

Personal use tool — no warranty.