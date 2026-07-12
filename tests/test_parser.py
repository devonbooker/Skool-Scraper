import json

from skool_archiver.parser import (
    extract_next_data,
    parse_communities,
    parse_lesson,
)

BASE_URL = "https://www.skool.com"


def _page(next_data: dict, body_html: str = "") -> str:
    script = json.dumps(next_data)
    return (
        "<html><head>"
        f"<script id='__NEXT_DATA__' type='application/json'>{script}</script>"
        f"</head><body>{body_html}</body></html>"
    )


def test_extract_next_data_missing():
    assert extract_next_data("<html><body>hi</body></html>") == {}


def test_parse_communities_dedupes_and_filters():
    next_data = {
        "props": {
            "pageProps": {
                "memberships": [
                    {"slug": "growth", "name": "Growth Lab", "membersCount": 100},
                    {"slug": "growth", "name": "Growth Lab", "membersCount": 100},
                    {"slug": "sales", "name": "Sales Pros", "logoUrl": "x"},
                    # Not a community: no group-like markers.
                    {"slug": "random", "name": "Random node"},
                ]
            }
        }
    }
    communities = parse_communities(_page(next_data), BASE_URL)
    slugs = {c.slug for c in communities}
    assert slugs == {"growth", "sales"}
    growth = next(c for c in communities if c.slug == "growth")
    assert growth.url == "https://www.skool.com/growth"


def test_parse_lesson_extracts_metadata_and_content():
    next_data = {
        "props": {
            "pageProps": {
                "lesson": {
                    "id": "lesson-42",
                    "title": "Funnel Basics",
                    "contentHtml": "<p>hi</p>",
                    "author": {"name": "Jane Doe"},
                    "createdAt": "2024-01-15T10:00:00Z",
                    "tags": ["marketing", "funnels"],
                }
            }
        }
    }
    body = (
        "<main><div class='LessonContent'>"
        "<p>Learn about <a href='https://example.com/guide'>funnels</a>.</p>"
        "<a href='https://cdn.example.com/worksheet.pdf' download>Worksheet</a>"
        "<iframe src='https://www.youtube.com/embed/abc123' title='Intro'></iframe>"
        "</div></main>"
    )
    lesson_url = "https://www.skool.com/g/classroom/x?md=lesson-42"
    lesson = parse_lesson(_page(next_data, body), lesson_url, BASE_URL)

    assert lesson.external_id == "lesson-42"
    assert lesson.title == "Funnel Basics"
    assert lesson.author == "Jane Doe"
    assert lesson.publish_date is not None
    assert "marketing" in lesson.tags
    assert "funnels" in lesson.body_text.lower()

    # Attachment detected via download attr + pdf extension.
    assert any(a.filename == "Worksheet" or "worksheet" in a.source_url for a in lesson.attachments)
    # External link captured, in-app links skipped.
    assert "https://example.com/guide" in lesson.external_links
    # YouTube embed recognised.
    assert any(m.provider == "youtube" for m in lesson.media)


def test_parse_lesson_falls_back_to_dom_title():
    body = "<main><h1>DOM Title</h1><article>Body text here.</article></main>"
    lesson = parse_lesson(_page({}, body), "https://www.skool.com/x", BASE_URL)
    assert lesson.title == "DOM Title"
    assert "Body text" in (lesson.body_text or "")
