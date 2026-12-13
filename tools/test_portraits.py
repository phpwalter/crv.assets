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


@pytest.mark.parametrize("filename", [
    "Welles.png",                     # only one part
    "Welles.Orson [best].png",        # unknown tag
    "Welles.Orson [1700].png",        # year out of range
    "Welles.Orson2.png",              # digits in a name
    "Offerman.George.Esq.png",        # not on the suffix list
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
