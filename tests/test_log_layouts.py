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


@pytest.mark.parametrize("case", CASES["cases"], ids=[c["name"] for c in CASES["cases"]])
def test_merge_team_value_cases(case):
    layout = LL.LAYOUTS[CASES["layout"]]
    assert LL.merge_team_value(case["header"], layout, case["team"],
                               case["server"]) == case["expect"]
