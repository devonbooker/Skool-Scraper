"""Tests for database URL resolution and dialect-aware engine setup."""

from pathlib import Path

from skool_archiver.config import load_settings, normalize_database_url
from skool_archiver.database import Database


def test_normalize_postgres_scheme():
    # Fly / Heroku style bare scheme -> psycopg v3 driver.
    assert (
        normalize_database_url("postgres://u:p@host:5432/db")
        == "postgresql+psycopg://u:p@host:5432/db"
    )
    assert (
        normalize_database_url("postgresql://u:p@host/db")
        == "postgresql+psycopg://u:p@host/db"
    )
    # Already-qualified drivers and sqlite pass through untouched.
    assert (
        normalize_database_url("postgresql+psycopg://u@h/db")
        == "postgresql+psycopg://u@h/db"
    )
    assert normalize_database_url("sqlite:///data/archive.db") == "sqlite:///data/archive.db"


def test_bare_database_url_env_is_honoured(tmp_path: Path, monkeypatch):
    cfg = tmp_path / "config.yaml"
    cfg.write_text("headless: true\n", encoding="utf-8")
    monkeypatch.setenv("DATABASE_URL", "postgres://u:p@db.internal:5432/skool")
    settings = load_settings(cfg)
    assert settings.database_url == "postgresql+psycopg://u:p@db.internal:5432/skool"


def test_explicit_override_beats_bare_env(tmp_path: Path, monkeypatch):
    cfg = tmp_path / "config.yaml"
    cfg.write_text("headless: true\n", encoding="utf-8")
    monkeypatch.setenv("DATABASE_URL", "postgres://ignored/db")
    monkeypatch.setenv(
        "SKOOL_ARCHIVER_DATABASE_URL", "postgresql://real:pw@host/skool"
    )
    settings = load_settings(cfg)
    assert settings.database_url == "postgresql+psycopg://real:pw@host/skool"


def test_sqlite_default_still_works(tmp_path: Path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(f"database_path: {tmp_path/'a.db'}\n", encoding="utf-8")
    settings = load_settings(cfg)
    assert settings.database_url.startswith("sqlite:///")
    db = Database(settings.database_url)
    assert db.dialect == "sqlite"
    db.create_all()  # exercises the sqlite pragma listener + dir creation


def test_database_reports_postgres_dialect_without_connecting():
    # create_engine is lazy; no connection is made until first use.
    db = Database("postgresql+psycopg://u:p@localhost/none")
    assert db.dialect == "postgresql"
