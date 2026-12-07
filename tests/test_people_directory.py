"""Pure people rules (backend/people_directory.py): kinds, statuses, initials, labels, search and
the matching of typed / imported text to directory people."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend import people_directory as pd
from backend.people_directory import PersonInputError


def _p(pid, name, initials, kind="outside_person", status="active", history=(), company=None):
    return {"id": pid, "kind": kind, "name": name, "initials": initials, "status": status,
            "initialsHistory": list(history), "company": company}


# --- kinds and input -----------------------------------------------------------------------------

def test_kinds_and_statuses():
    assert pd.KINDS == ("staff", "outside_person", "company")
    assert pd.STATUSES == ("active", "inactive", "firm_inactive", "former")
    assert pd.MAX_NAME == 200 and pd.MAX_COMPANY == 120 and pd.MAX_PEOPLE_PER_PROJECT == 2000


def test_check_person_input_refuses_staff():
    with pytest.raises(PersonInputError) as e:
        pd.check_person_input("staff", name="Eleanor Siow")
    assert e.value.code == "kind_not_allowed"


def test_check_person_input_cleans_outside_person():
    out = pd.check_person_input("outside_person", name="  Ana Zhou ", company=" HDR ",
                                email=" Ana@Example.com ", initials=" az ")
    assert out == {"kind": "outside_person", "name": "Ana Zhou", "company": "HDR",
                   "email": "ana@example.com", "initials": "AZ"}


def test_check_person_input_company_label_and_long_initials():
    out = pd.check_person_input("company", name="Schuff Steel", initials="schuff")
    assert out == {"kind": "company", "name": "Schuff Steel", "company": None, "email": None,
                   "initials": "SCHUFF"}
    assert pd.check_person_input("company", name="HDR")["initials"] is None


@pytest.mark.parametrize("kind, kwargs, code", [
    ("outside_person", {"name": ""}, "name_required"),
    ("outside_person", {"name": "   "}, "name_required"),
    ("company", {"name": None}, "name_required"),
    ("outside_person", {"name": "x" * 201}, "name_too_long"),
    ("outside_person", {"name": "Ana", "company": "c" * 121}, "company_too_long"),
    ("outside_person", {"name": "Ana", "email": "not an email"}, "bad_email"),
    ("outside_person", {"name": "Ana", "initials": "ABCDE"}, "bad_initials"),
    ("outside_person", {"name": "Ana", "initials": "SCHUFF"}, "bad_initials"),
    ("outside_person", {"name": "Ana", "initials": "A1"}, "bad_initials"),
    ("company", {"name": "HDR", "initials": "ABCDEFGHI"}, "bad_initials"),
    ("company", {"name": "HDR", "email": "a@b.com"}, "field_not_allowed"),
    ("company", {"name": "HDR", "company": "Other"}, "field_not_allowed"),
    ("member", {"name": "Ana"}, "kind_not_allowed"),
    ("staff", {"name": "Ana"}, "kind_not_allowed"),
])
def test_check_person_input_rules(kind, kwargs, code):
    with pytest.raises(PersonInputError) as e:
        pd.check_person_input(kind, **kwargs)
    assert e.value.code == code


# --- initials ------------------------------------------------------------------------------------

def test_company_label_is_default_initials():
    assert pd.default_person_initials("company", "HDR") == "HDR"
    assert pd.default_person_initials("company", "Side Plate") == "SP"
    assert pd.default_person_initials("company", "Hennebery Eddy Architects") == "HEA"
    assert pd.default_person_initials("outside_person", "Eleanor Siow") == "ES"


def test_company_label_up_to_eight_letters_is_initials():
    assert pd.default_person_initials("company", "SCHUFF") == "SCHUFF"
    assert pd.default_person_initials("company", "PACIFIC") == "PACIFIC"
    assert pd.default_person_initials("company", "AECOM-SF") == "AECOMSF"
    assert pd.default_person_initials("company", "SKANSKAUS") == "S"  # 9 letters: name rule
    assert pd.default_person_initials("company", "Pacific Steel") == "PS"
    # an outside person named with one token is never treated as a company label
    assert pd.default_person_initials("outside_person", "SCHUFF") == "S"


def test_company_label_taken_falls_back_to_name_rule():
    assert pd.pick_initials("company", "HDR", {"HDR"}, None) == "H"
    assert pd.pick_initials("company", "HDR", {"hdr", "H"}, None) == "HD"
    assert pd.pick_initials("company", "HDR", set(), None) == "HDR"


def test_check_company_initials():
    assert pd.COMPANY_MAX_INITIALS == 8
    assert pd.check_company_initials(" schuff ") == "SCHUFF"
    for bad in ("SKANSKAUS", "AB1", "", None, "A B"):
        with pytest.raises(ValueError):
            pd.check_company_initials(bad)


def test_pick_initials_typed_taken_refused():
    with pytest.raises(PersonInputError) as e:
        pd.pick_initials("outside_person", "Eleanor Siow", {"es"}, "Es")
    assert e.value.code == "initials_taken"
    assert pd.pick_initials("outside_person", "Eleanor Siow", {"ES"}, "el") == "EL"
    with pytest.raises(PersonInputError) as e:
        pd.pick_initials("outside_person", "Eleanor Siow", set(), "TOOLONG")
    assert e.value.code == "bad_initials"
    assert pd.pick_initials("company", "Schuff Steel", set(), "schuff") == "SCHUFF"


def test_pick_initials_auto_skips_reserved():
    assert pd.pick_initials("outside_person", "Eleanor Siow", {"ES", "ESI"}, None) == "ESIO"
    assert pd.pick_initials("outside_person", "Eleanor Siow", set(), "") == "ES"


def test_pick_initials_no_letters_requires_typed():
    with pytest.raises(PersonInputError) as e:
        pd.pick_initials("outside_person", "123", set(), None)
    assert e.value.code == "initials_required"


def test_default_firm_initials_uses_given_and_surname():
    assert pd.default_firm_initials("Eleanor", "Siow", "Siow, Eleanor") == "ES"
    assert pd.default_firm_initials("Eleanor", "Siow", "Eleanor Siow (NYA)") == "ES"
    assert pd.default_firm_initials("", "", "Ana Zhou") == "AZ"
    assert pd.default_firm_initials("Ana", "", "Ana Zhou") == "AZ"
    assert pd.default_firm_initials("", "", "") == ""


def test_pick_firm_initials_skips_taken():
    assert pd.pick_firm_initials("Eleanor", "Siow", "Siow, Eleanor", {"ES"}, None) == "ESI"
    assert pd.pick_firm_initials("Eleanor", "Siow", "x", set(), None) == "ES"
    assert pd.pick_firm_initials("Eleanor", "Siow", "x", {"ES"}, "ELS") == "ELS"
    with pytest.raises(PersonInputError) as e:
        pd.pick_firm_initials("Eleanor", "Siow", "x", {"ELS"}, "els")
    assert e.value.code == "initials_taken"
    with pytest.raises(PersonInputError) as e:
        pd.pick_firm_initials("Eleanor", "Siow", "x", set(), "SCHUFF")  # firm initials are 1-4
    assert e.value.code == "bad_initials"
    with pytest.raises(PersonInputError) as e:
        pd.pick_firm_initials("", "", "", set(), None)
    assert e.value.code == "initials_required"


# --- names, statuses, labels ---------------------------------------------------------------------

def test_firm_name_never_email():
    assert pd.firm_name({"nameOverride": "Former employee 12", "displayName": "Ana Zhou"}) == \
        "Former employee 12"
    assert pd.firm_name({"displayName": " Ana Zhou ", "givenName": "A", "surname": "Z"}) == "Ana Zhou"
    assert pd.firm_name({"givenName": "Ana", "surname": "Zhou"}) == "Ana Zhou"
    assert pd.firm_name({"givenName": "Ana"}) == "Ana"
    assert pd.firm_name({"upn": "ana@nya.com", "email": "ana@nya.com"}) == ""
    assert pd.firm_name({"display_name": "Ana Zhou"}) == "Ana Zhou"  # stored-row keys too


def test_status_precedence_left_over_firm_inactive_over_project():
    assert pd.status_of(None, "active") == "active"
    assert pd.status_of("2026-12-01", "active") == "inactive"
    assert pd.status_of("2026-12-01", "inactive") == "firm_inactive"
    assert pd.status_of(None, "inactive") == "firm_inactive"
    assert pd.status_of("2026-12-01", "left") == "former"
    assert pd.status_of(None, None) == "active"  # outside people / companies have no firm status


def test_status_former_wins():
    assert pd.status_of("2026-12-01", "left") == "former"


def test_display_suffix():
    assert pd.display_suffix("active") == ""
    assert pd.display_suffix("inactive") == " (inactive)"
    assert pd.display_suffix("firm_inactive") == " (inactive)"
    assert pd.display_suffix("former") == " (left NYA)"


def test_person_label_never_shows_email():
    assert pd.person_label(_p("a", "Eleanor Siow", "ES")) == "Eleanor Siow (ES)"
    assert pd.person_label(_p("b", "HDR", "HDR", kind="company")) == "HDR"
    assert pd.person_label(_p("c", "Hennebery Eddy", "HBW", kind="company")) == "Hennebery Eddy (HBW)"
    staff = {"id": "d", "kind": "staff", "name": "", "initials": "", "email": "x@nya.com",
             "memberEmail": "x@nya.com", "upn": "x@nya.com"}
    assert pd.person_label(staff) == "Invited member"
    staff2 = {"id": "e", "kind": "staff", "displayName": "Ana Zhou", "initials": "AZ",
              "email": "ana@nya.com"}
    assert pd.person_label(staff2) == "Ana Zhou (AZ)"
    assert pd.person_label({"id": "f", "kind": "outside_person", "name": "Jay Bell",
                            "initials": None}) == "Jay Bell"
    assert "@" not in pd.person_label({"id": "g", "kind": "outside_person", "name": "",
                                       "email": "a@b.com"})


@pytest.mark.parametrize("status, allow, expected", [
    ("active", False, None), ("active", True, None),
    ("inactive", False, "person_inactive"), ("inactive", True, None),
    ("firm_inactive", False, "person_inactive"), ("firm_inactive", True, None),
    ("former", False, "person_former"), ("former", True, None),
])
@pytest.mark.parametrize("named", [True, False])
def test_assignable_matrix(status, allow, expected, named):
    p = {"id": "a", "kind": "staff", "name": "Ana Zhou" if named else "", "status": status}
    if not named:
        expected = "person_unnamed"
    assert pd.assignable(p, allow_inactive=allow) == expected


def test_search_key_folds_accents_and_case():
    p = _p("a", "José  Núñez", "JN", company="Ébano Co")
    key = pd.search_key(p)
    assert "jose nunez" in key and "jn" in key and "ebano co" in key
    assert pd.search_key({"name": "STRASSE", "initials": None}) == pd.search_key(
        {"name": "straße", "initials": None})


def test_sort_key_status_then_kind_then_name():
    people = [
        _p("1", "zed", "Z", kind="company"),
        _p("2", "Bob", "B", status="former", kind="staff"),
        _p("3", "amy", "A", kind="outside_person"),
        _p("4", "Cat", "C", kind="staff"),
        _p("5", "abe", "AB", kind="staff", status="inactive"),
        _p("6", "Ann", "AN", kind="staff"),
    ]
    assert [p["id"] for p in sorted(people, key=pd.sort_key)] == ["6", "4", "3", "1", "5", "2"]


# --- matching text to people ---------------------------------------------------------------------

PEOPLE = [
    _p("es", "Eleanor Siow", "ES", kind="staff", history=["EL"]),
    _p("az", "Ana Zhou", "AZ", kind="staff"),
    _p("ag", "Ana Garcia", "AG", kind="staff"),
    _p("am", "Amir Moss", "AM", kind="staff"),
    _p("yh", "Yu Han", "YH", kind="staff"),
    _p("cb", "Cy Brown", "CB", kind="staff"),
    _p("sj", "Sam Jones", "SJ", kind="staff"),
    _p("jb", "Jay Bell", "JB", kind="staff", status="inactive"),
    _p("hdr", "HDR", "HDR", kind="company"),
    _p("sch", "SCHUFF", "SCHUFF", kind="company"),
    _p("smj", "Smith & Jones", "SAJ", kind="company"),
    _p("jsm", "J. Smith", "JSM", kind="outside_person"),
    _p("tw1", "Tom Wu", "TW", kind="outside_person"),
    _p("tw2", "Tom Wu", "TWU", kind="outside_person"),
]


@pytest.mark.parametrize("text, expected", [
    ("ES", ("es", "initials")),
    ("es ", ("es", "initials")),
    ("EL", ("es", "initials")),            # an old reservation still names the same person
    ("Eleanor Siow", ("es", "name")),
    ("  eleanor   SIOW ", ("es", "name")),
    ("Éleanor Siow", ("es", "name")),
    ("Tom Wu", (None, "ambiguous")),
    ("TWU", ("tw2", "initials")),
    ("Nobody", (None, "unmatched")),
    ("", (None, "empty")),
    ("   ", (None, "empty")),
    (None, (None, "empty")),
    ("JB", ("jb", "initials")),            # status is the caller's business
])
def test_match_person_text(text, expected):
    assert pd.match_person_text(PEOPLE, text) == expected


def test_match_person_text_two_people_one_initials_is_ambiguous():
    people = [_p("a", "Ann One", "AO"), _p("b", "Al Other", "AX", history=["AO"])]
    assert pd.match_person_text(people, "AO") == (None, "ambiguous")


@pytest.mark.parametrize("cell, ids", [
    ("AG, AZ", ["ag", "az"]),
    ("AM, HDR", ["am", "hdr"]),
    ("YH. AM", ["yh", "am"]),
    ("YH.AM", ["yh", "am"]),
    ("CB, YH, HDR, SCHUFF", ["cb", "yh", "hdr", "sch"]),
    ("JB w/ ES", ["jb", "es"]),
    ("jb W/ es", ["jb", "es"]),
    ("SJ/CB", ["sj", "cb"]),
    ("SJ + CB", ["sj", "cb"]),
    ("SJ; CB", ["sj", "cb"]),
    ("SJ & CB", ["sj", "cb"]),
    ("SJ and CB", ["sj", "cb"]),
    ("AG, AG", ["ag"]),
    ("AG,", ["ag"]),
    ("J. Smith", ["jsm"]),
    ("Smith & Jones", ["smj"]),
    ("Eleanor Siow, Ana Zhou", ["es", "az"]),
])
def test_match_person_cell_real_log_shapes(cell, ids):
    m = pd.match_person_cell(PEOPLE, cell)
    assert m.result == "matched", m
    assert m.ids == ids


def test_match_person_cell_unmatched_names_the_part():
    m = pd.match_person_cell(PEOPLE, "JB w/ XQ")
    assert m.ids is None and m.result == "unmatched"
    assert m.parts == [("JB", "initials"), ("XQ", "unmatched")]


def test_match_person_cell_ambiguous_part():
    m = pd.match_person_cell(PEOPLE, "ES, Tom Wu")
    assert m.ids is None and m.result == "ambiguous"
    assert ("Tom Wu", "ambiguous") in m.parts


def test_match_person_cell_unmatched_wins_over_ambiguous():
    m = pd.match_person_cell(PEOPLE, "Tom Wu, XQ")
    assert m.result == "unmatched"


def test_match_person_cell_too_many_and_empty():
    assert pd.MAX_PERSONS_PER_VALUE == 8
    m = pd.match_person_cell(PEOPLE, ", ".join(["ES"] * 9))
    assert m.ids is None and m.result == "too_many"
    for empty in ("", "  ", None, " , ; "):
        m = pd.match_person_cell(PEOPLE, empty)
        assert m.ids is None and m.result == "empty"


def test_match_person_cell_whole_match_reports_one_part():
    m = pd.match_person_cell(PEOPLE, "Eleanor Siow")
    assert m.ids == ["es"] and m.parts == [("Eleanor Siow", "name")]


# --- parity with frontend/src/lib/people.js (tests/data/people_label_cases.json) -----------------

_PARITY = json.loads((Path(__file__).parent / "data" / "people_label_cases.json")
                     .read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", _PARITY["labels"], ids=lambda c: c["person"]["id"])
def test_parity_person_label(case):
    assert pd.person_label(case["person"]) == case["label"]


@pytest.mark.parametrize("case", _PARITY["suffixes"], ids=lambda c: c["status"])
def test_parity_display_suffix(case):
    assert pd.display_suffix(case["status"]) == case["suffix"]


@pytest.mark.parametrize("case", _PARITY["searchKeys"], ids=lambda c: c["key"] or "blank")
def test_parity_search_key(case):
    assert pd.search_key(case["person"]) == case["key"]


def test_parity_sort_order():
    order = _PARITY["sortOrder"]
    assert [p["id"] for p in sorted(order["people"], key=pd.sort_key)] == order["ids"]


@pytest.mark.parametrize("case", _PARITY["assignable"])
def test_parity_assignable(case):
    assert pd.assignable(case["person"], allow_inactive=case["allowInactive"]) == case["code"]
