"""Shared pytest fixtures."""

from __future__ import annotations

import pytest

from skool_archiver.database import Database
from skool_archiver.models import (
    ClassroomRef,
    CommunityRef,
    ModuleRef,
    ParsedLesson,
)
from skool_archiver.sync import SyncEngine, SyncStats


@pytest.fixture()
def database() -> Database:
    db = Database("sqlite:///:memory:")
    db.create_all()
    return db


@pytest.fixture()
def seeded(database: Database):
    """Seed one community/classroom/module/lesson and return handy ids."""
    with database.session() as session:
        engine = SyncEngine(session)
        community = engine.upsert_community(
            CommunityRef(slug="growth", title="Growth Lab", url="https://x/growth")
        )
        classroom = engine.upsert_classroom(
            community, ClassroomRef(external_id="c1", title="Marketing 101", url="https://x/c1")
        )
        module = engine.upsert_module(
            classroom, ModuleRef(external_id="m1", title="Funnels", position=0)
        )
        stats = SyncStats()
        engine.upsert_lesson(
            module,
            ParsedLesson(
                external_id="l1",
                title="Building sales funnels",
                url="https://x/l1",
                body_text="Everything about marketing funnels and sales.",
            ),
            stats,
        )
        return {
            "community_id": community.id,
            "classroom_id": classroom.id,
            "module_id": module.id,
        }
