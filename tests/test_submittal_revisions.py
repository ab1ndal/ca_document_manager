"""Pure per-revision rules (`backend.submittal_revisions`), plan 2026-12-06-submittals-per-revision
Task 1."""
from datetime import UTC, datetime

import pytest

from backend import store, submittal_rules as sr
from backend import submittal_revisions as rv
from backend.sync_submittals import NyaContext

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
EARLIER = datetime(2026, 11, 1, tzinfo=UTC)
NYA_CO = ("company", "nya")
NYA = frozenset({NYA_CO})
CTX = NyaContext(NYA, NYA, frozenset(), lambda d: True)


def _p(role, kind="company", id_="nya", revision=None, **kw):
    return {"role": role, "kind": kind, "id": id_, "name": None, "revision": revision,
            "open": True, **kw}


def _rev(n, *, manager=None, tasks=(), received=None):
    steps = []
    for i, (party, started, responded) in enumerate(tasks):
        steps.append({"number": i + 1, "startedAt": started, "completedAt": None,
                      "tasks": [{"party": party, "status": "in_progress",
                                 "respondedAt": responded}]})
    return {"number": n, "receivedFromSubmitter": received, "returnedAt": None,
            "response": None, "manager": manager, "steps": steps}


def _derive(**kw):
    base = dict(state="in_review", item_revision=0, parties=[], revisions_stored=None,
                record_data={}, stored_rows={}, ctx=CTX, inaccessible=False,
                has_detail=False, now=NOW)
    base.update(kw)
    rows, warnings = rv.derive_revisions(**base)
    assert sum(1 for r in rows if r.is_current) == 1  # exactly one current row, every case
    return {r.revision: r for r in rows}, warnings


def test_row_key_round_trip():
    assert rv.row_key("abc", 2) == "abc~2"
    assert rv.parse_row_key(rv.row_key("abc", 3)) == ("abc", 3)
    assert rv.parse_row_key("abc") == ("abc", None)
    assert rv.parse_row_key("abc~0") == ("abc", 0)
    # one key per row: "~02", "~+2", "~ 2" and a non-ASCII digit are never aliases of "~2"
    for bad in ("abc~x", "abc~", "~1", "abc~02", "abc~00", "abc~+2", "abc~ 2", "abc~٢"):
        with pytest.raises(ValueError):
            rv.parse_row_key(bad)


def test_revision_label():
    assert rv.submittal_revision_label("03 30 00-12", 2) == "03 30 00-12 rev 2"
    assert rv.submittal_revision_label(None, 2) == "No number rev 2"


def test_current_revision_from_source_only():
    assert rv.current_revision(1, [_rev(0), _rev(1), _rev(2)]) == (2, ["revision_ahead"])
    assert rv.current_revision(None, None) == (0, ["revision_missing"])
    rows, warnings = _derive(item_revision=2, stored_rows={n: {} for n in (0, 1, 2, 3)})
    assert [r for r in rows if rows[r].is_current] == [2]  # stored rows never count


def test_revision_numbers_union():
    assert rv.revision_numbers(2, [_rev(0), _rev(2)], {1}, has_detail=True) == (
        [0, 1, 2], ["revision_vanished:1"])
    assert rv.revision_numbers(2, [_rev(0), _rev(2)], {3}, has_detail=True) == (
        [0, 2, 3], ["revision_vanished:3"])
    assert rv.revision_numbers(2, [_rev(0), _rev(1), _rev(2)], {3}, has_detail=True) == (
        [0, 1, 2, 3], ["revision_vanished:3"])


def test_unread_detail_bump_no_vanished_warning():
    for revs in ([], None):
        rows, warnings = _derive(item_revision=1, revisions_stored=revs,
                                 stored_rows={0: {"nya_first_seen_at": EARLIER,
                                                  "nya_seen_by": ["account:company:nya"]}})
        assert sorted(rows) == [0, 1] and warnings == []
        assert not rows[0].is_current and rows[0].view_group == sr.GROUP_CLOSED
    rows, warnings = _derive(item_revision=1, stored_rows={2: {}})
    assert warnings == ["revision_vanished:2"]


def test_vanished_row_above_current():
    rows, warnings = _derive(item_revision=2, revisions_stored=[_rev(0), _rev(1), _rev(2)],
                             has_detail=True,
                             stored_rows={3: {"nya_first_seen_at": EARLIER,
                                              "nya_seen_by": ["account:company:nya"]}})
    assert warnings == ["revision_vanished:3"]
    assert rows[3].is_current is False and rows[3].view_group == sr.GROUP_CLOSED
    assert rows[3].nya_first_seen_at == EARLIER
    assert rows[2].is_current is True


def _took(cur, parties, revs=None, record=None):
    nums = sorted({*range(cur + 1), *(r["number"] for r in revs or ())})
    return {r for r in nums if rv.took_part_in(r, cur, parties, revs, record or {}, NYA)}


TOOK_CASES = [
    # (cur, parties, revisions, record, expected)
    (1, [_p("reviewer", revision=0, started=True)], None, None, {0}),
    (1, [_p("ball", revision=1)], None, None, {1}),
    (1, [], [_rev(0), _rev(1, manager={"kind": "company", "id": "nya", "name": None})],
     None, {1}),
    (1, [], [_rev(0), _rev(1)], {"manager": {"kind": "company", "id": "nya"}}, {1}),
    (1, [_p("reviewer", revision=0, started=False, status="not_started")], None, None, set()),
    (1, [_p("watcher", revision=1)], None, None, set()),
    (1, [_p("reviewer", revision=None, started=True)], None, None, {1}),
]


@pytest.mark.parametrize("cur,parties,revs,record,expected", TOOK_CASES)
def test_took_part_per_revision(cur, parties, revs, record, expected):
    assert _took(cur, parties, revs, record) == expected


@pytest.mark.parametrize("cur,parties,revs,record,expected", TOOK_CASES)
def test_took_part_in_is_parties_in(cur, parties, revs, record, expected):
    for r in (0, 1):
        assert rv.took_part_in(r, cur, parties, revs, record or {}, NYA) == bool(
            rv.parties_in(r, cur, parties, revs, record or {}, NYA))


def test_parties_in_per_revision():
    m0 = {"kind": "company", "id": "nya", "name": "NYA"}
    revs = [_rev(0, manager=m0), _rev(1)]
    parties = [_p("ball", revision=1), _p("reviewer", revision=None, started=True),
               _p("reviewer", revision=1, started=True, step=2),
               _p("manager", kind="company", id_="other", revision=1)]
    p0 = rv.parties_in(0, 1, parties, revs, {"manager": {"kind": "company", "id": "other"}},
                       NYA)
    assert p0 == [{"role": "manager", "kind": "company", "id": "nya", "name": "NYA",
                   "revision": 0, "open": False}]
    p1 = rv.parties_in(1, 1, parties, revs, {}, NYA)
    assert [p["role"] for p in p1] == ["ball", "reviewer", "reviewer"]
    assert all(p["role"] != "manager" for p in p1)


def test_seen_by_keys_per_revision():
    s1, s2 = ("user", "S1"), ("user", "S2")
    nya = frozenset({s1, s2, NYA_CO})
    revs = [_rev(0, manager={"kind": "user", "id": "S1", "name": None}), _rev(1)]
    parties = [_p("reviewer", kind="user", id_="S2", revision=1, started=True)]
    k0 = rv.revision_seen_by(rv.parties_in(0, 1, parties, revs, {}, nya), NYA,
                             frozenset({s1, s2}))
    k1 = rv.revision_seen_by(rv.parties_in(1, 1, parties, revs, {}, nya), NYA,
                             frozenset({s1, s2}))
    assert k0 == ["setup:user:S1"] and k1 == ["setup:user:S2"]
    both = rv.revision_seen_by([_p("ball")], NYA, NYA)
    assert both == ["account:company:nya", "setup:company:nya"]


def test_group_per_revision():
    ball = [_p("ball", revision=2)]
    stored = {0: {}, 1: {}}

    def groups(state, cur=2, inaccessible=False, parties=ball):
        rows, _ = _derive(state=state, item_revision=cur, parties=parties,
                          stored_rows={n: {} for n in range(cur)} if cur else stored,
                          inaccessible=inaccessible)
        return {r: rows[r].view_group for r in rows}

    assert groups("in_review") == {0: 3, 1: 3, 2: 1}
    assert groups("void") == {0: None, 1: None, 2: None}
    assert groups("in_review", inaccessible=True) == {0: None, 1: None, 2: None}
    assert groups("closed") == {0: 3, 1: 3, 2: 3}
    assert groups("draft", cur=1, parties=[]) == {0: 3, 1: None}
    aw = groups("awaiting_submission", cur=1, parties=[])
    assert aw[0] == 3 and aw[1] == sr.view_group("awaiting_submission", False,
                                                 inaccessible=False)
    assert rv.row_ignored("void", False, False) and rv.row_ignored("void", False, True)
    assert rv.row_ignored("in_review", True, False) and rv.row_ignored("in_review", True, True)
    assert rv.row_ignored("draft", False, True) is True
    assert rv.row_ignored("draft", False, False) is False


def test_dates_per_revision():
    t = lambda d: datetime(2026, 11, d, tzinfo=UTC).isoformat()  # noqa: E731
    nya = {"kind": "company", "id": "nya", "name": None}
    revs = [_rev(0, tasks=[(nya, t(1), t(3))]), _rev(1, tasks=[(nya, t(10), t(12))])]
    assert rv.revision_dates(0, revs, {}, 1, NYA) == (
        datetime(2026, 11, 1, tzinfo=UTC), datetime(2026, 11, 3, tzinfo=UTC))
    assert rv.revision_dates(1, revs, {}, 1, NYA) == (
        datetime(2026, 11, 10, tzinfo=UTC), datetime(2026, 11, 12, tzinfo=UTC))
    revs = [_rev(0, manager=nya, received=t(5)), _rev(1)]
    assert rv.revision_dates(0, revs, {}, 1, NYA) == (datetime(2026, 11, 5, tzinfo=UTC), None)


def test_mark_bookkeeping_per_revision():
    setup = frozenset({("user", "S1")})
    ctx = NyaContext(NYA | setup, NYA, setup, lambda d: True)
    reviewer = [_p("reviewer", revision=0, started=True)]
    rows, _ = _derive(parties=reviewer, ctx=ctx,
                      stored_rows={0: {"nya_first_seen_at": EARLIER,
                                       "nya_seen_by": ["setup:user:S1"]}})
    assert rows[0].nya_first_seen_at == EARLIER
    assert rows[0].seen_by == ["account:company:nya", "setup:user:S1"]  # union
    assert rows[0].unmark is False
    rows, _ = _derive(parties=[], ctx=ctx, removed_setup_keys={"setup:user:S1"},
                      stored_rows={0: {"nya_first_seen_at": EARLIER,
                                       "nya_seen_by": ["setup:user:S1"]}})
    assert rows[0].unmark is True and rows[0].nya_first_seen_at is None
    assert rows[0].seen_by == [] and rows[0].expected_seen_by == ["setup:user:S1"]
    rows, _ = _derive(parties=[], ctx=ctx,
                      stored_rows={0: {"nya_first_seen_at": EARLIER,
                                       "nya_seen_by": ["setup:user:S1"]}})
    assert rows[0].nya_first_seen_at == EARLIER and rows[0].seen_by == ["setup:user:S1"]
    assert rows[0].unmark is False and rows[0].expected_seen_by is None
    # the same answer as the item-level helper
    plan = store.SubmittalDerivation(id="x", took_part=True, seen_by=["account:company:nya"],
                                     view_group=1, in_scope=True, received_at=None,
                                     responded_at=None)
    assert store.plan_submittal_derivation(plan, NOW, None, None, None, None, None, None)[0] \
        == NOW
    rows, _ = _derive(parties=reviewer)
    assert rows[0].nya_first_seen_at == NOW


def test_superseded_state_word():
    assert sr.STATE_WORDS["superseded"] == "Superseded"
    assert dict(sr.STATE_GROUPS)["Closed"] == ("closed", "superseded")
    assert "superseded" in sr.TERMINAL_STATES
    assert "superseded" not in sr.OPEN_STATES
    assert not sr.is_ignored("superseded", False)


def test_derive_revisions_marked_rows_keep_dates():
    nya = {"kind": "company", "id": "nya", "name": None}
    start = datetime(2026, 11, 2, tzinfo=UTC)
    revs = [_rev(0, tasks=[(nya, start.isoformat(), None)])]
    # no current party (task not in the parties list), but the row is already marked
    rows, _ = _derive(revisions_stored=revs, has_detail=True,
                      stored_rows={0: {"nya_first_seen_at": EARLIER, "nya_seen_by": []}})
    assert rows[0].took_part is False and rows[0].received_at == start
    rows, _ = _derive(revisions_stored=revs, has_detail=True)
    assert rows[0].received_at is None  # unmarked and no part: never stored


def test_review_days_value():
    assert rv.review_days(None) == 21
    assert rv.review_days(15) == 15
    for bad in (0, 91, "x", True, 2.5):
        assert rv.review_days(bad) == 21


def test_item_hidden():
    assert rv.item_hidden("void", False, True) and rv.item_hidden("in_review", True, True)
    assert rv.item_hidden("draft", False, False)
    assert not rv.item_hidden("draft", False, True)  # a marked earlier row stays listed
    assert not rv.item_hidden("in_review", False, False)


def test_mark_changes():
    before = {("a", 0): True, ("a", 1): False, ("b", 0): True}
    after = {("a", 0): True, ("a", 1): True, ("b", 0): False, ("c", 0): True}
    assert rv.mark_changes(before, after) == (2, 1)
