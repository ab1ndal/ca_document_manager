"""conditions_cli: migrate-legacy / received-check / mode (in-memory store; never the real DB)."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from backend import classify, conditions_cli
from backend import conditions_legacy as L
from backend.activity import received_at as legacy_received_at
from backend.conditions import project as cp
from backend.conditions.engine import compile_base
from backend.conditions.history import DEFAULT_RECEIVED
from backend.conditions_legacy import LEGACY_TAG_SET, legacy_received, legacy_scope
from backend.fields import increment_options
from backend.store import Decision, ViewDecision
from tests import fixtures as fx
from tests.fakes import FakeAcc, InMemoryStore, force_conditions_mode
from tests.test_activity import assign, entry

PID = fx.PROJECT_ID
ME = fx.NYA_USER_ID
UTC = timezone.utc
T0 = datetime(2026, 3, 1, 12, tzinfo=UTC)
BY = "oid-1|pm@nyase.com"
SAVED = {"INC 3": {"searchTerm": "slab OR INC 3", "fields": ["title", "status"]},
         "INC 1": {"searchTerm": "", "fields": ["title"]}}


@pytest.fixture
def store(clock):
    s = InMemoryStore(now=clock)
    s.create_project(PID, "Project", "acc", "a@nya.com")
    force_conditions_mode(s, PID, "legacy")  # a legacy project to migrate (until Phase C)
    s.replace_connection(PID, "at", "rt", 3600, ME, "NYA")
    s.set_config(PID, "rfi_types", fx.RFI_TYPES)
    s.set_config(PID, "increments", SAVED)
    s.upsert_detail_rows(PID, fx.real_rfis())
    return s


@pytest.fixture
def cli(store, monkeypatch):
    monkeypatch.setattr(conditions_cli, "_store_from_env", lambda: (store, None))
    return store


def rfi_id(ident):
    return next(r["id"] for r in fx.real_rfis() if r["customIdentifier"] == ident)


def legacy_sig(store, rid):
    data = store.get_rfi(PID, rid).data
    return classify.evidence_signature(
        classify.collect_evidence(data, fx.RFI_TYPES, increment_options(fx.INCREMENT_ATTR), fx.INCREMENT_ATTR))


def put_decision(store, rid, n, decision, signature, version=2):
    store._decisions[(PID, n, rid)] = Decision(
        rfi_id=rid, increment=n, decision=decision, signature=signature, version=version,
        decided_at=T0, decided_by=BY)


def test_migrate_legacy_writes_everything_and_keeps_mode(store):
    out = conditions_cli.migrate_legacy(store, PID)
    assert out["tagSets"] == 1 and out["views"] == 6
    assert store.get_settings_doc(PID, "tag_sets:rfi")["value"] == [LEGACY_TAG_SET]
    assert store.get_settings_doc(PID, "scope")["value"] == {"rfi": legacy_scope()}
    assert store.get_settings_doc(PID, "received:rfi")["value"] == legacy_received()
    views = {v["id"]: v for v in store.list_views(PID, "rfi", None)}
    assert sorted(views) == [f"inc-{n}" for n in range(1, 7)]
    assert [c["key"] for c in views["inc-3"]["columns"]] == ["title", "status"]
    assert views["inc-3"]["query"] == "slab"
    assert views["inc-3"]["name"] == "INC 3"
    assert store.get_project(PID)["conditions_mode"] == "legacy"
    assert not any(a["action"] == "conditions_mode_set" for a in store.list_audit(PID))


def test_migrate_legacy_takes_the_saved_field_objects(store):
    """The live shape (ConfigTab): field objects; INC 1 none. Was "view columns must be a list
    of field keys"."""
    store.set_config(PID, "increments", {
        "INC 1": {"searchTerm": ""},
        "INC 2": {"searchTerm": "slab", "fields": [
            {"key": "customIdentifier", "type": "string", "label": "RFI#", "order": 1,
             "enabled": True},
            {"key": "title", "type": "string", "label": "Title", "order": 2, "enabled": True},
            {"key": "question", "type": "string", "label": "Question", "order": 3,
             "enabled": False},
            {"key": "dueDate", "type": "date", "label": "Due (per ACC)", "order": 4,
             "enabled": True}]}})
    out = conditions_cli.migrate_legacy(store, PID)
    assert out["views"] == 6
    cols = store.get_view_def(PID, "inc-2")["columns"]
    assert [(c["key"], c["label"], c["enabled"]) for c in cols] == [
        ("customIdentifier", "RFI#", True), ("title", "Title", True),
        ("question", "Question", False), ("dueDate", "Due (per ACC)", True)]
    # no saved fields: the defaults the legacy table shows
    assert [c["key"] for c in store.get_view_def(PID, "inc-1")["columns"]] == [
        "customIdentifier", "title", "question", "receivedByNyaAt", "respondedByNyaAt", "dueDate",
        "status"]

def test_migrate_refuses_when_views_exist_and_replace_works(store):
    conditions_cli.migrate_legacy(store, PID)
    with pytest.raises(ValueError, match="views_exist"):
        conditions_cli.migrate_legacy(store, PID)
    rid = rfi_id("05887")
    put_decision(store, rid, 3, "accepted", legacy_sig(store, rid))
    store.replace_view_decisions(PID, "inc-3", [ViewDecision(
        rid, "inc-3", "rejected", "stale", 9, T0, BY)])
    out = conditions_cli.migrate_legacy(store, PID, replace=True)
    assert out["views"] == 6
    assert len(store.list_views(PID, "rfi", None)) == 6
    d = store.get_view_decisions(PID, "inc-3")[rid]
    assert d.decision == "accepted" and d.version == 2  # rebuilt from review_decisions


def test_migrate_dry_run_writes_nothing(store):
    rid = rfi_id("05887")
    put_decision(store, rid, 3, "accepted", legacy_sig(store, rid))
    store.set_last_seen(PID, "oid-1", "INC 3", T0)
    out = conditions_cli.migrate_legacy(store, PID, dry_run=True)
    assert out["dryRun"] is True
    plan = out["plan"]
    assert len(plan["views"]) == 6 and plan["tagSets"] == [LEGACY_TAG_SET]
    assert plan["scope"] == {"rfi": legacy_scope()}
    assert out["freshDecisions"] == 1
    json.dumps(out, default=str)
    assert store.list_views(PID, "rfi", None) == []
    assert store.get_settings_doc(PID, "tag_sets:rfi")["value"] is None
    assert store.get_view_decisions(PID, "inc-3") == {}
    assert store.get_last_seen(PID, "oid-1", "inc-3") is None


def test_migrate_fresh_vs_stale_decisions(store):
    fresh, stale, tomb = rfi_id("05887"), rfi_id("05891"), rfi_id("05819")
    put_decision(store, fresh, 3, "accepted", legacy_sig(store, fresh), version=4)
    put_decision(store, stale, 3, "rejected", "an-old-signature")
    put_decision(store, tomb, 3, None, legacy_sig(store, tomb), version=3)
    out = conditions_cli.migrate_legacy(store, PID)
    assert (out["freshDecisions"], out["staleDecisions"]) == (2, 1)
    got = store.get_view_decisions(PID, "inc-3")
    assert got[fresh].signature is not None and got[fresh].version == 4
    assert got[fresh].decision == "accepted" and got[fresh].decided_at == T0
    assert got[fresh].decided_by == BY
    assert got[stale].signature is None and got[stale].decision == "rejected"
    assert got[tomb].decision is None and got[tomb].signature is not None


def test_migrate_audits_each_bulk_decision_copy(store):
    """One audit row per view's bulk decision copy: from (legacy increment), to (view), count;
    a `--replace` run says so (the view's earlier decisions were dropped)."""
    a, b = rfi_id("05887"), rfi_id("05891")
    put_decision(store, a, 3, "accepted", legacy_sig(store, a))
    put_decision(store, b, 3, "rejected", "an-old-signature")
    conditions_cli.migrate_legacy(store, PID, by="me@nyase.com")
    rows = [r for r in store.list_audit(PID, 500) if r["action"] == "view_decisions_copied"]
    assert len(rows) == 6 and all(r["by"] == "me@nyase.com" for r in rows)
    got = {r["detail"]["to"]: r["detail"] for r in rows}
    assert got["inc-3"] == {"from": "INC 3", "to": "inc-3", "count": 2, "replaced": False}
    assert got["inc-1"] == {"from": "INC 1", "to": "inc-1", "count": 0, "replaced": False}
    conditions_cli.migrate_legacy(store, PID, replace=True)
    rows = [r for r in store.list_audit(PID, 500) if r["action"] == "view_decisions_copied"]
    assert len(rows) == 12
    assert {r["detail"]["replaced"] for r in rows[:6]} == {True}  # newest first
    # a dry run copies nothing and audits nothing
    conditions_cli.migrate_legacy(store, PID, replace=True, dry_run=True)
    assert len([r for r in store.list_audit(PID, 500)
                if r["action"] == "view_decisions_copied"]) == 12


def test_migrate_copies_visits(store):
    store.set_last_seen(PID, "oid-1", "INC 3", T0)
    out = conditions_cli.migrate_legacy(store, PID)
    assert out["visits"] >= 1
    assert store.get_last_seen(PID, "oid-1", "inc-3") == T0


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


def test_mode_requires_confirm(cli, capsys):
    assert conditions_cli.main(["mode", "--project", PID, "shadow"]) == 0
    assert cli.get_project(PID)["conditions_mode"] == "legacy"
    assert "checks" in capsys.readouterr().out
    assert conditions_cli.main(["mode", "--project", PID, "shadow", "--confirm"]) == 0
    assert cli.get_project(PID)["conditions_mode"] == "shadow"
    assert any(a["action"] == "conditions_mode_set" for a in cli.list_audit(PID))


def test_cli_unknown_project_exit_2(cli):
    for argv in (["migrate-legacy", "--project", "nope"], ["received-check", "--project", "nope"],
                 ["mode", "--project", "nope", "shadow", "--confirm"]):
        assert conditions_cli.main(argv) == 2


def test_cli_migrate_writes_out_file(cli, tmp_path):
    out = tmp_path / "c.json"
    assert conditions_cli.main(["migrate-legacy", "--project", PID, "--out", str(out)]) == 0
    assert json.loads(out.read_text())["views"] == 6


def test_replace_refused_outside_legacy_mode(cli):
    conditions_cli.migrate_legacy(cli, PID)
    cli.set_conditions_mode(PID, "conditions", "x")
    with pytest.raises(ValueError, match="mode_not_legacy"):
        conditions_cli.migrate_legacy(cli, PID, replace=True)
    assert len(cli.list_views(PID, "rfi", None)) == 6
    assert conditions_cli.main(["migrate-legacy", "--project", PID, "--replace"]) == 2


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

def test_partly_written_migration_recovers_with_replace(store, monkeypatch):
    rid = rfi_id("05887")
    put_decision(store, rid, 3, "accepted", legacy_sig(store, rid))
    real, made = store.create_view, []

    def create_then_fail(*a, **kw):
        if len(made) == 3:
            raise RuntimeError("connection lost")
        made.append(1)
        return real(*a, **kw)

    monkeypatch.setattr(store, "create_view", create_then_fail)
    with pytest.raises(RuntimeError):
        conditions_cli.migrate_legacy(store, PID)
    assert len(store.list_views(PID, "rfi", None)) == 3  # views were written, then it stopped
    monkeypatch.setattr(store, "create_view", real)
    with pytest.raises(ValueError, match="views_exist"):
        conditions_cli.migrate_legacy(store, PID)
    out = conditions_cli.migrate_legacy(store, PID, replace=True)  # still legacy mode
    assert out["views"] == 6 and out["dryRun"] is False
    assert sorted(v["id"] for v in store.list_views(PID, "rfi", None)) == [
        f"inc-{n}" for n in range(1, 7)]
    assert store.get_view_decisions(PID, "inc-3")[rid].decision == "accepted"
    assert store.get_project(PID)["conditions_mode"] == "legacy"


def test_migrate_leaves_legacy_decisions_and_visits_unchanged(store):
    fresh, stale = rfi_id("05887"), rfi_id("05891")
    put_decision(store, fresh, 3, "accepted", legacy_sig(store, fresh), version=4)
    put_decision(store, stale, 2, "rejected", "an-old-signature")
    store.set_last_seen(PID, "oid-1", "INC 3", T0)
    store.set_last_seen(PID, "oid-2", "INC 5", T0)
    decisions = {n: store.get_decisions(PID, n) for n in range(1, 7)}
    visits = {k: v for k, v in store._visits.items() if not k[2].startswith("inc-")}
    conditions_cli.migrate_legacy(store, PID)
    conditions_cli.migrate_legacy(store, PID, replace=True)
    assert {n: store.get_decisions(PID, n) for n in range(1, 7)} == decisions
    assert {k: v for k, v in store._visits.items() if not k[2].startswith("inc-")} == visits


def test_cli_other_key_errors_are_not_unknown_project(cli, monkeypatch, capsys):
    def boom(*a, **kw):
        raise KeyError("some_internal_key")

    monkeypatch.setattr(conditions_cli, "migrate_legacy", boom)
    with pytest.raises(KeyError):
        conditions_cli.main(["migrate-legacy", "--project", PID])
    assert "unknown project" not in capsys.readouterr().err


# ---------------------------------------------------------------- rules (R7)

def conditions_store(store):
    conditions_cli.migrate_legacy(store, PID)
    store.set_conditions_mode(PID, "conditions", "test")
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
    conditions_cli.migrate_legacy(cli, PID)  # still legacy mode
    assert run_cli("switch", "--from", str(tpl), "--confirm") == 2
    cli.set_conditions_mode(PID, "conditions", "test")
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


# ---------------------------------------------------------------- inc-rule

def _multi_rfi(ident, title, incs):
    """Real-shaped: title tag + the multi-select Increment field (option ids), open, NYA's."""
    return fx.make_rfi(customIdentifier=ident, title=title,
                       customAttributes=[fx.increment_attr(incs)],
                       assignedTo=[{"id": ME, "type": "user"}])


def ucsf_like(store):
    """Conditions mode with the INC views on the rule migrate-legacy wrote before the change."""
    store.upsert_detail_rows(PID, [
        _multi_rfi("05461", "INC 3 - Seq 12 - Slab edge", [3, 4]),
        _multi_rfi("05221", "INC3-Level 2 embeds", [3, 5]),
        _multi_rfi("05999", "INC 3 - Door frames", [4, 5]),  # mismatch: stays a doubt
        _multi_rfi("05300", "INC 3 - Curb", [3, 4]),          # decided in INC 4
    ])
    conditions_cli.migrate_legacy(store, PID)
    for n in range(1, 7):
        view = store.get_view_def(PID, f"inc-{n}")
        store.update_view(PID, f"inc-{n}", {"base_filter": L.legacy_base_filter_v1(n, fx.INCREMENT_ATTR)},
                          view["version"], "migrate-legacy")
    store.set_conditions_mode(PID, "conditions", "test")
    cp.apply_rules(store, PID, rederive_limit=None)
    rid = next(r.data["id"] for r in store.view_rows(PID, None)
               if r.data["customIdentifier"] == "05300")
    sig = compile_base(L.legacy_base_filter_v1(4, fx.INCREMENT_ATTR), cp.context(store, PID)).signature(
        store.get_rfi(PID, rid).data)
    store.replace_view_decisions(PID, "inc-4", [ViewDecision(
        rid, "inc-4", "rejected", sig, 1, T0, BY)])
    return store


def test_inc_rule_dry_run_lists_moves_and_writes_nothing(store):
    ucsf_like(store)
    before = {v["id"]: v["version"] for v in store.list_all_views(PID, "rfi")}
    code, out = conditions_cli.inc_rule(store, PID)
    assert code == 0 and out["changed"] is False
    assert {v["id"]: v["version"] for v in store.list_all_views(PID, "rfi")} == before
    assert out["views"]["INC 4"]["moves"] == {"review -> include": ["RFI 05461"]}
    assert out["views"]["INC 4"]["decidedUnchanged"] == ["RFI 05300"]
    assert out["views"]["INC 5"]["moves"] == {"review -> include": ["RFI 05221"]}
    assert out["views"]["INC 3"]["moves"] == {}
    assert out["reviewToIncluded"] == 2
    assert all(v["rule"] == "previous" for v in out["views"].values())
    text = json.dumps(out)
    assert "05999" not in text  # the mismatch does not move
    assert not any(r.data["id"] in text for r in store.view_rows(PID, None))  # numbers, never ids


def test_inc_rule_confirm_updates_audited_idempotent_and_keeps_decisions(store):
    ucsf_like(store)
    decisions = store.get_view_decisions(PID, "inc-4")
    code, out = conditions_cli.inc_rule(store, PID, confirm=True, by="op@nyase.com")
    assert code == 0 and out["changed"] is True
    for n in range(1, 7):
        assert store.get_view_def(PID, f"inc-{n}")["base_filter"] == L.legacy_base_filter(n, fx.INCREMENT_ATTR)
    audits = [a for a in store.list_audit(PID) if a["by"] == "op@nyase.com"]
    assert len(audits) == 6 and {a["action"] for a in audits} == {"view_updated"}
    assert store.get_view_decisions(PID, "inc-4") == decisions
    ctx = cp.context(store, PID)
    rid, d = next(iter(decisions.items()))
    new = compile_base(L.legacy_base_filter(4, fx.INCREMENT_ATTR), ctx)
    assert new.signature(store.get_rfi(PID, rid).data) == d.signature  # still fresh
    n_audit = len(store.list_audit(PID, limit=10_000))
    code, again = conditions_cli.inc_rule(store, PID, confirm=True)
    assert code == 0 and again["changed"] is False
    assert all(v == {"rule": "current"} for v in again["views"].values())
    assert len(store.list_audit(PID, limit=10_000)) == n_audit


def test_inc_rule_refuses_a_hand_edited_view(cli, capsys):
    ucsf_like(cli)
    view = cli.get_view_def(PID, "inc-2")
    edited = L.legacy_base_filter_v1(2, fx.INCREMENT_ATTR)
    edited["review"] = None
    cli.update_view(PID, "inc-2", {"base_filter": edited}, view["version"], "someone")
    versions = {v["id"]: v["version"] for v in cli.list_all_views(PID, "rfi")}
    assert conditions_cli.main(["inc-rule", "--project", PID, "--confirm"]) == 2
    assert "INC 2" in capsys.readouterr().err
    assert {v["id"]: v["version"] for v in cli.list_all_views(PID, "rfi")} == versions


def test_inc_rule_view_edited_after_preflight_writes_nothing(store, monkeypatch):
    """INC 2 hand-edited between the check and the write: no view is migrated (all or
    nothing), so a rerun sees the same state and refuses the customised view."""
    ucsf_like(store)
    real = store.update_views

    def edit_inc2_first(pid, updates, by):
        view = store.get_view_def(PID, "inc-2")
        edited = L.legacy_base_filter_v1(2, fx.INCREMENT_ATTR)
        edited["review"] = None
        store.update_view(PID, "inc-2", {"base_filter": edited}, view["version"], "someone")
        return real(pid, updates, by)
    monkeypatch.setattr(store, "update_views", edit_inc2_first)
    n_audit = len(store.list_audit(PID, limit=10_000))
    code, out = conditions_cli.inc_rule(store, PID, confirm=True, by="op@nyase.com")
    assert code == 1 and out["error"] == "view_changed" and out["changed"] is False
    assert "INC 2" in out["note"]
    for n in (1, 3, 4, 5, 6):
        assert store.get_view_def(PID, f"inc-{n}")["base_filter"] == L.legacy_base_filter_v1(n, fx.INCREMENT_ATTR)
    assert not any(a["by"] == "op@nyase.com" for a in store.list_audit(PID, limit=10_000))
    assert len(store.list_audit(PID, limit=10_000)) == n_audit + 1  # only the hand edit
    assert not any(v.get("updated") for v in out["views"].values())


def test_inc_rule_without_views(store):
    code, out = conditions_cli.inc_rule(store, PID)
    assert code == 0 and out["changed"] is False and out["views"] == {}


def test_inc_rule_cli_prints_json(cli, capsys):
    ucsf_like(cli)
    assert conditions_cli.main(["inc-rule", "--project", PID]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["reviewToIncluded"] == 2 and out["changed"] is False


def test_inc_rule_preview_reads_each_store_method_once(store, monkeypatch):
    """The preview names moving RFIs from the rows it already read (no read per RFI); every
    read runs once. `--confirm` still writes through the real store with the read versions."""
    ucsf_like(store)
    calls: list[tuple] = []
    for name in ("get_project", "list_all_views", "view_rows", "get_view_decisions",
                 "get_rfi", "get_rfis", "get_config", "get_settings_doc", "list_rfis"):
        real = getattr(store, name)

        def counted(*a, _name=name, _real=real, **kw):
            calls.append((_name, repr(a), repr(sorted(kw.items()))))
            return _real(*a, **kw)
        monkeypatch.setattr(store, name, counted)
    code, out = conditions_cli.inc_rule(store, PID)
    assert code == 0 and out["reviewToIncluded"] == 2
    assert not [c for c in calls if c[0] == "get_rfi"]
    assert len(calls) == len(set(calls)), sorted(c for c in calls if calls.count(c) > 1)


def test_migrate_and_inc_rule_refuse_without_an_increment_field(cli, monkeypatch, capsys):
    """The INC rules need the Increment field's key, found by name in the project's catalog:
    no field named "Increment" (here: the catalog source with an unnamed catalog) -> refused
    (exit 2), nothing written."""
    ucsf_like(cli)
    versions = {v["id"]: v["version"] for v in cli.list_all_views(PID, "rfi")}
    monkeypatch.setenv("FIELD_CATALOG_SOURCE", "catalog")
    assert conditions_cli.main(["inc-rule", "--project", PID, "--confirm"]) == 2
    assert 'no field named "Increment"' in capsys.readouterr().err
    cli.set_conditions_mode(PID, "legacy", "test")
    assert conditions_cli.main(["migrate-legacy", "--project", PID, "--replace"]) == 2
    assert 'no field named "Increment"' in capsys.readouterr().err
    assert {v["id"]: v["version"] for v in cli.list_all_views(PID, "rfi")} == versions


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
    ucsf_like(store)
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
