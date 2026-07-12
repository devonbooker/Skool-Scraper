# Configuration guide

Configuration is layered, from lowest to highest precedence:

1. Built-in defaults (in `skool_archiver/config.py`).
2. `config.yaml`.
3. Environment variables prefixed `SKOOL_ARCHIVER_`.
4. Credentials from `.env` / the environment (`SKOOL_EMAIL`, `SKOOL_PASSWORD`).

Credentials are intentionally kept out of `config.yaml` so secrets are never
committed.

## `config.yaml` reference

| Key | Default | Description |
| --- | --- | --- |
| `base_url` | `https://www.skool.com` | Platform base URL. |
| `database_path` | `data/archive.db` | SQLite database location. |
| `download_dir` | `data/downloads` | Root of the downloaded-file tree. |
| `storage_state_path` | `data/state/storage_state.json` | Saved login session. |
| `headless` | `true` | Run the browser headless. Set `false` for 2FA/debug. |
| `slow_mo_ms` | `0` | Slow-motion delay per action (debugging). |
| `browser_executable_path` | *(unset)* | Path to a Chromium/Chrome binary. |
| `parallel_workers` | `3` | Concurrent lesson fetches per classroom. |
| `page_timeout_ms` | `30000` | Per-action / selector timeout. |
| `navigation_timeout_ms` | `45000` | Navigation timeout. |
| `retry_count` | `3` | Retries for a transient page failure. |
| `retry_backoff_seconds` | `2.0` | Base backoff; grows exponentially. |
| `request_delay_seconds` | `1.0` | Politeness delay between page loads. |
| `download_attachments` | `true` | Download authorized attachment links. |
| `capture_comments` | `true` | Capture visible lesson comments. |
| `log_level` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`. |
| `log_file` | `data/archiver.log` | File log destination (set null to disable). |

## Environment overrides

Any setting can be overridden without editing `config.yaml`:

```bash
export SKOOL_ARCHIVER_HEADLESS=false
export SKOOL_ARCHIVER_PARALLEL_WORKERS=5
export SKOOL_ARCHIVER_LOG_LEVEL=DEBUG
```

Environment variables always win over `config.yaml`.

## Credentials (`.env`)

```dotenv
SKOOL_EMAIL=you@example.com
SKOOL_PASSWORD=your-password
```

`.env` is git-ignored. Never commit real credentials.

## Politeness & rate limiting

`request_delay_seconds` and `parallel_workers` control how gently the archiver
touches the platform. The defaults are conservative; lower the workers or raise
the delay if you want to be even gentler. Being respectful of the service is
part of staying within authorized, good-faith use.

## Choosing an alternate config

All commands accept `--config`:

```bash
archive sync --config configs/work-account.yaml
```

Pair this with a per-config `database_path` / `download_dir` to keep multiple
accounts' archives fully separate.
