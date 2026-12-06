"""ViewService: Postgres-only reads, decision-first bucketing, newState, decisions, visits."""
from __future__ import annotations

from datetime import timedelta

import pytest

from backend.auth import User
from backend.classify import collect_evidence, evidence_signature
from backend.errors import Conflict, NotFound
from backend.fields import ROW_META, increment_options
from backend.views import ViewService
from tests import fixtures as fx
from tests.fakes import InMemoryStore, force_conditions_mode

P = fx.PROJECT_ID
ALICE = User(oid="oid-alice", upn="alice@nya.com", name="Alice", is_admin=False)
BOB = User(oid="oid-bob", upn="bob@nya.com", name="Bob", is_admin=False)
ADMIN = User(oid="oid-admin", upn="admin@nya.com", name="Admin", is_admin=True)

ID_05887 = fx.RFI_05887["id"]
ID_05891 = fx.RFI_05891["id"]
ID_05819 = fx.RFI_05819["id"]
ID_00928 = fx.RFI_00928["id"]


def seed(store, rfis=None, *, types=True, connect=True):
    if connect:
        store.replace_connection(P, "at", "rt", 3600, fx.NYA_USER_ID, "NYA")
    if types:
        store.set_config(P, "rfi_types", fx.RFI_TYPES)
    store.upsert_detail_rows(P, fx.real_rfis() if rfis is None else rfis)
    return store


@pytest.fixture
def store(memory_store):
    return seed(memory_store)


@pytest.fixture
def svc(store):
    return ViewService(store, P)


def ids(rows):
    return [r["id"] for r in rows]


def row_of(result, rfi_id):
    for bucket in ("items", "review", "rejected"):
        for r in result[bucket]:
            if r["id"] == rfi_id:
                return bucket, r
    return None, None


def sig_of(rfi):
    return evidence_signature(collect_evidence(rfi, fx.RFI_TYPES, increment_options(fx.INCREMENT_ATTR), fx.INCREMENT_ATTR))


# ====================================================================== bucketing

def test_inc3_buckets_from_fixtures(svc):
    res = svc.get_view("INC 3", ALICE)
    assert res["view"] == "INC 3" and res["increment"] == 3
    assert ids(res["items"]) == [ID_05891, ID_05887]  # customIdentifier desc
    assert ids(res["review"]) == [ID_05819, ID_00928]
    assert res["rejected"] == []
    assert res["counts"]["items"] == 2 and res["counts"]["review"] == 2
    assert res["counts"]["rejected"] == 0
    _, r = row_of(res, ID_05887)
    assert r["matchedBy"].startswith("type") and r["decision"] is None
    assert r["decisionVersion"] is None and r["decisionStale"] is False
    _, r = row_of(res, ID_05819)
    assert r["matchedBy"] == "question" and "question only" in r["reason"]
    assert "ACC disconnected — ask an admin" not in res["warnings"]
    assert "RFI types not synced yet" not in res["warnings"]


def test_accept_same_signature_items_matchedBy_unchanged(svc):
    before = row_of(svc.get_view("INC 3", ALICE), ID_00928)[1]
    out = svc.decide("INC 3", ID_00928, "accepted", None, before["signature"], ALICE)
    assert out["bucket"] == "items"
    assert out["row"]["decision"] == "accepted" and out["row"]["decisionVersion"] == 1
    bucket, r = row_of(svc.get_view("INC 3", ALICE), ID_00928)
    assert bucket == "items"
    assert r["matchedBy"] == before["matchedBy"]  # evidence, never "accepted"
    assert r["decision"] == "accepted" and r["decisionStale"] is False
    d = svc.store.get_decisions(P, 3)[ID_00928]
    assert d.decided_by == "oid-alice|alice@nya.com"


def test_reject_then_high_stays_rejected(svc):
    r = row_of(svc.get_view("INC 3", ALICE), ID_05887)[1]
    out = svc.decide("INC 3", ID_05887, "rejected", None, r["signature"], ALICE)
    assert out["bucket"] == "rejected"
    res = svc.get_view("INC 3", ALICE)
    assert ID_05887 in ids(res["rejected"]) and ID_05887 not in ids(res["items"])
    assert res["counts"]["rejected"] == 1


def test_accepted_then_signals_change_review_stale(svc, store):
    r = row_of(svc.get_view("INC 3", ALICE), ID_00928)[1]
    svc.decide("INC 3", ID_00928, "accepted", None, r["signature"], ALICE)
    changed = {**fx.RFI_00928, "title": "INC2/3 - ALL - Box Column Corner Welds"}
    store.upsert_detail_rows(P, [changed])
    bucket, r2 = row_of(svc.get_view("INC 3", ALICE), ID_00928)
    assert bucket == "review"
    assert r2["decisionStale"] is True and r2["decision"] == "accepted"
    assert r2["decisionVersion"] == 1
    assert r2["reason"].endswith("; signals changed")
    assert r2["signature"] != r["signature"]


def test_signals_removed_resurfaces(svc, store):
    r = row_of(svc.get_view("INC 3", ALICE), ID_05819)[1]
    svc.decide("INC 3", ID_05819, "rejected", None, r["signature"], ALICE)
    assert ID_05819 in ids(svc.get_view("INC 3", ALICE)["rejected"])
    # the only INC 3 signal (the question) disappears
    store.upsert_detail_rows(P, [{**fx.RFI_05819, "question": "Coordinate with slab edge."}])
    bucket, r2 = row_of(svc.get_view("INC 3", ALICE), ID_05819)
    assert bucket == "review"
    assert r2["decisionStale"] is True and r2["decision"] == "rejected"
    assert r2["reason"].endswith("signals removed")


# ====================================================================== decide

class RacingStore(InMemoryStore):
    """A sync commit lands after the client read but before the decision transaction reads."""

    race_rows: list[dict] | None = None

    def decide_atomic(self, *args, **kwargs):
        if self.race_rows:
            self.upsert_detail_rows(P, self.race_rows)
            self.race_rows = None
        return super().decide_atomic(*args, **kwargs)


def test_decide_rejects_when_row_changed_in_same_tx(clock):
    store = seed(RacingStore(now=clock))
    svc = ViewService(store, P)
    r = row_of(svc.get_view("INC 3", ALICE), ID_00928)[1]
    changed = {**fx.RFI_00928, "title": "INC 3 - ALL - Box Column Corner Welds"}
    store.race_rows = [changed]
    with pytest.raises(Conflict) as exc:
        svc.decide("INC 3", ID_00928, "accepted", None, r["signature"], ALICE)
    assert ID_00928 not in store.get_decisions(P, 3)
    cur = exc.value.row
    assert cur is not None and cur["id"] == ID_00928
    assert cur["signature"] == sig_of(changed) != r["signature"]
    assert cur["title"] == changed["title"]

    # version conflict: Bob decides first, Alice still holds expectedVersion=None
    r = row_of(svc.get_view("INC 3", BOB), ID_05819)[1]
    svc.decide("INC 3", ID_05819, "accepted", None, r["signature"], BOB)
    with pytest.raises(Conflict) as exc:
        svc.decide("INC 3", ID_05819, "rejected", None, r["signature"], ALICE)
    assert exc.value.row["decision"] == "accepted" and exc.value.row["decisionVersion"] == 1


def test_decide_rejects_ineligible_row(svc, store):
    # 05891 is not classified for INC 1, so a decision there is a conflict
    r = row_of(svc.get_view("INC 3", ALICE), ID_05891)[1]
    with pytest.raises(Conflict) as exc:
        svc.decide("INC 1", ID_05891, "accepted", None, r["signature"], ALICE)
    assert exc.value.row is None
    # a row closed by sync is no longer a candidate
    store.upsert_detail_rows(P, [{**fx.RFI_05891, "status": "closed"}])
    with pytest.raises(Conflict):
        svc.decide("INC 3", ID_05891, "accepted", None, r["signature"], ALICE)


def test_decide_returns_reclassified_row_and_bucket(svc):
    r = row_of(svc.get_view("INC 3", ALICE), ID_05819)[1]
    out = svc.decide("INC 3", ID_05819, "accepted", None, r["signature"], ALICE)
    assert set(out) == {"row", "bucket"}
    assert out["bucket"] == "items"
    row = out["row"]
    assert row["id"] == ID_05819 and row["signature"] == r["signature"]
    assert row["decision"] == "accepted" and row["decisionVersion"] == 1
    assert row["decisionStale"] is False and row["matchedBy"] == "question"
    for k in ROW_META:
        assert k in row
    out2 = svc.decide("INC 3", ID_05819, "rejected", 1, r["signature"], ALICE)
    assert out2["bucket"] == "rejected" and out2["row"]["decisionVersion"] == 2


def test_undo_returns_to_natural_bucket(svc):
    r = row_of(svc.get_view("INC 3", ALICE), ID_05887)[1]
    svc.decide("INC 3", ID_05887, "rejected", None, r["signature"], ALICE)
    out = svc.decide("INC 3", ID_05887, None, 1, r["signature"], ALICE)
    assert out["bucket"] == "items"
    assert out["row"]["decision"] is None and out["row"]["decisionVersion"] == 2
    assert out["row"]["decisionStale"] is False
    bucket, r2 = row_of(svc.get_view("INC 3", ALICE), ID_05887)
    assert bucket == "items" and r2["decisionVersion"] == 2  # tombstone version kept


# ====================================================================== query

def test_saved_inc_term_does_not_hide_typos(svc):
    res = svc.get_view("INC 3", ALICE, q='"INC 3" OR "INC3"')
    assert ID_05887 in ids(res["items"])  # title says "NC3", not "INC 3"
    assert len(res["items"]) + len(res["review"]) == 4
    # a real term still filters every bucket
    res = svc.get_view("INC 3", ALICE, q='"INC 3" OR "Penthouse" OR "Box Column"')
    assert ids(res["items"]) == [ID_05891] and ids(res["review"]) == [ID_00928]


def test_search_or_quotes(svc):
    res = svc.get_view("INC 3", ALICE, q='"North Penthouse" OR "Box Column"')
    assert res["increment"] == 3
    assert ids(res["items"]) == [ID_05891] and ids(res["review"]) == [ID_00928]
    assert res["items"][0]["signature"] == sig_of(fx.RFI_05891)
    # an OR inside quotes is one literal term
    res = svc.get_view("INC 3", ALICE, q='"Penthouse OR Box"')
    assert res["items"] == [] and res["review"] == [] and res["rejected"] == []


def test_custom_search_view_retired(svc):
    """Only INC 1-6 exist: the old "Custom Search" view is NotFound everywhere."""
    for name in ("Custom Search", "custom search", " Custom Search "):
        with pytest.raises(NotFound):
            svc.get_view(name, ALICE)
        with pytest.raises(NotFound):
            svc.get_view(name, ALICE, q="Penthouse")
        with pytest.raises(NotFound):
            svc.decide(name, ID_05887, "accepted", None, "x", ALICE)
        with pytest.raises(NotFound):
            svc.mark_seen(name, ALICE, "2026-11-25T12:00:00+00:00")


# ====================================================================== newState / visits

def test_new_vs_updated_last_24h(clock, memory_store):
    """User rule 2026-11-25: flag what changed in ACC in the last 24 h (not "everything is new"
    on a first visit). New = created in ACC or assigned to NYA in the window; Updated = changed
    in ACC in the window. "Mark all seen" narrows the window further."""
    store = memory_store
    svc = ViewService(store, P)
    now = clock()
    t = lambda **kw: fx.iso(now - timedelta(**kw))
    old = fx.make_rfi(title="INC 3 - old untouched", rfiTypeId=fx.TYPE_INC3,
                      createdAt=t(days=10), updatedAt=t(days=9))
    upd = fx.make_rfi(title="INC 3 - old then updated", rfiTypeId=fx.TYPE_INC3,
                      createdAt=t(days=10), updatedAt=t(hours=3))
    fresh = fx.make_rfi(title="INC 3 - brand new", rfiTypeId=fx.TYPE_INC3,
                        createdAt=t(hours=2), updatedAt=t(hours=2))
    moved = fx.make_rfi(title="INC 3 - reassigned to NYA later", rfiTypeId=fx.TYPE_INC3,
                        createdAt=t(days=10), updatedAt=t(days=10),
                        assignedTo=[{"id": fx.OTHER_USER_ID, "type": "user"}])
    seed(store, [old, upd, fresh, moved])

    # first visit, first import: only real ACC activity in the last 24 h is flagged
    states = {r["id"]: r["newState"] for r in svc.get_view("INC 3", ALICE)["items"]}
    assert states == {old["id"]: None, upd["id"]: "updated", fresh["id"]: "new"}

    clock.advance(hours=1)
    store.upsert_detail_rows(P, [{**moved, "assignedTo": [{"id": fx.NYA_USER_ID, "type": "user"}]}])
    res = svc.get_view("INC 3", ALICE)
    assert {r["id"]: r["newState"] for r in res["items"]}[moved["id"]] == "new"
    assert res["counts"]["new"] == 2 and res["counts"]["updated"] == 1

    # mark seen narrows the window for that user only
    store.set_last_seen(P, ALICE.oid, "INC 3", clock())
    assert {r["newState"] for r in svc.get_view("INC 3", ALICE)["items"]} == {None}
    assert {r["newState"] for r in svc.get_view("INC 3", BOB)["items"]} == {None, "new", "updated"}

    # a day later nothing is flagged any more
    clock.advance(hours=30)
    assert {r["newState"] for r in svc.get_view("INC 3", BOB)["items"]} == {None}


def test_mark_seen_cutoff_not_click_time(clock, svc, store):
    res = svc.get_view("INC 3", ALICE)
    cutoff = res["generatedAt"]
    clock.advance(minutes=5)
    # changed in ACC after the page was generated, before the user clicked "mark seen"
    store.upsert_detail_rows(P, [{**fx.RFI_05891, "updatedAt": fx.iso(clock()),
                                  "question": "changed"}])
    clock.advance(minutes=5)
    svc.mark_seen("INC 3", ALICE, cutoff)
    states = {r["id"]: r["newState"] for r in svc.get_view("INC 3", ALICE)["items"]}
    assert states == {ID_05891: "updated", ID_05887: None}

    # monotonic: an older cutoff does not move it back
    svc.mark_seen("INC 3", ALICE, clock() - timedelta(days=30))
    assert store.get_last_seen(P, ALICE.oid, "INC 3").isoformat() == cutoff
    # clamped to now: a future cutoff cannot hide later changes
    svc.mark_seen("INC 3", ALICE, clock() + timedelta(days=1))
    assert store.get_last_seen(P, ALICE.oid, "INC 3") == clock()


# ====================================================================== isolation / health

class ExplodingAcc:
    def __getattr__(self, name):
        raise AssertionError(f"ACC called: {name}")


def test_no_acc_calls(clock, monkeypatch):
    import requests

    def boom(*a, **k):
        raise AssertionError("network call from the view service")

    monkeypatch.setattr(requests.Session, "request", boom)
    store = seed(InMemoryStore(now=clock))
    store.acc = ExplodingAcc()  # nothing in the view path may reach for a client
    svc = ViewService(store, P)
    assert not any(isinstance(v, ExplodingAcc) for v in vars(svc).values())
    res = svc.get_view("INC 3", ALICE)
    r = res["items"][0]
    svc.decide("INC 3", r["id"], "rejected", None, r["signature"], ALICE)
    svc.mark_seen("INC 3", ALICE, res["generatedAt"])
    svc.get_view("INC 3", ALICE, q="Penthouse")

    # disconnected ACC and no type snapshot degrade to warnings, rows still served
    store.clear_connection(P)
    store.set_config(P, "rfi_types", {})
    res = svc.get_view("INC 3", ALICE)
    assert "ACC disconnected — ask an admin" in res["warnings"]
    assert "RFI types not synced yet" in res["warnings"]
    assert len(res["items"]) + len(res["review"]) + len(res["rejected"]) > 0


def test_never_connected_serves_empty_with_warning(memory_store):
    svc = ViewService(memory_store, P)
    res = svc.get_view("INC 3", ALICE)
    assert res["items"] == res["review"] == res["rejected"] == []
    assert "ACC disconnected — ask an admin" in res["warnings"]
    assert "RFI types not synced yet" in res["warnings"]


def test_sync_health_warnings(clock, memory_store):
    store = seed(memory_store)
    store.upsert_search_rows(P, [fx.make_rfi(title="INC 3 - search only")])  # no detail yet
    svc = ViewService(store, P)
    res = svc.get_view("INC 3", ALICE)
    assert res["sync"]["stale"] is True
    assert any("stale" in w.lower() for w in res["warnings"])
    assert "details pending for 1 RFIs" in res["warnings"]

    for kind in ("incremental", "full"):
        store.start_sync(P, kind)
        store.finish_sync(P, kind, "ok", {}, [], None, clock())
    (pending,) = store.open_without_detail(P)
    store.upsert_detail_rows(P, [store.get_rfi(P, pending).data])
    res = svc.get_view("INC 3", ALICE)
    assert res["sync"]["stale"] is False
    assert res["warnings"] == []  # the flag-label note is for admins only
    assert svc.get_view("INC 3", ADMIN)["warnings"] == [FLAG_WARNING]
    assert res["generatedAt"] == clock().isoformat()
    assert isinstance(res["durationMs"], float)


def test_overdue_full_sync_is_not_a_user_warning(clock, memory_store):
    """Users see "stale" only when the changes-only sync is behind (what they look at). An overdue
    full sync stays visible to monitoring via sync.stale, not as a banner."""
    store = seed(memory_store)
    for kind in ("incremental", "full"):
        store.start_sync(P, kind)
        store.finish_sync(P, kind, "ok", {}, [], None, clock())
    clock.advance(hours=40)
    store.start_sync(P, "incremental")
    store.finish_sync(P, "incremental", "ok", {}, [], None, clock())
    svc = ViewService(store, P)
    res = svc.get_view("INC 3", ALICE)
    assert res["sync"]["stale"] is True  # full sync older than 36 h
    assert not any("stale" in w.lower() for w in res["warnings"])
    clock.advance(minutes=45)  # now the incremental is behind too
    assert any("stale" in w.lower() for w in svc.get_view("INC 3", ALICE)["warnings"])


def test_contract_keys_always_present(svc, store):
    r = row_of(svc.get_view("INC 3", ALICE), ID_00928)[1]
    svc.decide("INC 3", ID_00928, "rejected", None, r["signature"], ALICE)
    for view, fields in [("INC 3", None), ("INC 3", ["dueDate"]), ("INC 3", "title,nope"),
                         ("INC 3", []), ("INC 2", None)]:
        res = svc.get_view(view, ALICE, fields=fields)
        assert {"view", "increment", "generatedAt", "items", "review", "rejected",
                "warnings", "sync", "counts", "flagDefs"} <= set(res)
        assert set(res["counts"]) == {"items", "review", "rejected", "new", "updated"}
        assert set(res["sync"]) == {"running", "lastIncrementalSuccessAt", "lastFullSuccessAt",
                                    "lastError", "stale"}
        rows = res["items"] + res["review"] + res["rejected"]
        assert rows
        for row in rows:
            for k in ROW_META:
                assert k in row, (view, fields, k)
            assert isinstance(row["decisionStale"], bool)
            assert row["decision"] in ("accepted", "rejected", None)
            assert row["newState"] in ("new", "updated", None)
            assert row["matchedBy"] != "accepted"
        if fields == ["dueDate"]:
            assert all("dueDate" in row and "question" not in row for row in rows)
        if fields == "title,nope":
            assert all("nope" in row for row in rows)


def test_custom_attributes_flattened(svc):
    r = row_of(svc.get_view("INC 3", ALICE, fields=[fx.INCREMENT_ATTR]), ID_05887)[1]
    assert r[fx.INCREMENT_ATTR] == "INC 3"


def test_multi_increment_in_both_views(memory_store):
    # a question-only mention is a doubt (review) in each increment it names
    both = fx.make_rfi(title="Shared embed plates", question="Applies to INC2/3.")
    store = seed(memory_store, [both])
    svc = ViewService(store, P)
    for view in ("INC 2", "INC 3"):
        res = svc.get_view(view, ALICE)
        assert ids(res["review"]) == [both["id"]], view
    r = svc.get_view("INC 3", ALICE)["review"][0]
    svc.decide("INC 3", both["id"], "accepted", None, r["signature"], ALICE)
    assert ids(svc.get_view("INC 3", ALICE)["items"]) == [both["id"]]
    assert ids(svc.get_view("INC 2", ALICE)["review"]) == [both["id"]]  # per increment
    assert svc.get_view("INC 4", ALICE)["review"] == []


def test_unknown_view_404(svc):
    with pytest.raises(NotFound):
        svc.get_view("Bogus", ALICE)
    with pytest.raises(NotFound):
        svc.get_view("INC 7", ALICE)
    with pytest.raises(NotFound):
        svc.decide("Custom Search", ID_05887, "accepted", None, "x", ALICE)
    with pytest.raises(NotFound):
        svc.mark_seen("Bogus", ALICE, "2026-11-25T12:00:00+00:00")
    assert svc.get_view("inc3", ALICE)["increment"] == 3


# ====================================================================== flags / derived fields

IMPACT = "743dfa2d-01d5-405c-ac06-56636ca2ec4f"
REBAR = "00000000-0000-4000-8000-00000000a001"
FLAG_WARNING = "Orange flags need option labels — import an ACC RFI export"


def impact_rfi(**kw):
    return fx.make_rfi(title="INC 3 - flagged beam", rfiTypeId=fx.TYPE_INC3,
                       customAttributes=[fx.increment_attr(3), {"id": IMPACT, "values": [REBAR]}],
                       **kw)


def test_flags_inactive_until_labels_learned(memory_store):
    r = impact_rfi()
    store = seed(memory_store, [r])
    svc = ViewService(store, P)
    res = svc.get_view("INC 3", ADMIN)
    assert res["warnings"].count(FLAG_WARNING) == 1
    assert FLAG_WARNING not in svc.get_view("INC 3", ALICE)["warnings"]
    assert {d["key"]: d["active"] for d in res["flagDefs"]} == {
        "impacting_field": False, "inc3_field_ccd": False}
    assert set(res["flagDefs"][0]) == {"key", "label", "color", "active"}
    assert res["items"][0]["flags"] == []

    store.merge_attribute_labels(P, {IMPACT: "14 - Impact To Ongoing Work"},
                                 {IMPACT: {REBAR: "Rebar"}})
    res = svc.get_view("INC 3", ALICE)
    assert {d["key"]: d["active"] for d in res["flagDefs"]}["impacting_field"] is True
    (row,) = res["items"]
    assert row["flags"] == ["impacting_field"]
    searched = svc.get_view("INC 3", ALICE, q="flagged")
    assert searched["items"][0]["flags"] == ["impacting_field"]
    # learned option labels are used when flattening
    row = svc.get_view("INC 3", ALICE, fields=[IMPACT])["items"][0]
    assert row[IMPACT] == "Rebar"


def test_flags_on_review_and_rejected_rows(memory_store):
    r = fx.make_rfi(title="Review me", question="See INC 3.",  # question only: a doubt
                    customAttributes=[{"id": IMPACT, "values": [REBAR]}])
    store = seed(memory_store, [r])
    store.merge_attribute_labels(P, {IMPACT: "14 - Impact To Ongoing Work"},
                                 {IMPACT: {REBAR: "Rebar"}})
    svc = ViewService(store, P)
    res = svc.get_view("INC 3", ALICE)
    (row,) = res["review"]
    assert row["flags"] == ["impacting_field"]
    out = svc.decide("INC 3", r["id"], "rejected", None, row["signature"], ALICE)
    assert out["row"]["flags"] == ["impacting_field"]
    assert svc.get_view("INC 3", ALICE)["rejected"][0]["flags"] == ["impacting_field"]


def test_received_by_nya_field(memory_store):
    a = fx.make_rfi(title="INC 3 - a", rfiTypeId=fx.TYPE_INC3, openedAt="2026-02-01T00:00:00.000Z")
    b = fx.make_rfi(title="INC 3 - b", rfiTypeId=fx.TYPE_INC3)
    store = seed(memory_store, [a, b])
    store.set_activity_results(P, {a["id"]: (a["updatedAt"], fx.BASE_TIME)})
    svc = ViewService(store, P)
    rows = {r["id"]: r for r in svc.get_view("INC 3", ALICE, fields=["receivedByNyaAt"])["items"]}
    assert rows[a["id"]]["receivedByNyaAt"] == fx.BASE_TIME.isoformat()
    # no activity data yet: openedAt, else createdAt
    from backend.rfi_columns import parse_ts
    assert rows[b["id"]]["receivedByNyaAt"] == parse_ts(b["createdAt"]).isoformat()
    store.set_activity_results(P, {b["id"]: (b["updatedAt"], None)})
    rows = {r["id"]: r for r in svc.get_view("INC 3", ALICE, fields=["receivedByNyaAt"])["items"]}
    assert rows[b["id"]]["receivedByNyaAt"] == parse_ts(b["createdAt"]).isoformat()
    store.upsert_detail_rows(P, [{**a, "openedAt": "2026-02-01T00:00:00.000Z"}])
    store.set_activity_results(P, {a["id"]: (a["updatedAt"], None)})
    rows = {r["id"]: r for r in svc.get_view("INC 3", ALICE, fields=["receivedByNyaAt"])["items"]}
    assert rows[a["id"]]["receivedByNyaAt"] == "2026-02-01T00:00:00+00:00"
    # not requested: not computed
    assert "receivedByNyaAt" not in svc.get_view("INC 3", ALICE)["items"][0]


def test_responded_by_nya_field(memory_store):
    """NYA's first response at/after Received by NYA; blank without one (another person's
    response, or only NYA responses from before receipt); computed only when requested."""
    nya = lambda at: {"createdBy": fx.NYA_USER_ID, "createdAt": at, "text": "x"}  # noqa: E731
    other = {"createdBy": "U1", "createdAt": "2026-11-03T18:00:00.000Z", "text": "theirs"}
    a = fx.make_rfi(title="INC 3 - a", rfiTypeId=fx.TYPE_INC3,
                    responses=[other, nya("2026-11-12T18:00:00.000Z"),
                               nya("2026-11-05T18:00:00.000Z")])
    b = fx.make_rfi(title="INC 3 - b", rfiTypeId=fx.TYPE_INC3, responses=[other])
    c = fx.make_rfi(title="INC 3 - c", rfiTypeId=fx.TYPE_INC3,
                    responses=[nya("2026-10-20T18:00:00.000Z")])
    store = seed(memory_store, [a, b, c])
    store.set_activity_results(P, {x["id"]: (x["updatedAt"], fx.BASE_TIME) for x in (a, b, c)})
    svc = ViewService(store, P)
    rows = {r["id"]: r for r in
            svc.get_view("INC 3", ALICE, fields=["respondedByNyaAt"])["items"]}
    assert rows[a["id"]]["respondedByNyaAt"] == "2026-11-05T18:00:00+00:00"
    assert rows[b["id"]]["respondedByNyaAt"] is None
    assert rows[c["id"]]["respondedByNyaAt"] is None  # before Received by NYA
    assert "respondedByNyaAt" not in svc.get_view("INC 3", ALICE)["items"][0]
    # no Received by NYA at all (no derived date, openedAt or createdAt): blank, never
    # "any response"
    store.upsert_detail_rows(P, [{**a, "openedAt": None, "createdAt": None}])
    store.set_activity_results(P, {a["id"]: (a["updatedAt"], None)})
    row = {r["id"]: r for r in svc.get_view("INC 3", ALICE, fields=["receivedByNyaAt",
                                                              "respondedByNyaAt"])["items"]}[a["id"]]
    assert row["receivedByNyaAt"] is None and row["respondedByNyaAt"] is None


def test_inc3_log_field_on_request(memory_store):
    r = fx.make_rfi(customIdentifier="00316", title="INC 3 - Seq 15 - Beam",
                    rfiTypeId=fx.TYPE_INC3,
                    responses=[{"createdBy": fx.NYA_USER_ID, "createdAt": "2026-11-20T18:00:00.000Z",
                                "text": "[JB w/ DPOR SN] ACD required."}])
    store = seed(memory_store, [r])
    store.set_activity_results(P, {r["id"]: (r["updatedAt"], fx.BASE_TIME)})
    store.set_attachment_names(P, {r["id"]: ["SSK-316-01.pdf"]})
    svc = ViewService(store, P)
    (row,) = svc.get_view("INC 3", ALICE, fields=["inc3Log"])["items"]
    log = row["inc3Log"]
    assert log["RFI Number"] == "316" and log["SEQ"] == "15" and log["Engr"] == "JB"
    assert log["RFI Rec'd"] == "2026-11-01" and log["Returned"] == "2026-11-20"
    assert log["Days Held"] == 19 and log["SSK#"] == "SSK-316-01"
    assert log["INFO/NMA/ACD/RFI"] == "ACD"
    assert "inc3Log" not in svc.get_view("INC 3", ALICE, fields="*")["items"][0]


# ====================================================================== RFI detail (panel)

VENDOR_ATTR = "281a18b1-0f0a-441b-b5a8-cdb9059c7639"  # "Vendor's RFI Number" (free text)
UNNAMED_ATTR = "11111111-2222-4333-8444-555555555555"
LEARNED_ATTR = "743dfa2d-01d5-405c-ac06-56636ca2ec4f"


def test_rfi_detail_full_record(memory_store):
    rfi = fx.make_rfi(
        question="Line one\nLine two " + "x" * 600, rfiTypeId=fx.TYPE_INC3,
        locations=["l1"], attachmentsCount=2, virtualFolderUrn="urn:f1",
        customAttributes=[fx.increment_attr(3),
                          {"id": VENDOR_ATTR, "values": ["V-12"]},
                          {"id": UNNAMED_ATTR, "values": ["secret"]},
                          {"id": LEARNED_ATTR,
                           "values": ["opt-yes", "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"]},
                          {"id": "187a59c9-0c02-4722-a779-14e01fce52b0", "values": []}],
        responses=[{"id": "r1", "text": "Answer " + "y" * 900, "createdBy": "U1",
                    "status": "answered", "createdAt": "2026-11-02T00:00:00.000Z"}])
    store = seed(memory_store, [rfi])
    store.set_locations(P, {"l1": "Level 1 › Area A"})
    store.merge_attribute_labels(P, {LEARNED_ATTR: "14 - Impact To Ongoing Work"},
                                 {LEARNED_ATTR: {"opt-yes": "Yes"}})
    store.set_attachment_names(P, {rfi["id"]: ["A-101.pdf", "S-201.pdf"]})
    store.set_activity_results(P, {rfi["id"]: (rfi["updatedAt"], fx.BASE_TIME)})

    d = ViewService(store, P).rfi_detail(rfi["id"])

    assert d["rfi"]["id"] == rfi["id"]
    assert d["rfi"]["question"] == rfi["question"]  # full text, never clipped
    assert d["rfi"]["responses"][0]["text"] == rfi["responses"][0]["text"]
    assert d["rfi"]["locations"] == ["Level 1 › Area A"]
    assert "customAttributes" not in d["rfi"]
    # custom attributes only as labelled fields (no attribute ids as keys either)
    assert not any(k in d["rfi"] for k in (fx.INCREMENT_ATTR, VENDOR_ATTR, UNNAMED_ATTR))
    assert d["typeName"] == "INC 3 - Structural RFI"
    labels = [f["label"] for f in d["customFields"]]
    assert {"label": "Vendor's RFI Number", "value": "V-12"} in d["customFields"]
    assert {"label": "Increment", "value": "INC 3"} in d["customFields"]
    # learned names (not in the field list) come after the field-list ones
    assert d["customFields"][-1] == {"label": "14 - Impact To Ongoing Work",
                                     "value": "Yes, Unnamed option"}
    assert len(labels) == 3  # unnamed and empty attributes are hidden
    assert d["receivedByNyaAt"] == fx.BASE_TIME.isoformat()
    assert d["attachmentNames"] == ["A-101.pdf", "S-201.pdf"]
    assert [a["name"] for a in d["attachments"]] == ["A-101.pdf", "S-201.pdf"]
    assert len({a["ref"] for a in d["attachments"]}) == 2
    assert d["hasDetail"] is True
    assert "secret" not in str(d) and UNNAMED_ATTR not in str(d)


UUID_PDF = "5c84c8fa-0392-4b0b-a175-59178229cd8c.pdf"


def response_files(store, rid, people=None):
    """05369 shape: an original file in the folder, a response file under ACC's internal name
    whose real name is only in the attachment records."""
    from backend.attachments import file_entries
    folder = ["L2 HSS support.pdf", UUID_PDF, UUID_PDF.replace("5c84", "7e00")]
    records = [{"attachmentType": "rfiResponse", "displayName": "RFI-5369-NYA SSK.pdf",
                "domainEntityId": "resp-1", "fileName": UUID_PDF, "createdBy": "U1",
                "createdAt": "2026-11-20T18:00:00.000Z", "deletedAt": None}]
    store.set_attachment_names(P, {rid: folder}, files={rid: file_entries(folder, records)})
    if people:
        store.merge_people(P, people, "attachment")
    return folder


def test_rfi_detail_attachments_real_names_and_responses(memory_store):
    rfi = fx.make_rfi(responses=[{"id": "resp-1", "text": "See SSK", "createdBy": "U1",
                                  "createdAt": "2026-11-20T18:00:00.000Z"}])
    store = seed(memory_store, [rfi])
    folder = response_files(store, rfi["id"], {"U1": "Ann Lee"})
    d = ViewService(store, P).rfi_detail(rfi["id"])
    from backend.attachments import file_refs
    assert d["attachmentNames"] == ["L2 HSS support.pdf", "RFI-5369-NYA SSK.pdf",
                                    "Attachment 3.pdf"]
    assert d["attachments"] == [
        {"name": "L2 HSS support.pdf", "ref": file_refs(folder)[0], "kind": None,
         "responseId": None, "addedBy": None, "addedAt": None},
        {"name": "RFI-5369-NYA SSK.pdf", "ref": file_refs(folder)[1], "kind": "response",
         "responseId": "resp-1", "addedBy": "Ann Lee", "addedAt": "2026-11-20T18:00:00.000Z"},
        {"name": "Attachment 3.pdf", "ref": file_refs(folder)[2], "kind": None,
         "responseId": None, "addedBy": None, "addedAt": None}]
    assert all("createdBy" not in a for a in d["attachments"])  # people as names only


def test_rfi_detail_read_folder_without_files(memory_store):
    rfi = fx.make_rfi()
    store = seed(memory_store, [rfi])
    store.set_attachment_names(P, {rfi["id"]: []}, files={rfi["id"]: []})
    d = ViewService(store, P).rfi_detail(rfi["id"])
    assert d["attachments"] == [] and d["attachmentNames"] == []  # read: no files


def test_inc3_log_ssk_from_real_names(memory_store):
    r = fx.make_rfi(customIdentifier="05369", title="INC 3 - Seq 15 - Beam",
                    rfiTypeId=fx.TYPE_INC3)
    store = seed(memory_store, [r])
    response_files(store, r["id"])
    (row,) = ViewService(store, P).get_view("INC 3", ALICE, fields=["inc3Log"])["items"]
    assert row["inc3Log"]["SSK#"] == "RFI-5369-NYA SSK"


def test_rfi_detail_custom_fields_follow_field_list_order(memory_store):
    rfi = fx.make_rfi(customAttributes=[{"id": VENDOR_ATTR, "values": ["V-1"]},
                                        fx.increment_attr(3)])
    store = seed(memory_store, [rfi])
    d = ViewService(store, P).rfi_detail(rfi["id"])
    # fieldList.json lists Increment before Vendor's RFI Number
    assert [f["label"] for f in d["customFields"]] == ["Increment", "Vendor's RFI Number"]


def test_rfi_detail_unknown_type_and_no_derived(memory_store):
    rfi = fx.make_rfi(rfiTypeId="99999999-0000-4000-8000-000000000000")
    store = seed(memory_store, [rfi])
    d = ViewService(store, P).rfi_detail(rfi["id"])
    assert d["typeName"] is None  # never the id
    assert d["attachmentNames"] is None  # folder not read yet
    assert d["attachments"] is None
    from backend.rfi_columns import parse_ts
    assert d["receivedByNyaAt"] == parse_ts(rfi["createdAt"]).isoformat()  # same fallback as views


def test_rfi_detail_not_found(memory_store):
    mine, theirs, gone = fx.make_rfi(), fx.make_rfi(), fx.make_rfi()
    store = seed(memory_store, [mine, gone])
    store.upsert_detail_rows("other-1", [theirs])
    store.mark_deleted(P, {gone["id"]})
    svc = ViewService(store, P)
    for rid in (theirs["id"], gone["id"], "no-such-id", ""):
        with pytest.raises(NotFound):
            svc.rfi_detail(rid)
    assert svc.rfi_detail(mine["id"])["rfi"]["id"] == mine["id"]


def test_rfi_detail_any_project_rfi_not_only_table_scope(memory_store):
    """The project is the access boundary; the table scope (open, assigned to NYA) is a filter."""
    closed = fx.make_rfi(status="closed", assignedTo=[{"id": fx.OTHER_USER_ID, "type": "user"}])
    store = seed(memory_store, [closed])
    assert ViewService(store, P).rfi_detail(closed["id"])["rfi"]["status"] == "closed"


def test_find_rfis_any_project_rfi_by_number(memory_store):
    """Closed and out-of-scope RFIs are found too (they are in no view); ids only to open."""
    closed = fx.make_rfi(customIdentifier="02027", title="Door hardware", status="closed",
                         assignedTo=[{"id": fx.OTHER_USER_ID, "type": "user"}])
    rev = fx.make_rfi(customIdentifier="02027.1", title="Door hardware rev", status="openRev1")
    odd = fx.make_rfi(customIdentifier="02028", title=None, status="someNewState")
    gone, theirs = fx.make_rfi(customIdentifier="02029"), fx.make_rfi(customIdentifier="02027")
    store = seed(memory_store, [closed, rev, odd, gone])
    store.mark_deleted(P, {gone["id"]})
    store.upsert_detail_rows("other-1", [theirs])
    svc = ViewService(store, P)
    assert svc.find_rfis(" 2027 ") == [
        {"id": closed["id"], "number": "02027", "title": "Door hardware", "status": "Closed",
         "match": "exact"},
        {"id": rev["id"], "number": "02027.1", "title": "Door hardware rev",
         "status": "Open (Rev. 1)", "match": "suffix"}]
    assert [f["number"] for f in svc.find_rfis("0202")] == ["02027", "02028", "02027.1"]
    assert svc.find_rfis("2028")[0] == {"id": odd["id"], "number": "02028", "title": "",
                                        "status": "Some new state", "match": "exact"}
    assert svc.find_rfis("2029") == []
    for bad in ("", "  ", "20%", "x" * 41):
        with pytest.raises(ValueError):
            svc.find_rfis(bad)


def test_rfi_detail_activity_and_comments(memory_store):
    rfi = fx.make_rfi(commentsCount=1)
    store = seed(memory_store, [rfi])
    d = ViewService(store, P).rfi_detail(rfi["id"])
    assert d["activity"] is None and d["comments"] is None  # never read by a sync yet
    store.merge_people(P, {"U1": "Ann Arch"}, "export")
    store.set_locations(P, {"l1": "Level 1"})
    store.set_activity_log(P, {rfi["id"]: (rfi["updatedAt"], None, [
        {"published": "2026-11-02T10:00:00Z", "verb": "update", "actor": {"id": "U1"},
         "differences": [{"propertyName": "rfiTypeId", "newValue": fx.TYPE_INC3},
                         {"propertyName": "locations", "newValue": ["l1"]},
                         {"customAttributeId": fx.INCREMENT_ATTR,
                          "newValue": ["aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"]}]}])})
    store.set_rfi_comments(P, {rfi["id"]: ("sig", [
        {"id": "c1", "body": "See SK-1", "createdBy": "U1", "createdAt": "2026-11-03T00:00:00Z"},
        {"id": "c2", "body": "Ok", "createdBy": "U-nobody", "createdAt": "2026-11-04T00:00:00Z"}])})
    d = ViewService(store, P).rfi_detail(rfi["id"])
    (entry,) = d["activity"]
    assert entry["who"] == "Ann Arch" and entry["action"] == "Updated"
    assert {c["field"]: c["to"] for c in entry["changes"]} == {
        "Type": "INC 3 - Structural RFI", "Locations": "Level 1",
        "Increment": "Unnamed option"}
    assert [(c["who"], c["text"]) for c in d["comments"]] == [(None, "Ok"),
                                                              ("Ann Arch", "See SK-1")]
    text = str(d["activity"]) + str(d["comments"])
    for raw in ("U1", "U-nobody", fx.TYPE_INC3, fx.INCREMENT_ATTR, "aaaaaaaa", "'l1'"):
        assert raw not in text, raw


@pytest.mark.parametrize("fields", ["*", "question,officialResponse,suggestedAnswer,responses"])
def test_view_rows_mentions_named_without_changing_stored_data(memory_store, fields, monkeypatch):
    from copy import deepcopy
    from unittest.mock import Mock

    mention = '@{"type":"user","id":"mention-user-id","name":"Old Name"}'
    rfi = fx.make_rfi(
        rfiTypeId=fx.TYPE_INC3,
        question="Q " + mention, officialResponse="OR " + mention,
        suggestedAnswer='Ask @{"type":"user","id":"missing-user"}',
        responses=[{"id": "r1", "text": "R " + mention},
                   {"text": '@{"type":"user","name":"Embedded Name"}'},
                   {"text": "Plain text"}, {"text": None}],
    )
    store = seed(memory_store, [rfi, {**rfi, "id": "second-rfi"}])
    store.merge_people(P, {"mention-user-id": "Current Name"}, "export")
    original = deepcopy(store.get_rfi(P, rfi["id"]).data)
    get_people = Mock(wraps=store.get_people)
    monkeypatch.setattr(store, "get_people", get_people)

    result = ViewService(store, P).get_view("INC 3", ALICE, fields=fields)

    assert len(result["items"]) == 2
    for row in result["items"]:
        assert row["question"] == "Q @Current Name"
        assert row["officialResponse"] == "OR @Current Name"
        assert row["suggestedAnswer"] == "Ask @Unknown user"
        assert [r["text"] for r in row["responses"]] == [
            "R @Current Name", "@Embedded Name", "Plain text", None]
        assert "mention-user-id" not in str(row)
        assert "missing-user" not in str(row)
    get_people.assert_called_once_with(P)
    assert store.get_rfi(P, rfi["id"]).data == original


@pytest.mark.parametrize("use_response", [False, True])
def test_view_inc3_log_mentions_named(memory_store, use_response):
    mention = '@{"type":"user","id":"mention-user-id","name":"Tommy Thompson"}'
    rfi = fx.make_rfi(rfiTypeId=fx.TYPE_INC3, officialResponse="OR " + mention, responses=[{
        "text": "R " + mention, "createdBy": fx.NYA_USER_ID,
        "createdAt": "2026-11-03T00:00:00Z",
    }] if use_response else [])
    store = seed(memory_store, [rfi])

    result = ViewService(store, P).get_view("INC 3", ALICE, fields="inc3Log")

    row, = result["items"]
    assert row["inc3Log"]["Response"] == (
        "R @Tommy Thompson" if use_response else "OR @Tommy Thompson")
    assert "mention-user-id" not in str(row)


def test_view_rows_without_mentions_do_not_load_people(memory_store, monkeypatch):
    from unittest.mock import Mock

    rfi = fx.make_rfi(rfiTypeId=fx.TYPE_INC3, question="Plain question", officialResponse=None,
                      suggestedAnswer="Email a@b.com", responses=[{"text": "Plain response"}])
    store = seed(memory_store, [rfi])
    get_people = Mock(wraps=store.get_people)
    monkeypatch.setattr(store, "get_people", get_people)

    row, = ViewService(store, P).get_view("INC 3", ALICE, fields="*")["items"]

    assert row["question"] == rfi["question"]
    assert row["officialResponse"] is None
    assert row["suggestedAnswer"] == rfi["suggestedAnswer"]
    assert row["responses"] == rfi["responses"]
    get_people.assert_not_called()


def test_rfi_detail_mentions_named_in_text(memory_store):
    m = '@{"type": "user", "id": "WSF2QNFAP6BDM75Y", "name": "Tommy Thompson"}'
    rfi = fx.make_rfi(question="Q " + m, officialResponse="OR " + m,
                      responses=[{"id": "r1", "text": "R " + m, "createdBy": "U1"}])
    store = seed(memory_store, [rfi])
    store.set_rfi_comments(P, {rfi["id"]: ("sig", [
        {"id": "c1", "body": m + " note", "createdBy": "U1",
         "createdAt": "2026-11-03T00:00:00Z"}])})
    d = ViewService(store, P).rfi_detail(rfi["id"])
    assert d["rfi"]["question"] == "Q @Tommy Thompson"
    assert d["rfi"]["officialResponse"] == "OR @Tommy Thompson"
    assert d["rfi"]["responses"][0]["text"] == "R @Tommy Thompson"
    assert d["comments"][0]["text"] == "@Tommy Thompson note"
    assert "WSF2QNFAP6BDM75Y" not in str(d)
    # the stored RFI is unchanged
    assert "WSF2QNFAP6BDM75Y" in store.get_rfi(P, rfi["id"]).data["responses"][0]["text"]


# ====================================================================== field catalog (Task 8)

NEW_INC_OPT = "99999999-0000-4000-8000-0000000000c2"  # an Increment option the field list lacks


def name_catalog(store, fields=None, options=None):
    if store.get_project(P) is None:
        store.create_project(P, "Views", "acc", "x@nyase.com")
        force_conditions_mode(store, P, "legacy")  # legacy path until Phase C
    store.set_catalog_names(P, "rfi", "import", fields or {}, options or {}, "test")
    return store.get_catalog(P, "rfi")["version"]


def test_increment_options_stay_field_list_only(memory_store):
    """User decision: Increment options come from the field list until piece 3, whatever the
    catalog says. A catalog-named option the field list lacks, an unnamed (discovered) option
    and a renamed field-list option give no new dropdown evidence; the field list's own
    options still do, under their field-list names."""
    from backend.store import DiscoveredField
    unnamed = "99999999-0000-4000-8000-0000000000c3"
    new_named = fx.make_rfi(customAttributes=[
        {"id": fx.INCREMENT_ATTR, "values": [NEW_INC_OPT]}])
    new_unnamed = fx.make_rfi(customAttributes=[
        {"id": fx.INCREMENT_ATTR, "values": [unnamed]}])
    listed = fx.make_rfi(customAttributes=[fx.increment_attr(2)])
    store = seed(memory_store, [new_named, new_unnamed, listed])
    store.create_project(P, "Views", "acc", "x@nyase.com")
    force_conditions_mode(store, P, "legacy")  # legacy path until Phase C
    store.record_discovered(P, "rfi", {fx.INCREMENT_ATTR: DiscoveredField(
        {"options"}, {unnamed, NEW_INC_OPT, fx.INCREMENT_OPTIONS[2]})}, fx.BASE_TIME)
    name_catalog(store, {fx.INCREMENT_ATTR: "Increment"},
                 {fx.INCREMENT_ATTR: {NEW_INC_OPT: "INC 2",
                                      fx.INCREMENT_OPTIONS[2]: "INC 5"}})
    for source in ("catalog", "legacy"):
        svc = ViewService(store, P, catalog_source=source)
        res = svc.get_view("INC 2", ALICE)
        shown = {r["id"] for b in ("items", "review", "rejected") for r in res[b]}
        assert shown == {listed["id"]}, source
        res5 = svc.get_view("INC 5", ALICE)
        assert not any(res5[b] for b in ("items", "review", "rejected")), source


OTHER_INC_ATTR = "99999999-0000-4000-8000-0000000000d1"  # another project's Increment field
OTHER_INC3_OPT = "99999999-0000-4000-8000-0000000000d3"


def test_increment_field_found_by_name(memory_store):
    """The Increment field is the catalog's field named "Increment" (folded), whatever its id:
    another project's id with its catalog option names places the RFI; with no field of that
    name (or several) the dropdown gives no evidence and the view says so."""
    from backend.store import DiscoveredField
    from backend.views import ViewService as VS
    other = fx.make_rfi(customAttributes=[{"id": OTHER_INC_ATTR, "values": [OTHER_INC3_OPT]}])
    ucsf = fx.make_rfi(customAttributes=[fx.increment_attr(3)])
    store = seed(memory_store, [other, ucsf])
    store.create_project(P, "Views", "acc", "x@nyase.com")
    force_conditions_mode(store, P, "legacy")  # legacy path until Phase C
    store.record_discovered(P, "rfi", {
        OTHER_INC_ATTR: DiscoveredField({"options"}, {OTHER_INC3_OPT}),
        fx.INCREMENT_ATTR: DiscoveredField({"options"}, {fx.INCREMENT_OPTIONS[3]})},
        fx.BASE_TIME)

    def shown(names):
        name_catalog(store, names, {OTHER_INC_ATTR: {OTHER_INC3_OPT: "INC 3"}})
        res = VS(store, P, catalog_source="catalog").get_view("INC 3", ALICE)
        return {r["id"] for b in ("items", "review") for r in res[b]}, res["warnings"]

    ids, warnings = shown({OTHER_INC_ATTR: "  increment ", fx.INCREMENT_ATTR: "Old increment"})
    assert ids == {other["id"]} and not any("Increment field" in w for w in warnings)
    ids, warnings = shown({OTHER_INC_ATTR: "Phase", fx.INCREMENT_ATTR: "Increment"})
    assert ids == {ucsf["id"]}  # the field list's own options for UCSF's key
    ids, warnings = shown({OTHER_INC_ATTR: "Phase", fx.INCREMENT_ATTR: "Stage"})
    assert ids == set()
    assert ("The Increment field isn't used to place RFIs: no field named \"Increment\" in "
            "this project") in warnings
    ids, warnings = shown({OTHER_INC_ATTR: "Increment", fx.INCREMENT_ATTR: "01 - Increment"})
    assert ids == set()
    assert any("several fields are named \"Increment\"" in w for w in warnings)


def test_view_catalog_source_catalog_uses_db_names(memory_store):
    # placed by its type: the Increment field is not named in this catalog
    rfi = fx.make_rfi(rfiTypeId=fx.TYPE_INC3, customAttributes=[fx.increment_attr(3),
                                        {"id": VENDOR_ATTR, "values": ["V-7"]},
                                        {"id": LEARNED_ATTR, "values": ["opt-yes"]}])
    store = seed(memory_store, [rfi])
    v = name_catalog(store, {VENDOR_ATTR: "Vendor ref", LEARNED_ATTR: "Impact"},
                     {LEARNED_ATTR: {"opt-yes": "Rebar"}})
    svc = ViewService(store, P, catalog_source="catalog")
    d = svc.rfi_detail(rfi["id"])
    # Increment is not in this project's catalog yet: not shown (no field-list names here)
    assert d["customFields"] == [{"label": "Impact", "value": "Rebar"},
                                 {"label": "Vendor ref", "value": "V-7"}]
    store.update_catalog_field(P, "rfi", VENDOR_ATTR, name="Vendor RFI no.",
                               expected_version=v, by="test")
    labels = [f["label"] for f in svc.rfi_detail(rfi["id"])["customFields"]]
    assert labels == ["Impact", "Vendor RFI no."]
    row = row_of(svc.get_view("INC 3", ALICE, fields=[LEARNED_ATTR]), rfi["id"])[1]
    assert row[LEARNED_ATTR] == "Rebar"
    # the legacy source (default) still reads the field list + learned labels only
    legacy = [f["label"] for f in ViewService(store, P).rfi_detail(rfi["id"])["customFields"]]
    assert legacy == ["Increment", "Vendor's RFI Number"]


def test_rfi_detail_hides_hidden_custom_field(memory_store):
    rfi = fx.make_rfi(customAttributes=[{"id": VENDOR_ATTR, "values": ["V-7"]},
                                        {"id": LEARNED_ATTR, "values": ["free text"]}])
    store = seed(memory_store, [rfi])
    v = name_catalog(store, {VENDOR_ATTR: "Vendor ref", LEARNED_ATTR: "Impact"})
    store.update_catalog_field(P, "rfi", VENDOR_ATTR, hidden=True, expected_version=v,
                               by="test")
    d = ViewService(store, P, catalog_source="catalog").rfi_detail(rfi["id"])
    assert d["customFields"] == [{"label": "Impact", "value": "free text"}]
    assert "V-7" not in str(d)


def test_view_source_follows_env(memory_store, monkeypatch):
    rfi = fx.make_rfi(customAttributes=[{"id": VENDOR_ATTR, "values": ["V-7"]}])
    store = seed(memory_store, [rfi])
    name_catalog(store, {VENDOR_ATTR: "Vendor ref"})
    svc = ViewService(store, P)
    assert svc.rfi_detail(rfi["id"])["customFields"][0]["label"] == "Vendor's RFI Number"
    monkeypatch.setenv("FIELD_CATALOG_SOURCE", "catalog")
    assert svc.rfi_detail(rfi["id"])["customFields"][0]["label"] == "Vendor ref"


def test_legacy_detail_order_is_field_list_then_learned_by_name(memory_store):
    """The legacy source keeps today's detail-panel order exactly: field-list custom fields in
    file order, then learned names alphabetically with ACC's "NN - " prefix ignored."""
    zeta, alpha = "aaaaaaaa-0000-4000-8000-000000000001", "aaaaaaaa-0000-4000-8000-000000000002"
    rfi = fx.make_rfi(customAttributes=[
        {"id": zeta, "values": ["z"]}, {"id": alpha, "values": ["a"]},
        {"id": VENDOR_ATTR, "values": ["V-1"]},
        {"id": "eb5a579a-543a-4241-ac84-c12be28a7d67", "values": ["CCD-1"]},
        {"id": "7f2e3e37-8f64-47ef-b757-e53abab77e09", "values": ["free"]}])
    store = seed(memory_store, [rfi])
    store.merge_attribute_labels(P, {zeta: "01 - Zeta", alpha: "02 - Alpha"}, {})
    labels = [f["label"] for f in ViewService(store, P).rfi_detail(rfi["id"])["customFields"]]
    assert labels == ["CCD #, NMA/ACD #", "AHJ", "Vendor's RFI Number", "02 - Alpha",
                      "01 - Zeta"]


def test_legacy_context_equals_field_helpers(memory_store):
    """Legacy source: cell and flag names are exactly today's `fields` helpers' maps."""
    from backend.fields import attribute_labels, option_labels
    store = seed(memory_store)
    store.merge_attribute_labels(
        P, {LEARNED_ATTR: "14 - Impact To Ongoing Work", fx.INCREMENT_ATTR: "Learned name"},
        {LEARNED_ATTR: {REBAR: "Rebar"},
         fx.INCREMENT_ATTR: {NEW_INC_OPT: "INC 9", fx.INCREMENT_OPTIONS[3]: "Renamed"}})
    learned = store.get_attribute_labels(P)
    ctx = ViewService(store, P)._context()
    assert ctx["option_map"] == option_labels(learned)
    assert ctx["catalog"].attribute_names() == attribute_labels(learned)
    assert ctx["options"] == increment_options(fx.INCREMENT_ATTR)


def test_catalog_built_once_per_request(memory_store, monkeypatch):
    from backend import views
    calls = []
    real = views.load_catalog

    def counting(*a, **kw):
        calls.append(1)
        return real(*a, **kw)

    monkeypatch.setattr(views, "load_catalog", counting)
    rfis = [fx.make_rfi(title=f"INC 3 - beam {i}") for i in range(5)]
    store = seed(memory_store, rfis)
    svc = ViewService(store, P)
    res = svc.get_view("INC 3", ALICE, fields="*")
    assert len(res["review"]) + len(res["items"]) == 5 and len(calls) == 1
    calls.clear()
    svc.rfi_detail(rfis[0]["id"])
    assert len(calls) == 1
    calls.clear()
    bucket = "items" if res["items"] else "review"
    r = res[bucket][0]
    svc.decide("INC 3", r["id"], "accepted", r["decisionVersion"], r["signature"], ALICE)
    assert len(calls) == 1


def test_highlight_source_override_not_persisted(memory_store):
    """`highlight_source=` is in-process only: the project's stored source is unchanged and a
    service without the override reads it per request (switching needs no rebuild)."""
    r = impact_rfi()
    store = seed(memory_store, [r])
    store.create_project(P, "Proj", "acc", "test@nya.com")
    force_conditions_mode(store, P, "legacy")  # legacy path until Phase C
    store.set_highlight_source(P, "legacy", by="test@nya.com")
    store.merge_attribute_labels(P, {IMPACT: "14 - Impact To Ongoing Work"},
                                 {IMPACT: {REBAR: "Rebar"}})
    rule = store.create_highlight_rule(
        P, "rfi", name="Rebar", color="red", by="test@nya.com",
        condition={"v": 1, "kind": "rfi",
                   "root": {"all": [{"field": IMPACT, "op": "in", "values": [REBAR]}]}})
    plain = ViewService(store, P)
    assert plain.get_view("INC 3", ALICE)["items"][0]["flags"] == ["impacting_field"]
    override = ViewService(store, P, highlight_source="rules")
    res = override.get_view("INC 3", ALICE)
    assert res["items"][0]["flags"] == [rule["id"]]
    assert [d["key"] for d in res["flagDefs"]] == [rule["id"]]
    assert store.get_project(P)["highlight_source"] == "legacy"
    assert plain.get_view("INC 3", ALICE)["items"][0]["flags"] == ["impacting_field"]
    # the stored source is read per request: a switch needs no rebuild
    store.set_highlight_source(P, "rules", by="test@nya.com")
    assert plain.get_view("INC 3", ALICE)["items"][0]["flags"] == [rule["id"]]


def test_get_view_reads_the_project_row_once(store, monkeypatch):
    """The by-name view reads `projects` once per request (mode + highlight source share it):
    every extra read is a database round trip on each table load."""
    svc = ViewService(store, P)
    calls = []
    real = store.get_project
    monkeypatch.setattr(store, "get_project", lambda pid: calls.append(pid) or real(pid))
    svc.get_view("INC 3", ALICE)
    assert len(calls) == 1


def test_mark_seen_returns_previous_and_undo(clock, svc, store):
    from backend.rfi_columns import parse_ts

    first = svc.mark_seen("INC 3", ALICE, clock())
    assert first == {"previous": None, "cutoff": clock().isoformat(), "undoable": True}
    clock.advance(minutes=5)
    # a cutoff after "now" is clamped: the answer is what was stored, not what was asked
    second = svc.mark_seen("INC 3", ALICE, clock() + timedelta(hours=1))
    assert second == {"previous": first["cutoff"], "cutoff": clock().isoformat(),
                      "undoable": True}
    assert svc.undo_seen("INC 3", ALICE, second["cutoff"], second["previous"]) is True
    assert store.get_last_seen(P, ALICE.oid, "INC 3") == parse_ts(first["cutoff"])
    assert svc.undo_seen("INC 3", ALICE, second["cutoff"], second["previous"]) is False
    assert svc.undo_seen("INC 3", ALICE, first["cutoff"], None) is True
    assert store.get_last_seen(P, ALICE.oid, "INC 3") is None
    for cutoff, previous in (("nope", None), (first["cutoff"], "nope"),
                             (first["cutoff"], first["cutoff"]), (None, None)):
        with pytest.raises(ValueError):
            svc.undo_seen("INC 3", ALICE, cutoff, previous)


def test_backwards_mark_is_not_undoable(clock, svc, store):
    stored = svc.mark_seen("INC 3", ALICE, clock())["cutoff"]
    stale = svc.mark_seen("INC 3", ALICE, clock() - timedelta(hours=1))  # an older tab
    assert stale == {"previous": stored, "cutoff": stored, "undoable": False}
    with pytest.raises(ValueError):  # previous == cutoff: never a valid undo
        svc.undo_seen("INC 3", ALICE, stale["cutoff"], stale["previous"])
    assert store.get_last_seen(P, ALICE.oid, "INC 3") == clock()
