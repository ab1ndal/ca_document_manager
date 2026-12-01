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
    assert list(snap) == ["INC 1", "INC 2", "INC 3", "INC 4", "INC 5", "INC 6"]
    inc3 = snap["INC 3"]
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
    assert snap["INC 3"]["items"] == []
    assert snap["INC 3"]["review"] == []
    assert "Custom Search" not in snap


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
    other["INC 3"]["items"].remove(fx.RFI_05887["id"])
    other["INC 3"]["items"].append("new-id")
    other["INC 3"]["flags"]["new-id"] = ["x"]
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
    other["INC 3"]["flags"][rid] = ["impacting_field"]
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
    assert snap["INC 3"]["counts"] == {"items": 2, "review": 2, "rejected": 0}
    out.unlink()
    assert snapshot_cli.main(["take", "--project", "other-1", "--out", str(out)]) == 2
    assert "not found" in capsys.readouterr().err and not out.exists()  # unknown project
