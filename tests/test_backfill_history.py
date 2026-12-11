"""One-off activity log + comments backfill (`sync.backfill_history`; fakes only, never live)."""
from __future__ import annotations

import time
import types
from datetime import timedelta

import pytest

from backend import catalog_cli, sync
from backend.errors import AccAuthExpired, AccError
from backend.rfi_columns import parse_ts
from backend.sync import NO_PICK_CHECK, run_sync
from tests import fixtures as fx
from tests.test_activity import assign, entry, make_env

PID = fx.PROJECT_ID
NYA = fx.NYA_USER_ID
FIELD = "f0000000-0000-0000-0000-00000000000a"
OPT = "a0000000-0000-0000-0000-00000000000a"


def calls(acc, name):
    return [arg for n, arg in acc.calls if n == name]


def no_sleep(_):
    raise AssertionError("no wait expected")


def env(clock, monkeypatch, n=5, comments=1):
    """n RFIs synced (rows stored) while the activity crawl reads none of them."""
    rfis = [fx.make_rfi(status="closed", commentsCount=comments,
                        customAttributes=[{"id": FIELD, "values": [OPT]}]) for _ in range(n)]
    store, acc = make_env(clock, rfis)
    for i, r in enumerate(rfis):
        acc.activities[r["id"]] = [entry(f"2026-02-0{1 + i % 8}T08:00:00Z",
                                         actor=(f"P{i}", f"Person {i}"), diffs=[assign(NYA)])]
        acc.comments[r["id"]] = [{"id": f"c-{r['id']}", "body": "Hello"}]
    with monkeypatch.context() as m:
        m.setattr(sync, "FULL_ACTIVITY_MAX_RFIS", 0)
        assert run_sync(acc, store, PID, "full", now=clock,
                        expect_platform=NO_PICK_CHECK)["status"] in ("ok", "warning")
    assert store.get_history_signatures(PID, [r["id"] for r in rfis]) == {}
    acc.calls.clear()
    return store, acc, rfis


def test_backfill_history_reads_everything_in_batches(clock, monkeypatch):
    store, acc, rfis = env(clock, monkeypatch)
    waits = []
    out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, batch=2,
                                sleep=waits.append)
    assert out["status"] == "ok", out
    assert out["batches"] == 3
    c = out["counts"]
    assert c["activity_rfis"] == 5 and c["comment_rfis"] == 5 and c["history_pending"] == 0
    assert c.get("history_failed", 0) == 0 and c["received_found"] == 5
    assert sorted(calls(acc, "rfi_activities")) == sorted(r["id"] for r in rfis)
    assert sorted(calls(acc, "rfi_comments")) == sorted(r["id"] for r in rfis)
    for i, r in enumerate(rfis):
        h = store.get_rfi_history(PID, r["id"])
        assert h["activity"] and h["comments"][0]["body"] == "Hello"
        d = store.get_rfi_derived(PID, [r["id"]])[r["id"]]
        assert d["receivedAt"] == parse_ts(f"2026-02-0{1 + i % 8}T08:00:00Z")
        assert d["receivedAtV2"] == d["receivedAt"]  # default definition: assigned to NYA
    assert store.get_people(PID)["P3"] == "Person 3"
    # yields the lock between batches (not after the last one)
    assert waits == [sync.BACKFILL_YIELD_SECONDS] * 2
    # nothing due: no reads
    acc.calls.clear()
    out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, batch=2,
                                sleep=no_sleep)
    assert out["status"] == "ok" and out["counts"].get("activity_rfis", 0) == 0
    assert calls(acc, "rfi_activities") == [] and calls(acc, "rfi_comments") == []


def test_next_full_sync_finds_nothing_due(clock, monkeypatch):
    """Signatures come from the ACC search rows, as the regular crawl computes them."""
    store, acc, rfis = env(clock, monkeypatch, n=3)
    stored = store.get_rfi(PID, rfis[0]["id"]).data
    store.upsert_detail_rows(PID, [{**stored, "updatedAt": "2020-01-01T00:00:00.000Z"}])
    out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    assert out["status"] == "ok", out
    assert calls(acc, "search_rfis")
    acc.calls.clear()
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert calls(acc, "rfi_activities") == [] and calls(acc, "rfi_comments") == []


def test_stale_history_is_read_and_cleared(clock, monkeypatch):
    store, acc, rfis = env(clock, monkeypatch, n=3)
    sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    store.mark_history_stale(PID, [rfis[1]["id"]])
    assert store.stale_history_ids(PID) == {rfis[1]["id"]}
    acc.calls.clear()
    out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    assert out["status"] == "ok", out
    assert calls(acc, "rfi_activities") == [rfis[1]["id"]]
    assert store.stale_history_ids(PID) == set()


def test_names_learned_from_history(clock, monkeypatch):
    store, acc, rfis = env(clock, monkeypatch, n=2, comments=0)
    catalog_cli.discover(store, PID)
    acc.activities[rfis[0]["id"]] = [{
        "published": "2026-01-01T00:00:00Z", "model": "rfi",
        "differences": [{"customAttributeId": FIELD, "propertyName": "Materiality",
                         "oldValue": [], "newValue": [{"name": "Non-Material", "id": OPT}]}]}]
    out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    assert out["status"] == "ok", out
    assert out["counts"]["names_from_history"] == 2  # the field and its option
    assert calls(acc, "rfi_comments") == []  # commentsCount 0: no call


def test_backfill_rereads_old_format_logs(clock, monkeypatch):
    store, acc, rfis = env(clock, monkeypatch, n=2)
    sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    old = rfis[0]["id"]
    sig = store.get_history_signatures(PID, [old])[old][0]
    assert sig is not None
    # a log stored before `model` was kept: same updatedAt, still re-read
    store.set_activity_log(PID, {old: (sig, None, [{"id": "x", "verb": "create"}])})
    acc.calls.clear()
    out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    assert out["status"] == "ok", out
    assert calls(acc, "rfi_activities") == [old]
    assert out["counts"]["history_pending"] == 0
    assert all("model" in e for e in store.get_rfi_history(PID, old)["activity"])
    acc.calls.clear()
    out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    assert out["status"] == "ok" and calls(acc, "rfi_activities") == []


def test_failures_are_retried_next_run(clock, monkeypatch):
    store, acc, rfis = env(clock, monkeypatch, n=6)
    acc.activities[rfis[2]["id"]] = AccError(503, "busy")
    acc.comments[rfis[4]["id"]] = AccAuthExpired()
    out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    assert out["status"] == "incomplete", out
    assert out["counts"]["history_failed"] == 2 and out["counts"]["history_pending"] == 2
    acc.activities[rfis[2]["id"]] = []
    acc.comments[rfis[4]["id"]] = []
    acc.calls.clear()
    out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    assert out["status"] == "ok", out
    assert calls(acc, "rfi_activities") == [rfis[2]["id"]]
    assert calls(acc, "rfi_comments") == [rfis[4]["id"]]


@pytest.mark.parametrize("error", [AccError(403, "forbidden"), AccError(500, "boom")])
def test_aborts_when_most_of_a_batch_fails(clock, monkeypatch, error):
    store, acc, rfis = env(clock, monkeypatch, n=8)
    for r in rfis:
        acc.activities[r["id"]] = error
    out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, batch=4,
                                sleep=no_sleep)
    assert out["status"] == "error" and out["error"] == "history_failing"
    assert out["batches"] == 1 and len(calls(acc, "rfi_activities")) == 4
    assert out["counts"]["history_pending"] == 8
    assert any("stopped" in w for w in out["warnings"])


def test_aborts_after_the_first_chunk_when_it_mostly_fails(clock, monkeypatch):
    """A dead token / 403 costs one chunk of calls, not a whole batch."""
    store, acc, rfis = env(clock, monkeypatch, n=40, comments=0)
    for r in rfis:
        acc.activities[r["id"]] = AccError(403, "forbidden")
    out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    assert out["status"] == "error" and out["error"] == "history_failing"
    assert len(calls(acc, "rfi_activities")) == sync.CRAWL_CHUNK
    assert out["counts"]["history_failed"] == sync.CRAWL_CHUNK
    assert out["counts"]["history_pending"] == 40


def test_activity_404_is_read_as_empty(clock, monkeypatch):
    store, acc, rfis = env(clock, monkeypatch, n=2)
    acc.activities[rfis[0]["id"]] = AccError(404, "gone")
    out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    assert out["status"] == "ok", out
    assert out["counts"]["history_pending"] == 0 and out["counts"]["history_failed"] == 0
    assert store.get_rfi_history(PID, rfis[0]["id"])["activity"] == []
    acc.calls.clear()
    sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    assert calls(acc, "rfi_activities") == []


def test_batch_cut_short_by_its_budget_continues_next_batch(clock, monkeypatch):
    store, acc, rfis = env(clock, monkeypatch, n=3, comments=0)
    t = [0.0]
    real = acc.rfi_activities

    def slow(rid):
        t[0] += sync.HISTORY_BACKFILL_BATCH_BUDGET_SECONDS + 1  # each read outlasts the budget
        return real(rid)

    monkeypatch.setattr(acc, "rfi_activities", slow)
    monkeypatch.setattr(sync, "time", types.SimpleNamespace(monotonic=lambda: t[0],
                                                            sleep=time.sleep))
    monkeypatch.setattr(sync, "CRAWL_CHUNK", 1)
    waits = []
    out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK,
                                sleep=waits.append)
    assert out["status"] == "ok", out
    assert out["batches"] == 3 and out["counts"]["activity_rfis"] == 3
    assert len(waits) == 2


def test_search_count_mismatch_is_incomplete(clock, monkeypatch):
    store, acc, rfis = env(clock, monkeypatch, n=3)
    real = acc.search_rfis

    def short(body):
        page = real(body)
        page["pagination"]["totalResults"] = 4  # ACC says one more than it lists
        return page

    monkeypatch.setattr(acc, "search_rfis", short)
    out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    assert out["status"] == "incomplete" and out["error"] == "search_count_mismatch"
    assert out["counts"]["activity_rfis"] == 3 and out["counts"]["history_pending"] == 0


def test_waits_for_the_lock_and_gives_up(clock, monkeypatch):
    store, acc, rfis = env(clock, monkeypatch, n=3)
    other = store.try_sync_lock(PID)
    assert other.__enter__() is not None  # another sync / backfill holds it
    waits = []

    def sleep(seconds):
        waits.append(seconds)
        if len(waits) == 2:
            other.__exit__(None, None, None)

    out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=sleep,
                                yield_seconds=0)
    assert out["status"] == "ok", out
    assert len(waits) == 2

    monkeypatch.setattr(sync, "HISTORY_BACKFILL_LOCK_WAIT_SECONDS", 30.0)
    store.mark_history_stale(PID, [rfis[0]["id"]])
    waits.clear()
    with store.try_sync_lock(PID) as held:
        assert held is not None
        out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK,
                                    sleep=waits.append)
    assert out["status"] == "incomplete" and out["error"] == "locked"
    assert sum(waits) >= 30.0 and out["counts"]["history_pending"] is None


def test_connection_change_fences(clock, monkeypatch):
    store, acc, rfis = env(clock, monkeypatch, n=3)
    real = acc.rfi_activities

    def flip(rid):
        acc.cred_version += 1  # reconnected while the batch runs
        return real(rid)

    monkeypatch.setattr(acc, "rfi_activities", flip)
    monkeypatch.setattr(sync, "CRAWL_CHUNK", 1)
    out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    assert out["status"] == "error" and out["error"] == "fenced"
    assert out["counts"]["history_pending"] >= 2


NO_VIEW = AccError(403, '{"title":"no view permission on rfi","status":403}')


def hide(acc, rid):
    """ACC's search no longer returns the RFI (e.g. void), its direct reads still work."""
    acc.search_omits.add(rid)


def test_unread_rfis_the_search_omits_are_read_by_id(clock, monkeypatch):
    store, acc, rfis = env(clock, monkeypatch, n=3)
    hide(acc, rfis[1]["id"])
    out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    assert out["status"] == "ok", out
    assert sorted(calls(acc, "rfi_activities")) == sorted(r["id"] for r in rfis)
    assert out["counts"]["history_pending"] == 0 and out["counts"]["history_by_id"] == 1
    assert store.get_rfi_history(PID, rfis[1]["id"])["activity"]
    assert store.view_health(PID)["history_unread"] == 0


def test_rfis_read_by_id_are_capped_per_run(clock, monkeypatch):
    store, acc, rfis = env(clock, monkeypatch, n=3)
    for r in rfis:
        hide(acc, r["id"])
    monkeypatch.setattr(sync, "HISTORY_BY_ID_MAX", 2)
    out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    assert out["status"] == "incomplete", out
    assert len(calls(acc, "rfi_activities")) == 2 and out["counts"]["history_pending"] == 1
    out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    assert out["status"] == "ok", out
    assert store.view_health(PID)["history_unread"] == 0


def test_no_view_permission_marks_history_inaccessible(clock, monkeypatch):
    store, acc, rfis = env(clock, monkeypatch, n=3)
    rid = rfis[0]["id"]
    acc.activities[rid] = NO_VIEW
    acc.comments[rid] = NO_VIEW
    out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    assert out["status"] == "ok", out
    c = out["counts"]
    assert c["history_pending"] == 0 and c["history_failed"] == 0
    assert c["history_inaccessible"] == 1
    assert rid not in calls(acc, "rfi_comments")  # not asked: the RFI itself is not visible
    h = store.view_health(PID)
    assert (h["history_unread"], h["history_inaccessible"]) == (0, 1)
    # retried (by id when the search omits it, as ACC does for an RFI the account can't see)
    hide(acc, rid)
    acc.calls.clear()
    out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    assert out["status"] == "ok", out
    assert calls(acc, "rfi_activities") == [rid]
    assert store.view_health(PID)["history_inaccessible"] == 1
    # the permission is granted: a successful read clears the mark
    acc.activities[rid] = []
    acc.comments[rid] = []
    out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    assert out["status"] == "ok", out
    h = store.view_health(PID)
    assert (h["history_unread"], h["history_inaccessible"]) == (0, 0)


def test_other_403_stays_a_retryable_failure(clock, monkeypatch):
    store, acc, rfis = env(clock, monkeypatch, n=6)
    acc.activities[rfis[0]["id"]] = AccError(403, '{"title":"forbidden"}')
    out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    assert out["status"] == "incomplete", out
    assert out["counts"]["history_failed"] == 1
    assert store.view_health(PID)["history_inaccessible"] == 0


def test_full_sync_reads_unread_rfis_the_search_omits(clock, monkeypatch):
    store, acc, rfis = env(clock, monkeypatch, n=2)
    hide(acc, rfis[0]["id"])
    acc.activities[rfis[1]["id"]] = NO_VIEW
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] in ("ok", "warning"), res
    assert sorted(calls(acc, "rfi_activities")) == sorted(r["id"] for r in rfis)
    assert res["counts"]["history_by_id"] == 1
    assert res["counts"]["history_inaccessible"] == 1
    h = store.view_health(PID)
    assert (h["history_unread"], h["history_inaccessible"]) == (0, 1)


def void(store, acc, rfi):
    """The stored RFI was voided; ACC's search omits it (as it does for void RFIs)."""
    acc.rfis[rfi["id"]]["status"] = "void"
    store.upsert_detail_rows(PID, [{**rfi, "status": "void"}])
    hide(acc, rfi["id"])


def test_void_rfis_are_never_read_by_id(clock, monkeypatch):
    store, acc, rfis = env(clock, monkeypatch, n=3)
    void(store, acc, rfis[0])
    out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    assert out["status"] == "ok", out
    assert rfis[0]["id"] not in calls(acc, "rfi_activities")
    assert out["counts"]["history_pending"] == 0
    assert out["counts"].get("history_by_id", 0) == 0
    assert store.view_health(PID)["history_unread"] == 0  # void: not counted


def test_full_sync_never_reads_void_rfis_by_id(clock, monkeypatch):
    store, acc, rfis = env(clock, monkeypatch, n=2)
    void(store, acc, rfis[0])
    acc.calls.clear()
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] in ("ok", "warning"), res
    assert calls(acc, "rfi_activities") == [rfis[1]["id"]]
    assert res["counts"].get("history_by_id", 0) == 0


def test_cli_exit_code_and_summary(monkeypatch, capsys):
    results = iter([
        {"status": "incomplete", "batches": 1, "error": None, "warnings": [],
         "counts": {"activity_rfis": 3, "history_failed": 1, "history_pending": 7}},
        {"status": "ok", "batches": 2, "error": None, "warnings": [],
         "counts": {"activity_rfis": 9, "history_pending": 0, "names_from_history": 2,
                    "received_found": 4}}])

    class Pool:
        def close(self):
            pass

    monkeypatch.setattr(sync, "_build", lambda pid: (None, None, Pool(), "plat"))
    monkeypatch.setattr(sync, "backfill_history", lambda *a, **k: next(results))
    assert sync.main(["--project", PID, "--backfill-history"]) == 1
    err = capsys.readouterr().err
    assert "7 RFIs still pending" in err and "run it again" in err
    assert sync.main(["--project", PID, "--backfill-history"]) == 0
    out = capsys.readouterr().out
    assert "read 9" in out and "names learned 2" in out and "received dates 4" in out
    with pytest.raises(SystemExit):
        sync.main(["--project", PID, "--backfill-history", "--backfill-attachments"])
    with pytest.raises(SystemExit):
        sync.main(["--project", PID, "--mode", "full", "--batch", "50"])


def test_cli_batch_and_yield_seconds(monkeypatch):
    seen = []

    class Pool:
        def close(self):
            pass

    def fake(*a, **k):
        seen.append((k["batch"], k["yield_seconds"]))
        return {"status": "ok", "batches": 1, "error": None, "warnings": [],
                "counts": {"history_pending": 0, "attachments_pending": 0}}

    monkeypatch.setattr(sync, "_build", lambda pid: (None, None, Pool(), "plat"))
    monkeypatch.setattr(sync, "backfill_history", fake)
    monkeypatch.setattr(sync, "backfill_attachments", fake)
    assert sync.main(["--project", PID, "--backfill-history"]) == 0
    assert sync.main(["--project", PID, "--backfill-history", "--batch", "50",
                      "--yield-seconds", "30"]) == 0
    assert sync.main(["--project", PID, "--backfill-attachments", "--yield-seconds", "0"]) == 0
    assert seen == [(200, 90.0), (50, 30.0), (200, 0.0)]


@pytest.mark.parametrize("status", ["void", "draft"])
@pytest.mark.parametrize("mode", ["full", "backfill"])
@pytest.mark.parametrize("omitted", [False, True])
def test_ignored_history_jobs_never_read(clock, monkeypatch, status, mode, omitted):
    store, acc, rfis = env(clock, monkeypatch, n=1)
    r = rfis[0]
    acc.rfis[r["id"]]["status"] = status
    store.upsert_detail_rows(PID, [{**r, "status": status}])
    if omitted:
        hide(acc, r["id"])
    if mode == "full":
        out = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    else:
        out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    assert calls(acc, "rfi_activities") == []
    assert calls(acc, "rfi_comments") == []
    assert out["counts"].get("history_pending", 0) == 0


@pytest.mark.parametrize("omitted", [True, False])
def test_private_after_successful_history_forces_retry(clock, monkeypatch, omitted):
    store, acc, rfis = env(clock, monkeypatch, n=1)
    rid = rfis[0]["id"]
    sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    store.set_history_inaccessible(PID, [rid])
    if omitted:
        hide(acc, rid)
    acc.calls.clear()
    out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    assert calls(acc, "rfi_activities") == [rid]
    assert store.get_rfi(PID, rid).history_inaccessible_at is None
    assert out["status"] == "ok"


def test_failed_by_id_reads_rotate_past_one_hundred_failures(clock, monkeypatch):
    store, acc, rfis = env(clock, monkeypatch, n=103)
    ordered = sorted(rfis, key=lambda r: r["id"])
    for r in ordered:
        hide(acc, r["id"])
    for r in ordered[:100]:
        acc.activities[r["id"]] = AccError(500, "failure")
    monkeypatch.setattr(sync, "HISTORY_BY_ID_MAX", 100)
    # Complete the selected slice despite failures, as a full sync does.
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert len(calls(acc, "rfi_activities")) == 100
    clock.advance(minutes=1)
    acc.calls.clear()
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert len(calls(acc, "rfi_activities")) <= 100
    for r in ordered[100:]:
        assert store.get_rfi_history(PID, r["id"])["activity"]


def test_private_retry_without_updated_at_still_reads_history(clock, monkeypatch):
    store, acc, rfis = env(clock, monkeypatch, n=1)
    r = dict(rfis[0])
    del r["updatedAt"]
    store.upsert_detail_rows(PID, [r])
    store.set_activity_log(PID, {r["id"]: ("old", None, [])})
    store.set_history_inaccessible(PID, [r["id"]])
    hide(acc, r["id"])
    out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    assert calls(acc, "rfi_activities") == [r["id"]]
    assert store.get_rfi(PID, r["id"]).history_inaccessible_at is None
    assert out["status"] == "ok"


def test_detail_no_view_permission_marks_read_history_inaccessible(clock, monkeypatch):
    """An RFI whose history was read becomes private: ACC's search drops it and its detail
    read is refused with "no view permission on rfi". It is marked history-inaccessible
    (ignored), not a detail failure; a later successful read clears the mark."""
    store, acc, rfis = env(clock, monkeypatch, n=3)
    sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    rid = rfis[0]["id"]
    hide(acc, rid)
    acc.detail_errors[rid] = NO_VIEW
    acc.activities[rid] = NO_VIEW
    acc.comments[rid] = NO_VIEW
    acc.calls.clear()
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] in ("ok", "warning"), res
    assert rid in calls(acc, "rfi_detail")
    assert not res["counts"].get("detail_failed"), res
    assert store.get_rfi(PID, rid).history_inaccessible_at is not None
    assert store.view_health(PID)["history_inaccessible"] == 1
    assert res["counts"].get("history_inaccessible") == 1
    # visible again: the next read clears the mark
    acc.detail_errors.clear()
    acc.activities[rid] = []
    acc.comments[rid] = []
    clock.advance(minutes=1)
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert store.get_rfi(PID, rid).history_inaccessible_at is None
    assert store.view_health(PID)["history_inaccessible"] == 0


def test_persistent_failures_do_not_starve_older_attempts(clock, monkeypatch):
    """100 unread RFIs the search omits + 16 newer ones that always fail: the failing 16 lead
    only until tried; later backfills read the rest (oldest attempt first)."""
    store, acc, rfis = env(clock, monkeypatch, n=116, comments=0)
    omitted, failing = rfis[:100], rfis[100:]
    for r in omitted:
        hide(acc, r["id"])
    for r in failing:
        acc.activities[r["id"]] = AccError(500, "boom")
    tried: set[str] = set()
    for _ in range(3):
        sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
        tried |= set(calls(acc, "rfi_activities"))
        acc.calls.clear()
        clock.advance(minutes=1)
    assert tried == {r["id"] for r in rfis}
    for r in omitted:
        assert store.get_rfi_history(PID, r["id"])["activity"]


def test_inaccessible_marks_are_retried_by_incremental_runs(clock, monkeypatch):
    """A transient "no view permission" (e.g. a detail read of an unchanged RFI outside the
    incremental window) is retried by the next incremental runs, a few per run, oldest attempt
    first, and a successful read clears the mark."""
    store, acc, rfis = env(clock, monkeypatch, n=5)
    sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    ids = {r["id"] for r in rfis[:3]}
    store.set_history_inaccessible(PID, ids)  # as `fetch_details` marks a detail 403
    monkeypatch.setattr(sync, "INCREMENTAL_INACCESSIBLE_RETRY_MAX", 2)
    clock.advance(hours=6)  # past the per-RFI retry back-off
    read: list[str] = []
    for _ in range(2):
        acc.calls.clear()
        clock.advance(minutes=10)
        res = run_sync(acc, store, PID, "incremental", now=clock, expect_platform=NO_PICK_CHECK)
        assert res["status"] in ("ok", "warning"), res
        got = calls(acc, "rfi_activities")
        assert len(got) <= 2
        read += got
    assert set(read) == ids
    assert all(store.get_rfi(PID, i).history_inaccessible_at is None for i in ids)
    assert store.view_health(PID)["history_inaccessible"] == 0


def test_incremental_retries_each_inaccessible_rfi_at_most_every_6_hours(clock, monkeypatch):
    """A private RFI mostly stays private: scheduled incrementals skip a marked RFI whose last
    history attempt is younger than INCREMENTAL_INACCESSIBLE_RETRY_EVERY (6 h), oldest attempt
    first among the due ones; full syncs retry marked RFIs whatever the age."""
    store, acc, rfis = env(clock, monkeypatch, n=4)
    sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    marked = [r["id"] for r in rfis[:3]]
    for rid in marked:
        acc.activities[rid] = NO_VIEW
    store.set_history_inaccessible(PID, marked)
    assert sync.INCREMENTAL_INACCESSIBLE_RETRY_EVERY == timedelta(hours=6)

    def incremental() -> list[str]:
        acc.calls.clear()
        res = run_sync(acc, store, PID, "incremental", now=clock, expect_platform=NO_PICK_CHECK)
        assert res["status"] in ("ok", "warning"), res
        return calls(acc, "rfi_activities")

    clock.advance(minutes=10)  # attempted by the backfill just now: not due
    assert incremental() == []
    clock.advance(hours=6)
    assert set(incremental()) == set(marked)  # due: retried (and refused again)
    assert all(store.get_rfi(PID, i).history_inaccessible_at is not None for i in marked)
    for _ in range(3):  # within the back-off: no re-read
        clock.advance(hours=1)
        assert incremental() == []
    store.set_history_attempted(PID, marked[:1])  # marked[0] tried later than the others
    clock.advance(hours=3, minutes=1)  # the others are due, marked[0] is not
    assert set(incremental()) == set(marked[1:])
    acc.calls.clear()
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] in ("ok", "warning"), res
    assert set(marked) <= set(calls(acc, "rfi_activities"))  # full: whatever the age


def test_changed_with_nya_rfi_keeps_an_incremental_slot(clock):
    """Many never-tried RFIs do not push a changed, previously read "with NYA now" RFI out of
    the incremental crawl: part of the cap keeps the stale / with-NYA priority order."""
    nya = fx.make_rfi()  # open, assigned to NYA
    store, acc = make_env(clock, [nya])
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert store.history_attempted(PID, [nya["id"]])
    clock.advance(hours=1)
    for _ in range(sync.INCREMENTAL_ACTIVITY_MAX_RFIS + 6):
        r = acc.add(fx.make_rfi(status="closed"))
        acc.edit(r["id"], title="new")
    acc.edit(nya["id"], title="changed")
    acc.calls.clear()
    res = run_sync(acc, store, PID, "incremental", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] in ("ok", "warning"), res
    got = calls(acc, "rfi_activities")
    assert len(got) == sync.INCREMENTAL_ACTIVITY_MAX_RFIS
    assert nya["id"] in got


def test_skipped_comment_reads_are_not_stamped_as_attempts(clock, monkeypatch):
    """Comments-only jobs the comments breaker skips never started a read: no attempt stamp,
    so they keep their place in the rotation."""
    monkeypatch.setattr(sync, "CRAWL_CHUNK", 1)  # one RFI at a time: deterministic order
    store, acc, rfis = env(clock, monkeypatch, n=12)
    sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    ids = [r["id"] for r in rfis]
    before = store.history_attempted(PID, ids)
    assert set(before) == set(ids)
    clock.advance(minutes=5)
    for rid in ids:  # comments due, activity current: comments-only jobs
        acc.edit(rid, bump=False, commentsCount=2)
        acc.comments[rid] = AccError(403, "forbidden")
    acc.calls.clear()
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert calls(acc, "rfi_activities") == []
    started = set(calls(acc, "rfi_comments"))
    assert len(started) == sync.COMMENTS_BREAKER_STRIKES
    after = store.history_attempted(PID, ids)
    assert {rid for rid in ids if after[rid] != before[rid]} == started


def test_scheduled_incremental_retries_inaccessible_on_open_refresh_never(clock, monkeypatch):
    """Scheduled incremental syncs re-read up to INCREMENTAL_INACCESSIBLE_RETRY_MAX marked RFIs
    by id, oldest attempt first; the on-open refresh (no lookups) makes no such ACC call."""
    store, acc, rfis = env(clock, monkeypatch, n=9)
    sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    marked = [r["id"] for r in rfis[:8]]
    store.set_history_inaccessible(PID, marked)
    for rid in reversed(marked):  # marked[-1] attempted longest ago
        clock.advance(minutes=1)
        store.set_history_attempted(PID, [rid])
    clock.advance(hours=6)  # past the per-RFI retry back-off
    acc.calls.clear()
    res = run_sync(acc, store, PID, "incremental", now=clock, lookups=False,
                   allow_full_fallback=False, expect_platform=NO_PICK_CHECK)
    assert res["status"] in ("ok", "warning"), res
    assert calls(acc, "rfi_activities") == [] and calls(acc, "rfi_comments") == []
    assert not set(calls(acc, "rfi_detail")) & set(marked)
    assert all(store.get_rfi(PID, i).history_inaccessible_at is not None for i in marked)
    res = run_sync(acc, store, PID, "incremental", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] in ("ok", "warning"), res
    assert sync.INCREMENTAL_INACCESSIBLE_RETRY_MAX == 6
    assert set(calls(acc, "rfi_activities")) == set(marked[-6:])
    assert all(store.get_rfi(PID, i).history_inaccessible_at is None for i in marked[-6:])
    assert all(store.get_rfi(PID, i).history_inaccessible_at is not None for i in marked[:2])


def test_backfill_ignores_priority_slots_for_failing_with_nya_rfis(clock, monkeypatch):
    """16 stale with-NYA RFIs that always fail do not lead every backfill (they would fill the
    first chunk and trip the failure stop each run): backfills go strictly oldest attempt
    first, so within 3 runs every RFI is attempted."""
    store, acc, rfis = env(clock, monkeypatch, n=100, comments=0)
    store2_rfis = []
    for _ in range(16):
        r = acc.add(fx.make_rfi())  # open, assigned to NYA: with NYA now
        acc.activities[r["id"]] = AccError(500, "boom")
        store2_rfis.append(r)
    with monkeypatch.context() as m:
        m.setattr(sync, "FULL_ACTIVITY_MAX_RFIS", 0)  # stored, nothing read yet
        run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    failing = [r["id"] for r in store2_rfis]
    store.mark_history_stale(PID, failing)
    tried: set[str] = set()
    for _ in range(3):
        acc.calls.clear()
        clock.advance(minutes=1)
        sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
        tried |= set(calls(acc, "rfi_activities"))
    assert set(failing) <= tried
    assert tried == {r["id"] for r in rfis} | set(failing)


def test_stale_mark_does_not_bring_a_private_rfi_into_every_incremental(clock, monkeypatch):
    store, acc, rfis = env(clock, monkeypatch, n=3)
    sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    rid = rfis[0]["id"]
    acc.activities[rid] = NO_VIEW
    store.set_history_inaccessible(PID, [rid])
    store.mark_history_stale(PID, [rid])

    def incremental() -> list[str]:
        acc.calls.clear()
        res = run_sync(acc, store, PID, "incremental", now=clock, expect_platform=NO_PICK_CHECK)
        assert res["status"] in ("ok", "warning"), res
        return calls(acc, "rfi_activities")

    clock.advance(minutes=10)  # attempted by the backfill just now
    assert rid not in incremental()
    clock.advance(minutes=10)
    assert rid not in incremental()
    clock.advance(hours=6)
    assert rid in incremental()  # due again


def test_backfill_surfaces_page_cap_cuts_and_unreadable_entries(clock, monkeypatch):
    """C4 / C3: a batch whose ACC lists were cut at the page cap, or whose logs hold entries we
    cannot read, says so (plain words, counted) instead of passing as a clean read."""
    from collections import Counter

    store, acc, rfis = env(clock, monkeypatch, n=2)
    acc.activities[rfis[0]["id"]].append({"published": "never", "model": "rfi"})
    acc.truncations = Counter()
    real = acc.rfi_activities

    def capped(rfi_id):
        acc.truncations["construction/rfis/v3/projects/{id}/rfis/{id}/activities"] += 1
        return real(rfi_id)

    monkeypatch.setattr(acc, "rfi_activities", capped)
    out = sync.backfill_history(acc, store, PID, expect_platform=NO_PICK_CHECK, sleep=no_sleep)
    assert out["status"] == "warning", out
    assert out["counts"]["acc_truncated"] == 2 and out["counts"]["activity_unparseable"] == 1
    assert ("some ACC lists were cut at the page limit (the rest was not read): "
            "activity logs 2") in out["warnings"]
    assert any("1 entry could not be read" in w for w in out["warnings"])


def test_unconfirmed_round_logs_lead_incremental_crawls_only(clock, monkeypatch):
    """A reopened RFI whose current round only the sync saw leads the incremental crawl's
    reserved slots (its log confirms the round); full crawls / backfills keep their order."""
    from backend.rfi_rounds import RfiRound
    monkeypatch.setattr(sync, "CRAWL_CHUNK", 1)  # one RFI at a time: deterministic order
    target = fx.make_rfi(status="closed")
    store, acc = make_env(clock, [target])
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    start = clock()
    clock.advance(minutes=5)  # the reopen is seen after the log was read
    store.upsert_rfi_rounds(PID, {target["id"]: [RfiRound(1, None, "first"),
                                                 RfiRound(2, start, "sync")]})
    clock.advance(hours=1)
    assert store.unconfirmed_round_ids(PID) == [target["id"]]
    for _ in range(sync.INCREMENTAL_ACTIVITY_MAX_RFIS + 6):
        r = acc.add(fx.make_rfi(status="closed"))
        acc.edit(r["id"], title="new")
    acc.edit(target["id"], title="changed")
    acc.calls.clear()
    res = run_sync(acc, store, PID, "incremental", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] in ("ok", "warning"), res
    assert calls(acc, "rfi_activities")[0] == target["id"]
    # the log was read after the round was first seen: no longer unconfirmed
    assert store.unconfirmed_round_ids(PID) == []
