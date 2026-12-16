# Tests for episode_images.py:  uv run --with pillow --with requests --with pytest pytest tools/
import io
from pathlib import Path

import pytest
from PIL import Image

import episode_images as ei


def png(path: Path, size=(40, 15), color=(10, 20, 30), mode="RGB"):
    im = Image.new(mode, size, color)
    im.putpixel((3, 4), (250, 1, 2) if mode == "RGB" else (250, 1, 2, 128))
    im.save(path, "PNG")
    return path


def test_episode_numbers():
    assert ei.episode_number(Path("0045.png")) == 45
    assert ei.episode_number(Path("595.png")) == 595
    assert ei.episode_number(Path("1399.PNG")) == 1399
    assert ei.episode_number(Path("promp.txt")) is None
    assert ei.episode_number(Path("45a.png")) is None


def test_lossless_and_unaltered(tmp_path):
    for mode, color in (("RGB", (10, 20, 30)), ("RGBA", (10, 20, 30, 200))):
        p = png(tmp_path / f"0001-{mode}.png", mode=mode, color=color)
        c = ei.to_lossless_webp(p)
        assert (c.width, c.height) == (40, 15)
        with Image.open(io.BytesIO(c.webp)) as back, Image.open(p) as orig:
            assert back.format == "WEBP"
            assert back.convert(orig.mode).tobytes() == orig.tobytes()


def test_not_png(tmp_path):
    p = tmp_path / "0002.png"
    Image.new("RGB", (4, 4)).save(p, "JPEG")
    with pytest.raises(ei.ConvertError):
        ei.to_lossless_webp(p)


def test_only_and_captions():
    assert ei.parse_only("1-3,7") == {1, 2, 3, 7}
    assert ei.parse_only(None) == set()
    assert ei.caption_for("The Horla", 44, "CBS Radio Mystery Theater") == "Illustration for “The Horla”, CBS Radio Mystery Theater episode 44"
    assert ei.caption_for("unknown", 12, "Boston Blackie") == "Illustration for Boston Blackie episode 12"


class FakeResponse:
    def __init__(self, status, body, headers=None):
        self.status_code, self._body, self.headers, self.text = status, body, headers or {}, ""

    def json(self):
        return self._body


class FakeSession:
    """Stands in for the API: episodes 44-46 exist, 46 already has an image."""

    def __init__(self):
        self.headers, self.uploads = {}, []

    def get(self, url, timeout=None):
        if url.endswith("/shows/test-show"):
            return FakeResponse(200, {"data": {"title": "Test Show"}})
        if "detail=full" in url:
            return FakeResponse(200, {"data": [{"episode_id": 146, "images": [{"image_id": "x"}]}, {"episode_id": 144, "images": None}], "meta": {"next_offset": None}})
        return FakeResponse(200, {"data": [{"id": 100 + n, "episode_number": n, "title": f"Ep {n}"} for n in (44, 45, 46)], "meta": {"next_offset": None}})

    def post(self, url, files=None, data=None, timeout=None):
        self.uploads.append((url, data))
        return FakeResponse(201, {"data": {"path": "shows/x/test-show/episodes/u.webp", "bytes": len(files["image"][1])}})


def test_run_uploads_only_new_episodes(tmp_path, monkeypatch):
    src = tmp_path / "art"
    src.mkdir()
    for n in ("0044", "45", "0046", "0047"):
        png(src / f"{n}.png")
    (src / "promp.txt").write_text("prompt")
    fake = FakeSession()
    monkeypatch.setattr(ei, "REPORTS", tmp_path / "_reports")
    real_api = ei.Api
    monkeypatch.setattr(ei, "Api", lambda url, key: real_api(url, key, fake))
    monkeypatch.setenv("CRV_API_KEY", "crv_TEST0000_x")
    assert ei.main(["--show", "test-show", "--from", str(src), "--workers", "1"]) == 0
    uploaded = sorted(u for u, _ in fake.uploads)
    assert uploaded == ["http://localhost:8081/v1/episodes/144/images", "http://localhost:8081/v1/episodes/145/images"]
    assert fake.uploads[0][1]["caption"].startswith("Illustration for “Ep 44”")
    report = next((tmp_path / "_reports").iterdir()).read_text(encoding="utf-8")
    assert "0046.png: episode 46 already has an image" in report
    assert "0047.png: no episode 47 in test-show" in report
    assert "promp.txt" not in report        # not a PNG: ignored

