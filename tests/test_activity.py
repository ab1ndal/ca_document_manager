"""Activity log: pure helpers, the ACC client call, and the capped sync crawl (fakes only)."""
from __future__ import annotations


from backend import sync
from backend.activity import (activity_signature, harvest_people, received_at,
                              received_fallback)
from backend.errors import AccError
from backend.rfi_columns import parse_ts
from backend.sync import NO_PICK_CHECK, run_sync
from tests import fixtures as fx
from tests.fakes import FakeAcc, FakeHttp, InMemoryStore
from tests.test_acc_client import make_client

PID = fx.PROJECT_ID
NYA = fx.NYA_USER_ID


def entry(published, *, actor=("ACT1", "Ann Actor"), diffs=(), snapshot=None, **kw):
    e = {"id": f"a-{published}", "published": published, "verb": "update", "model": "rfi",
         "actor": {"id": actor[0], "displayName": actor[1], "name": actor[1],
                   "objectType": "user"},
         "differences": list(diffs), "rfi": snapshot or {}}
    e.update(kw)
    return e


def assign(*ids):
    return {"propertyName": "assignedTo", "oldValue": [],
            "newValue": [{"id": i, "type": "user"} for i in ids]}


# ====================================================================== pure

def test_harvest_people_actor_nested_and_companies():
    acts = [
        entry("2026-01-02T00:00:00Z", snapshot={
            "id": "rfi-1", "title": "t",
            "answeredBy": {"oxygenId": "OXY1", "id": "MEM1", "name": "Bo Answer",
                           "companyName": "HBW", "type": "user"},
            "assignedTo": [{"id": "U9", "type": "user", "name": "Cy Assignee"},
                           {"id": "R1", "type": "role", "name": "Architect"}],
            "locations": [{"id": "L1", "name": "Level 1"}],
        }),
        entry("2026-01-01T00:00:00Z", actor=("ACT1", "Old Name")),
        {"published": "x", "actor": {"id": "", "name": "Nobody"}},
        "garbage",
    ]
    names, companies = harvest_people(acts)
    assert names["ACT1"] == "Ann Actor"  # newest entry wins
    assert names["OXY1"] == names["MEM1"] == "Bo Answer"
    assert names["U9"] == "Cy Assignee"
    assert "R1" not in names and "L1" not in names and "rfi-1" not in names
    assert companies == {"OXY1": "HBW", "MEM1": "HBW"}


def test_received_at_earliest_assignment_to_nya():
    acts = [
        entry("2026-03-05T10:00:00Z", diffs=[assign(NYA)]),
        entry("2026-03-01T10:00:00Z", diffs=[assign("OTHER")]),
        entry("2026-03-03T10:00:00Z", snapshot={"assignedTo": [{"id": NYA, "type": "user"}]}),
        entry("2026-03-04T10:00:00Z", diffs=[{"customAttributeId": "x", "newValue": NYA}]),
    ]
    assert received_at(acts, NYA) == parse_ts("2026-03-03T10:00:00Z")
    assert received_at(acts, None) is None
    assert received_at([entry("2026-03-01T00:00:00Z", diffs=[assign("OTHER")])], NYA) is None
    # newValue as a plain id string, odd published values are skipped
    assert received_at([entry("2026-03-09T00:00:00Z", diffs=[
        {"propertyName": "assignedTo", "newValue": f"{NYA},X"}]),
        entry("not-a-date", diffs=[assign(NYA)])], NYA) == parse_ts("2026-03-09T00:00:00Z")


def test_signature_and_fallback():
    assert activity_signature({"updatedAt": "2026-01-01T00:00:00.000Z"}) == "2026-01-01T00:00:00.000Z"
    assert activity_signature({}) is None
    t = parse_ts("2026-01-05T00:00:00Z")
    assert received_fallback({"openedAt": "2026-01-02T00:00:00Z"}, t) == t
    assert received_fallback({"openedAt": "2026-01-02T00:00:00Z",
                              "createdAt": "2026-01-01T00:00:00Z"}, None) == parse_ts(
        "2026-01-02T00:00:00Z")
    assert received_fallback({"createdAt": "2026-01-01T00:00:00Z"}, None) == parse_ts(
        "2026-01-01T00:00:00Z")
    assert received_fallback({}, None) is None


# ====================================================================== client

def test_client_rfi_activities_follows_next_token():
    pages = {
        None: {"results": [{"id": "a1"}], "pagination": {"limit": 50, "nextToken": "T2",
                                                         "nextUrl": "https://x?nextToken=T2"}},
        "T2": {"results": [{"id": "a2"}], "pagination": {"limit": 50, "nextToken": None}},
    }

    def handler(method, url, headers, params, json, data):
        return 200, pages[(params or {}).get("nextToken")]

    http = FakeHttp().route("GET", "/activities", handler)
    got = make_client(http).rfi_activities("rfi/1")
    assert [a["id"] for a in got] == ["a1", "a2"]
    first, second = http.calls
    assert first["url"].endswith("construction/rfis/v3/projects/proj-1/rfis/rfi%2F1/activities")
    assert first["params"]["limit"] == 50 and "nextToken" not in first["params"]
    assert second["params"]["nextToken"] == "T2"


def test_client_rfi_activities_offset_paging_and_page_cap():
    acts = [{"id": f"a{i}"} for i in range(120)]

    def handler(method, url, headers, params, json, data):
        off, lim = int(params.get("offset", 0)), int(params["limit"])
        return 200, {"results": acts[off:off + lim],
                     "pagination": {"limit": lim, "offset": off, "totalResults": len(acts)}}

    http = FakeHttp().route("GET", "/activities", handler)
    assert len(make_client(http).rfi_activities("r")) == 120
    assert [c["params"].get("offset", 0) for c in http.calls] == [0, 50, 100]

    # a token that never ends stops at the page cap
    http = FakeHttp().route("GET", "/activities", lambda *_: (200, {
        "results": [{"id": "x"}], "pagination": {"nextToken": "same"}}))
    make_client(http).rfi_activities("r")
    assert len(http.calls) <= 2  # a repeated token ends paging


# ====================================================================== sync crawl

def make_env(clock, rfis=()):
    store = InMemoryStore(now=clock)
    store.create_project(PID, "Project", "acc", "a@nya.com")  # a synced project has a row
    store.replace_connection(PID, "access", "refresh", 3600, NYA, "NYA")
    acc = FakeAcc(rfis, types=fx.RFI_TYPES, now=clock)
    return store, acc


def activity_calls(acc):
    return [arg for name, arg in acc.calls if name == "rfi_activities"]


def test_full_sync_reads_activities_people_and_received(clock):
    r1 = fx.make_rfi()
    r2 = fx.make_rfi(status="closed", assignedTo=[{"id": fx.OTHER_USER_ID, "type": "user"}])
    store, acc = make_env(clock, [r1, r2])
    acc.activities[r1["id"]] = [
        entry("2026-02-01T08:00:00Z", actor=("P1", "Pat One"), diffs=[assign(NYA)],
              snapshot={"answeredBy": {"id": "P2", "name": "Bea Two", "companyName": "HBW",
                                       "type": "user"}})]
    acc.activities[r2["id"]] = [entry("2026-02-02T08:00:00Z", actor=("P3", "Cy Three"))]
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] == "ok", res
    assert sorted(activity_calls(acc)) == sorted([r1["id"], r2["id"]])
    assert res["counts"]["activity_rfis"] == 2
    people = store.get_people(PID)
    assert people["P1"] == "Pat One" and people["P2"] == "Bea Two" and people["P3"] == "Cy Three"
    assert store.get_companies(PID)["P2"] == "HBW"
    derived = store.get_rfi_derived(PID, [r1["id"], r2["id"]])
    assert derived[r1["id"]]["receivedAt"] == parse_ts("2026-02-01T08:00:00Z")
    assert derived[r2["id"]]["receivedAt"] is None
    # unchanged updatedAt: not re-read
    acc.calls.clear()
    assert run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)["status"] == "ok"
    assert activity_calls(acc) == []


def test_activity_names_never_override_export(clock):
    r1 = fx.make_rfi()
    store, acc = make_env(clock, [r1])
    store.merge_people(PID, {"P1": "Exported Name"}, "export")
    acc.activities[r1["id"]] = [entry("2026-02-01T08:00:00Z", actor=("P1", "Activity Name"))]
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert store.get_people(PID)["P1"] == "Exported Name"


def test_activity_crawl_capped_nya_first_then_newest(clock, monkeypatch):
    monkeypatch.setattr(sync, "FULL_ACTIVITY_MAX_RFIS", 2)
    monkeypatch.setattr(sync, "CRAWL_CHUNK", 1)  # one RFI at a time: deterministic order
    others = [fx.make_rfi(status="closed", assignedTo=[{"id": fx.OTHER_USER_ID, "type": "user"}])
              for _ in range(3)]
    mine = fx.make_rfi()  # oldest createdAt/updatedAt of the lot? make it older explicitly
    mine["updatedAt"] = "2026-01-01T00:00:00.000Z"
    store, acc = make_env(clock, others + [mine])
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    calls = activity_calls(acc)
    assert len(calls) == 2
    assert calls[0] == mine["id"]  # NYA candidate first despite being oldest
    assert calls[1] == max(others, key=lambda r: r["updatedAt"])["id"]
    assert res["counts"]["activities_pending"] == 2
    acc.calls.clear()
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert len(activity_calls(acc)) == 2


def test_incremental_reads_only_changed_window_rows(clock):
    a, b = fx.make_rfi(), fx.make_rfi()
    store, acc = make_env(clock, [a, b])
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    clock.advance(hours=1)
    acc.edit(b["id"], title="changed")
    acc.calls.clear()
    res = run_sync(acc, store, PID, "incremental", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] == "ok", res
    assert activity_calls(acc) == [b["id"]]


def test_activity_failures_warn_never_fail_and_retry(clock):
    r1, r2 = fx.make_rfi(), fx.make_rfi()
    store, acc = make_env(clock, [r1, r2])
    acc.activities[r1["id"]] = AccError(500, "boom")
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] == "warning"
    assert any("activity" in w for w in res["warnings"])
    assert store.get_activity_signatures(PID) == {r2["id"]: r2["updatedAt"]}
    acc.activities[r1["id"]] = []
    acc.calls.clear()
    assert run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)["status"] == "ok"
    assert activity_calls(acc) == [r1["id"]]


def test_activity_404_recorded_as_read(clock):
    r1 = fx.make_rfi()
    store, acc = make_env(clock, [r1])
    acc.activities[r1["id"]] = AccError(404, "gone")
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] == "ok", res
    assert store.get_activity_signatures(PID) == {r1["id"]: r1["updatedAt"]}


def test_attachment_names_persisted(clock):
    r1 = fx.make_rfi()
    store, acc = make_env(clock)
    urn = "urn:adsk.wipprod:fs.folder:co.X1"
    r1.update(attachmentsCount=2, virtualFolderUrn=urn)
    acc.folders[urn] = [{"type": "items", "attributes": {"displayName": "SSK-310-01.pdf"}},
                        {"type": "items", "attributes": {"displayName": "photo.jpg"}},
                        {"type": "folders", "attributes": {}}]
    acc.add(r1)
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert store.get_rfi_derived(PID, [r1["id"]])[r1["id"]]["attachmentNames"] == [
        "SSK-310-01.pdf", "photo.jpg"]


def test_activity_time_budget(clock, monkeypatch):
    rfis = [fx.make_rfi() for _ in range(40)]
    store, acc = make_env(clock, rfis)
    monkeypatch.setattr(sync, "FULL_ACTIVITY_BUDGET_SECONDS", 0.0)
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] == "ok"
    assert activity_calls(acc) == []
    assert res["counts"]["activities_pending"] == 40
