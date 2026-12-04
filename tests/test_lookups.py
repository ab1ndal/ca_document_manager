"""People / locations lookups: pure helpers and the sync steps that fill them (FakeAcc only)."""
from __future__ import annotations

import pytest

from backend import lookups, sync
from backend.errors import AccAuthExpired, AccError
from backend.lookups import crawl_signature, location_paths, people_from_items
from backend.sync import NO_PICK_CHECK, run_sync
from tests import fixtures as fx
from tests.fakes import FakeAcc, InMemoryStore

PID = fx.PROJECT_ID


def make_env(clock, rfis=()):
    store = InMemoryStore(now=clock)
    store.create_project(PID, "Project", "acc", "a@nya.com")  # a synced project has a row
    store.replace_connection(PID, "access", "refresh", 3600, fx.NYA_USER_ID, "NYA")
    acc = FakeAcc(rfis, types=fx.RFI_TYPES, now=clock)
    return store, acc


def folder_item(create=("U1", "Ann Lee"), modify=("U2", "Bo Chu")):
    return {"type": "items", "id": "item", "attributes": {
        "displayName": "a.pdf",
        "createUserId": create[0], "createUserName": create[1],
        "lastModifiedUserId": modify[0], "lastModifiedUserName": modify[1]}}


def with_folder(acc, rfi, items, count=1):
    urn = f"urn:adsk.wipprod:fs.folder:co.{rfi['customIdentifier']}"
    rfi.update(attachmentsCount=count, virtualFolderUrn=urn)
    acc.folders[urn] = items
    return urn


def folder_calls(acc):
    return [arg for name, arg in acc.calls if name == "folder_contents"]


# ====================================================================== pure helpers

def test_location_paths_omit_root_and_join():
    nodes = [
        {"id": "root", "parentId": None, "type": "Root", "name": "Project"},
        {"id": "l1", "parentId": "root", "type": "Area", "name": "Level 1"},
        {"id": "a", "parentId": "l1", "type": "Area", "name": "Area A"},
        {"id": "b", "parentId": "a", "type": "Area", "name": "Room 101"},
        {"id": "orphan", "parentId": "missing", "type": "Area", "name": "Loose"},
        {"id": "c1", "parentId": "c2", "name": "Cyc1"},
        {"id": "c2", "parentId": "c1", "name": "Cyc2"},
        {"id": "noname", "parentId": "root", "name": ""},
    ]
    paths = location_paths(nodes)
    assert paths["l1"] == "Level 1"
    assert paths["a"] == "Level 1 › Area A"
    assert paths["b"] == "Level 1 › Area A › Room 101"
    assert paths["orphan"] == "Loose"
    assert paths["root"] == "Project"
    assert paths["c1"] and paths["c2"]  # cycles terminate
    assert "noname" not in paths


def test_people_from_items():
    items = [folder_item(), folder_item(("U3", "Cy Dee"), ("U1", "Ann Lee")),
             {"attributes": {"createUserId": "U4", "createUserName": ""}},
             {"attributes": {"createUserId": "U5", "createUserName": "U5"}},
             {"no": "attributes"}]
    assert people_from_items(items) == {"U1": "Ann Lee", "U2": "Bo Chu", "U3": "Cy Dee"}


def test_crawl_signature():
    """Every RFI with a folder is crawled (ACC's attachmentsCount leaves out response files);
    the signature moves with the count, updatedAt and the responses."""
    assert crawl_signature({"attachmentsCount": 2}) is None
    assert crawl_signature({"attachmentsCount": 2, "virtualFolderUrn": ""}) is None
    base = {"attachmentsCount": 0, "virtualFolderUrn": "u", "updatedAt": "t1", "responses": []}
    a = crawl_signature(base)
    assert a and crawl_signature({**base, "attachmentsCount": None}) == a
    b = crawl_signature({**base, "attachmentsCount": 3})
    c = crawl_signature({**base, "updatedAt": "t2"})
    resp = {"id": "p1", "createdAt": "t0", "updatedAt": "t0", "text": "x"}
    d = crawl_signature({**base, "responses": [resp]})
    e = crawl_signature({**base, "responses": [{**resp, "updatedAt": "t3"}]})
    assert len({a, b, c, d, e}) == 5
    # response text alone (or order) does not move it; the old "count|updatedAt" format is
    # never produced, so every stored row is due once after this change
    assert crawl_signature({**base, "responses": [{**resp, "text": "y"}]}) == d
    two = [resp, {**resp, "id": "p2"}]
    assert crawl_signature({**base, "responses": two}) == crawl_signature(
        {**base, "responses": two[::-1]})
    assert crawl_signature({**base, "attachmentsCount": 2}) != "2|t1"


def test_no_people_in_code():
    """Seed names are project data: stored as `people` rows at registration, never in code."""
    assert not hasattr(lookups, "SEED_PEOPLE") and not hasattr(lookups, "SEED_VERSION")
    store = InMemoryStore()
    assert lookups.build_lookups(store, PID)["people"] == {}
    store.merge_people(PID, {"SEEDUSER0001": "Seed One"}, "seed")
    assert lookups.build_lookups(store, PID)["people"] == {"SEEDUSER0001": "Seed One"}


# ====================================================================== sync

def test_full_sync_crawls_folders_and_merges_people(clock):
    r1, r2, r3 = fx.make_rfi(), fx.make_rfi(status="closed"), fx.make_rfi()
    store, acc = make_env(clock)
    with_folder(acc, r1, [folder_item()])
    with_folder(acc, r2, [folder_item(("U3", "Cy Dee"), ("U3", "Cy Dee"))])
    for r in (r1, r2, r3):  # r3 has no attachments
        acc.add(r)
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] == "ok", res
    assert sorted(folder_calls(acc)) == sorted([r1["virtualFolderUrn"], r2["virtualFolderUrn"]])
    people = store.get_people(PID)
    assert people["U1"] == "Ann Lee" and people["U2"] == "Bo Chu" and people["U3"] == "Cy Dee"
    assert store.get_config(PID, "people_seed_version") is None  # a sync never seeds
    assert res["counts"]["attachment_folders"] == 2
    assert res["counts"]["people_changed"] >= 3
    # signatures recorded: the next full sync does not re-read unchanged folders
    acc.calls.clear()
    assert run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)["status"] == "ok"
    assert folder_calls(acc) == []


def test_changed_attachments_reread(clock):
    r1 = fx.make_rfi()
    store, acc = make_env(clock)
    with_folder(acc, r1, [folder_item()])
    acc.add(r1)
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    acc.calls.clear()
    clock.advance(minutes=5)
    acc.folders[r1["virtualFolderUrn"]] = [folder_item(("U9", "New Person"), ("U9", "New Person"))]
    acc.edit(r1["id"], attachmentsCount=2)
    res = run_sync(acc, store, PID, "incremental", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] == "ok", res
    assert folder_calls(acc) == [r1["virtualFolderUrn"]]
    assert store.get_people(PID)["U9"] == "New Person"


def test_incremental_crawls_only_window_rows(clock):
    old, fresh = fx.make_rfi(), fx.make_rfi()
    store, acc = make_env(clock)
    acc.add(old)
    acc.add(fresh)
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)  # no attachments yet
    clock.advance(hours=2)
    # `old` gains attachments in ACC without an updatedAt bump: not in the window
    with_folder(acc, old, [folder_item()])
    acc.edit(old["id"], bump=False, attachmentsCount=1, virtualFolderUrn=old["virtualFolderUrn"])
    with_folder(acc, fresh, [folder_item(("U7", "Fresh"), ("U7", "Fresh"))])
    acc.edit(fresh["id"], attachmentsCount=1, virtualFolderUrn=fresh["virtualFolderUrn"])
    acc.calls.clear()
    res = run_sync(acc, store, PID, "incremental", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] == "ok", res
    assert folder_calls(acc) == [fresh["virtualFolderUrn"]]


def test_crawl_capped_rest_next_run(clock, monkeypatch):
    monkeypatch.setattr(sync, "FULL_CRAWL_MAX_FOLDERS", 3)
    store, acc = make_env(clock)
    rfis = [fx.make_rfi(status="closed") for _ in range(7)]
    for i, r in enumerate(rfis):
        with_folder(acc, r, [folder_item((f"PX{i}", f"Person {i}"), (f"PX{i}", f"Person {i}"))])
        acc.add(r)
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] == "ok", res  # the cap is not a warning
    assert len(folder_calls(acc)) == 3
    assert res["counts"]["attachments_pending"] == 4
    seen = set(folder_calls(acc))
    acc.calls.clear()
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert len(folder_calls(acc)) == 3 and not seen & set(folder_calls(acc))
    acc.calls.clear()
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert len(folder_calls(acc)) == 1
    assert len([k for k in store.get_people(PID) if k.startswith("PX")]) == 7


def test_crawl_newest_first(clock, monkeypatch):
    monkeypatch.setattr(sync, "FULL_CRAWL_MAX_FOLDERS", 1)
    store, acc = make_env(clock)
    a, b = fx.make_rfi(status="closed"), fx.make_rfi(status="closed")
    b["updatedAt"] = fx.iso(fx.BASE_TIME.replace(year=2026, month=11, day=20))
    for r in (a, b):
        with_folder(acc, r, [folder_item()])
        acc.add(r)
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert folder_calls(acc) == [b["virtualFolderUrn"]]


def test_crawl_time_budget(clock, monkeypatch):
    monkeypatch.setattr(sync, "FULL_CRAWL_BUDGET_SECONDS", 0)
    store, acc = make_env(clock)
    r = fx.make_rfi(status="closed")
    with_folder(acc, r, [folder_item()])
    acc.add(r)
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] == "ok"
    assert folder_calls(acc) == []
    assert res["counts"]["attachments_pending"] == 1


def test_crawl_failures_one_warning_never_fail_and_retry(clock):
    store, acc = make_env(clock)
    bad = [fx.make_rfi(status="closed") for _ in range(3)]
    gone = fx.make_rfi(status="closed")
    good = fx.make_rfi(status="closed")
    for r in bad:
        with_folder(acc, r, AccError(500, "boom"))
        acc.add(r)
    with_folder(acc, gone, AccError(404, "no folder"))
    acc.add(gone)
    with_folder(acc, good, [folder_item()])
    acc.add(good)
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] == "warning" and res["error"] is None
    crawl_warnings = [w for w in res["warnings"] if "attachment folder" in w]
    assert len(crawl_warnings) == 1 and "3" in crawl_warnings[0]
    assert store.get_sync_state(PID, "full")["last_success_at"] is not None
    assert store.get_people(PID)["U1"] == "Ann Lee"
    # failed folders are retried next run; the 404 and the good one are not
    acc.calls.clear()
    for r in bad:
        acc.folders[r["virtualFolderUrn"]] = [folder_item(("U8", "Late"), ("U8", "Late"))]
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert sorted(folder_calls(acc)) == sorted(r["virtualFolderUrn"] for r in bad)
    assert res["status"] == "ok"


def test_crawl_auth_expired_is_warning_not_error(clock):
    store, acc = make_env(clock)
    r = fx.make_rfi(status="closed")
    with_folder(acc, r, AccAuthExpired())
    acc.add(r)
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["error"] is None and res["status"] == "warning"


# ---------------------------------------------------------------- attachment records

UUID_PDF = "5c84c8fa-0392-4b0b-a175-59178229cd8c.pdf"


def named_item(name):
    return {"type": "items", "id": "item-" + name, "attributes": {"displayName": name}}


def response_record(file_name, display, response="resp-1", kind="rfiResponse", **kw):
    return {"attachmentId": "a-" + display, "attachmentType": kind, "displayName": display,
            "domainEntityId": response, "fileName": file_name, "createdBy": "U1",
            "createdAt": None, "deletedAt": None, **kw}


def record_calls(acc):
    return [arg for name, arg in acc.calls if name == "rfi_attachments"]


def files_of(store, rid):
    return store.get_rfi_derived(PID, [rid])[rid]["attachmentFiles"]


def test_crawl_reads_records_and_count_zero_folders(clock):
    """05369: the response file is in the folder under its internal name, the real name is in
    the records; ACC counts 0 attachments (response files are not counted)."""
    r = fx.make_rfi(status="closed")
    store, acc = make_env(clock)
    with_folder(acc, r, [named_item("L2 HSS support.pdf"), named_item(UUID_PDF)], count=0)
    acc.attachment_records[r["id"]] = [response_record(UUID_PDF, "RFI-5369-NYA SSK.pdf")]
    acc.add(r)
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] == "ok", res
    assert record_calls(acc) == [r["id"]]
    got = store.get_rfi_derived(PID, [r["id"]])[r["id"]]
    assert got["attachmentNames"] == ["L2 HSS support.pdf", UUID_PDF]  # download identity
    assert [(f["name"], f["kind"], f["responseId"]) for f in got["attachmentFiles"]] == [
        (None, None, None), ("RFI-5369-NYA SSK.pdf", "response", "resp-1")]


def test_crawl_empty_folder_stores_empty_lists(clock):
    r, gone = fx.make_rfi(status="closed"), fx.make_rfi(status="closed")
    store, acc = make_env(clock)
    with_folder(acc, r, [], count=0)
    with_folder(acc, gone, AccError(404, "no folder"), count=0)
    acc.add(r)
    acc.add(gone)
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    for rid in (r["id"], gone["id"]):
        assert files_of(store, rid) == []
        assert store.get_rfi_derived(PID, [rid])[rid]["attachmentNames"] == []
    assert record_calls(acc) == [r["id"]]  # no folder -> no records read


def test_crawl_records_failure_keeps_folder_and_known_names_then_retries(clock):
    r = fx.make_rfi(status="closed")
    store, acc = make_env(clock)
    with_folder(acc, r, [named_item(UUID_PDF)], count=0)
    acc.attachment_records[r["id"]] = [response_record(UUID_PDF, "RFI-5369-NYA SSK.pdf")]
    acc.add(r)
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    # a new file arrives (the response moves the signature) and the records call fails
    clock.advance(minutes=5)
    acc.folders[r["virtualFolderUrn"]] = [named_item(UUID_PDF), named_item("New.pdf")]
    acc.attachment_records[r["id"]] = AccError(500, "boom")
    acc.edit(r["id"], responses=[{"id": "resp-2", "createdAt": "t", "updatedAt": "t"}])
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] == "warning" and res["error"] is None
    assert [w for w in res["warnings"] if "attachment names" in w]
    assert [f["name"] for f in files_of(store, r["id"])] == ["RFI-5369-NYA SSK.pdf", None]
    # not marked as read: retried next run, and then the real names land
    acc.attachment_records[r["id"]] = [response_record(UUID_PDF, "RFI-5369-NYA SSK.pdf"),
                                       response_record("New.pdf", "New.pdf", "resp-2")]
    acc.calls.clear()
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] == "ok", res
    assert record_calls(acc) == [r["id"]]
    assert files_of(store, r["id"])[1]["responseId"] == "resp-2"


@pytest.mark.parametrize("status", [400, 404])
def test_crawl_records_refused_is_not_retried(clock, status):
    r = fx.make_rfi(status="closed")
    store, acc = make_env(clock)
    with_folder(acc, r, [named_item("A.pdf")])
    acc.attachment_records[r["id"]] = AccError(status, "refused")
    acc.add(r)
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] == "warning"
    assert files_of(store, r["id"])[0]["file"] == "A.pdf"
    acc.calls.clear()
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert folder_calls(acc) == [] and record_calls(acc) == []


@pytest.mark.parametrize("error", [AccError(401, "x"), AccError(403, "forbidden"),
                                   AccAuthExpired()])
def test_crawl_records_auth_errors_are_retried(clock, error):
    """A 403 may be a passing permission or token problem: never mark the RFI as read."""
    r = fx.make_rfi(status="closed")
    store, acc = make_env(clock)
    with_folder(acc, r, [named_item("A.pdf")])
    acc.attachment_records[r["id"]] = error
    acc.add(r)
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    acc.calls.clear()
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert record_calls(acc) == [r["id"]]


def test_old_signatures_are_due_once(clock):
    r = fx.make_rfi(status="closed")
    store, acc = make_env(clock)
    with_folder(acc, r, [named_item("A.pdf")], count=1)
    acc.add(r)
    store.set_crawl_signatures(PID, {r["id"]: f"1|{r['updatedAt']}"})  # before this change
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert folder_calls(acc) == [r["virtualFolderUrn"]]
    acc.calls.clear()
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert folder_calls(acc) == []


def backfill_env(clock, n=5):
    store, acc = make_env(clock)
    rfis = [fx.make_rfi(status="closed") for _ in range(n)]
    for r in rfis:
        with_folder(acc, r, [named_item(UUID_PDF)], count=0)
        acc.attachment_records[r["id"]] = [response_record(UUID_PDF, f"{r['id']}.pdf")]
        acc.add(r)
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    store.set_crawl_signatures(PID, {r["id"]: "old" for r in rfis})  # rows from before
    acc.calls.clear()
    return store, acc, rfis


def no_sleep(_):
    raise AssertionError("no wait expected")


def test_backfill_attachments_batches_under_the_lock(clock):
    store, acc, rfis = backfill_env(clock)
    out = sync.backfill_attachments(acc, store, PID, expect_platform=NO_PICK_CHECK, batch=2,
                                    sleep=no_sleep, yield_seconds=0)
    assert out["status"] == "ok", out
    assert out["counts"]["attachment_folders"] == 5 and out["batches"] == 3
    assert out["counts"]["attachments_pending"] == 0
    assert sorted(record_calls(acc)) == sorted(r["id"] for r in rfis)
    assert all(files_of(store, r["id"])[0]["name"] == f"{r['id']}.pdf" for r in rfis)
    # nothing due: no folder / record reads
    acc.calls.clear()
    out = sync.backfill_attachments(acc, store, PID, expect_platform=NO_PICK_CHECK, batch=2)
    assert out["counts"].get("attachment_folders", 0) == 0 and record_calls(acc) == []


def test_backfill_signatures_come_from_acc_search_like_sync(clock):
    """The stored row may differ from the search row (here: its responses); the backfill hashes
    what ACC search returns, so the next full sync finds nothing due."""
    store, acc, rfis = backfill_env(clock, n=2)
    stored = store.get_rfi(PID, rfis[0]["id"]).data
    store.upsert_detail_rows(PID, [{**stored, "responses": [
        {"id": "only-in-detail", "createdAt": "t", "updatedAt": "t"}]}])
    out = sync.backfill_attachments(acc, store, PID, expect_platform=NO_PICK_CHECK)
    assert out["status"] == "ok", out
    assert [n for n, _ in acc.calls if n == "search_rfis"]  # current rows from ACC
    assert store.get_rfi(PID, rfis[0]["id"]).data["responses"][0]["id"] == "only-in-detail"
    acc.calls.clear()
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert folder_calls(acc) == [] and record_calls(acc) == []


def test_backfill_waits_for_the_lock_between_batches(clock):
    store, acc, rfis = backfill_env(clock, n=3)
    other = store.try_sync_lock(PID)
    assert other.__enter__() is not None  # a scheduled sync holds it
    waits = []

    def sleep(seconds):
        waits.append(seconds)
        if len(waits) == 2:
            other.__exit__(None, None, None)  # ... and finishes

    out = sync.backfill_attachments(acc, store, PID, expect_platform=NO_PICK_CHECK, batch=2,
                                    sleep=sleep, yield_seconds=0)
    assert out["status"] == "ok", out
    assert len(waits) == 2 and out["counts"]["attachment_folders"] == 3


def test_backfill_yields_the_lock_between_batches(clock):
    """Released for `yield_seconds` (default BACKFILL_YIELD_SECONDS) between batches so the
    scheduler and the on-open refresh, which try the lock once, get in."""
    store, acc, rfis = backfill_env(clock, n=3)
    waits = []
    out = sync.backfill_attachments(acc, store, PID, expect_platform=NO_PICK_CHECK, batch=2,
                                    sleep=waits.append)
    assert out["status"] == "ok", out
    assert waits == [sync.BACKFILL_YIELD_SECONDS] and sync.BACKFILL_YIELD_SECONDS == 90.0


def test_backfill_gives_up_on_the_lock_with_pending(clock, monkeypatch):
    monkeypatch.setattr(sync, "BACKFILL_LOCK_WAIT_SECONDS", 30.0)
    store, acc, rfis = backfill_env(clock, n=3)
    waits = []
    with store.try_sync_lock(PID) as held:
        assert held is not None
        out = sync.backfill_attachments(acc, store, PID, expect_platform=NO_PICK_CHECK,
                                        sleep=waits.append)
    assert out["status"] == "incomplete" and out["error"] == "locked"
    assert sum(waits) >= 30.0 and out["counts"]["attachments_pending"] is None
    assert record_calls(acc) == []


def test_backfill_aborts_when_records_keep_failing(clock):
    store, acc, rfis = backfill_env(clock, n=6)
    for r in rfis:
        acc.attachment_records[r["id"]] = AccError(403, "forbidden")
    out = sync.backfill_attachments(acc, store, PID, expect_platform=NO_PICK_CHECK, batch=4,
                                    sleep=no_sleep)
    assert out["status"] == "error" and out["error"] == "records_failing"
    assert out["batches"] == 1 and len(record_calls(acc)) == 4
    assert out["counts"]["attachments_pending"] == 6  # none of them is marked as read


def test_backfill_cli_exit_code(monkeypatch, capsys):
    results = iter([{"status": "incomplete", "counts": {"attachments_pending": 7}},
                    {"status": "ok", "counts": {"attachments_pending": 0}}])

    class Pool:
        def close(self):
            pass

    monkeypatch.setattr(sync, "_build", lambda pid: (None, None, Pool(), "plat"))
    monkeypatch.setattr(sync, "backfill_attachments", lambda *a, **k: next(results))
    assert sync.main(["--project", PID, "--backfill-attachments"]) == 1
    assert "7 RFIs still pending" in capsys.readouterr().err
    assert sync.main(["--project", PID, "--backfill-attachments"]) == 0


def test_locations_refreshed_on_full(clock):
    store, acc = make_env(clock, [fx.make_rfi()])
    acc.locations = [
        {"id": "root", "parentId": None, "type": "Root", "name": "Project"},
        {"id": "l1", "parentId": "root", "type": "Area", "name": "Level 1"},
        {"id": "a", "parentId": "l1", "type": "Area", "name": "Area A"},
    ]
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] == "ok"
    assert store.get_locations(PID)["a"] == "Level 1 › Area A"
    assert res["counts"]["locations"] == 3
    # incremental does not re-read a present map
    acc.calls.clear()
    clock.advance(minutes=10)
    run_sync(acc, store, PID, "incremental", now=clock, expect_platform=NO_PICK_CHECK)
    assert ("location_nodes", None) not in acc.calls


def test_locations_failure_warns_and_keeps_old_map(clock):
    store, acc = make_env(clock, [fx.make_rfi()])
    store.set_locations(PID, {"x": "Old"})
    acc.location_error = AccError(403, "forbidden")
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] == "warning" and res["error"] is None
    assert any("locations" in w for w in res["warnings"])
    assert store.get_locations(PID) == {"x": "Old"}


# ====================================================================== field catalog (Task 8)

def test_lookups_from_catalog(monkeypatch):
    from backend.fields import attribute_labels, option_labels
    attr, opt = "aaaaaaaa-0000-4000-8000-000000000001", "aaaaaaaa-0000-4000-8000-0000000000f1"
    store = InMemoryStore()
    store.create_project(PID, "Lookups", "acc", "x@nyase.com")
    store.merge_attribute_labels(PID, {attr: "14 - Impact"}, {attr: {opt: "Rebar"}})
    learned = store.get_attribute_labels(PID)
    legacy = lookups.build_lookups(store, PID)  # default source: legacy
    assert legacy["attributes"] == attribute_labels(learned)
    assert legacy["options"] == option_labels(learned)

    store.set_catalog_names(PID, "rfi", "import", {attr: "Impact (catalog)"},
                            {attr: {opt: "Rebar (catalog)"}}, "test")
    got = lookups.build_lookups(store, PID, source="catalog")
    assert got["attributes"] == {attr: "Impact (catalog)"}
    assert got["options"] == {attr: {opt: "Rebar (catalog)"}}
    assert set(got) == set(legacy)
    monkeypatch.setenv("FIELD_CATALOG_SOURCE", "catalog")
    assert lookups.build_lookups(store, PID)["attributes"] == {attr: "Impact (catalog)"}
