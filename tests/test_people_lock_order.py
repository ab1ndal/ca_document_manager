"""Lock order of Person saves against firm people writes (Postgres only; PG_TEST_DB, no -n).

A Person save locks the firm rows of its staff before their directory rows, the order every
firm people write uses (`_lock_people` -> firm rows -> directory rows), so a save never waits in
a cycle with a firm initials change (which updates the person's directory rows while holding
their firm row). Fixture people are invented."""
from __future__ import annotations

import threading

from tests.test_store_contract import IC_BY, P, _person_setup, _team_set


def test_person_save_waits_for_a_firm_write_without_deadlock(pg_store):
    store = pg_store
    engr, _es, _jane = _person_setup(store)
    firm = store.add_firm_person_manual(email="esme.stone@nya.com", name="Esme Stone",
                                        initials="EQ", by=IC_BY)
    store.assign_firm_person(P, firm["id"], "staff", by=IC_BY)
    staff = next(p["id"] for p in store.list_directory(P) if p.get("firmPersonId") == firm["id"])
    result: dict = {}
    with store._pool.connection() as other:
        with other.transaction():
            # a firm write in flight: the firm row first (as set_firm_person holds it) ...
            other.execute("SELECT 1 FROM firm_people WHERE id = %s FOR UPDATE", (firm["id"],))

            def save():
                try:
                    result["cell"] = _team_set(store, engr, "r1", [staff])
                except Exception as e:  # noqa: BLE001 - reported below
                    result["error"] = e

            t = threading.Thread(target=save)
            t.start()
            t.join(1.5)  # the save waits on the firm row, holding no directory row lock
            assert t.is_alive() and not result
            # ... then its directory rows: with the old order (directory rows first) the save
            # held a share lock here and Postgres aborted one side as a deadlock
            other.execute("SET LOCAL lock_timeout = '5s'")
            other.execute("UPDATE directory_people SET version = version WHERE project_id = %s"
                          " AND id = %s", (P, staff))
        t.join(10)
    assert "error" not in result, result.get("error")
    assert result["cell"]["value"] == [staff]
