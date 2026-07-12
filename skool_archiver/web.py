"""Minimal web service that turns the archiver into a cloud-hosted app.

Exposes:

* ``GET  /``          — dashboard: archive stats, last sync, communities, search.
* ``GET  /search``    — HTML search results (keyword / fuzzy).
* ``GET  /healthz``   — liveness probe for Fly.io health checks.
* ``POST /sync``      — trigger a background sync (token-protected).
* ``GET  /status``    — JSON: whether a sync is currently running + last result.

Design notes
------------
* A sync is CPU/IO heavy and drives a browser, so it runs in a worker thread
  (``asyncio.to_thread``) guarded by a single-flight lock — the web loop stays
  responsive and only one sync runs at a time.
* On startup the app seeds a login session from ``SKOOL_STORAGE_STATE_B64`` (if
  provided) so it can reuse a session you created locally, and optionally starts
  an interval scheduler (``SYNC_INTERVAL_HOURS``) for hands-off archiving.
* ``POST /sync`` requires ``SYNC_TRIGGER_TOKEN`` to be set and supplied; without
  a configured token the endpoint is disabled so a public URL can't be abused.
"""

from __future__ import annotations

import asyncio
import html
import os

from fastapi import FastAPI, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse

from .app import Application
from .auth import seed_storage_state_from_env, storage_state_summary
from .logger import get_logger
from .search import keyword_search

logger = get_logger(__name__)


class SyncState:
    """Tracks single-flight sync execution and the last result."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self.running = False
        self.last_result: dict | None = None
        self.last_error: str | None = None

    @property
    def is_running(self) -> bool:
        return self.running


def create_app(application: Application | None = None) -> FastAPI:
    app_service = application or Application()
    state = SyncState()
    api = FastAPI(title="Skool Archiver", docs_url=None, redoc_url=None)

    @api.on_event("startup")
    async def _startup() -> None:
        seeded = seed_storage_state_from_env(app_service.settings)
        if seeded:
            logger.info("Startup: reused seeded login session.")
        interval = _interval_hours()
        if interval > 0:
            _start_scheduler(interval)

    def _interval_hours() -> float:
        try:
            return float(os.environ.get("SYNC_INTERVAL_HOURS", "0") or 0)
        except ValueError:
            return 0.0

    def _start_scheduler(interval_hours: float) -> None:
        from apscheduler.schedulers.asyncio import AsyncIOScheduler

        scheduler = AsyncIOScheduler()
        scheduler.add_job(
            lambda: asyncio.create_task(_run_sync(None)),
            "interval",
            hours=interval_hours,
            id="scheduled-sync",
        )
        scheduler.start()
        logger.info("Scheduled automatic sync every %.1f hours.", interval_hours)

    async def _run_sync(only_community: str | None) -> None:
        if state._lock.locked():
            logger.info("Sync already running; skipping trigger.")
            return
        async with state._lock:
            state.running = True
            state.last_error = None
            try:
                stats = await asyncio.to_thread(app_service.sync, only_community)
                state.last_result = {
                    "communities": stats.communities_seen,
                    "new": stats.lessons_new,
                    "updated": stats.lessons_updated,
                    "unchanged": stats.lessons_unchanged,
                    "attachments": stats.attachments_downloaded,
                    "errors": stats.errors,
                }
                logger.info("Background sync finished: %s", state.last_result)
            except Exception as exc:  # noqa: BLE001
                state.last_error = str(exc)
                logger.exception("Background sync failed")
            finally:
                state.running = False

    # -- routes ------------------------------------------------------------ #

    @api.get("/healthz")
    async def healthz() -> JSONResponse:
        return JSONResponse({"status": "ok"})

    @api.get("/status")
    async def status() -> JSONResponse:
        session = storage_state_summary(app_service.settings.storage_state_path)
        return JSONResponse(
            {
                "sync_running": state.is_running,
                "last_result": state.last_result,
                "last_error": state.last_error,
                "session_present": session.get("exists", False),
                "sync_interval_hours": _interval_hours(),
            }
        )

    @api.get("/", response_class=HTMLResponse)
    async def dashboard() -> str:
        stats = app_service.stats()
        session = storage_state_summary(app_service.settings.storage_state_path)
        return _dashboard_html(stats, session, state)

    @api.get("/search", response_class=HTMLResponse)
    async def search(
        q: str = Query("", description="Search terms"),
        community: str | None = Query(None),
    ) -> str:
        hits = []
        if q:
            with app_service.database.session() as session:
                hits = keyword_search(session, q, community=community, limit=50)
        return _search_html(q, hits)

    @api.post("/sync")
    async def trigger_sync(
        request: Request,
        token: str | None = Form(None),
        community: str | None = Form(None),
    ) -> JSONResponse:
        configured = os.environ.get("SYNC_TRIGGER_TOKEN")
        if not configured:
            raise HTTPException(
                status_code=503,
                detail="Sync trigger disabled. Set SYNC_TRIGGER_TOKEN to enable.",
            )
        supplied = token or request.headers.get("X-Sync-Token")
        if supplied != configured:
            raise HTTPException(status_code=401, detail="Invalid sync token.")
        if state.is_running:
            return JSONResponse({"started": False, "reason": "already running"})
        asyncio.create_task(_run_sync(community or None))
        return JSONResponse({"started": True})

    return api


# --------------------------------------------------------------------------- #
# HTML rendering (inline, no template files)                                   #
# --------------------------------------------------------------------------- #

_STYLE = """
<style>
 body{font-family:system-ui,sans-serif;max-width:960px;margin:2rem auto;padding:0 1rem;
      line-height:1.5;color:#1a1a1a}
 h1{border-bottom:2px solid #4a90d9;padding-bottom:.3rem}
 .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:1rem;margin:1rem 0}
 .card{background:#f5f7fa;border-radius:8px;padding:1rem;text-align:center}
 .card .n{font-size:1.8rem;font-weight:700;color:#4a90d9}
 .card .l{font-size:.8rem;color:#666;text-transform:uppercase;letter-spacing:.05em}
 form{margin:1rem 0}input,button{font-size:1rem;padding:.5rem;border-radius:6px;border:1px solid #ccc}
 button{background:#4a90d9;color:#fff;border:none;cursor:pointer}
 .muted{color:#777;font-size:.9rem}.pill{display:inline-block;background:#e8f0fe;color:#1967d2;
  border-radius:12px;padding:.15rem .6rem;font-size:.8rem}
 table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:.4rem;border-bottom:1px solid #eee}
 a{color:#1967d2}
</style>
"""


def _dashboard_html(stats: dict, session: dict, state: SyncState) -> str:
    running = "🟢 running" if state.is_running else "⚪ idle"
    last = state.last_result
    last_line = (
        f"+{last['new']} new, ~{last['updated']} updated, {last['errors']} errors"
        if last
        else "no sync run yet this session"
    )
    session_line = (
        f"session present ({session.get('cookies', 0)} cookies)"
        if session.get("exists")
        else "⚠ no login session — set SKOOL_STORAGE_STATE_B64 or credentials"
    )
    cards = "".join(
        f"<div class='card'><div class='n'>{stats[k]}</div><div class='l'>{label}</div></div>"
        for k, label in [
            ("communities", "communities"),
            ("classrooms", "classrooms"),
            ("modules", "modules"),
            ("lessons", "lessons"),
            ("media", "media"),
        ]
    )
    return f"""<!doctype html><html><head><meta charset='utf-8'>
<meta name='viewport' content='width=device-width,initial-scale=1'>
<title>Skool Archiver</title>{_STYLE}</head><body>
<h1>Skool Archiver</h1>
<p class='muted'>Sync status: <b>{running}</b> · {html.escape(last_line)}<br>{html.escape(session_line)}</p>
<div class='grid'>{cards}</div>
<p><span class='pill'>{stats['attachments_downloaded']}/{stats['attachments']} attachments downloaded</span>
&nbsp;<span class='pill'>last sync: {html.escape(str(stats['last_sync']) or 'never')}</span></p>
<form action='/search' method='get'>
  <input name='q' placeholder='Search lessons…' size='40' autofocus>
  <button type='submit'>Search</button>
</form>
<form action='/sync' method='post'>
  <input name='token' placeholder='sync token' type='password'>
  <button type='submit'>Trigger sync</button>
  <span class='muted'>(requires SYNC_TRIGGER_TOKEN)</span>
</form>
</body></html>"""


def _search_html(query: str, hits: list) -> str:
    rows = "".join(
        f"<tr><td>{h.score:.0f}</td><td><a href='{html.escape(h.url)}'>"
        f"{html.escape(h.title)}</a><div class='muted'>{html.escape(h.snippet)}</div></td>"
        f"<td>{html.escape(h.community)}</td><td>{html.escape(h.module)}</td></tr>"
        for h in hits
    )
    body = (
        f"<table><tr><th>Score</th><th>Lesson</th><th>Community</th><th>Module</th></tr>{rows}</table>"
        if hits
        else "<p class='muted'>No matching lessons.</p>"
    )
    return f"""<!doctype html><html><head><meta charset='utf-8'>
<meta name='viewport' content='width=device-width,initial-scale=1'>
<title>Search · Skool Archiver</title>{_STYLE}</head><body>
<h1>Search</h1>
<form action='/search' method='get'>
  <input name='q' value='{html.escape(query)}' size='40'><button type='submit'>Search</button>
</form>
<p class='muted'>{len(hits)} result(s) for “{html.escape(query)}”. <a href='/'>← dashboard</a></p>
{body}
</body></html>"""


# Module-level ASGI app for `uvicorn skool_archiver.web:app`.
app = create_app()


def run() -> None:
    """Entrypoint: ``archive-web`` / ``python -m skool_archiver.web``."""
    import uvicorn

    port = int(os.environ.get("PORT", "8080"))
    uvicorn.run(
        "skool_archiver.web:app",
        host="0.0.0.0",
        port=port,
        log_level=os.environ.get("SKOOL_ARCHIVER_LOG_LEVEL", "info").lower(),
    )


if __name__ == "__main__":
    run()
