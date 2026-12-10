"""`python -m backend.rounds_cli backfill` (review rounds plan, Task 6): DB only, dry run by
default, batches under the sync lock, idempotent, audited, late NYA values listed by label."""
from __future__ import annotations

import pytest

from backend import rfi_rounds, rounds_cli
from backend.conditions import project as cp
from tests import fixtures as fx
from tests.test_app import P, make
from tests.test_app_conditions import conditions
from tests.test_rfi_rounds_routes import RID, _ALL, _response, _rfi, _status


def _logged(clock):
    """An RFI answered, reopened and answered again, seen by the sync only once (no observed
    reopen); its activity log shows the reopen."""
    env = conditions(make(clock, views=False, rfis=[*fx.real_rfis(), _rfi("open", [])]))
    cp.apply_rules(env.store, P, rederive_limit=None)
    received = clock()
    first = _response(1, answered := clock.advance(days=2), "NMA required")
    reopened = clock.advance(days=13)
    second = _response(2, clock.advance(hours=3), "No NMA required")
    env.store.upsert_detail_rows(P, [_rfi("answered", [first, second])], scope=_ALL)
    env.store.set_activity_log(P, {RID: ("sig", received, [
        _status(received, "submitted", "open"), _status(answered, "open", "answered"),
        _status(reopened, "answered", "open"), _status(clock(), "open", "answered")])})
    return env, reopened


def test_dry_run_writes_nothing_then_confirm_writes_once(clock):
    env, reopened = _logged(clock)
    assert env.store.get_rfi(P, RID).rounds == ()
    code, out = rounds_cli.backfill(env.store, P, sleep=lambda s: None, now=clock)
    assert code == 0 and out["rfisWithRounds"] == 1 and out["roundsToWrite"] == 2
    assert env.store.get_rfi(P, RID).rounds == ()
    code, out = rounds_cli.backfill(env.store, P, confirm=True, by="pm@nya.com",
                                    sleep=lambda s: None, now=clock)
    assert code == 0 and out["roundsWritten"] == 2 and out["roundsAdded"] == 2
    got = env.store.get_rfi(P, RID).rounds
    assert [(r.round_no, r.started_at, r.start_source) for r in got] == [
        (1, None, "first"), (2, reopened, "log")]
    audits = [a for a in env.store.list_audit(P) if a["action"] == "rfi_rounds_backfilled"]
    assert audits and audits[0]["detail"]["written"] == 2
    code, out = rounds_cli.backfill(env.store, P, confirm=True, sleep=lambda s: None,
                                    now=clock)
    assert code == 0 and out["roundsWritten"] == 0  # idempotent


def test_batches_yield_between_and_lock_never_free_exits_1(clock, monkeypatch):
    env, _ = _logged(clock)
    env.store.set_activity_log(P, {fx.RFI_05887["id"]: ("s", None, [])})  # a second batch
    sleeps = []
    code, _ = rounds_cli.backfill(env.store, P, confirm=True, batch=1, yield_seconds=5,
                                  sleep=sleeps.append, now=clock)
    assert code == 0 and 5 in sleeps

    from contextlib import contextmanager

    import backend.sync as sync_mod

    @contextmanager
    def never(*a, **k):
        yield None
    monkeypatch.setattr(sync_mod, "waiting_sync_lock", never)
    code, out = rounds_cli.backfill(env.store, P, confirm=True, sleep=lambda s: None,
                                    now=clock)
    assert code == 1 and out["error"] == "sync_running"


def test_late_values_listed_by_label(clock):
    env, reopened = _logged(clock)
    rounds_cli.backfill(env.store, P, confirm=True, sleep=lambda s: None, now=clock)
    col, _ = env.store.create_internal_column(
        P, {"name": "Engr", "type": "text", "scope": "project"}, by="pm@nya.com")
    cid = col["id"]
    env.store.set_internal_value(P, column_id=cid, rfi_id=RID, value="AG", expected_version=None,
                                 by="pm@nya.com", by_name="PM", audit={})
    got = rounds_cli.late_values(env.store, P, [RID])
    assert [(x["rfi"], x["column"]) for x in got] == [("04487.1", "Engr")]
    assert rfi_rounds.SEP not in str(got) and RID not in str(got)


def test_unknown_project(clock):
    env, _ = _logged(clock)
    with pytest.raises(KeyError):
        rounds_cli.backfill(env.store, "nope", sleep=lambda s: None, now=clock)


def test_main_unknown_project_exit_2(monkeypatch, clock):
    env, _ = _logged(clock)
    monkeypatch.setattr(rounds_cli, "_store_from_env", lambda: (env.store, None))
    assert rounds_cli.main(["backfill", "--project", "nope"]) == 2
    assert rounds_cli.main(["backfill", "--project", P]) == 0

