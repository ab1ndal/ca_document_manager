"""Task 2: generic tag parser, proven against the legacy classifier suite."""
import pytest

from backend import classify as C
from backend.conditions import tags as T
from tests import test_classify as TC

INC = T.TagSet(id="inc", name="Increment", word="INC", values_from=1, values_to=6,
               misspellings=("Increment", "I NC", "LNC", "1NC", "|NC", "INK", "IMC", "ICN", "NC"))
WP = T.TagSet(id="wp", name="Work package", word="WP", values_from=1, values_to=20, misspellings=())

INC_JSON = {"id": "inc", "name": "Increment", "word": "INC", "values": {"from": 1, "to": 6},
            "misspellings": ["Increment", "I NC", "LNC", "1NC", "|NC", "INK", "IMC", "ICN", "NC"]}


def _values(text, tagset=INC) -> set[int]:
    out: set[int] = set()
    for f in T.find(text, tagset):
        out |= f.values
    return out


def _kinds(text, tagset=INC) -> set[str]:
    return {f.kind for f in T.find(text, tagset)}


# --------------------------------------------------------------------------- classifier suite

def _param_texts(test_fn) -> list[str]:
    """First argument of every parametrize case of a test in tests/test_classify.py."""
    [mark] = [m for m in test_fn.pytestmark if m.name == "parametrize"]
    return [case if isinstance(case, str) else case[0] for case in mark.args[1]]


# Every text the classifier suite feeds to text_evidence: its parametrize tables plus the literal
# strings of its non-parametrized tests.
CLASSIFY_TEXTS = sorted(set(
    list(TC.TYPOS)
    + [f"{t} - Some title" for t in TC.TYPOS]
    + _param_texts(TC.test_exact_kind)
    + _param_texts(TC.test_typo_kind)
    + _param_texts(TC.test_multi_increment_tags)
    + _param_texts(TC.test_joiner_accepts_any_prefix)
    + _param_texts(TC.test_inc_dot_and_underscore_are_typo)
    + _param_texts(TC.test_dash_ranges_are_inclusive)
    + _param_texts(TC.test_negatives)
    + _param_texts(TC.test_written_out_tag_forms)
    + _param_texts(TC.test_written_out_negatives)
    + ["Acme Inc. 3-inch sleeve", "INC. 3", "vendor_INC3_revA.pdf", "INC.3.1",  # company suffix / filename
       "INC 3, 4th floor", "INC2-5",                                           # pinned list behaviour
       "INC2 - WP 17-20 - #7 TOW", "Coordinate with INC3 slab edge.",          # evidence fields
       "INC 3/4 - Beam", "see INC2 and NC5, 3/4/2026"]                          # signature fixture texts
))

_KIND = {"exact": "clean", "typo": "misspelled"}


@pytest.mark.parametrize("text", CLASSIFY_TEXTS)
def test_classify_suite_through_generic_parser(text):
    legacy = [(ev.raw, ev.incs, _KIND[ev.kind]) for ev in C.text_evidence(text, "title")]
    assert [(f.raw, f.values, f.kind) for f in T.find(text, INC)] == legacy


def test_classify_suite_is_not_empty():
    assert len(CLASSIFY_TEXTS) > 80


def test_none_and_empty_text():
    assert T.find(None, INC) == []
    assert T.find("", INC) == []


def test_digit_inside_repeated_misspelling_is_not_a_value():
    # Deliberate difference from classify (which also reads the '1' of '1NC' as INC 1).
    assert C.text_evidence("INC2/1NC3", "title")[0].incs == frozenset({1, 2, 3})
    [f] = T.find("INC2/1NC3", INC)
    assert f.values == frozenset({2, 3}) and f.kind == "misspelled"
    assert _values("INC2/1NC-3") == {2, 3}


# --------------------------------------------------------------------------- spec examples

@pytest.mark.parametrize("text,values,kind", [
    ("INC2 - WP 17-20", {2}, "clean"),
    ("INC 3/4", {3, 4}, "clean"),
    ("INC 3 and 4", {3, 4}, "clean"),
    ("NC3", {3}, "misspelled"),
    ("INC2/INC.3", {2, 3}, "misspelled"),
    ("INC 3, 4th floor", {3, 4}, "clean"),
    ("INC2-5", {2, 3, 4, 5}, "clean"),
    ("INC 4-2", {2, 3, 4}, "clean"),
    ("INC2-4/6", {2, 3, 4, 6}, "clean"),
    ("INC2/INC #3", {2, 3}, "clean"),
    ("INC2/NC3", {2, 3}, "misspelled"),
    ("INC.3", {3}, "misspelled"),
    ("INC_3", {3}, "misspelled"),
])
def test_spec_examples(text, values, kind):
    assert _values(text) == values
    assert _kinds(text) == {kind}


@pytest.mark.parametrize("text", [
    "INC 3/4/2026 minutes", "Refer to sheet S-NC3.1", "INC 7", "INC10", "Acme Inc. 3-inch",
    "vendor_INC3_revA.pdf", "zinc 3", "Lvl2/INC3", "https://x.com/INC3/a.pdf", "INC.3.1",
])
def test_spec_negatives(text):
    assert T.find(text, INC) == []


_KIND_OF = {"exact": "clean", "typo": "misspelled"}


@pytest.mark.parametrize("text,values,kind", TC.WRITTEN_FORMS)
def test_written_out_forms(text, values, kind):
    assert _values(text) == values
    assert _kinds(text) == {_KIND_OF[kind]}


def test_written_out_forms_other_word():
    assert _values("WPs 12 thru 14", WP) == {12, 13, 14}
    assert _values("WP 9 - WP 11", WP) == {9, 10, 11}
    assert _values("WP 2 - 20", WP) == set(range(2, 21))


def test_finding_fields():
    [f] = T.find("INC2 - WP 17-20 - #7 TOW", INC)
    assert f == T.Finding(raw="INC2", values=frozenset({2}), kind="clean")


# --------------------------------------------------------------------------- other tag sets

def test_other_word_and_range():
    assert _values("WP 12", WP) == {12}
    assert _kinds("WP 12", WP) == {"clean"}
    assert T.find("WP 120", WP) == []
    assert T.find("WP 21", WP) == []
    assert _values("WP 17-20", WP) == {17, 18, 19, 20}
    assert _values("WP 2-12", WP) == {2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12}
    assert _values("wp9/WP 11", WP) == {9, 11}
    assert _values("WP_4", WP) == {4} and _kinds("WP_4", WP) == {"misspelled"}
    assert T.find("INC 3", WP) == []


def test_misspelling_is_escaped_and_case_insensitive():
    ts = T.TagSet(id="x", name="X", word="ZN", values_from=1, values_to=9, misspellings=("Z.N",))
    assert _values("z.n 4", ts) == {4} and _kinds("z.n 4", ts) == {"misspelled"}
    assert T.find("ZxN 4", ts) == []


# --------------------------------------------------------------------------- dropdown labels

def test_dropdown_labels_clean_only():
    found = T.find_labels(["INC 3", "NC4", "Increment 5", None, "INC 2/6"], INC)
    assert [f.values for f in found] == [frozenset({3}), frozenset({2, 6})]
    assert all(f.kind == "clean" for f in found)
    assert T.find_labels([], INC) == []


def test_findings_key_sorted_and_plain():
    found = T.find("NC5 then INC 3/2", INC)
    key = T.findings_key(found)
    assert key == [["INC 3/2", [2, 3], "clean"], ["NC5", [5], "misspelled"]]
    assert T.findings_key(list(reversed(found))) == key


# --------------------------------------------------------------------------- TagSet json

def test_tagset_from_json_roundtrip():
    ts = T.TagSet.from_json(INC_JSON)
    assert ts == INC
    assert ts.to_json() == INC_JSON
    assert T.TagSet.from_json(ts.to_json()) == ts


@pytest.mark.parametrize("bad", [
    None, [], "inc",
    {k: v for k, v in INC_JSON.items() if k != "word"},
    {**INC_JSON, "extra": 1},
    {**INC_JSON, "id": ""},
    {**INC_JSON, "id": 3},
    {**INC_JSON, "name": ""},
    {**INC_JSON, "word": ""},
    {**INC_JSON, "word": "W" * 21},
    {**INC_JSON, "word": "   "},
    {**INC_JSON, "values": {"from": 0, "to": 6}},
    {**INC_JSON, "values": {"from": 4, "to": 3}},
    {**INC_JSON, "values": {"from": 1, "to": 1000}},
    {**INC_JSON, "values": {"from": True, "to": 6}},
    {**INC_JSON, "values": {"from": "1", "to": 6}},
    {**INC_JSON, "values": {"from": 1}},
    {**INC_JSON, "values": [1, 6]},
    {**INC_JSON, "misspellings": "NC"},
    {**INC_JSON, "misspellings": ["NC", ""]},
    {**INC_JSON, "misspellings": ["NC", 3]},
])
def test_tagset_from_json_rejects_bad_shapes(bad):
    with pytest.raises(ValueError):
        T.TagSet.from_json(bad)


def test_digest_changes_with_misspellings():
    a = T.TagSet.from_json(INC_JSON)
    b = T.TagSet.from_json({**INC_JSON, "misspellings": INC_JSON["misspellings"][:-1]})
    assert a.digest() == T.TagSet.from_json(dict(INC_JSON)).digest()
    assert a.digest() != b.digest()
    assert len(a.digest()) == 40
    assert T.find("NC3", a) and not T.find("NC3", b)


# --------------------------------------------------------------------------- normalize

def test_classify_shares_normalize():
    assert C.normalize is T.normalize  # one copy (classify is deleted after the switch)

def test_normalize_remembers_only_short_texts():
    """Titles repeat across builds and are remembered; long question texts (megabytes over
    a project) are normalised without being held by the cache."""
    from backend.conditions import tags as T

    T._normalize_text.cache_clear()
    long_text = "Coordinate the slab edge \u2013 INC 3. " * 40
    assert T.normalize(long_text) == T._normalize(long_text)
    assert T._normalize_text.cache_info().currsize == 0
    assert T.normalize("INC\u20133  item") == "INC-3 item"
    assert T._normalize_text.cache_info().currsize == 1
    assert T._normalize_text.cache_info().maxsize <= 16384


def test_find_remembers_only_short_texts():
    """Tag findings of long texts (question bodies) are not held by the cache."""
    inc = T.TagSet.from_json({"id": "inc", "name": "Increment", "word": "INC",
                              "values": {"from": 1, "to": 6}, "misspellings": ["NC"]})
    T._find_cached.cache_clear()
    long_text = "Coordinate the slab edge with INC 3. " * 40
    assert len(long_text) > T.FIND_CACHE_MAX_LEN
    assert [f.values for f in T.find(long_text, inc)] == [frozenset({3})] * 40
    assert T._find_cached.cache_info().currsize == 0
    assert [f.values for f in T.find("INC 4 - Slab", inc)] == [frozenset({4})]
    assert T._find_cached.cache_info().currsize == 1


def test_parse_view_increment_moved():
    for name, n in (("INC 3", 3), ("inc3", 3), (" INC 6 ", 6), ("INC3", 3), ("inc 1", 1)):
        assert T.parse_view_increment(name) == n, name
    for name in ("INC 7", "INC 0", "INC 33", "Custom Search", "", None):
        assert T.parse_view_increment(name) is None, name
    assert C.parse_view_increment is T.parse_view_increment
    assert C.VIEW_RE is T.VIEW_RE
