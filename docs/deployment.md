# Cloud deployment (Fly.io)

The archiver ships a small web service (`skool_archiver/web.py`) so it can run as
a persistent, cloud-hosted app on [Fly.io](https://fly.io). The web app provides
a dashboard, search, a health check and a token-protected background-sync
trigger, with an optional interval scheduler for hands-off archiving. All state
(SQLite DB, downloads, login session) lives on a Fly **volume** mounted at
`/data`, so it survives restarts and deploys.

## What gets deployed

| Piece | Purpose |
| --- | --- |
| `Dockerfile` | Python 3.12 + Chromium (via `playwright install --with-deps`). |
| `fly.toml` | App config: volume mount, HTTP service, health check, VM size. |
| `web` extra | `fastapi`, `uvicorn`, `apscheduler` (installed by `pip install ".[web]"`). |

## The authentication reality (read this first)

Logging into Skool **headlessly from a datacenter IP** (which is what a Fly
machine is) is the fragile part: Skool may present a 2FA / email challenge or
block the login outright, because it looks nothing like your normal browser.

**Recommended: seed a session from your own machine.** Log in locally once, then
hand the cloud app the resulting session so it never has to log in from the
cloud:

```bash
# On your machine, after `archive login` has produced the session file:
base64 -w0 data/state/storage_state.json          # Linux
base64 data/state/storage_state.json | tr -d '\n' # macOS
```

Set the output as the `SKOOL_STORAGE_STATE_B64` secret (below). On startup the
app writes it to `/data/state/storage_state.json` and reuses that session.
Re-seed whenever the session expires.

**Alternative: credentials in the cloud.** Set `SKOOL_EMAIL` / `SKOOL_PASSWORD`
secrets and let the app log in from Fly. Simpler, but subject to the challenges
above — use only if your account has no 2FA and Skool doesn't block the IP.

## One-time deploy

```bash
# 0. Authenticate flyctl (or export FLY_API_TOKEN).
fly auth login

# 1. Create the app (pick a unique name) and a volume for state.
fly apps create skool-archiver-<you>
fly volumes create skool_data --app skool-archiver-<you> --region dfw --size 3

# 2. Set secrets (choose the auth path from above).
fly secrets set --app skool-archiver-<you> \
  SKOOL_STORAGE_STATE_B64="$(base64 -w0 data/state/storage_state.json)" \
  SYNC_TRIGGER_TOKEN="$(openssl rand -hex 16)"
# ...or credential-based:
# fly secrets set --app skool-archiver-<you> SKOOL_EMAIL=... SKOOL_PASSWORD=...

# 3. Deploy.
fly deploy --app skool-archiver-<you>

# 4. Open it.
fly open --app skool-archiver-<you>
```

Update the `app = "..."` line in `fly.toml` to your chosen name so future
`fly deploy` runs don't need `--app`.

## Triggering a sync

- **Dashboard button** — paste your `SYNC_TRIGGER_TOKEN` and click *Trigger sync*.
- **API**:

  ```bash
  curl -X POST https://skool-archiver-<you>.fly.dev/sync \
    -H "X-Sync-Token: $SYNC_TRIGGER_TOKEN"
  ```

- **Automatic** — set `SYNC_INTERVAL_HOURS` (e.g. `24`) and, so the machine
  doesn't sleep between runs, set `min_machines_running = 1` in `fly.toml`:

  ```bash
  fly secrets set --app skool-archiver-<you> SYNC_INTERVAL_HOURS=24
  ```

## Endpoints

| Route | Description |
| --- | --- |
| `GET /` | Dashboard: stats, session status, search + sync forms. |
| `GET /search?q=…` | Keyword search results. |
| `GET /status` | JSON: sync running?, last result, session present. |
| `GET /healthz` | Liveness probe (used by the Fly health check). |
| `POST /sync` | Trigger a background sync (needs `SYNC_TRIGGER_TOKEN`). |

## Cost & scaling notes

- `auto_stop_machines = "suspend"` + `min_machines_running = 0` means the machine
  sleeps when idle and wakes on the next request — cheapest for on-demand use.
- For scheduled auto-sync, `min_machines_running = 1` keeps one machine up.
- Chromium is memory-hungry; the VM is set to 2 GB. Lower at your own risk.
- The `skool_data` volume holds your archive — size it for your downloads.

## Operating the archive

Run any CLI command against the deployed machine over SSH:

```bash
fly ssh console --app skool-archiver-<you> -C "archive stats"
fly ssh console --app skool-archiver-<you> -C "archive export markdown --out /data/export"
```
