"""ACC Submittals adapter (`backend.acc.submittals`, submittals plan Task 5), against the
anonymized live payloads of the Task 0 probe in `tests/fixtures/submittals/`."""
from __future__ import annotations

import copy
import json
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import unquote

import pytest

from backend.acc import client as client_mod
from backend.acc import submittals as accs
from backend.acc.client import RATE_PAUSE, SCOPES, SUBMITTALS_RATE_PAUSE, AccClient
from backend.sources.paging import page_verified
from backend.sources.submittals import (SourceError, SubmittalSource, parties_json,
                                        record_json, revisions_json, revisions_from_json)
from tests.fakes import FakeHttp, InMemoryStore
from tests.test_acc_client import Sleeps, make_settings, sequence

PID = "proj-1"
PLATFORM = "plat-1"
UTC = timezone.utc
FIX = Path(__file__).parent / "fixtures" / "submittals"
SUB = f"construction/submittals/v2/projects/{PLATFORM}/"


def fx(name: str):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _isolated_rate_state():
    RATE_PAUSE.reset()
    SUBMITTALS_RATE_PAUSE.reset()
    accs.set_process_rate(accs.SERVER_PER_MINUTE)
    yield
    RATE_PAUSE.reset()
    SUBMITTALS_RATE_PAUSE.reset()
    accs.set_process_rate(accs.SERVER_PER_MINUTE)


class FreeBucket(accs.RateBucket):
    def __init__(self):
        super().__init__(10_000)
        self.taken = 0

    def take(self):
        self.taken += 1
        return 0.0


def make_source(http, *, user="user-nya-1", clock=None, now=None):
    store = InMemoryStore()
    store.replace_connection(PID, "tok", "ref", 3600, user, "NYA Person")
    kw = {}
    if clock is not None:
        kw["monotonic"] = lambda: clock[0]
    if now is not None:
        kw["now"] = lambda: now
    sleeps = Sleeps()
    client = AccClient(make_settings(), store, PID, PLATFORM, http=http, sleep=sleeps, **kw)
    return accs.AccSubmittalSource(client, bucket=FreeBucket()), sleeps


def ok(body):
    return lambda *_: (200, body)


def page(rows, total=None):
    return {"pagination": {"limit": 50, "offset": 0,
                           "totalResults": len(rows) if total is None else total},
            "results": rows}


# ---------------------------------------------------------------- record conversion

def test_record_from_fixture():
    rec = accs.record_from_acc(fx("items_page.json")["results"][1])
    assert rec.state == "closed"
    assert rec.number == "00590"  # customIdentifierHumanReadable
    assert rec.status_label == "Closed"
    assert rec.revision == 0 and rec.spec_section == "03 20 00"
    assert rec.package == "package-0001"  # the package key: titles repeat (C2)
    assert [(p.kind, p.source_id) for p in rec.ball_in_court] == [("user", "user-0013")]
    assert (rec.manager.kind, rec.subcontractor.kind) == ("user", "user")
    assert [(w.kind, w.source_id) for w in rec.watchers][-2:] == [("company", "company-0001"),
                                                                  ("company", "company-0002")]
    data = record_json(rec)
    assert not {"stateId", "statusId", "folderUrn", "permittedActions"} & (set(data) - {"source"})
    assert "permittedActions" not in data["source"]["raw"]
    assert data["source"]["raw"]["stateId"] == "sbc-2"  # raw kept
    assert data["source"]["raw"]["packageTitle"] == "title-0004"


def test_every_source_key_is_stored():
    """User decision (2026-12-07): every key ACC sends is stored (mapped, or raw only), the
    person-id keys, `customAttributes` and `ballInCourt` included; only the per-user
    `permittedActions` are dropped."""
    for payload in fx("items_page.json")["results"]:
        raw = record_json(accs.record_from_acc(payload))["source"]["raw"]
        assert set(raw) == set(payload) - {"permittedActions"}
    with_attrs = next(r for r in fx("items_page.json")["results"] if r["customAttributes"])
    raw = record_json(accs.record_from_acc(with_attrs))["source"]["raw"]
    assert raw["customAttributes"][0]["value"] == [{"value": "INC5", "isRemoved": False}]
    for key in ("createdBy", "updatedBy", "submittedBy", "sentToReviewBy", "publishedBy",
                "respondedBy", "ballInCourt", "customAttributes"):
        assert key in accs.UNMAPPED_KEYS, key


def test_ball_in_court_list_is_never_a_party():
    """`ballInCourt` (undocumented, 3/50 closed items) differs from `ballInCourtUsers`: only
    the latter are the holders."""
    item = next(r for r in fx("items_page.json")["results"] if r["id"] == "item-0048")
    assert item["ballInCourt"] != item["ballInCourtUsers"]
    rec = accs.record_from_acc(item)
    assert [p.source_id for p in rec.ball_in_court] == item["ballInCourtUsers"]
    assert rec.unmapped_filled == ()


def test_unspecified_number_is_none():
    rows = fx("items_page.json")["results"]
    recs = [accs.record_from_acc(r) for r in rows]
    assert recs[6].number is None  # customIdentifier null, "Unspecified"
    assert accs.item_number({"customIdentifier": "x",
                             "customIdentifierHumanReadable": "033100-Unspecified"}) is None
    assert sorted(r.number_sort for r in recs)[-1] == recs[6].number_sort
    assert recs[0].number_sort < recs[6].number_sort
    assert accs.number_sort("A-9") < accs.number_sort("A-10")  # natural order


def test_unknown_state_maps_to_unknown():
    payload = {**fx("item.json"), "stateId": "zzz"}
    rec = accs.record_from_acc(payload)
    assert rec.state == "unknown"
    assert rec.raw["stateId"] == "zzz"
    assert rec.status_label is None


def test_every_payload_key_mapped_or_listed():
    keys = fx("item_keys.json")["keys"]
    filled = {k for k, v in keys.items() if v["filled"] > 0}
    known = accs.MAPPED_KEYS | set(accs.UNMAPPED_KEYS) | {
        acc for acc, _, _ in accs.MAPPED_EXTRA_KEYS.values()}
    assert filled - known == set()
    assert all(reason.strip() for reason in accs.UNMAPPED_KEYS.values())
    assert not accs.MAPPED_KEYS & set(accs.UNMAPPED_KEYS)
    for _acc_key, kind, label in accs.MAPPED_EXTRA_KEYS.values():
        assert kind in {"string", "int", "date", "datetime"} and label


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def test_named_dates_from_fixture():
    rec = accs.record_from_acc(fx("item.json"))
    assert rec.created_at == _at("2024-06-20T14:52:06.833428Z")
    assert rec.required_approval_date is None and rec.manager_due_date is None
    assert rec.submitter_due_date == date(2024, 6, 24)
    assert rec.lead_time_days is None
    assert rec.sent_to_review_at == _at("2024-07-01T20:06:27.520443Z")
    assert rec.returned_at == _at("2024-07-09T22:38:06.087597Z")
    assert rec.published_at == _at("2024-07-09T23:27:48.661930Z")
    assert rec.due_date is None and rec.required_on_site_date is None
    assert rec.extra["requiredSubmissionDate"] is None
    assert rec.extra["sentToSubmitterAt"] == _at("2024-06-24T20:37:55.588655Z")
    assert rec.extra["systemNumber"] == 112
    assert rec.unmapped_filled == ()
    # every live item: nothing filled that the adapter neither maps nor lists
    assert all(accs.record_from_acc(r).unmapped_filled == ()
               for r in fx("items_page.json")["results"])


def test_unmapped_filled_key_reported():
    rec = accs.record_from_acc({**fx("item.json"), "brandNewField": "x", "emptyNew": None,
                                "blankNew": "", "listNew": []})
    assert rec.unmapped_filled == ("brandNewField",)
    assert rec.raw["brandNewField"] == "x"


def test_task_assigned_to_type_string():
    task = accs.task_from_acc({"id": "t", "assignedTo": "C9", "assignedToType": "2",
                               "status": "in-progress"})
    assert (task.party.kind, task.party.source_id) == ("company", "C9")
    assert accs.task_from_acc({"id": "t", "assignedTo": "R9", "assignedToType": 3}
                              ).party.kind == "role"


def test_task_status_hyphenated():
    for acc, neutral in (("not-started", "not_started"), ("in-progress", "in_progress"),
                         ("completed", "completed"), ("paused", "unknown"), (None, "unknown")):
        task = accs.task_from_acc({"id": "t", "assignedTo": "U", "assignedToType": "1",
                                   "status": acc})
        assert task.status == neutral
    step = accs.step_from_acc({"id": "s", "stepNumber": 2, "status": "in-progress"}, [])
    assert (step.number, step.status) == (2, "in_progress")


def test_unmapped_response_category():
    http = FakeHttp()
    http.route("GET", SUB + "responses", ok(fx("responses.json")))
    for p in ("item-types", "specs", "packages"):
        http.route("GET", SUB + p, ok(page([])))
    http.route("GET", SUB + "metadata", ok(fx("metadata.json")))
    http.route("GET", "construction/admin/v1/", lambda *_: (403, {"detail": "no"}))
    src, _ = make_source(http)
    lk = src.lookups()
    by_key = {r.key: r for r in lk.responses}
    # `GET metadata` responseCategories: 1 Approved, 2 Rejected, 3 Revise and Resubmit
    assert {k: (r.label, r.category) for k, r in by_key.items()
            if k in ("id-0214", "id-0220", "id-0221")} == {
        "id-0214": ("Approved", "approved"), "id-0220": ("Rejected", "rejected"),
        "id-0221": ("Revise and resubmit", "revise_resubmit")}
    assert by_key["id-0214"].active is False and by_key["id-0219"].active is True
    assert {c["id"]: c["value"] for c in fx("metadata.json")["responseCategories"]} == {
        "1": "Approved", "2": "Rejected", "3": "Revise and Resubmit"}
    assert lk.party_names == {}


def test_unknown_response_category_unmapped():
    http = FakeHttp()
    http.route("GET", SUB + "responses", ok(page([{"id": "r9", "value": "Odd",
                                                   "categoryId": "9", "isActive": False}])))
    for p in ("item-types", "specs", "packages"):
        http.route("GET", SUB + p, ok(page([])))
    http.route("GET", SUB + "metadata", ok(fx("metadata.json")))
    http.route("GET", "construction/admin/v1/", lambda *_: (403, {"detail": "no"}))
    src, _ = make_source(http)
    (r,) = src.lookups().responses
    assert (r.category, r.label, r.active) == ("unmapped", "Odd", False)


def test_package_labels_distinct():
    """Check C2: 25 of 275 UCSF package titles repeat; options are keyed by package id and a
    repeated title carries its package number."""
    labels = accs.package_labels([
        {"id": "p1", "identifier": 12, "title": "Door Hardware"},
        {"id": "p2", "identifier": 31, "title": "door hardware"},
        {"id": "p3", "identifier": 7, "title": "Concrete"},
        {"id": "p4", "identifier": 9, "title": None},
        {"id": "p5", "title": "Concrete"}])
    assert labels["p1"] == "Door Hardware (12)" and labels["p2"] == "door hardware (31)"
    assert labels["p4"] == "9"
    assert {labels["p3"], labels["p5"]} == {"Concrete (7)", "Concrete"}
    assert len({v.casefold() for v in labels.values()}) == 5


# ---------------------------------------------------------------- paging and filters

def _items_http(n_items: int, *, refuse_sort: bool = False):
    items = [{**fx("item.json"), "id": f"item-{i}", "customIdentifier": str(i),
              "customIdentifierHumanReadable": str(i)} for i in range(n_items)]
    http = FakeHttp()

    def handler(method, url, headers, params, *_):
        if refuse_sort and "sort" in params:
            return 400, {"detail": "invalid sort"}
        rows = items
        if "filter[stateId]" in params:
            rows = [r for r in rows if r["stateId"] in params["filter[stateId]"].split(",")]
        off, lim = int(params["offset"]), int(params["limit"])
        return 200, page(rows[off:off + lim], len(rows))
    http.route("GET", SUB + "items", handler)
    return http


def test_paging_limit_50_and_total():
    http = _items_http(111)
    src, _ = make_source(http)

    def fetch(offset):
        p = src.list_items(updated_from=None, offset=offset)
        return list(p.items), p.total
    rows, count_ok = page_verified(fetch, page_size=accs.PAGE_LIMIT)
    sent = [(c["params"]["offset"], c["params"]["limit"]) for c in http.calls]
    assert sent == [(0, 50), (50, 50), (100, 50)]
    assert len(rows) == 111 and count_ok is True
    first = src.list_items(updated_from=None, offset=0)
    assert (first.total, first.next_offset) == (111, 50)
    assert src.list_items(updated_from=None, offset=100).next_offset is None


def test_list_sorted_by_id_and_state_filter():
    """Check 6: unsorted paging repeats rows, so the list asks for a stable order (`id`);
    a neutral state lists that ACC state only (S2: `void` lists the void items)."""
    http = _items_http(3)
    src, _ = make_source(http)
    src.list_items(updated_from=None, offset=0)
    assert http.calls[0]["params"]["sort"] == accs.LIST_SORT == "id asc"
    assert "filter[stateId]" not in http.calls[0]["params"]
    src.list_items(updated_from=None, offset=0, state="void")
    assert http.calls[1]["params"]["filter[stateId]"] == "void"
    src.list_items(updated_from=None, offset=0, state="closed")
    assert http.calls[2]["params"]["filter[stateId]"] == "sbc-2"
    with pytest.raises(SourceError):
        src.list_items(updated_from=None, offset=0, state="superseded")
    # a tuple of states: one comma-separated filter (S1, proved live 2026-12-09)
    src.list_items(updated_from=None, offset=0,
                   state=("awaiting_submission", "submitted", "in_review", "reviewed"))
    assert http.calls[3]["params"]["filter[stateId]"] == "sbc-1,mgr-1,rev,mgr-2"
    with pytest.raises(SourceError):
        src.list_items(updated_from=None, offset=0, state=("in_review", "superseded"))
    with pytest.raises(SourceError):
        src.list_items(updated_from=None, offset=0, state=())


def test_list_sort_refused_falls_back_unsorted():
    http = _items_http(3, refuse_sort=True)
    src, _ = make_source(http)
    got = src.list_items(updated_from=None, offset=0)
    assert len(got.items) == 3
    assert [("sort" in c["params"]) for c in http.calls] == [True, False]
    src.list_items(updated_from=None, offset=0)  # remembered: no second refused call
    assert "sort" not in http.calls[-1]["params"] and len(http.calls) == 3


def test_updated_from_filter_format():
    http = _items_http(1)
    src, _ = make_source(http, now=datetime(2026, 12, 6, 3, tzinfo=UTC))
    src.list_items(updated_from=date(2026, 12, 4), offset=0)
    assert http.calls[0]["params"]["filter[updatedAt]"] == "2026-12-04..2026-12-06"
    src.list_items(updated_from=None, offset=0)
    assert "filter[updatedAt]" not in http.calls[1]["params"]


def test_404_project_not_supported():
    http = FakeHttp().route("GET", SUB + "items", lambda *_: (404, {"detail": "no project"}))
    src, _ = make_source(http)
    with pytest.raises(SourceError) as e:
        src.list_items(updated_from=None, offset=0)
    assert (e.value.code, e.value.status) == ("not_supported", 404)


def test_403_forbidden():
    http = FakeHttp().route("GET", SUB + "items", lambda *_: (403, {"detail": "denied"}))
    src, _ = make_source(http)
    with pytest.raises(SourceError) as e:
        src.list_items(updated_from=None, offset=0)
    assert (e.value.code, e.value.status) == ("forbidden", 403)
    assert "denied" in e.value.body


def test_item_404_returns_none():
    http = FakeHttp().route("GET", SUB + "items/gone", lambda *_: (404, {}))
    http.route("GET", SUB + "items/void-1", ok({**fx("item.json"), "id": "void-1",
                                                "stateId": "void"}))
    src, _ = make_source(http)
    assert src.item("gone") is None
    assert src.item("void-1").state == "void"


def test_item_403_raises_forbidden():
    http = FakeHttp().route("GET", SUB + "items/private", lambda *_: (403, {}))
    src, _ = make_source(http)
    with pytest.raises(SourceError) as e:
        src.item("private")
    assert e.value.code == "forbidden"


def test_calls_counted_and_bucket_drawn():
    http = _items_http(3)
    src, _ = make_source(http)
    src.list_items(updated_from=None, offset=0)
    src.list_items(updated_from=None, offset=0)
    assert src.calls == 2 and src.bucket.taken == 2


# ---------------------------------------------------------------- rate

def test_rate_bucket_caps_per_minute():
    clock = [0.0]
    sleeps = []
    bucket = accs.RateBucket(350, clock=lambda: clock[0], sleep=sleeps.append)
    for _ in range(350):
        bucket.take()
    assert sleeps == []
    bucket.take()
    assert len(sleeps) == 1 and sleeps[0] == pytest.approx(60 / 350)


def test_rate_bucket_refills():
    clock = [0.0]
    sleeps = []
    bucket = accs.RateBucket(60, clock=lambda: clock[0], sleep=sleeps.append)
    for _ in range(60):
        bucket.take()
    clock[0] = 10.0  # 10 calls refilled
    for _ in range(10):
        bucket.take()
    assert sleeps == []


def test_bucket_is_process_wide():
    a = accs.AccSubmittalSource(object())
    b = accs.AccSubmittalSource(object())
    assert a.bucket is b.bucket is accs.SUBMITTALS_BUCKET
    assert accs.SUBMITTALS_BUCKET.per_minute == accs.SERVER_PER_MINUTE == 350
    accs.set_process_rate(accs.CLI_PER_MINUTE)
    assert a.bucket.per_minute == b.bucket.per_minute == 200
    assert accs.SERVER_PER_MINUTE + accs.CLI_PER_MINUTE < 600


def test_submittal_429_does_not_pause_rfi():
    clock = [100.0]
    http = FakeHttp()
    http.route("GET", SUB + "items", sequence((429, {}, {"Retry-After": "30"}),
                                              (200, page([]))))
    http.route("POST", "search:rfis", ok({"results": [], "pagination": {}}))
    src, sleeps = make_source(http, clock=clock)
    src.list_items(updated_from=None, offset=0)
    assert SUBMITTALS_RATE_PAUSE.until() == pytest.approx(130.0)
    assert RATE_PAUSE.until() == 0.0
    before = list(sleeps)
    src.client.search_rfis({"limit": 1})
    assert list(sleeps) == before  # the RFI call was sent without waiting
    # a second Submittals call does wait for its own pause
    http.route("GET", SUB + "metadata", ok({}))
    src.client.submittals_get("metadata")
    assert sum(sleeps[len(before):]) == pytest.approx(30.0)


def test_crawl_workers_by_hour():
    assert accs.crawl_workers(datetime(2026, 12, 6, 18, tzinfo=UTC)) == 2  # 10:00 PT
    assert accs.crawl_workers(datetime(2026, 12, 6, 10, tzinfo=UTC)) == 3  # 02:00 PT
    assert accs.crawl_workers(datetime(2026, 12, 7, 4, tzinfo=UTC)) == 3   # 20:00 PT
    src, _ = make_source(FakeHttp())
    assert src.crawl_workers(datetime(2026, 12, 6, 18, tzinfo=UTC)) == 2


def test_scopes_unchanged():
    assert SCOPES == "data:read account:read offline_access"
    assert client_mod.SCOPES == SCOPES


def test_source_satisfies_protocol():
    src, _ = make_source(FakeHttp())
    assert isinstance(src, SubmittalSource)
    assert src.name == "acc"


# ---------------------------------------------------------------- revisions and files

def _revisions_http():
    http = FakeHttp()
    http.route("GET", SUB + "items/item-0001/revisions", ok(fx("revisions.json")))
    http.route("GET", SUB + "items/item-0001/steps", ok(fx("steps.json")))
    http.route("GET", SUB + "items/item-0001", ok(fx("item.json")))
    return http


def test_revisions_past_inline_current_from_item():
    """A7 (check 9): the revisions list holds only past revisions, steps and tasks inline
    (`stepId` / `taskId`, no status); the current one is the item's, its steps
    `items/{id}/steps`. 2 calls with the stored record."""
    http = _revisions_http()
    src, _ = make_source(http)
    current = record_json(accs.record_from_acc(fx("item.json")))
    revs = src.revisions("item-0001", current=current)
    assert [c["url"].split("item-0001")[-1] for c in http.calls] == ["/revisions", "/steps"]
    assert [r.number for r in revs] == [0, 1]
    rev0, rev1 = revs
    assert [s.source_id for s in rev0.steps] == ["step-0001", "step-0002"]
    nya_task = rev0.steps[0].tasks[0]
    assert (nya_task.source_id, nya_task.party.source_id, nya_task.status) == (
        "task-0001", "user-nya-1", "completed")  # status from completedAt
    assert nya_task.responded_at == _at("2024-06-20T17:20:54.091052Z")
    assert nya_task.due_date == date(2024, 6, 21)  # the step's due date (no task dueDate)
    assert rev0.steps[1].tasks[0].status == "in_progress"  # started, never completed
    assert rev0.steps[0].status == "completed"
    assert rev0.response_key == "id-0216"
    assert rev0.received_from_submitter == _at("2024-06-20T15:00:20.936192Z")
    # the current revision: the item's fields, the steps call's tasks
    assert rev1.response_key == "id-0219"
    assert rev1.received_from_submitter == _at("2024-06-24T20:38:59.205763Z")
    assert rev1.returned_at == _at("2024-07-09T22:38:06.087597Z")
    assert (rev1.manager.kind, rev1.manager.source_id) == ("user", "user-0005")
    assert [s.status for s in rev1.steps] == ["completed", "completed"]
    assert rev1.steps[0].tasks[0].party.source_id == "user-nya-1"
    assert rev1.steps[0].tasks[0].due_date == date(2024, 7, 16)  # its stepDueDate
    rec = accs.record_from_acc(fx("item.json"))
    reviewers = [p for p in parties_json(rec, revs) if p["role"] == "reviewer"]
    assert {"role": "reviewer", "kind": "user", "id": "user-nya-1", "name": None,
            "revision": 0, "open": False, "started": True, "status": "completed",
            "step": 1} in reviewers
    # the stored round trip is unchanged
    assert revisions_from_json(revisions_json(revs)) == revs


def test_revisions_reads_item_when_record_missing_or_behind():
    for current in (None, {"revision": 0}):  # none stored / stored before revision 1
        http = _revisions_http()
        src, _ = make_source(http)
        revs = src.revisions("item-0001", current=current)
        assert [r.number for r in revs] == [0, 1]
        assert revs[1].response_key == "id-0219"
        assert sum(1 for c in http.calls if c["url"].endswith("items/item-0001")) == 1


def test_revisions_list_holding_the_current_one_keeps_its_number():
    """Should ACC list the current revision among the past ones, the current one wins: no
    phantom revision N+1, its tasks stay on N."""
    data = fx("revisions.json")
    past = [r for r in data["results"] if r.get("revision") == 0][0]
    listed = {**data, "results": [*data["results"], {**past, "revision": 1}],
              "pagination": {**data["pagination"], "totalResults": 2}}
    for current in (None, record_json(accs.record_from_acc(fx("item.json")))):
        http = FakeHttp()
        http.route("GET", SUB + "items/item-0001/revisions", ok(listed))
        http.route("GET", SUB + "items/item-0001/steps", ok(fx("steps.json")))
        http.route("GET", SUB + "items/item-0001", ok(fx("item.json")))
        src, _ = make_source(http)
        revs = src.revisions("item-0001", current=current)
        assert [r.number for r in revs] == [0, 1]
        assert revs[1].response_key == "id-0219"  # the item's, not the listed copy's
        assert revs[1].steps[0].tasks[0].due_date == date(2024, 7, 16)  # the steps call's
        item_reads = sum(1 for c in http.calls if c["url"].endswith("items/item-0001"))
        assert item_reads == 1  # the listed N makes the stored record look behind


def test_steps_without_inline_tasks_read_tasks():
    http = FakeHttp()
    http.route("GET", SUB + "items/i1/revisions", ok(page([])))
    step = {k: v for k, v in fx("steps.json")["results"][0].items() if k != "tasks"}
    http.route("GET", SUB + "items/i1/steps/step-0001/tasks", ok(fx("tasks.json")))
    http.route("GET", SUB + "items/i1/steps", ok(page([step])))
    src, _ = make_source(http)
    (rev,) = src.revisions("i1", current={"revision": 0})
    assert rev.number == 0
    assert rev.steps[0].tasks[0].party.source_id == "user-nya-1"
    # an empty inline task list is trusted (no per-step call)
    http2 = FakeHttp()
    http2.route("GET", SUB + "items/i1/revisions", ok(page([])))
    http2.route("GET", SUB + "items/i1/steps", ok(page([{**step, "tasks": []}])))
    src2, _ = make_source(http2)
    (rev2,) = src2.revisions("i1", current={"revision": 0})
    assert rev2.steps[0].tasks == () and len(http2.calls) == 2


def test_files_from_fixture():
    http = FakeHttp().route("GET", SUB + "items/item-0001/attachments",
                            ok(fx("attachments.json")))
    src, _ = make_source(http)
    files = src.files("item-0001")
    assert len(files) == 11
    assert [(f.ref, f.name, f.category, f.revision, f.uploaded, f.review_task)
            for f in files[:2]] == [
        ("att-0001", "file-0001.pdf", "final_response", 1, True, False),
        ("att-0002", "file-0002.pdf", "previous_final_response", 0, True, False)]
    assert {f.category for f in files} <= set(accs.FILE_CATEGORY.values())
    assert sum(f.review_task for f in files) == 4
    assert http.calls[0]["params"]["limit"] == 50


def test_download_url_from_upload_urn():
    att = {**fx("attachments.json")["results"][0],
           "uploadUrn": "urn:adsk.objects:os.object:wip.dm.prod/abc.pdf"}
    http = FakeHttp().route("GET", SUB + "items/item-0001/attachments", ok(page([att])))
    http.route("GET", "signeds3download",
               ok({"url": "https://cdn.us.oss.api.autodesk.com/b/abc.pdf?X-Amz-Signature=s"}))
    src, _ = make_source(http)
    url, name = src.download_url("item-0001", "att-0001")
    assert url.startswith("https://cdn.us.oss.api.autodesk.com/")
    assert name == "file-0001.pdf"
    signed = [c for c in http.calls if "signeds3download" in c["url"]][0]
    assert unquote(signed["url"]).endswith("oss/v2/buckets/wip.dm.prod/objects/abc.pdf"
                                           "/signeds3download")
    with pytest.raises(SourceError) as e:
        src.download_url("item-0001", "missing")
    assert e.value.code == "not_found"


def test_download_url_host_checked():
    att = {**fx("attachments.json")["results"][0],
           "uploadUrn": "urn:adsk.objects:os.object:wip.dm.prod/abc.pdf"}
    for bad in ("http://bucket.s3.amazonaws.com/abc.pdf?X-Amz-Signature=SECRET",
                "https://evil.example/abc.pdf?X-Amz-Signature=SECRET"):
        http = FakeHttp().route("GET", SUB + "items/item-0001/attachments", ok(page([att])))
        http.route("GET", "signeds3download", ok({"url": bad}))
        src, _ = make_source(http)
        with pytest.raises(SourceError) as e:
            src.download_url("item-0001", "att-0001")
        assert e.value.code == "failed"
        assert "SECRET" not in e.value.body and "SECRET" not in str(e.value)
    assert accs.check_signed_url("https://bucket.s3.us-west-2.amazonaws.com/k?sig=1")


# ---------------------------------------------------------------- account

def _account_http(me, *, admin=None, items=()):
    http = FakeHttp()
    http.route("GET", SUB + "users/me", ok(me))
    if admin is None:
        http.route("GET", "construction/admin/v1/", lambda *_: (403, {"detail": "no"}))
    else:
        http.route("GET", "construction/admin/v1/", ok(admin))
    http.route("GET", SUB + "items", ok(page(list(items))))
    return http


def test_account_admin_forbidden_falls_back():
    item = copy.deepcopy(fx("item.json"))
    item["tasks"] = [{"id": "t", "assignedTo": "C1", "assignedToType": "2",
                      "respondedBy": "user-nya-1", "status": "completed"}]
    src, _ = make_source(_account_http(fx("users_me.json"), items=[item]))
    acct = src.account()
    assert {("user", "user-nya-1"), ("company", "C1")} <= acct.parties
    assert acct.company_role_known is True
    assert "admin_users_forbidden" in acct.notes
    # users/me "roles" are permission levels, never parties
    assert not any(kind == "role" for kind, _ in acct.parties)

    plain = fx("item.json")  # ball in court company-nya, but nothing links it to the user
    src2, _ = make_source(_account_http(fx("users_me.json"), items=[plain]))
    acct2 = src2.account()
    assert acct2.parties == frozenset({("user", "user-nya-1")})
    assert acct2.company_role_known is False
    assert "nya_company_unknown" in acct2.notes


def test_account_from_admin_user():
    admin = {"id": "x", "companyId": "company-nya",
             "roles": [{"id": "role-arch", "name": "Architect"}]}
    http = _account_http(fx("users_me.json"), admin=admin)
    src, _ = make_source(http)
    acct = src.account()
    assert acct.parties == frozenset({("user", "user-nya-1"), ("company", "company-nya"),
                                      ("role", "role-arch")})
    assert acct.company_role_known is True and acct.notes == ()
    assert not any("/items" in c["url"] for c in http.calls)  # no fallback page read


def test_account_cached_with_refresh_false():
    http = _account_http(fx("users_me.json"), admin={"companyId": "company-nya"})
    src, _ = make_source(http)
    first = src.account()
    n = len(http.calls)
    assert src.account(refresh=False) is first
    assert len(http.calls) == n
    src.account()
    assert len(http.calls) > n


def test_account_identity_mismatch():
    src, _ = make_source(_account_http({"id": "someone-else"}), user="user-nya-1")
    with pytest.raises(SourceError) as e:
        src.account()
    assert (e.value.code, e.value.reason) == ("failed", "identity_mismatch")


def test_linked_parties_needs_a_link():
    user = "user-nya-1"
    assert accs.linked_parties({"ballInCourtUsers": [user],
                                "ballInCourtCompanies": ["C1"]}, user) == set()
    assert accs.linked_parties({"steps": [{"tasks": [
        {"assignedTo": "R1", "assignedToType": "3", "completedBy": user}]}]}, user) == {
        ("role", "R1")}
    assert accs.linked_parties({"x": [{"id": user, "companyId": "C2"}]}, user) == {
        ("company", "C2")}


# ---------------------------------------------------------------- review fix round

def test_incomplete_item_read_is_a_failure():
    """A per-item list (attachments, revisions, steps, tasks) whose rows disagree with ACC's
    total is a failed read (`incomplete_read`), never a partial result stored as complete."""
    body = fx("attachments.json")
    short = {**body, "pagination": {**(body.get("pagination") or {}),
                                     "totalResults": len(body["results"]) + 1}}
    http = FakeHttp().route("GET", SUB + "items/item-0001/attachments", ok(short))
    src, _ = make_source(http)
    with pytest.raises(SourceError) as e:
        src.files("item-0001")
    assert e.value.code == "failed" and e.value.reason == "incomplete_read"


def test_incomplete_lookup_read_is_counted():
    """Lookup lists stay lenient (a partial list is better than none) and are counted."""
    src, _ = make_source(FakeHttp())
    calls = iter([page([{"id": "r1", "value": "A"}], total=2), page([], total=2)])
    src._get = lambda path, params=None, missing="not_found": next(calls)
    rows = src._paged("responses", strict=False)
    assert rows == [{"id": "r1", "value": "A"}]
    assert src.count_mismatches["responses"] == 1
