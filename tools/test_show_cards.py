"""Tests for show_cards.py: run with  uv run --with pillow --with pytest pytest tools/"""
import hashlib
import sys
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import show_cards as sc  # noqa: E402


def img(path: Path, w: int, h: int, color=(120, 30, 30)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (w, h), color).save(path)
    return path


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_shape_decides_the_kind():
    assert sc.kind_of(2114, 744) == "card-mobile"
    assert sc.kind_of(1057, 372) == "card-mobile"
    assert sc.kind_of(1408, 1117) == "card"
    assert sc.kind_of(800, 1200) == "card-vertical"
    assert sc.kind_of(864, 1152) == "card-vertical"
    assert sc.kind_of(0, 0) is None


def test_new_cards_take_their_names_unaltered_and_replace_the_old(tmp_path):
    show = tmp_path / "shows" / "adventure" / "counterspy"
    old = img(show / "counterspy-card.webp", 1400, 1120, (0, 0, 0))
    new_card = img(show / "card.png", 1408, 1117)
    new_mobile = img(show / "card2.png", 2114, 744)
    before = {"card": sha(new_card), "mobile": sha(new_mobile)}

    p = sc.plan(tmp_path)
    assert sorted(m.dst.name for m in p.moves) == ["counterspy-card-mobile.png", "counterspy-card.png"]
    assert [o.name for o in next(m for m in p.moves if m.kind == "card").replaces] == ["counterspy-card.webp"]
    sc.apply(p)

    assert not old.exists() and not new_card.exists() and not new_mobile.exists()
    assert sha(show / "counterspy-card.png") == before["card"]          # same bytes: renamed only
    assert sha(show / "counterspy-card-mobile.png") == before["mobile"]


def test_same_name_is_overwritten_and_dry_run_changes_nothing(tmp_path):
    show = tmp_path / "shows" / "anthology" / "lux"
    img(show / "lux-card-mobile.png", 2114, 744, (0, 0, 0))
    src = img(show / "card2.png", 2114, 744)
    want = sha(src)
    p = sc.plan(tmp_path)
    assert [m.dst.name for m in p.moves] == ["lux-card-mobile.png"]
    assert src.exists()                                                # planning alone changes nothing
    sc.apply(p)
    assert not src.exists() and sha(show / "lux-card-mobile.png") == want


def test_two_of_a_kind_are_left_alone_and_a_tall_image_is_a_vertical_card(tmp_path):
    show = tmp_path / "shows" / "comedy" / "goon-show"
    img(show / "card.png", 1408, 1117)
    img(show / "card1.png", 1400, 1120)
    img(show / "card3.png", 864, 1152)
    p = sc.plan(tmp_path)
    assert [(m.src.name, m.dst.name) for m in p.moves] == [("card3.png", "goon-show-card-vertical.png")]
    assert sorted(f.name for f, _ in p.review) == ["card.png", "card1.png"]


def test_one_show_only_and_feature_json_and_small_notes(tmp_path):
    abm = tmp_path / "shows" / "adventure" / "adventures-by-morse"
    img(abm / "adventures-by-morse-card-mobile.png", 2114, 744)
    (abm / "feature").mkdir()
    (abm / "feature" / "feature.json").write_text('{"hero": {"file": "../adventures-by-morse-card-mobile.png"}}')
    img(abm / "card2.webp", 1057, 372)
    img(tmp_path / "shows" / "anthology" / "lux" / "card.png", 1408, 1117)

    p = sc.plan(tmp_path, show="adventures-by-morse")
    assert [m.slug for m in p.moves] == ["adventures-by-morse"]
    notes = " ".join(p.moves[0].notes)
    assert "smaller than the usual 2114" in notes
    assert "feature/feature.json names adventures-by-morse-card-mobile.png" in notes
