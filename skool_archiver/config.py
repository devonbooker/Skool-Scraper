"""Application configuration.

Configuration is layered, from lowest to highest precedence:

1. Defaults defined on the :class:`Settings` model.
2. Values loaded from ``config.yaml`` (path configurable).
3. Environment variables prefixed with ``SKOOL_ARCHIVER_``.
4. Secrets (credentials) loaded from ``.env`` / the process environment.

Credentials are intentionally kept separate from the YAML config so they are
never written to a file that might be committed.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_CONFIG_PATH = Path("config.yaml")


class Credentials(BaseSettings):
    """Skool login credentials, sourced from the environment / ``.env``.

    Kept apart from :class:`Settings` so secrets never round-trip through YAML.
    """

    model_config = SettingsConfigDict(env_prefix="SKOOL_", extra="ignore")

    email: str | None = Field(default=None)
    password: SecretStr | None = Field(default=None)

    @property
    def is_complete(self) -> bool:
        return bool(self.email and self.password)


class Settings(BaseSettings):
    """Runtime settings for the archiver.

    Field names mirror the keys in ``config.yaml``. Any field can be overridden
    with an environment variable, e.g. ``SKOOL_ARCHIVER_HEADLESS=false``.
    """

    model_config = SettingsConfigDict(env_prefix="SKOOL_ARCHIVER_", extra="ignore")

    base_url: str = "https://www.skool.com"

    # Storage
    database_path: Path = Path("data/archive.db")
    # Full SQLAlchemy URL override. When set, it wins over ``database_path`` and
    # lets you point at PostgreSQL, e.g. a Fly Postgres cluster. Source it from
    # SKOOL_ARCHIVER_DATABASE_URL, or the bare DATABASE_URL that
    # `fly postgres attach` injects (handled in load_settings).
    database_url_override: str | None = None
    download_dir: Path = Path("data/downloads")
    storage_state_path: Path = Path("data/state/storage_state.json")

    # Browser
    headless: bool = True
    slow_mo_ms: int = 0
    parallel_workers: int = 3
    # Optional path to a Chromium/Chrome executable. Leave unset to use the
    # browser Playwright manages. Set this when running against a system Chrome
    # or a pre-provisioned browser (e.g. SKOOL_ARCHIVER_BROWSER_EXECUTABLE_PATH).
    browser_executable_path: Path | None = None

    # Timeouts & retries
    page_timeout_ms: int = 30_000
    navigation_timeout_ms: int = 45_000
    retry_count: int = 3
    retry_backoff_seconds: float = 2.0
    request_delay_seconds: float = 1.0

    # Behaviour
    download_attachments: bool = True
    capture_comments: bool = True

    # Logging
    log_level: str = "INFO"
    log_file: Path | None = Path("data/archiver.log")

    # Populated at load time, not from YAML/env directly.
    credentials: Credentials = Field(default_factory=Credentials)

    @property
    def database_url(self) -> str:
        """SQLAlchemy URL: the override if provided, else the SQLite file."""
        if self.database_url_override:
            return normalize_database_url(self.database_url_override)
        return f"sqlite:///{self.database_path}"

    def ensure_directories(self) -> None:
        """Create the directories the application needs to write into."""
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.download_dir.mkdir(parents=True, exist_ok=True)
        self.storage_state_path.parent.mkdir(parents=True, exist_ok=True)
        if self.log_file is not None:
            self.log_file.parent.mkdir(parents=True, exist_ok=True)


def normalize_database_url(url: str) -> str:
    """Normalise a database URL to a driver SQLAlchemy 2.0 accepts.

    Fly Postgres (and Heroku-style providers) hand out ``postgres://`` URLs,
    which SQLAlchemy 2.0 rejects, and a bare ``postgresql://`` defaults to the
    psycopg2 driver. We pin the psycopg (v3) driver so the ``postgres`` extra is
    all that's needed. SQLite / other URLs pass through unchanged.
    """
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


def _load_yaml(config_path: Path) -> dict[str, Any]:
    if not config_path.exists():
        return {}
    with config_path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Config file {config_path} must contain a mapping at the top level.")
    return data


def load_settings(config_path: Path | str = DEFAULT_CONFIG_PATH) -> Settings:
    """Build a :class:`Settings` instance from YAML + environment + ``.env``.

    Environment variables take precedence over YAML values, matching typical
    twelve-factor expectations.
    """
    load_dotenv()  # populate os.environ from a local .env if present

    yaml_values = _load_yaml(Path(config_path))
    # Environment overrides win: pydantic-settings reads env after we pass YAML,
    # so we merge by letting Settings() env parsing override explicit kwargs.
    merged: dict[str, Any] = dict(yaml_values)

    # Apply env overrides for known fields (prefix SKOOL_ARCHIVER_).
    prefix = "SKOOL_ARCHIVER_"
    for env_key, env_val in os.environ.items():
        if env_key.startswith(prefix):
            field = env_key[len(prefix):].lower()
            merged[field] = env_val

    # `database_url` is a read-only property; the writable field is
    # `database_url_override`. Map SKOOL_ARCHIVER_DATABASE_URL onto it, then fall
    # back to the bare DATABASE_URL that `fly postgres attach` (and Heroku-style
    # providers) inject. Precedence: SKOOL_ARCHIVER_DATABASE_URL > DATABASE_URL.
    explicit_url = merged.pop("database_url", None)
    bare_db_url = os.environ.get("DATABASE_URL")
    if explicit_url:
        merged["database_url_override"] = explicit_url
    elif bare_db_url and "database_url_override" not in merged:
        merged["database_url_override"] = bare_db_url

    settings = Settings(**merged)
    settings.credentials = Credentials()
    return settings


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached accessor so the whole app shares one settings instance."""
    return load_settings()


def reset_settings_cache() -> None:
    """Clear the cached settings (used by tests)."""
    get_settings.cache_clear()
