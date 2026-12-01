"""Snapshot CLI: view snapshots exclude volatile data; compare reports id/flag diffs."""
from __future__ import annotations

import json

from backend import snapshot_cli
from backend.auth import User
from backend.views import ViewService
from tests import fixtures as fx
from tests.fakes import InMemoryStore

P = fx.PROJECT_ID
USER = User("snapshot", "snapshot@localhost", "Snapshot", True)


def make_service(memory_store, rfis=None):
    memory_store.replace_connection(P, "at", "rt", 3600, fx.NYA_USER_ID, "NYA")
    memory_store.set_config(P, "rfi_types", fx.RFI_TYPES)
    memory_store.upsert_detail_rows(P, fx.real_rfis() if rfis is None else rfis)
    return ViewService(memory_store, P)


def test_snapshot_excludes_volatile_fields(memory_store):
    snap = snapshot_cli.snapshot(make_service(memory_store), USER)
    assert snap["format"] == 2
    for view in snap["views"].values():
        assert set(view) == {"items", "review", "rejected", "flags", "counts"}
    inc3 = snap["views"]["INC 3"]
    assert set(inc3) == {"items", "review", "rejected", "flags", "counts"}
    assert inc3["items"] == sorted([fx.RFI_05891["id"], fx.RFI_05887["id"]])
    assert inc3["review"] == sorted([fx.RFI_05819["id"], fx.RFI_00928["id"]])
    assert inc3["rejected"] == []
    assert inc3["counts"] == {"items": 2, "review": 2, "rejected": 0}
    assert set(inc3["flags"]) == set(inc3["items"]) | set(inc3["review"])
    text = json.dumps(snap)
    for key in ("generatedAt", "durationMs", "sync", "warnings", "new", "updated"):
        assert f'"{key}"' not in text


def test_snapshot_uses_saved_search_term(memory_store):
    svc = make_service(memory_store)
    # a stale "Custom Search" entry (the retired view) is ignored, not an error
    memory_store.set_config(P, "increments", {"INC 3": {"searchTerm": "zzz-no-match"},
                                              "Custom Search": {"searchTerm": ""}})
    snap = snapshot_cli.snapshot(svc, USER)
    assert snap["views"]["INC 3"]["items"] == []
    assert snap["views"]["INC 3"]["review"] == []
    assert "Custom Search" not in snap["views"]


def write(tmp_path, name, data):
    p = tmp_path / name
    p.write_text(json.dumps(data), encoding="utf-8")
    return str(p)


def test_compare_identical_exit_0(memory_store, tmp_path, capsys):
    snap = snapshot_cli.snapshot(make_service(memory_store), USER)
    a, b = write(tmp_path, "a.json", snap), write(tmp_path, "b.json", snap)
    assert snapshot_cli.main(["compare", a, b]) == 0
    assert "identical" in capsys.readouterr().out


def test_compare_reports_added_and_removed_ids(memory_store, tmp_path, capsys):
    snap = snapshot_cli.snapshot(make_service(memory_store), USER)
    other = json.loads(json.dumps(snap))
    other["views"]["INC 3"]["items"].remove(fx.RFI_05887["id"])
    other["views"]["INC 3"]["items"].append("new-id")
    other["views"]["INC 3"]["flags"]["new-id"] = ["x"]
    a, b = write(tmp_path, "a.json", snap), write(tmp_path, "b.json", other)
    assert snapshot_cli.main(["compare", a, b]) == 1
    out = capsys.readouterr().out
    assert "INC 3" in out and "INC 1" not in out
    assert f"items: -{fx.RFI_05887['id']}" in out
    assert "items: +new-id" in out


def test_compare_reports_flag_differences(memory_store, tmp_path, capsys):
    snap = snapshot_cli.snapshot(make_service(memory_store), USER)
    other = json.loads(json.dumps(snap))
    rid = fx.RFI_05891["id"]
    other["views"]["INC 3"]["flags"][rid] = ["impacting_field"]
    a, b = write(tmp_path, "a.json", snap), write(tmp_path, "b.json", other)
    assert snapshot_cli.main(["compare", a, b]) == 1
    assert f"flags {rid}" in capsys.readouterr().out


def test_take_reads_the_given_project(memory_store, tmp_path, monkeypatch, capsys):
    make_service(memory_store)
    memory_store.create_project(P, "Test project", "acc", "admin@nya.com")
    monkeypatch.setattr(snapshot_cli, "_store_from_env", lambda: (memory_store, None))
    out = tmp_path / "snap.json"
    assert snapshot_cli.main(["take", "--project", P, "--out", str(out)]) == 0
    snap = json.loads(out.read_text(encoding="utf-8"))
    assert snap["format"] == 2
    assert snap["views"]["INC 3"]["counts"] == {"items": 2, "review": 2, "rejected": 0}
    out.unlink()
    assert snapshot_cli.main(["take", "--project", "other-1", "--out", str(out)]) == 2
    assert "not found" in capsys.readouterr().err and not out.exists()  # unknown project


UNKNOWN_OPTION = "11111111-2222-3333-4444-555555555555"
OTHER_ATTR = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


def test_snapshot_values_section_has_flattened_custom_cells(memory_store):
    rfis = fx.real_rfis()
    rid = rfis[1]["id"]  # 05891: INC 3 type, empty Increment
    rfis[1]["customAttributes"] = [fx.increment_attr(3),
                                   {"id": OTHER_ATTR, "values": [UNKNOWN_OPTION]}]
    snap = snapshot_cli.snapshot(make_service(memory_store, rfis), USER)
    values = snap["values"]
    assert set(values) == set(snap["views"])
    inc3 = values["INC 3"]
    listed = {i for b in ("items", "review", "rejected") for i in snap["views"]["INC 3"][b]}
    assert set(inc3) == listed  # every listed row, all buckets
    assert inc3[fx.RFI_05887["id"]] == {fx.INCREMENT_ATTR: "INC 3"}
    assert inc3[rid] == {fx.INCREMENT_ATTR: "INC 3", OTHER_ATTR: "Unlabelled option"}
    assert inc3[fx.RFI_00928["id"]] == {}  # no customAttributes at all
    assert UNKNOWN_OPTION not in json.dumps(values)


def as_format1(snap):
    return json.loads(json.dumps(snap["views"]))


def test_normalize_format1_and_format2():
    f1 = {"INC 1": {"items": []}}
    assert snapshot_cli.normalize(f1) == {"format": 2, "views": f1}
    f2 = {"format": 2, "views": f1, "values": {}}
    assert snapshot_cli.normalize(f2) == f2


def test_compare_reads_format1_against_format2(memory_store, tmp_path, capsys):
    snap = snapshot_cli.snapshot(make_service(memory_store), USER)
    a = write(tmp_path, "a.json", as_format1(snap))
    b = write(tmp_path, "b.json", {"format": 2, "views": snap["views"]})
    assert snapshot_cli.main(["compare", a, b]) == 0
    assert snapshot_cli.main(["compare", b, a]) == 0
    assert "identical" in capsys.readouterr().out
    other = as_format1(snap)
    other["INC 3"]["items"].append("new-id")
    c = write(tmp_path, "c.json", other)
    assert snapshot_cli.main(["compare", c, b]) == 1
    assert "items: -new-id" in capsys.readouterr().out


def test_compare_reports_values_change(memory_store, tmp_path, capsys):
    snap = snapshot_cli.snapshot(make_service(memory_store), USER)
    other = json.loads(json.dumps(snap))
    rid = fx.RFI_05887["id"]
    other["values"]["INC 3"][rid][fx.INCREMENT_ATTR] = "INC 4"
    a, b = write(tmp_path, "a.json", snap), write(tmp_path, "b.json", other)
    assert snapshot_cli.main(["compare", a, b]) == 1
    out = capsys.readouterr().out
    assert "values" in out and rid in out and "'INC 3'" in out and "'INC 4'" in out
    assert "items:" not in out  # views unchanged


def test_compare_section_only_in_one_file(memory_store, tmp_path, capsys):
    snap = snapshot_cli.snapshot(make_service(memory_store), USER)
    a = write(tmp_path, "a.json", snap)
    b = write(tmp_path, "b.json", as_format1(snap))  # format 1 has no values section
    assert snapshot_cli.main(["compare", a, b]) == 1
    assert capsys.readouterr().out.strip() == "values: only in first snapshot"
    assert snapshot_cli.main(["compare", b, a]) == 1
    assert capsys.readouterr().out.strip() == "values: only in second snapshot"


def test_sections_registry():
    assert {"views", "values"} <= set(snapshot_cli.SECTIONS)
    assert snapshot_cli.diff({"format": 2, "views": {}}, {"format": 2, "views": {}}) == []


class CountingStore:
    def __init__(self):
        self.calls = []
        self.name = "inner"

    def get_config(self, project_id, key):
        self.calls.append(("get_config", project_id, key))
        return {"k": key}

    def get_rfi_derived(self, project_id, ids):
        self.calls.append(("get_rfi_derived", project_id, tuple(ids)))
        return {}

    def sync_health(self, project_id):
        self.calls.append(("sync_health", project_id))
        return {}

    def set_config(self, project_id, key, value):  # pragma: no cover - must never run
        raise AssertionError("write reached the real store")

    def merge_people(self, *a, **kw):  # pragma: no cover - must never run
        raise AssertionError("write reached the real store")


def test_memo_store_reads_once_and_refuses_writes():
    inner = CountingStore()
    memo = snapshot_cli.MemoStore(inner)
    first = memo.get_config("p", "increments")
    assert memo.get_config("p", "increments") is first
    assert memo.get_config("p", key="increments") is memo.get_config("p", key="increments")
    memo.get_config("p", "rfi_types")
    assert inner.calls.count(("get_config", "p", "increments")) == 2  # positional + keyword
    assert inner.calls.count(("get_config", "p", "rfi_types")) == 1
    memo.get_rfi_derived("p", ["a", "b"])  # unhashable arguments are memoized too
    memo.get_rfi_derived("p", ["a", "b"])
    assert inner.calls.count(("get_rfi_derived", "p", ("a", "b"))) == 1
    memo.sync_health("p")
    memo.sync_health("p")
    assert inner.calls.count(("sync_health", "p")) == 1
    for name in ("set_config", "merge_people"):
        try:
            getattr(memo, name)("p", "x", 1)
        except RuntimeError as e:
            assert str(e) == "read-only snapshot store"
        else:
            raise AssertionError(f"{name} was not refused")


def test_snapshot_through_memo_store_matches_direct(memory_store):
    svc = make_service(memory_store)
    direct = snapshot_cli.snapshot(svc, USER)
    # the fake's clock is not a store method, so it is passed explicitly (Postgres has none)
    memo = ViewService(snapshot_cli.MemoStore(memory_store), P, now=memory_store.now)
    assert snapshot_cli.snapshot(memo, USER) == direct
