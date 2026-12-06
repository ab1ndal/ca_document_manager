"""Response dashboard: view membership read from the store (`ViewService.dashboard_members`)
and the shared pure moves it relies on (`_select`, `received_source`, `stale_warning`,
`memo_context`). In-memory store only."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backend import views as views_mod
from backend.conditions.history import DEFAULT_RECEIVED
from backend.errors import NotFound
from backend.store import GROUP_WITH_NYA
from backend.views import WARN_FILTER_SKIPPED, WARN_STALE, DashboardInput, ViewService
from tests import fixtures as fx
from tests.test_views_conditions import (ALICE, BOB, BY, P, _void_and_private, cond,
                                         everything_view, migrate, seed, svc, widen)

UTC = timezone.utc


@pytest.fixture
def store(memory_store):
    return seed(memory_store)


def _table_all(s: ViewService, view_id: str) -> dict[str, str]:
    """rfi id -> bucket of the view's "All" group as the table lists it."""
    res = s.get_view_rows(view_id, ALICE, group="all")
    return {r["id"]: b for b in ("items", "review", "rejected") for r in res[b]}


def _selected(s: ViewService, out: DashboardInput) -> dict[str, str]:
    got = {}
    for rfi in out.rows:
        sel = s._select(rfi, out.plan, out.decisions, out.saved, [])
        if sel is not None:
            got[rfi.data["id"]] = sel[0]
    return got


def test_dashboard_members_project_equals_all_group(store):
    migrate(store)
    widen(store)
    view = everything_view(store)
    v = svc(store)
    out = v.dashboard_members(None, ALICE, v._generation())
    rows = svc(store).get_view_rows(view["id"], ALICE, group="all")
    assert len(out.rows) == rows["groupCounts"]["all"]
    assert {r.data["id"] for r in out.rows} == set(_table_all(svc(store), view["id"]))
    assert out.plan is None and out.view is None and out.saved == []
    assert out.versions is not None and set(out.versions) >= {r.data["id"] for r in out.rows}


def test_dashboard_members_group_counts_project_wide(store):
    migrate(store)
    widen(store)
    v = svc(store)
    gen = v._generation()
    table = svc(store).get_view_rows("inc-3", ALICE)
    project = v.dashboard_members(None, ALICE, gen)
    scoped = v.dashboard_members(v.dashboard_view("inc-3", ALICE), ALICE, gen)
    for out in (project, scoped):
        assert out.group_counts[GROUP_WITH_NYA] == table["groupCounts"]["with_nya"]
    # the view lists fewer with-NYA-now RFIs than the project has
    listed = _selected(v, scoped)
    in_group_1 = [r for r in scoped.rows
                  if r.view_group == GROUP_WITH_NYA and r.data["id"] in listed]
    assert len(in_group_1) < scoped.group_counts[GROUP_WITH_NYA]


def test_dashboard_members_view_selection_equals_table(store):
    migrate(store)
    widen(store)
    v = svc(store)
    for n in range(1, 7):
        out = v.dashboard_members(v.dashboard_view(f"inc-{n}", ALICE), ALICE, v._generation())
        assert _selected(v, out) == _table_all(svc(store), f"inc-{n}"), n


def test_dashboard_members_excludes_ignored_and_deleted(store):
    migrate(store)
    widen(store)
    void, private = _void_and_private(store, "void")
    draft, _ = _void_and_private(store, "draft")
    gone = fx.make_rfi(status="open", title="INC 3 - Deleted one")
    store.upsert_detail_rows(P, [gone])
    store.mark_deleted(P, [gone["id"]])
    v = svc(store)
    out = v.dashboard_members(None, ALICE, v._generation())
    got = {r.data["id"] for r in out.rows}
    assert not {void, private, draft, gone["id"]} & got
    assert all(not r.ignored for r in out.rows)


def test_dashboard_members_broken_filter_warns_like_table(store):
    migrate(store)
    view = store.create_view(P, "rfi", {"name": "Odd", "visibility": "shared",
                                        "filter": cond({"all": []})}, BY)
    store._views[P][view["id"]]["filter"] = {"v": 99, "kind": "rfi", "root": {"all": []}}
    v = svc(store)
    out = v.dashboard_members(v.dashboard_view(view["id"], ALICE), ALICE, v._generation())
    assert WARN_FILTER_SKIPPED in out.warnings
    assert out.plan is not None and out.plan.filter is None
    table = svc(store).get_view_rows(view["id"], ALICE, group="all")
    assert WARN_FILTER_SKIPPED in table["warnings"]
    assert _selected(v, out) == _table_all(svc(store), view["id"])


def test_dashboard_view_other_private_view_not_found(store):
    migrate(store)
    mine = store.create_view(P, "rfi", {"name": "Bob's", "visibility": "private",
                                        "owner_key": "bob@nya.com",
                                        "filter": cond({"all": []})}, BY)
    v = svc(store)
    with pytest.raises(NotFound):
        v.dashboard_view(mine["id"], ALICE)
    with pytest.raises(NotFound):
        v.dashboard_view("no-such-view", ALICE)
    assert v.dashboard_view(mine["id"], BOB)["id"] == mine["id"]
    assert v.dashboard_view(None, ALICE) is None


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=UTC)


def test_received_source_reasons():
    opened, created = "2026-10-01T10:00:00Z", "2026-09-30T10:00:00Z"
    v1, v2 = _ts("2026-10-02T10:00:00"), _ts("2026-10-03T10:00:00")
    spec = (DEFAULT_RECEIVED, "h1")
    empty = ({**DEFAULT_RECEIVED, "fallback": []}, "h1")
    both = {"openedAt": opened, "createdAt": created}
    only_created = {"createdAt": created}
    cases = [
        (both, {"receivedDefHash": "h1", "receivedAtV2": v2, "receivedAt": v1}, spec,
         (v2, None)),
        (both, {"receivedDefHash": "h1", "receivedAt": v1}, spec,
         (_ts("2026-10-01T10:00:00"), "rule_not_in_history")),  # v1 not used
        (only_created, {"receivedDefHash": "h1"}, spec,
         (_ts("2026-09-30T10:00:00"), "rule_not_in_history")),
        (both, {"receivedDefHash": "old", "receivedAt": v1}, spec, (v1, "history_unread")),
        (both, {"receivedDefHash": "old"}, spec,
         (_ts("2026-10-01T10:00:00"), "history_unread")),
        (both, {"receivedAt": v1}, None, (v1, "history_unread")),
        (both, {"receivedDefHash": "h1", "receivedAt": v1}, empty, (v1, "legacy_rule")),
        (both, {"receivedDefHash": "h1"}, empty,
         (_ts("2026-10-01T10:00:00"), "rule_not_in_history")),
        ({}, {"receivedDefHash": "h1"}, spec, (None, None)),
        ({}, {"receivedDefHash": "old"}, spec, (None, None)),
        ({}, {}, None, (None, None)),
    ]
    for data, extra, sp, want in cases:
        assert ViewService.received_source(data, extra, sp) == want, (data, extra, sp)
        assert ViewService._received(data, extra, sp) == want[0]
        assert ViewService.shown_received(data, extra, sp) == want[0]


def test_stale_warning_is_sync_warnings_rule(store, clock):
    migrate(store)
    v = svc(store)
    assert v.stale_warning(store.sync_health(P)) == WARN_STALE  # never synced
    assert WARN_STALE in svc(store).get_view_rows("inc-3", ALICE)["warnings"]
    store.finish_sync(P, "incremental", "ok", {}, [], None, None)
    clock.advance(minutes=31)
    assert v.stale_warning(store.sync_health(P)) == WARN_STALE
    assert WARN_STALE in svc(store).get_view_rows("inc-3", ALICE)["warnings"]
    store.finish_sync(P, "incremental", "ok", {}, [], None, None)
    clock.advance(minutes=5)
    assert v.stale_warning(store.sync_health(P)) is None
    assert WARN_STALE not in svc(store).get_view_rows("inc-3", ALICE)["warnings"]


def test_memo_context_is_row_memo_context(store, monkeypatch):
    migrate(store)
    seen = []
    real = views_mod.ROW_MEMOS.get

    def spy(key, context, store=None):
        seen.append(context)
        return real(key, context, store)

    monkeypatch.setattr(views_mod.ROW_MEMOS, "get", spy)
    v = svc(store)
    gen = v._generation()
    v.get_view_rows("inc-3", ALICE)
    ctx, cctx = v._cached_ctx(gen, "conditions", lambda: pytest.fail("context not cached"))
    assert seen and seen[-1] == v.memo_context(gen, ctx, cctx)
    undated = v.memo_context(gen, ctx, cctx, dated=False)
    assert undated[1] is None and undated[:1] + undated[2:] == seen[-1][:1] + seen[-1][2:]


def test_dashboard_members_reuses_request_context(store):
    migrate(store)
    v = svc(store)
    gen = v._generation()
    v.get_view_rows("inc-3", ALICE)
    ctx, cctx = v._cached_ctx(gen, "conditions", lambda: pytest.fail("context not cached"))
    out = v.dashboard_members(None, ALICE, gen)
    assert out.ctx is ctx and out.cctx is cctx and out.gen == gen


def test_dashboard_members_never_reads_the_generation(store, monkeypatch):
    migrate(store)
    v = svc(store)
    gen = v._generation()
    monkeypatch.setattr(v, "_generation", lambda: pytest.fail("generation read twice"))
    out = v.dashboard_members(v.dashboard_view("inc-3", ALICE), ALICE, gen)
    assert out.gen == gen


def test_dashboard_members_leave_table_caches(store):
    migrate(store)
    v = svc(store)
    groups, memos = len(views_mod.GROUP_CACHE._items), len(views_mod.ROW_MEMOS._items)
    v.dashboard_members(v.dashboard_view("inc-3", ALICE), ALICE, v._generation())
    assert len(views_mod.GROUP_CACHE._items) == groups
    assert len(views_mod.ROW_MEMOS._items) == memos


def _facts_and_flags(store, view_id="inc-3"):
    """The with-NYA-now rows' "Back with NYA" marker and dashboard fact, by rfi id."""
    from backend import nya_ball
    from backend.dashboard_metrics import build_fact

    v = svc(store)
    res = v.get_view_rows(view_id, ALICE, fields="title", group="with_nya")
    flagged = {r["id"]: "_backWithNya" in r
               for b in ("items", "review", "rejected") for r in res[b]}
    gen = v._generation()
    out = v.dashboard_members(None, ALICE, gen)
    since = store.conditions_since(P)
    uid = out.ctx["user_id"]
    received = store.rfi_received(P, list(flagged))
    facts, entries = {}, {}
    for rfi in out.rows:
        rid = rfi.data["id"]
        if rid not in flagged:
            continue
        at, why = ViewService.received_source(rfi.data, received.get(rid) or {},
                                              out.ctx["received"])
        facts[rid] = build_fact(rfi.data, received_at=at, received_reason=why,
                                view_group=rfi.view_group,
                                became_candidate_at=rfi.became_candidate_at,
                                first_seen_at=rfi.first_seen_at, conditions_since=since,
                                user_id=uid, people={})
        entries[rid] = nya_ball.observed_entry(rfi.became_candidate_at, rfi.first_seen_at,
                                               since)
    return flagged, facts, entries


def test_back_with_nya_matches_dashboard_ball():
    from tests.test_internal_overlay import _back_store

    store, rid = _back_store()
    flagged, facts, entries = _facts_and_flags(store)
    assert flagged[rid] and facts[rid].ball_with_nya and entries[rid] is not None
    for i, f in flagged.items():
        if f:
            assert facts[i].ball_with_nya and entries[i] is not None, i
    # insert-stamped rows (first sync) are never "back"
    assert all(not flagged[i] for i, e in entries.items() if e is None)


def test_mode_switch_reflags_rows():
    from tests.test_internal_overlay import _back_store

    store, rid = _back_store()
    flagged, facts, _ = _facts_and_flags(store)
    assert flagged[rid] and facts[rid].ball_with_nya
    store.now.advance(minutes=1)
    store.add_audit(P, BY, "conditions_mode_set", {"before": "legacy", "after": "conditions"})
    store.set_conditions_mode(P, "conditions", BY)  # a re-set moves the project row
    flagged, facts, entries = _facts_and_flags(store)
    assert not flagged[rid] and entries[rid] is None
    assert not facts[rid].ball_with_nya  # answered, waiting on others


def test_dashboard_input_saved_query(store):
    migrate(store)
    view = store.create_view(P, "rfi", {"name": "Search", "visibility": "shared",
                                        "filter": cond({"all": []}), "query": "curtain"}, BY)
    v = svc(store)
    out = v.dashboard_members(v.dashboard_view(view["id"], ALICE), ALICE, v._generation())
    assert out.saved == ["curtain"]
    assert _selected(v, out) == _table_all(svc(store), view["id"])

