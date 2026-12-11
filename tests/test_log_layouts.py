"""Log layouts (backend/log_layouts.py): the one definition of a log format (headers, team and
team-or-server columns, preset, name match, override rule)."""
from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from backend import inc3_log
from backend import internal_columns as ic
from backend import log_layouts as LL

ROOT = Path(__file__).resolve().parent.parent
CASES = json.loads((ROOT / "tests" / "data" / "log_layout_cases.json").read_text("utf-8"))
INC3 = LL.LAYOUTS["inc3-log"]
CRITICAL = next(h for h in INC3.headers if h.endswith("(Y/N)"))


def test_inc3_headers_single_source():
    assert inc3_log.COLUMNS is INC3.headers
    holders = [p.name for p in (ROOT / "backend").glob("*.py")
               if "Schuff" in p.read_text("utf-8")]
    assert holders == ["log_layouts.py"]


def test_preset_columns_validate():
    cols = LL.preset_columns(INC3)
    assert cols and len({ic.fold_name(c["name"]) for c in cols}) == len(cols)
    for c in cols:
        body = {"name": c["name"], "type": c["type"], "scope": "view", "viewId": "v1",
                "options": c["options"] or None}
        n = ic.check_new_column(body)
        assert n["name"] == c["name"] and c["type"] in ic.AVAILABLE_TYPES
        assert c["type"] != "person"
        assert all("id" not in o for o in c["options"])
    by_name = {c["name"]: c for c in cols}
    assert by_name["Hot RFIs"]["type"] == "text"
    assert by_name["Addl Notes"]["type"] == "notes"
    assert [o["label"] for o in by_name["INFO/NMA/ACD/RFI"]["options"]] == [
        "INFO", "NMA", "ACD", "RFI"]
    assert by_name["NYA status"]["type"] == "choice"
    assert by_name[CRITICAL.removesuffix("(Y/N)").rstrip()]["type"] == "yesno"


def test_preset_names_match_layout_headers():
    names = [c["name"] for c in LL.preset_columns(INC3)]
    mapped = [h for h in INC3.headers if h in INC3.team or h in INC3.overridable]
    assert set(INC3.team) | set(INC3.overridable) <= set(INC3.headers)
    # header order, then the extras
    assert names[:len(mapped)] == [LL._preset_name(h) for h in mapped]
    for extra in INC3.extra:
        assert extra["name"] in names
        assert not any(LL._matches(h, extra["name"]) for h in INC3.headers)


def test_project_layouts_default_and_unknown(caplog):
    assert LL.project_layouts(None) == [INC3]
    assert LL.project_layouts([]) == []
    with caplog.at_level(logging.WARNING):
        assert LL.project_layouts(["nope", "inc3-log"]) == [INC3]
    assert "nope" in caplog.text
    assert LL.project_layouts("inc3-log") == []


def _c(key, name):
    return {"key": f"nya:{key}", "name": name}


def test_match_log_columns():
    got = LL.match_log_columns(INC3, [
        _c("hot", "  hot   rfis "), _c("crit", CRITICAL.removesuffix(" (Y/N)")),
        _c("st", "NYA status"), _c("engr", "Engr"), _c("desc", "Description")])
    assert got["mapping"]["Hot RFIs"] == {"key": "nya:hot"}
    assert got["mapping"][CRITICAL] == {"key": "nya:crit"}
    assert got["mapping"]["Engr"] == {"key": "nya:engr"}
    assert "Description" not in got["mapping"]  # server-only header: never mapped
    assert got["notInLayout"] == ["NYA status", "Description"]
    two = LL.match_log_columns(INC3, [_c("a", CRITICAL), _c("b", CRITICAL[:-6])])
    assert two["mapping"][CRITICAL] == {"ambiguous": [CRITICAL, CRITICAL[:-6]]}
    assert two["notInLayout"] == []
    assert LL.match_log_columns(INC3, []) == {"mapping": {}, "notInLayout": []}


def test_engr_matches_engineer_assigned():
    """The project's "Engineer assigned" Person column fills the log's Engr (RFI and submittal
    logs); next to an "Engr" column it is ambiguous, never a silent pick."""
    for layout in (INC3, LL.LAYOUTS["inc3-submittals"]):
        got = LL.match_log_columns(layout, [_c("ea", " engineer  ASSIGNED ")])
        assert got["mapping"]["Engr"] == {"key": "nya:ea"}
        assert got["notInLayout"] == []
    both = LL.match_log_columns(INC3, [_c("old", "Engr"), _c("ea", "Engineer assigned")])
    assert both["mapping"]["Engr"] == {"ambiguous": ["Engr", "Engineer assigned"]}
    other = LL.match_log_columns(INC3, [_c("x", "Engineer")])
    assert "Engr" not in other["mapping"] and other["notInLayout"] == ["Engineer"]


@pytest.mark.parametrize("case", CASES["cases"], ids=[c["name"] for c in CASES["cases"]])
def test_merge_team_value_cases(case):
    layout = LL.LAYOUTS[CASES["layout"]]
    assert LL.merge_team_value(case["header"], layout, case["team"],
                               case["server"]) == case["expect"]


# ====================================================================== Submittals log (Task 13)

SUBMITTAL_HEADERS = (
    "Submittal No.", "Spec No.", "version", "Priority", "Description", "Rec'd",
    "Due (+21 business days)", "Due (ACC)", "Returned", "Days Held", "Approval Response", "Addl Notes",
    "Bluebeam Studio", "Engr", "Drawing/ Spec Impact", "INFO/NMA/ ACD",
)


def _previous_release_project_layouts(config_value):
    """`project_layouts` as on release/next2 (before item kinds): what a rollback or a slot
    swap overlap reads from the stored `log_layouts` value."""
    ids = ("inc3-log",) if config_value is None else config_value
    if not isinstance(ids, (list, tuple)):
        return []
    return [i for i in ids if i == "inc3-log"]


def test_submittal_log_headers_and_kind():
    sub = LL.LAYOUTS["inc3-submittals"]
    assert sub.headers == SUBMITTAL_HEADERS and len(sub.headers) == 16
    assert (sub.item_kind, INC3.item_kind) == ("submittal", "rfi")
    assert sub.name == "Submittals log"
    # neither uses `log_review_days`: the submittal due date is the NYA review time
    assert sub.review_days_default is None and INC3.review_days_default is None
    # the NYA columns are the team's, matched by name
    assert set(sub.team) == {"Addl Notes", "Bluebeam Studio", "Engr", "Drawing/ Spec Impact",
                             "INFO/NMA/ ACD"}
    cols = LL.preset_columns(sub)
    assert [c["name"] for c in cols] == ["Addl Notes", "Bluebeam Studio", "Engr",
                                         "Drawing/ Spec Impact", "INFO/NMA/ ACD"]
    for c in cols:
        ic.check_new_column({"name": c["name"], "type": c["type"], "scope": "view",
                             "viewId": "v1", "options": c["options"] or None})


def test_view_layouts_by_kind():
    both = ["inc3-log", "inc3-submittals"]
    assert [x.id for x in LL.view_layouts(both, "rfi")] == ["inc3-log"]
    assert [x.id for x in LL.view_layouts(both, "submittal")] == ["inc3-submittals"]
    # absent setting: the INC 3 log for RFI views, nothing for other kinds
    assert [x.id for x in LL.view_layouts(None, "rfi")] == ["inc3-log"]
    assert LL.view_layouts(None, "submittal") == []
    assert [x.id for x in LL.layouts_of_kind("submittal")] == ["inc3-submittals"]
    assert [x.id for x in LL.layouts_of_kind("rfi")] == ["inc3-log"]


def test_replace_kind_ids_keeps_the_other_kind():
    assert LL.replace_kind_ids(["inc3-log"], "submittal", ["inc3-submittals"]) == \
        ["inc3-log", "inc3-submittals"]
    assert LL.replace_kind_ids(["inc3-log", "inc3-submittals"], "rfi", []) == \
        ["inc3-submittals"]
    assert LL.replace_kind_ids(["inc3-submittals", "inc3-log"], "rfi", ["inc3-log"]) == \
        ["inc3-log", "inc3-submittals"]


def test_review_days_values():
    assert LL.review_days(None, "inc3-submittals") == 21
    assert LL.review_days({}, "inc3-submittals") == 21
    assert LL.review_days({"inc3-submittals": 14}, "inc3-submittals") == 14
    assert LL.review_days("bad", "inc3-submittals") == 21
    assert LL.review_days({"inc3-submittals": 0}, "inc3-submittals") == 21


def test_both_kinds_stored_list_still_reads_in_the_previous_release():
    stored = LL.replace_kind_ids(["inc3-log"], "submittal", ["inc3-submittals"])
    assert isinstance(stored, list)
    assert _previous_release_project_layouts(stored) == ["inc3-log"]


def test_submittal_log_header():
    """The due column counts business days: "Due (+N business days)" (N = the project's NYA
    review time; the export writes the rows' `meta.reviewBusinessDays`)."""
    headers = LL.LAYOUTS["inc3-submittals"].headers
    assert "Due (+21 business days)" in headers
    assert not any(h.startswith("Due (+") and h.endswith(" days)")
                   and "business" not in h for h in headers)


def test_detail_ref_is_reference_detail_in_the_app():
    from backend import log_layouts as LL

    names = [c["name"] for c in LL.preset_columns(LL.INC3_LOG)]
    assert "Reference detail" in names and "Detail Ref" not in names
    assert "SSK#" not in names  # the project's Files column, never a preset
    cols = [{"key": "nya:rd", "name": "Reference detail", "type": "text"},
            {"key": "nya:ssk", "name": "SSK#", "type": "files"}]
    m = LL.match_log_columns(LL.INC3_LOG, cols)["mapping"]
    assert m["Detail Ref"] == {"key": "nya:rd"} and m["SSK#"] == {"key": "nya:ssk"}
    # a Text column named SSK# is not the sketches column
    m = LL.match_log_columns(LL.INC3_LOG, [{"key": "nya:t", "name": "SSK#", "type": "text"}])
    assert "SSK#" not in m["mapping"]
