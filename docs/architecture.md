# Architecture overview

The archiver uses a clean, layered architecture. Each module has a single
responsibility, and data flows one direction: the crawler drives a browser,
hands rendered HTML to the parser, the parser emits typed transport objects, and
the sync engine persists them.

```
        ┌───────────┐     ┌──────────┐
 CLI ─▶ │    app    │ ──▶ │ crawler  │ ── orchestrates ──┐
        └───────────┘     └────┬─────┘                   │
              │                │ drives                   │
              │                ▼                          ▼
              │           ┌──────────┐   HTML     ┌──────────────┐
              │           │   auth   │ ─────────▶ │    parser    │
              │           │(Playwright)│          │(BeautifulSoup)│
              │           └────┬─────┘            └──────┬───────┘
              │  request ctx   │                         │ ParsedLesson
              │                ▼                         ▼
              │           ┌──────────┐             ┌──────────┐
              │           │downloader│             │   sync   │
              │           └────┬─────┘             └────┬─────┘
              │                │ files                  │ upsert
              ▼                ▼                        ▼
        ┌──────────────────────────────────────────────────┐
        │            database (SQLAlchemy / SQLite)         │
        └──────────────────────────────────────────────────┘
              ▲                                      ▲
              │                                      │
        ┌──────────┐                          ┌──────────┐
        │  search  │                          │  export  │
        └──────────┘                          └──────────┘
```

## Layers

### Configuration (`config.py`)
Pydantic-settings model layered over `config.yaml`, `SKOOL_ARCHIVER_*` env vars
and `.env` credentials. One cached `Settings` instance is shared process-wide.

### Logging (`logger.py`)
A single Rich `Console` and a `RichHandler` (+ optional file handler) shared by
every module, so log lines, progress and tables render coherently.

### Models (`models.py`)
Two families:
- **ORM models** (`Community`, `Classroom`, `Module`, `Lesson`, `Attachment`,
  `Media`, `Comment`, `SyncHistory`) describe the persisted archive, wired
  together with foreign keys and cascades.
- **Pydantic transport schemas** (`ParsedLesson`, `CommunityRef`, …) describe
  the shapes passed between parser → sync before persistence.

### Database (`database.py`)
Owns the engine and hands out context-managed sessions. Enables SQLite foreign
keys and WAL mode on connect.

### Auth (`auth.py`)
`BrowserSession` is an async context manager that launches Chromium, reuses a
saved storage state when present, verifies authentication via `__NEXT_DATA__`,
and performs the normal login flow when needed. It never bypasses protections —
it does exactly what a person logging in would do.

### Parser (`parser.py`)
Prefers the Next.js `__NEXT_DATA__` JSON blob for structured metadata and falls
back to DOM parsing for rendered bodies, media embeds and attachment links.
Every accessor is defensive so schema drift degrades gracefully rather than
crashing.

### Downloader (`downloader.py`)
Downloads authorized attachment links through the **authenticated** Playwright
request context. Content-addressed (SHA-256) dedup, `.part`-file resume, and a
safe `community/classroom/lesson/` path layout.

### Sync (`sync.py`)
Idempotent upserts keyed on `external_id`. Each lesson gets a stable content
hash; re-crawls classify lessons as **new / updated / unchanged** and skip
writes for unchanged content. Attachment rows are reconciled by URL so previously
downloaded files keep their local path and hash.

### Crawler (`crawler.py`)
The orchestrator. Walks communities → classrooms → modules → lessons, fetching
each page with retry + exponential backoff, bounding lesson concurrency with a
semaphore, and serializing DB writes with an async lock. One failed page is
logged and skipped; the run always finishes and reports a summary.

### Search / Export (`search.py`, `export.py`)
Read-only layers over the database: keyword + fuzzy search, and Markdown / JSON /
HTML exporters sharing one traversal.

### App / CLI (`app.py`, `cli.py`)
`Application` is a service-layer facade exposing `login`, `sync`, `stats`,
`verify`, etc. `cli.py` is a thin Typer wrapper — keeping orchestration in `app`
means a web UI or scheduler could reuse the exact same operations.

## Design principles

- **Single responsibility** per module; dependencies point inward toward models.
- **Typed boundaries** — Pydantic transport objects between layers.
- **Idempotency** — every write is an upsert; re-runs are safe.
- **Resilience** — retries, per-item error isolation, final report.
- **Authorized-only** — the browser session is the sole source of access; no
  protection bypass, no stream ripping.

## Future extension points

The seams are already in place to add:

- **AI summarization** — read `Lesson.body_text` and write summaries to a new
  `LessonSummary` table; trigger from a new `app.summarize()` + `archive
  summarize` command.
- **Embeddings / semantic search** — add an `embeddings` table keyed by lesson;
  extend `search.py` with a vector backend behind the same `SearchHit` shape.
- **OCR** — post-process image attachments in `downloader`/a new worker and
  store extracted text alongside the lesson.
- **Speech-to-text** — for media you are authorized to download, add a
  transcription worker keyed off the `Media` table; store transcripts as lesson
  text so search covers them.
- **Scheduling** — call `Application.sync()` from cron or a scheduler; nothing in
  the service layer assumes an interactive CLI.
- **Notifications** — `SyncStats` already carries per-run counts; a hook after
  `finish_run` can push a summary to email/Slack.

Each of these adds a table + a worker + a CLI command without touching the
crawl/parse/persist core.
