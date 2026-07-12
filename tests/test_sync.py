from skool_archiver.database import Database
from skool_archiver.models import (
    AttachmentItem,
    ClassroomRef,
    CommunityRef,
    MediaItem,
    ModuleRef,
    ParsedLesson,
)
from skool_archiver.sync import (
    LessonOutcome,
    SyncEngine,
    SyncStats,
    compute_lesson_hash,
)


def _lesson(**overrides) -> ParsedLesson:
    data = dict(
        external_id="l1",
        title="Building sales funnels",
        url="https://x/l1",
        body_text="funnels",
    )
    data.update(overrides)
    return ParsedLesson(**data)


def test_hash_is_stable_and_order_independent():
    a = _lesson(tags=["a", "b"], external_links=["x", "y"])
    b = _lesson(tags=["b", "a"], external_links=["y", "x"])
    assert compute_lesson_hash(a) == compute_lesson_hash(b)


def test_hash_changes_with_body():
    assert compute_lesson_hash(_lesson(body_text="one")) != compute_lesson_hash(
        _lesson(body_text="two")
    )


def _setup(engine: SyncEngine):
    community = engine.upsert_community(
        CommunityRef(slug="g", title="G", url="https://x/g")
    )
    classroom = engine.upsert_classroom(
        community, ClassroomRef(external_id="c1", title="C", url="https://x/c1")
    )
    module = engine.upsert_module(classroom, ModuleRef(external_id="m1", title="M"))
    return module


def test_lesson_new_then_unchanged_then_updated(database: Database):
    with database.session() as session:
        engine = SyncEngine(session)
        module = _setup(engine)
        stats = SyncStats()

        _, outcome = engine.upsert_lesson(module, _lesson(), stats)
        assert outcome is LessonOutcome.NEW
        assert stats.lessons_new == 1

        _, outcome = engine.upsert_lesson(module, _lesson(), stats)
        assert outcome is LessonOutcome.UNCHANGED
        assert stats.lessons_unchanged == 1

        _, outcome = engine.upsert_lesson(module, _lesson(body_text="changed"), stats)
        assert outcome is LessonOutcome.UPDATED
        assert stats.lessons_updated == 1


def test_attachment_reconcile_preserves_download_state(database: Database):
    with database.session() as session:
        engine = SyncEngine(session)
        module = _setup(engine)
        stats = SyncStats()

        lesson, _ = engine.upsert_lesson(
            module,
            _lesson(attachments=[AttachmentItem(filename="a.pdf", source_url="https://x/a.pdf")]),
            stats,
        )
        # Simulate a completed download.
        attachment = lesson.attachments[0]
        attachment.downloaded = True
        attachment.local_path = "/tmp/a.pdf"
        session.flush()

        # Re-sync with a content change but same attachment: state preserved.
        lesson, outcome = engine.upsert_lesson(
            module,
            _lesson(
                body_text="new body",
                attachments=[AttachmentItem(filename="a.pdf", source_url="https://x/a.pdf")],
            ),
            stats,
        )
        assert outcome is LessonOutcome.UPDATED
        assert lesson.attachments[0].downloaded is True
        assert lesson.attachments[0].local_path == "/tmp/a.pdf"


def test_media_replaced_on_update(database: Database):
    with database.session() as session:
        engine = SyncEngine(session)
        module = _setup(engine)
        stats = SyncStats()
        lesson, _ = engine.upsert_lesson(
            module,
            _lesson(media=[MediaItem(provider="youtube", embed_url="https://yt/1")]),
            stats,
        )
        assert len(lesson.media) == 1
        lesson, _ = engine.upsert_lesson(
            module,
            _lesson(body_text="x", media=[MediaItem(provider="vimeo", embed_url="https://v/2")]),
            stats,
        )
        assert len(lesson.media) == 1
        assert lesson.media[0].provider == "vimeo"
