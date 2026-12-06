"""backend.highlights: per-project highlight rules compiled through piece 3's condition engine,
the legacy (`flags.json`) source and its shadow comparison, wired into ViewService."""
from __future__ import annotations

import logging
import re

import pytest

from backend import highlights
from backend import views as views_mod
from backend.auth import User
from backend.conditions import project as cproject
from backend.views import ViewService
from tests import fixtures as fx
from tests.fakes import force_conditions_mode

P = fx.PROJECT_ID
BY = "test@nya.com"
ALICE = User(oid="oid-alice", upn="alice@nya.com", name="Alice", is_admin=False)
ADMIN = User(oid="oid-admin", upn="admin@nya.com", name="Admin", is_admin=True)
FLAG_WARNING = "Orange flags need option labels — import an ACC RFI export"

IMPACT = "743dfa2d-01d5-405c-ac06-56636ca2ec4f"
REBAR, DECK, BLANK = "opt-rebar", "opt-deck", "opt-blank"


def cond(*leaves) -> dict:
    return {"v": 1, "kind": "rfi", "root": {"all": list(leaves)}}


def impact_in(*option_ids) -> dict:
    return {"field": IMPACT, "op": "in", "values": list(option_ids)}


def status_in(*codes) -> dict:
    return {"field": "status", "op": "in", "values": list(codes)}


def impact_rfi(*values, title="INC 3 - beam", status="open", **kw):
    return fx.make_rfi(title=title, rfiTypeId=fx.TYPE_INC3, status=status,
                       customAttributes=[fx.increment_attr(3),
                                         {"id": IMPACT, "values": list(values)}], **kw)


def seed(store, rfis, *, source="rules", labels=True):
    store.create_project(P, "Proj", "acc", BY)
    force_conditions_mode(store, P, "legacy")  # INC views by name: legacy path until Phase C
    if source != "rules":
        store.set_highlight_source(P, source, by=BY)
    store.replace_connection(P, "at", "rt", 3600, fx.NYA_USER_ID, "NYA")
    store.set_config(P, "rfi_types", fx.RFI_TYPES)
    store.upsert_detail_rows(P, rfis)
    if labels:
        store.merge_attribute_labels(P, {IMPACT: "14 - Impact To Ongoing Work"},
                                     {IMPACT: {REBAR: "Rebar", DECK: "Metal Deck"}})
    return store


def add_rule(store, name, condition, *, color="red", enabled=True, rule_id=None):
    return store.create_highlight_rule(P, "rfi", name=name, color=color, condition=condition,
                                       enabled=enabled, by=BY, rule_id=rule_id)


def all_rows(res):
    return [r for b in ("items", "review", "rejected") for r in res[b]]


def flags_by_id(res):
    return {r["id"]: r["flags"] for r in all_rows(res)}


@pytest.fixture(autouse=True)
def _fresh_shadow():
    highlights.SHADOW.clear()
    yield
    highlights.SHADOW.clear()


# ====================================================================== rules source

def test_rules_priority_order_in_row_flags(memory_store):
    r = impact_rfi(REBAR)
    store = seed(memory_store, [r])
    low = add_rule(store, "Any open", cond(status_in("open")), color="blue")
    high = add_rule(store, "Rebar", cond(impact_in(REBAR)))
    store.reorder_highlight_rules(P, "rfi", [high["id"], low["id"]], by=BY)
    res = ViewService(store, P).get_view("INC 3", ALICE)
    assert res["flagDefs"] == [
        {"key": high["id"], "label": "Rebar", "color": "red", "active": True},
        {"key": low["id"], "label": "Any open", "color": "blue", "active": True}]
    assert flags_by_id(res)[r["id"]] == [high["id"], low["id"]]
    store.reorder_highlight_rules(P, "rfi", [low["id"], high["id"]], by=BY)
    res = ViewService(store, P).get_view("INC 3", ALICE)
    assert flags_by_id(res)[r["id"]] == [low["id"], high["id"]]
    assert [d["key"] for d in res["flagDefs"]] == [low["id"], high["id"]]


def test_disabled_rule_skipped_not_in_defs(memory_store):
    r = impact_rfi(REBAR)
    store = seed(memory_store, [r])
    on = add_rule(store, "Rebar", cond(impact_in(REBAR)))
    add_rule(store, "Open", cond(status_in("open")), enabled=False)
    res = ViewService(store, P).get_view("INC 3", ALICE)
    assert [d["key"] for d in res["flagDefs"]] == [on["id"]]
    assert flags_by_id(res)[r["id"]] == [on["id"]]


def test_compile_failure_inactive_view_ok(memory_store, caplog):
    r = impact_rfi(REBAR)
    store = seed(memory_store, [r])
    bad = add_rule(store, "From the future", {"v": 99, "kind": "rfi",
                                              "root": {"all": [status_in("open")]}})
    good = add_rule(store, "Rebar", cond(impact_in(REBAR)))
    with caplog.at_level(logging.WARNING, logger="backend.highlights"):
        res = ViewService(store, P).get_view("INC 3", ADMIN)
    assert res["flagDefs"] == [
        {"key": bad["id"], "label": "From the future", "color": "red", "active": False},
        {"key": good["id"], "label": "Rebar", "color": "red", "active": True}]
    assert flags_by_id(res)[r["id"]] == [good["id"]]
    assert sum(bad["id"] in m for m in caplog.messages) == 1  # once per rule per request
    compiled = highlights.compile_rules(store.list_highlight_rules(P, "rfi"),
                                        cproject.context(store, P))
    assert compiled[0].active is False and compiled[0].error
    assert "newer version" in compiled[0].error


def test_compile_unexpected_exception_inactive(memory_store, monkeypatch):
    store = seed(memory_store, [impact_rfi(REBAR)])
    add_rule(store, "Rebar", cond(impact_in(REBAR)))

    def boom(*a, **k):
        raise RuntimeError("engine exploded")
    monkeypatch.setattr(highlights, "compile_condition", boom)
    (rule,) = highlights.compile_rules(store.list_highlight_rules(P, "rfi"),
                                       cproject.context(store, P))
    assert rule.active is False and rule.error and "exploded" not in rule.error


class _Raises:
    def matches(self, data):
        raise ValueError("bad data")


class _Yes:
    def matches(self, data):
        return True


def test_matches_exception_is_no_match(caplog):
    rules = [highlights.CompiledRule("a", "A", "red", True, None, _Raises()),
             highlights.CompiledRule("b", "B", "red", True, None, _Yes()),
             highlights.CompiledRule("c", "C", "red", False, "broken", None)]
    logged: set = set()
    with caplog.at_level(logging.WARNING, logger="backend.highlights"):
        assert highlights.row_highlights({"id": "x"}, rules, logged) == ["b"]
        assert highlights.row_highlights({"id": "y"}, rules, logged) == ["b"]
    assert sum("highlight rule a failed" in m for m in caplog.messages) == 1


def test_rule_on_unnamed_option_still_matches(memory_store):
    r = impact_rfi(BLANK)  # the option has no name anywhere (catalog or learned labels)
    store = seed(memory_store, [r])
    rule = add_rule(store, "Blank", cond(impact_in(BLANK)))
    res = ViewService(store, P).get_view("INC 3", ALICE)
    assert flags_by_id(res)[r["id"]] == [rule["id"]]


def test_option_label_text_folded_matches(memory_store):
    r = impact_rfi("  metal  DECK ")  # ACC sent the label text, other case and spacing
    store = seed(memory_store, [r])
    rule = add_rule(store, "Deck", cond(impact_in(DECK)))
    res = ViewService(store, P).get_view("INC 3", ALICE)
    assert flags_by_id(res)[r["id"]] == [rule["id"]]


def test_rfi_in_two_views_same_highlights(memory_store):
    r = fx.make_rfi(title="INC 2/3 - Stair landing", rfiTypeId=fx.TYPE_INC2,
                    customAttributes=[{"id": IMPACT, "values": [REBAR]}])
    store = seed(memory_store, [r])
    a = add_rule(store, "Rebar", cond(impact_in(REBAR)))
    b = add_rule(store, "Open", cond(status_in("open")), color="green")
    svc = ViewService(store, P)
    inc2, inc3 = svc.get_view("INC 2", ALICE), svc.get_view("INC 3", ALICE)
    assert flags_by_id(inc2)[r["id"]] == flags_by_id(inc3)[r["id"]] == [a["id"], b["id"]]
    assert inc2["flagDefs"] == inc3["flagDefs"]


def test_unknown_color_defs_gray(memory_store):
    store = seed(memory_store, [impact_rfi(REBAR)])
    rule = add_rule(store, "Rebar", cond(impact_in(REBAR)))
    stored = dict(store.list_highlight_rules(P, "rfi")[0], color="magenta")  # no longer known
    (compiled,) = highlights.compile_rules([stored], cproject.context(store, P))
    assert compiled.definition() == {"key": rule["id"], "label": "Rebar", "color": "gray",
                                     "active": True}


def test_rules_source_no_inactive_warning(memory_store):
    # no learned labels: the legacy flags would be inactive (admin warning); rules never warn
    store = seed(memory_store, [impact_rfi(REBAR)], labels=False)
    add_rule(store, "Future", {"v": 99, "kind": "rfi", "root": {"all": [status_in("open")]}})
    res = ViewService(store, P).get_view("INC 3", ADMIN)
    assert FLAG_WARNING not in res["warnings"]
    assert res["flagDefs"][0]["active"] is False


def test_new_project_without_rules_has_no_flags(memory_store):
    store = seed(memory_store, [impact_rfi(REBAR)])
    res = ViewService(store, P).get_view("INC 3", ADMIN)
    assert res["flagDefs"] == []
    assert all(r["flags"] == [] for r in all_rows(res))
    assert FLAG_WARNING not in res["warnings"]


def test_rules_in_conditions_mode_same_as_legacy_mode(memory_store):
    """The saved-view rows carry the same highlights as the by-name INC view."""
    r = impact_rfi(REBAR)
    store = seed(memory_store, [r])
    rule = add_rule(store, "Rebar", cond(impact_in(REBAR)))
    view = store.create_view(P, "rfi", {"name": "Everything", "visibility": "shared",
                                        "filter": cond(), "base_filter": None}, BY)
    legacy = ViewService(store, P, conditions_mode="legacy").get_view("INC 3", ALICE)
    saved = ViewService(store, P, conditions_mode="conditions").get_view_rows(view["id"], ALICE)
    assert saved["flagDefs"] == legacy["flagDefs"]
    assert flags_by_id(saved)[r["id"]] == flags_by_id(legacy)[r["id"]] == [rule["id"]]


def test_rules_context_skips_value_lists_without_value_list_fields(memory_store, monkeypatch):
    """No rule on Discipline / Category: no read of every stored RFI for the rules."""
    store = seed(memory_store, [impact_rfi(REBAR)])
    add_rule(store, "Rebar", cond(impact_in(REBAR)))

    def no_full_read(*a, **k):
        raise AssertionError("list_rfis read for highlight rules")
    monkeypatch.setattr(store, "list_rfis", no_full_read)
    res = ViewService(store, P, conditions_mode="legacy").get_view("INC 3", ALICE)
    assert res["flagDefs"][0]["active"] is True


# ====================================================================== legacy source + shadow

def test_legacy_source_unchanged(memory_store):
    r = impact_rfi(REBAR)
    store = seed(memory_store, [r], source="legacy")
    res = ViewService(store, P).get_view("INC 3", ALICE)
    assert [d["key"] for d in res["flagDefs"]] == ["impacting_field", "inc3_field_ccd"]
    assert res["flagDefs"][0] == {"key": "impacting_field", "label": "Impacting work in field",
                                  "color": "orange", "active": True}
    assert flags_by_id(res)[r["id"]] == ["impacting_field"]
    # the inactive-flag warning stays (admins only) on the legacy path
    store2_res = ViewService(store, P).get_view("INC 3", ADMIN)
    assert (FLAG_WARNING in store2_res["warnings"]) == any(
        not d["active"] for d in store2_res["flagDefs"])


def test_shadow_counts_mismatch_and_order(memory_store, caplog):
    match = impact_rfi(REBAR, title="INC 3 - match", customIdentifier="00101")
    other = impact_rfi(DECK, title="INC 3 - other", customIdentifier="00102")
    store = seed(memory_store, [match, other], source="legacy")
    # same membership as the legacy flag for `match` (only impacting_field), but a second
    # rule matches `other` too -> one mismatch
    add_rule(store, "Impacting", cond(status_in("open"), impact_in(REBAR)),
             rule_id="impacting_field", color="orange")
    add_rule(store, "Deck", cond(impact_in(DECK)))
    with caplog.at_level(logging.WARNING, logger="backend.highlights"):
        res = ViewService(store, P).get_view("INC 3", ALICE)
    # legacy results only
    assert [d["key"] for d in res["flagDefs"]] == ["impacting_field", "inc3_field_ccd"]
    assert flags_by_id(res)[other["id"]] == ["impacting_field"]
    assert highlights.SHADOW.counts()[P] == {"checked": 2, "mismatches": 1}
    assert any(m.startswith(f"highlight shadow mismatch {P} RFI 00102:") for m in caplog.messages)

    # order matters: same keys in another order is a mismatch
    highlights.SHADOW.record(P, "00103", ["a", "b"], ["b", "a"])
    highlights.SHADOW.record(P, "00104", ["a"], ["a"])
    assert highlights.SHADOW.counts()[P] == {"checked": 4, "mismatches": 2}


def test_shadow_skipped_without_rules(memory_store, monkeypatch):
    store = seed(memory_store, [impact_rfi(REBAR)], source="legacy")
    add_rule(store, "Off", cond(impact_in(REBAR)), enabled=False)  # disabled: not counted

    def never(*a, **k):
        raise AssertionError("rules evaluated or context built without enabled rules")
    monkeypatch.setattr(highlights, "compile_rules", never)
    monkeypatch.setattr(highlights, "row_highlights", never)
    monkeypatch.setattr(cproject, "context", never)
    monkeypatch.setattr(ViewService, "_conditions_context", never)
    res = ViewService(store, P, conditions_mode="legacy").get_view("INC 3", ALICE)
    assert res["items"]
    assert highlights.SHADOW.counts().get(P, {"checked": 0})["checked"] == 0


def test_shadow_failure_never_affects_legacy(memory_store, monkeypatch):
    r = impact_rfi(REBAR)
    store = seed(memory_store, [r], source="legacy")
    add_rule(store, "Rebar", cond(impact_in(REBAR)))

    def boom(*a, **k):
        raise RuntimeError("store down")
    monkeypatch.setattr(cproject, "context", boom)
    res = ViewService(store, P).get_view("INC 3", ALICE)
    assert flags_by_id(res)[r["id"]] == ["impacting_field"]


def test_for_view_without_project_row_is_legacy(memory_store):
    """Stores without a project row (older tests, the pre-projects project) stay legacy."""
    store = memory_store
    store.set_config(P, "rfi_types", fx.RFI_TYPES)
    svc = ViewService(store, P)
    assert svc._highlight_source() == "legacy"
    assert views_mod.ViewService(store, P, highlight_source="rules")._highlight_source() == "rules"


def test_shadow_logs_a_mismatch_once_per_project_and_rfi(memory_store, caplog):
    """Every request re-checks every row; the log names each mismatching RFI only once per
    process (the counters keep counting)."""
    other = impact_rfi(DECK, title="INC 3 - other", customIdentifier="00102")
    store = seed(memory_store, [other], source="legacy")
    add_rule(store, "Deck", cond(impact_in(DECK)))
    svc = ViewService(store, P, conditions_mode="legacy")
    with caplog.at_level(logging.WARNING, logger="backend.highlights"):
        for _ in range(3):
            svc.get_view("INC 3", ALICE)
    assert sum("highlight shadow mismatch" in m for m in caplog.messages) == 1
    assert highlights.SHADOW.counts()[P] == {"checked": 3, "mismatches": 3}


def test_shadow_log_set_is_bounded(monkeypatch, caplog):
    monkeypatch.setattr(highlights, "SHADOW_LOG_MAX", 2)
    counter = highlights.ShadowCounter()
    with caplog.at_level(logging.WARNING, logger="backend.highlights"):
        for n in range(5):
            counter.record("p", f"{n:05d}", ["a"], [])
    mismatches = [m for m in caplog.messages if "highlight shadow mismatch" in m]
    assert len(mismatches) == 2
    assert sum("not logged" in m for m in caplog.messages) == 1  # said once, then quiet
    assert counter.counts()["p"] == {"checked": 5, "mismatches": 5}


def test_rules_context_failure_all_rules_inactive_view_warns(memory_store, monkeypatch):
    """The condition context can't be built: every rule inactive, the view still renders and
    says so (loud, for everyone), never a 500."""
    r = impact_rfi(REBAR)
    store = seed(memory_store, [r])
    a = add_rule(store, "Rebar", cond(impact_in(REBAR)))
    b = add_rule(store, "Open", cond(status_in("open")))

    def boom(*a, **k):
        raise RuntimeError("catalog read failed")
    monkeypatch.setattr(ViewService, "rules_context", boom)
    res = ViewService(store, P, conditions_mode="legacy").get_view("INC 3", ALICE)
    assert res["flagDefs"] == [
        {"key": a["id"], "label": "Rebar", "color": "red", "active": False},
        {"key": b["id"], "label": "Open", "color": "red", "active": False}]
    assert flags_by_id(res)[r["id"]] == []
    assert highlights.WARN_RULES_UNREADABLE in res["warnings"]
    ev = highlights.for_view(store, P, None, boom, "rules")
    assert [x.error for x in ev.rules] == [highlights.RULE_UNREADABLE] * 2


def test_rules_ok_no_unreadable_warning(memory_store):
    store = seed(memory_store, [impact_rfi(REBAR)])
    add_rule(store, "Rebar", cond(impact_in(REBAR)))
    res = ViewService(store, P).get_view("INC 3", ALICE)
    assert highlights.WARN_RULES_UNREADABLE not in res["warnings"]


def test_conditions_shadow_does_not_double_count_highlight_checks(memory_store):
    """A sampled conditions-shadow request builds the view twice (legacy + conditions); the
    highlight shadow counts each row of the request once."""
    r = impact_rfi(REBAR)
    store = seed(memory_store, [r], source="legacy")
    add_rule(store, "Rebar", cond(impact_in(REBAR)), rule_id="impacting_field")
    store.create_view(P, "rfi", {"name": "INC 3", "visibility": "shared", "filter": cond(),
                                 "base_filter": None}, BY)
    svc = ViewService(store, P, conditions_mode="shadow", shadow_sample=lambda: True)
    res = svc.get_view("INC 3", ALICE)
    assert len(all_rows(res)) == 1
    assert highlights.SHADOW.counts()[P]["checked"] == 1


def test_highlight_shadow_off_never_counts(memory_store):
    store = seed(memory_store, [impact_rfi(REBAR)], source="legacy")
    add_rule(store, "Deck", cond(impact_in(DECK)))
    res = ViewService(store, P, highlight_shadow=False).get_view("INC 3", ALICE)
    assert all_rows(res)
    assert P not in highlights.SHADOW.counts()


UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)


def test_rule_naming_a_deleted_tag_set_is_inactive_with_a_plain_reason(memory_store):
    r = impact_rfi(REBAR)
    store = seed(memory_store, [r])
    gone = add_rule(store, "Gone tags", cond({"field": "title", "op": "has_tag", "tag": "gone",
                                             "match": "any", "values": [4]}))
    good = add_rule(store, "Rebar", cond(impact_in(REBAR)))
    res = ViewService(store, P).get_view("INC 3", ALICE)
    assert [d["active"] for d in res["flagDefs"]] == [False, True]
    assert flags_by_id(res)[r["id"]] == [good["id"]]
    (compiled, _) = highlights.compile_rules(store.list_highlight_rules(P, "rfi"),
                                             cproject.context(store, P))
    assert compiled.key == gone["id"] and "tag set no longer exists" in compiled.error


def test_rule_naming_an_unknown_field_is_inactive_with_a_plain_reason(memory_store):
    """A field the catalog no longer knows would silently match nothing; the rule is inactive
    and says why (no id in the reason)."""
    r = impact_rfi(REBAR)
    store = seed(memory_store, [r])
    unknown = "0b7e9d1c-1111-4222-8333-944455556666"
    lost = add_rule(store, "Lost field", cond(status_in("open"),
                                              {"field": unknown, "op": "in", "values": ["x"]}))
    good = add_rule(store, "Rebar", cond(impact_in(REBAR)))
    res = ViewService(store, P).get_view("INC 3", ALICE)
    assert [d["active"] for d in res["flagDefs"]] == [False, True]
    assert flags_by_id(res)[r["id"]] == [good["id"]]
    (compiled, _) = highlights.compile_rules(store.list_highlight_rules(P, "rfi"),
                                             cproject.context(store, P))
    assert compiled.key == lost["id"] and compiled.error == highlights.FIELD_GONE
    assert not UUID_RE.search(compiled.error)


def test_shadow_log_rfis_without_a_number_dedupe_by_id(caplog):
    counter = highlights.ShadowCounter()
    with caplog.at_level(logging.WARNING, logger="backend.highlights"):
        for _ in range(2):
            counter.record("p", None, ["a"], [], rfi_id="id-one")
            counter.record("p", "", ["a"], [], rfi_id="id-two")
    lines = [m for m in caplog.messages if "highlight shadow mismatch" in m]
    assert len(lines) == 2
    assert all("(no number)" in m and "id-" not in m for m in lines)
