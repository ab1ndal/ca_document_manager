"""Pure rules of NYA internal columns (backend/internal_columns.py)."""
from datetime import datetime, timezone

import pytest

from backend import internal_columns as ic
from backend.internal_columns import InvalidColumn, InvalidValue

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def col(type_="text", options=None, **kw):
    base = {"id": "c", "name": "C", "type": type_, "scope": "project", "viewId": None,
            "viewCreatedAt": None, "options": options or [], "archivedAt": None}
    base.update(kw)
    return base


def code(exc_info):
    return exc_info.value.code


CHOICE = col("choice", [{"id": "o1", "label": "Open", "retired": False},
                        {"id": "o2", "label": "Old", "retired": True}])


def test_text_folds_newlines_and_caps_500():
    assert ic.validate_value(col(), "a\r\nb\tc") == "a b c"
    assert ic.validate_value(col(), "  x  ") == "x"
    assert ic.validate_value(col(), "x" * 500) == "x" * 500
    with pytest.raises(InvalidValue) as e:
        ic.validate_value(col(), "x" * 501)
    assert code(e) == "too_long"
    with pytest.raises(InvalidValue) as e:
        ic.validate_value(col(), 3)
    assert code(e) == "bad_text"


def test_notes_keep_newlines_cap_10000():
    notes = col("notes")
    assert ic.validate_value(notes, "a\nb\n  ") == "a\nb"
    assert ic.validate_value(notes, "y" * 10_000) == "y" * 10_000
    with pytest.raises(InvalidValue) as e:
        ic.validate_value(notes, "y" * 10_001)
    assert code(e) == "too_long"


def test_empty_text_clears():
    assert ic.validate_value(col(), "") is None
    assert ic.validate_value(col(), "  \n ") is None
    assert ic.validate_value(col("notes"), "") is None


def test_date_requires_iso_calendar_date():
    d = col("date")
    for bad in ("2026-02-30", "2026-2-3", "2026-02-03T00:00", "1899-12-31", "2200-01-01", 20260101):
        with pytest.raises(InvalidValue) as e:
            ic.validate_value(d, bad)
        assert code(e) == "bad_date"
    assert ic.validate_value(d, "2026-02-28") == "2026-02-28"


def test_choice_refuses_retired_and_unknown():
    assert ic.validate_value(CHOICE, "o1") == "o1"
    with pytest.raises(InvalidValue) as e:
        ic.validate_value(CHOICE, "o2")
    assert code(e) == "retired_option"
    with pytest.raises(InvalidValue) as e:
        ic.validate_value(CHOICE, "o9")
    assert code(e) == "unknown_option"
    with pytest.raises(InvalidValue) as e:
        ic.validate_value(CHOICE, "Open")
    assert code(e) == "unknown_option"


def test_number_refuses_nan_inf_bool_and_huge():
    n = col("number")
    for bad in (True, float("nan"), float("inf"), 1e16, "3"):
        with pytest.raises(InvalidValue) as e:
            ic.validate_value(n, bad)
        assert code(e) == "bad_number"
    assert ic.validate_value(n, 3) == 3
    assert ic.validate_value(n, 2.50) == 2.5
    assert ic.validate_value(n, -1e15) == -1e15


def test_yesno_bool_only():
    y = col("yesno")
    assert ic.validate_value(y, True) is True
    assert ic.validate_value(y, False) is False
    for bad in (1, "yes", 0):
        with pytest.raises(InvalidValue) as e:
            ic.validate_value(y, bad)
        assert code(e) == "bad_yesno"


def test_null_clears_every_type():
    for t in ("text", "notes", "date", "choice", "yesno", "number"):
        assert ic.validate_value(col(t, CHOICE["options"]), None) is None


def test_name_conflict_rules():
    project = col(id="p", name="Notes", scope="project")
    inc2 = col(id="v2", name="Notes", scope="view", viewId="inc-2", viewCreatedAt=T0)
    archived = col(id="a", name="Hot", scope="project", archivedAt=T0)
    # project "Notes" vs a view "notes" in inc-2: clash both ways
    assert ic.name_conflict("notes", "view", "inc-2", [project]) is project
    assert ic.name_conflict("NOTES", "project", None, [inc2]) is inc2
    # view "Notes" in inc-2 vs view "Notes" in inc-3: no clash
    assert ic.name_conflict("Notes", "view", "inc-3", [inc2]) is None
    assert ic.name_conflict(" notes ", "view", "inc-2", [inc2]) is inc2
    # archived columns never clash
    assert ic.name_conflict("hot", "project", None, [archived]) is None
    # exclude self
    assert ic.name_conflict("Notes", "view", "inc-2", [inc2], exclude_id="v2") is None


def test_check_name_trims_and_refuses_control_chars():
    assert ic.check_name("  Hot RFIs ") == "Hot RFIs"
    for bad in ("", "   ", "a\x00b", "a\nb", "x" * 81, None, 3):
        with pytest.raises(InvalidColumn) as e:
            ic.check_name(bad)
        assert code(e) == "invalid_name"


def test_options_ids_stable_and_never_reused():
    first = ic.validate_options([{"label": "A"}, {"label": "B"}], None)
    assert [o["id"] for o in first] == ["o1", "o2"]
    assert all(o["retired"] is False for o in first)
    retired = [first[0], {**first[1], "retired": True}, {"label": "C"}]
    second = ic.validate_options(retired, first)
    assert [o["id"] for o in second] == ["o1", "o2", "o3"]
    assert second[1]["retired"] is True
    # renaming keeps the id
    renamed = ic.validate_options([{"id": "o1", "label": "A2"}, second[1], second[2]], second)
    assert renamed[0] == {"id": "o1", "label": "A2", "retired": False}
    # dropping o1 -> invalid
    with pytest.raises(InvalidColumn) as e:
        ic.validate_options([second[1], second[2]], second)
    assert code(e) == "invalid_options"
    # a retired option dropped and re-added without id never gets its id back
    third = ic.validate_options([*second, {"label": "D"}], second)
    assert third[-1]["id"] == "o4"


def test_option_labels_unique_folded():
    with pytest.raises(InvalidColumn) as e:
        ic.validate_options([{"label": "Open"}, {"label": " open "}], None)
    assert code(e) == "invalid_options"
    with pytest.raises(InvalidColumn) as e:
        ic.validate_options([{"label": ""}], None)
    assert code(e) == "invalid_options"
    with pytest.raises(InvalidColumn) as e:
        ic.validate_options([{"label": f"L{i}"} for i in range(101)], None)
    assert code(e) == "too_many_options"
    with pytest.raises(InvalidColumn) as e:
        ic.validate_options("nope", None)
    assert code(e) == "invalid_options"


def test_new_column_id_slug_and_clash():
    assert ic.new_column_id("Drawing / Spec Impact", set()) == "drawing-spec-impact"
    assert ic.new_column_id("Hot", {"hot"}) == "hot-2"
    assert ic.new_column_id("Hot", {"hot", "hot-2"}) == "hot-3"
    assert ic.new_column_id("——", set()) == "col"
    assert ic.new_column_id("——", {"col"}) == "col-2"
    long = ic.new_column_id("x" * 80, set())
    assert len(long) <= 36 and ic.ID_RE.match(long)
    assert ic.new_column_id("Café Notes", set()) == "cafe-notes"


def test_display_value_retired_and_unknown_option():
    assert ic.display_value(CHOICE, "o1") == "Open"
    assert ic.display_value(CHOICE, "o2") == "Old (retired)"
    assert ic.display_value(CHOICE, "o77") == "Unknown option"
    assert ic.display_value(col("yesno"), True) == "Yes"
    assert ic.display_value(col("yesno"), False) == "No"
    assert ic.display_value(col("number"), 3.0) == "3"
    assert ic.display_value(col("number"), 2.5) == "2.5"
    assert ic.display_value(col("date"), "2026-03-14") == "03/14/2026"
    assert ic.display_value(col(), "x") == "x"
    assert ic.display_value(col(), None) is None


def test_copy_plan_skips_clashes_and_archived():
    src_opts = [{"id": "o1", "label": "A", "retired": False},
                {"id": "o3", "label": "B", "retired": True}]
    sources = [col("choice", src_opts, id="s1", name="Status", scope="view", viewId="inc-2"),
               col(id="s2", name="Hot", scope="view", viewId="inc-2"),
               col(id="s3", name="Gone", scope="view", viewId="inc-2", archivedAt=T0),
               col(id="s4", name="status", scope="view", viewId="inc-2")]
    existing = [col(id="h", name="hot", scope="view", viewId="inc-3", viewCreatedAt=T0)]
    copies, skipped = ic.copy_plan(sources, "inc-3", existing)
    assert [c["name"] for c in copies] == ["Status"]
    assert copies[0]["options"] == src_opts and copies[0]["options"] is not src_opts
    assert copies[0] == {"name": "Status", "type": "choice", "scope": "view",
                         "viewId": "inc-3", "options": src_opts}
    # "Hot" clashes with the target view; "status" with the copy planned before it
    assert skipped == ["Hot", "status"]


def test_sort_key_choice_option_order_not_id():
    c = col("choice", [{"id": "o10", "label": "First", "retired": False},
                       {"id": "o2", "label": "Second", "retired": False},
                       {"id": "o1", "label": "Old", "retired": True}])
    vals = ["o2", None, "o1", "o10", "o99"]
    assert sorted(vals, key=lambda v: ic.sort_key(c, v)) == ["o10", "o2", "o1", "o99", None]
    assert sorted([3, None, -1, 2.5], key=lambda v: ic.sort_key(col("number"), v)) == [-1, 2.5, 3, None]
    assert sorted([False, None, True], key=lambda v: ic.sort_key(col("yesno"), v)) == [True, False, None]
    assert sorted(["b", "A", None], key=lambda v: ic.sort_key(col(), v)) == ["A", "b", None]
    assert sorted(["2026-02-01", None, "2025-12-31"],
                  key=lambda v: ic.sort_key(col("date"), v)) == ["2025-12-31", "2026-02-01", None]


def test_check_new_column_item_kind():
    body = {"name": "Hot", "type": "text", "scope": "project"}
    assert ic.check_new_column(body)["itemKind"] == "rfi"
    # submittals plan Task 10: every kind is accepted here (the route refuses a kind the
    # project has not switched on: 404 kind_not_enabled); an unknown one still raises
    assert ic.check_new_column({**body, "itemKind": "submittal"})["itemKind"] == "submittal"
    with pytest.raises(ValueError):
        ic.check_new_column({**body, "itemKind": "bogus"})


def test_check_new_column_normalizes_and_refuses():
    out = ic.check_new_column({"name": " Status ", "type": "choice", "scope": "view",
                               "viewId": "inc-3", "options": [{"label": "A"}]})
    assert out == {"name": "Status", "type": "choice", "scope": "view", "viewId": "inc-3",
                   "options": [{"id": "o1", "label": "A", "retired": False}], "itemKind": "rfi"}
    cases = [({"type": "bogus"}, "invalid_type"), ({"scope": "x"}, "invalid_scope"),
             ({"scope": "view"}, "invalid_scope"), ({"viewId": "inc-2"}, "invalid_scope"),
             ({"options": [{"label": "A"}]}, "invalid_options"), ({"name": ""}, "invalid_name")]
    for change, expected in cases:
        with pytest.raises(InvalidColumn) as e:
            ic.check_new_column({"name": "Hot", "type": "text", "scope": "project", **change})
        assert code(e) == expected, change


def test_parse_key_roundtrip_and_rejects_others():
    assert ic.parse_key("nya:hot") == "hot"
    assert ic.parse_key(ic.column_key("hot-2")) == "hot-2"
    for bad in ("2d1f6c1e-7a4b-4f7e-9d77-0a1b2c3d4e5f", "nya:", "nya:Hot", None, 3, "title"):
        assert ic.parse_key(bad) is None
    with pytest.raises(ValueError):
        ic.column_key("Bad Id")


def test_split_fields():
    assert ic.split_fields(None) == (None, [])
    assert ic.split_fields("*") == ("*", [])
    assert ic.split_fields(["title", "nya:a", "nya:b"]) == (["title"], ["nya:a", "nya:b"])
    assert ic.split_fields(("title",)) == (["title"], [])


def test_may_list():
    view = {"id": "inc-3", "created_at": T0}
    assert ic.may_list(col(scope="project"), view)
    assert ic.may_list(col(scope="view", viewId="inc-3", viewCreatedAt=T0), view)
    assert not ic.may_list(col(scope="view", viewId="inc-2", viewCreatedAt=T0), view)
    later = datetime(2026, 2, 1, tzinfo=timezone.utc)
    assert not ic.may_list(col(scope="view", viewId="inc-3", viewCreatedAt=later), view)


def test_person_type_not_available():
    with pytest.raises(InvalidColumn) as e:
        ic.check_new_column({"name": "Engr", "type": "person", "scope": "project"})
    assert code(e) == "type_not_available"
    assert "person" in ic.TYPES and "person" not in ic.AVAILABLE_TYPES


# ------------------------------------------------------------------ item kinds (submittals Task 10)

SUB_VIEW = {"id": "sub-inc-3", "created_at": T0, "item_kind": "submittal"}


def test_may_list_requires_the_view_kind():
    rfi_view = {"id": "inc-3", "created_at": T0}
    sub_project = col(scope="project", itemKind="submittal")
    assert ic.may_list(sub_project, SUB_VIEW) and not ic.may_list(sub_project, rfi_view)
    assert ic.may_list(col(scope="project"), rfi_view)
    assert not ic.may_list(col(scope="project"), SUB_VIEW)
    owned = col(scope="view", viewId="sub-inc-3", viewCreatedAt=T0, itemKind="submittal")
    assert ic.may_list(owned, SUB_VIEW)


def test_name_conflict_by_kind():
    rfi_notes = col(id="addl", name="Addl Notes", scope="project")
    assert ic.name_conflict("addl notes", "project", None, [rfi_notes]) is rfi_notes
    assert ic.name_conflict("addl notes", "project", None, [rfi_notes], kind="rfi") is rfi_notes
    assert ic.name_conflict("Addl Notes", "view", "sub-inc-3", [rfi_notes],
                            kind="submittal") is None
    planned = ic.plan_column([rfi_notes], {"name": "Addl Notes", "type": "notes",
                                           "scope": "project", "viewId": None,
                                           "itemKind": "submittal"},
                             by="u", by_name=None, now=T0)
    assert planned["itemKind"] == "submittal" and planned["id"] != "addl"


def test_copy_plan_skips_other_kinds():
    sources = [col(id="s1", name="Hot", scope="view", viewId="inc-2"),
               col(id="s2", name="Engr", scope="view", viewId="sub-1", itemKind="submittal")]
    copies, skipped = ic.copy_plan(sources, "sub-inc-3", [], kind="submittal")
    assert [c["name"] for c in copies] == ["Engr"] and skipped == []


def test_plan_added_columns_take_the_view_kind():
    rfi_notes = col(id="addl", name="Addl Notes", scope="project")
    planned, skipped = ic.plan_added_columns(
        [{"name": "Addl Notes", "type": "notes"}, {"name": "Engr", "type": "text"}],
        {**SUB_VIEW, "visibility": "shared"}, [rfi_notes], by="u", by_name=None, now=T0)
    assert skipped == []
    assert [(c["name"], c["itemKind"]) for c, _ in planned] == [
        ("Addl Notes", "submittal"), ("Engr", "submittal")]


def test_plan_view_columns_refuses_other_kind():
    rfi_col = col(id="hot", name="Hot", scope="project")
    row = {**SUB_VIEW, "visibility": "shared", "columns": [{"key": "nya:hot"}]}
    with pytest.raises(ValueError, match="foreign_internal_column"):
        ic.plan_view_columns(row, [rfi_col])
    kept, dropped = ic.plan_view_columns(row, [rfi_col], strip_foreign=True)
    assert kept["columns"] == [] and dropped == ["Hot"]
