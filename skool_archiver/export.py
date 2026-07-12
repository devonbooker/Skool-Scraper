"""Export the archive to Markdown, JSON or HTML.

Each exporter walks the persisted hierarchy (community -> classroom -> module ->
lesson) and writes a self-contained representation into an output directory.
Exporters share the read-only :func:`iter_archive` traversal so their output
stays consistent.
"""

from __future__ import annotations

import html as html_lib
import json
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .downloader import safe_segment
from .logger import get_logger
from .models import Community, Lesson

logger = get_logger(__name__)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def iter_archive(session: Session) -> Iterator[dict[str, Any]]:
    """Yield a nested dict per community with its full sub-hierarchy."""
    communities = session.scalars(select(Community).order_by(Community.title)).all()
    for community in communities:
        classrooms_out = []
        for classroom in sorted(community.classrooms, key=lambda c: c.title):
            modules_out = []
            for module in sorted(classroom.modules, key=lambda m: m.position):
                lessons_out = [_lesson_dict(lesson) for lesson in module.lessons]
                modules_out.append(
                    {
                        "title": module.title,
                        "external_id": module.external_id,
                        "lessons": lessons_out,
                    }
                )
            classrooms_out.append(
                {
                    "title": classroom.title,
                    "url": classroom.url,
                    "description": classroom.description,
                    "modules": modules_out,
                }
            )
        yield {
            "title": community.title,
            "slug": community.slug,
            "url": community.url,
            "description": community.description,
            "classrooms": classrooms_out,
        }


def _lesson_dict(lesson: Lesson) -> dict[str, Any]:
    return {
        "title": lesson.title,
        "url": lesson.url,
        "author": lesson.author,
        "publish_date": _iso(lesson.publish_date),
        "body_text": lesson.body_text,
        "body_html": lesson.body_html,
        "tags": json.loads(lesson.tags) if lesson.tags else [],
        "external_links": json.loads(lesson.external_links)
        if lesson.external_links
        else [],
        "media": [
            {
                "provider": m.provider,
                "title": m.title,
                "embed_url": m.embed_url,
                "duration_seconds": m.duration_seconds,
                "thumbnail_url": m.thumbnail_url,
            }
            for m in lesson.media
        ],
        "attachments": [
            {
                "filename": a.filename,
                "source_url": a.source_url,
                "local_path": a.local_path,
                "downloaded": a.downloaded,
            }
            for a in lesson.attachments
        ],
        "comments": [
            {"author": c.author, "body_text": c.body_text, "posted_at": _iso(c.posted_at)}
            for c in lesson.comments
        ],
    }


# --------------------------------------------------------------------------- #
# Exporters                                                                    #
# --------------------------------------------------------------------------- #


def export_json(session: Session, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    data = list(iter_archive(session))
    path = out_dir / "archive.json"
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    logger.info("Exported JSON archive to %s", path)
    return path


def export_markdown(session: Session, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    for community in iter_archive(session):
        c_dir = out_dir / safe_segment(community["title"])
        for classroom in community["classrooms"]:
            cl_dir = c_dir / safe_segment(classroom["title"])
            for module in classroom["modules"]:
                m_dir = cl_dir / safe_segment(module["title"])
                m_dir.mkdir(parents=True, exist_ok=True)
                for lesson in module["lessons"]:
                    path = m_dir / f"{safe_segment(lesson['title'])}.md"
                    path.write_text(_lesson_markdown(lesson), encoding="utf-8")
    logger.info("Exported Markdown archive to %s", out_dir)
    return out_dir


def _lesson_markdown(lesson: dict[str, Any]) -> str:
    lines = [f"# {lesson['title']}", ""]
    if lesson.get("author"):
        lines.append(f"**Author:** {lesson['author']}")
    if lesson.get("publish_date"):
        lines.append(f"**Published:** {lesson['publish_date']}")
    lines.append(f"**Source:** {lesson['url']}")
    if lesson.get("tags"):
        lines.append(f"**Tags:** {', '.join(lesson['tags'])}")
    lines.append("")
    lines.append(lesson.get("body_text") or "_No text content._")
    lines.append("")

    if lesson.get("media"):
        lines.append("## Media")
        for m in lesson["media"]:
            label = m.get("title") or m.get("provider") or "media"
            lines.append(f"- [{label}]({m.get('embed_url')}) ({m.get('provider')})")
        lines.append("")

    if lesson.get("attachments"):
        lines.append("## Attachments")
        for a in lesson["attachments"]:
            loc = a.get("local_path") or a.get("source_url")
            lines.append(f"- [{a['filename']}]({loc})")
        lines.append("")

    if lesson.get("external_links"):
        lines.append("## Links")
        for link in lesson["external_links"]:
            lines.append(f"- {link}")
        lines.append("")

    return "\n".join(lines)


def export_html(session: Session, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    data = list(iter_archive(session))
    path = out_dir / "archive.html"
    path.write_text(_render_html(data), encoding="utf-8")
    logger.info("Exported HTML archive to %s", path)
    return path


def _render_html(data: list[dict[str, Any]]) -> str:
    parts = [
        "<!doctype html><html><head><meta charset='utf-8'>",
        "<title>Skool Archive</title>",
        "<style>body{font-family:system-ui,sans-serif;max-width:900px;margin:2rem auto;"
        "padding:0 1rem;line-height:1.5}h1{border-bottom:2px solid #ddd}"
        "details{margin:.5rem 0}summary{cursor:pointer;font-weight:600}"
        ".lesson{border-left:3px solid #4a90d9;padding-left:1rem;margin:1rem 0}"
        ".meta{color:#666;font-size:.85rem}</style></head><body>",
        "<h1>Skool Archive</h1>",
    ]
    for community in data:
        parts.append(f"<h2>{html_lib.escape(community['title'])}</h2>")
        for classroom in community["classrooms"]:
            parts.append(
                f"<details open><summary>{html_lib.escape(classroom['title'])}</summary>"
            )
            for module in classroom["modules"]:
                parts.append(f"<h3>{html_lib.escape(module['title'])}</h3>")
                for lesson in module["lessons"]:
                    parts.append("<div class='lesson'>")
                    parts.append(f"<h4>{html_lib.escape(lesson['title'])}</h4>")
                    meta = " · ".join(
                        filter(
                            None,
                            [lesson.get("author"), lesson.get("publish_date")],
                        )
                    )
                    if meta:
                        parts.append(f"<div class='meta'>{html_lib.escape(meta)}</div>")
                    body = lesson.get("body_html") or html_lib.escape(
                        lesson.get("body_text") or ""
                    )
                    parts.append(f"<div>{body}</div>")
                    parts.append("</div>")
            parts.append("</details>")
    parts.append("</body></html>")
    return "".join(parts)


EXPORTERS = {
    "json": export_json,
    "markdown": export_markdown,
    "html": export_html,
}
