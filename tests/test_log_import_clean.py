"""log_import_clean: the per-column cleaning rules of the one-time INC 3 log backfill
(`docs/superpowers/specs/2026-12-11-inc3-log-backfill-mapping.md`). Synthetic values only."""
from __future__ import annotations

import pytest

from backend import log_import_clean as lc

CHOICE = {"type": "choice", "options": [
    {"id": "rfi", "label": "RFI"}, {"id": "acd", "label": "ACD"},
    {"id": "info", "label": "INFO"}, {"id": "old", "label": "NMA", "retired": True}]}


def ok(clean, raw, column=None):
    got = lc.clean(clean, raw, column or {})
    assert got.problem is None, got
    return got.value


def bad(clean, raw, column=None):
    got = lc.clean(clean, raw, column or {})
    assert got.value is None and got.problem, got
    return got.problem


def test_choice_matches_an_option_label_case_insensitively():
    assert ok("choice", " rfi ", CHOICE) == "rfi"
    assert ok("choice", "Info", CHOICE) == "info"
    assert bad("choice", "NMA", CHOICE) == "no_option"  # retired options never match
    assert bad("choice", "RFI?", CHOICE) == "no_option"


@pytest.mark.parametrize("raw,want", [("12", 12), ("7.5", 7.5), (" 003 ", 3)])
def test_number_plain_numbers_only(raw, want):
    assert ok("number", raw) == want


@pytest.mark.parametrize("raw", ["12a", "#12", "12, 13", "-3", "TBD"])
def test_number_anything_else_is_listed(raw):
    assert bad("number", raw) == "not_a_number"


@pytest.mark.parametrize("raw,want", [("Y", True), ("yes", True), ("N", False), ("No ", False)])
def test_yes_no(raw, want):
    assert ok("yes_no", raw) is want


def test_yes_no_anything_else_is_listed():
    assert bad("yes_no", "maybe") == "not_yes_no"


def test_notes_as_written_line_breaks_kept():
    assert ok("notes", "  first\nsecond  ") == "first\nsecond"


def test_detail_ref_line_breaks_become_separators():
    assert ok("detail_ref", "6/S7.236\n 12/S7.001 \n\n17F/S.206") == "6/S7.236; 12/S7.001; 17F/S.206"


def test_seq_items_spaced_and_all_capitalized():
    assert ok("seq", "1,2 ,3") == "1, 2, 3"
    assert ok("seq", "all") == "All"
    assert ok("seq", "3-5, ALL, ?") == "3-5, All, ?"


def test_drawing_impact_answers_unified():
    assert ok("drawing_impact", "yes") == "Yes"
    assert ok("drawing_impact", "YES.") == "Yes"
    assert ok("drawing_impact", "drawing") == "Drawing"
    assert ok("drawing_impact", "written nma") == "Written NMA"


def test_drawing_impact_refs_markers_pdf_suffixes_and_duplicates():
    raw = ("BB Studio: S7.236-3_261015.pdf\nStudio: A8.52.01_261015-2 (1).pdf; BB: S7.236-3."
           "\nS9.100.pdf\nyes")
    assert ok("drawing_impact", raw) == "S7.236-3; A8.52.01; S9.100; Yes"


def test_drawing_impact_notes_are_written_and_named():
    got = lc.clean("drawing_impact", "S7.1\nsee sketch from EOR", {})
    assert got.value == "S7.1; see sketch from EOR"
    assert got.notes == ["see sketch from EOR"]


def test_blank_is_no_value_and_unknown_cleaning_refused():
    assert lc.clean("text", "   ", {}).value is None
    assert lc.clean("text", "   ", {}).problem is None
    with pytest.raises(ValueError):
        lc.clean("nope", "x", {})


def test_types():
    assert lc.TYPES["yes_no"] == ("yesno",)
    assert "text" in lc.TYPES["detail_ref"]
