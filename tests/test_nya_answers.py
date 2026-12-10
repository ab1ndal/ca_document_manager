"""D5: responses by NYA people count as NYA's answer only with `answersByPeople` on (off by
default: the connected account alone, today's rule)."""
from datetime import datetime, timezone

from backend import inc3_log, nya_parties
from backend.rfi_rules import answer_ids, answered_as_reviewer

CONN = "CONN1"
DOC = {"v": 1, "picks": [{"kind": "user", "id": "U2"}]}
SINCE = datetime(2026, 1, 1, tzinfo=timezone.utc)
DATA = {"assignedTo": [{"id": "OTHER", "type": "user"}],
        "responses": [{"createdBy": "U2", "createdAt": "2026-02-01T00:00:00Z"}]}


def test_answer_ids_shapes():
    assert answer_ids(None) == frozenset()
    assert answer_ids("A") == frozenset({"A"})
    assert answer_ids(["A", "", "B"]) == frozenset({"A", "B"})


def test_off_by_default_keeps_the_account_alone():
    nya = nya_parties.resolve(DOC, {}, CONN)
    assert nya.answers is False
    assert nya_parties.answerers(nya, CONN) == CONN
    assert nya_parties.answerers(None, CONN) == CONN
    assert not answered_as_reviewer(DATA, nya_parties.answerers(nya, CONN), SINCE)
    assert inc3_log.first_response_at(DATA, SINCE, nya_parties.answerers(nya, CONN)) is None


def test_on_counts_nya_people():
    nya = nya_parties.resolve({**DOC, "answersByPeople": True}, {}, CONN)
    ids = nya_parties.answerers(nya, CONN)
    assert ids == frozenset({CONN, "U2"})
    assert answered_as_reviewer(DATA, ids, SINCE)
    assert inc3_log.first_response_at(DATA, SINCE, ids) is not None


def test_nya_person_assignee_is_not_a_reviewer_answer():
    nya = nya_parties.resolve({**DOC, "answersByPeople": True}, {}, CONN)
    data = {**DATA, "assignedTo": [{"id": "U2", "type": "user"}]}
    assert not answered_as_reviewer(data, nya_parties.answerers(nya, CONN), SINCE)


def test_hash_moves_only_when_switched_on():
    off = nya_parties.resolve(DOC, {}, CONN)
    on = nya_parties.resolve({**DOC, "answersByPeople": True}, {}, CONN)
    assert off.hash() == nya_parties.resolve(dict(DOC), {}, CONN).hash()
    assert on.hash() != off.hash()
    assert "answersByPeople" not in nya_parties.check_doc(DOC)


def test_store_answerers_reads_the_saved_doc():
    from tests.fakes import InMemoryStore

    store = InMemoryStore()
    pid = "p1"
    store.ensure_project(pid) if hasattr(store, "ensure_project") else None
    assert nya_parties.store_answerers(store, pid, CONN) == CONN
