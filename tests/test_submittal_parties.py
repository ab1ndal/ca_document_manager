"""`backend.submittal_parties` (plan Task 6): NYA's submittal parties and the picker options
from the store only (never a source)."""
from __future__ import annotations

import pytest

from backend import submittal_parties as sp
from backend import sync_submittals as ss
from backend.sources.submittals import SubmittalLookups
from tests.test_sync_submittals import (BY, NYA_U, OTHER_U, PLAT, FakeSource, P, env, rec,
                                        sync)


@pytest.fixture(params=["memory_store", pytest.param("pg_store", marks=pytest.mark.db)])
def store(request):
    return request.getfixturevalue(request.param)


def test_stored_nya_parties_union(store):
    env(store)
    assert sp.stored_nya_parties(store, P) == frozenset()
    store.put_settings_doc(P, "nya_parties:submittal", [["company", "C1"]], 0, BY)
    assert sp.stored_nya_parties(store, P) == {("company", "C1")}  # no stored row: config
    store.set_kind_state(P, "submittal", account_parties=[("user", NYA_U)],
                         company_role_known=False)
    assert sp.stored_nya_parties(store, P) == {("company", "C1"), ("user", NYA_U)}
    assert sp.stored_company_role_known(store, P) is False
    # a setup value being saved replaces the stored config
    assert sp.stored_nya_parties(store, P, setup=[{"kind": "role", "id": "R1"}]) == {
        ("role", "R1"), ("user", NYA_U)}
    assert sp.setup_parties(store, P) == {("company", "C1")}
    assert sp.account_parties(store, P) == {("user", NYA_U)}


def test_party_hash_is_order_free():
    a = sp.party_hash({("user", "U"), ("company", "C")})
    assert a == sp.party_hash([("company", "C"), ("user", "U")])
    assert a != sp.party_hash({("user", "U")})


def test_party_options_from_synced_parties(store, clock):
    env(store)
    store.merge_people(P, {OTHER_U: "Olga Other", "u2": "Uma Two"}, "export")
    src = FakeSource([rec("1", ball=[("company", "C1"), ("user", OTHER_U)]),
                      rec("2", ball=[("company", "C2"), ("user", "u2")]),
                      rec("3", ball=[("company", "C1"), ("user", "u2")])])
    src.lk = SubmittalLookups()  # the Admin companies read refused (403): no names
    res = sync(src, store, clock)
    assert res["status"] == "warning" and "unnamed_companies:2" in res["warnings"]
    options, version = sp.party_options(store, P)
    companies = [o for o in options if o["key"][0] == "company"]
    assert [o["key"] for o in companies] == [("company", "C1"), ("company", "C2")]
    assert [o["name"] for o in companies] == ["Unnamed company 1", "Unnamed company 2"]
    c1 = companies[0]
    assert c1["seenWith"] == ["Olga Other", "Uma Two"]
    assert c1["examples"] == ["S-1", "S-3"]
    assert all(o["seenWith"] for o in companies)
    users = [o for o in options if o["key"][0] == "user"]
    assert {o["name"] for o in users} == {"Olga Other", "Uma Two"}
    assert all(":" not in o["name"] for o in options)
    assert sp.party_options(store, P)[1] == version  # stable
    src.records["4"] = rec("4", ball=[("company", "C3")])
    assert sync(src, store, clock)["status"] == "warning"
    assert sp.party_options(store, P)[1] != version  # a new company: a new version
    assert "parties" not in store.get_submittal_lookups(P)


def test_party_options_use_learned_names(memory_store, clock):
    store = memory_store
    env(store)
    store.merge_people(P, {"u1": "Ann", "u2": "Bob"}, "export",
                       companies={"u1": "HBW", "u2": "HBW"})
    src = FakeSource([rec("1", ball=[("company", "C7"), ("user", "u1")]),
                      rec("2", ball=[("company", "C7"), ("user", "u2")])])
    assert sync(src, store, clock)["status"] == "ok"
    options, _ = sp.party_options(store, P)
    assert {"key": ("company", "C7"), "name": "HBW", "seenWith": ["Ann", "Bob"],
            "examples": ["S-1", "S-2"]} in options


def test_party_options_never_call_a_source(memory_store, clock):
    store = memory_store
    env(store)
    src = FakeSource([rec("1", ball=[("company", "C9")])])
    assert sync(src, store, clock)["status"] == "warning"  # unnamed_companies:1
    calls = src.calls
    sp.party_options(store, P)
    sp.stored_nya_parties(store, P)
    assert src.calls == calls
    assert ss.KIND == sp.KIND
    assert PLAT


def test_party_options_version_moves_when_options_reorder(memory_store, clock):
    """A ref is `<index>.<version>`: a learned name that reorders the same parties must move
    the version, so an old ref never resolves to another party."""
    store = memory_store
    env(store)
    store.merge_people(P, {"u1": "Ann"}, "export")
    src = FakeSource([rec("1", ball=[("user", "u1"), ("user", "u2")])])
    sync(src, store, clock)
    options, version = sp.party_options(store, P)
    users = [o["key"] for o in options if o["key"][0] == "user"]
    assert users == [("user", "u1"), ("user", "u2")]  # Ann, Unnamed person 1
    store.merge_people(P, {"u2": "Aaron"}, "export")
    options2, version2 = sp.party_options(store, P)
    assert [o["key"] for o in options2 if o["key"][0] == "user"] == [
        ("user", "u2"), ("user", "u1")]
    assert version2 != version
