"""Pure Text -> Person conversion rules (backend/person_convert.py; people-directory Task 5b)."""
import random
from datetime import datetime, timezone

import pytest

from backend import person_convert as pc

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)

AG = {"id": "a" * 12, "kind": "staff", "name": "Ada Green", "initials": "AG", "status": "active"}
AZ = {"id": "b" * 12, "kind": "staff", "name": "Al Zed", "initials": "AZ", "status": "active"}
ES = {"id": "c" * 12, "kind": "staff", "name": "Eleanor Siow", "initials": "ES",
      "status": "active"}
JB = {"id": "d" * 12, "kind": "staff", "name": "Jo Brown", "initials": "JBR",
      "initialsHistory": ["JB"], "status": "inactive"}
PEOPLE = [AG, AZ, ES, JB]
VIEWS = {"inc-2": {"id": "inc-2", "name": "INC 2", "created_at": T0},
         "inc-3": {"id": "inc-3", "name": "INC 3", "created_at": T0},
         "inc-4": {"id": "inc-4", "name": "INC 4", "created_at": T0}}


def col(cid, name="Engr", type_="text", view="inc-2", archived=None, created=None):
    return {"id": cid, "name": name, "type": type_, "itemKind": "rfi",
            "scope": "view" if view else "project", "viewId": view,
            "viewCreatedAt": T0 if view else None, "archivedAt": archived,
            "createdAt": created or T0, "options": []}


E2, E3 = col("engr", view="inc-2"), col("engr-2", view="inc-3")


def val(column, item, text, version=1):
    return {"columnId": column, "itemId": item, "value": text, "version": version}


def test_plan_conversion_merges_equal_lists():
    plan = pc.plan_person_conversion(
        [E2, E3], [val("engr", "r1", "AG, AZ"), val("engr-2", "r1", "ag,az"),
                   val("engr", "r2", "ES")], PEOPLE, VIEWS)
    assert plan["items"]["r1"]["result"] == "matched"
    assert plan["items"]["r1"]["ids"] == [AG["id"], AZ["id"]]
    assert plan["items"]["r2"]["ids"] == [ES["id"]]
    assert plan["counts"]["matched"] == 2
    assert [t["viewName"] for t in plan["items"]["r1"]["texts"]] == ["INC 2", "INC 3"]


def test_plan_conversion_cross_column_conflict():
    plan = pc.plan_person_conversion(
        [E2, E3], [val("engr", "r1", "ES"), val("engr-2", "r1", "JB")], PEOPLE, VIEWS)
    row = plan["items"]["r1"]
    assert row["result"] == "conflicting" and "ids" not in row
    assert [(t["viewName"], t["text"]) for t in row["texts"]] == [("INC 2", "ES"),
                                                                    ("INC 3", "JB")]
    assert plan["counts"]["conflicting"] == 1


def test_plan_conversion_lead_order_matters():
    plan = pc.plan_person_conversion(
        [E2, E3], [val("engr", "r1", "AG, AZ"), val("engr-2", "r1", "AZ, AG")], PEOPLE, VIEWS)
    assert plan["items"]["r1"]["result"] == "conflicting"


def test_plan_conversion_team_cells():
    plan = pc.plan_person_conversion(
        [E2], [val("engr", "r1", "AG, AZ"), val("engr", "r2", "JB w/ XQ"),
               val("engr", "r3", "XQ"), val("engr", "r4", "  ")], PEOPLE, VIEWS)
    assert plan["items"]["r1"]["ids"] == [AG["id"], AZ["id"]]
    r2 = plan["items"]["r2"]
    assert r2["result"] == "unmatched" and "ids" not in r2
    assert r2["failedParts"] == [{"text": "XQ", "result": "unmatched", "viewName": "INC 2"}]
    assert plan["items"]["r4"]["result"] == "empty"
    assert plan["unmatchedTexts"] == [{"text": "XQ", "count": 2, "looksLikeInitials": True}]
    assert plan["counts"] == {"matched": 1, "matchedInactive": 0, "unmatched": 2,
                              "ambiguous": 0, "conflicting": 0, "tooMany": 0, "empty": 1}


def test_plan_conversion_one_failing_text_fails_the_rfi():
    plan = pc.plan_person_conversion(
        [E2, E3], [val("engr", "r1", "ES"), val("engr-2", "r1", "Nobody Known")], PEOPLE,
        VIEWS)
    assert plan["items"]["r1"]["result"] == "unmatched"
    assert plan["unmatchedTexts"][0]["looksLikeInitials"] is False


def test_plan_conversion_ambiguous_and_too_many():
    twin = {**ES, "id": "e" * 12, "initials": "ES2", "initialsHistory": ["ES"]}
    plan = pc.plan_person_conversion(
        [E2], [val("engr", "r1", "ES"), val("engr", "r2", "A, B, C, D, E, F, G, H, I")],
        [*PEOPLE, twin], VIEWS)
    assert plan["items"]["r1"]["result"] == "ambiguous"
    assert plan["items"]["r2"]["result"] == "too_many"
    assert plan["counts"]["ambiguous"] == 1 and plan["counts"]["tooMany"] == 1


def test_plan_conversion_old_initials_and_inactive_counted():
    plan = pc.plan_person_conversion([E2], [val("engr", "r1", "JB")], PEOPLE, VIEWS)
    assert plan["items"]["r1"]["ids"] == [JB["id"]]
    assert plan["counts"]["matchedInactive"] == 1


def test_values_hash_has_no_view_id():
    rows = [val("engr", f"r{i}", "ES", version=i % 3 + 1) for i in range(20)]
    shuffled = rows[:]
    random.Random(1).shuffle(shuffled)
    h = pc.values_hash(rows)
    assert pc.values_hash(shuffled) == h
    assert pc.values_hash([{**r, "viewId": "x", "value": "other"} for r in rows]) == h
    bumped = [*rows[:-1], {**rows[-1], "version": rows[-1]["version"] + 1}]
    assert pc.values_hash(bumped) != h
    assert pc.values_hash(rows[:-1]) != h


def test_check_sources_complete_set_and_order():
    proj = col("engr-p", view=None)
    cols = [E2, E3, col("engr-3", view="inc-4"), col("x", name="Other", view=None)]
    with pytest.raises(pc.ConversionRefused) as e:
        pc.check_sources(cols, ["engr", "engr-2"], VIEWS)
    assert e.value.code == "same_name_column_left_out"
    assert e.value.detail["columns"] == [{"name": "Engr", "type": "text",
                                          "viewName": "INC 4"}]
    assert [c["id"] for c in pc.check_sources(cols, ["engr-3", "engr", "engr-2"], VIEWS)] == \
        ["engr", "engr-2", "engr-3"]
    assert [c["id"] for c in pc.check_sources([proj], ["engr-p"], VIEWS)] == ["engr-p"]


def test_check_sources_left_out_other_type_and_archived_ignored():
    cols = [E2, col("engr-c", type_="choice", view="inc-3"),
            col("engr-old", view="inc-4", archived=T0)]
    with pytest.raises(pc.ConversionRefused) as e:
        pc.check_sources(cols, ["engr"], VIEWS)
    assert e.value.detail["columns"] == [{"name": "Engr", "type": "choice",
                                          "viewName": "INC 3"}]


def test_check_sources_refusals():
    cols = [E2, col("n", type_="number", view="inc-3", name="Engr2"),
            col("o", name="Owner", view="inc-3"), col("old", view="inc-4", archived=T0)]
    for ids, code in ((["n"], "not_text_column"), (["old"], "not_text_column"),
                      (["engr", "o"], "names_differ"), ([], "bad_sources"),
                      (["engr", "engr"], "bad_sources")):
        with pytest.raises(pc.ConversionRefused) as e:
            pc.check_sources(cols, ids, VIEWS)
        assert e.value.code == code, ids
    with pytest.raises(KeyError):
        pc.check_sources(cols, ["nope"], VIEWS)


def test_view_columns_with_inserts_after_first_source_key():
    new = {"id": "engr-4", "name": "Engr", "type": "person"}
    cols = [{"key": "title", "enabled": True}, {"key": "nya:engr", "enabled": False},
            {"key": "nya:other", "enabled": True}]
    out = pc.view_columns_with(cols, {"nya:engr", "nya:engr-2"}, new)
    assert [c["key"] for c in out] == ["title", "nya:engr", "nya:engr-4", "nya:other"]
    assert out[2]["enabled"] is False and out[2]["type"] == "nya-person"
    assert pc.view_columns_with([{"key": "title"}], {"nya:engr"}, new) is None
    assert pc.view_columns_with(out, {"nya:engr"}, new) is None


def test_summary_audit_caps_and_lists_by_number():
    values = [val("engr", f"r{i}", "XQ" + "x" * 300) for i in range(pc.AUDIT_LIST_MAX + 3)]
    values += [val("engr", "c1", "ES"), val("engr-2", "c1", "AG")]
    plan = pc.plan_person_conversion([E2, E3], values, PEOPLE, VIEWS)
    numbers = {f"r{i}": f"RFI {i}" for i in range(600)} | {"c1": "RFI C"}
    detail = pc.summary_audit(plan, [E2, E3], VIEWS, {"id": "engr-4", "name": "Engr"}, numbers)
    assert len(detail["unmatched"]) == pc.AUDIT_LIST_MAX and detail["unmatchedMore"] == 3
    assert len(detail["unmatched"][0]["text"]) <= pc.AUDIT_TEXT_MAX + 1
    assert detail["conflicting"] == [{"rfiNumber": "RFI C", "texts": [
        {"viewName": "INC 2", "text": "ES"}, {"viewName": "INC 3", "text": "AG"}]}]
    assert pc.converted_from(detail) == [{"column": "engr", "view": "inc-2"},
                                         {"column": "engr-2", "view": "inc-3"}]
    assert detail["to"] == "engr-4"
