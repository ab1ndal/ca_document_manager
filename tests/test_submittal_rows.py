"""Submittal table rows (`backend.submittal_rows.build_row` / `detail`, submittals plan Task 9):
names, never ids; unnamed parties numbered stably; Days held; NYA due date. Pure."""
from __future__ import annotations

import json
from datetime import date, datetime, timezone

from backend import attachments
from backend.store import StoredSubmittal, SubmittalRow
from backend.submittal_rows import (SubmittalNames, build_row, days_held, detail, names_key,
                                    nya_due_date)

UTC = timezone.utc
T0 = datetime(2026, 3, 1, 17, 0, tzinfo=UTC)
NYA = frozenset({("user", "U-NYA"), ("company", "C-NYA")})
LOOKUPS = {"types": {"ty1": "Shop drawings"},
           "responses": {"r1": {"label": "Approved", "category": "approved", "active": True}},
           "company_names": {"C-NAMED": {"name": "HBW", "source": "admin"}}}


def party(role, kind, pid, *, revision=1, name=None, **more) -> dict:
    return {"role": role, "kind": kind, "id": pid, "name": name, "revision": revision,
            "open": True, **more}


def task(kind, pid, *, status="in_progress", due=None, response=None, responded=None):
    return {"id": f"t-{pid}", "party": {"kind": kind, "id": pid, "name": None},
            "status": status, "required": True, "response": response,
            "responseComment": None, "startedAt": "2026-03-01T17:00:00+00:00",
            "respondedAt": responded, "completedAt": None, "dueDate": due}


def rev(n, tasks):
    return {"number": n, "receivedFromSubmitter": None, "returnedAt": None, "response": None,
            "manager": None, "steps": [{"id": f"st-{n}", "number": 1, "status": "in_progress",
                                        "startedAt": "2026-03-01T17:00:00+00:00",
                                        "completedAt": None, "dueDate": None,
                                        "tasks": list(tasks)}]}


def srow(*, ball=(), parties=(), revisions=None, revision=1, data=None, files=0,
         received=None, responded=None) -> SubmittalRow:
    rec = {"id": "S1", "number": "05 12 00-1", "title": "Steel shop drawings",
           "description": "Beams", "state": "in_review", "revision": revision,
           "specSection": "05 12 00", "specTitle": "Structural Steel", "package": "Steel",
           "type": "ty1", "response": "r1",
           "ballInCourt": [{"kind": k, "id": i, "name": None} for k, i in ball],
           "manager": {"kind": "user", "id": "U-MGR", "name": None},
           "subcontractor": {"kind": "company", "id": "C-SUB", "name": None},
           "watchers": [{"kind": "user", "id": "U-W", "name": None}],
           "source": {"name": "fake"}, **(data or {})}
    item = StoredSubmittal(id="S1", data=rec, number=rec["number"], title=rec["title"],
                           state="in_review", revision=revision, first_seen_at=T0,
                           source_updated_at=T0, deleted_at=None, has_detail=True,
                           in_scope=True, view_group=1, nya_first_seen_at=T0,
                           inaccessible_at=None)
    return SubmittalRow.item_level(item, list(parties), revisions, received, responded, files, ())


def ctx_for(row, *, people=None, nya=NYA, lookups=LOOKUPS):
    from backend.submittal_rows import row_parties
    names = SubmittalNames.build(people=people or {}, lookups=lookups,
                                 parties=row_parties([row]), nya=nya,
                                 today=date(2026, 3, 10))
    return {"names": names, "lookups": lookups}


def _walk(value):
    if isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from _walk(v)
    elif isinstance(value, list):
        for v in value:
            yield from _walk(v)
    else:
        yield value


def test_build_row_no_ids():
    row = srow(ball=[("user", "U-NYA"), ("company", "C-X"), ("role", "R-1")],
               parties=[party("reviewer", "company", "C-NYA", started=True,
                              status="in_progress"),
                        party("reviewer", "user", "U-REV", started=True, status="completed")],
               revisions=[rev(1, [task("company", "C-NYA", due="2026-03-12"),
                                  task("user", "U-REV", status="completed",
                                       response="r1")])])
    out = build_row(row, ctx_for(row, people={"U-NYA": "Nia Young"}), "*")
    ids = {"U-NYA", "C-X", "R-1", "C-NYA", "U-REV", "U-MGR", "C-SUB", "U-W", "ty1", "r1",
           "t-C-NYA", "t-U-REV", "st-1"}
    leaked = [v for v in _walk(out) if isinstance(v, str) and v in ids]
    assert leaked == []
    assert out["ballInCourt"] == [{"name": "Nia Young", "isNya": True},
                                  {"name": "Unnamed company 3", "isNya": False},
                                  {"name": "Unnamed role 1", "isNya": False}]
    assert out["reviewers"] == [
        {"name": "Unnamed company 1", "isNya": True, "response": None, "open": True},
        {"name": "Unnamed person 2", "isNya": False, "response": "Approved", "open": False}]
    assert out["type"] == "Shop drawings" and out["response"] == "Approved"
    assert out["state"] == "In review" and out["number"] == "05 12 00-1"
    assert out["nyaDueDate"] == "2026-03-12"
    assert "source" not in out
    json.dumps(out)  # plain JSON


def test_unnamed_party_words():
    a = srow(ball=[("company", "C-B"), ("company", "C-A")])
    b = srow(ball=[("company", "C-A"), ("company", "C-B")])
    for row in (a, b):
        out = build_row(row, ctx_for(row, nya=frozenset()), "*")
        names = {p["name"] for p in out["ballInCourt"]}
        assert names == {"Unnamed company 1", "Unnamed company 2"}
    ra = build_row(a, ctx_for(a, nya=frozenset()), "*")["ballInCourt"]
    rb = build_row(b, ctx_for(b, nya=frozenset()), "*")["ballInCourt"]
    # the same id keeps its number whatever the order (numbered by sorted id)
    assert ra[1] == rb[0] and ra[0] == rb[1]
    assert ra[1]["name"] == "Unnamed company 1"
    # a named company (lookup) is named; an unknown type / response is a word, never its key
    row = srow(ball=[("company", "C-NAMED")], data={"type": "ty-x", "response": "r-x"})
    out = build_row(row, ctx_for(row), "*")
    assert out["ballInCourt"] == [{"name": "HBW", "isNya": False}]
    assert out["type"] == "Unnamed type" and out["response"] == "Unnamed response"


def test_days_held():
    received = datetime(2026, 3, 1, 18, 0, tzinfo=UTC)
    assert days_held(received, datetime(2026, 3, 5, 18, 0, tzinfo=UTC), None) == 4
    assert days_held(received, None, date(2026, 3, 10)) == 9
    assert days_held(None, None, date(2026, 3, 10)) is None
    row = srow(received=received)
    assert build_row(row, ctx_for(row), "*")["daysHeld"] == 9


def test_nya_due_date():
    revs = [rev(1, [task("user", "U-NYA", due="2026-03-01")]),
            rev(2, [task("user", "U-NYA", due="2026-03-10"),
                    task("company", "C-NYA", due="2026-03-08"),
                    task("user", "U-OTHER", due="2026-03-02")])]
    assert nya_due_date(revs, 2, NYA) == "2026-03-08"
    done = [rev(2, [task("user", "U-NYA", status="completed", due="2026-03-04")])]
    assert nya_due_date(done, 2, NYA) is None
    assert nya_due_date([rev(1, [task("user", "U-NYA", due="2026-03-01")])], 2, NYA) is None
    row = srow(revision=2, revisions=revs)
    assert build_row(row, ctx_for(row), "*")["nyaDueDate"] == "2026-03-08"


def test_pick_fields_keeps_meta():
    row = srow(ball=[("user", "U-NYA")])
    out = build_row(row, ctx_for(row), ["specSection"])
    assert set(out) == {"specSection", "id", "number", "title", "state", "matchedBy", "reason",
                        "signature", "decision", "decisionVersion", "decisionStale",
                        "newState", "flags", "revision", "submittalId", "revisionLabel",
                        "isCurrentRevision", "currentRevision"}
    default = build_row(row, ctx_for(row), None)
    assert "ballInCourt" in default and "daysHeld" in default and "watchers" not in default


def test_detail_has_rounds_and_files_without_ids():
    row = srow(revisions=[rev(1, [task("company", "C-NYA", status="completed",
                                       response="r1")]),
                          rev(2, [task("user", "U-NYA")])], revision=2)
    files = [{"ref": "urn:file-1", "name": "Shop.pdf", "category": "for_review",
              "revision": 2}]
    got = detail(row, ctx_for(row), files)
    assert [r["number"] for r in got["revisions"]] == [1, 2]
    t = got["revisions"][0]["steps"][0]["tasks"][0]
    assert t["name"] == "Unnamed company 1" and t["isNya"] and t["response"] == "Approved"
    # the ref is opaque (by name, never the source's file id; Task 10, harden-3 #8)
    [ref] = attachments.file_refs(["Shop.pdf"])
    assert got["files"] == [{"ref": ref, "name": "Shop.pdf", "category": "For review",
                             "revision": 2, "uploaded": True, "thisRevision": True}]
    assert (got["focusRevision"], got["currentRevision"]) == (2, 2)
    # a file listed but not uploaded yet says so (the zip leaves it out)
    pending = detail(row, ctx_for(row), [{**files[0], "uploaded": False}])["files"]
    assert pending[0]["uploaded"] is False
    assert "urn:file-1" not in json.dumps(got, default=str)
    assert detail(row, ctx_for(row), None)["files"] is None
    unread = srow()
    assert detail(unread, ctx_for(unread), [])["revisions"] is None
    ids = {"C-NYA", "U-NYA", "r1", "t-C-NYA", "st-1"}
    assert not [v for v in _walk(got) if isinstance(v, str) and v in ids]


def test_names_key_moves_with_names_only():
    row = srow(ball=[("user", "U-NYA")])
    a = names_key(ctx_for(row)["names"])
    assert a == names_key(ctx_for(row)["names"])
    assert a != names_key(ctx_for(row, people={"U-NYA": "Nia"})["names"])
    assert a != names_key(ctx_for(row, nya=frozenset())["names"])


# ---------------------------------------------------------------- one row per revision (Task 4)

from backend.submittal_revisions import row_key  # noqa: E402
from backend.submittal_rows import (SUPERSEDED_BLANK_KEYS, SUPERSEDED_BLANK_REASON,  # noqa: E402
                                    engine_data, nya_review_due)


def rev_row(base: SubmittalRow, revision: int, *, current: bool, received=None,
            responded=None) -> SubmittalRow:
    """`base` (item-level) as the table row of `revision`."""
    import dataclasses

    return dataclasses.replace(
        base, received_at=received, responded_at=responded,
        row_key=row_key(base.item.id, revision), revision_no=revision, is_current=current,
        rev_nya_first_seen_at=T0, rev_view_group=1 if current else 3, rev_first_seen_at=T0)


def _two_rev_item():
    revs = [{**rev(0, [task("company", "C-NYA", status="completed", response="r0")]),
             "response": "r0", "receivedFromSubmitter": "2026-02-01T17:00:00+00:00",
             "returnedAt": "2026-02-10T17:00:00+00:00"},
            rev(2, [task("user", "U-NYA")])]
    record = {"statusLabel": "In review", "respondedAt": "2026-03-05T17:00:00+00:00",
              "dueDate": "2026-03-20", "managerDueDate": "2026-03-18",
              "submitterDueDate": "2026-03-01", "responseComment": "see markups",
              "sentToReviewAt": "2026-03-02T17:00:00+00:00",
              "requiredOnSiteDate": "2026-05-01", "requiredApprovalDate": "2026-04-01",
              "leadTimeDays": 30}
    base = srow(revision=2, revisions=revs, data=record,
                parties=[party("reviewer", "company", "C-NYA", revision=0, started=True),
                         party("reviewer", "user", "U-NYA", revision=2, started=True)],
                ball=[("user", "U-NYA")])
    return base


def test_engine_data_overlays_revision():
    from backend.conditions import engine, model

    base = _two_rev_item()
    past = rev_row(base, 0, current=False)
    cur = rev_row(base, 2, current=True)
    names = ctx_for(base)["names"]
    d = engine_data(past, names)
    assert d["state"] == "superseded" and d["revision"] == 0
    assert d["ballInCourt"] == []
    assert d["response"] == "r0"
    assert d["receivedFromSubmitter"] == "2026-02-01T17:00:00+00:00"
    for key in ("responseComment", "sentToReviewAt", "statusLabel", "respondedAt", "dueDate",
                "managerDueDate", "submitterDueDate"):
        assert d[key] is None, key
    assert d["reviewers"] == ["Unnamed company 1"]
    assert d["title"] == "Steel shop drawings"
    assert (d["requiredOnSiteDate"], d["requiredApprovalDate"], d["leadTimeDays"]) == (
        "2026-05-01", "2026-04-01", 30)
    assert d["id"] == "S1"
    c = engine_data(cur, names)
    assert c["state"] == "in_review" and c["statusLabel"] == "In review"
    assert c["respondedAt"] == "2026-03-05T17:00:00+00:00"
    # filters on round fields match the current row only
    from tests.test_conditions_kinds import scond, sctx

    ctx = sctx()
    status = engine.compile(scond({"field": "statusLabel", "op": "contains",
                                   "values": ["In review"]}), ctx)
    responded = engine.compile(scond({"field": "respondedAt", "op": "after",
                                      "value": "2026-01-01"}), ctx)
    for f in (status, responded):
        assert not isinstance(f, model.CompileError), f
        assert f.matches(c) and not f.matches(d)


def test_engine_data_current_row_unchanged():
    base = _two_rev_item()
    names = ctx_for(base)["names"]
    today = engine_data(base, names)
    cur = engine_data(rev_row(base, 2, current=True), names)
    assert cur == today


def test_nya_review_due_business_days():
    received = datetime(2026, 12, 1, 17, 0, tzinfo=UTC)  # PT 12-01
    assert nya_review_due(received, 21) == "2026-12-30"
    assert nya_review_due(received, 5) == "2026-12-08"
    assert nya_review_due(None, 21) is None
    base = srow(received=received)
    row = rev_row(base, 1, current=True, received=received)
    ctx = ctx_for(base)
    import dataclasses
    ctx["names"] = dataclasses.replace(ctx["names"], review_days=5)
    assert engine_data(row, ctx["names"])["nyaReviewDue"] == "2026-12-08"
    assert names_key(ctx["names"]) != names_key(ctx_for(base)["names"])


def test_days_held_superseded_none():
    received = datetime(2026, 3, 1, 18, 0, tzinfo=UTC)
    assert days_held(received, None, date(2026, 3, 10), superseded=True) is None
    assert days_held(received, None, date(2026, 3, 10)) == 9
    base = _two_rev_item()
    names = ctx_for(base)["names"]
    assert engine_data(rev_row(base, 0, current=False, received=received), names)[
        "daysHeld"] is None
    assert engine_data(rev_row(base, 2, current=True, received=received), names)[
        "daysHeld"] == 9


def test_build_row_superseded():
    base = _two_rev_item()
    past = rev_row(base, 0, current=False)
    ctx = ctx_for(base)
    for fields in ("*", None, ["title"]):
        row = build_row(past, ctx, fields)
        assert row["id"] == row_key("S1", 0) and row["submittalId"] == "S1"
        assert row["revision"] == 0 and row["revisionLabel"] == "05 12 00-1 rev 0"
        assert row["state"] == "Superseded"
        assert row["isCurrentRevision"] is False and row["currentRevision"] == 2
        blank = row["_blank"]
        assert set(blank) == {k for k in SUPERSEDED_BLANK_KEYS
                              if k not in ("response", "receivedFromSubmitter", "returnedAt")}
        assert set(blank.values()) == {SUPERSEDED_BLANK_REASON}
    row = build_row(past, ctx, "*")
    assert row["response"] == "Unnamed response"  # r0 has no stored word: a word, never a key
    assert row["ballInCourt"] == [] and row["statusLabel"] is None
    assert row["respondedAt"] is None
    cur = build_row(rev_row(base, 2, current=True), ctx, "*")
    assert "_blank" not in cur and cur["isCurrentRevision"] is True
    assert cur["id"] == row_key("S1", 2) and cur["state"] == "In review"
    uuidish = [v for v in _walk(row) if isinstance(v, str) and v.startswith(("U-", "C-"))]
    assert uuidish == []


def test_package_shown_by_name_never_key():
    """ACC package titles repeat (Task 0 C2): the record stores the package key; the row shows
    the stored lookup's distinct name, else the payload's title, never the key."""
    from backend.catalog import _distinct_labels
    from backend.submittal_rows import UNNAMED_PACKAGE, _package_word

    raw = {"source": {"raw": {"packageId": "pk-9", "packageTitle": "Door Hardware"}}}
    lookups = {"packages": {"pk-9": "Door Hardware (12)"}}
    assert _package_word({"package": "pk-9", **raw}, lookups) == "Door Hardware (12)"
    assert _package_word({"package": "pk-9", **raw}, {}) == "Door Hardware"
    bare = {"package": "pk-9", "source": {"raw": {"packageId": "pk-9"}}}
    assert _package_word(bare, {}) == UNNAMED_PACKAGE
    assert _package_word({"package": "Steel"}, {}) == "Steel"  # a source keyed by name
    assert _package_word({"package": None}, lookups) is None
    assert _distinct_labels([("b", "Doors"), ("a", "doors"), ("c", "")]) == [
        ("a", "doors"), ("b", "Doors (2)"), ("c", "")]
