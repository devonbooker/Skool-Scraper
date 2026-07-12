"""Database engine, session management and schema creation.

Thin wrapper around SQLAlchemy. The rest of the app obtains sessions through
:class:`Database`, keeping engine configuration in one place.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .logger import get_logger
from .models import Base

logger = get_logger(__name__)


@event.listens_for(Engine, "connect")
def _set_sqlite_pragma(dbapi_connection, _connection_record) -> None:  # noqa: ANN001
    """Enable foreign-key enforcement and WAL mode for SQLite connections."""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
    finally:
        cursor.close()


class Database:
    """Owns the SQLAlchemy engine and hands out sessions."""

    def __init__(self, database_url: str, echo: bool = False) -> None:
        self.engine = create_engine(
            database_url,
            echo=echo,
            future=True,
            connect_args={"check_same_thread": False},
        )
        self._session_factory = sessionmaker(
            bind=self.engine, expire_on_commit=False, class_=Session
        )

    @classmethod
    def from_path(cls, database_path: Path, echo: bool = False) -> Database:
        database_path.parent.mkdir(parents=True, exist_ok=True)
        return cls(f"sqlite:///{database_path}", echo=echo)

    def create_all(self) -> None:
        """Create any missing tables (idempotent)."""
        Base.metadata.create_all(self.engine)
        logger.debug("Database schema ensured at %s", self.engine.url)

    @contextmanager
    def session(self) -> Iterator[Session]:
        """Context-managed session with commit/rollback handling."""
        session = self._session_factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def new_session(self) -> Session:
        """Return a raw session (caller manages lifecycle)."""
        return self._session_factory()
