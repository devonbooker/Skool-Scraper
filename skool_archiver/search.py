"""Search over archived lessons.

Two modes:

* **keyword** — SQL ``LIKE`` over lesson title + body text (fast, exact-ish).
* **fuzzy** — rapidfuzz scoring over titles/bodies for typo-tolerant matching.

Both support filtering by community slug/title and by module title.
"""

from __future__ import annotations

from dataclasses import dataclass

from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Classroom, Community, Lesson, Module


@dataclass
class SearchHit:
    lesson_id: int
    title: str
    url: str
    community: str
    module: str
    score: float
    snippet: str


def _snippet(text: str | None, query: str, width: int = 160) -> str:
    if not text:
        return ""
    lowered = text.lower()
    idx = lowered.find(query.lower())
    if idx == -1:
        return text[:width].strip()
    start = max(0, idx - width // 2)
    end = min(len(text), idx + width // 2)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    return f"{prefix}{text[start:end].strip()}{suffix}"


def _base_query(community: str | None, module: str | None):
    stmt = (
        select(Lesson, Module, Classroom, Community)
        .join(Module, Lesson.module_id == Module.id)
        .join(Classroom, Module.classroom_id == Classroom.id)
        .join(Community, Classroom.community_id == Community.id)
    )
    if community:
        stmt = stmt.where(
            (Community.slug == community) | (Community.title.ilike(f"%{community}%"))
        )
    if module:
        stmt = stmt.where(Module.title.ilike(f"%{module}%"))
    return stmt


def keyword_search(
    session: Session,
    query: str,
    community: str | None = None,
    module: str | None = None,
    limit: int = 25,
) -> list[SearchHit]:
    like = f"%{query}%"
    stmt = _base_query(community, module).where(
        (Lesson.title.ilike(like)) | (Lesson.body_text.ilike(like))
    ).limit(limit)

    hits: list[SearchHit] = []
    for lesson, mod, _classroom, comm in session.execute(stmt):
        score = 100.0 if query.lower() in (lesson.title or "").lower() else 75.0
        hits.append(
            SearchHit(
                lesson_id=lesson.id,
                title=lesson.title,
                url=lesson.url,
                community=comm.title,
                module=mod.title,
                score=score,
                snippet=_snippet(lesson.body_text, query),
            )
        )
    return hits


def fuzzy_search(
    session: Session,
    query: str,
    community: str | None = None,
    module: str | None = None,
    limit: int = 25,
    threshold: float = 55.0,
) -> list[SearchHit]:
    stmt = _base_query(community, module)
    scored: list[SearchHit] = []
    for lesson, mod, _classroom, comm in session.execute(stmt):
        title = lesson.title or ""
        body = lesson.body_text or ""
        q = query.lower()
        score = max(
            fuzz.partial_ratio(q, title.lower()),
            fuzz.partial_ratio(q, body.lower()) * 0.95,
        )
        if score >= threshold:
            scored.append(
                SearchHit(
                    lesson_id=lesson.id,
                    title=title,
                    url=lesson.url,
                    community=comm.title,
                    module=mod.title,
                    score=float(score),
                    snippet=_snippet(body, query),
                )
            )
    scored.sort(key=lambda h: h.score, reverse=True)
    return scored[:limit]
