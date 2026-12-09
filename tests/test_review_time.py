"""NYA review time per document kind (`backend/review_time.py`; setup flow plan Task 2).

Defaults keep today's output: RFIs 7 calendar days (the INC 3 log's "Due (+7 days)"),
submittals the old `review_business_days:submittal` value, else 21 business days. A saved value
is business days only (user answer 2026-12-08)."""
from __future__ import annotations

from datetime import date

import pytest

from backend import inc3_log as L
from backend import review_time as rt
from backend import views as views_mod
from backend.rfi_columns import parse_ts
from backend.views import ViewService
from tests import fixtures as fx
from tests.test_inc3_log import NYA, UCSF_FIELDS
from tests.test_views import ALICE, P, seed

# ---------------------------------------------------------------- pure


def test_defaults_keep_todays_values():
    assert rt.review_time("rfi", None) == rt.ReviewTime(7, "calendar", False)
    assert rt.review_time("submittal", None) == rt.ReviewTime(21, "business", False)
    # the old submittal key (business days) is used until the new one is saved
    # a present (valid) old key was saved by someone: saved True
    assert rt.review_time("submittal", None, legacy=15) == rt.ReviewTime(15, "business", True)
    assert rt.review_time("submittal", None, legacy=0) == rt.ReviewTime(21, "business", False)
    # the legacy key is submittal-only
    assert rt.review_time("rfi", None, legacy=15) == rt.ReviewTime(7, "calendar", False)


def test_saved_value_wins():
    saved = {"days": 5, "unit": "business"}
    assert rt.review_time("rfi", saved) == rt.ReviewTime(5, "business", True)
    assert rt.review_time("submittal", saved, legacy=15) == rt.ReviewTime(5, "business", True)


@pytest.mark.parametrize("bad", [5, "5", {"days": 0, "unit": "business"},
                                 {"days": 91, "unit": "business"},
                                 {"days": 5, "unit": "calendar"}, {"days": 5},
                                 {"days": True, "unit": "business"},
                                 {"days": 2.5, "unit": "business"}, [5]])
def test_bad_stored_value_falls_back(bad):
    assert rt.review_time("rfi", bad) == rt.ReviewTime(7, "calendar", False)
    assert rt.review_time("submittal", bad, legacy=12) == rt.ReviewTime(12, "business", True)


def test_parse_body():
    assert rt.parse_body({"days": 10, "unit": "business"}) == 10
    assert rt.parse_body({"days": 10}) == 10  # business is the only unit
    assert rt.parse_body({"reviewBusinessDays": 12}) == 12  # today's frontend
    for bad in (None, [], {}, {"days": 0}, {"days": 91}, {"days": 2.5}, {"days": "5"},
                {"days": True}, {"days": 5, "unit": "calendar"}, {"days": 5, "unit": "x"},
                {"reviewBusinessDays": 0}):
        assert rt.parse_body(bad) is None, bad


def test_due_date_and_words():
    sun = date(2026, 11, 1)  # a Sunday
    assert rt.due_date(sun, rt.ReviewTime(7, "calendar")) == date(2026, 11, 8)
    assert rt.due_date(sun, rt.ReviewTime(5, "business")) == date(2026, 11, 6)
    assert rt.due_date(None, rt.ReviewTime(5, "business")) is None
    assert rt.header_words(rt.ReviewTime(7, "calendar")) == "+7 days"
    assert rt.header_words(rt.ReviewTime(1, "calendar")) == "+1 day"
    assert rt.header_words(rt.ReviewTime(10, "business")) == "+10 business days"
    assert rt.header_words(rt.ReviewTime(1, "business")) == "+1 business day"
    assert rt.due_header(rt.ReviewTime(7, "calendar")) == "Due (+7 days)"
    assert rt.due_header(rt.ReviewTime(5, "business")) == "Due (+5 business days)"


def test_json_shapes():
    assert rt.to_json("rfi", rt.ReviewTime(7, "calendar", False)) == {
        "days": 7, "unit": "calendar", "saved": False}
    # submittals in business days also answer the old field (today's frontend reads it)
    assert rt.to_json("submittal", rt.ReviewTime(21, "business", False)) == {
        "days": 21, "unit": "business", "saved": False, "reviewBusinessDays": 21}
    assert rt.to_meta(rt.ReviewTime(5, "business", True)) == {
        "days": 5, "unit": "business", "saved": True, "header": "Due (+5 business days)"}


def test_keys_are_kind_context_keys():
    from backend.store import VIEW_GENERATION_SKIP_CONFIG, kind_config_key
    assert rt.config_key("rfi") == "review_time:rfi"
    assert rt.config_key("submittal") == "review_time:submittal"
    # each key moves only its own kind's view context
    assert kind_config_key(rt.config_key("rfi")) is None  # RFI context part
    assert kind_config_key(rt.config_key("submittal")) == "submittal"
    assert rt.config_key("rfi") not in VIEW_GENERATION_SKIP_CONFIG


# ---------------------------------------------------------------- INC 3 log

ROW = {"customIdentifier": "00316", "title": "INC 3 - Seq 15 - Beam",
       "dueDate": "2026-03-13T00:00:00.000Z"}


def _log(**kw):
    return L.log_row(ROW, user_id=NYA, received=parse_ts("2026-03-03T05:00:00Z"),
                     attachment_names=[], fields=UCSF_FIELDS, **kw)


def test_inc3_log_default_unchanged():
    out = _log()
    assert out["Due (+7 days)"] == "2026-03-09"
    assert list(out)[:len(L.COLUMNS)] == list(L.COLUMNS)
    assert _log(review_time=rt.ReviewTime(7, "calendar", False)) == out


def test_inc3_log_due_from_review_time():
    # received Mon 2026-03-02 PT; 5 business days -> Mon 03-09; 10 -> Mon 03-16
    assert _log(review_time=rt.ReviewTime(10, "business", True))["Due (+7 days)"] == "2026-03-16"
    assert _log(review_time=rt.ReviewTime(3, "business", True))["Due (+7 days)"] == "2026-03-05"


# ---------------------------------------------------------------- RFI views

def _rfi_store(memory_store):
    r = fx.make_rfi(customIdentifier="00316", title="INC 3 - Seq 15 - Beam",
                    rfiTypeId=fx.TYPE_INC3)
    store = seed(memory_store, [r])
    # received Sun 2026-11-01 05:00 PT
    store.set_activity_results(P, {r["id"]: (r["updatedAt"], fx.BASE_TIME)})
    return store


def test_rfi_nya_review_due_only_when_asked(memory_store):
    store = _rfi_store(memory_store)
    svc = ViewService(store, P)
    (row,) = svc.get_view("INC 3", ALICE, fields=["nyaReviewDue"])["items"]
    assert row["nyaReviewDue"] == "2026-11-08"  # the default: 7 calendar days
    (row,) = svc.get_view("INC 3", ALICE, fields="*")["items"]
    assert "nyaReviewDue" not in row
    (row,) = svc.get_view("INC 3", ALICE, fields=["title"])["items"]
    assert "nyaReviewDue" not in row


def test_rfi_review_time_changes_due_and_log(memory_store):
    store = _rfi_store(memory_store)
    svc = ViewService(store, P)
    res = svc.get_view("INC 3", ALICE, fields=["inc3Log", "nyaReviewDue"])
    assert res["meta"] == {"reviewTime": {"days": 7, "unit": "calendar", "saved": False,
                                          "header": "Due (+7 days)"}}
    assert res["items"][0]["inc3Log"]["Due (+7 days)"] == "2026-11-08"
    store.set_config(P, rt.config_key("rfi"), {"days": 5, "unit": "business"})
    views_mod.GENERATIONS.clear()
    res = svc.get_view("INC 3", ALICE, fields=["inc3Log", "nyaReviewDue"])
    (row,) = res["items"]
    assert row["nyaReviewDue"] == "2026-11-06"
    assert row["inc3Log"]["Due (+7 days)"] == "2026-11-06"
    assert res["meta"]["reviewTime"]["header"] == "Due (+5 business days)"
    # not asked for the review-time columns: no meta (RFI answers unchanged)
    assert "meta" not in svc.get_view("INC 3", ALICE, fields=["title"])


def test_rfi_review_time_moves_rfi_context_only(memory_store):
    store = _rfi_store(memory_store)
    store.set_item_kinds(P, ["rfi", "submittal"], "test@nya.com")
    rfi_gen = store.view_generation(P)
    sub_gen = store.view_generation(P, "submittal")
    store.set_config(P, rt.config_key("rfi"), {"days": 5, "unit": "business"})
    assert store.view_generation(P) != rfi_gen
    assert store.view_generation(P, "submittal") == sub_gen
    rfi_gen = store.view_generation(P)
    store.set_config(P, rt.config_key("submittal"), {"days": 10, "unit": "business"})
    assert store.view_generation(P) == rfi_gen
    assert store.view_generation(P, "submittal") != sub_gen
