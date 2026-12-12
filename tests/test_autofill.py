"""The auto-fill pass and suggestions (`backend/autofill.py`) on the in-memory store; the
store writes themselves are covered by the contract tests (both stores)."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backend import autofill as af
from backend.attachments import file_refs
from backend.rfi_rounds import RoundView
from tests.fakes import InMemoryStore

P = "p1"
BY = "oid|pm@nya.com"
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


@pytest.fixture
def env(monkeypatch):
    store = InMemoryStore()
    store.create_project(P, "Proj", "acc", "a@nya.com")
    ref = store.create_internal_column(P, {"name": "Reference detail", "type": "text",
                                           "scope": "project"}, by=BY)[0]
    ssk = store.create_internal_column(P, {"name": "SSK#", "type": "files",
                                           "scope": "project"}, by=BY)[0]
    rows: dict[str, tuple] = {}
    monkeypatch.setattr(af, "_candidates", lambda s, pid: set(rows))
    monkeypatch.setattr(af, "_rows", lambda s, pid, ids: [
        r for rid in sorted(ids) for r in rows.get(rid, [])])
    changed: list[str] = []
    monkeypatch.setattr(store, "rfi_ids_changed_since", lambda pid, since: list(changed))
    return store, ref, ssk, rows, changed


def _rule(store, col, rule, version=1):
    return store.update_internal_column(P, col["id"], expected_version=version, by=BY,
                                        autofill=rule)


def _data(title="t", responses=(), official=None):
    return {"title": title, "question": "", "responses": list(responses),
            "officialResponse": official}


def _cell(store, col, key):
    return store.internal_cells_meta(P, col["id"]).get(key)


def _pass(store, guard=lambda: None, **kw):
    return af.run_pass(store, P, guard=guard, **kw)


def test_fills_empty_keeps_person_cells_and_follows_its_own(env):
    store, ref, _ssk, rows, changed = env
    rows["r1"] = [("r1", _data("Beam 6/S7.236"), None, {})]
    rows["r2"] = [("r2", _data("Col 1/S1.1"), None, {})]
    rows["r3"] = [("r3", _data("nothing"), None, {})]
    store.set_internal_value(P, column_id=ref["id"], rfi_id="r2", value="typed",
                             expected_version=None, by=BY, by_name="Pat", audit={})
    _rule(store, ref, {"rule": "detail_refs"})
    gen = store.view_generation(P)
    got = _pass(store)
    assert (got["filled"], got["updated"]) == (1, 0)
    assert _cell(store, ref, "r1")["value"] == "6/S7.236"
    assert _cell(store, ref, "r1")["updatedBy"] == af.AUTOFILL_BY
    assert _cell(store, ref, "r2")["value"] == "typed"
    assert _cell(store, ref, "r3") is None
    assert store.view_generation(P) == gen  # nothing here is a view input
    # the source changes: Auto-fill's own cell follows, the person's never
    rows["r1"] = [("r1", _data("Beam 6/S7.236 and 2/S2.2"), None, {})]
    rows["r2"] = [("r2", _data("Col 1/S1.1 3/S3.3"), None, {})]
    changed[:] = ["r1", "r2"]
    got = _pass(store)
    assert (got["filled"], got["updated"]) == (0, 1)
    assert _cell(store, ref, "r1")["value"] == "6/S7.236; 2/S2.2"
    assert _cell(store, ref, "r2")["value"] == "typed"
    assert store.view_generation(P) == gen


def test_person_cleared_cell_is_never_refilled(env):
    store, ref, _ssk, rows, changed = env
    rows["r1"] = [("r1", _data("6/S7.236"), None, {})]
    _rule(store, ref, {"rule": "detail_refs"})
    _pass(store)
    cell = _cell(store, ref, "r1")
    store.set_internal_value(P, column_id=ref["id"], rfi_id="r1", value=None,
                             expected_version=cell["version"], by=BY, by_name="Pat", audit={})
    changed[:] = ["r1"]
    _pass(store, full_columns=[ref["id"]])
    assert _cell(store, ref, "r1")["value"] is None


def test_incremental_reads_only_changed_unless_rule_changed(env):
    store, ref, _ssk, rows, changed = env
    _rule(store, ref, {"rule": "detail_refs"})
    _pass(store)  # first pass: nothing listed yet
    rows["r1"] = [("r1", _data("6/S7.236"), None, {})]
    assert _pass(store)["filled"] == 0  # not changed since the last pass
    changed[:] = ["r1"]
    assert _pass(store)["filled"] == 1
    rows["r2"] = [("r2", _data("1/S1.1"), None, {})]
    changed[:] = []
    _rule(store, ref, None, version=2)
    _rule(store, ref, {"rule": "detail_refs"}, version=3)
    assert _pass(store)["filled"] == 0  # same rule hash as before: incremental
    assert _pass(store, columns=[ref["id"]], full_columns=[ref["id"]])["filled"] == 1


def test_locked_cells_are_skipped(env):
    store, ref, _ssk, rows, _changed = env
    rows["r1"] = [("r1", _data("6/S7.236"), None, {})]
    _rule(store, ref, {"rule": "detail_refs"})
    store.acquire_cell_lock(P, column_id=ref["id"], item_id="r1", lease_id="l" * 16,
                            holder_key=BY, holder_name="Pat", session_id="s1", view_id="v",
                            ttl_s=20, max_hold_s=900, max_per_user=4)
    assert _pass(store)["locked"] == 1
    assert _cell(store, ref, "r1") is None


def test_round_rows_and_attachments_rule():
    names = ["SSK-01.pdf", "SSK-02.pdf", "photo.jpg", "ssk-03.pdf"]
    refs = file_refs(names)
    derived = {"attachmentFiles": [
        {"file": names[0], "name": None, "responseId": None},
        {"file": names[1], "name": None, "responseId": "a1"},
        {"file": names[2], "name": None, "responseId": "a1"},
        {"file": names[3], "name": None, "responseId": "a2"}]}
    data = _data("6/S7.236", responses=[
        {"id": "a1", "text": "1/S1.1", "state": "submitted", "createdAt": "2026-01-02T00:00:00Z"},
        {"id": "a2", "text": "2/S2.2", "state": "submitted", "createdAt": "2026-01-20T00:00:00Z"},
    ], official="9/S9.9")
    start2 = datetime(2026, 1, 10, tzinfo=timezone.utc)
    r1 = RoundView(1, 2, None, start2, None, False, "r1")
    r2 = RoundView(2, 2, start2, None, start2, True, "r1~2")
    rule = {"rule": "attachments", "v": 1, "contains": "ssk"}
    assert [f["name"] for f in af.compute(rule, data, None, derived)] == [
        "SSK-01.pdf", "SSK-02.pdf", "ssk-03.pdf"]
    assert [f["ref"] for f in af.compute(rule, data, r1, derived)] == refs[:2]
    assert [f["name"] for f in af.compute(rule, data, r2, derived)] == ["ssk-03.pdf"]
    refs_rule = {"rule": "detail_refs", "v": 1}
    assert af.compute(refs_rule, data, r1, derived) == "6/S7.236; 1/S1.1"
    assert af.compute(refs_rule, data, r2, derived) == "6/S7.236; 2/S2.2; 9/S9.9"


def test_suggestions_on_person_cells_only(env):
    store, ref, _ssk, rows, _changed = env
    _rule(store, ref, {"rule": "detail_refs"})
    for rid, value, by in (("r1", "6 / s7.236", BY), ("r2", "6/S7.236", af.AUTOFILL_BY)):
        store.set_internal_value(P, column_id=ref["id"], rfi_id=rid, value=value,
                                 expected_version=None, by=by, by_name="x", audit={})

    class Stored:
        def __init__(self, title):
            self.data = {**_data(title), "id": "x"}
            self.rounds = ()
            self.nya_first_seen_at = T0
            self.round_view = None

    stored = {"r1": ("v1", Stored("6/S7.236 and 1/S1.1, 2/S2.2")),
              "r2": ("v1", Stored("6/S7.236 and 1/S1.1"))}
    key = "nya:" + ref["id"]
    out = [{"id": "r1", key: "6 / s7.236"}, {"id": "r2", key: "6/S7.236"}]
    af.suggestions(store, P, out, [key], lambda ids: {i: stored[i] for i in ids})
    assert out[0]["_suggest"] == {key: ["1/S1.1", "2/S2.2"]}
    assert "_suggest" not in out[1]  # Auto-fill's own cell follows the rule instead
    store.dismiss_autofill(P, column_id=ref["id"], item_id="r1", values=["1/S1.1"], by=BY)
    out = [{"id": "r1", key: "6 / s7.236"}]
    af.suggestions(store, P, out, [key], lambda ids: {i: stored[i] for i in ids})
    assert out[0]["_suggest"] == {key: ["2/S2.2"]}


def test_guard_fences_every_write_and_the_state(env):
    """The pass runs several transactions: a lost lock stops it before the next one."""
    from backend.sync import Fenced

    store, ref, _ssk, rows, _changed = env
    rows["r1"] = [("r1", _data("6/S7.236"), None, {})]
    _rule(store, ref, {"rule": "detail_refs"})
    calls = []

    def lost():
        calls.append(1)
        raise Fenced("sync lock lost")

    with pytest.raises(Fenced):
        _pass(store, guard=lost)
    assert calls == [1] and _cell(store, ref, "r1") is None
    assert store.get_config(P, af.STATE_KEY) is None  # no `since`, no rule hash saved
    seen = []
    _pass(store, guard=lambda: seen.append(1))
    assert len(seen) == 2  # the fill batch, then the state


def test_rule_save_pass_stops_when_the_lock_is_lost(env, monkeypatch):
    from backend import sync_core

    store, ref, _ssk, rows, _changed = env
    rows["r1"] = [("r1", _data("6/S7.236"), None, {})]
    _rule(store, ref, {"rule": "detail_refs"})
    real = sync_core.waiting_sync_lock

    def losing(*a, **kw):
        cm = real(*a, **kw)
        held = cm.__enter__()
        held.lost = True  # the lock's connection dropped right after it was taken

        class _Cm:
            def __enter__(self):
                return held

            def __exit__(self, *exc):
                return cm.__exit__(*exc)
        return _Cm()

    monkeypatch.setattr(sync_core, "waiting_sync_lock", losing)
    af.start_background(store, P, ref["id"]).join(5)
    assert _cell(store, ref, "r1") is None


def test_locked_cell_is_retried_without_a_change(env):
    store, ref, _ssk, rows, changed = env
    rows["r1"] = [("r1", _data("6/S7.236"), None, {})]
    rows["r2"] = [("r2", _data("1/S1.1"), None, {})]
    _rule(store, ref, {"rule": "detail_refs"})
    lock = dict(column_id=ref["id"], item_id="r1", lease_id="l" * 16, holder_key=BY)
    store.acquire_cell_lock(P, **lock, holder_name="Pat", session_id="s1", view_id="v",
                            ttl_s=20, max_hold_s=900, max_per_user=4)
    assert _pass(store)["locked"] == 1
    assert store.get_config(P, af.STATE_KEY)["retry"] == {ref["id"]: ["r1"]}
    store.release_cell_lock(P, **lock)
    changed[:] = []  # r1 did not change: only the retry key brings it back
    assert _pass(store)["filled"] == 1
    assert _cell(store, ref, "r1")["value"] == "6/S7.236"
    assert "retry" not in store.get_config(P, af.STATE_KEY)


def test_invalid_acc_files_are_left_out():
    names = ["SSK-01.pdf", "SSK​-02.pdf"]
    derived = {"attachmentFiles": [{"file": n, "name": None, "responseId": None}
                                   for n in names]}
    stats: dict = {}
    got = af.compute({"rule": "attachments", "v": 1, "contains": "ssk"}, _data(), None,
                     derived, stats)
    assert [f["name"] for f in got] == ["SSK-01.pdf"] and stats == {"files_dropped": 1}


def test_refused_column_keeps_no_rule_hash(env, monkeypatch):
    from backend import internal_columns as ic

    store, ref, _ssk, rows, _changed = env
    rows["r1"] = [("r1", _data("6/S7.236"), None, {})]
    _rule(store, ref, {"rule": "detail_refs"})

    def refuse(*a, **kw):
        raise ic.InvalidValue("too_long")

    with monkeypatch.context() as m:
        m.setattr(store, "set_internal_values_bulk", refuse)
        got = _pass(store)
    assert got["refused"] == 1
    assert ref["id"] not in store.get_config(P, af.STATE_KEY)["rules"]
    # the next pass reads the column whole, though r1 did not change
    assert _pass(store)["filled"] == 1


def test_suggestions_read_only_the_rows_cells_and_fold_dismissed(env, monkeypatch):
    store, ref, _ssk, _rows, _changed = env
    _rule(store, ref, {"rule": "detail_refs"})
    for rid in ("r1", "r9"):
        store.set_internal_value(P, column_id=ref["id"], rfi_id=rid, value="6/S7.236",
                                 expected_version=None, by=BY, by_name="x", audit={})

    class Stored:
        data = {**_data("6/S7.236 and 1/S1.1, 2/S2.2"), "id": "r1"}
        rounds = ()
        nya_first_seen_at = T0
        round_view = None

    asked = []
    real = store.internal_cells_meta
    monkeypatch.setattr(store, "internal_cells_meta",
                        lambda p, c, items=None: asked.append(items) or real(p, c, items))
    store.dismiss_autofill(P, column_id=ref["id"], item_id="r1", values=["1 / s1.1"], by=BY)
    key = "nya:" + ref["id"]
    out = [{"id": "r1", key: "6/S7.236"}]
    af.suggestions(store, P, out, [key], lambda ids: {"r1": ("v1", Stored())})
    assert asked == [["r1"]]
    assert out[0]["_suggest"] == {key: ["2/S2.2"]}
