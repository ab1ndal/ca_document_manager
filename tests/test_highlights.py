"""backend.highlights: per-project highlight rules compiled through piece 3's condition engine,
wired into ViewService (the legacy `flags.json` source and its shadow are retired)."""
from __future__ import annotations

import logging
import re


from backend import highlights
from backend import views as views_mod
from backend.auth import User
from backend.conditions import project as cproject
from backend.views import ViewService
from tests import fixtures as fx
from tests.fakes import force_highlight_source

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
    if source != "rules":  # a row still on the retired source
        force_highlight_source(store, P, source)
    store.replace_connection(P, "at", "rt", 3600, fx.NYA_USER_ID, "NYA")
    store.set_config(P, "rfi_types", fx.RFI_TYPES)
    store.upsert_detail_rows(P, rfis)
    fx.seed_inc_views(store, P, BY)
    cproject.apply_rules(store, P, rederive_limit=None)
    fx.seed_increment_catalog(store, P)
    if labels:
        fx.name_options_field(store, P, IMPACT, "14 - Impact To Ongoing Work",
                              {REBAR: "Rebar", DECK: "Metal Deck"})
    return store


def add_rule(store, name, condition, *, color="red", enabled=True, rule_id=None):
    return store.create_highlight_rule(P, "rfi", name=name, color=color, condition=condition,
                                       enabled=enabled, by=BY, rule_id=rule_id)


def all_rows(res):
    return [r for b in ("items", "review", "rejected") for r in res[b]]


def flags_by_id(res):
    return {r["id"]: r["flags"] for r in all_rows(res)}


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


def test_rules_same_in_saved_view_and_by_name_view(memory_store):
    """The saved-view rows carry the same highlights as the by-name INC view."""
    r = impact_rfi(REBAR)
    store = seed(memory_store, [r])
    rule = add_rule(store, "Rebar", cond(impact_in(REBAR)))
    view = store.create_view(P, "rfi", {"name": "Everything", "visibility": "shared",
                                        "filter": cond(), "base_filter": None}, BY)
    by_name = ViewService(store, P).get_view("INC 3", ALICE)
    saved = ViewService(store, P).get_view_rows(view["id"], ALICE)
    assert saved["flagDefs"] == by_name["flagDefs"]
    assert flags_by_id(saved)[r["id"]] == flags_by_id(by_name)[r["id"]] == [rule["id"]]


def test_rules_context_skips_value_lists_without_value_list_fields(memory_store, monkeypatch):
    """No rule on Discipline / Category: no read of every stored RFI for the rules (the
    context the rule routes compile / describe them with)."""
    store = seed(memory_store, [impact_rfi(REBAR)])
    rule = add_rule(store, "Rebar", cond(impact_in(REBAR)))
    views_mod.LIVE_ROWS.clear()
    views_mod.ROW_SNAPSHOTS.clear()

    def no_full_read(*a, **k):
        raise AssertionError("every RFI read for highlight rules")
    for name in ("list_rfis", "rfi_rows_versioned"):
        monkeypatch.setattr(store, name, no_full_read)
    ctx = ViewService(store, P).rules_context([rule["condition"]])
    (compiled,) = highlights.compile_rules([rule], ctx)
    assert compiled.definition()["active"] is True


def test_rules_context_failure_all_rules_inactive_view_warns(memory_store, monkeypatch):
    """The condition context can't be built: every rule inactive and the evaluation says so
    (the view warns, loud, for everyone), never an exception."""
    r = impact_rfi(REBAR)
    store = seed(memory_store, [r])
    a = add_rule(store, "Rebar", cond(impact_in(REBAR)))
    b = add_rule(store, "Open", cond(status_in("open")))

    def boom(*a, **k):
        raise RuntimeError("catalog read failed")
    ev = highlights.for_view(store, P, boom)
    assert ev.defs == [
        {"key": a["id"], "label": "Rebar", "color": "red", "active": False},
        {"key": b["id"], "label": "Open", "color": "red", "active": False}]
    assert ev.row(r) == [] and ev.unreadable is True
    assert [x.error for x in ev.rules] == [highlights.RULE_UNREADABLE] * 2


def test_rules_ok_no_unreadable_warning(memory_store):
    store = seed(memory_store, [impact_rfi(REBAR)])
    add_rule(store, "Rebar", cond(impact_in(REBAR)))
    res = ViewService(store, P).get_view("INC 3", ALICE)
    assert highlights.WARN_RULES_UNREADABLE not in res["warnings"]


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


# ====================================================================== legacy retired

def test_highlights_rules_only(memory_store):
    """The legacy flags path is gone: the module has no source switch or shadow, and a view
    serves the project's rules (none -> no flags, never the old `flags.json` keys)."""
    for gone in ("SOURCES", "DEFAULT_SOURCE", "SHADOW", "ShadowCounter", "flag_rules"):
        assert not hasattr(highlights, gone), gone
    r = impact_rfi(REBAR)
    store = seed(memory_store, [r])
    res = ViewService(store, P).get_view("INC 3", ADMIN)
    assert res["flagDefs"] == [] and flags_by_id(res)[r["id"]] == []
    rule = add_rule(store, "Rebar", cond(impact_in(REBAR)), rule_id="impacting_field")
    res = ViewService(store, P).get_view("INC 3", ADMIN)
    assert [d["key"] for d in res["flagDefs"]] == [rule["id"]]
    assert flags_by_id(res)[r["id"]] == ["impacting_field"]
    assert FLAG_WARNING not in res["warnings"]


def test_legacy_highlight_row_served_as_rules_and_logs_error(memory_store, caplog):
    """A project row still on `highlight_source = legacy` is served its rules, logged at ERROR
    once per process and project."""
    r = impact_rfi(REBAR)
    store = seed(memory_store, [r], source="legacy")
    assert store.get_project(P)["highlight_source"] == "legacy"
    rule = add_rule(store, "Rebar", cond(impact_in(REBAR)))
    highlights._RETIRED_SOURCE_LOGGED.discard(P)
    svc = ViewService(store, P)
    with caplog.at_level(logging.ERROR, logger="backend.highlights"):
        res = svc.get_view("INC 3", ADMIN)
        svc.get_view("INC 2", ADMIN)
        ViewService(store, P).get_view("INC 3", ALICE)
    assert res["flagDefs"] == [{"key": rule["id"], "label": "Rebar", "color": "red",
                                "active": True}]
    assert flags_by_id(res)[r["id"]] == [rule["id"]]
    errors = [rec for rec in caplog.records if rec.levelno == logging.ERROR
              and "retired highlight source" in rec.getMessage()]
    assert len(errors) == 1 and P in errors[0].getMessage()


def test_group_cache_never_not_cacheable_for_highlights(memory_store):
    """With the shadow gone every highlight evaluation is pure: a group of a project on the
    retired source with enabled rules is cached and pre-warmable like any other."""
    assert not hasattr(views_mod, "NotCacheable")
    store = seed(memory_store, [impact_rfi(REBAR)], source="legacy")
    add_rule(store, "Rebar", cond(impact_in(REBAR)))
    svc = ViewService(store, P)
    view = store.get_view_def(P, "inc-3")
    views_mod.GROUP_CACHE.clear()

    def build():
        return svc._group_result(view, ALICE, [], None, saved_query=True,
                                 project=store.get_project(P), group="with_nya",
                                 gen=store.view_generation(P))

    _, built, cacheable = build()
    assert built is True and cacheable is True
    _, built, cacheable = build()
    assert built is False and cacheable is True  # served from GROUP_CACHE
    views_mod.GROUP_CACHE.clear()
    assert svc.prewarm_group("inc-3", ALICE, None, "with_nya") is True
    assert svc.prewarm_group("inc-3", ALICE, None, "with_nya") is False  # already cached
