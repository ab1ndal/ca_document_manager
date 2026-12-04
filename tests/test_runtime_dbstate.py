import logging

from backend import runtime


def _state(monkeypatch, outcomes):
    calls = []

    def migrate(pool):
        calls.append(pool)
        result = outcomes[len(calls) - 1]
        if isinstance(result, Exception):
            raise result

    monkeypatch.setattr(runtime.db, "migrate", migrate)
    return runtime.DbState(object(), sleep=lambda s: None), calls


def test_retried_attempt_is_a_warning_not_an_error(monkeypatch, caplog):
    """A cold start often misses the first connection; a retry that then succeeds is no ERROR."""
    state, calls = _state(monkeypatch, [TimeoutError("couldn't get a connection after 10.00 sec"), None])
    with caplog.at_level(logging.INFO, logger="backend.runtime"):
        state.migrate_at_startup()
    assert state.ready and len(calls) == 2
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert warnings == ["migrate attempt 1/3 failed (retrying in 2 s): couldn't get a connection after 10.00 sec"]


def test_last_failed_attempt_is_an_error(monkeypatch, caplog):
    errs = [TimeoutError("down")] * runtime.MIGRATE_ATTEMPTS
    state, _ = _state(monkeypatch, errs)
    with caplog.at_level(logging.INFO, logger="backend.runtime"):
        state.migrate_at_startup()
    assert not state.ready
    levels = [(r.levelno, r.getMessage()) for r in caplog.records]
    assert [m for lv, m in levels if lv == logging.WARNING] == [
        "migrate attempt 1/3 failed (retrying in 2 s): down",
        "migrate attempt 2/3 failed (retrying in 4 s): down",
    ]
    assert [m for lv, m in levels if lv == logging.ERROR] == [
        "migrate attempt 3/3 failed: down",
        "starting without migrations; will retry in the background",
    ]
