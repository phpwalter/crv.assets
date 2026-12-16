"""Tests for imdb_links.py's matching rules (no network): uv run --with requests --with pytest pytest tools/"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from imdb_links import Candidate, classify, year  # noqa: E402

KRAMER = Candidate("Q11880745", "Mandel Kramer", "nm0469608", 1916, 1989, ["actor", "television actor"])


def test_years_pick_the_one_candidate_that_agrees():
    other = Candidate("Q1", "Mandel Kramer", "nm0000001", 1970, None, ["actor"])
    r = classify(1916, None, [KRAMER, other])
    assert r.status == "confident" and r.chosen.qid == "Q11880745"
    assert classify(1917, 1988, [KRAMER]).status == "confident"           # within a year


def test_years_that_disagree_or_tie_go_to_review():
    assert classify(1930, None, [KRAMER]).status == "review"
    twin = Candidate("Q2", "Mandel Kramer", "nm0000002", 1916, None, ["actor"])
    assert classify(1916, None, [KRAMER, twin]).status == "review"


def test_name_only_needs_one_candidate_who_fits_radio_and_the_era():
    assert classify(None, None, [KRAMER]).status == "confident"
    assert classify(None, None, [KRAMER, Candidate("Q3", "Mandel Kramer", "nm3", 1950, None, ["actor"])]).status == "review"
    assert classify(None, None, [Candidate("Q4", "X", "nm4", 1910, None, ["basketball player"])]).status == "review"
    assert classify(None, None, [Candidate("Q5", "X", "nm5", 1990, None, ["actor"])]).status == "review"
    assert classify(None, None, [Candidate("Q6", "X", "nm6", None, None, ["actor"])]).status == "review"


def test_no_candidates_and_duplicates():
    assert classify(None, None, []).status == "none"
    assert len(classify(None, None, [KRAMER, KRAMER]).candidates) == 1


def test_year_reads_dates_in_any_form():
    assert year("1916-03-12") == 1916 and year("1916-03-12T00:00:00Z") == 1916 and year(None) is None
