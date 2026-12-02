"""conditions_cli: migrate-legacy / received-check / mode (in-memory store; never the real DB)."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from backend import classify, conditions_cli
from backend.activity import received_at as legacy_received_at
from backend.conditions_legacy import LEGACY_TAG_SET, legacy_received, legacy_scope
from backend.fields import increment_options
from backend.store import Decision, ViewDecision
from tests import fixtures as fx
from tests.fakes import FakeAcc, InMemoryStore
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
        classify.collect_evidence(data, fx.RFI_TYPES, increment_options()))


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
        "customIdentifier", "title", "question", "createdAt", "dueDate", "status"]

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
