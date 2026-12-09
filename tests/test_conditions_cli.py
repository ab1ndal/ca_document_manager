"""conditions_cli: received-check / rules / add-columns (in-memory store; never the real DB)."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from backend import conditions_cli
from backend.activity import received_at as legacy_received_at
from backend.conditions import project as cp
from backend.conditions.history import DEFAULT_RECEIVED
from tests import fixtures as fx
from tests.fixtures import legacy_received, legacy_scope
from tests.fakes import FakeAcc, InMemoryStore, force_conditions_mode
from tests.test_activity import assign, entry

PID = fx.PROJECT_ID
ME = fx.NYA_USER_ID
UTC = timezone.utc
T0 = datetime(2026, 3, 1, 12, tzinfo=UTC)
BY = "oid-1|pm@nyase.com"


@pytest.fixture
def store(clock):
    s = InMemoryStore(now=clock)
    s.create_project(PID, "Project", "acc", "a@nya.com")
    s.replace_connection(PID, "at", "rt", 3600, ME, "NYA")
    s.set_config(PID, "rfi_types", fx.RFI_TYPES)
    s.upsert_detail_rows(PID, fx.real_rfis())
    return s


@pytest.fixture
def cli(store, monkeypatch):
    monkeypatch.setattr(conditions_cli, "_store_from_env", lambda: (store, None))
    return store


def rfi_id(ident):
    return next(r["id"] for r in fx.real_rfis() if r["customIdentifier"] == ident)


def seed_history(store, rid, entries, legacy):
    store.set_activity_log(PID, {rid: ("sig", legacy, entries)})


def test_received_check_db_zero_on_fixtures(store):
    rid = rfi_id("05887")
    entries = [entry("2026-03-05T10:00:00Z", diffs=[assign(ME)]),
               entry("2026-03-01T10:00:00Z", diffs=[assign("OTHER")])]
    seed_history(store, rid, entries, legacy_received_at(entries, ME))
    assert conditions_cli.received_check(store, PID) == []


def test_received_check_reports_difference_by_number(store):
    rid = rfi_id("05887")
    entries = [entry("2026-03-05T10:00:00Z", diffs=[assign(ME)])]
    seed_history(store, rid, entries, datetime(2026, 1, 1, tzinfo=UTC))
    lines = conditions_cli.received_check(store, PID)
    assert len(lines) == 1 and "05887" in lines[0]


def test_received_check_live_compares_and_samples(store):
    ids = [r["id"] for r in fx.real_rfis()]
    acc = FakeAcc()
    acc.activities[ids[0]] = [entry("2026-03-05T10:00:00Z", diffs=[assign(ME)])]
    store.rescope(PID, lambda d: d["id"] == ids[0], "h")
    assert conditions_cli.received_check(store, PID, live_client=acc, sample=10) == []
    called = {c[1] for c in acc.calls if c[0] == "rfi_activities"}
    assert called == set(ids)  # the scope plus a sample of the rest
    small = FakeAcc()
    conditions_cli.received_check(store, PID, live_client=small, sample=1)
    assert len({c[1] for c in small.calls if c[0] == "rfi_activities"}) == 2


def test_cli_unknown_project_exit_2(cli):
    for argv in (["received-check", "--project", "nope"], ["add-columns", "--project", "nope"],
                 ["rules", "--project", "nope", "save", "--out", "x.json"]):
        assert conditions_cli.main(argv) == 2


@pytest.mark.parametrize("cmd", ["migrate-legacy", "mode", "inc-rule"])
def test_retired_commands_are_gone(cli, cmd, capsys):
    with pytest.raises(SystemExit) as exc:
        conditions_cli.main([cmd, "--project", PID])
    assert exc.value.code == 2  # argparse: unknown command


def test_received_check_never_names_an_id(store):
    rid = rfi_id("05887")
    entries = [entry("2026-03-05T10:00:00Z", diffs=[assign(ME)])]
    seed_history(store, rid, entries, datetime(2026, 1, 1, tzinfo=UTC))
    data = {k: v for k, v in store.get_rfi(PID, rid).data.items() if k != "customIdentifier"}
    store.upsert_detail_rows(PID, [data])
    lines = conditions_cli.received_check(store, PID)
    assert lines and "no number" in lines[0] and rid not in lines[0]


def test_live_check_reports_unreadable_rfi_and_skips_deleted(store):
    ids = {r["customIdentifier"]: r["id"] for r in fx.real_rfis()}
    acc = FakeAcc()
    acc.activities[ids["05887"]] = RuntimeError("403")
    store.mark_deleted(PID, {ids["00928"]})
    lines = conditions_cli.received_check(store, PID, live_client=acc, sample=10)
    assert lines == ["RFI 05887: could not read activity history"]
    assert ids["00928"] not in {c[1] for c in acc.calls if c[0] == "rfi_activities"}


# ---------------------------------------------------------------- final review hardening

def test_cli_other_key_errors_are_not_unknown_project(cli, monkeypatch, capsys):
    def boom(*a, **kw):
        raise KeyError("some_internal_key")

    monkeypatch.setattr(conditions_cli, "received_check", boom)
    with pytest.raises(KeyError):
        conditions_cli.main(["received-check", "--project", PID])
    assert "unknown project" not in capsys.readouterr().err


# ---------------------------------------------------------------- rules (R7)

def conditions_store(store, columns=None):
    """The INC 1-6 views (as the retired `migrate-legacy` wrote them; `columns`: {n: saved
    columns}), applied as a sync end does."""
    store.put_settings_doc(PID, "tag_sets:rfi", [fx.LEGACY_TAG_SET], 0, "test")
    v = store.get_settings_doc(PID, "scope")["version"]
    store.put_settings_doc(PID, "scope", {"rfi": legacy_scope()}, v, "test")
    store.put_settings_doc(PID, "received:rfi", legacy_received(), 0, "test")
    for n in range(1, 7):
        store.create_view(PID, "rfi", fx.legacy_view(n, columns=(columns or {}).get(n)), "test")
    cp.apply_rules(store, PID, rederive_limit=None)
    return store


def co_reviewer_rfi(store, status="closed"):
    rfi = fx.make_rfi(status=status, assignedTo=[{"id": "OTHERUSER0001", "type": "user"}],
                      coReviewers=[{"id": ME, "type": "user"}])
    store.upsert_detail_rows(PID, [rfi])
    return rfi["id"]


def write_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    return str(path)


def full(defn):
    """A received definition as stored by a save (the condition in full form)."""
    return {**defn, "condition": {"v": 1, "kind": "rfi", "root": defn["condition"]}}


def run_cli(*argv):
    return conditions_cli.main(["rules", "--project", PID, *argv])


def test_rules_save_and_template(cli, tmp_path, capsys):
    conditions_store(cli)
    out = tmp_path / "saved.json"
    assert run_cli("save", "--out", str(out)) == 0
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["scope"] == {"rfi": legacy_scope()}
    assert saved["received:rfi"] == legacy_received()
    assert saved["versions"] == {"scope": cli.get_settings_doc(PID, "scope")["version"],
                                 "received:rfi": 1}
    tpl = tmp_path / "tpl.json"
    assert run_cli("template", "--out", str(tpl)) == 0
    assert json.loads(tpl.read_text(encoding="utf-8")) == {
        "scope": {"rfi": cp.NYA_SCOPE}, "received:rfi": DEFAULT_RECEIVED}


def test_rules_switch_dry_run_writes_nothing(cli, tmp_path, capsys):
    conditions_store(cli)
    before = {k: cli.get_settings_doc(PID, k) for k in ("scope", "received:rfi")}
    audit = len(cli.list_audit(PID))
    tpl = tmp_path / "tpl.json"
    run_cli("template", "--out", str(tpl))
    capsys.readouterr()
    backup = tmp_path / "backup.json"
    assert run_cli("switch", "--from", str(tpl), "--backup", str(backup)) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["changed"] is False and out["diff"]["received:rfi"]["changed"] is True
    assert out["diff"]["received:rfi"]["to"] == full(DEFAULT_RECEIVED)
    assert {k: cli.get_settings_doc(PID, k) for k in ("scope", "received:rfi")} == before
    assert len(cli.list_audit(PID)) == audit
    assert not backup.exists()


def test_rules_switch_confirm_order_and_backup(cli, tmp_path, capsys, monkeypatch):
    conditions_store(cli)
    rid = co_reviewer_rfi(cli)
    cli.set_activity_log(PID, {rid: ("s", None, [{
        "published": "2026-03-02T10:00:00Z", "model": "rfi", "rfi": {"status": "closed"},
        "differences": [{"propertyName": "coReviewers", "oldValue": [],
                         "newValue": [{"id": ME, "type": "user"}]}]}])})
    cp.apply_rules(cli, PID, rederive_limit=None)
    assert cli.get_rfi(PID, rid).nya_first_seen_at is None
    versions = {k: cli.get_settings_doc(PID, k)["version"] for k in ("scope", "received:rfi")}
    tpl = tmp_path / "tpl.json"
    run_cli("template", "--out", str(tpl))
    calls = []
    real_put, real_apply = cli.put_settings_doc, cp.apply_rules

    def put(pid, key, *a, **kw):
        calls.append(("put", key, PID in cli.sync_locks_held))
        return real_put(pid, key, *a, **kw)

    def apply(*a, **kw):
        calls.append(("apply", kw.get("rederive_limit", "-"), PID in cli.sync_locks_held))
        return real_apply(*a, **kw)
    monkeypatch.setattr(cli, "put_settings_doc", put)
    monkeypatch.setattr(cp, "apply_rules", apply)
    capsys.readouterr()
    backup = tmp_path / "backup.json"
    assert run_cli("switch", "--from", str(tpl), "--confirm", "--by", "op@nyase.com",
                   "--backup", str(backup)) == 0
    out = json.loads(capsys.readouterr().out)
    assert calls == [("put", "scope", True), ("put", "received:rfi", True),
                     ("apply", None, True)]
    assert out["changed"] is True and out["backup"] == str(backup)
    assert set(out["counts"]) == {"received_rederived", "marked", "regrouped", "rescoped"}
    assert {k: cli.get_settings_doc(PID, k)["version"] for k in versions} == {
        k: v + 1 for k, v in versions.items()}
    assert cli.get_settings_doc(PID, "received:rfi")["value"] == full(DEFAULT_RECEIVED)
    saved = json.loads(backup.read_text(encoding="utf-8"))
    assert saved["received:rfi"] == legacy_received() and saved["scope"] == {
        "rfi": legacy_scope()}
    row = cli.get_rfi(PID, rid)
    assert row.nya_first_seen_at is not None and row.view_group == 3
    p = cli.get_project(PID)
    ctx = cp.context(cli, PID)
    assert p["scope_hash"] == cp.scope_predicate(cli, PID, ctx)[1]
    assert cp.involvement_current(cli, PID) is True
    by = [a for a in cli.list_audit(PID) if a["by"] == "op@nyase.com"]
    assert len(by) == 2
    assert PID not in cli.sync_locks_held


def test_rules_switch_default_backup_path(cli, tmp_path, capsys, monkeypatch):
    conditions_store(cli)
    monkeypatch.chdir(tmp_path)
    tpl = tmp_path / "tpl.json"
    run_cli("template", "--out", str(tpl))
    capsys.readouterr()
    assert run_cli("switch", "--from", str(tpl), "--confirm") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["backup"].replace("\\", "/").startswith(f"backups/rules-{PID}-")
    assert (tmp_path / out["backup"]).exists()


def test_rules_switch_lock_busy_exit_1(cli, tmp_path, capsys, monkeypatch):
    conditions_store(cli)
    monkeypatch.setattr(conditions_cli, "RULES_LOCK_WAIT", 0)
    tpl = tmp_path / "tpl.json"
    run_cli("template", "--out", str(tpl))
    before = cli.get_settings_doc(PID, "received:rfi")
    backup = tmp_path / "backup.json"
    with cli.try_sync_lock(PID) as held:
        assert held is not None
        assert run_cli("switch", "--from", str(tpl), "--confirm",
                       "--backup", str(backup)) == 1
    assert cli.get_settings_doc(PID, "received:rfi") == before
    assert not backup.exists()


def test_rules_switch_refusals_exit_2(cli, tmp_path, capsys):
    tpl = tmp_path / "tpl.json"
    run_cli("template", "--out", str(tpl))
    conditions_store(cli)
    force_conditions_mode(cli, PID, "legacy")  # a row still on the retired mode
    assert run_cli("switch", "--from", str(tpl), "--confirm") == 2
    force_conditions_mode(cli, PID, "conditions")
    bad = write_json(tmp_path / "bad.json", {"scope": {"rfi": legacy_scope()}})
    assert run_cli("switch", "--from", bad, "--confirm") == 2
    broken = write_json(tmp_path / "broken.json", {
        "scope": {"rfi": legacy_scope()},
        "received:rfi": {**DEFAULT_RECEIVED,
                         "condition": {"all": [{"field": "dueDate", "op": "overdue"}]}}})
    assert run_cli("switch", "--from", broken, "--confirm") == 2
    assert run_cli("switch", "--from", str(tmp_path / "missing.json"), "--confirm") == 2
    assert cli.get_settings_doc(PID, "received:rfi")["value"] == legacy_received()
    assert conditions_cli.main(["rules", "--project", "nope", "switch", "--from",
                                str(tpl)]) == 2


def test_rules_switch_rollback_keeps_marks(cli, tmp_path, capsys):
    conditions_store(cli)
    rid = co_reviewer_rfi(cli, status="open")
    tpl = tmp_path / "tpl.json"
    run_cli("template", "--out", str(tpl))
    backup = tmp_path / "backup.json"
    assert run_cli("switch", "--from", str(tpl), "--confirm", "--backup", str(backup)) == 0
    first = cli.get_rfi(PID, rid).nya_first_seen_at
    assert first is not None
    capsys.readouterr()
    assert run_cli("switch", "--from", str(backup), "--confirm",
                   "--backup", str(tmp_path / "b2.json")) == 0
    assert cli.get_settings_doc(PID, "received:rfi")["value"] == full(legacy_received())
    row = cli.get_rfi(PID, rid)
    assert row.nya_first_seen_at == first  # sticky: a narrower rule never clears it
    assert row.view_group == 2  # open, no longer "with NYA" under the assignee-only rule
    assert cp.involvement_current(cli, PID) is True


# ---------------------------------------------------------------- add-columns

def test_with_nya_columns_places_after_question_and_shows_hidden():
    cols, changed = conditions_cli._with_nya_columns([
        {"key": "customIdentifier", "enabled": True}, {"key": "title", "enabled": True},
        {"key": "status", "enabled": True},
        {"key": "respondedByNyaAt", "label": "Responded by NYA", "enabled": False}])
    assert [c["key"] for c in cols] == ["customIdentifier", "title", "receivedByNyaAt",
                                        "status", "respondedByNyaAt"]
    assert all(c["enabled"] for c in cols) and [c["order"] for c in cols] == [1, 2, 3, 4, 5]
    assert changed == ["added: Received by NYA", "shown: Responded by NYA"]
    cols, changed = conditions_cli._with_nya_columns(["question", "status"])
    assert [c["key"] for c in cols] == ["question", "receivedByNyaAt", "respondedByNyaAt",
                                        "status"]
    cols, changed = conditions_cli._with_nya_columns([])
    assert [c["key"] for c in cols] == ["receivedByNyaAt", "respondedByNyaAt"]
    again, changed = conditions_cli._with_nya_columns(cols)
    assert changed == [] and again == cols


def test_add_columns_dry_run_then_confirm_idempotent(store):
    conditions_store(store, {3: ["title", "status"], 1: ["title"]})  # saved columns
    before = {n: store.get_view_def(PID, f"inc-{n}") for n in range(1, 7)}
    code, out = conditions_cli.add_columns(store, PID)
    due = out["due"]  # inc views written from saved columns; defaults list both already
    assert code == 0 and out["changed"] is False and due >= 1
    assert all(store.get_view_def(PID, f"inc-{n}") == before[n] for n in range(1, 7))
    code, out = conditions_cli.add_columns(store, PID, confirm=True, by="op@nyase.com")
    assert code == 0 and out["changed"] is True
    for n in range(1, 7):
        view = store.get_view_def(PID, f"inc-{n}")
        shown = [c["key"] for c in view["columns"] if c["enabled"]]
        assert "receivedByNyaAt" in shown and "respondedByNyaAt" in shown
        assert view["base_filter"] == before[n]["base_filter"]
    audits = [a for a in store.list_audit(PID) if a["by"] == "op@nyase.com"]
    assert {a["action"] for a in audits} == {"view_updated"}
    n_audit = len(store.list_audit(PID, limit=10_000))
    code, again = conditions_cli.add_columns(store, PID, confirm=True)
    assert code == 0 and again["changed"] is False and again["due"] == 0
    assert len(store.list_audit(PID, limit=10_000)) == n_audit


def test_add_columns_without_views_and_unknown_project(cli, capsys):
    code, out = conditions_cli.add_columns(cli, PID)
    assert code == 0 and out["note"] == "no saved views"
    assert conditions_cli.main(["add-columns", "--project", "nope"]) == 2


# ---------------------------------------------------------------- seed-submittal-views (Task 8)

def _seed_cli(*argv):
    return conditions_cli.main(["seed-submittal-views", "--project", PID, *argv])


def _sub_views(store):
    return {v["id"]: v for v in store.list_all_views(PID, "submittal")}


def _decide_and_visit(store):
    """Decisions and visits on the RFI views (the seed must leave them and never reuse ids)."""
    rid = fx.real_rfis()[0]["id"]
    store.decide_view_atomic(PID, "inc-1", rid, "accepted", None, "sig",
                             lambda stored: ("sig", True), BY)
    store.set_last_seen(PID, "oid-1", "inc-1", T0)


def test_seed_submittal_views_idempotent(cli, capsys):
    conditions_store(cli)
    assert _seed_cli() == 0  # dry run: nothing written
    assert _sub_views(cli) == {}
    assert not cli.get_settings_doc(PID, "tag_sets:submittal")["value"]
    capsys.readouterr()
    assert _seed_cli("--confirm", "--by", "pm@nya.com") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["changed"] is True and out["copyTagSet"] is True
    views = _sub_views(cli)
    assert set(views) == {f"sub-inc-{n}" for n in range(1, 7)} | {
        next(i for i, v in views.items() if v["name"] == "All submittals")}
    assert [t["id"] for t in cli.get_settings_doc(PID, "tag_sets:submittal")["value"]] == ["inc"]
    assert all(v["visibility"] == "shared" and v["item_kind"] == "submittal"
               for v in views.values())
    assert views["sub-inc-3"]["name"] == cli.get_view_def(PID, "inc-3")["name"]
    # a rerun creates nothing
    assert _seed_cli("--confirm") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["changed"] is False and out["create"] == []
    assert _sub_views(cli).keys() == views.keys()


def test_seed_submittal_views_no_tag_set_exit_2(cli, capsys):
    assert _seed_cli("--confirm") == 2
    assert "inc" in capsys.readouterr().err
    assert _sub_views(cli) == {}
    assert conditions_cli.main(["seed-submittal-views", "--project", "nope"]) == 2


def test_seed_beside_rfi_inc_views(cli, monkeypatch):
    from tests import fakes

    conditions_store(cli)
    _decide_and_visit(cli)
    rfi_before = cli.list_all_views(PID, "rfi")
    decisions = cli.get_view_decisions(PID, "inc-1")
    seen = cli.get_last_seen(PID, "oid-1", "inc-1")
    calls = []
    real = fakes.ic.plan_view_columns

    def fail_fourth(row, cols):
        calls.append(row["id"])
        if len(calls) == 4:
            raise ValueError("forced failure")
        return real(row, cols)

    monkeypatch.setattr(fakes.ic, "plan_view_columns", fail_fourth)
    with pytest.raises(ValueError):
        conditions_cli.seed_submittal_views(cli, PID, confirm=True)
    assert _sub_views(cli) == {}  # all or nothing
    monkeypatch.setattr(fakes.ic, "plan_view_columns", real)
    code, out = conditions_cli.seed_submittal_views(cli, PID, confirm=True)
    assert code == 0 and len(_sub_views(cli)) == 7
    assert cli.list_all_views(PID, "rfi") == rfi_before
    assert cli.get_view_decisions(PID, "inc-1") == decisions
    assert cli.get_last_seen(PID, "oid-1", "inc-1") == seen
    code, out = conditions_cli.seed_submittal_views(cli, PID, confirm=True)
    assert code == 0 and out["changed"] is False


def _leaf_keys(node):
    if isinstance(node, dict):
        if "field" in node:
            yield node["field"]
        for key in ("all", "any", "none"):
            for child in node.get(key) or ():
                yield from _leaf_keys(child)


def _seeded_conditions(store):
    for v in _sub_views(store).values():
        yield v, v["filter"]
        if v.get("base_filter"):
            yield v, v["base_filter"]["include"]
            yield v, v["base_filter"]["review"]


def test_seeded_conditions_resolve_in_submittal_catalog(cli):
    from backend.catalog import load_catalog
    from backend.conditions.model import kind_of

    conditions_store(cli)
    conditions_cli.seed_submittal_views(cli, PID, confirm=True)
    catalog = load_catalog(cli, PID, "submittal")
    n = 0
    for _, cond in _seeded_conditions(cli):
        assert cond["kind"] == "submittal"
        for key in _leaf_keys(cond["root"]):
            assert kind_of(key, catalog) is not None, key
            n += 1
    assert n > 0


def _engine_item(id_, title, description="", spec_title=""):
    return {"id": id_, "number": id_, "title": title, "description": description,
            "specTitle": spec_title, "state": "open"}


def test_seeded_submittal_view_has_review(cli):
    from backend.conditions.engine import compile as compile_condition

    conditions_store(cli)
    conditions_cli.seed_submittal_views(cli, PID, confirm=True)
    view = cli.get_view_def(PID, "sub-inc-3")
    base = view["base_filter"]
    assert base["include"] and base["review"]
    ctx = cp.context(cli, PID, kind="submittal")
    include = compile_condition(base["include"], ctx)
    review = compile_condition(base["review"], ctx)
    titled = _engine_item("A", "INC3 - SEQ 102")
    described = _engine_item("B", "Steel shop drawings", description="Applies to INC 3")
    assert include.matches(titled) and not include.matches(described)
    assert review.matches(described)


def test_all_submittals_preset_has_no_review(cli):
    from backend.conditions.engine import compile as compile_condition
    from backend.conditions.model import CompileError

    conditions_store(cli)
    conditions_cli.seed_submittal_views(cli, PID, confirm=True)
    (preset,) = [v for v in _sub_views(cli).values() if v["name"] == "All submittals"]
    assert preset["base_filter"] is None
    compiled = compile_condition(preset["filter"], cp.context(cli, PID, kind="submittal"))
    assert not isinstance(compiled, CompileError) and compiled.kind == "submittal"


# ---------------------------------------------------------------- presets adopt | expand (edit-views Task 4)

def _presets_cli(*argv):
    return conditions_cli.main(["presets", *argv, "--project", PID])


def _preset_store(store):
    """The INC 1-6 views (field + type + title), a hand-edited copy, and seeded submittal
    views (sub-inc-N + All submittals) with the Increment field named in the catalog."""
    conditions_store(store)
    fx.seed_increment_catalog(store, PID)
    edited = fx.legacy_view(3)
    edited.update(id="inc-3-edited", name="INC 3 edited")
    edited["base_filter"]["include"]["root"]["any"].pop()  # one condition fewer: hand-edited
    store.create_view(PID, "rfi", edited, "test")
    assert conditions_cli.seed_submittal_views(store, PID, confirm=True)[0] == 0
    return {v["id"]: v for k in ("rfi", "submittal") for v in store.list_all_views(PID, k)}


def _rules(store):
    return {v["id"]: v["base_filter"] for k in ("rfi", "submittal")
            for v in store.list_all_views(PID, k)}


def test_presets_adopt_dry_run_writes_nothing(cli, capsys):
    before = _preset_store(cli)
    n_audit = len(cli.list_audit(PID, limit=10_000))
    assert _presets_cli("adopt") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["changed"] is False and out["due"] == 12  # 6 RFI + 6 submittal views
    assert out["views"]["INC 3 edited (inc-3-edited, shared)"] == "stays custom (edited by hand)"
    assert out["views"]["INC 3 (inc-3, shared)"].startswith("-> preset: ")
    assert {k: v["base_filter"] for k, v in before.items()} == _rules(cli)
    assert len(cli.list_audit(PID, limit=10_000)) == n_audit


def test_presets_adopt_confirm_then_expand_restores_exact_json(cli, capsys):
    from backend.conditions import presets

    before = _preset_store(cli)
    raw = {k: v["base_filter"] for k, v in before.items()}
    versions = {k: v["version"] for k, v in before.items()}
    calls = []
    real = cli.update_views
    cli.update_views = lambda pid, due, by: calls.append(len(due)) or real(pid, due, by)
    code, out = conditions_cli.presets_cmd(cli, PID, "adopt", confirm=True, by="op@nyase.com")
    assert code == 0 and out["changed"] is True and calls == [12]  # one transaction
    after = _rules(cli)
    for n in range(1, 7):
        stored = dict(after[f"inc-{n}"])
        assert stored.pop("fieldKey")  # the label field's key, kept with the rule
        assert stored == {"preset": presets.LABEL_PRESET,
                          "v": presets.LABEL_RULE_VERSION, "tagSet": "inc",
                          "value": n, "where": ["field", "type", "title"]}
        assert after[f"sub-inc-{n}"]["where"] == ["title"]
        assert cli.get_view_def(PID, f"inc-{n}")["version"] == versions[f"inc-{n}"] + 1
    assert after["inc-3-edited"] == raw["inc-3-edited"]  # hand-edited: untouched
    actions = [a["action"] for a in cli.list_audit(PID, limit=10_000)
               if a["by"] == "op@nyase.com"]
    assert actions.count("view_rules_to_presets") == 1 and "view_updated" in actions
    # adopting again changes nothing
    assert conditions_cli.presets_cmd(cli, PID, "adopt", confirm=True)[1]["changed"] is False
    code, out = conditions_cli.presets_cmd(cli, PID, "expand", confirm=True)
    assert code == 0 and out["changed"] is True and out["due"] == 12
    restored = _rules(cli)
    assert json.dumps(restored) == json.dumps(raw)  # the exact JSON, key order included


def test_presets_adopt_without_label_field_keeps_field_rules(cli):
    conditions_store(cli)  # no Increment field in the catalog: field + type + title rules
    code, out = conditions_cli.presets_cmd(cli, PID, "adopt")  # match no preset shape
    assert code == 0 and out["due"] == 0
    assert set(out["views"].values()) == {"stays custom (edited by hand)"}


def test_presets_sync_running_exit_1_nothing_written(cli, capsys, monkeypatch):
    _preset_store(cli)
    monkeypatch.setattr(conditions_cli, "RULES_LOCK_WAIT", 0)
    before = _rules(cli)
    with cli.try_sync_lock(PID) as held:
        assert held is not None
        assert _presets_cli("adopt", "--confirm") == 1
    assert json.loads(capsys.readouterr().out)["error"] == "sync_running"
    assert _rules(cli) == before


def test_presets_view_changed_meanwhile_exit_1(cli, monkeypatch):
    from backend.errors import StaleView

    _preset_store(cli)
    before = _rules(cli)

    def stale(*_a, **_k):
        raise StaleView({"id": "inc-1", "version": 1})
    monkeypatch.setattr(cli, "update_views", stale)
    code, out = conditions_cli.presets_cmd(cli, PID, "adopt", confirm=True)
    assert code == 1 and out["error"] == "view_changed" and _rules(cli) == before


def test_presets_expand_unusable_preset_exit_1_and_unknown_project(cli, capsys):
    from backend.conditions import presets

    _preset_store(cli)
    conditions_cli.presets_cmd(cli, PID, "adopt", confirm=True)
    v = cli.get_view_def(PID, "inc-2")
    gone = {**v["base_filter"], "tagSet": "gone"}
    cli.update_views(PID, [("inc-2", {"base_filter": gone}, v["version"])], "test")
    code, out = conditions_cli.presets_cmd(cli, PID, "expand", confirm=True)
    assert code == 1 and out["failed"] == ["INC 2 (inc-2, shared)"]
    assert cli.get_view_def(PID, "inc-2")["base_filter"] == gone
    assert not presets.is_label_rule(cli.get_view_def(PID, "inc-1")["base_filter"])
    assert conditions_cli.main(["presets", "adopt", "--project", "nope"]) == 2
