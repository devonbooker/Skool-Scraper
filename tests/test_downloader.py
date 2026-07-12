import asyncio
from pathlib import Path

from skool_archiver.downloader import Downloader, safe_segment


def test_safe_segment_sanitizes():
    assert safe_segment("Marketing 101: Funnels!") == "Marketing 101_ Funnels"
    assert safe_segment("../../etc/passwd") == "etc_passwd" or "/" not in safe_segment(
        "../../etc/passwd"
    )
    assert safe_segment("") == "untitled"


def test_target_dir_layout(tmp_path: Path):
    downloader = Downloader(request_context=None, download_root=tmp_path)  # type: ignore[arg-type]
    target = downloader.target_dir("Community A", "Classroom B", "Lesson C")
    assert target == tmp_path / "Community A" / "Classroom B" / "Lesson C"


class _FakeResponse:
    def __init__(self, data: bytes, ok: bool = True, status: int = 200):
        self._data = data
        self.ok = ok
        self.status = status

    async def body(self) -> bytes:
        return self._data


class _FakeRequestContext:
    def __init__(self, data: bytes):
        self._data = data
        self.calls = 0

    async def get(self, url: str):
        self.calls += 1
        return _FakeResponse(self._data)


def test_download_writes_and_dedupes(tmp_path: Path):
    fake = _FakeRequestContext(b"hello world")
    downloader = Downloader(fake, tmp_path)  # type: ignore[arg-type]

    async def run():
        first = await downloader.download(
            "https://x/a.txt", "a.txt", "C", "CL", "L"
        )
        assert first is not None and not first.reused
        assert Path(first.local_path).read_bytes() == b"hello world"

        # Second call with the known hash should reuse without re-fetching bytes
        # to disk redundantly (content identical).
        second = await downloader.download(
            "https://x/a.txt", "a.txt", "C", "CL", "L", known_hash=first.content_hash
        )
        assert second is not None and second.reused

    asyncio.run(run())
