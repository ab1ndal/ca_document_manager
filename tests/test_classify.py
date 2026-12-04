"""Task 1: pure classifier — token grammar, evidence, tiers, signature."""
import json
from pathlib import Path

import pytest

from backend import classify as C
from tests import fixtures as fx

FIELD_LIST = Path(__file__).resolve().parents[1] / "backend" / "userInput" / "fieldList.json"


def _options() -> dict[str, str]:
    """Increment dropdown option id -> label, read from fieldList.json (as Task 2 will)."""
    data = json.loads(FIELD_LIST.read_text(encoding="utf-8"))
    return dict(data["custom_groups"][fx.INCREMENT_ATTR]["options"])


OPTIONS = _options()


def incs(text: str) -> set[int]:
    out: set[int] = set()
    for ev in C.text_evidence(text, "title"):
        out |= ev.incs
    return out


def kinds(text: str) -> set[str]:
    return {ev.kind for ev in C.text_evidence(text, "title")}


# --------------------------------------------------------------------------- normalize

def test_normalize_dashes_and_whitespace():
    assert C.normalize("INC–3") == "INC-3"
    assert C.normalize("INC‑3") == "INC-3"
    assert C.normalize("INC−3") == "INC-3"
    assert C.normalize("INC―3") == "INC-3"
    assert C.normalize("INC   3") == "INC 3"
    assert C.normalize("a \t\n b") == "a b"
    assert C.normalize(None) == ""


# --------------------------------------------------------------------------- token grammar

TYPOS = ["NC3", "NC 3", "LNC 3", "LNC3", "lNC3", "lNC 3", "INC3", "INC 3", "ICN3", "IMC3",
         "inc-3", "INC #3", "INC–3", "INC‑3", "INC  3", "RFI-INC3", "Increment 3"]


@pytest.mark.parametrize("text", TYPOS)
def test_user_typos_match_3(text):
    assert incs(text) == {3}
    assert incs(f"{text} - Some title") == {3}


@pytest.mark.parametrize("text", ["INC3", "INC 3", "inc-3", "INC #3", "INC–3", "INC  3", "RFI-INC3"])
def test_exact_kind(text):
    assert kinds(text) == {"exact"}


@pytest.mark.parametrize("text", ["NC3", "LNC 3", "lNC3", "ICN3", "IMC3", "Increment 3", "1NC3",
                                  "|NC3", "INK3", "I NC3"])
def test_typo_kind(text):
    assert kinds(text) == {"typo"}
    assert incs(text) == {3}


@pytest.mark.parametrize("text,expected", [
    ("INC2/3", {2, 3}),
    ("INC2/INC3", {2, 3}),
    ("INC2&3", {2, 3}),
    ("INC2/3/4", {2, 3, 4}),
    ("INC 3/4", {3, 4}),
    ("INC2-3", {2, 3}),
    ("INC 3 and 4", {3, 4}),
    ("INC2 and 3", {2, 3}),
    ("INC 2, 3", {2, 3}),
])
def test_multi_increment_tags(text, expected):
    assert incs(text) == expected


@pytest.mark.parametrize("text,expected,kind", [
    ("INC2/NC3", {2, 3}, "typo"),
    ("INC2/LNC3", {2, 3}, "typo"),
    ("INC2/INC-3", {2, 3}, "exact"),
    ("INC2/INC #3", {2, 3}, "exact"),
    ("INC2/INC.3", {2, 3}, "typo"),
    ("INC2/Increment 3", {2, 3}, "typo"),
])
def test_joiner_accepts_any_prefix(text, expected, kind):
    assert incs(text) == expected
    assert kinds(text) == {kind}


@pytest.mark.parametrize("text", ["INC.3", "Inc.3", "INC_3", "inc_3"])
def test_inc_dot_and_underscore_are_typo(text):
    assert incs(text) == {3}
    assert kinds(text) == {"typo"}


def test_company_suffix_and_filename_stay_negative():
    assert C.text_evidence("Acme Inc. 3-inch sleeve", "title") == []
    assert C.text_evidence("INC. 3", "title") == []
    assert C.text_evidence("vendor_INC3_revA.pdf", "title") == []
    assert C.text_evidence("INC.3.1", "title") == []


def test_pinned_list_behaviour():
    assert incs("INC 3, 4th floor") == {3, 4}
    assert incs("INC2-5") == {2, 3, 4, 5}  # dash ranges are inclusive (user rule 2026-12-01)


@pytest.mark.parametrize("text,expected,kind", [
    ("INC 2-4", {2, 3, 4}, "exact"),
    ("INC 1-3", {1, 2, 3}, "exact"),
    ("INC2-4/6", {2, 3, 4, 6}, "exact"),
    ("INC 1/3-5", {1, 3, 4, 5}, "exact"),
    ("INC 4-2", {2, 3, 4}, "exact"),          # reversed range = same set
    ("INC 3-3", {3}, "exact"),
    ("INC 5-6", {5, 6}, "exact"),
    ("INC 3-4-2026", {3, 4}, "exact"),        # date-like tail: not a date to the grammar, still 3 and 4
    ("NC2-4", {2, 3, 4}, "typo"),              # range in a typo prefix stays typo (review)
    ("INC2-4/NC6", {2, 3, 4, 6}, "typo"),
    ("INC 2-7", {2}, "exact"),                 # ranges only within 1-6
    ("INC 2-4, 6", {2, 3, 4, 6}, "exact"),
])
def test_dash_ranges_are_inclusive(text, expected, kind):
    assert incs(text) == expected
    assert kinds(text) == {kind}


# Written-out forms (user decision 2026-12-04: all count). 'INCs' is a clean tag like 'INC';
# the spelled-out 'Increment(s)' stays a misspelling (as in the stored `inc` tag set).
WRITTEN_FORMS = [
    ("INCs 3 and 4", {3, 4}, "exact"),
    ("INCs 3, 4 and 5", {3, 4, 5}, "exact"),
    ("INCs 3, 4, and 5", {3, 4, 5}, "exact"),
    ("Increments 3 & 4", {3, 4}, "typo"),
    ("Increment 3", {3}, "typo"),
    ("INC 1 - 3", {1, 2, 3}, "exact"),
    ("INC 1 -3", {1, 2, 3}, "exact"),
    ("INC2-INC4", {2, 3, 4}, "exact"),
    ("INC 2 - INC 4", {2, 3, 4}, "exact"),
    ("INC 2 thru 4", {2, 3, 4}, "exact"),
    ("INC 2 through 4", {2, 3, 4}, "exact"),
    ("INC 2 through INC 4", {2, 3, 4}, "exact"),
    ("INC 4 thru 2", {2, 3, 4}, "exact"),
    ("INC2-NC4", {2, 3, 4}, "typo"),
    ("Increments 2 thru 4 - Beam", {2, 3, 4}, "typo"),
    ("INC 3 - 4th floor", {3}, "exact"),          # a letter after a spaced range value: no range
    ("INC 2 thru 4th", {2}, "exact"),
    ("INC 1 - 3/4/2026 minutes", {1}, "exact"),   # a date after a spaced dash is not a value
    ("INC 1 - 3.5 sheet", {1}, "exact"),
    ("INC2 - WP 17-20", {2}, "exact"),
    # dimensions after a spaced dash / thru are not increments (live false positive 2026-12-04)
    ("INC2 - 4' Diameter Pile Rebar Coverage", {2}, "exact"),   # RFI 00528
    ("INC2 - 3' Diameter Pile Rebar Coverage", {2}, "exact"),   # RFI 00494.2
    ("INC 3 - 2x4", {3}, "exact"),
    ("INC 3 - 4-inch", {3}, "exact"),
    ('INC 3 - 12" dia', {3}, "exact"),
    ('INC 2 - 3/4"', {2}, "exact"),
    ("INC 2 - 4 FT", {2}, "exact"),
    ("INC 2 - 4 ft wall", {2}, "exact"),
    ("INC 2 - 4 inches", {2}, "exact"),
    ("INC 2 - 4 mm plate", {2}, "exact"),
    ("INC 2 - 4’ wall", {2}, "exact"),
    ("INC 2 - 4′", {2}, "exact"),
    ("INC 2 - 4 ″", {2}, "exact"),
    ("INC 2 thru 4 feet", {2}, "exact"),
    ("INC 1 - 3 meeting", {1, 2, 3}, "exact"),
]


@pytest.mark.parametrize("text,expected,kind", WRITTEN_FORMS)
def test_written_out_tag_forms(text, expected, kind):
    assert incs(text) == expected
    assert kinds(text) == {kind}


@pytest.mark.parametrize("text", [
    "Acme Inc. 3-inch sleeve", "Acme Inc. 3 - 4 inch", "include 3 and 4", "income 2 thru 4",
    "incomplete 2-4", "incs. 3", "zincs 3", "per 3/4/2026", "Refer to sheet S-NC3.1",
    "INC 7 thru 9", "through 3",
])
def test_written_out_negatives(text):
    assert C.text_evidence(text, "title") == []


def test_non_range_evidence_signature_unchanged():
    # Literal pre-change values (computed before the edit); no ranges -> identical evidence.
    rfi = fx.make_rfi(rfiTypeId=fx.TYPE_INC3, title="INC 3/4 - Beam", question="see INC2 and NC5, 3/4/2026")
    ev = C.collect_evidence(rfi, fx.RFI_TYPES, OPTIONS, fx.INCREMENT_ATTR)
    assert C.evidence_signature(ev) == "92731d709e98866c"


@pytest.mark.parametrize("text", [
    "Seq 13", "RFI 004", "since 3", "concrete 3", "zinc 3 coats", "INC10", "INC 7",
    "Acme Inc. 3-inch sleeve", "Refer to sheet S-NC3.1", "https://x.com/INC3/a.pdf",
    "vendor_INC3_revA.pdf", "INC 3/4/2026 minutes", "Lvl2/INC3",
])
def test_negatives(text):
    assert C.text_evidence(text, "title") == []


def test_text_evidence_fields():
    [ev] = C.text_evidence("INC2 - WP 17-20 - #7 TOW", "title")
    assert ev == C.Evidence(source="title", raw="INC2", incs=frozenset({2}), kind="exact")
    [q] = C.text_evidence("Coordinate with INC3 slab edge.", "question")
    assert q.source == "question" and q.incs == frozenset({3})
    assert C.text_evidence(None, "question") == []


# --------------------------------------------------------------------------- type / dropdown

def test_type_evidence():
    [ev] = C.type_evidence("INC 2 - Structural RFI ")
    assert ev.source == "type" and ev.incs == frozenset({2}) and ev.kind == "exact"
    assert C.type_evidence("INC10 - X") == []
    assert C.type_evidence("ZINC3") == []
    assert C.type_evidence("Default RFI workflow") == []
    assert C.type_evidence(None) == []


def test_dropdown_multiple_values_and_unknown_id_ignored():
    attrs = [
        {"id": "187a59c9-0c02-4722-a779-14e01fce52b0", "values": ["b6670d8d-dd68-40b1-94bd-435989cc6df5"]},
        {"id": fx.INCREMENT_ATTR,
         "values": [fx.INCREMENT_OPTIONS[2], fx.INCREMENT_OPTIONS[3], "not-a-known-option-id"]},
    ]
    ev = C.dropdown_evidence(attrs, OPTIONS, fx.INCREMENT_ATTR)
    assert all(e.source == "dropdown" and e.kind == "exact" for e in ev)
    assert set().union(*(e.incs for e in ev)) == {2, 3}
    assert len(ev) == 2


def test_dropdown_empty_or_absent():
    assert C.dropdown_evidence([fx.increment_attr(None)], OPTIONS, fx.INCREMENT_ATTR) == []
    assert C.dropdown_evidence([], OPTIONS, fx.INCREMENT_ATTR) == []
    assert C.dropdown_evidence(None, OPTIONS, fx.INCREMENT_ATTR) == []


# --------------------------------------------------------------------------- tiers on real RFIs

def _cls(rfi, n):
    return C.classify(C.collect_evidence(rfi, fx.RFI_TYPES, OPTIONS, fx.INCREMENT_ATTR), n)


def test_05887_high():
    c = _cls(fx.RFI_05887, 3)
    assert c.tier == "high"
    assert c.matched_by.startswith("type")
    assert "title~NC3" in c.matched_by


def test_05891_high():
    assert _cls(fx.RFI_05891, 3).tier == "high"


def test_05819_review_for_3_high_for_2():
    c3 = _cls(fx.RFI_05819, 3)
    assert c3.tier == "review"
    assert c3.matched_by == "question"
    assert _cls(fx.RFI_05819, 2).tier == "high"


def test_00928_review_for_3():
    c = _cls(fx.RFI_00928, 3)
    assert c.tier == "review"
    assert c.matched_by == "type"
    assert "INC2" in c.reason


def test_typed_3_with_title_inc2_3_high():
    rfi = fx.make_rfi(rfiTypeId=fx.TYPE_INC3, title="INC2/3 - shared slab")
    c = _cls(rfi, 3)
    assert c.tier == "high"
    assert c.matched_by == "type, title"


def test_no_type_dropdown_with_title_inc4_review():
    rfi = fx.make_rfi(title="INC4 - Something", customAttributes=[fx.increment_attr(3)])
    assert _cls(rfi, 3).tier == "review"
    assert _cls(rfi, 4).tier == "review"


def test_no_type_dropdown_and_clean_title_agree_high():
    rfi = fx.make_rfi(title="INC 3 - Something", customAttributes=[fx.increment_attr(3)])
    c = _cls(rfi, 3)
    assert c.tier == "high"
    assert c.matched_by == "dropdown, title"


def test_type_with_disagreeing_dropdown_review():
    rfi = fx.make_rfi(rfiTypeId=fx.TYPE_INC3, customAttributes=[fx.increment_attr(4)])
    assert _cls(rfi, 3).tier == "review"
    assert _cls(rfi, 4).tier == "review"


def test_question_only_is_review():
    rfi = fx.make_rfi(question="See INC 3 drawings.")
    c = _cls(rfi, 3)
    assert c.tier == "review"
    assert c.matched_by == "question"


def test_question_cannot_promote():
    # the Increment field alone places the RFI (no mismatch); the question adds nothing
    rfi = fx.make_rfi(question="INC 3", customAttributes=[fx.increment_attr(3)])
    assert _cls(rfi, 3).tier == "high"
    q_only = fx.make_rfi(question="INC 3")
    assert _cls(q_only, 3).tier == "review"
    # a disagreeing question does not demote a typed RFI either
    typed = fx.make_rfi(rfiTypeId=fx.TYPE_INC3, question="Coordinate with INC4.")
    assert _cls(typed, 3).tier == "high"
    assert _cls(typed, 4).tier == "review"


def test_title_and_dropdown_agree_beats_question_only_increment():
    rfi = fx.make_rfi(title="INC 3 - Slab", question="Also affects INC 5 work.",
                      customAttributes=[fx.increment_attr(3)])
    assert _cls(rfi, 5) is None
    assert _cls(rfi, 3).tier == "high"


def test_type_and_clean_title_agree_beats_question_only_increment():
    rfi = fx.make_rfi(rfiTypeId=fx.TYPE_INC3, title="INC 3 - Slab", question="Coordinate with INC 5.")
    assert _cls(rfi, 5) is None
    assert _cls(rfi, 3).tier == "high"


def test_title_dropdown_disagree_question_unchanged():
    rfi = fx.make_rfi(title="INC 3 - Slab", question="See INC 5.", customAttributes=[fx.increment_attr(4)])
    assert _cls(rfi, 5).tier == "review"
    assert _cls(rfi, 3).tier == "review"
    assert _cls(rfi, 4).tier == "review"


def test_typo_title_agreement_does_not_suppress_question():
    # the question rule needs a CLEAN title tag; a typo-only title + dropdown does not govern
    rfi = fx.make_rfi(title="NC3 - Slab", question="See INC 5.", customAttributes=[fx.increment_attr(3)])
    c = _cls(rfi, 5)
    assert c is not None and c.tier == "review"
    assert _cls(rfi, 3).tier == "high"  # typo title agrees with the field: no mismatch


def test_multi_increment_title_agreement_still_lists_each():
    rfi = fx.make_rfi(title="INC 2/3 - Shared", question="See INC 5.", customAttributes=[fx.increment_attr(2)])
    assert _cls(rfi, 5) is None
    assert _cls(rfi, 2).tier == "high"
    c3 = _cls(rfi, 3)
    assert c3 is not None and c3.tier == "review"


def test_typo_only_title_included():
    # no mismatch and no exclusion -> included (weak evidence no longer means a doubt)
    rfi = fx.make_rfi(title="NC3 - Embed plate")
    c = _cls(rfi, 3)
    assert c.tier == "high"
    assert c.matched_by == "title~NC3"
    assert "typo-only title" in c.reason
    with_dropdown = fx.make_rfi(title="NC3 - Embed plate", customAttributes=[fx.increment_attr(3)])
    assert _cls(with_dropdown, 3).tier == "high"
    other = fx.make_rfi(title="NC3 - Embed plate", customAttributes=[fx.increment_attr(4)])
    assert _cls(other, 3).tier == "review" and _cls(other, 4).tier == "review"


# ---- "Only a doubt on a mismatch": the title's INC tag is one of the Increment field's values ->
# included in every increment the field lists (real-shaped: option ids in customAttributes).

def _multi(title, incs, **kw):
    return fx.make_rfi(title=title, rfiTypeId=kw.pop("rfiTypeId", fx.TYPE_DEFAULT),
                       customAttributes=[fx.increment_attr(incs)], **kw)


def test_title_in_field_includes_every_field_increment():
    rfi = _multi("INC 3 - Seq 34 - Slab edge", [3, 4])  # like 05461
    for n in (3, 4):
        c = _cls(rfi, n)
        assert c.tier == "high", n
    assert "Increment field lists INC 4" in _cls(rfi, 4).reason
    assert _cls(rfi, 5) is None
    rfi = _multi("INC3-Level 2 embeds", [3, 5])  # like 05221
    assert [_cls(rfi, n).tier for n in (3, 5)] == ["high", "high"]
    assert _cls(rfi, 4) is None


def test_title_not_in_field_stays_a_doubt():
    rfi = _multi("INC 3 - Slab", [4, 5])
    assert [_cls(rfi, n).tier for n in (3, 4, 5)] == ["review"] * 3
    assert "title names INC 3, the Increment field does not" in _cls(rfi, 3).reason
    assert "no increment in common" in _cls(rfi, 4).reason


def test_title_names_one_the_field_lacks():
    rfi = _multi("INC 2/3 - Shared plates", [2, 4])
    assert _cls(rfi, 2).tier == "high"
    assert _cls(rfi, 4).tier == "high"   # title and field share INC 2
    assert _cls(rfi, 3).tier == "review"  # the title says INC 3, the field lacks it


def test_dash_range_title_in_field():
    rfi = _multi("INC 2-4 - Shared plates", [3, 5])
    assert _cls(rfi, 3).tier == "high" and _cls(rfi, 5).tier == "high"
    assert _cls(rfi, 2).tier == "review" and _cls(rfi, 4).tier == "review"


def test_question_only_still_not_placed_when_title_agrees_with_field():
    rfi = _multi("INC 3 - Slab", [3, 4], question="Coordinate with INC 6 work.")
    assert _cls(rfi, 6) is None
    assert _cls(rfi, 4).tier == "high"


def test_field_only_and_title_only_included():
    assert _cls(_multi("Boundary bars", [3, 4]), 4).tier == "high"
    assert _cls(fx.make_rfi(title="INC 5 - Door"), 5).tier == "high"


def test_type_counts_as_the_field_when_the_field_is_empty():
    typed = fx.make_rfi(rfiTypeId=fx.TYPE_INC3, title="INC 4 - Slab")
    assert _cls(typed, 3).tier == "review" and _cls(typed, 4).tier == "review"
    # a field present: the type is checked against it like the title
    rfi = _multi("INC 3 - Slab", [3, 4], rfiTypeId=fx.TYPE_INC3)
    assert _cls(rfi, 3).tier == "high" and _cls(rfi, 4).tier == "high"
    rfi = _multi("INC 3 - Slab", [3, 4], rfiTypeId=fx.TYPE_INC2)  # type shares nothing
    assert [_cls(rfi, n).tier for n in (2, 3, 4)] == ["review"] * 3


def test_evidence_signature_unchanged_by_the_rule():
    # decisions stay fresh: the rule change does not touch the evidence signature
    assert C.CLASSIFIER_VERSION == 2


def test_not_shown():
    rfi = fx.make_rfi(title="Seq 13 - concrete 3", question="since 3")
    assert _cls(rfi, 3) is None
    assert _cls(fx.RFI_05891, 4) is None


def test_reason_is_semicolon_joined():
    c = _cls(fx.RFI_05819, 3)
    assert "; " in c.reason
    assert "INC 2" in c.reason and "INC3" in c.reason


# --------------------------------------------------------------------------- signature

def test_signature_defined_when_unclassified():
    rfi = fx.make_rfi(title="Nothing here")
    ev = C.collect_evidence(rfi, fx.RFI_TYPES, OPTIONS, fx.INCREMENT_ATTR)
    assert C.classify(ev, 3) is None
    sig = C.evidence_signature(ev)
    assert isinstance(sig, str) and len(sig) == 16
    int(sig, 16)
    # also when there is evidence for another increment only
    ev2 = C.collect_evidence(fx.RFI_05891, fx.RFI_TYPES, OPTIONS, fx.INCREMENT_ATTR)
    assert C.classify(ev2, 5) is None
    assert len(C.evidence_signature(ev2)) == 16


def test_signature_changes_with_evidence_and_version(monkeypatch):
    base = fx.make_rfi(rfiTypeId=fx.TYPE_INC3, title="INC 3 - Beam")
    ev = C.collect_evidence(base, fx.RFI_TYPES, OPTIONS, fx.INCREMENT_ATTR)
    sig = C.evidence_signature(ev)
    # deterministic and order-independent
    assert C.evidence_signature(list(reversed(ev))) == sig
    # unrelated text change keeps the signature
    same = dict(base, title="INC 3 - Column")
    assert C.evidence_signature(C.collect_evidence(same, fx.RFI_TYPES, OPTIONS, fx.INCREMENT_ATTR)) == sig
    # other-increment evidence changes it
    more = dict(base, question="see INC4")
    assert C.evidence_signature(C.collect_evidence(more, fx.RFI_TYPES, OPTIONS, fx.INCREMENT_ATTR)) != sig
    # dropdown change changes it
    dd = dict(base, customAttributes=[fx.increment_attr(3)])
    assert C.evidence_signature(C.collect_evidence(dd, fx.RFI_TYPES, OPTIONS, fx.INCREMENT_ATTR)) != sig
    # matches the documented formula
    payload = json.dumps([C.CLASSIFIER_VERSION,
                          sorted((e.source, e.raw, sorted(e.incs)) for e in ev)])
    import hashlib
    assert sig == hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]
    # version bump changes it
    assert C.CLASSIFIER_VERSION == 2
    monkeypatch.setattr(C, "CLASSIFIER_VERSION", 3)
    assert C.evidence_signature(ev) != sig


# --------------------------------------------------------------------------- views

def test_parse_view_increment():
    assert C.parse_view_increment("INC 3") == 3
    assert C.parse_view_increment("INC3") == 3
    assert C.parse_view_increment("inc 1") == 1
    assert C.parse_view_increment(" INC 6 ") == 6
    assert C.parse_view_increment("INC 7") is None
    assert C.parse_view_increment("INC 0") is None
    assert C.parse_view_increment("INC 33") is None
    assert C.parse_view_increment("Custom Search") is None
    assert C.parse_view_increment("") is None
    assert C.parse_view_increment(None) is None


def test_dropdown_reads_only_the_given_increment_field():
    attrs = [fx.increment_attr(3)]
    assert C.dropdown_evidence(attrs, OPTIONS, None) == []          # project without the field
    assert C.dropdown_evidence(attrs, OPTIONS, "another-field") == []
    assert C.dropdown_evidence(attrs, OPTIONS, fx.INCREMENT_ATTR)[0].incs == frozenset({3})
