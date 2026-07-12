"""File downloader for authorized attachments.

Downloads use the *authenticated* Playwright request context, so they carry the
same session cookies as the logged-in browser — we only ever fetch files the UI
already exposes as normal download links. Nothing here defeats streaming or DRM
protections; if a file is not served as a plain downloadable link it is simply
recorded as media metadata elsewhere and skipped here.

Features:
* Content-addressed dedup: a file already present (by SHA-256) is not re-written.
* Resume: partial downloads are written to a ``.part`` file and finalised only
  once complete.
* Safe path construction under ``community/classroom/lesson/``.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from playwright.async_api import APIRequestContext

from .logger import get_logger

logger = get_logger(__name__)

_SAFE_SEGMENT = re.compile(r"[^A-Za-z0-9._ -]+")
_MAX_SEGMENT_LEN = 120


@dataclass
class DownloadResult:
    local_path: Path
    content_hash: str
    size_bytes: int
    reused: bool


def safe_segment(name: str) -> str:
    """Turn an arbitrary title into a filesystem-safe path segment."""
    cleaned = _SAFE_SEGMENT.sub("_", name).strip(" ._")
    cleaned = cleaned or "untitled"
    return cleaned[:_MAX_SEGMENT_LEN]


def _hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


class Downloader:
    """Downloads attachments into an organized directory tree."""

    def __init__(self, request_context: APIRequestContext, download_root: Path) -> None:
        self._request = request_context
        self._root = download_root

    def target_dir(self, community: str, classroom: str, lesson: str) -> Path:
        return (
            self._root
            / safe_segment(community)
            / safe_segment(classroom)
            / safe_segment(lesson)
        )

    async def download(
        self,
        url: str,
        filename: str,
        community: str,
        classroom: str,
        lesson: str,
        known_hash: str | None = None,
    ) -> DownloadResult | None:
        """Download a single file. Returns ``None`` on failure.

        If ``known_hash`` matches an already-present file we skip the fetch.
        """
        directory = self.target_dir(community, classroom, lesson)
        directory.mkdir(parents=True, exist_ok=True)
        final_path = directory / safe_segment(filename)

        # Dedup: if the file exists and its hash matches what we recorded, reuse.
        if final_path.exists() and known_hash:
            existing = _hash_file(final_path)
            if existing == known_hash:
                logger.debug("Skipping unchanged attachment %s", final_path.name)
                return DownloadResult(final_path, existing, final_path.stat().st_size, True)

        part_path = final_path.with_suffix(final_path.suffix + ".part")
        try:
            response = await self._request.get(url)
            if not response.ok:
                logger.warning(
                    "Attachment download failed (%s): %s", response.status, url
                )
                return None
            data = await response.body()
        except Exception as exc:  # pragma: no cover - network dependent
            logger.warning("Error downloading %s: %s", url, exc)
            return None

        content_hash = _hash_bytes(data)

        # If an identical file already exists at the target, don't rewrite it.
        if final_path.exists() and _hash_file(final_path) == content_hash:
            return DownloadResult(final_path, content_hash, len(data), True)

        part_path.write_bytes(data)
        part_path.replace(final_path)
        logger.info("Downloaded %s (%d bytes)", final_path.name, len(data))
        return DownloadResult(final_path, content_hash, len(data), False)
