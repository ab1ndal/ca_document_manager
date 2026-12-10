"""`backend.nya_parties`: "What counts as NYA" (plan 2026-12-09-shared-nya-parties, Task 1)."""
from __future__ import annotations

from datetime import date

import pytest

from backend import nya_parties as npm
from backend.nya_parties import BadDoc, check_doc, resolve

CONN = "CONNUSER01"
NYA_CO = "273700666"


def doc(picks=(), added=(), removed=(), names=None):
    return {"v": 1, "picks": list(picks),
            "people": {"added": list(added), "removed": list(removed)},
            "names": names or {}}


def company(cid=NYA_CO, members=True):
    return {"kind": "company", "id": cid, "members": members}


def test_company_members_fold_and_connection_always_in():
    companies = {"U1": "NYA", "U2": "  nya ", "U3": "HDR", CONN: "NYA"}
    got = resolve(doc([company()], names={f"company:{NYA_CO}": "NYA"}), companies, CONN)
    assert got.connection == CONN
    assert set(got.users) == {"U1", "U2"}  # the connection is never a member entry
    assert got.groups == {("company", NYA_CO)}
    assert ("user", CONN) in got.parties(date(2026, 12, 9))
    assert got.how["U1"] == f"company:{NYA_CO}"


def test_members_off_and_unnamed_company_have_no_people():
    companies = {"U1": "NYA"}
    assert resolve(doc([company(members=False)], names={f"company:{NYA_CO}": "NYA"}),
                   companies, CONN).users == {}
    assert resolve(doc([company()]), companies, CONN).users == {}  # no name: nobody folds
    # a lookup name counts like the doc's own
    got = resolve(doc([company()]), companies, CONN, names={f"company:{NYA_CO}": "nya"})
    assert set(got.users) == {"U1"}


def test_added_removed_and_until():
    d = doc([company()], added=["U9"],
            removed=[{"id": "U1", "at": "2026-12-20"}, {"id": "U9", "at": "2026-12-01"}],
            names={f"company:{NYA_CO}": "NYA"})
    got = resolve(d, {"U1": "NYA"}, CONN)
    assert got.users == {"U1": date(2026, 12, 20), "U9": date(2026, 12, 1)}
    assert got.how["U9"] == "added"
    assert got.active_users(date(2026, 12, 20)) == {"U1"}
    assert got.active_users(date(2026, 12, 21)) == frozenset()
    assert ("user", "U1") not in got.parties(date(2026, 12, 21))


def test_known_member_who_left_counts_until_their_day():
    known = {"U5": {"found": "2026-11-01", "how": f"company:{NYA_CO}", "left": "2026-12-05"}}
    got = resolve(doc([company()], names={f"company:{NYA_CO}": "NYA"}), {"U5": "Other Co"},
                  CONN, known=known)
    assert got.users == {"U5": date(2026, 12, 5)}


def test_hash_moves_with_members_and_is_stable():
    d = doc([company()], names={f"company:{NYA_CO}": "NYA"})
    a = resolve(d, {"U1": "NYA"}, CONN)
    assert a.hash() == resolve(d, {"U1": "NYA", "U7": "HDR"}, CONN).hash()
    assert a.hash() != resolve(d, {"U1": "NYA", "U2": "NYA"}, CONN).hash()


@pytest.mark.parametrize("bad", [
    None, [], {"v": 2}, {"picks": "x"}, {"picks": [{"kind": "team", "id": "1"}]},
    {"picks": [{"kind": "company", "id": ""}]}, {"picks": [{"kind": "user", "id": 5}]},
    {"people": {"added": [""]}}, {"people": {"removed": [{"id": "U1"}]}},
    {"picks": [{"kind": "company", "id": "1", "members": "yes"}]},
    {"picks": [{"kind": "role", "id": str(i)} for i in range(npm.MAX_PICKS + 1)]},
    {"people": {"added": [f"U{i}" for i in range(npm.MAX_PEOPLE + 1)]}},
])
def test_bad_docs(bad):
    with pytest.raises(BadDoc):
        check_doc(bad)


def test_check_doc_normalises():
    got = check_doc({"picks": [{"kind": "role", "id": "R"}, company(), company()],
                     "people": {"added": ["B", "A", "A"]}})
    assert got["picks"] == [company(), {"kind": "role", "id": "R"}]
    assert got["people"] == {"added": ["A", "B"], "removed": []}


def test_typed_matching_never_collides():
    got = resolve(doc([company()], added=["ABCDEF123"]), {}, CONN)
    day = date(2026, 12, 9)
    assert got.matches([{"id": NYA_CO, "type": "company"}], day, nested=False)
    assert not got.matches([{"id": NYA_CO, "type": "role"}], day, nested=False)
    assert not got.matches([{"id": NYA_CO, "type": "user"}], day, nested=False)
    assert not got.matches([{"id": NYA_CO}], day, nested=False)  # untyped: users only
    assert not got.matches(f"X{NYA_CO}9", day, nested=True)  # company ids never in text
    assert not got.matches([{"id": f"1{NYA_CO}", "type": "company"}], day, nested=False)
    assert got.matches([{"oxygenId": "ABCDEF123"}], day, nested=False)
    assert not got.matches([{"id": "ABCDEF123", "type": "company"}], day, nested=False)
    assert got.matches("assigned to ABCDEF123", day, nested=True)  # users: as _mentions
    assert not got.matches("assigned to ABCDEF123", day, nested=False)
    assert got.matches({"x": {"y": [{"id": NYA_CO, "type": "company"}]}}, day, nested=True)
    assert not got.matches({"x": {"id": NYA_CO, "type": "company"}}, day, nested=False)


def test_uses_nya_ref():
    assert npm.uses_nya_ref({"any": [{"values": [{"ref": "nya"}]}]})
    assert not npm.uses_nya_ref({"any": [{"values": [{"ref": "connection"}]}]})


def test_load_absent_doc_is_none(memory_store):
    from tests.test_nya_parties_store import seed
    seed(memory_store)
    assert npm.load(memory_store, "p1") is None
