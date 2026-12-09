"""Two due dates (2026-12-09): "NYA due (calculated)" (Received by NYA + the project's review
time, `nyaReviewDue`) beside "Due (ACC)" (what the portal says: RFI `dueDate`, submittal
`nyaDueDate`), for both kinds: names, default columns, the `add-due-columns` CLI, the project's
"Overdue by" setting (dashboard facts, the "Engr" tally), and highlight rules on either date."""
from __future__ import annotations

import dataclasses
from datetime import date, datetime, timezone

import pytest

from backend import conditions_cli, nya_ball, review_time, submittal_fields
from backend.acc.fields import BUILTIN_RFI_FIELDS
from backend.conditions import presets
from backend.conditions.model import ConditionContext, validate
from backend.dashboard_metrics import build_fact
from backend.people_tally import Ball, TallyItem, counts
from backend.store import StoredRfi
from backend.views import ViewService
from tests import fixtures as fx
from tests.fixtures import BASE_TIME, NYA_USER_ID
from tests.test_app import ADMIN_AUTH, AUTH, BASE, PM_AUTH, P, make
from tests.test_highlights import ALICE, add_rule, flags_by_id, seed

UTC = timezone.utc
RECEIVED = datetime(2026, 11, 2, 18, 0, tzinfo=UTC)  # Monday Nov 2 (Pacific)


def _names(fields) -> dict:
    return {f["key"]: f["name"] for f in fields}


# ---------------------------------------------------------------- names and default columns

def test_same_names_on_both_kinds():
    rfi = _names(BUILTIN_RFI_FIELDS)
    sub = _names(submittal_fields.BUILTIN_FIELDS)
    assert rfi["nyaReviewDue"] == sub["nyaReviewDue"] == "NYA due (calculated)"
    assert rfi["dueDate"] == sub["nyaDueDate"] == "Due (ACC)"
    # the submittal's own due date keeps a different name (never two "Due (ACC)")
    assert sub["dueDate"] == "Submittal due date"


def test_new_views_list_both_after_received():
    rfi = [c["key"] for c in presets.starter_columns() if c["enabled"]]
    i = rfi.index("receivedByNyaAt")
    assert rfi[i + 1:i + 3] == ["nyaReviewDue", "dueDate"]
    sub = [c["key"] for c in submittal_fields.default_columns() if c["enabled"]]
    i = sub.index("receivedByNyaAt")
    assert sub[i + 1:i + 3] == ["nyaReviewDue", "nyaDueDate"]


# ---------------------------------------------------------------- add-due-columns

def test_with_due_columns_inserts_after_received_and_shows_hidden():
    cols = [{"key": "title", "enabled": True}, {"key": "receivedByNyaAt", "enabled": True},
            {"key": "status", "enabled": True}, {"key": "dueDate", "enabled": False}]
    out, changed = conditions_cli._with_due_columns(cols, "rfi")
    assert [c["key"] for c in out] == ["title", "receivedByNyaAt", "nyaReviewDue", "status",
                                       "dueDate"]
    assert all(c["enabled"] for c in out) and [c["order"] for c in out] == [1, 2, 3, 4, 5]
    assert changed == ["added: NYA due (calculated)", "shown: Due (ACC)"]
    again, none = conditions_cli._with_due_columns(out, "rfi")
    assert none == [] and again == out
    sub, changed = conditions_cli._with_due_columns([{"key": "number"}], "submittal")
    assert [c["key"] for c in sub] == ["number", "nyaReviewDue", "nyaDueDate"]


@pytest.fixture(params=["memory", "pg"])
def cli_store(request):
    """Both stores (`update_views` of every kind in one transaction); pg skips without
    PG_TEST_DB."""
    s = request.getfixturevalue(f"{request.param}_store")
    s.create_project(P, "Project", "acc", "a@nya.com")
    fx.seed_inc_views(s, P, "a@nya.com")
    return s


def test_add_due_columns_dry_run_then_confirm_idempotent(cli_store):
    store = cli_store
    old = [{"key": k, "enabled": True} for k in ("title", "receivedByNyaAt", "status")]
    store.update_views(P, [(v["id"], {"columns": old}, v["version"])
                           for v in store.list_all_views(P, "rfi")], "a@nya.com")
    before = {v["id"]: v for v in store.list_all_views(P, "rfi")}
    code, out = conditions_cli.add_due_columns(store, P)
    assert code == 0 and out["changed"] is False and out["due"] >= 1
    assert {v["id"]: v for v in store.list_all_views(P, "rfi")} == before  # dry run
    code, out = conditions_cli.add_due_columns(store, P, confirm=True, by="op@nyase.com")
    assert code == 0 and out["changed"] is True
    for v in store.list_all_views(P, "rfi"):
        shown = [c["key"] for c in v["columns"] if c["enabled"]]
        assert {"nyaReviewDue", "dueDate"} <= set(shown)
    code, again = conditions_cli.add_due_columns(store, P, confirm=True)
    assert code == 0 and again["changed"] is False and again["due"] == 0
    with pytest.raises(KeyError):
        conditions_cli.add_due_columns(store, "nope")


# ---------------------------------------------------------------- "Overdue by"

def test_overdue_by_default_is_acc_and_invalid_reads_as_acc():
    assert review_time.overdue_by(None) == review_time.ACC
    assert review_time.overdue_by("bogus") == review_time.ACC
    assert review_time.overdue_by("review_time") == review_time.REVIEW


def test_overdue_day_per_setting():
    data = {"dueDate": "2026-11-30"}
    assert nya_ball.overdue_day(data, RECEIVED) == date(2026, 11, 30)  # ACC (default)
    assert nya_ball.overdue_day(data, RECEIVED, "review_time") == date(2026, 11, 9)  # +7 days
    rt = review_time.ReviewTime(5, review_time.BUSINESS, True)
    assert nya_ball.overdue_day(data, RECEIVED, "review_time", rt) == date(2026, 11, 9)
    assert nya_ball.overdue_day(data, None, "review_time") is None


def _item(rid: str, due: str) -> TallyItem:
    data = {"id": rid, "status": "open", "customIdentifier": rid, "dueDate": due}
    rfi = StoredRfi(data=data, first_seen_at=BASE_TIME, became_candidate_at=BASE_TIME,
                    acc_updated_at=None, has_detail=True, deleted_at=None, view_group=1)
    return TallyItem(rfi, RECEIVED)


def test_tally_overdue_follows_the_setting():
    person = "a" * 12
    people = {person: {"label": "Eleanor Siow (ES)", "initials": "ES", "status": "active"}}
    items = [_item("r1", "2026-12-31")]  # ACC: not due yet; ours: Nov 9, overdue on Nov 20
    today = date(2026, 11, 20)
    acc = counts(items, {"r1": [person]}, people, today=today, ball=Ball(NYA_USER_ID))
    ours = counts(items, {"r1": [person]}, people, today=today,
                  ball=Ball(NYA_USER_ID, overdue_by="review_time"))
    assert acc["people"][0]["overdue"] == 0 and ours["people"][0]["overdue"] == 1


def test_dashboard_fact_due_day_follows_the_setting():
    rfi = fx.make_rfi(dueDate="2026-12-31")
    args = {"received_at": RECEIVED, "received_reason": None, "view_group": 1,
            "became_candidate_at": None, "first_seen_at": BASE_TIME, "conditions_since": None,
            "user_id": NYA_USER_ID, "people": {}}
    assert build_fact(rfi, **args).due_day == date(2026, 12, 31)
    assert build_fact(rfi, **args, overdue_by="review_time").due_day == date(2026, 11, 9)


def test_overdue_by_route_and_new_projects(clock):
    env = make(clock)
    r = env.http.get(f"{BASE}/settings/overdue-by", headers=AUTH)
    assert (r.status_code, r.json()) == (200, {"overdueBy": "acc", "saved": False})
    r = env.http.put(f"{BASE}/settings/overdue-by", headers=PM_AUTH, json={"overdueBy": "x"})
    assert (r.status_code, r.json()["error"]) == (422, "bad_overdue_by")
    r = env.http.put(f"{BASE}/settings/overdue-by", headers=AUTH,
                     json={"overdueBy": "review_time"})
    assert r.status_code == 403  # edit_settings only
    r = env.http.put(f"{BASE}/settings/overdue-by", headers=PM_AUTH,
                     json={"overdueBy": "review_time"})
    assert (r.status_code, r.json()) == (200, {"overdueBy": "review_time", "saved": True})
    env.http.put(f"{BASE}/settings/overdue-by", headers=PM_AUTH,
                 json={"overdueBy": "review_time"})  # no change: no second audit
    audits = [a for a in env.store.list_audit(P, limit=100) if a["action"] == "overdue_by_set"]
    assert len(audits) == 1 and audits[0]["detail"] == {"before": "acc",
                                                        "after": "review_time"}


# ---------------------------------------------------------------- conditions and highlights

def _ctx(highlight=False) -> ConditionContext:
    return dataclasses.replace(fx.increment_context(), highlight=highlight)


def _cond(leaf) -> dict:
    return {"v": 1, "kind": "rfi", "root": {"all": [leaf]}}


def test_overdue_on_both_rfi_due_dates_highlights_only_for_ours():
    acc = _cond({"field": "dueDate", "op": "overdue"})
    ours = _cond({"field": "nyaReviewDue", "op": "overdue"})
    assert validate(acc, _ctx(), require_leaf=True) == []
    assert validate(ours, _ctx(), require_leaf=True) == [
        "NYA due (calculated) can't be used in a condition"]  # view rules: no value there
    assert validate(ours, _ctx(highlight=True), require_leaf=True) == []


def test_highlight_rule_reads_nya_due_calculated(memory_store):
    r = fx.make_rfi(title="INC 3 - beam", rfiTypeId=fx.TYPE_INC3, status="open",
                    customAttributes=[fx.increment_attr(3)])
    store = seed(memory_store, [r])
    has = add_rule(store, "Has ours", _cond(
        {"field": "nyaReviewDue", "op": "before", "value": "2100-01-01"}))
    never = add_rule(store, "Never", _cond(
        {"field": "nyaReviewDue", "op": "after", "value": "2100-01-01"}))
    res = ViewService(store, P).get_view("INC 3", ALICE)
    assert {d["key"]: d["active"] for d in res["flagDefs"]} == {has["id"]: True,
                                                               never["id"]: True}
    assert flags_by_id(res)[r["id"]] == [has["id"]]


def test_highlight_schema_offers_ours(clock):
    env = make(clock)
    keys = {f["key"]: f for f in env.http.get(
        f"{BASE}/conditions/schema", headers=AUTH).json()["fields"]}
    assert "nyaReviewDue" not in keys and "overdue" in keys["dueDate"]["operators"]
    keys = {f["key"]: f for f in env.http.get(
        f"{BASE}/conditions/schema?use=highlight", headers=AUTH).json()["fields"]}
    assert keys["nyaReviewDue"]["name"] == "NYA due (calculated)"
    assert "overdue" in keys["nyaReviewDue"]["operators"]


def test_detail_route_carries_both_dates(clock):
    env = make(clock)
    rid = fx.real_rfis()[0]["id"]
    body = env.http.get(f"{BASE}/rfis/{rid}", headers=AUTH).json()
    received = body["receivedByNyaAt"]
    want = (ViewService.review_due_iso(datetime.fromisoformat(received), None)
            if received else None)
    assert body["nyaReviewDue"] == want
    assert "dueDate" in body["rfi"] or body["rfi"].get("dueDate") is None


def test_new_project_counts_overdue_against_ours(clock):
    env = make(clock)
    r = env.http.post("/api/projects", headers=ADMIN_AUTH,
                      json={"id": "new-proj", "name": "New"})
    assert r.status_code == 201, r.text
    assert env.store.get_config("new-proj", review_time.OVERDUE_BY_KEY) == review_time.REVIEW
    # an existing project (no setting) keeps ACC's due date
    assert env.store.get_config(P, review_time.OVERDUE_BY_KEY) is None
