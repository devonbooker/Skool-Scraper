"""The crawler: orchestrates discovery, extraction, persistence and downloads.

Flow::

    communities -> classrooms -> modules -> lessons -> (content + attachments)

Everything is driven through the authenticated :class:`BrowserSession`, so the
crawler only ever sees what the logged-in account is authorized to see. Failures
on any single page are logged and skipped — one bad lesson never aborts a run.
"""

from __future__ import annotations

import asyncio

from playwright.async_api import Page

from .auth import BrowserSession
from .config import Settings
from .database import Database
from .downloader import Downloader
from .logger import console, get_logger
from .models import Attachment, Classroom, Community, Lesson
from .parser import (
    parse_classrooms,
    parse_communities,
    parse_course_tree,
    parse_lesson,
)
from .sync import LessonOutcome, SyncEngine, SyncStats

logger = get_logger(__name__)


class Crawler:
    """Coordinates a full or incremental archive run."""

    def __init__(self, settings: Settings, database: Database) -> None:
        self.settings = settings
        self.database = database
        self._db_lock = asyncio.Lock()

    async def run(self, only_community: str | None = None) -> SyncStats:
        """Execute a complete crawl. Returns aggregate statistics."""
        stats = SyncStats()
        self.settings.ensure_directories()

        async with BrowserSession(self.settings) as browser:
            if not await browser.is_authenticated():
                logger.info("No valid session found; attempting login.")
                await browser.login()

            downloader = Downloader(
                browser.context.request, self.settings.download_dir
            )

            with self.database.session() as session:
                engine = SyncEngine(session)
                run = engine.start_run()

                communities = await self._discover_communities(browser)
                if only_community:
                    communities = [
                        c for c in communities if c.slug == only_community
                    ]
                stats.communities_seen = len(communities)
                logger.info("Discovered %d communities.", len(communities))

                for community_ref in communities:
                    try:
                        db_community = engine.upsert_community(community_ref)
                        console.rule(f"[bold cyan]{community_ref.title}")
                        await self._crawl_community(
                            browser, engine, downloader, db_community, stats
                        )
                    except Exception as exc:  # noqa: BLE001 - never abort run
                        logger.exception("Community %s failed", community_ref.slug)
                        stats.record_error(f"community {community_ref.slug}: {exc}")

                engine.finish_run(run, stats)

        self._report(stats)
        return stats

    # -- discovery --------------------------------------------------------- #

    async def _discover_communities(self, browser: BrowserSession):
        html = await self._fetch(browser, self.settings.base_url)
        return parse_communities(html, self.settings.base_url)

    async def _crawl_community(
        self,
        browser: BrowserSession,
        engine: SyncEngine,
        downloader: Downloader,
        community: Community,
        stats: SyncStats,
    ) -> None:
        classroom_url = f"{self.settings.base_url.rstrip('/')}/{community.slug}/classroom"
        html = await self._fetch(browser, classroom_url)
        classrooms = parse_classrooms(html, self.settings.base_url, community.slug)
        stats.classrooms_seen += len(classrooms)
        logger.info("  %d classrooms in %s", len(classrooms), community.slug)

        for ref in classrooms:
            try:
                db_classroom = engine.upsert_classroom(community, ref)
                await self._crawl_classroom(
                    browser, engine, downloader, community, db_classroom, stats
                )
            except Exception as exc:  # noqa: BLE001
                logger.exception("Classroom %s failed", ref.title)
                stats.record_error(f"classroom {ref.title}: {exc}")

    async def _crawl_classroom(
        self,
        browser: BrowserSession,
        engine: SyncEngine,
        downloader: Downloader,
        community: Community,
        classroom: Classroom,
        stats: SyncStats,
    ) -> None:
        html = await self._fetch(browser, classroom.url)
        modules, lessons = parse_course_tree(
            html,
            self.settings.base_url,
            community.slug,
            classroom.external_id or "",
        )
        stats.modules_seen += len(modules)

        # Persist modules and build an id map (external_id -> db Module).
        module_map = {}
        for ref in sorted(modules, key=lambda m: m.position):
            parent_id = None
            if ref.parent_external_id and ref.parent_external_id in module_map:
                parent_id = module_map[ref.parent_external_id].id
            db_module = engine.upsert_module(classroom, ref, parent_id)
            if ref.external_id:
                module_map[ref.external_id] = db_module

        orphan = engine.ensure_orphan_module(classroom)
        logger.info(
            "    %s: %d modules, %d lessons",
            classroom.title,
            len(modules),
            len(lessons),
        )

        semaphore = asyncio.Semaphore(max(1, self.settings.parallel_workers))

        async def handle_lesson(ref) -> None:
            async with semaphore:
                await self._crawl_lesson(
                    browser,
                    engine,
                    downloader,
                    community,
                    classroom,
                    module_map,
                    orphan,
                    ref,
                    stats,
                )

        await asyncio.gather(*(handle_lesson(ref) for ref in lessons))

    async def _crawl_lesson(
        self,
        browser: BrowserSession,
        engine: SyncEngine,
        downloader: Downloader,
        community: Community,
        classroom: Classroom,
        module_map: dict,
        orphan,
        ref,
        stats: SyncStats,
    ) -> None:
        try:
            html = await self._fetch(browser, ref.url)
            parsed = parse_lesson(html, ref.url, self.settings.base_url)
            if not parsed.external_id:
                parsed.external_id = ref.external_id

            db_module = module_map.get(ref.module_external_id, orphan)

            async with self._db_lock:
                lesson, outcome = engine.upsert_lesson(db_module, parsed, stats)
                lesson_title = lesson.title
                lesson_id = lesson.id

            marker = {
                LessonOutcome.NEW: "[green]+ new[/green]",
                LessonOutcome.UPDATED: "[yellow]~ updated[/yellow]",
                LessonOutcome.UNCHANGED: "[dim]= unchanged[/dim]",
            }[outcome]
            console.print(f"      {marker} {lesson_title}")

            if (
                self.settings.download_attachments
                and outcome is not LessonOutcome.UNCHANGED
            ):
                await self._download_attachments(
                    downloader, engine, community, classroom,
                    lesson_id, lesson_title, stats,
                )
        except Exception as exc:  # noqa: BLE001
            logger.exception("Lesson %s failed", ref.url)
            stats.record_error(f"lesson {ref.url}: {exc}")

    async def _download_attachments(
        self,
        downloader: Downloader,
        engine: SyncEngine,
        community: Community,
        classroom: Classroom,
        lesson_id: int,
        lesson_title: str,
        stats: SyncStats,
    ) -> None:
        async with self._db_lock:
            lesson = engine.session.get(Lesson, lesson_id)
            if lesson is None:
                return
            pending = [
                (a.id, a.source_url, a.filename, a.content_hash)
                for a in lesson.attachments
                if not a.downloaded
            ]

        for attach_id, url, filename, known_hash in pending:
            result = await downloader.download(
                url,
                filename,
                community.title,
                classroom.title,
                lesson_title,
                known_hash=known_hash,
            )
            if result is None:
                continue
            async with self._db_lock:
                row = engine.session.get(Attachment, attach_id)
                if row is not None:
                    row.local_path = str(result.local_path)
                    row.content_hash = result.content_hash
                    row.size_bytes = result.size_bytes
                    row.downloaded = True
                    engine.session.flush()
            if not result.reused:
                stats.attachments_downloaded += 1

    # -- low-level fetch --------------------------------------------------- #

    async def _fetch(self, browser: BrowserSession, url: str) -> str:
        """Navigate to a URL with retries and return the rendered HTML."""
        last_error: Exception | None = None
        for attempt in range(1, self.settings.retry_count + 1):
            page: Page | None = None
            try:
                page = await browser.new_page()
                await page.goto(url, wait_until="domcontentloaded")
                # Give client-side hydration a moment to populate content.
                try:
                    await page.wait_for_load_state(
                        "networkidle", timeout=self.settings.page_timeout_ms
                    )
                except Exception:
                    pass  # networkidle is best-effort
                html = await page.content()
                await asyncio.sleep(self.settings.request_delay_seconds)
                return html
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                backoff = self.settings.retry_backoff_seconds * (2 ** (attempt - 1))
                logger.warning(
                    "Fetch failed (attempt %d/%d) for %s: %s; retrying in %.1fs",
                    attempt,
                    self.settings.retry_count,
                    url,
                    exc,
                    backoff,
                )
                await asyncio.sleep(backoff)
            finally:
                if page is not None:
                    await page.close()
        raise RuntimeError(
            f"Failed to fetch {url} after {self.settings.retry_count} attempts: {last_error}"
        )

    # -- reporting --------------------------------------------------------- #

    def _report(self, stats: SyncStats) -> None:
        from rich.table import Table

        table = Table(title="Sync summary", show_header=False)
        table.add_row("Communities", str(stats.communities_seen))
        table.add_row("Classrooms", str(stats.classrooms_seen))
        table.add_row("Modules", str(stats.modules_seen))
        table.add_row("[green]New lessons", str(stats.lessons_new))
        table.add_row("[yellow]Updated lessons", str(stats.lessons_updated))
        table.add_row("[dim]Unchanged lessons", str(stats.lessons_unchanged))
        table.add_row("Attachments downloaded", str(stats.attachments_downloaded))
        table.add_row("[red]Errors", str(stats.errors))
        console.print(table)
