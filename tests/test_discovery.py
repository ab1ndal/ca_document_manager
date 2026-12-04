"""Task 7: the sync discovery accumulator and the stored-RFI rescan."""
from __future__ import annotations

import threading

from backend.discovery import Discovery, rescan
from tests import fixtures as fx
from tests.fakes import InMemoryStore

PID = fx.PROJECT_ID
TEXT_ATTR = "0b3f3c55-1111-4a5e-9a59-6a0f3e1c0001"
OPT_A = "0b3f3c55-2222-4a5e-9a59-6a0f3e1c0002"
OPT_B = "0b3f3c55-3333-4a5e-9a59-6a0f3e1c0003"


def rfi_with(*attrs) -> dict:
    return {"id": "r", "customAttributes": list(attrs)}


def test_discovery_merges_across_rfis_threadsafe():
    d = Discovery()
    rfis = ([rfi_with({"id": fx.INCREMENT_ATTR, "values": [OPT_A]})] * 200
            + [rfi_with({"id": fx.INCREMENT_ATTR, "values": [OPT_B], "name": "Increment"},
                        {"id": TEXT_ATTR, "values": ["free text"]})] * 200)
    threads = [threading.Thread(target=d.add_all, args=(rfis[i::4],)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    out = d.result()
    assert set(out) == {fx.INCREMENT_ATTR, TEXT_ATTR}
    assert out[fx.INCREMENT_ATTR].options == {OPT_A, OPT_B}
    assert out[fx.INCREMENT_ATTR].kinds == {"options"}
    assert out[fx.INCREMENT_ATTR].name == "Increment"
    assert out[TEXT_ATTR].kinds == {"text"} and out[TEXT_ATTR].options == set()


def test_discovery_result_is_a_copy():
    d = Discovery()
    d.add(rfi_with({"id": fx.INCREMENT_ATTR, "values": [OPT_A]}))
    first = d.result()
    first[fx.INCREMENT_ATTR].options.add("mutated")
    d.add(rfi_with({"id": fx.INCREMENT_ATTR, "values": [OPT_B]}))
    assert d.result()[fx.INCREMENT_ATTR].options == {OPT_A, OPT_B}


def test_discovery_skips_bad_rfi(caplog):
    d = Discovery()
    d.add(None)  # not a dict
    d.add({"id": "x", "customAttributes": "not-a-list"})
    d.add(rfi_with({"id": fx.INCREMENT_ATTR, "values": [OPT_A]}))
    assert set(d.result()) == {fx.INCREMENT_ATTR}


def test_rescan_records_every_stored_rfi(clock):
    store = InMemoryStore(now=clock)
    store.create_project(PID, "Project", "acc", "a@nya.com")
    store.upsert_search_rows(PID, [fx.make_rfi(customAttributes=[fx.increment_attr(3)])])
    n = rescan(store, PID, clock())
    assert n == 2  # the field and its one option
    cat = store.get_catalog(PID, "rfi")
    assert [f["field_key"] for f in cat["fields"]] == [fx.INCREMENT_ATTR]
    assert [o["option_id"] for o in cat["options"]] == [fx.INCREMENT_OPTIONS[3]]
