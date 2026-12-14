# Run: uv run --with pillow --with pytest pytest tools/
import io

import pytest
from PIL import Image

from portraits import ImageError, ParseError, convert, parse_filename


# --- filename parsing -------------------------------------------------------
@pytest.mark.parametrize("filename, given, middle, family, suffix", [
    ("De Camp.Harris.png",              "Harris",     None,     "De Camp",       None),
    ("Offerman.George.Jr.png",          "George",     None,     "Offerman",      "Jr."),
    ("Offerman.George.martin.Jr.png",   "George",     "Martin", "Offerman",      "Jr."),
    ("Offerman.George.Martin.Jr..png",  "George",     "Martin", "Offerman",      "Jr."),
    ("Kerrigan.J.M.png",                "J",          "M",      "Kerrigan",      None),
    ("Bonham Carter.Helena.png",        "Helena",     None,     "Bonham Carter", None),
    ("Watt.Billie Lou.png",             "Billie Lou", None,     "Watt",          None),
    ("Watt.Billie.Lou.png",             "Billie",     "Lou",    "Watt",          None),
    ("O'Brien.Pat.png",                 "Pat",        None,     "O'Brien",       None),
    ("Freebairn-Smith.Thomas.png",      "Thomas",     None,     "Freebairn-Smith", None),
    ("de camp.harris.png",              "Harris",     None,     "De Camp",       None),
    ("McCarthy.Kevin.png",              "Kevin",      None,     "McCarthy",      None),
    ("Smith.John.III.png",              "John",       None,     "Smith",         "III"),
    ("Smith.John.V.png",                "John",       "V",      "Smith",         None),   # V = middle initial
])
def test_name_parts(filename, given, middle, family, suffix):
    p = parse_filename(filename)
    assert (p.given, p.middle, p.family, p.suffix) == (given, middle, family, suffix)


def test_full_name_order():
    assert parse_filename("Offerman.George.Martin.Jr.png").full_name == "George Martin Offerman Jr."


def test_tags():
    p = parse_filename("Welles.Orson [primary] [c1941] (2).png")
    assert (p.primary, p.year, p.circa, p.family) == (True, 1941, True, "Welles")
    p = parse_filename("Smith.John #312.png")
    assert (p.person_id, p.given, p.family) == (312, "John", "Smith")
    p = parse_filename("Welles.Orson [1941].png")
    assert (p.year, p.circa, p.primary) == (1941, False, False)


def test_replace_tags():
    p = parse_filename("Gregg.Virginia [replace].png")
    assert (p.replace, p.replace_id, p.primary) == (True, None, False)
    p = parse_filename("Gregg.Virginia [replace=E91BAF18] [primary].png")
    assert (p.replace, p.replace_id, p.primary) == (True, "e91baf18", True)
    p = parse_filename("Gregg.Virginia [Replace = e91baf18-5787].png")
    assert p.replace_id == "e91baf18-5787"
    assert parse_filename("Gregg.Virginia.png").replace is False


@pytest.mark.parametrize("filename", [
    "Welles.png",                     # only one part
    "Welles.Orson [best].png",        # unknown tag
    "Welles.Orson [1700].png",        # year out of range
    "Welles.Orson2.png",              # digits in a name
    "Offerman.George.Esq.png",        # not on the suffix list
    "Welles.Orson [replace=ab].png",  # image id too short
    "Welles.Orson [replace=xyz9].png",  # not an image id
])
def test_rejects(filename):
    with pytest.raises(ParseError):
        parse_filename(filename)


# --- conversion: lossless, pixel-identical ----------------------------------
def _png(tmp_path, mode, size=(320, 400), **save):
    img = Image.new(mode, size)
    px = img.load()
    for y in range(size[1]):
        for x in range(size[0]):
            if mode == "RGB":
                px[x, y] = (x % 256, y % 256, (x * y) % 256)
            elif mode == "RGBA":
                px[x, y] = (x % 256, y % 256, 90, (x + y) % 256)
            elif mode == "L":
                px[x, y] = (x + y) % 256
            elif mode == "LA":
                px[x, y] = ((x + y) % 256, x % 256)
            elif mode == "P":
                px[x, y] = (x + y) % 200
    if mode == "P":
        img.putpalette([v for i in range(256) for v in (i, 255 - i, (i * 7) % 256)])
    path = tmp_path / f"{mode}.png"
    img.save(path, "PNG", **save)
    return path, img


@pytest.mark.parametrize("mode", ["RGB", "RGBA", "L", "LA", "P"])
def test_lossless(tmp_path, mode):
    path, original = _png(tmp_path, mode)
    c = convert(path)
    back = Image.open(io.BytesIO(c.webp))
    assert back.format == "WEBP" and (c.width, c.height) == original.size
    want = original.convert("RGBA" if mode in ("RGBA", "LA") else "RGB")
    assert back.convert(want.mode).tobytes() == want.tobytes()       # every pixel identical
    thumb = Image.open(io.BytesIO(c.thumb))
    assert max(thumb.size) == 300                                     # fits 300 x 300, shape kept
    assert abs(thumb.width / thumb.height - 320 / 400) < 0.01


def test_same_png_same_checksum(tmp_path):
    path, _ = _png(tmp_path, "RGB")
    assert convert(path).sha256 == convert(path).sha256


def test_rejects_small_and_16bit_and_non_png(tmp_path):
    small, _ = _png(tmp_path, "RGB", size=(100, 100))
    with pytest.raises(ImageError):
        convert(small)
    deep = tmp_path / "deep.png"
    Image.new("I;16", (300, 300)).save(deep)
    with pytest.raises(ImageError):
        convert(deep)
    jpg = tmp_path / "photo.png"
    Image.new("RGB", (300, 300)).save(jpg, "JPEG")
    with pytest.raises(ImageError):
        convert(jpg)


# --- replacing a portrait (files only; the database is faked) -----------------
OLD_ID = "e91baf18-5787-4dba-ae46-e7231cf6939c"
EXTRA_ID = "11111111-1111-4111-8111-111111111111"


class FakeConn:
    def __init__(self, portraits, fail=False):
        self.portraits, self.fail, self.calls, self.committed = portraits, fail, [], False

    def execute(self, sql, params=()):
        self.calls.append(sql)
        rows = []
        if "find_image_by_checksum" in sql:
            rows = []
        elif "match_person" in sql:
            rows = [(225, "Virginia Gregg", "gregg-virginia", "primary name")]
        elif "person_portraits" in sql:
            rows = self.portraits
        elif "replace_person_portrait" in sql:
            if self.fail:
                raise RuntimeError("database said no")
            img = [r for r in self.portraits if str(r[0]) == str(params[1])][0]
            rows = [(img[3] or params[7], 1 if (img[3] or params[7]) else img[4])]
        return type("R", (), {"fetchone": lambda _s: rows[0] if rows else None, "fetchall": lambda _s: rows})()

    def commit(self):
        self.committed = True

    def rollback(self):
        pass


@pytest.fixture
def people(tmp_path, monkeypatch):
    import portraits as pt
    root = tmp_path / "people"
    for n in ("PEOPLE", "INBOX", "REVIEW", "DONE", "REPORTS", "REMOVED"):
        sub = {"PEOPLE": "", "INBOX": "_inbox", "REVIEW": "_review", "DONE": "_done",
               "REPORTS": "_reports", "REMOVED": "_removed"}[n]
        monkeypatch.setattr(pt, n, root / sub if sub else root)
    (root / "_inbox").mkdir(parents=True)
    folder = root / "gregg-virginia"
    folder.mkdir()
    for i in (OLD_ID, EXTRA_ID):
        (folder / f"{i}.webp").write_bytes(b"old " + i.encode())
        (folder / f"{i}.thumb.webp").write_bytes(b"old thumb " + i.encode())
    return root


PORTRAITS = [(OLD_ID, f"{OLD_ID}.webp", f"{OLD_ID}.thumb.webp", True, 1),
             (EXTRA_ID, f"{EXTRA_ID}.webp", f"{EXTRA_ID}.thumb.webp", False, 2)]


def _inbox_png(people, name):
    img = Image.new("RGB", (200, 240), (10, 20, 30))
    path = people / "_inbox" / name
    img.save(path)
    return path


def test_replace_primary(people):
    import portraits as pt
    png = _inbox_png(people, "Gregg.Virginia [replace].png")
    out = pt.process(png, FakeConn(PORTRAITS), dry=False, seen={})
    assert out.status == "replaced", out.detail
    folder = people / "gregg-virginia"
    assert (people / "_removed" / "gregg-virginia" / f"{OLD_ID}.webp").read_bytes().startswith(b"old ")
    assert (people / "_removed" / "gregg-virginia" / f"{OLD_ID}.thumb.webp").exists()
    with Image.open(folder / f"{OLD_ID}.webp") as im:          # same id, new picture
        assert im.size == (200, 240)
    assert (folder / f"{EXTRA_ID}.webp").read_bytes().startswith(b"old ")   # extra untouched
    assert not png.exists() and list((people / "_done").rglob("*.png"))


def test_replace_by_id_prefix_and_second_time(people):
    import portraits as pt
    (people / "_removed" / "gregg-virginia").mkdir(parents=True)
    (people / "_removed" / "gregg-virginia" / f"{EXTRA_ID}.webp").write_bytes(b"earlier")
    png = _inbox_png(people, "Gregg.Virginia [replace=1111].png")
    out = pt.process(png, FakeConn(PORTRAITS), dry=False, seen={})
    assert out.status == "replaced", out.detail
    removed = people / "_removed" / "gregg-virginia"
    assert (removed / f"{EXTRA_ID}.webp").read_bytes() == b"earlier"
    assert (removed / f"{EXTRA_ID} (2).webp").read_bytes().startswith(b"old ")
    assert (people / "gregg-virginia" / f"{OLD_ID}.webp").read_bytes().startswith(b"old ")


@pytest.mark.parametrize("name, portraits, reason", [
    ("Gregg.Virginia [replace=9999].png", PORTRAITS, "no portrait"),
    ("Gregg.Virginia [replace].png", [PORTRAITS[1]], "no primary"),
])
def test_replace_goes_to_review(people, name, portraits, reason):
    import portraits as pt
    png = _inbox_png(people, name)
    out = pt.process(png, FakeConn(portraits), dry=False, seen={})
    assert out.status == "review"
    assert list((people / "_review").glob("*.png"))
    assert (people / "gregg-virginia" / f"{OLD_ID}.webp").read_bytes().startswith(b"old ")


def test_replace_old_file_missing(people):
    import portraits as pt
    (people / "gregg-virginia" / f"{OLD_ID}.webp").unlink()
    out = pt.process(_inbox_png(people, "Gregg.Virginia [replace].png"), FakeConn(PORTRAITS), dry=False, seen={})
    assert out.status == "review" and "isn't in crv.assets" in out.detail


def test_replace_dry_run_changes_nothing(people):
    import portraits as pt
    png = _inbox_png(people, "Gregg.Virginia [replace].png")
    out = pt.process(png, FakeConn(PORTRAITS), dry=True, seen={})
    assert out.status == "replaced" and png.exists()
    assert not (people / "_removed").exists()


def test_replace_database_failure_puts_files_back(people):
    import portraits as pt
    png = _inbox_png(people, "Gregg.Virginia [replace].png")
    with pytest.raises(RuntimeError):
        pt.process(png, FakeConn(PORTRAITS, fail=True), dry=False, seen={})
    folder = people / "gregg-virginia"
    assert (folder / f"{OLD_ID}.webp").read_bytes().startswith(b"old ")
    assert (folder / f"{OLD_ID}.thumb.webp").read_bytes().startswith(b"old thumb")
    assert not list((people / "_removed" / "gregg-virginia").iterdir())
    assert png.exists()
