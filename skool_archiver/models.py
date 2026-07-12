"""Database models (SQLAlchemy) and transport schemas (Pydantic).

The SQLAlchemy models describe the persisted archive. The Pydantic schemas at
the bottom describe the *parsed* shapes handed between the crawler, parser and
sync layers before they are written to the database.

Content-hash columns (`content_hash`) drive incremental sync: if a re-crawled
lesson hashes to the same value we skip the write entirely.
"""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, Field
from sqlalchemy import (
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


# --------------------------------------------------------------------------- #
# Core hierarchy: Community -> Classroom -> Module -> Lesson                   #
# --------------------------------------------------------------------------- #


class Community(Base):
    __tablename__ = "communities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    external_id: Mapped[str | None] = mapped_column(String(128), index=True)
    slug: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(512))
    url: Mapped[str] = mapped_column(String(1024))
    description: Mapped[str | None] = mapped_column(Text)

    first_seen: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    last_synced: Mapped[datetime | None] = mapped_column(DateTime)

    classrooms: Mapped[list[Classroom]] = relationship(
        back_populates="community", cascade="all, delete-orphan"
    )


class Classroom(Base):
    __tablename__ = "classrooms"
    __table_args__ = (UniqueConstraint("community_id", "external_id", name="uq_classroom"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    community_id: Mapped[int] = mapped_column(ForeignKey("communities.id"), index=True)
    external_id: Mapped[str | None] = mapped_column(String(128), index=True)
    title: Mapped[str] = mapped_column(String(512))
    url: Mapped[str] = mapped_column(String(1024))
    description: Mapped[str | None] = mapped_column(Text)

    first_seen: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    last_synced: Mapped[datetime | None] = mapped_column(DateTime)

    community: Mapped[Community] = relationship(back_populates="classrooms")
    modules: Mapped[list[Module]] = relationship(
        back_populates="classroom", cascade="all, delete-orphan"
    )


class Module(Base):
    __tablename__ = "modules"
    __table_args__ = (UniqueConstraint("classroom_id", "external_id", name="uq_module"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    classroom_id: Mapped[int] = mapped_column(ForeignKey("classrooms.id"), index=True)
    parent_module_id: Mapped[int | None] = mapped_column(
        ForeignKey("modules.id"), index=True, nullable=True
    )
    external_id: Mapped[str | None] = mapped_column(String(128), index=True)
    title: Mapped[str] = mapped_column(String(512))
    url: Mapped[str | None] = mapped_column(String(1024))
    position: Mapped[int] = mapped_column(Integer, default=0)

    first_seen: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    last_synced: Mapped[datetime | None] = mapped_column(DateTime)

    classroom: Mapped[Classroom] = relationship(back_populates="modules")
    lessons: Mapped[list[Lesson]] = relationship(
        back_populates="module", cascade="all, delete-orphan"
    )
    children: Mapped[list[Module]] = relationship()


class Lesson(Base):
    __tablename__ = "lessons"
    __table_args__ = (UniqueConstraint("module_id", "external_id", name="uq_lesson"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    module_id: Mapped[int] = mapped_column(ForeignKey("modules.id"), index=True)
    external_id: Mapped[str | None] = mapped_column(String(128), index=True)

    title: Mapped[str] = mapped_column(String(512))
    url: Mapped[str] = mapped_column(String(1024))
    author: Mapped[str | None] = mapped_column(String(255))
    publish_date: Mapped[datetime | None] = mapped_column(DateTime)

    body_html: Mapped[str | None] = mapped_column(Text)
    body_text: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[str | None] = mapped_column(Text)  # JSON-encoded list
    external_links: Mapped[str | None] = mapped_column(Text)  # JSON-encoded list

    content_hash: Mapped[str | None] = mapped_column(String(64), index=True)

    first_seen: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    last_synced: Mapped[datetime | None] = mapped_column(DateTime)
    last_modified: Mapped[datetime | None] = mapped_column(DateTime)

    module: Mapped[Module] = relationship(back_populates="lessons")
    attachments: Mapped[list[Attachment]] = relationship(
        back_populates="lesson", cascade="all, delete-orphan"
    )
    media: Mapped[list[Media]] = relationship(
        back_populates="lesson", cascade="all, delete-orphan"
    )
    comments: Mapped[list[Comment]] = relationship(
        back_populates="lesson", cascade="all, delete-orphan"
    )


class Attachment(Base):
    __tablename__ = "attachments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    lesson_id: Mapped[int] = mapped_column(ForeignKey("lessons.id"), index=True)
    filename: Mapped[str] = mapped_column(String(512))
    source_url: Mapped[str] = mapped_column(String(2048))
    local_path: Mapped[str | None] = mapped_column(String(1024))
    content_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    size_bytes: Mapped[int | None] = mapped_column(Integer)
    downloaded: Mapped[bool] = mapped_column(default=False)

    first_seen: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)

    lesson: Mapped[Lesson] = relationship(back_populates="attachments")


class Media(Base):
    __tablename__ = "media"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    lesson_id: Mapped[int] = mapped_column(ForeignKey("lessons.id"), index=True)
    provider: Mapped[str | None] = mapped_column(String(128))
    title: Mapped[str | None] = mapped_column(String(512))
    embed_url: Mapped[str | None] = mapped_column(String(2048))
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    thumbnail_url: Mapped[str | None] = mapped_column(String(2048))

    first_seen: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)

    lesson: Mapped[Lesson] = relationship(back_populates="media")


class Comment(Base):
    __tablename__ = "comments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    lesson_id: Mapped[int] = mapped_column(ForeignKey("lessons.id"), index=True)
    external_id: Mapped[str | None] = mapped_column(String(128), index=True)
    author: Mapped[str | None] = mapped_column(String(255))
    body_text: Mapped[str | None] = mapped_column(Text)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime)

    first_seen: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)

    lesson: Mapped[Lesson] = relationship(back_populates="comments")


class SyncHistory(Base):
    __tablename__ = "sync_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    communities_seen: Mapped[int] = mapped_column(Integer, default=0)
    lessons_new: Mapped[int] = mapped_column(Integer, default=0)
    lessons_updated: Mapped[int] = mapped_column(Integer, default=0)
    lessons_unchanged: Mapped[int] = mapped_column(Integer, default=0)
    attachments_downloaded: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[int] = mapped_column(Integer, default=0)
    notes: Mapped[str | None] = mapped_column(Text)


# --------------------------------------------------------------------------- #
# Pydantic transport schemas (parser/crawler <-> sync)                        #
# --------------------------------------------------------------------------- #


class MediaItem(BaseModel):
    provider: str | None = None
    title: str | None = None
    embed_url: str | None = None
    duration_seconds: int | None = None
    thumbnail_url: str | None = None


class AttachmentItem(BaseModel):
    filename: str
    source_url: str


class CommentItem(BaseModel):
    external_id: str | None = None
    author: str | None = None
    body_text: str | None = None
    posted_at: datetime | None = None


class ParsedLesson(BaseModel):
    """A lesson as extracted by the parser, before persistence."""

    external_id: str | None = None
    title: str
    url: str
    author: str | None = None
    publish_date: datetime | None = None
    body_html: str | None = None
    body_text: str | None = None
    tags: list[str] = Field(default_factory=list)
    external_links: list[str] = Field(default_factory=list)
    media: list[MediaItem] = Field(default_factory=list)
    attachments: list[AttachmentItem] = Field(default_factory=list)
    comments: list[CommentItem] = Field(default_factory=list)


class LessonRef(BaseModel):
    """A lightweight pointer to a lesson discovered during classroom crawl."""

    external_id: str | None = None
    title: str
    url: str
    module_external_id: str | None = None


class ModuleRef(BaseModel):
    external_id: str | None = None
    title: str
    url: str | None = None
    position: int = 0
    parent_external_id: str | None = None


class ClassroomRef(BaseModel):
    external_id: str | None = None
    title: str
    url: str
    description: str | None = None


class CommunityRef(BaseModel):
    external_id: str | None = None
    slug: str
    title: str
    url: str
    description: str | None = None
