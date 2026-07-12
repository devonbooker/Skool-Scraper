"""HTML / JSON parsing for Skool pages.

Skool is a Next.js application. Every server-rendered page embeds a
``<script id="__NEXT_DATA__">`` element containing a JSON blob with the page's
structured data. Where possible we read from that blob because it is far more
stable and complete than scraping hydrated DOM. We fall back to BeautifulSoup
DOM parsing for rendered lesson bodies, media embeds and attachment links.

Because Skool's internal JSON schema is undocumented and can change, all
extraction here is defensive: every accessor tolerates missing keys and the
functions degrade gracefully to DOM parsing rather than raising.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from .logger import get_logger
from .models import (
    AttachmentItem,
    ClassroomRef,
    CommentItem,
    CommunityRef,
    LessonRef,
    MediaItem,
    ModuleRef,
    ParsedLesson,
)

logger = get_logger(__name__)

# Containers that commonly hold the rendered lesson body, most specific first.
_BODY_SELECTORS = [
    "[class*='LessonContent']",
    "[class*='lesson-content']",
    "[class*='ModuleContent']",
    "article",
    "main [class*='Content']",
    "main",
]

# Iframe hosts we recognise as embedded media providers.
_MEDIA_PROVIDERS = {
    "youtube.com": "youtube",
    "youtu.be": "youtube",
    "player.vimeo.com": "vimeo",
    "vimeo.com": "vimeo",
    "wistia.com": "wistia",
    "wistia.net": "wistia",
    "loom.com": "loom",
    "vidyard.com": "vidyard",
}

# File extensions we treat as downloadable attachments.
_ATTACHMENT_EXTS = {
    ".pdf", ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx", ".csv",
    ".zip", ".rar", ".7z", ".txt", ".md", ".epub", ".mobi", ".key",
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".mp3", ".wav", ".json",
}


# --------------------------------------------------------------------------- #
# __NEXT_DATA__ helpers                                                        #
# --------------------------------------------------------------------------- #


def extract_next_data(html: str) -> dict[str, Any]:
    """Return the parsed ``__NEXT_DATA__`` JSON, or an empty dict if absent."""
    soup = BeautifulSoup(html, "lxml")
    script = soup.find("script", id="__NEXT_DATA__")
    if script is None or not script.string:
        return {}
    try:
        return json.loads(script.string)
    except json.JSONDecodeError:
        logger.debug("Failed to decode __NEXT_DATA__ JSON.")
        return {}


def _page_props(next_data: dict[str, Any]) -> dict[str, Any]:
    return (next_data.get("props") or {}).get("pageProps") or {}


def iter_dicts(obj: Any) -> Iterable[dict[str, Any]]:
    """Recursively yield every dict nested anywhere within ``obj``."""
    if isinstance(obj, dict):
        yield obj
        for value in obj.values():
            yield from iter_dicts(value)
    elif isinstance(obj, list):
        for item in obj:
            yield from iter_dicts(item)


def _first(d: dict[str, Any], *keys: str) -> Any | None:
    for key in keys:
        if key in d and d[key] not in (None, ""):
            return d[key]
    return None


def _parse_timestamp(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    # Epoch seconds / millis.
    if isinstance(value, (int, float)):
        seconds = value / 1000 if value > 1e11 else value
        try:
            return datetime.fromtimestamp(seconds, tz=UTC)
        except (ValueError, OSError):
            return None
    if isinstance(value, str):
        text = value.strip().replace("Z", "+00:00")
        try:
            return datetime.fromisoformat(text)
        except ValueError:
            return None
    return None


# --------------------------------------------------------------------------- #
# Discovery: communities / classrooms / modules / lessons                     #
# --------------------------------------------------------------------------- #


def parse_communities(html: str, base_url: str) -> list[CommunityRef]:
    """Extract the list of communities the account belongs to.

    Reads memberships from ``__NEXT_DATA__`` and dedupes by slug.
    """
    next_data = extract_next_data(html)
    communities: dict[str, CommunityRef] = {}

    for node in iter_dicts(next_data):
        # A community-ish node has a slug/name and looks like a group.
        slug = _first(node, "slug", "groupSlug", "communitySlug")
        name = _first(node, "name", "displayName", "title")
        if not slug or not name:
            continue
        # Filter to things that resemble a group/community, not arbitrary nodes.
        looks_like_group = any(
            k in node for k in ("membersCount", "memberCount", "aboutHtml", "logoUrl", "metadata")
        )
        if not looks_like_group:
            continue
        slug = str(slug)
        if slug in communities:
            continue
        communities[slug] = CommunityRef(
            external_id=str(_first(node, "id", "groupId") or "") or None,
            slug=slug,
            title=str(name),
            url=urljoin(base_url + "/", slug),
            description=_clean_text(_first(node, "description", "aboutText", "bio")),
        )

    return list(communities.values())


def parse_classrooms(html: str, base_url: str, community_slug: str) -> list[ClassroomRef]:
    """Extract classrooms (courses) for a community from its classroom page."""
    next_data = extract_next_data(html)
    classrooms: dict[str, ClassroomRef] = {}

    for node in iter_dicts(next_data):
        # A classroom/course node typically has a title and a course-like marker.
        title = _first(node, "title", "name")
        cid = _first(node, "id", "courseId", "classroomId")
        is_course = any(
            k in node for k in ("courseType", "totalLessons", "coverUrl", "sections", "children")
        )
        if not title or not cid or not is_course:
            continue
        key = str(cid)
        if key in classrooms:
            continue
        url = urljoin(
            base_url + "/", f"{community_slug}/classroom/{key}"
        )
        classrooms[key] = ClassroomRef(
            external_id=key,
            title=str(title),
            url=url,
            description=_clean_text(_first(node, "description", "summary")),
        )
    return list(classrooms.values())


def parse_course_tree(
    html: str, base_url: str, community_slug: str, classroom_id: str
) -> tuple[list[ModuleRef], list[LessonRef]]:
    """Extract the module/lesson hierarchy of a single classroom.

    Returns ``(modules, lessons)``. Lessons carry ``module_external_id`` so the
    caller can rebuild the hierarchy.
    """
    next_data = extract_next_data(html)
    modules: dict[str, ModuleRef] = {}
    lessons: dict[str, LessonRef] = {}

    def walk(node: dict[str, Any], parent_module: str | None, position: int) -> None:
        node_id = str(_first(node, "id", "nodeId") or "")
        title = _first(node, "title", "name") or ""
        node_type = str(_first(node, "type", "nodeType") or "").lower()
        children = node.get("children") or node.get("sections") or node.get("lessons")

        is_lesson = node_type in {"lesson", "content", "video", "post"} or (
            not children and ("videoUrl" in node or "contentHtml" in node or "body" in node)
        )

        if is_lesson and node_id:
            lessons[node_id] = LessonRef(
                external_id=node_id,
                title=str(title),
                url=urljoin(
                    base_url + "/",
                    f"{community_slug}/classroom/{classroom_id}?md={node_id}",
                ),
                module_external_id=parent_module,
            )
            return

        if node_id and title:
            modules[node_id] = ModuleRef(
                external_id=node_id,
                title=str(title),
                url=None,
                position=position,
                parent_external_id=parent_module,
            )

        if isinstance(children, list):
            for idx, child in enumerate(children):
                if isinstance(child, dict):
                    walk(child, node_id or parent_module, idx)

    props = _page_props(next_data)
    # Find the most tree-like root(s) to walk.
    roots: list[dict[str, Any]] = []
    for node in iter_dicts(props):
        if isinstance(node.get("children"), list) or isinstance(node.get("sections"), list):
            roots.append(node)
    for idx, root in enumerate(roots):
        walk(root, None, idx)

    return list(modules.values()), list(lessons.values())


# --------------------------------------------------------------------------- #
# Lesson content extraction                                                    #
# --------------------------------------------------------------------------- #


def parse_lesson(html: str, url: str, base_url: str) -> ParsedLesson:
    """Extract a full lesson from a rendered lesson page.

    Metadata (title, author, date, id) is read from ``__NEXT_DATA__`` when
    present; body/media/attachments come from the rendered DOM so we capture
    exactly what the user can see.
    """
    next_data = extract_next_data(html)
    soup = BeautifulSoup(html, "lxml")

    meta = _lesson_meta_from_next_data(next_data)

    body_el = _find_body_element(soup)
    body_html = body_el.decode_contents() if body_el else None
    body_text = _clean_text(body_el.get_text("\n")) if body_el else None

    title = meta.get("title") or _dom_title(soup) or "Untitled lesson"

    return ParsedLesson(
        external_id=meta.get("external_id"),
        title=title,
        url=url,
        author=meta.get("author"),
        publish_date=meta.get("publish_date"),
        body_html=body_html,
        body_text=body_text,
        tags=meta.get("tags", []),
        external_links=_extract_links(body_el or soup, base_url, url),
        media=_extract_media(soup, base_url),
        attachments=_extract_attachments(soup, base_url),
        comments=_extract_comments(next_data),
    )


def _lesson_meta_from_next_data(next_data: dict[str, Any]) -> dict[str, Any]:
    props = _page_props(next_data)
    best: dict[str, Any] = {}
    for node in iter_dicts(props):
        title = _first(node, "title", "name")
        has_body = any(k in node for k in ("contentHtml", "body", "content", "videoUrl"))
        if title and has_body:
            best = node
            break
    if not best:
        return {}

    author_node = best.get("author") or best.get("createdBy") or {}
    author = None
    if isinstance(author_node, dict):
        author = _first(author_node, "name", "displayName", "fullName")
    elif isinstance(author_node, str):
        author = author_node

    tags_raw = best.get("tags") or best.get("labels") or []
    tags = [str(t) for t in tags_raw] if isinstance(tags_raw, list) else []

    return {
        "external_id": str(_first(best, "id", "lessonId") or "") or None,
        "title": str(best.get("title") or best.get("name") or "") or None,
        "author": _clean_text(author),
        "publish_date": _parse_timestamp(
            _first(best, "publishedAt", "createdAt", "publishDate", "created")
        ),
        "tags": tags,
    }


def _find_body_element(soup: BeautifulSoup):
    for selector in _BODY_SELECTORS:
        el = soup.select_one(selector)
        if el and el.get_text(strip=True):
            return el
    return None


def _dom_title(soup: BeautifulSoup) -> str | None:
    for tag in ("h1", "h2"):
        el = soup.find(tag)
        if el and el.get_text(strip=True):
            return el.get_text(strip=True)
    if soup.title and soup.title.string:
        return soup.title.string.strip()
    return None


def _extract_links(scope, base_url: str, page_url: str) -> list[str]:
    if scope is None:
        return []
    page_host = urlparse(page_url).netloc
    links: list[str] = []
    seen: set[str] = set()
    for a in scope.find_all("a", href=True):
        href = urljoin(page_url, a["href"])
        host = urlparse(href).netloc
        if not host or host == page_host:
            continue  # skip in-app navigation
        if href not in seen:
            seen.add(href)
            links.append(href)
    return links


def _extract_media(soup: BeautifulSoup, base_url: str) -> list[MediaItem]:
    media: list[MediaItem] = []
    seen: set[str] = set()

    for iframe in soup.find_all("iframe", src=True):
        src = iframe["src"]
        host = urlparse(src).netloc.lower()
        provider = next(
            (name for domain, name in _MEDIA_PROVIDERS.items() if domain in host), None
        )
        if provider is None:
            continue
        if src in seen:
            continue
        seen.add(src)
        media.append(
            MediaItem(
                provider=provider,
                title=iframe.get("title"),
                embed_url=src,
                thumbnail_url=None,
            )
        )

    for video in soup.find_all("video"):
        src = video.get("src")
        if not src:
            source = video.find("source", src=True)
            src = source["src"] if source else None
        if src and src not in seen:
            seen.add(src)
            media.append(
                MediaItem(
                    provider="html5",
                    embed_url=urljoin(base_url, src),
                    thumbnail_url=video.get("poster"),
                )
            )
    return media


def _looks_like_attachment(href: str) -> bool:
    path = urlparse(href).path.lower()
    return any(path.endswith(ext) for ext in _ATTACHMENT_EXTS)


def _extract_attachments(soup: BeautifulSoup, base_url: str) -> list[AttachmentItem]:
    attachments: list[AttachmentItem] = []
    seen: set[str] = set()

    candidates = soup.find_all("a", href=True)
    for a in candidates:
        href = a["href"]
        has_download_attr = a.has_attr("download")
        if not (has_download_attr or _looks_like_attachment(href)):
            continue
        full = urljoin(base_url, href)
        if full in seen:
            continue
        seen.add(full)
        filename = (
            a.get("download")
            or _filename_from_url(full)
            or a.get_text(strip=True)
            or "attachment"
        )
        attachments.append(AttachmentItem(filename=filename, source_url=full))
    return attachments


def _extract_comments(next_data: dict[str, Any]) -> list[CommentItem]:
    comments: list[CommentItem] = []
    for node in iter_dicts(next_data):
        # A comment node: has a body and an author but is not the lesson itself.
        body = _first(node, "comment", "commentText")
        author_node = node.get("author") or node.get("user")
        is_comment = str(node.get("type", "")).lower() == "comment" or (
            body is not None and author_node is not None
        )
        if not is_comment:
            continue
        author = None
        if isinstance(author_node, dict):
            author = _first(author_node, "name", "displayName")
        comments.append(
            CommentItem(
                external_id=str(_first(node, "id", "commentId") or "") or None,
                author=_clean_text(author),
                body_text=_clean_text(body or _first(node, "body", "text")),
                posted_at=_parse_timestamp(_first(node, "createdAt", "postedAt")),
            )
        )
    return comments


# --------------------------------------------------------------------------- #
# Small utilities                                                              #
# --------------------------------------------------------------------------- #


def _clean_text(value: str | None) -> str | None:
    if value is None:
        return None
    text = re.sub(r"[ \t]+", " ", str(value))
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip() or None


def _filename_from_url(url: str) -> str | None:
    path = urlparse(url).path
    name = path.rsplit("/", 1)[-1]
    return name or None
