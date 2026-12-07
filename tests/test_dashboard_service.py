"""Response dashboard service (`backend.dashboard`): facts cache per generation, per-RFI memo,
single flight, warnings, people gating and timing. In-memory store only."""
from __future__ import annotations

import dataclasses
import logging
import re
import threading
import time

import pytest

from backend import dashboard as dash
from backend import views as views_mod
from backend.dashboard import (DASHBOARD_FACTS, DASHBOARD_MEMOS, WARN_EARLIER_ACCOUNT,
                               DashboardService)
from backend.errors import NotFound
from backend.store import GROUP_WITH_NYA
from backend.views import WARN_STALE, ViewService
from tests.test_views_conditions import ADMIN, ALICE, BOB, BY, P, cond, migrate, seed, svc, widen


@pytest.fixture
def store(memory_store):
    s = seed(memory_store)
    migrate(s)
    widen(s)
    return s


def _spy(store, monkeypatch, name):
    calls: list = []
    real = getattr(store, name)

    def wrapped(*a, **kw):
        calls.append(a)
        return real(*a, **kw)

    monkeypatch.setattr(store, name, wrapped)
    return calls


def _with_nya_id(store) -> str:
    for data in store.list_rfis(P):
        rfi = store.get_rfi(P, data["id"])
        if rfi.view_group == GROUP_WITH_NYA:
            return data["id"]
    raise AssertionError("no with-NYA-now RFI")


def test_summary_facts_cached_per_generation(store, monkeypatch):
    calls = _spy(store, monkeypatch, "rfi_received")
    d = DashboardService(svc(store))
    a = d.summary(None, ALICE)
    b = d.summary(None, ALICE)
    assert a is not b and a["window"] == b["window"] and a["now"] == b["now"]
    assert len(calls) == 1


def test_summary_rebuilt_after_a_write_reads_only_changed(store, caplog):
    caplog.set_level(logging.INFO, logger="backend.dashboard")
    d = DashboardService(svc(store))
    before = d.summary(None, ALICE)
    # a title edit that moves no group (a group-1 edit may re-derive the scope: no memo)
    data = store.list_rfis(P)[0]
    store.upsert_detail_rows(P, [dict(data, title=data["title"] + " (edited)")])
    views_mod.GENERATIONS.clear()
    caplog.clear()
    after = d.summary(None, ALICE)
    n = len(before["rfis"]) if "rfis" in before else None
    assert re.search(r"\(incremental: 1 evaluated, \d+ reused\)", caplog.text), caplog.text
    assert after["now"]["withNyaNow"] == before["now"]["withNyaNow"] and n is None


def test_view_scope_equals_items_plus_review(store):
    res = svc(store).get_view_rows("inc-3", ALICE, group="all")
    want = {r["customIdentifier"] for b in ("items", "review") for r in res[b]}
    got = DashboardService(svc(store)).summary("inc-3", ALICE, detail=True)["rfis"]
    assert want and {r["number"] for r in got} == want


def test_decision_change_moves_rfi_out_of_view_scope(store):
    d = DashboardService(svc(store))
    first = {r["number"] for r in d.summary("inc-3", ALICE, detail=True)["rfis"]}
    res = svc(store).get_view_rows("inc-3", ALICE, group="all")
    row = (res["items"] + res["review"])[0]
    svc(store).decide("INC 3", row["id"], "rejected", None, row["signature"], ALICE)
    views_mod.GENERATIONS.clear()
    after = {r["number"] for r in d.summary("inc-3", ALICE, detail=True)["rfis"]}
    assert after == first - {row["customIdentifier"]}


def test_dashboard_open_with_nya_equals_with_nya_now_group_count(store):
    s = DashboardService(svc(store)).summary(None, ALICE)
    count = svc(store).get_view_rows("inc-1", ALICE)["groupCounts"]["with_nya"]
    assert s["now"]["withNyaNow"] == count == s["now"]["projectWithNyaNow"]


def test_view_scope_reports_project_with_nya_now(store):
    s = DashboardService(svc(store)).summary("inc-3", ALICE)
    count = svc(store).get_view_rows("inc-3", ALICE)["groupCounts"]["with_nya"]
    assert s["now"]["withNyaNow"] <= s["now"]["projectWithNyaNow"] == count
    assert s["scope"] == {"view": "inc-3", "name": store.get_view(P, "inc-3")["name"]} \
        if hasattr(store, "get_view") else s["scope"]["view"] == "inc-3"


def test_private_view_cache_hit_still_404_for_other_user(store):
    view = store.create_view(P, "rfi", {"name": "Bob's", "visibility": "private",
                                        "owner_key": "bob@nya.com",
                                        "filter": cond({"all": []})}, BY)
    DashboardService(svc(store)).summary(view["id"], BOB)
    with pytest.raises(NotFound):
        DashboardService(svc(store)).summary(view["id"], ALICE)


def test_staff_has_no_people_numbers(store):
    out = DashboardService(svc(store)).summary(None, ALICE)
    assert "byInitials" not in out and "byEngineer" not in out


def test_engineer_breakdown_without_person_column(store):
    out = DashboardService(svc(store)).summary(None, ALICE, can_see_people=True)
    assert out["byEngineer"] == {"column": None, "reason": "no_person_column"}
    assert "byInitials" in out


def test_admin_key_separate_from_staff(store):
    DashboardService(svc(store)).summary(None, ADMIN)
    DashboardService(svc(store)).summary(None, ALICE)
    assert {k[-1] for k in DASHBOARD_FACTS._items} == {True, False}


def test_detail_request_leaves_cache_size_unchanged(store):
    d = DashboardService(svc(store))
    d.summary(None, ALICE)
    n = len(DASHBOARD_FACTS._items)
    d.summary(None, ALICE, detail=True)
    d.summary(None, ALICE, weeks=104)
    assert len(DASHBOARD_FACTS._items) == n == 1


def test_dashboard_never_touches_table_caches(store):
    DashboardService(svc(store)).summary("inc-3", ALICE)
    assert len(views_mod.GROUP_CACHE._items) == 0 and len(views_mod.ROW_MEMOS._items) == 0
    assert len(DASHBOARD_MEMOS._items) == 1


def test_summary_invalid_weeks(store):
    with pytest.raises(ValueError, match="invalid_weeks"):
        DashboardService(svc(store)).summary(None, ALICE, weeks=7)


def test_summary_logs_timing(store, caplog):
    caplog.set_level(logging.INFO, logger="backend.dashboard")
    d = DashboardService(svc(store))
    d.summary(None, ALICE)
    d.summary(None, ALICE)
    assert re.search(r"dashboard \S+ view -: \d+ facts, [\d.]+ ms \(full: \d+ evaluated",
                     caplog.text)
    assert re.search(r"view -: \d+ facts, [\d.]+ ms \(hit\)", caplog.text)


def test_build_counts_as_foreground(store, monkeypatch):
    seen = []
    real = store.rfi_received

    def spy(*a, **kw):
        seen.append(views_mod.FOREGROUND_BUILDS.active)
        return real(*a, **kw)

    monkeypatch.setattr(store, "rfi_received", spy)
    DashboardService(svc(store)).summary(None, ALICE)
    assert seen == [1] and views_mod.FOREGROUND_BUILDS.active == 0


def test_two_concurrent_cold_summaries_build_once(store, monkeypatch):
    gate = threading.Event()
    calls = []
    real = store.rfi_received

    def slow(*a, **kw):
        calls.append(1)
        gate.wait(5)
        return real(*a, **kw)

    monkeypatch.setattr(store, "rfi_received", slow)
    d = DashboardService(svc(store))
    out: list = []
    ts = [threading.Thread(target=lambda: out.append(d.summary(None, ALICE)))
          for _ in range(2)]
    for t in ts:
        t.start()
    time.sleep(0.3)
    gate.set()
    for t in ts:
        t.join(10)
    assert len(calls) == 1 and len(out) == 2 and out[0]["now"] == out[1]["now"]


def test_dashboard_stale_sync_warns_like_table(store):
    out = DashboardService(svc(store)).summary(None, ALICE)
    table = svc(store).get_view_rows("inc-1", ALICE)
    assert (WARN_STALE in out["warnings"]) == (WARN_STALE in table["warnings"])
    assert out["dataAsOf"] == store.sync_health(P).get("lastIncrementalSuccessAt")


def test_generation_read_once_per_summary(store, monkeypatch):
    views_mod.GENERATIONS.clear()
    gens = _spy(store, monkeypatch, "view_generation")
    DashboardService(svc(store)).summary("inc-3", ALICE)
    assert len(gens) == 1


def test_mode_switch_reevaluates_facts(store, caplog):
    caplog.set_level(logging.INFO, logger="backend.dashboard")
    d = DashboardService(svc(store))
    d.summary(None, ALICE)
    store.now.advance(minutes=1)
    store.add_audit(P, BY, "conditions_mode_set", {"before": "legacy", "after": "conditions"})
    store.set_conditions_mode(P, "conditions", BY)
    views_mod.GENERATIONS.clear()
    caplog.clear()
    d.summary(None, ALICE)
    m = re.search(r"\(full: (\d+) evaluated, 0 reused\)", caplog.text)
    assert m and int(m.group(1)) > 0


def test_earlier_account_warns_and_nulls_response_numbers(store, monkeypatch):
    d = DashboardService(svc(store))
    assert WARN_EARLIER_ACCOUNT not in d.summary(None, ALICE)["warnings"]
    real_build = dash.build_fact

    def earlier_build(data, **kw):
        return dataclasses.replace(real_build(data, **kw), earlier_account_response=True)

    monkeypatch.setattr(dash, "build_fact", earlier_build)
    DASHBOARD_FACTS.clear()
    DASHBOARD_MEMOS.clear()
    out = d.summary(None, ALICE)
    assert WARN_EARLIER_ACCOUNT in out["warnings"]
    assert out["window"]["answeredRate"] is None


def test_project_runtime_positional_without_dashboard():
    from backend.projects import ProjectRuntime

    rt = ProjectRuntime({"id": P}, None, None, None)
    assert rt.dashboard is None


@pytest.mark.timing
def test_dashboard_6500_real_rows_within_budget():
    """The dashboard's own share (rule 8, 6.5k real-size rows): the row snapshot and request
    context are the table's (`dashboard_members`), warmed first as any table request does;
    then cold facts <= 1.5 s, a facts hit <= 50 ms, 10 changed rows on a warm memo <= 100 ms."""
    from tests.test_views_groups_perf import _rows, _store

    store = _store(_rows(), widened=True)
    v = ViewService(store, P)
    d = DashboardService(v)

    def warm_shared():
        views_mod.GENERATIONS.clear()
        v.dashboard_members(None, ALICE, v._generation())

    warm_shared()
    t = time.perf_counter()
    d.summary(None, ALICE)
    cold = time.perf_counter() - t
    warm = min(_timed(lambda: d.summary(None, ALICE)) for _ in range(5))
    rows = [r for r in store.list_rfis(P) if r["status"] == "closed"][:10]
    store.upsert_detail_rows(P, [dict(r, title=r["title"] + " x") for r in rows])
    warm_shared()
    changed = _timed(lambda: d.summary(None, ALICE))
    assert cold <= 1.5 and warm <= 0.05 and changed <= 0.1, (cold, warm, changed)


def _timed(fn) -> float:
    t = time.perf_counter()
    fn()
    return time.perf_counter() - t


# ---------------------------------------------------------------- per engineer (people 9b / 9c)

def _person_col(store, name="Engr") -> dict:
    from backend import internal_columns as ic

    store.now.advance(seconds=1)  # creation order = column order
    definition = ic.check_new_column({"name": name, "type": "person", "scope": "project"})
    col, _ = store.create_internal_column(P, definition, by=BY, by_name=None)
    return col


def _person(store, name, initials):
    return store.add_directory_person(P, "outside_person", name=name, initials=initials,
                                      by=BY)["id"]


def _assign(store, col, rid, team):
    cur = (store.get_internal_cell(P, [col["id"]], rid).get(col["id"]) or {}).get("version")
    store.set_internal_value(P, column_id=col["id"], rfi_id=rid, value=team,
                             expected_version=cur, by=BY, by_name=None,
                             audit={"column": col["id"], "rfi": rid})


def _awaiting_ids(store) -> list[str]:
    out = DashboardService(svc(store)).summary(None, ALICE, can_see_people=True)
    numbers = {r["number"] for r in out["open"] if r["awaiting"]}
    return [d["id"] for d in store.list_rfis(P) if d.get("customIdentifier") in numbers]


def test_engineer_breakdown_and_stamp_key(store, monkeypatch):
    col = _person_col(store)
    es = _person(store, "Eleanor Siow", "ES")
    rid = _awaiting_ids(store)[0]
    builds = _spy(store, monkeypatch, "rfi_received")  # (the fake's generation counts it)
    d = DashboardService(svc(store))
    gen = store.view_generation(P)
    first = d.summary(None, ALICE, can_see_people=True)["byEngineer"]
    assert first["column"] == {"id": col["id"], "name": "Engr"} and first["rows"] == []
    _assign(store, col, rid, [es])
    assert store.view_generation(P) == gen  # a Person value is no view input
    views_mod.GENERATIONS.clear()
    second = d.summary(None, ALICE, can_see_people=True)["byEngineer"]
    assert [(r["label"], r["awaitingNya"], r["lead"]) for r in second["rows"]] == [
        ("Eleanor Siow (ES)", 1, 1)]
    n = len(builds)
    d.summary(None, ALICE, can_see_people=True)
    assert len(builds) == n  # nothing changed: a facts hit


def test_engineer_breakdown_view_scope_person_column_does_not_count(store, monkeypatch):
    # a view-scope Person column cannot be created (person_project_scope): stored data only
    col = _person_col(store, name="Mine")
    real = store.list_internal_columns
    monkeypatch.setattr(store, "list_internal_columns", lambda *a, **k: [
        {**c, "scope": "view", "viewId": "inc-3"} if c["id"] == col["id"] else c
        for c in real(*a, **k)])
    out = DashboardService(svc(store)).summary(None, ALICE, can_see_people=True)
    assert out["byEngineer"] == {"column": None, "reason": "no_person_column"}
    assert out["personColumns"] == []


def test_engineer_breakdown_picks_person_column(store):
    a = _person_col(store, "Engr")
    b = _person_col(store, "Reviewer")
    es = _person(store, "Eleanor Siow", "ES")
    rid = _awaiting_ids(store)[0]
    _assign(store, b, rid, [es])
    d = DashboardService(svc(store))
    out = d.summary(None, ALICE, can_see_people=True)
    assert out["personColumns"] == [{"id": a["id"], "name": "Engr"},
                                    {"id": b["id"], "name": "Reviewer"}]
    assert out["byEngineer"]["column"]["id"] == a["id"] and out["byEngineer"]["rows"] == []
    out = d.summary(None, ALICE, can_see_people=True, person_column=b["id"])
    assert out["byEngineer"]["column"]["id"] == b["id"]
    assert [r["label"] for r in out["byEngineer"]["rows"]] == ["Eleanor Siow (ES)"]
    with pytest.raises(ValueError, match="invalid_person_column"):
        d.summary(None, ALICE, can_see_people=True, person_column="nope")


def test_engineer_breakdown_unknown_value_no_id(store, caplog, monkeypatch):
    col = _person_col(store)
    es = _person(store, "Eleanor Siow", "ES")
    jd = _person(store, "Jane Doe", "JD")
    ids = _awaiting_ids(store)
    _assign(store, col, ids[0], [es, jd])
    store.set_directory_active(P, jd, False, expected_version=None, by=BY)
    ghost = "f" * 12
    real = store.internal_column_values

    def with_ghost(pid, cid):
        cells = real(pid, cid)
        return cells + [{"rfiId": ids[1], "value": [ghost]},
                        {"rfiId": ids[2], "value": {"bad": 1}}]

    monkeypatch.setattr(store, "internal_column_values", with_ghost)
    caplog.set_level(logging.WARNING)
    out = DashboardService(svc(store)).summary(None, ALICE, can_see_people=True)
    labels = {r["label"]: r for r in out["byEngineer"]["rows"]}
    assert labels["Unknown person"]["awaitingNya"] == 2
    assert "Jane Doe (JD) (inactive)" in labels and labels["Eleanor Siow (ES)"]["lead"] == 1
    text = str(out)
    assert ghost not in text and "bad" not in text.replace("badge", "")
    assert ghost not in caplog.text


def test_engineer_counts_match_people_tally(store):
    """The dashboard's per-engineer numbers over a view are the tally strip's (same RFIs, same
    rules: `nya_ball`)."""
    from backend.internal_overlay import people_map
    from backend.people_tally import counts

    col = _person_col(store)
    es = _person(store, "Eleanor Siow", "ES")
    az = _person(store, "Ana Zhou", "AZ")
    v = svc(store)
    view = store.get_view_def(P, "inc-3")
    got = v.group_items(view, ALICE)
    ids = [i.rfi.data["id"] for i in got.items]
    assert len(ids) >= 2
    _assign(store, col, ids[0], [es, az])
    _assign(store, col, ids[1], [az])
    views_mod.GENERATIONS.clear()
    got = v.group_items(view, ALICE)
    values = {c["rfiId"]: c["value"] for c in store.internal_column_values(P, col["id"])}
    people = people_map(store, P, [es, az])
    today = v.now().astimezone(views_mod.PT).date()
    tally = counts(got.items, values, people, today=today, ball=got.ball)
    dash = DashboardService(v).summary("inc-3", ALICE, can_see_people=True)["byEngineer"]
    want = {p["label"]: (p["awaiting"], p["overdue"], p["lead"]) for p in tally["people"]}
    have = {r["label"]: (r["awaitingNya"], r["overdue"], r["lead"]) for r in dash["rows"]}
    assert want == have and want
    assert dash["unassigned"]["awaitingNya"] == tally["unassigned"]["awaiting"]


def test_no_people_numbers_reads_no_person_column(store, monkeypatch):
    """The firm headlines build (`can_see_people=False`) never reads Person columns or their
    values."""
    _person_col(store)

    def boom(*a, **k):
        raise AssertionError("Person column read without people numbers")

    monkeypatch.setattr(store, "list_internal_columns", boom)
    monkeypatch.setattr(store, "internal_column_values", boom)
    monkeypatch.setattr(store, "internal_stamp", boom)
    out = DashboardService(svc(store)).summary(None, ALICE, can_see_people=False)
    assert "byEngineer" not in out and "personColumns" not in out
