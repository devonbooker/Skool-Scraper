# Skool Archiver

A production-quality, personal **offline archiver** for the Skool content **your
own account is authorized to view**. It logs in through the normal Skool login
flow, walks the communities → classrooms → modules → lessons you already have
access to, and stores the text, metadata, media references and downloadable
attachments in a local SQLite database for personal offline reference.

> **Scope & ethics.** This tool only accesses content your account can already
> see through the normal interface. It performs **no** protection bypass and
> **no** scraping of protected/streaming media — for videos it records metadata
> (provider, embed URL, title, thumbnail) rather than attempting to rip
> streams. Downloads are limited to files the UI exposes as ordinary download
> links. Use it only for your own account and content, and respect Skool's
> Terms of Service.

---

## Features

- **Normal-login authentication** via Playwright, with the session persisted
  between runs (no repeated logins, no hardcoded credentials).
- **Full hierarchy discovery** — every community, classroom, module and lesson
  your account can reach.
- **Rich lesson extraction** — title, author, publish date, rendered HTML,
  plain text, tags, images, external links, embedded-media metadata,
  downloadable attachments and (optionally) visible comments.
- **Authorized downloads** into a tidy `community/classroom/lesson/` tree with
  SHA-256 dedup and resume.
- **Incremental sync** — content is content-hashed, so re-runs only touch new or
  changed lessons.
- **Search** — keyword and typo-tolerant fuzzy search, filterable by community
  and module.
- **Export** to Markdown, JSON or a single browsable HTML file.
- **Verify** — confirm downloaded files still exist and match recorded hashes.
- **Robust logging & error handling** — Rich console output, retries with
  exponential backoff, and a "never abort the whole run for one bad page"
  policy with a final summary report.

## Quick start

```bash
# 1. Install (Python 3.12+)
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
playwright install chromium

# 2. Configure credentials (your own account)
cp .env.example .env
$EDITOR .env          # set SKOOL_EMAIL and SKOOL_PASSWORD

# 3. Log in (persists the session)
archive login

# 4. Archive everything you can access
archive sync

# 5. Explore
archive stats
archive search "funnels"
archive export markdown --out data/export
```

## CLI

| Command | Description |
| --- | --- |
| `archive login [--force]` | Log in and persist the browser session. |
| `archive sync [--community SLUG]` | Crawl new/updated content (incremental). |
| `archive search QUERY [--fuzzy] [--community X] [--module Y]` | Search lessons. |
| `archive stats` | Show archive counts and the last-run summary. |
| `archive export {markdown,json,html} [--out DIR]` | Export the archive. |
| `archive verify` | Check downloaded files exist and match hashes. |

Every command accepts `--config PATH` to point at an alternate `config.yaml`.

See [`docs/`](docs/) for the full guides:

- [Installation](docs/installation.md)
- [Configuration](docs/configuration.md)
- [CLI examples](docs/cli.md)
- [Architecture overview](docs/architecture.md)

## Project layout

```
skool_archiver/
  config.py      # layered YAML + env configuration (Pydantic)
  logger.py      # Rich logging setup + shared console
  models.py      # SQLAlchemy ORM models + Pydantic transport schemas
  database.py    # engine / session management
  auth.py        # Playwright login + session persistence
  parser.py      # __NEXT_DATA__ / DOM extraction (BeautifulSoup)
  downloader.py  # authorized file downloads (hash dedup, resume)
  sync.py        # incremental upsert + change detection
  crawler.py     # orchestration: discovery -> extraction -> persistence
  search.py      # keyword + fuzzy search
  export.py      # markdown / json / html exporters
  app.py         # service-layer facade
  cli.py         # Typer command-line interface
tests/           # pytest unit + component tests
config.yaml      # default configuration
```

## Development

```bash
pip install -e ".[dev]"
pytest            # run the test suite
ruff check .      # lint
mypy skool_archiver
```

## Extending

The architecture deliberately separates parsing, persistence and orchestration
so new capabilities slot in cleanly. See the "Future extension points" section
of [docs/architecture.md](docs/architecture.md) for how to add AI summarization,
embeddings/semantic search, OCR, speech-to-text, scheduling and notifications.

## License

MIT. This is a personal-use tool; you are responsible for using it only with
accounts and content you are authorized to access.
