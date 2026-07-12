from pathlib import Path

from skool_archiver.database import Database
from skool_archiver.export import export_html, export_json, export_markdown
from skool_archiver.search import fuzzy_search, keyword_search


def test_keyword_search_finds_lesson(database: Database, seeded):
    with database.session() as session:
        hits = keyword_search(session, "marketing")
        assert len(hits) == 1
        assert hits[0].title == "Building sales funnels"
        assert hits[0].community == "Growth Lab"


def test_keyword_search_community_filter(database: Database, seeded):
    with database.session() as session:
        assert keyword_search(session, "funnels", community="growth")
        assert not keyword_search(session, "funnels", community="nonexistent")


def test_fuzzy_search_tolerates_typos(database: Database, seeded):
    with database.session() as session:
        hits = fuzzy_search(session, "marketng")  # missing 'i'
        assert hits
        assert hits[0].score > 0


def test_export_json(database: Database, seeded, tmp_path: Path):
    with database.session() as session:
        path = export_json(session, tmp_path)
    assert path.exists()
    content = path.read_text(encoding="utf-8")
    assert "Growth Lab" in content
    assert "Building sales funnels" in content


def test_export_markdown(database: Database, seeded, tmp_path: Path):
    with database.session() as session:
        out = export_markdown(session, tmp_path)
    md_files = list(out.rglob("*.md"))
    assert md_files
    assert any("Building sales funnels" in f.read_text(encoding="utf-8") for f in md_files)


def test_export_html(database: Database, seeded, tmp_path: Path):
    with database.session() as session:
        path = export_html(session, tmp_path)
    assert path.exists()
    assert "<html" in path.read_text(encoding="utf-8").lower()
