"""Tests for tools/character_portraits.py: name matching and inbox discovery (no API needed)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from character_portraits import inboxes, key, match  # noqa: E402

CHARS = [
    {"character_id": 98, "name": "Captain Bart Friday"},
    {"character_id": 99, "name": "Skip Turner"},
    {"character_id": 276, "name": "Dr. Julian English"},
    {"character_id": 277, "name": "Judith English"},
]


def test_key_ignores_case_underscores_and_punctuation():
    assert key("Skip_Turner") == "skip turner"
    assert key("Dr. Julian  English") == "dr julian english"
    assert key("O'Houlihan") == "ohoulihan"


def test_exact_names_match():
    assert match("Captain Bart Friday", CHARS)[0]["character_id"] == 98
    assert match("Skip_Turner", CHARS)[0]["character_id"] == 99
    assert match("dr julian english", CHARS)[0]["character_id"] == 276


def test_unknown_and_partial_names_go_to_review_with_suggestions():
    who, near = match("Bart Friday", CHARS)
    assert who is None and [c["character_id"] for c in near] == [98]
    who, near = match("English", CHARS)
    assert who is None and {c["character_id"] for c in near} == {276, 277}
    assert match("Nobody", CHARS) == (None, [])


def test_inboxes_finds_shows_with_pngs(tmp_path):
    a = tmp_path / "shows/adventure/adventures-by-morse/characters/_inbox"
    a.mkdir(parents=True)
    (a / "Skip_Turner.png").write_bytes(b"x")
    empty = tmp_path / "shows/mystery/the-shadow/characters/_inbox"
    empty.mkdir(parents=True)
    assert inboxes(tmp_path) == [("adventures-by-morse", a)]
    assert inboxes(tmp_path, "the-shadow") == []
