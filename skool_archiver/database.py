"""Database engine, session management and schema creation.

Thin wrapper around SQLAlchemy that supports both SQLite (default, zero-config,
file on a volume) and PostgreSQL (e.g. a Fly Postgres cluster). The engine is
configured per-dialect: SQLite gets its foreign-key / WAL pragmas and the
single-thread guard relaxed; PostgreSQL gets connection pre-ping so long-idle
connections (common when the machine suspends) are transparently recycled.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, sessionmaker

from .logger import get_logger
from .models import Base

logger = get_logger(__name__)


def _register_sqlite_pragmas(engine: Engine) -> None:
    """Enable FK enforcement and WAL mode, scoped to *this* SQLite engine only.

    Registering on the specific engine (not the global ``Engine`` class) means a
    PostgreSQL engine in the same process never receives these PRAGMA statements.
    """

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _record) -> None:  # noqa: ANN001
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
        finally:
            cursor.close()


class Database:
    """Owns the SQLAlchemy engine and hands out sessions."""

    def __init__(self, database_url: str, echo: bool = False) -> None:
        url = make_url(database_url)
        self.dialect = url.get_backend_name()
        is_sqlite = self.dialect == "sqlite"

        connect_args: dict = {}
        engine_kwargs: dict = {"echo": echo, "future": True}

        if is_sqlite:
            # Allow use across the worker thread that runs a sync.
            connect_args["check_same_thread"] = False
            # Ensure the parent directory exists for a file-backed DB.
            db_path = url.database
            if db_path and db_path not in (":memory:", ""):
                Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        else:
            # Networked DBs: recycle stale connections (machine suspend/resume).
            engine_kwargs["pool_pre_ping"] = True

        self.engine = create_engine(
            database_url, connect_args=connect_args, **engine_kwargs
        )
        if is_sqlite:
            _register_sqlite_pragmas(self.engine)

        self._session_factory = sessionmaker(
            bind=self.engine, expire_on_commit=False, class_=Session
        )

    @classmethod
    def from_path(cls, database_path: Path, echo: bool = False) -> Database:
        return cls(f"sqlite:///{database_path}", echo=echo)

    def create_all(self) -> None:
        """Create any missing tables (idempotent)."""
        Base.metadata.create_all(self.engine)
        logger.debug("Database schema ensured (%s) at %s", self.dialect, self.engine.url)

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
