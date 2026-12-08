"""RFI comments + full activity log: client call, sync crawl and the detail-panel timeline
(fakes only; ACC is never called live)."""
from __future__ import annotations

from backend import sync
from backend.errors import AccAuthExpired, AccError
from backend.history import (ACTIVITY_ENTRY_KEYS, ACTIVITY_SNAPSHOT_KEYS, activity_timeline,
                             comment_list, comments_signature, json_safe, log_is_current,
                             replace_mentions, trim_activity)
from backend.sync import NO_PICK_CHECK, run_sync
from tests import fixtures as fx
from tests.fakes import FakeHttp, InMemoryStore
from tests.test_acc_client import make_client
from tests.test_activity import entry, make_env

PID = fx.PROJECT_ID
NYA = fx.NYA_USER_ID


def calls(acc, name):
    return [arg for n, arg in acc.calls if n == name]


# ====================================================================== client

def test_client_rfi_comments_offset_paging():
    comments = [{"id": f"c{i}", "body": f"b{i}"} for i in range(450)]

    def handler(method, url, headers, params, json, data):
        off, lim = int(params.get("offset", 0)), int(params["limit"])
        return 200, {"results": comments[off:off + lim],
                     "pagination": {"limit": lim, "offset": off, "totalResults": len(comments)}}

    http = FakeHttp().route("GET", "/comments", handler)
    got = make_client(http).rfi_comments("rfi/1")
    assert [c["id"] for c in got] == [c["id"] for c in comments]
    first = http.calls[0]
    assert first["method"] == "GET"
    assert first["url"].endswith("construction/rfis/v3/projects/proj-1/rfis/rfi%2F1/comments")
    assert [c["params"].get("offset", 0) for c in http.calls] == [0, 200, 400]
    assert all(c["params"]["limit"] == 200 for c in http.calls)


def test_client_rfi_comments_stops_without_total_and_at_page_cap():
    http = FakeHttp().route("GET", "/comments", lambda *_: (200, {
        "results": [{"id": "c1"}, "junk"], "pagination": {}}))
    assert make_client(http).rfi_comments("r") == [{"id": "c1"}]
    assert len(http.calls) == 1

    http = FakeHttp().route("GET", "/comments", lambda *_: (200, {
        "results": [{"id": "x"}], "pagination": {"totalResults": 10 ** 9}}))
    make_client(http).rfi_comments("r")
    assert len(http.calls) == 10  # COMMENTS_MAX_PAGES


def test_client_rfi_comments_404_raises():
    http = FakeHttp().route("GET", "/comments", lambda *_: (404, {"message": "nope"}))
    try:
        make_client(http).rfi_comments("r")
    except AccError as e:
        assert e.status == 404
    else:
        raise AssertionError("expected AccError")


# ====================================================================== pure helpers

def test_log_is_current():
    assert log_is_current([]) is True
    assert log_is_current([{"id": "1", "model": "rfi"}]) is True
    assert log_is_current([{"id": "1", "model": "rfi"}, {"id": "2"}]) is False
    assert log_is_current(None) is False


def test_comments_signature():
    assert comments_signature({"updatedAt": "u1", "commentsCount": 2}) == "u1|2"
    assert comments_signature({"updatedAt": "u1"}) == "u1|"
    assert comments_signature({"commentsCount": 2}) is None
    assert comments_signature({}) is None


def test_json_safe_strips_nul_and_non_json():
    assert json_safe({"a": "x\x00y", "b": [1, None, {"c": "\x00"}], "d": float("nan")}) == {
        "a": "xy", "b": [1, None, {"c": ""}], "d": None}


def test_json_safe_replaces_lone_surrogates():
    got = json_safe({"k\ud800": ["a\udc00b", "ok é \U0001F600"]})
    assert got == {"k?": ["a?b", "ok é \U0001F600"]}
    import json
    json.dumps(got).encode("utf-8")  # encodable now


def test_trim_activity_keeps_entry_and_condition_leaves_only():
    assert ACTIVITY_ENTRY_KEYS == ("id", "published", "actor", "verb", "model", "differences")
    for leaf in ("status", "assignedTo", "rfiTypeId", "customAttributes", "locations", "dueDate",
                 "priority", "costImpact", "scheduleImpact", "discipline", "category",
                 "managerId", "reviewers"):
        assert leaf in ACTIVITY_SNAPSHOT_KEYS, leaf
    for long_text in ("question", "officialResponse", "responses", "description",
                      "suggestedAnswer", "draftResponses", "title"):
        assert long_text not in ACTIVITY_SNAPSHOT_KEYS, long_text
    e = entry("2026-01-01T00:00:00Z", diffs=[{"propertyName": "status", "newValue": "open"}],
              snapshot={"status": "open", "question": "Q" * 5000, "responses": [{"text": "x"}],
                        "assignedTo": [{"id": "U1"}], "officialResponse": "long",
                        "customAttributes": [{"id": "a", "values": ["o"]}]},
              extra="dropped")
    del e["model"]
    (got,) = trim_activity([e, "junk"])
    assert set(got) == {"id", "published", "actor", "verb", "differences", "rfi"}  # no model sent
    assert got["rfi"] == {"status": "open", "assignedTo": [{"id": "U1"}],
                          "customAttributes": [{"id": "a", "values": ["o"]}]}
    assert got["differences"] == e["differences"]
    assert trim_activity(None) == []


def test_comment_list_names_newest_first_no_ids():
    people = {"U1": "Ann Arch"}
    got = comment_list([
        {"id": "c1", "body": "First", "createdBy": "U1", "createdAt": "2026-01-01T10:00:00Z",
         "updatedAt": "2026-01-01T10:00:00Z", "source": "web"},
        {"id": "c2", "body": "Second\nline", "createdBy": "UNKNOWN9",
         "createdAt": "2026-01-02T10:00:00Z", "updatedAt": "2026-01-03T10:00:00Z",
         "source": "email"},
        {"id": "c3", "body": "  ", "createdBy": "U1", "createdAt": "2026-01-04T10:00:00Z"},
        "junk",
    ], people)
    assert got == [
        {"at": "2026-01-02T10:00:00Z", "who": None, "text": "Second\nline", "edited": True,
         "viaEmail": True},
        {"at": "2026-01-01T10:00:00Z", "who": "Ann Arch", "text": "First", "edited": False,
         "viaEmail": False},
    ]
    assert comment_list(None, people) is None
    assert comment_list([], people) == []


MENTION_ID = "WSF2QNFAP6BDM75Y"
TOMMY = '@{"type": "user", "id": "WSF2QNFAP6BDM75Y", "name": "Tommy Thompson"}'


def mention_comment(body):
    return comment_list([{"id": "c1", "body": body, "createdBy": "U1",
                          "createdAt": "2026-01-01T10:00:00Z"}], {})[0]["text"]


def test_comment_mention_single_reads_name_never_id():
    got = mention_comment(TOMMY + " please note that we have a target date for response of 12/4.")
    assert got == "@Tommy Thompson please note that we have a target date for response of 12/4."
    assert MENTION_ID not in got


def test_comment_mention_people_map_name_wins():
    body = 'Hi @{"type": "user", "id": "U7", "name": "Old Name"}, see above'
    got = comment_list([{"id": "c1", "body": body, "createdAt": "2026-01-01T10:00:00Z"}],
                       {"U7": "New Name"})[0]["text"]
    assert got == "Hi @New Name, see above"
    assert replace_mentions('@{"type": "user", "oxygenId": "OX1"} ok', {"OX1": "Oxy"}) == \
        "@Oxy ok"


def test_comment_mention_without_name_is_unknown_user():
    got = mention_comment('@{"type": "user", "id": "ZZ9QQ"} ping')
    assert got == "@Unknown user ping"
    assert "ZZ9QQ" not in got


def test_comment_two_mentions_and_non_user_types():
    body = (TOMMY + ' and @{"type": "user", "id": "X2", "name": "Ann Arch"} - also '
            '@{"type": "company", "id": "C1", "name": "NYA"} @{"type": "role", "id": "R1"}')
    got = mention_comment(body)
    assert got == "@Tommy Thompson and @Ann Arch - also @NYA @Role"
    for raw in (MENTION_ID, "X2", "C1", "R1", '"type"'):
        assert raw not in got, raw


def test_comment_malformed_mention_left_unchanged():
    for body in ('@{"type": "user", "id": "X1", "name": "Ann" oops', "email me @{not json} ok",
                 "a @{} b", '@{"type": "user"', "@[1, 2] x"):
        assert mention_comment(body) == body.strip()
    # a good mention after a malformed one still reads its name
    assert mention_comment("@{bad} then " + TOMMY) == "@{bad} then @Tommy Thompson"


def test_comment_plain_text_unchanged():
    for body in ("Plain text, no mentions.", "mail a@b.com {x}", "@ someone", '{"id": 1}'):
        assert mention_comment(body) == body
        assert replace_mentions(body, {}) == body


def test_timeline_text_values_mentions_named():
    acts = [entry("2026-01-02T08:00:00Z", actor=("U1", "Ann Arch"), diffs=[
        {"propertyName": "officialResponse", "oldValue": None,
         "newValue": "Per " + TOMMY + " use A"}])]
    (e,) = activity_timeline(acts, CTX)
    assert e["changes"][0]["to"] == "Per @Tommy Thompson use A"
    assert MENTION_ID not in str(e)


CTX = {
    "people": {"U1": "Ann Arch", "U2": "Bo Builder"},
    "locations": {"L1": "Level 1 › Area A"},
    "types": {"T3": "INC 3 - Structural RFI"},
    "attr_labels": {"A1": "Increment"},
    "option_map": {"A1": {"o3": "INC 3"}},
}


def test_activity_timeline_readable_and_id_free():
    acts = [
        entry("2026-01-01T08:00:00Z", verb="create", actor=("U1", "Ann Arch")),
        entry("2026-01-02T08:00:00Z", actor=("ZZZ999", "Zed From Entry"), diffs=[
            {"propertyName": "status", "oldValue": "draft", "newValue": "open"},
            {"propertyName": "assignedTo", "oldValue": [],
             "newValue": [{"id": "U2", "type": "user"}, {"id": "R9", "type": "role"},
                          {"id": "NOPE", "type": "user"}]},
            {"propertyName": "dueDate", "oldValue": None, "newValue": "2026-02-01T00:00:00.000Z"},
            {"propertyName": "locations", "oldValue": [], "newValue": ["L1", "L-unknown"]},
            {"propertyName": "rfiTypeId", "oldValue": None, "newValue": "T3"},
            {"customAttributeId": "A1", "oldValue": [], "newValue": ["o3"]},
            {"customAttributeId": "A-unnamed", "oldValue": [], "newValue": ["secret"]},
            {"propertyName": "syncVersion", "oldValue": "1", "newValue": "2"},
            {"propertyName": "title", "oldValue": "Old", "newValue": "N" * 400},
        ]),
        entry("2026-01-03T08:00:00Z", verb="9f3c-weird!", actor=("", ""), diffs=[
            {"propertyName": "priority", "oldValue": None, "newValue": "High"}]),
        # only hidden fields changed: left out
        entry("2026-01-04T08:00:00Z", diffs=[
            {"propertyName": "syncVersion", "oldValue": "2", "newValue": "3"}]),
        entry("2026-01-05T08:00:00Z", verb="update"),
        "junk",
    ]
    got = activity_timeline(acts, CTX)
    assert [g["at"] for g in got] == ["2026-01-03T08:00:00Z", "2026-01-02T08:00:00Z",
                                      "2026-01-01T08:00:00Z"]  # newest first
    first, second, third = got
    assert third == {"at": "2026-01-01T08:00:00Z", "who": "Ann Arch",
                     "action": "Created the RFI", "changes": []}
    assert second["who"] == "Zed From Entry"  # entry name when the lookup has none
    assert second["action"] == "Updated"
    changes = {c["field"]: c for c in second["changes"]}
    assert changes["Status"] == {"field": "Status", "kind": "text", "from": "Draft",
                                 "to": "Open"}  # the app's status words
    assert changes["Assigned to"]["to"] == "Bo Builder, Role, Unknown user"
    assert changes["Due date"] == {"field": "Due date", "kind": "date", "from": None,
                                   "to": "2026-02-01T00:00:00.000Z"}
    assert changes["Locations"]["to"] == "Level 1 › Area A, Unknown location"
    assert changes["Type"]["to"] == "INC 3 - Structural RFI"
    assert changes["Increment"]["to"] == "INC 3"
    assert len(changes["Title"]["to"]) <= 201 and changes["Title"]["to"].endswith("…")
    assert set(changes) == {"Status", "Assigned to", "Due date", "Locations", "Type",
                            "Increment", "Title"}  # unnamed attribute + noise hidden
    assert first == {"at": "2026-01-03T08:00:00Z", "who": None, "action": "Updated",
                     "changes": [{"field": "Priority", "kind": "enum", "from": None,
                                  "to": "High"}]}
    text = str(got)
    for raw in ("ZZZ999", "U2", "R9", "NOPE", "L-unknown", "T3", "A1", "o3", "secret",
                "syncVersion", "9f3c"):
        assert raw not in text, raw
    assert activity_timeline(None, CTX) is None
    assert activity_timeline([], CTX) == []


def test_activity_timeline_verbs():
    got = activity_timeline([entry("2026-01-01T00:00:00Z", verb=v) for v in (
        "create", "statusChange", "comment", "attachmentAdded")], CTX)
    assert {g["action"] for g in got} == {"Created the RFI", "Status change", "Comment",
                                          "Attachment added"}


RESPONSE_FILE = {"displayName": "RFI-5369-NYA SSK.pdf", "attachmentType": "rfiResponse",
                 "fileName": "5c84c8fa-0392-4b0b-a175-59178229cd8c.pdf",
                 "urn": "urn:adsk.wipprod:dm.lineage:XYZ", "domainEntityId": "resp-1"}


def test_activity_timeline_response_comment_and_attachment_models():
    """Real-shaped entries: a response created with a file (05369), a response edit, a
    comment, an attachment record; the RFI's own create keeps its wording."""
    unnamed = {**RESPONSE_FILE, "displayName": "",
               "fileName": "7e00c8fa-0392-4b0b-a175-59178229cd8c.dwg"}
    acts = [
        entry("2026-01-01T00:00:00Z", verb="create", model="rfi"),
        entry("2026-01-02T00:00:00Z", verb="create", model="response", diffs=[
            {"propertyName": "responseAttachments", "oldValue": None,
             "newValue": [RESPONSE_FILE, unnamed]}]),
        entry("2026-01-03T00:00:00Z", verb="update", model="response"),
        entry("2026-01-04T00:00:00Z", verb="create", model="comment"),
        entry("2026-01-05T00:00:00Z", verb="create", model="attachment"),
        entry("2026-01-06T00:00:00Z", verb="delete", model="attachment"),
        entry("2026-01-07T00:00:00Z", verb="delete", model="response"),
        entry("2026-01-08T00:00:00Z", verb="create", model="officialResponse"),
    ]
    got = {g["at"][:10]: g for g in activity_timeline(acts, CTX)}
    assert {k: g["action"] for k, g in got.items()} == {
        "2026-01-01": "Created the RFI", "2026-01-02": "Added a response",
        "2026-01-03": "Edited a response", "2026-01-04": "Commented",
        "2026-01-05": "Added an attachment", "2026-01-06": "Removed an attachment",
        "2026-01-07": "Deleted a response", "2026-01-08": "Added an official response"}
    assert got["2026-01-02"]["changes"] == [
        {"field": "Attachments", "kind": "text", "from": None,
         "to": "RFI-5369-NYA SSK.pdf, Attachment 2.dwg"}]
    text = str(activity_timeline(acts, CTX))
    assert "5c84c8fa" not in text and "7e00c8fa" not in text and "XYZ" not in text


def test_activity_timeline_infers_response_without_model():
    """Entries stored before `model` was kept: a create carrying response attachments is a
    response, not the RFI."""
    acts = [entry("2026-01-02T00:00:00Z", verb="create", diffs=[
        {"propertyName": "responseAttachments", "oldValue": None, "newValue": [RESPONSE_FILE]}])]
    del acts[0]["model"]
    (got,) = activity_timeline(acts, CTX)
    assert got["action"] == "Added a response"
    assert got["changes"][0]["to"] == "RFI-5369-NYA SSK.pdf"


# ====================================================================== sync crawl

def test_full_sync_stores_entries_and_comments(clock):
    r1 = fx.make_rfi(commentsCount=1)
    r2 = fx.make_rfi(commentsCount=0)
    store, acc = make_env(clock, [r1, r2])
    acts = [entry("2026-02-01T08:00:00Z", actor=("P1", "Pat One"))]
    acc.activities[r1["id"]] = acts
    acc.comments[r1["id"]] = [{"id": "c1", "body": "Hello", "createdBy": "P1",
                               "createdAt": "2026-02-01T09:00:00Z"}]
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] == "ok", res
    assert calls(acc, "rfi_comments") == [r1["id"]]  # commentsCount 0: nothing to read
    assert res["counts"]["comment_rfis"] == 2
    h1, h2 = store.get_rfi_history(PID, r1["id"]), store.get_rfi_history(PID, r2["id"])
    assert h1["activity"] == acts and h1["comments"][0]["body"] == "Hello"
    assert h2 == {"activity": [], "comments": []}
    # unchanged: nothing re-read
    acc.calls.clear()
    assert run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)["status"] == "ok"
    assert calls(acc, "rfi_comments") == [] and calls(acc, "rfi_activities") == []
    # a new comment without an updatedAt change still re-reads the comments only
    acc.edit(r1["id"], bump=False, commentsCount=2)
    acc.comments[r1["id"]].append({"id": "c2", "body": "Again"})
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert calls(acc, "rfi_comments") == [r1["id"]] and calls(acc, "rfi_activities") == []
    assert len(store.get_rfi_history(PID, r1["id"])["comments"]) == 2


def test_backfill_existing_signatures_without_entries(clock, monkeypatch):
    """RFIs read before entries were kept (signature only) are re-read gradually, capped."""
    monkeypatch.setattr(sync, "FULL_ACTIVITY_MAX_RFIS", 2)
    rfis = [fx.make_rfi(commentsCount=1) for _ in range(3)]
    store, acc = make_env(clock, rfis)
    store.set_activity_results(PID, {r["id"]: (r["updatedAt"], None) for r in rfis})
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert len(calls(acc, "rfi_activities")) == 2 and len(calls(acc, "rfi_comments")) == 2
    assert res["counts"]["activities_pending"] == 1
    acc.calls.clear()
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert len(calls(acc, "rfi_activities")) == 1 and len(calls(acc, "rfi_comments")) == 1
    assert all(store.get_rfi_history(PID, r["id"])["comments"] == [] for r in rfis)


def test_comment_failures_warn_never_fail_and_retry(clock):
    r1, r2 = fx.make_rfi(commentsCount=1), fx.make_rfi(commentsCount=1)
    store, acc = make_env(clock, [r1, r2])
    acc.comments[r1["id"]] = AccError(500, "https://developer.api.autodesk.com/secret boom")
    acc.comments[r2["id"]] = AccAuthExpired()
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] == "warning"
    assert res["warnings"] == ["comments: 2 RFI(s) could not be read (retried next run)"]
    assert res["counts"]["comment_failed"] == 2
    # the activity log was still kept; the comments are retried alone next run
    assert store.get_rfi_history(PID, r1["id"])["activity"] == []
    assert store.get_rfi_history(PID, r1["id"])["comments"] is None
    acc.comments[r1["id"]] = [{"id": "c1", "body": "ok"}]
    acc.comments[r2["id"]] = []
    acc.calls.clear()
    assert run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)["status"] == "ok"
    assert sorted(calls(acc, "rfi_comments")) == sorted([r1["id"], r2["id"]])
    assert calls(acc, "rfi_activities") == []
    assert store.get_rfi_history(PID, r1["id"])["comments"] == [{"id": "c1", "body": "ok"}]


def test_comments_404_recorded_empty(clock):
    r1 = fx.make_rfi(commentsCount=3)
    store, acc = make_env(clock, [r1])
    acc.comments[r1["id"]] = AccError(404, "gone")
    assert run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)["status"] == "ok"
    assert store.get_rfi_history(PID, r1["id"])["comments"] == []


def test_incremental_reads_comments_of_changed_rows_only(clock):
    a, b = fx.make_rfi(commentsCount=1), fx.make_rfi(commentsCount=1)
    store, acc = make_env(clock, [a, b])
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    clock.advance(hours=1)
    acc.edit(b["id"], title="changed")
    acc.calls.clear()
    res = run_sync(acc, store, PID, "incremental", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] == "ok", res
    assert calls(acc, "rfi_comments") == [b["id"]]


def test_on_open_refresh_never_reads_comments(clock):
    a = fx.make_rfi(commentsCount=1)
    store, acc = make_env(clock, [a])
    run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    clock.advance(hours=1)
    acc.edit(a["id"], title="changed")
    acc.calls.clear()
    run_sync(acc, store, PID, "incremental", now=clock, expect_platform=NO_PICK_CHECK,
             lookups=False)
    assert calls(acc, "rfi_comments") == []


def test_store_without_history_is_empty():
    store = InMemoryStore()
    assert store.get_rfi_history(PID, "x") == {"activity": None, "comments": None}


def test_comments_breaker_stops_after_consecutive_refusals(clock, monkeypatch):
    monkeypatch.setattr(sync, "CRAWL_CHUNK", 1)  # one RFI at a time: deterministic order
    rfis = [fx.make_rfi(commentsCount=1) for _ in range(12)]
    store, acc = make_env(clock, rfis)
    for i, r in enumerate(rfis):
        acc.comments[r["id"]] = AccAuthExpired() if i % 2 else AccError(403, "forbidden")
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] == "warning"
    assert len(calls(acc, "rfi_comments")) == sync.COMMENTS_BREAKER_STRIKES
    assert len(calls(acc, "rfi_activities")) == 12  # the activity crawl goes on
    assert res["counts"]["activity_rfis"] == 12 and res["counts"]["comment_failed"] == 5
    assert sum("refused" in w for w in res["warnings"]) == 1
    # the next run starts afresh and retries
    for r in rfis:
        acc.comments[r["id"]] = []
    acc.calls.clear()
    assert run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)["status"] == "ok"
    assert len(calls(acc, "rfi_comments")) == 12


def test_comments_breaker_resets_on_success_and_ignores_404_and_5xx(clock, monkeypatch):
    monkeypatch.setattr(sync, "CRAWL_CHUNK", 1)
    rfis = [fx.make_rfi(commentsCount=1) for _ in range(10)]
    store, acc = make_env(clock, rfis)
    order = sorted(rfis, key=lambda r: (r["updatedAt"], r["id"]), reverse=True)  # crawl order
    outcomes = ([AccError(403, "x")] * 4 + [[]] + [AccError(403, "x")] * 2
                + [AccError(404, "g"), AccError(500, "s"), []])
    for r, outcome in zip(order, outcomes):
        acc.comments[r["id"]] = outcome
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert len(calls(acc, "rfi_comments")) == 10
    assert not any("refused" in w for w in res["warnings"])


def test_unsaveable_batch_skips_only_itself(clock, monkeypatch):
    monkeypatch.setattr(sync, "CRAWL_CHUNK", 1)
    a, b = fx.make_rfi(commentsCount=1), fx.make_rfi(commentsCount=1)
    store, acc = make_env(clock, [a, b])
    real = store.set_rfi_comments

    def picky(pid, results):
        if a["id"] in results:
            raise ValueError("jsonb refused")
        return real(pid, results)

    monkeypatch.setattr(store, "set_rfi_comments", picky)
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] == "warning"
    assert "activity/comments: 1 RFI(s) could not be saved (retried next run)" in res["warnings"]
    assert store.get_rfi_history(PID, b["id"])["comments"] == []
    assert store.get_rfi_history(PID, a["id"])["comments"] is None
    assert res["counts"]["history_unsaved"] == 1


def test_lone_surrogate_comment_is_stored_cleaned(clock):
    r = fx.make_rfi(commentsCount=1)
    store, acc = make_env(clock, [r])
    acc.comments[r["id"]] = [{"id": "c1", "body": "bad \ud83d text"}]
    assert run_sync(acc, store, PID, "full", now=clock, expect_platform=NO_PICK_CHECK)["status"] == "ok"
    assert store.get_rfi_history(PID, r["id"])["comments"][0]["body"] == "bad ? text"


def test_timeline_enum_kind_for_priority_and_impacts():
    got = activity_timeline([entry("2026-01-01T00:00:00Z", diffs=[
        {"propertyName": "costImpact", "oldValue": "tbd", "newValue": "yes"},
        {"propertyName": "priority", "oldValue": None, "newValue": "high"}])], CTX)
    assert {c["field"]: c["kind"] for c in got[0]["changes"]} == {"Cost impact": "enum",
                                                                  "Priority": "enum"}


# ACC custom-attribute differences carry option objects ({"name", "id"}) or text objects
# ({"name": text}), never bare ids: the panel shows the catalog label / text, never the dict.
_UUID_RE = __import__("re").compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", __import__("re").I)
OPT_HDR = "8dc0bc2a-1111-4222-8333-444455556666"
OPT_CCD = "bae46532-1111-4222-8333-444455556666"
OPT_NEW = "0c0c0c0c-1111-4222-8333-444455556666"
ATTR_FIRM = "a1a1a1a1-1111-4222-8333-444455556666"
ATTR_CCD = "a2a2a2a2-1111-4222-8333-444455556666"
ATTR_NOTE = "a3a3a3a3-1111-4222-8333-444455556666"
ATTR_DATE = "a4a4a4a4-1111-4222-8333-444455556666"
TYPE_ID = "7e7e7e7e-1111-4222-8333-444455556666"
USER_ID = "5a5a5a5a-1111-4222-8333-444455556666"
LOC_ID = "6b6b6b6b-1111-4222-8333-444455556666"
CTX_REAL = {
    "people": {USER_ID: "Ann Arch"},
    "locations": {LOC_ID: "Level 1"},
    "types": {TYPE_ID: "General RFI"},
    "attr_labels": {ATTR_FIRM: "Design firm", ATTR_CCD: "CCD", ATTR_NOTE: "Note",
                    ATTR_DATE: "Needed by"},
    "option_map": {ATTR_FIRM: {OPT_HDR: "HDR Inc."}},
    "date_keys": {ATTR_DATE},
}


def test_custom_attribute_object_values_read_as_labels_and_text():
    got = activity_timeline([entry("2026-01-02T08:00:00Z", diffs=[
        {"customAttributeId": ATTR_FIRM, "oldValue": [],
         "newValue": [{"id": OPT_HDR, "name": "HDR"}]},
        {"customAttributeId": ATTR_CCD, "oldValue": None,
         "newValue": [{"id": OPT_CCD, "name": "No CCD Required"}]},
        {"customAttributeId": ATTR_NOTE, "oldValue": [{"name": "old text"}],
         "newValue": [{"name": "new text"}]},
        {"customAttributeId": ATTR_DATE, "oldValue": None,
         "newValue": [{"name": 1767225600000}]},
    ])], CTX_REAL)
    changes = {c["field"]: c for c in got[0]["changes"]}
    assert changes["Design firm"]["to"] == "HDR Inc."  # catalog label wins
    assert changes["CCD"]["to"] == "No CCD Required"  # else the option's own name
    assert (changes["Note"]["from"], changes["Note"]["to"]) == ("old text", "new text")
    assert changes["Needed by"]["to"] == "2026-01-01"


def test_custom_attribute_object_without_usable_name_is_neutral():
    got = activity_timeline([entry("2026-01-02T08:00:00Z", diffs=[
        {"customAttributeId": ATTR_CCD, "oldValue": [],
         "newValue": [{"id": OPT_NEW}, {"id": OPT_NEW, "name": OPT_NEW}, {"name": ""}]},
    ])], CTX_REAL)
    assert got[0]["changes"][0]["to"] == "Unnamed option, Unnamed option"
    assert not _UUID_RE.search(str(got))


def test_real_shaped_activity_log_payload_has_no_ids_or_dicts():
    acts = [
        entry("2026-01-01T08:00:00Z", verb="create", actor=(USER_ID, "Ann Arch")),
        entry("2026-01-02T08:00:00Z", actor=(USER_ID, "Ann Arch"), diffs=[
            {"propertyName": "assignedTo", "oldValue": [{"id": USER_ID, "type": "user"}],
             "newValue": [{"id": OPT_NEW, "type": "company", "name": "HDR"},
                          {"id": OPT_NEW, "type": "user"}]},
            {"propertyName": "rfiTypeId", "oldValue": {"id": TYPE_ID, "name": "General"},
             "newValue": {"id": OPT_NEW, "name": "Design"}},
            {"propertyName": "locations", "oldValue": [{"id": LOC_ID}],
             "newValue": [{"id": OPT_NEW, "name": "Roof"}]},
            {"propertyName": "discipline", "oldValue": [],
             "newValue": [{"id": OPT_NEW, "name": "Architectural"}, {"id": OPT_HDR}]},
            {"propertyName": "category", "oldValue": None, "newValue": OPT_CCD},
            {"propertyName": "priority", "oldValue": {"id": OPT_NEW}, "newValue": "high"},
            {"customAttributeId": ATTR_FIRM, "oldValue": [],
             "newValue": [{"id": OPT_HDR, "name": "HDR"}]},
            {"customAttributeId": ATTR_CCD, "oldValue": [{"id": OPT_NEW, "name": "Pending"}],
             "newValue": [{"id": OPT_CCD, "name": "No CCD Required"}]},
            {"customAttributeId": ATTR_NOTE, "oldValue": [], "newValue": [{"name": "see A-101"}]},
        ]),
    ]
    got = activity_timeline(acts, CTX_REAL)
    text = str(got)
    assert not _UUID_RE.search(text), text
    assert "'id'" not in text and "'name'" not in text
    changes = {c["field"]: c for c in got[0]["changes"]}
    assert changes["Assigned to"]["to"] == "HDR, Unknown user"
    assert (changes["Type"]["from"], changes["Type"]["to"]) == ("General RFI", "Design")
    assert (changes["Locations"]["from"], changes["Locations"]["to"]) == ("Level 1", "Roof")
    assert changes["Discipline"]["to"] == "Architectural, Unnamed option"
    assert changes["Category"]["to"] == "Unnamed option"
    assert changes["Priority"]["to"] == "high"
    assert changes["CCD"]["from"] == "Pending"
    assert changes["Note"]["to"] == "see A-101"


def test_status_words_dates_in_objects_and_padded_ids():
    from backend.fields import _option_text
    got = activity_timeline([entry("2026-01-02T08:00:00Z", diffs=[
        {"propertyName": "status", "oldValue": "openRev1", "newValue": {"name": "answered"}},
        {"propertyName": "dueDate", "oldValue": None,
         "newValue": {"name": "2026-02-01T00:00:00.000Z"}},
        {"propertyName": "closedAt", "oldValue": None, "newValue": {"id": OPT_NEW}},
    ]), entry("2026-01-01T08:00:00Z", diffs=[
        {"propertyName": "status", "oldValue": "open", "newValue": "someNewState"}])], CTX_REAL)
    changes = {c["field"]: c for c in got[0]["changes"]}
    assert changes["Status"] == {"field": "Status", "kind": "text", "from": "Open (Rev. 1)",
                                 "to": "Answered"}
    assert changes["Due date"]["to"] == "2026-02-01T00:00:00.000Z"
    assert "Closed" not in changes  # no usable value
    # a status we have no words for: codes kept, the UI words them
    assert got[1]["changes"][0] == {"field": "Status", "kind": "status", "from": "open",
                                    "to": "someNewState"}
    assert _option_text(f"  {OPT_NEW} ", {}) == "Unnamed option"
    assert not _UUID_RE.search(str(got))


# ---------------------------------------------------------------- unparseable activity (C3)

def test_trim_activity_checked_counts_unparseable_and_keeps_good_entries(caplog):
    from backend.acc import stats
    from backend.history import count_unparseable, trim_activity, trim_activity_checked

    good = {"id": "a1", "published": "2026-01-02T03:04:05Z", "verb": "update", "model": "rfi",
            "differences": [{"propertyName": "status", "oldValue": "draft", "newValue": "open"}],
            "rfi": {"status": "open", "question": "long text"}}
    no_time = {"id": "a2", "verb": "update"}
    bad_time = {"id": "a3", "published": "yesterday"}
    bad_diffs = {"id": "a4", "published": "2026-01-02T03:04:05Z", "differences": "x"}
    entries = [good, "junk", None, no_time, bad_time, bad_diffs]
    stats.reset()
    with caplog.at_level("WARNING"):
        kept, bad = trim_activity_checked(entries, where="RFI 00012")
    assert kept == trim_activity(entries)  # stored result unchanged
    assert bad == 5
    assert stats.snapshot()["totals"]["activity_unparseable"] == 5
    assert not caplog.records  # some entries parsed: counted, not a whole-batch warning

    assert trim_activity_checked([good]) == (trim_activity([good]), 0)
    assert count_unparseable(None) == 0 and count_unparseable([]) == 0
    assert count_unparseable({"results": []}) == 1
    stats.reset()


def test_trim_activity_checked_warns_when_nothing_parses(caplog):
    from backend.acc import stats
    from backend.history import trim_activity_checked

    stats.reset()
    with caplog.at_level("WARNING"):
        kept, bad = trim_activity_checked([{"when": "2026-01-01"}, ["x"]], where="RFI 00007")
    assert bad == 2
    assert kept == [{}]
    msgs = [r.getMessage() for r in caplog.records]
    assert any("RFI 00007" in m and "none of 2" in m for m in msgs)
    with caplog.at_level("WARNING"):
        assert trim_activity_checked([]) == ([], 0)
        assert trim_activity_checked(None) == ([], 0)
    assert len(caplog.records) == 1
    stats.reset()


def test_last_open_round_at_latest_reopen_only():
    from datetime import datetime, timezone

    from backend.history import last_open_round_at
    log = [
        {"published": "2026-01-01T00:00:00Z", "differences": [
            {"propertyName": "status", "oldValue": "submitted", "newValue": "openRev1"}]},
        {"published": "2026-01-02T00:00:00Z", "differences": [  # next workflow step
            {"propertyName": "status", "oldValue": "openRev1", "newValue": "openRev2"}]},
        {"published": "2026-01-05T00:00:00Z", "differences": [  # wrapped values
            {"propertyName": "status", "oldValue": {"name": "answeredRev1"},
             "newValue": {"name": "openRev2"}}]},
        {"published": "2026-01-06T00:00:00Z", "differences": [
            {"propertyName": "status", "oldValue": "openRev2", "newValue": "answeredRev1"}]},
        "junk", {"published": "bad", "differences": []},
    ]
    assert last_open_round_at(log) == datetime(2026, 1, 5, tzinfo=timezone.utc)
    assert last_open_round_at(log[1:2]) is None
    assert last_open_round_at(None) is None
