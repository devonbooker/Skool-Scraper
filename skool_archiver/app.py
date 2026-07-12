"""Application service layer.

Wires configuration, database and crawler together and exposes high-level
operations consumed by the CLI. Keeping orchestration here (rather than in
``cli.py``) means the same operations can later back a web UI or scheduler.
"""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import func, select

from .auth import BrowserSession, storage_state_summary
from .config import Settings, get_settings
from .crawler import Crawler
from .database import Database
from .logger import configure_logging, get_logger
from .models import (
    Attachment,
    Classroom,
    Community,
    Lesson,
    Media,
    Module,
    SyncHistory,
)
from .sync import SyncStats

logger = get_logger(__name__)


@dataclass
class VerifyReport:
    checked: int = 0
    ok: int = 0
    missing: int = 0
    corrupt: int = 0
    problems: list[str] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.problems is None:
            self.problems = []


class Application:
    """Facade over the archiver's capabilities."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        configure_logging(self.settings.log_level, self.settings.log_file)
        self.settings.ensure_directories()
        self.database = Database.from_path(self.settings.database_path)
        self.database.create_all()

    # -- auth -------------------------------------------------------------- #

    def login(self, force: bool = False) -> None:
        async def _run() -> None:
            async with BrowserSession(self.settings) as browser:
                await browser.login(force=force)

        asyncio.run(_run())

    def session_status(self) -> dict:
        return storage_state_summary(self.settings.storage_state_path)

    # -- sync -------------------------------------------------------------- #

    def sync(self, only_community: str | None = None) -> SyncStats:
        crawler = Crawler(self.settings, self.database)
        return asyncio.run(crawler.run(only_community=only_community))

    # -- stats ------------------------------------------------------------- #

    def stats(self) -> dict:
        with self.database.session() as session:
            def count(model) -> int:
                return session.scalar(select(func.count()).select_from(model)) or 0

            downloaded = session.scalar(
                select(func.count()).select_from(Attachment).where(Attachment.downloaded)
            ) or 0
            last_run = session.scalar(
                select(SyncHistory).order_by(SyncHistory.started_at.desc()).limit(1)
            )
            return {
                "communities": count(Community),
                "classrooms": count(Classroom),
                "modules": count(Module),
                "lessons": count(Lesson),
                "attachments": count(Attachment),
                "attachments_downloaded": downloaded,
                "media": count(Media),
                "last_sync": last_run.started_at.isoformat() if last_run else None,
                "last_sync_new": last_run.lessons_new if last_run else 0,
                "last_sync_updated": last_run.lessons_updated if last_run else 0,
                "last_sync_errors": last_run.errors if last_run else 0,
            }

    # -- verify ------------------------------------------------------------ #

    def verify(self) -> VerifyReport:
        """Confirm every downloaded attachment still exists and hashes match."""
        report = VerifyReport()
        with self.database.session() as session:
            rows = session.scalars(
                select(Attachment).where(Attachment.downloaded)
            ).all()
            for row in rows:
                report.checked += 1
                if not row.local_path:
                    continue
                path = Path(row.local_path)
                if not path.exists():
                    report.missing += 1
                    report.problems.append(f"missing: {row.local_path}")
                    continue
                if row.content_hash:
                    digest = hashlib.sha256()
                    with path.open("rb") as handle:
                        for chunk in iter(lambda: handle.read(1 << 20), b""):
                            digest.update(chunk)
                    if digest.hexdigest() != row.content_hash:
                        report.corrupt += 1
                        report.problems.append(f"hash mismatch: {row.local_path}")
                        continue
                report.ok += 1
        return report
