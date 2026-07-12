"""Incremental sync / persistence layer.

Converts parsed transport objects into database rows, computing a stable
content hash per lesson so re-crawls can classify each lesson as *new*,
*updated* or *unchanged* and skip writes for unchanged content.

All upserts are keyed on ``external_id`` within their parent, so re-running a
sync is idempotent.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum

from sqlalchemy import select
from sqlalchemy.orm import Session

from .logger import get_logger
from .models import (
    Attachment,
    Classroom,
    ClassroomRef,
    Comment,
    Community,
    CommunityRef,
    Lesson,
    Media,
    Module,
    ModuleRef,
    ParsedLesson,
    SyncHistory,
)

logger = get_logger(__name__)


def _utcnow() -> datetime:
    return datetime.now(UTC)


class LessonOutcome(str, Enum):
    NEW = "new"
    UPDATED = "updated"
    UNCHANGED = "unchanged"


@dataclass
class SyncStats:
    communities_seen: int = 0
    classrooms_seen: int = 0
    modules_seen: int = 0
    lessons_new: int = 0
    lessons_updated: int = 0
    lessons_unchanged: int = 0
    attachments_downloaded: int = 0
    errors: int = 0
    error_details: list[str] = field(default_factory=list)

    def record_error(self, message: str) -> None:
        self.errors += 1
        self.error_details.append(message)


def compute_lesson_hash(lesson: ParsedLesson) -> str:
    """Stable content hash over the meaningful, comparable fields of a lesson."""
    payload = {
        "title": lesson.title,
        "author": lesson.author,
        "body_html": lesson.body_html,
        "body_text": lesson.body_text,
        "tags": sorted(lesson.tags),
        "external_links": sorted(lesson.external_links),
        "media": sorted(m.embed_url or "" for m in lesson.media),
        "attachments": sorted(a.source_url for a in lesson.attachments),
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class SyncEngine:
    """Upserts crawled data into the database and tracks sync statistics."""

    def __init__(self, session: Session) -> None:
        self.session = session

    # -- communities ------------------------------------------------------- #

    def upsert_community(self, ref: CommunityRef) -> Community:
        community = self.session.scalar(
            select(Community).where(Community.slug == ref.slug)
        )
        if community is None:
            community = Community(slug=ref.slug, title=ref.title, url=ref.url)
            self.session.add(community)
        community.external_id = ref.external_id or community.external_id
        community.title = ref.title
        community.url = ref.url
        community.description = ref.description
        community.last_synced = _utcnow()
        self.session.flush()
        return community

    # -- classrooms -------------------------------------------------------- #

    def upsert_classroom(self, community: Community, ref: ClassroomRef) -> Classroom:
        classroom = self.session.scalar(
            select(Classroom).where(
                Classroom.community_id == community.id,
                Classroom.external_id == ref.external_id,
            )
        )
        if classroom is None:
            classroom = Classroom(
                community_id=community.id,
                external_id=ref.external_id,
                title=ref.title,
                url=ref.url,
            )
            self.session.add(classroom)
        classroom.title = ref.title
        classroom.url = ref.url
        classroom.description = ref.description
        classroom.last_synced = _utcnow()
        self.session.flush()
        return classroom

    # -- modules ----------------------------------------------------------- #

    def upsert_module(
        self,
        classroom: Classroom,
        ref: ModuleRef,
        parent_module_id: int | None = None,
    ) -> Module:
        module = self.session.scalar(
            select(Module).where(
                Module.classroom_id == classroom.id,
                Module.external_id == ref.external_id,
            )
        )
        if module is None:
            module = Module(
                classroom_id=classroom.id,
                external_id=ref.external_id,
                title=ref.title,
            )
            self.session.add(module)
        module.title = ref.title
        module.url = ref.url
        module.position = ref.position
        module.parent_module_id = parent_module_id
        module.last_synced = _utcnow()
        self.session.flush()
        return module

    def ensure_orphan_module(self, classroom: Classroom) -> Module:
        """Return (creating if needed) a catch-all module for loose lessons."""
        sentinel = f"__orphan__{classroom.id}"
        module = self.session.scalar(
            select(Module).where(
                Module.classroom_id == classroom.id,
                Module.external_id == sentinel,
            )
        )
        if module is None:
            module = Module(
                classroom_id=classroom.id,
                external_id=sentinel,
                title="Ungrouped lessons",
            )
            self.session.add(module)
            self.session.flush()
        return module

    # -- lessons ----------------------------------------------------------- #

    def upsert_lesson(
        self, module: Module, parsed: ParsedLesson, stats: SyncStats
    ) -> tuple[Lesson, LessonOutcome]:
        new_hash = compute_lesson_hash(parsed)
        lesson = self.session.scalar(
            select(Lesson).where(
                Lesson.module_id == module.id,
                Lesson.external_id == parsed.external_id,
            )
        )

        if lesson is not None and lesson.content_hash == new_hash:
            lesson.last_synced = _utcnow()
            self.session.flush()
            stats.lessons_unchanged += 1
            return lesson, LessonOutcome.UNCHANGED

        outcome = LessonOutcome.NEW if lesson is None else LessonOutcome.UPDATED
        if lesson is None:
            lesson = Lesson(
                module_id=module.id,
                external_id=parsed.external_id,
                title=parsed.title,
                url=parsed.url,
            )
            self.session.add(lesson)

        lesson.title = parsed.title
        lesson.url = parsed.url
        lesson.author = parsed.author
        lesson.publish_date = parsed.publish_date
        lesson.body_html = parsed.body_html
        lesson.body_text = parsed.body_text
        lesson.tags = json.dumps(parsed.tags, ensure_ascii=False)
        lesson.external_links = json.dumps(parsed.external_links, ensure_ascii=False)
        lesson.content_hash = new_hash
        lesson.last_synced = _utcnow()
        lesson.last_modified = _utcnow()
        self.session.flush()

        self._replace_children(lesson, parsed)

        if outcome is LessonOutcome.NEW:
            stats.lessons_new += 1
        else:
            stats.lessons_updated += 1
        return lesson, outcome

    def _replace_children(self, lesson: Lesson, parsed: ParsedLesson) -> None:
        """Rewrite media/comments and reconcile attachment rows for a lesson.

        Attachments are matched by ``source_url`` so previously downloaded local
        paths and hashes survive a re-sync.
        """
        # Media: simple replace (cheap, no local files). Operating through the
        # relationship collection keeps the in-memory object consistent and lets
        # delete-orphan cascade remove the old rows.
        lesson.media.clear()
        for item in parsed.media:
            lesson.media.append(
                Media(
                    provider=item.provider,
                    title=item.title,
                    embed_url=item.embed_url,
                    duration_seconds=item.duration_seconds,
                    thumbnail_url=item.thumbnail_url,
                )
            )

        # Comments: replace.
        lesson.comments.clear()
        for c in parsed.comments:
            lesson.comments.append(
                Comment(
                    external_id=c.external_id,
                    author=c.author,
                    body_text=c.body_text,
                    posted_at=c.posted_at,
                )
            )

        # Attachments: reconcile by source_url, preserving download state.
        existing = {a.source_url: a for a in lesson.attachments}
        incoming_urls = {a.source_url for a in parsed.attachments}
        for url, row in list(existing.items()):
            if url not in incoming_urls:
                lesson.attachments.remove(row)
        for item in parsed.attachments:
            if item.source_url not in existing:
                lesson.attachments.append(
                    Attachment(
                        filename=item.filename,
                        source_url=item.source_url,
                    )
                )
        self.session.flush()

    # -- sync history ------------------------------------------------------ #

    def start_run(self) -> SyncHistory:
        run = SyncHistory(started_at=_utcnow())
        self.session.add(run)
        self.session.flush()
        return run

    def finish_run(self, run: SyncHistory, stats: SyncStats) -> None:
        run.finished_at = _utcnow()
        run.communities_seen = stats.communities_seen
        run.lessons_new = stats.lessons_new
        run.lessons_updated = stats.lessons_updated
        run.lessons_unchanged = stats.lessons_unchanged
        run.attachments_downloaded = stats.attachments_downloaded
        run.errors = stats.errors
        run.notes = "; ".join(stats.error_details[:20]) or None
        self.session.flush()
