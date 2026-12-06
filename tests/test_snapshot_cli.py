"""Snapshot CLI: view snapshots exclude volatile data; compare reports id/flag diffs."""
from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timezone

import pytest

from backend import catalog_cli, snapshot_cli
from backend.auth import User
from backend.conditions import project as cproject
from backend.conditions.history import DEFAULT_RECEIVED
from tests.fixtures import legacy_scope
from backend.views import ViewService
from tests import fixtures as fx

P = fx.PROJECT_ID
USER = User("snapshot", "snapshot@localhost", "Snapshot", True)


def make_service(memory_store, rfis=None):
    """The project (created here with today's `flags.json` highlights unless it exists) with
    its INC 1-6 views, the rows applied and every activity log read (as the backfill leaves
    it), so "Received by NYA" is derived."""
    if memory_store.get_project(P) is None:
        memory_store.create_project(P, "Test project", "acc", "admin@nya.com")
        memory_store.set_highlight_source(P, "legacy", by="admin@nya.com")
    memory_store.replace_connection(P, "at", "rt", 3600, fx.NYA_USER_ID, "NYA")
    memory_store.set_config(P, "rfi_types", fx.RFI_TYPES)
    memory_store.upsert_detail_rows(P, fx.real_rfis() if rfis is None else rfis)
    fx.seed_inc_views(memory_store, P)
    cproject.apply_rules(memory_store, P, rederive_limit=None)
    read_all_logs(memory_store)
    cproject.rederive_received(memory_store, P, limit=None)
    return ViewService(memory_store, P)


def test_snapshot_excludes_volatile_fields(memory_store):
    snap = snapshot_cli.snapshot(make_service(memory_store), USER)
    assert snap["format"] == 2
    keys = {"items", "review", "rejected", "flags", "counts", "groupIds", "groupBuckets",
            "expectedCoreviewer", "readsReceived"}
    for view in snap["views"].values():
        assert set(view) == keys
    inc3 = snap["views"]["INC 3"]
    assert inc3["items"] == sorted([fx.RFI_05891["id"], fx.RFI_05887["id"]])
    assert inc3["review"] == sorted([fx.RFI_05819["id"], fx.RFI_00928["id"]])
    assert inc3["rejected"] == []
    assert inc3["counts"] == {"items": 2, "review": 2, "rejected": 0}
    assert set(inc3["flags"]) == set(inc3["items"]) | set(inc3["review"])
    text = json.dumps(snap)
    for key in ("generatedAt", "durationMs", "sync", "warnings", "new", "updated"):
        assert f'"{key}"' not in text


def test_snapshot_uses_the_views_saved_query(memory_store):
    svc = make_service(memory_store)
    view = memory_store.get_view_def(P, "inc-3")
    memory_store.update_view(P, "inc-3", {"query": "zzz-no-match"}, view["version"], "t")
    # the retired increments config (and its stale "Custom Search" entry) is never read
    memory_store.set_config(P, "increments", {"INC 3": {"searchTerm": ""},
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
    assert inc3[rid] == {fx.INCREMENT_ATTR: "INC 3", OTHER_ATTR: "Unnamed option"}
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


def one_sided_notes(side):
    return [f"note: {key} only in {side} snapshot (not compared)"
            for key in ("involvement", "coverage", "numbers")]


def test_compare_section_only_in_one_file(memory_store, tmp_path, capsys):
    snap = snapshot_cli.snapshot(make_service(memory_store), USER)
    a = write(tmp_path, "a.json", snap)
    b = write(tmp_path, "b.json", as_format1(snap))  # format 1: no values / fields sections
    assert snapshot_cli.main(["compare", a, b]) == 1
    assert capsys.readouterr().out.splitlines() == ["values: only in first snapshot",
                                                    "fields: only in first snapshot",
                                                    "scope: only in first snapshot",
                                                    "received: only in first snapshot",
                                                    "receivedPending: only in first snapshot",
                                                    "highlights: only in first snapshot",
                                                    *one_sided_notes("first")]
    assert snapshot_cli.main(["compare", b, a]) == 1
    assert capsys.readouterr().out.splitlines() == ["values: only in second snapshot",
                                                    "fields: only in second snapshot",
                                                    "scope: only in second snapshot",
                                                    "received: only in second snapshot",
                                                    "receivedPending: only in second snapshot",
                                                    "highlights: only in second snapshot",
                                                    *one_sided_notes("second")]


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


# ---------------------------------------------------------------- fields, source override, prove

UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
                     r"[0-9a-fA-F]{12}")
TRADE = "20860698-83f4-4cd7-9268-12a26b829820"
LEARNED_ATTR = "c0000000-0000-0000-0000-000000000001"
LEARNED_OPT = "d0000000-0000-0000-0000-000000000001"
UNNAMED_ATTR = "e0000000-0000-0000-0000-000000000001"
INC3_OPTION = fx.INCREMENT_OPTIONS[3]


def ucsf_store(memory_store, *, seed=True, unnamed=True):
    """The UCSF fixture: real RFIs (one also carrying a learned and, when `unnamed`, an unnamed
    attribute), learned labels, then `seed_legacy` (when `seed`)."""
    memory_store.create_project(P, "UCSF", "acc", "admin@nya.com")
    rfis = fx.real_rfis()
    rfis[0]["customAttributes"] = [fx.increment_attr(3),
                                   {"id": LEARNED_ATTR, "values": [LEARNED_OPT]}]
    if unnamed:
        rfis[0]["customAttributes"].append({"id": UNNAMED_ATTR, "values": ["free text"]})
    make_service(memory_store, rfis)
    memory_store.merge_attribute_labels(P, {LEARNED_ATTR: "Impact To Ongoing Work"},
                                        {LEARNED_ATTR: {LEARNED_OPT: "Yes"}})
    if seed:
        catalog_cli.seed_legacy(memory_store, P)
    # the catalog moved (its version is in the scope / received hashes): as the next sync
    cproject.apply_rules(memory_store, P, rederive_limit=None)
    return memory_store


def test_fields_section_visible_only(memory_store):
    store = ucsf_store(memory_store)
    v = store.get_catalog(P, "rfi")["version"]
    store.update_catalog_field(P, "rfi", TRADE, hidden=True, expected_version=v, by="t")
    snap = snapshot_cli.snapshot(ViewService(store, P, catalog_source="catalog"), USER)
    fields = snap["fields"]
    custom = {e[0]: e for e in fields["customAttributes"]}
    assert TRADE not in custom  # hidden
    assert custom[UNNAMED_ATTR][1].startswith("Unnamed field ")  # shown under a neutral label
    assert custom[LEARNED_ATTR] == [LEARNED_ATTR, "Impact To Ongoing Work", "string",
                                    [[LEARNED_OPT, "Yes"]]]
    assert custom[fx.INCREMENT_ATTR][1] == "Increment"
    assert [INC3_OPTION, "INC 3"] in custom[fx.INCREMENT_ATTR][3]
    for entries in fields.values():  # order compared as a set per category: sorted by key
        assert [e[0] for e in entries] == sorted(e[0] for e in entries)
    assert len(fields) > 1  # built-in categories too
    assert json.loads(json.dumps(snap)) == snap  # plain JSON (lists, no tuples)


def test_compare_reports_fields_change(memory_store, tmp_path, capsys):
    store = ucsf_store(memory_store)
    snap = snapshot_cli.snapshot(ViewService(store, P), USER)
    other = json.loads(json.dumps(snap))
    entry = next(e for e in other["fields"]["customAttributes"] if e[0] == TRADE)
    entry[1] = "Trade"
    a, b = write(tmp_path, "a.json", snap), write(tmp_path, "b.json", other)
    assert snapshot_cli.main(["compare", a, b]) == 1
    out = capsys.readouterr().out
    assert "fields" in out and "'Trade Partner' -> 'Trade'" in out
    assert "values" not in out and "items:" not in out


def test_take_catalog_source_override_not_persisted(memory_store, tmp_path, monkeypatch):
    monkeypatch.delenv("FIELD_CATALOG_SOURCE", raising=False)
    store = ucsf_store(memory_store)
    v = store.get_catalog(P, "rfi")["version"]
    store.update_catalog_field(P, "rfi", TRADE, name="Trade (catalog)", expected_version=v,
                               by="t")
    catalog_before = store.get_catalog(P, "rfi")
    config_before = {k: store.get_config(P, k) for k in ("increments", "rfi_types")}
    monkeypatch.setattr(snapshot_cli, "_store_from_env", lambda: (store, None))

    def take(*extra):
        out = tmp_path / f"snap{len(extra)}.json"
        assert snapshot_cli.main(["take", "--project", P, "--out", str(out), *extra]) == 0
        snap = json.loads(out.read_text(encoding="utf-8"))
        return {e[0]: e[1] for e in snap["fields"]["customAttributes"]}

    assert take("--catalog-source", "legacy")[TRADE] == "Trade Partner"
    assert take()[TRADE] == "Trade (catalog)"  # default catalog: the override did not stick
    assert "FIELD_CATALOG_SOURCE" not in os.environ
    assert store.get_catalog(P, "rfi") == catalog_before
    assert {k: store.get_config(P, k) for k in config_before} == config_before
    with pytest.raises(SystemExit):
        snapshot_cli.main(["take", "--project", P, "--out", str(tmp_path / "x.json"),
                           "--catalog-source", "bogus"])


def prove_cli(store, monkeypatch, capsys, axis="catalog", project=P):
    monkeypatch.setattr(snapshot_cli, "_store_from_env", lambda: (store, None))
    code = snapshot_cli.main(["prove", "--project", project, "--axis", axis])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _hash_line(line: str) -> bool:
    return (line == "scope: stored scope is out of date (run a sync)"
            or (line.startswith("received: ")
                and "not yet derived with the current definition" in line))


def prove_catalog(store, monkeypatch, capsys):
    """`prove --axis catalog` without the two lines every conditions project shows on that
    axis: the stored scope / received hashes include the catalog version, so the other
    source's side is never current (the axis goes with the legacy catalog source, Phase B2).
    Only those lines left: `identical`, exit 0."""
    code, out, err = prove_cli(store, monkeypatch, capsys)
    lines = [line for line in out.splitlines() if not _hash_line(line)]
    if code == 1 and lines[0].startswith("different (") and not any(
            not line.startswith(("note:", "  ")) for line in lines[1:]):
        code, lines = 0, ["identical", *lines[1:]]
    return code, "".join(f"{line}\n" for line in lines), err


def test_prove_reports_unnamed_field_only_in_catalog(memory_store, monkeypatch, capsys):
    """No field list or export names the field, so the legacy source cannot know it; the
    catalog shows it under a neutral label (never hidden for lack of a name, never its id)."""
    store = ucsf_store(memory_store)
    code, out, _ = prove_cli(store, monkeypatch, capsys)
    assert code == 1
    assert "customAttributes: field 'Unnamed field 3' only in catalog" in out
    assert UNNAMED_ATTR not in out


def test_prove_identical_after_seed_legacy(memory_store, monkeypatch, capsys):
    store = ucsf_store(memory_store, unnamed=False)
    code, out, _ = prove_catalog(store, monkeypatch, capsys)
    assert code == 0
    lines = out.splitlines()
    assert lines[0] == "identical"
    # Task 8: under the catalog the detail panel orders custom fields by name, legacy by the
    # field list; reported as a note, never a failure
    assert lines[1].startswith("note: detail panel custom-field order differs")
    legacy, catalog = (line.split(":", 1)[1].strip().split(" | ") for line in lines[2:4])
    assert lines[2].startswith("  legacy:") and lines[3].startswith("  catalog:")
    assert sorted(legacy) == sorted(catalog) and legacy != catalog
    assert catalog == sorted(catalog, key=str.lower)
    assert not UUID_RE.search(out)


def test_prove_no_note_when_detail_order_agrees(memory_store, monkeypatch, capsys):
    store = ucsf_store(memory_store, unnamed=False)
    monkeypatch.setattr(ViewService, "_detail_order", staticmethod(
        lambda catalog: sorted(catalog.attribute_names())))
    code, out, _ = prove_catalog(store, monkeypatch, capsys)
    assert (code, out) == (0, "identical\n")


def test_prove_detects_name_difference(memory_store, monkeypatch, capsys):
    store = ucsf_store(memory_store)
    v = store.get_catalog(P, "rfi")["version"]
    store.update_catalog_option(P, "rfi", fx.INCREMENT_ATTR, INC3_OPTION, name="Increment 3",
                                expected_version=v, by="t")
    code, out, _ = prove_cli(store, monkeypatch, capsys)
    assert code == 1
    lines = out.splitlines()
    assert "values" in lines and "fields" in lines and "identical" not in lines
    assert "  INC 3 | RFI 05887 | Increment: 'INC 3' -> 'Increment 3'" in lines
    tail = lines[lines.index("fields"):]
    assert any("Increment" in line and "'INC 3' -> 'Increment 3'" in line for line in tail)
    assert "views" not in lines  # classification unchanged (Increment options: field list)
    assert not UUID_RE.search(out)


def test_prove_unseeded_catalog_differs_without_ids(memory_store, monkeypatch, capsys):
    store = ucsf_store(memory_store, seed=False)
    code, out, _ = prove_cli(store, monkeypatch, capsys)
    assert code == 1
    assert "field 'Trade Partner' only in legacy" in out
    assert not UUID_RE.search(out)


def test_prove_reads_the_store_once(memory_store, monkeypatch, capsys):
    store = ucsf_store(memory_store, unnamed=False)
    before = store.get_catalog(P, "rfi")
    calls = []
    real = store.get_catalog

    def counting(*a, **kw):
        calls.append(a)
        return real(*a, **kw)

    monkeypatch.setattr(store, "get_catalog", counting)
    assert prove_catalog(store, monkeypatch, capsys)[0] == 0
    assert len(calls) == 1  # one store read, shared by both builds
    assert store.get_catalog(P, "rfi") == before


def test_prove_unknown_axis_or_project_exit_2(memory_store, monkeypatch, capsys):
    store = ucsf_store(memory_store)
    code, _, err = prove_cli(store, monkeypatch, capsys, axis="bogus")
    assert code == 2 and "unknown axis" in err
    code, _, err = prove_cli(store, monkeypatch, capsys, project="nope")
    assert code == 2 and "not found" in err


def test_axes_registry(memory_store):
    assert snapshot_cli.AXES["catalog"] == ("legacy", "catalog")
    svc = ViewService(memory_store, P)
    built = snapshot_cli.build_for_axis(svc, "catalog", "catalog")
    assert built.catalog_source == "catalog" and built.store is svc.store
    with pytest.raises(KeyError):
        snapshot_cli.build_for_axis(svc, "bogus", "x")


# ---------------------------------------------------------------- conditions sections

BY = "oid-1|pm@nyase.com"
QUERIES = {3: "slab"}
ID_05887, ID_05819, ID_00928 = (fx.RFI_05887["id"], fx.RFI_05819["id"], fx.RFI_00928["id"])


def view_decide(store, n, rid, decision):
    svc = ViewService(store, P)
    res = svc.get_view(f"INC {n}", USER)
    row = next(r for b in ("items", "review", "rejected") for r in res[b] if r["id"] == rid)
    svc.decide(f"INC {n}", rid, decision, None, row["signature"], USER)


def conditions_store(memory_store, *, extra_rfis=(), queries=QUERIES):
    """A project with the INC 1-6 views (saved `queries` by increment), applied as a sync end
    does, and three shared decisions."""
    s = memory_store
    s.create_project(P, "UCSF", "acc", "admin@nya.com")
    s.replace_connection(P, "at", "rt", 3600, fx.NYA_USER_ID, "NYA")
    s.set_config(P, "rfi_types", fx.RFI_TYPES)
    s.upsert_detail_rows(P, fx.real_rfis() + list(extra_rfis))
    s.put_settings_doc(P, "tag_sets:rfi", [fx.LEGACY_TAG_SET], 0, BY)
    v = s.get_settings_doc(P, "scope")["version"]
    s.put_settings_doc(P, "scope", {"rfi": legacy_scope()}, v, BY)
    s.put_settings_doc(P, "received:rfi", fx.legacy_received(), 0, BY)
    for n in range(1, 7):
        s.create_view(P, "rfi", fx.legacy_view(n), BY)
    cproject.apply_rules(s, P, rederive_limit=None)
    for n, rid, decision in ((3, ID_00928, "accepted"), (3, ID_05887, "rejected"),
                             (2, ID_00928, "rejected")):
        view_decide(s, n, rid, decision)
    for n, query in queries.items():
        v = s.get_view_def(P, f"inc-{n}")
        s.update_view(P, f"inc-{n}", {"query": query}, v["version"], BY)
    return s


def migrate(store, *, unread=()):
    """What a sync runs: the re-scope, the activity crawl of the in-scope RFIs (all but
    `unread`; no entries) and the re-derive."""
    cproject.ensure_scope(store, P)
    store.set_activity_log(P, {rid: ("s", None, []) for rid in store.scope_ids(P)
                               if rid not in unread})
    cproject.rederive_received(store, P)
    return store


def test_snapshot_reports_degraded_view(memory_store, tmp_path, capsys):
    """A view whose review rules could not be applied is always a difference."""
    store = migrate(conditions_store(memory_store))
    v = store.get_settings_doc(P, "tag_sets:rfi")["version"]
    store.put_settings_doc(P, "tag_sets:rfi", [], v, BY)  # the INC base filters' tag set
    cond = snapshot_cli.snapshot(ViewService(store, P), USER)
    a = write(tmp_path, "a.json", cond)
    assert snapshot_cli.main(["compare", a, a]) == 1
    lines = capsys.readouterr().out.splitlines()
    for n in range(1, 7):
        at = lines.index(f"INC {n}")
        assert lines[at + 1].endswith(": review rules could not be applied (not comparable)")
    # a degraded view is a difference even when both files are degraded alike
    assert cond["views"]["INC 1"]["degraded"] == ["review rules"]
    assert "INC 1" in snapshot_cli.diff(cond, cond)


def store_labels(store):
    """RFIs named by number (as `prove` names them), never by id."""
    def rfi(rid):
        return f"RFI {store.get_rfi(P, rid).data['customIdentifier']}"
    return snapshot_cli.Labels(rfi=rfi)


def self_diff(store):
    """`diff` of a snapshot with itself: only what is always a difference (degraded views,
    stale scope, received dates not derived) is listed."""
    snap = snapshot_cli.snapshot(ViewService(store, P), USER)
    return snapshot_cli.diff(snap, snap, store_labels(store))


def test_snapshot_reports_received_not_yet_derived(memory_store):
    store = migrate(conditions_store(memory_store), unread={ID_05887})
    # in scope, no activity history stored (rows from before activity entries were kept)
    assert self_diff(store) == [
        "received: 1 RFIs whose activity history has not been read yet (wait for the activity"
        " crawl): RFI 05887"]
    entry = {"published": "2026-11-03T10:00:00.000Z",
             "rfi": {"status": "open", "assignedTo": [{"id": fx.NYA_USER_ID}]}}
    store.set_activity_log(P, {ID_05887: ("s", None, [entry])})  # the crawl read it
    assert self_diff(store) == [
        "received: 1 RFIs not yet derived with the current definition (run a sync): RFI 05887"]
    assert cproject.rederive_received(store, P) == 1  # what the next sync does
    assert self_diff(store) == []


def test_snapshot_detects_scope_difference_and_stale_hash(memory_store):
    closed = fx.make_rfi(status="closed")
    store = migrate(conditions_store(memory_store, extra_rfis=[closed]))
    assert self_diff(store) == []
    before = snapshot_cli.snapshot(ViewService(store, P), USER)
    v = store.get_settings_doc(P, "scope")["version"]
    narrow = legacy_scope()
    narrow["root"]["all"][0]["values"] = ["closed"]
    store.put_settings_doc(P, "scope", {"rfi": narrow}, v, BY)
    # not re-scoped yet: the stored in_scope list is out of date -> a difference
    assert "scope: stored scope is out of date (run a sync)" in self_diff(store)
    cproject.ensure_scope(store, P)
    after = snapshot_cli.snapshot(ViewService(store, P), USER)
    lines = snapshot_cli.diff(before, after, store_labels(store))
    out = "\n".join(lines)
    assert lines[lines.index("scope") + 1] == (
        "  -RFI 05891, -RFI 05887, -RFI 05819, -RFI 00928, "
        f"+RFI {closed['customIdentifier']}")
    assert "stored scope is out of date" not in out
    assert not UUID_RE.search(out)


def test_snapshot_received_section(memory_store):
    store = migrate(conditions_store(memory_store))
    svc = ViewService(store, P)
    _defn, current = svc._received_spec(svc._conditions_context())
    before = snapshot_cli.snapshot(ViewService(store, P), USER)
    assert set(before["received"]) == store.scope_ids(P)
    at = datetime(2026, 2, 3, 4, 5, tzinfo=timezone.utc)
    # a v2 value derived with an older definition is not used (no date line), but the RFI is
    # reported as not yet derived: its date would come from the v1 fallback
    store.set_received_v2(P, {ID_05887: (at, "an-old-definition")})
    assert self_diff(store) == [
        "received: 1 RFIs not yet derived with the current definition (run a sync): "
        "RFI 05887"]
    store.set_received_v2(P, {ID_05887: (at, current)})
    after = snapshot_cli.snapshot(ViewService(store, P), USER)
    lines = snapshot_cli.diff(before, after, store_labels(store))
    assert lines == ["received",
                     f"  RFI 05887: {before['received'][ID_05887]} -> {at.isoformat()}"]
    assert not UUID_RE.search("\n".join(lines))


def test_format1_and_catalog_axis_still_work(memory_store, tmp_path, monkeypatch, capsys):
    store = ucsf_store(memory_store, unnamed=False)
    code, out, _ = prove_catalog(store, monkeypatch, capsys)
    assert code == 0 and out.splitlines()[0] == "identical"
    snap = snapshot_cli.snapshot(ViewService(store, P), USER)
    assert set(snap) == {"format", "views", "values", "fields", "scope", "received",
                         "receivedPending", "highlights", "takenAt", "involvement",
                         "coverage", "numbers", "firstSeen", "accUpdated", "arrivalEvidence",
                         "ignored"}
    assert snapshot_cli.diff(as_format1(snap), {"format": 2, "views": snap["views"]}) == []
    a, b = write(tmp_path, "a.json", as_format1(snap)), write(tmp_path, "b.json", snap)
    assert snapshot_cli.main(["compare", a, b]) == 1
    assert capsys.readouterr().out.splitlines() == [
        "values: only in second snapshot", "fields: only in second snapshot",
        "scope: only in second snapshot", "received: only in second snapshot",
        "receivedPending: only in second snapshot", "highlights: only in second snapshot",
        *one_sided_notes("second")]


def test_snapshot_axes_only_none_left(memory_store, tmp_path, monkeypatch, capsys):
    """The conditions axis is retired with the legacy mode: `prove --axis conditions` exits 2
    with a plain message (nothing built), `take --conditions-mode` is no longer an option;
    the catalog and highlights axes remain."""
    store = ucsf_store(memory_store, unnamed=False)
    assert set(snapshot_cli.AXES) == {"catalog", "highlights"}
    code, out, err = prove_cli(store, monkeypatch, capsys, axis="conditions")
    assert (code, out) == (2, "")
    assert err.strip() == ("axis 'conditions' is retired: the legacy increment mode is "
                           "retired; every project serves conditions mode (known: catalog, "
                           "highlights)")
    with pytest.raises(KeyError):
        snapshot_cli.build_for_axis(ViewService(store, P), "conditions", "conditions")
    with pytest.raises(SystemExit) as exc:
        snapshot_cli.main(["take", "--project", P, "--out", str(tmp_path / "x.json"),
                           "--conditions-mode", "conditions"])
    assert exc.value.code == 2
    assert not (tmp_path / "x.json").exists()


# ---------------------------------------------------------------- final review: decisions

def _view(items=(), review=(), rejected=(), decisions=None, stale_at_migration=None):
    v = {"items": sorted(items), "review": sorted(review), "rejected": sorted(rejected),
         "flags": {}, "counts": {"items": len(items), "review": len(review),
                                 "rejected": len(rejected)}}
    if decisions:
        v["decisions"] = decisions
    if stale_at_migration:
        v["staleAtMigration"] = stale_at_migration
    return v


def test_diff_reports_lost_or_changed_decision_in_same_bucket():
    legacy = _view(items=["r1", "r2"], decisions={"r1": ["accepted", False],
                                                  "r2": ["accepted", False]})
    cond = _view(items=["r1", "r2"], decisions={"r2": ["accepted", True]})
    lines = snapshot_cli.diff_views({"INC 3": legacy}, {"INC 3": cond})
    assert lines == ["INC 3", "  decision r1: accepted -> no decision",
                     "  decision r2: accepted -> accepted (stale)"]
    assert snapshot_cli.diff_views({"INC 3": legacy}, {"INC 3": legacy}) == []


def test_diff_exempt_stale_at_migration_is_a_note_only():
    fresh = _view(items=["r1"], decisions={"r1": ["accepted", False]})
    stale = _view(review=["r1"], decisions={"r1": ["accepted", True]},
                  stale_at_migration={"r1": ["2026-01-01T00:00:00+00:00",
                                             "2026-02-01T00:00:00+00:00"]})
    a, b = {"format": 2, "views": {"INC 3": fresh}}, {"format": 2, "views": {"INC 3": stale}}
    assert snapshot_cli.diff(a, b) == []
    assert snapshot_cli.stale_at_migration_notes(a, b) == [
        "note: INC 3 r1 decision stale at migration and the RFI changed since: current in "
        "first snapshot, stale in second snapshot (intended, not a failure)"]
    # the exemption covers staleness only: a lost decision on the stale side still shows
    lost = _view(review=["r1"], stale_at_migration={"r1": ["2026-01-01T00:00:00+00:00",
                                                           "2026-02-01T00:00:00+00:00"]})
    assert "INC 3" in snapshot_cli.diff(a, {"format": 2, "views": {"INC 3": lost}})


def test_snapshot_reports_decision_lost_in_same_bucket(memory_store):
    """A lost decision is a difference even when the row stays in the same bucket."""
    store = migrate(conditions_store(memory_store, queries={}))
    rid = fx.RFI_05891["id"]  # included: accepting it keeps it there
    view_decide(store, 3, rid, "accepted")
    before = snapshot_cli.snapshot(ViewService(store, P), USER)
    others = [v for k, v in store.get_view_decisions(P, "inc-3").items() if k != rid]
    store.replace_view_decisions(P, "inc-3", others)
    after = snapshot_cli.snapshot(ViewService(store, P), USER)
    assert rid in before["views"]["INC 3"]["items"] and rid in after["views"]["INC 3"]["items"]
    lines = snapshot_cli.diff(before, after, store_labels(store))
    assert "  decision RFI 05891: accepted -> no decision" in lines
    assert not UUID_RE.search("\n".join(lines))


# ---------------------------------------------------------------- axis highlights (piece 4)

LEGACY_FLAGS = [
    {"key": "open_one", "label": "Open work", "color": "orange", "status": ["open"],
     "attributes": {"04 - Increment": ["INC 3"]}},
    {"key": "open_two", "label": "Open or answered", "color": "red",
     "status": ["open", "answered"], "attributes": {"04 - Increment": ["INC 3"]}},
]


def highlights_store(memory_store, monkeypatch, *, imported=True):
    """The UCSF fixture with two legacy flags (on the Increment field, which the fixture catalog names, so they convert) and, when
    `imported`, the same flags as the project's rules (what the legacy import writes)."""
    from backend import flags as flag_rules
    from backend import highlights_legacy

    monkeypatch.setattr(flag_rules, "load_rules", lambda: [dict(r) for r in LEGACY_FLAGS])
    store = ucsf_store(memory_store)
    if imported:
        result = highlights_legacy.convert_legacy(
            flag_rules.load_rules(), ViewService(store, P)._catalog())
        assert not result.missing
        store.replace_highlight_rules(P, "rfi", result.rules, by="t")
    return store


def hl_snap(store, source):
    svc = snapshot_cli.build_for_axis(ViewService(store, P), "highlights", source)
    return snapshot_cli.snapshot(svc, USER)["highlights"]


def rule_row(store, rule_id):
    return next(r for r in store.list_highlight_rules(P, "rfi") if r["id"] == rule_id)


def test_highlights_section_keeps_order(memory_store, monkeypatch):
    store = highlights_store(memory_store, monkeypatch)
    section = hl_snap(store, "legacy")
    assert set(section) == set(snapshot_cli.VIEWS)
    inc3 = section["INC 3"]
    assert inc3["defs"] == [["open_one", "Open work", "orange", True],
                            ["open_two", "Open or answered", "red", True]]
    assert inc3["rows"]  # some listed row carries a highlight
    assert all(keys in (["open_one", "open_two"], ["open_two"]) for keys in inc3["rows"].values())
    assert any(keys == ["open_one", "open_two"] for keys in inc3["rows"].values())
    assert hl_snap(store, "rules") == section
    assert "highlights" in snapshot_cli.SECTIONS
    assert snapshot_cli.AXES["highlights"] == ("legacy", "rules")


def test_prove_highlights_identical_after_import(memory_store, monkeypatch, capsys):
    store = highlights_store(memory_store, monkeypatch)
    code, out, _ = prove_cli(store, monkeypatch, capsys, axis="highlights")
    assert code == 0 and out.splitlines()[0] == "identical"
    assert not UUID_RE.search(out)


def test_prove_highlights_detects_order_change(memory_store, monkeypatch, capsys):
    store = highlights_store(memory_store, monkeypatch)
    store.reorder_highlight_rules(P, "rfi", ["open_two", "open_one"], by="t")
    code, out, _ = prove_cli(store, monkeypatch, capsys, axis="highlights")
    assert code == 1
    assert "highlights" in out and "rule order" in out
    assert "'Open work'" in out and "'Open or answered'" in out
    assert "RFI " in out and not UUID_RE.search(out)


def test_prove_highlights_detects_extra_match(memory_store, monkeypatch, capsys):
    store = highlights_store(memory_store, monkeypatch)
    row = rule_row(store, "open_one")
    cond = json.loads(json.dumps(row["condition"]))
    cond["root"] = {"all": [{"field": "status", "op": "in",
                             "values": ["open", "answered", "closed", "draft"]}]}
    store.update_highlight_rule(P, "rfi", "open_one", condition=cond,
                                expected_version=row["version"], by="t")
    code, out, _ = prove_cli(store, monkeypatch, capsys, axis="highlights")
    assert code == 1
    assert "no highlights -> ['Open work']" in out
    assert "RFI " in out and not UUID_RE.search(out)


def test_prove_highlights_detects_missing_rule(memory_store, monkeypatch, capsys):
    store = highlights_store(memory_store, monkeypatch)
    store.delete_highlight_rule(P, "rfi", "open_one", by="t",
                                expected_version=rule_row(store, "open_one")["version"])
    code, out, _ = prove_cli(store, monkeypatch, capsys, axis="highlights")
    assert code == 1 and "rule 'Open work' only in legacy" in out


def test_take_highlight_source_not_persisted(memory_store, tmp_path, monkeypatch):
    store = highlights_store(memory_store, monkeypatch)
    project_before = store.get_project(P)
    rules_before = store.list_highlight_rules(P, "rfi")
    monkeypatch.setattr(snapshot_cli, "_store_from_env", lambda: (store, None))

    def take(*extra):
        out = tmp_path / f"hl{len(extra)}.json"
        assert snapshot_cli.main(["take", "--project", P, "--out", str(out), *extra]) == 0
        return json.loads(out.read_text(encoding="utf-8"))["highlights"]

    legacy = take("--highlight-source", "legacy")
    assert take("--highlight-source", "rules") == legacy
    assert take() == legacy
    assert store.get_project(P) == project_before
    assert store.list_highlight_rules(P, "rfi") == rules_before
    with pytest.raises(SystemExit):
        snapshot_cli.main(["take", "--project", P, "--out", str(tmp_path / "x.json"),
                           "--highlight-source", "bogus"])


def test_highlight_axis_keeps_other_overrides(memory_store):
    svc = ViewService(memory_store, P, catalog_source="legacy")
    built = snapshot_cli.build_for_axis(svc, "highlights", "rules")
    assert (built.catalog_source, built.highlight_source) == ("legacy", "rules")
    back = snapshot_cli.build_for_axis(built, "catalog", "catalog")
    assert back.highlight_source == "rules" and back.catalog_source == "catalog"


def test_diff_highlights_names_rules_and_rfis_and_never_stays_silent():
    def d(*keys):
        return [[k, k.upper(), "red", True] for k in keys]

    a = {"INC 1": {"defs": d("x", "y"), "rows": {"r1": ["x", "y"], "r2": ["y"]}}}
    b = {"INC 1": {"defs": d("y", "x"), "rows": {"r1": ["y", "x"], "r3": ["x"]}}}
    labels = snapshot_cli.Labels(rfi=lambda r: f"RFI {r}")
    out = "\n".join(snapshot_cli.diff_highlights(a, b, labels))
    assert "rule order: ['X', 'Y'] -> ['Y', 'X']" in out
    assert "RFI r1: ['X', 'Y'] -> ['Y', 'X']" in out
    assert "RFI r2: ['Y'] -> no highlights" in out
    assert "RFI r3: no highlights -> ['X']" in out
    c = {"INC 1": {"defs": [["x", "X", "blue", False], *d("y")], "rows": {}}}
    out = "\n".join(snapshot_cli.diff_highlights(
        {"INC 1": {"defs": d("x", "y"), "rows": {}}, "INC 2": {"defs": [], "rows": {}}}, c))
    assert "rule 'X' color: 'red' -> 'blue'" in out and "rule 'X' active: True -> False" in out
    assert "INC 2" in out and "view only in first snapshot" in out
    # extra data no rule names still fails
    assert snapshot_cli.diff_highlights({"INC 1": {"defs": [], "rows": {}, "extra": 1}},
                                        {"INC 1": {"defs": [], "rows": {}}})


def test_compare_old_snapshot_reports_section_only_in_second(memory_store, monkeypatch,
                                                              tmp_path, capsys):
    store = highlights_store(memory_store, monkeypatch)
    new = snapshot_cli.snapshot(ViewService(store, P), USER)
    old = {k: v for k, v in new.items() if k != "highlights"}
    a, b = write(tmp_path, "old.json", old), write(tmp_path, "new.json", new)
    assert snapshot_cli.main(["compare", a, b]) == 1
    assert "highlights: only in second snapshot" in capsys.readouterr().out
    assert snapshot_cli.main(["compare", a, a]) == 0


def test_prove_and_take_never_run_the_highlight_shadow(memory_store, tmp_path, monkeypatch,
                                                       capsys, caplog):
    """A legacy project with (differing) rules: prove / take never compare or count the
    highlight shadow, and never log a shadow line."""
    from backend import highlights

    store = highlights_store(memory_store, monkeypatch)
    store.reorder_highlight_rules(P, "rfi", ["open_two", "open_one"], by="t")  # mismatches
    store.set_highlight_source(P, "legacy", by="t")
    highlights.SHADOW.clear()
    with caplog.at_level(logging.WARNING, logger="backend.highlights"):
        prove_cli(store, monkeypatch, capsys, axis="highlights")
        monkeypatch.setattr(snapshot_cli, "_store_from_env", lambda: (store, None))
        assert snapshot_cli.main(["take", "--project", P, "--out",
                                  str(tmp_path / "s.json")]) == 0
    assert P not in highlights.SHADOW.counts()
    assert not any("highlight shadow" in m for m in caplog.messages)


# ---------------------------------------------------------------- groups + rollout gate (R8, R9)

NYA_P = [{"id": fx.NYA_USER_ID, "type": "user"}]
OTHER_P = [{"id": fx.OTHER_USER_ID, "type": "user"}]
T1 = datetime(2026, 1, 5, 9, 0, tzinfo=timezone.utc)
T2 = datetime(2026, 1, 9, 9, 0, tzinfo=timezone.utc)


def co_rfi(**kw):
    """An RFI assigned to someone else with NYA as co-reviewer (unmarked by the legacy rule)."""
    return fx.make_rfi(assignedTo=OTHER_P, coReviewers=NYA_P, **kw)


def read_all_logs(store, logs=None):
    """Every live RFI's activity log stored (empty unless given), as the backfill leaves it."""
    logs = logs or {}
    store.set_activity_log(P, {d["id"]: logs.get(d["id"], ("s", None, []))
                               for d in store.list_rfis(P)})


def switch(store):
    """The rule switch (DB only): default received rule + no extra scope condition, applied."""
    rv = store.get_settings_doc(P, "received:rfi")["version"]
    store.put_settings_doc(P, "received:rfi", DEFAULT_RECEIVED, rv, BY)
    sv = store.get_settings_doc(P, "scope")["version"]
    store.put_settings_doc(P, "scope", {"rfi": cproject.NYA_SCOPE}, sv, BY)
    cproject.apply_rules(store, P, rederive_limit=None)
    return store


def group_store(memory_store):
    co_open = co_rfi(title="INC 3 - Co-reviewed open")
    co_closed = co_rfi(title="INC 3 - Co-reviewed closed", status="closed")
    store = migrate(conditions_store(memory_store, extra_rfis=[co_open, co_closed],
                                     queries={}))
    read_all_logs(store)
    cproject.rederive_received(store, P, limit=None)
    return store, co_open["id"], co_closed["id"]


def cond_snap(store):
    return snapshot_cli.snapshot(ViewService(store, P), USER)


def listed(v):
    return {i for b in ("items", "review", "rejected") for i in v[b]}


def test_snapshot_has_group_ids_and_involvement(memory_store):
    store, co_open, co_closed = group_store(memory_store)
    switch(store)
    snap = cond_snap(store)
    inc3 = snap["views"]["INC 3"]
    assert co_open in listed(inc3) and co_closed not in listed(inc3)
    assert co_closed in inc3["groupIds"]["closed"]
    assert set(inc3["groupIds"]) == {"open_other", "closed"}
    assert inc3["expectedCoreviewer"] == [co_open]
    assert inc3["readsReceived"] is False
    assert snap["involvement"][co_open] == "coreviewer"
    assert snap["involvement"][ID_05887] == "assignee"
    assert set(snap["involvement"]) == set().union(*(listed(v) for v in snap["views"].values()))
    assert snap["coverage"] == store.view_health(P)
    assert snap["numbers"][co_open] == store.get_rfi(P, co_open).data["customIdentifier"]
    assert "view_" in snapshot_cli.READ_PREFIXES and "detail_" in snapshot_cli.READ_PREFIXES


def test_snapshot_expected_coreviewer_independent_of_marks(memory_store):
    """Scope widened but the received rule not: the co-reviewed RFI is in scope and not
    marked (not listed), yet expected."""
    store, co_open, _ = group_store(memory_store)
    sv = store.get_settings_doc(P, "scope")["version"]
    store.put_settings_doc(P, "scope", {"rfi": cproject.NYA_SCOPE}, sv, BY)
    cproject.ensure_scope(store, P)
    assert co_open in store.scope_ids(P)
    assert store.get_rfi(P, co_open).nya_first_seen_at is None
    snap = cond_snap(store)
    assert co_open not in listed(snap["views"]["INC 3"])
    assert snap["views"]["INC 3"]["expectedCoreviewer"] == [co_open]


def test_gate_allows_coreviewer_additions_only(memory_store, tmp_path, capsys):
    store, co_open, _ = group_store(memory_store)
    before = cond_snap(store)  # the dark snapshot: today's lists
    after = cond_snap(switch(store))
    number = store.get_rfi(P, co_open).data["customIdentifier"]
    failures, notes = snapshot_cli.gate(before, after)
    assert failures == []
    assert notes == [f"note: INC 3: + RFI {number} (co-reviewer)"]
    a, b = write(tmp_path, "before.json", before), write(tmp_path, "after.json", after)
    assert snapshot_cli.main(["gate", a, b]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out == ["gate passed", *notes]
    assert co_open not in "\n".join(out)


def gv(items=(), review=(), expected=None, reads=False):
    v = {"items": sorted(items), "review": sorted(review), "rejected": [], "flags": {},
         "counts": {"items": len(items), "review": len(review), "rejected": 0}}
    if expected is not None:
        v["expectedCoreviewer"] = sorted(expected)
        v["readsReceived"] = reads
    return v


def gsnap(views, *, received=None, unread=0, numbers=None, coverage=True):
    snap = {"format": 2, "views": views, "received": received or {},
            "numbers": numbers if numbers is not None else {k: k.upper() for k in "abcdef"}}
    if coverage:
        snap["coverage"] = {"history_unread": unread, "gone_from_acc": 0, "detail_waiting": 0,
                            "ungrouped": 0}
    return snap


def test_gate_fails_when_expected_coreviewer_missing():
    before = gsnap({"INC 1": gv(["a"])})
    after = gsnap({"INC 1": gv(["a"], expected=["c"])})
    failures, notes = snapshot_cli.gate(before, after)
    assert failures == ["INC 1: - RFI C (co-reviewer expected)"] and notes == []


def test_gate_fails_on_extra_non_coreviewer():
    before = gsnap({"INC 1": gv(["a"])})
    after = gsnap({"INC 1": gv(["a"], review=["b", "c"], expected=["c"])})
    failures, notes = snapshot_cli.gate(before, after)
    assert failures == ["INC 1: + RFI B (not expected)"]
    assert notes == ["note: INC 1: + RFI C (co-reviewer)"]


def test_gate_fails_on_removed_rfi():
    before = gsnap({"INC 1": gv(["a", "b"]), "INC 2": gv(["d"])})
    after = gsnap({"INC 1": gv(["a"], expected=[], reads=True)})
    failures, _ = snapshot_cli.gate(before, after)
    assert failures == ["INC 1: - RFI B (removed)", "INC 2: only in the before snapshot"]
    # an after snapshot taken in legacy mode cannot pass
    failures, _ = snapshot_cli.gate(before, gsnap({"INC 1": gv(["a", "b"]),
                                                   "INC 2": gv(["d"])}, coverage=False))
    assert failures[0].startswith("coverage: not in the after snapshot")
    assert failures[1].startswith("INC 1: no co-reviewer expectation in the after snapshot")


def test_gate_received_move_is_note():
    before = gsnap({"INC 1": gv(["a", "b"])}, received={"b": "2026-01-09T09:00:00+00:00"})
    moved = {"b": "2026-01-05T09:00:00+00:00"}
    after = gsnap({"INC 1": gv(["a"], expected=[], reads=True)}, received=moved)
    failures, notes = snapshot_cli.gate(before, after)
    assert failures == []
    assert notes == ["note: INC 1: - RFI B (received date moved: 2026-01-09T09:00:00+00:00 "
                     "-> 2026-01-05T09:00:00+00:00)"]
    # a view whose filter does not read the received date: a removal is a failure
    after = gsnap({"INC 1": gv(["a"], expected=[], reads=False)}, received=moved)
    assert snapshot_cli.gate(before, after)[0] == ["INC 1: - RFI B (removed)"]
    # the date did not move: a failure
    after = gsnap({"INC 1": gv(["a"], expected=[], reads=True)}, received=before["received"])
    assert snapshot_cli.gate(before, after)[0] == ["INC 1: - RFI B (removed)"]


def test_gate_fails_when_history_unread(tmp_path, capsys):
    before = gsnap({"INC 1": gv(["a"])})
    after = gsnap({"INC 1": gv(["a"], expected=[])}, unread=3)
    failures, _ = snapshot_cli.gate(before, after)
    assert failures == ["coverage: 3 RFIs whose activity history is unread "
                        "(run the history backfill)"]
    a, b = write(tmp_path, "b.json", before), write(tmp_path, "a.json", after)
    assert snapshot_cli.main(["gate", a, b]) == 1
    assert capsys.readouterr().out.splitlines() == failures


def test_gate_fails_when_rows_ungrouped():
    before = gsnap({"INC 1": gv(["a"])})
    after = gsnap({"INC 1": gv(["a"], expected=[])})
    after["coverage"]["ungrouped"] = 2
    failures, _ = snapshot_cli.gate(before, after)
    assert failures == ["coverage: 2 RFIs in no group (written by older code; run a full "
                        "sync)"]


BEFORE_AT = "2026-12-02T16:00:00+00:00"


def test_gate_addition_that_arrived_after_the_before_snapshot_is_a_note():
    before = gsnap({"INC 1": gv(["a"])})
    before["takenAt"] = BEFORE_AT
    after = gsnap({"INC 1": gv(["a"], review=["b"], expected=[])})
    after["firstSeen"] = {"a": "2026-01-01T00:00:00+00:00", "b": "2026-12-02T16:59:00+00:00"}
    after["arrivalEvidence"] = {"b": {"historyAt": "2026-12-02T16:59:00+00:00"}}
    failures, notes = snapshot_cli.gate(before, after)
    assert failures == []
    assert notes == ["note: INC 1: + RFI B (arrived after the before-snapshot)"]
    # Older snapshots expose a displayed received date, which can be a fallback: no proof.
    after["firstSeen"] = {}
    after.pop("arrivalEvidence")
    after["received"] = {"b": "2026-12-02T16:59:00+00:00"}
    assert snapshot_cli.gate(before, after) == (["INC 1: + RFI B (not expected)"], [])


def test_gate_old_unexpected_addition_still_fails():
    before = gsnap({"INC 1": gv(["a"])})
    before["takenAt"] = BEFORE_AT
    after = gsnap({"INC 1": gv(["a"], review=["b"], expected=[])},
                  received={"b": "2026-12-02T17:30:00+00:00"})
    after["firstSeen"] = {"b": "2026-12-01T09:00:00+00:00"}  # NYA had it before the snapshot
    assert snapshot_cli.gate(before, after) == (["INC 1: + RFI B (not expected)"], [])
    # a before snapshot without its time (older file): an addition cannot be excused
    del before["takenAt"]
    after["firstSeen"] = {"b": "2026-12-02T16:59:00+00:00"}
    assert snapshot_cli.gate(before, after) == (["INC 1: + RFI B (not expected)"], [])


def test_gate_inaccessible_history_is_a_note():
    before = gsnap({"INC 1": gv(["a"])})
    after = gsnap({"INC 1": gv(["a"], expected=[])})
    after["coverage"]["history_inaccessible"] = 2
    failures, notes = snapshot_cli.gate(before, after)
    assert failures == []
    assert notes == ["note: coverage: 2 RFIs NYA's ACC account can't see (ignored)"]


def test_gate_removed_void_or_private_rfi_is_a_note():
    before = gsnap({"INC 1": gv(["a", "b", "c"])})
    after = gsnap({"INC 1": gv(["a"], expected=[])})
    after["ignored"] = ["b"]
    failures, notes = snapshot_cli.gate(before, after)
    assert failures == ["INC 1: - RFI C (removed)"]
    assert notes == ["note: INC 1: - RFI B (draft, void or private: ignored)"]


def moved_snaps():
    """RFI B in group 1 before; after, listed in another group of the same view."""
    before = gsnap({"INC 1": gv(["a", "b"])})
    before["takenAt"] = BEFORE_AT
    after = gsnap({"INC 1": {**gv(["a"], expected=[]),
                             "groupIds": {"open_other": ["b"], "closed": []}}})
    after["accUpdated"] = {"b": "2026-12-02T19:03:00+00:00"}
    return before, after


def test_gate_removal_changed_in_acc_after_the_before_snapshot_is_a_note():
    before, after = moved_snaps()
    failures, notes = snapshot_cli.gate(before, after)
    assert failures == []
    assert notes == ["note: INC 1: - RFI B (changed in ACC after the before-snapshot; now "
                     "Open, with others)"]
    after["views"]["INC 1"]["groupIds"] = {"open_other": [], "closed": ["b"]}
    assert snapshot_cli.gate(before, after)[1] == [
        "note: INC 1: - RFI B (changed in ACC after the before-snapshot; now Closed)"]


def test_gate_removal_not_in_another_group_still_fails():
    before, after = moved_snaps()
    after["views"]["INC 1"]["groupIds"] = {"open_other": [], "closed": []}
    assert snapshot_cli.gate(before, after) == (["INC 1: - RFI B (removed)"], [])


def test_gate_removal_changed_before_the_before_snapshot_still_fails():
    before, after = moved_snaps()
    after["accUpdated"] = {"b": "2026-12-02T15:59:00+00:00"}
    assert snapshot_cli.gate(before, after) == (["INC 1: - RFI B (removed)"], [])
    # an older after snapshot without ACC update times: no silent pass
    del after["accUpdated"]
    assert snapshot_cli.gate(before, after) == (["INC 1: - RFI B (removed)"], [])


def test_gate_removal_without_before_time_still_fails():
    before, after = moved_snaps()
    del before["takenAt"]
    assert snapshot_cli.gate(before, after) == (["INC 1: - RFI B (removed)"], [])


@pytest.mark.parametrize("status", ["void", "draft"])
def test_gate_passes_when_rfis_turn_private_or_void(memory_store, status):
    """Revision 2: an RFI ACC refuses as not visible, or one voided, never blocks the gate."""
    store, co_open, _ = group_store(memory_store)
    before = cond_snap(store)
    private, voided = sorted(listed(before["views"]["INC 3"]))[:2]
    store.set_history_inaccessible(P, {private, co_open})
    store.upsert_detail_rows(P, [{**store.get_rfi(P, voided).data, "status": status}])
    after = cond_snap(switch(store))
    assert set(after["ignored"]) >= {private, voided, co_open}
    assert co_open not in after["views"]["INC 3"]["expectedCoreviewer"]
    assert after["coverage"]["history_unread"] == 0
    failures, notes = snapshot_cli.gate(before, after)
    assert failures == []
    for rid in (private, voided):
        number = store.get_rfi(P, rid).data["customIdentifier"]
        assert f"note: INC 3: - RFI {number} (draft, void or private: ignored)" in notes


def test_snapshot_records_time_and_first_sightings(memory_store):
    store, co_open, _ = group_store(memory_store)
    switch(store)
    snap = cond_snap(store)
    assert snap["takenAt"] == store.now().isoformat()
    listed_ids = set().union(*(listed(v) for v in snap["views"].values()))
    assert set(snap["firstSeen"]) == listed_ids
    derived = store.get_rfi_derived(P, [ID_05887])[ID_05887]
    assert snap["firstSeen"][ID_05887] == derived["nyaFirstSeenAt"].isoformat()
    grouped = set().union(*(set(ids) for v in snap["views"].values()
                            for ids in v["groupIds"].values()))
    assert grouped and set(snap["accUpdated"]) == grouped
    for rid in grouped:
        at = store.get_rfi(P, rid).acc_updated_at
        assert snap["accUpdated"][rid] == (at.isoformat() if at else None)


def test_snapshot_through_real_memostore_with_groups(memory_store):
    """No stub: the groups are read through MemoStore (view_* / detail_* reads) as directly."""
    store, co_open, _co_closed = group_store(memory_store)
    switch(store)
    direct = cond_snap(store)
    memo = ViewService(snapshot_cli.MemoStore(store), P, now=store.now)
    assert snapshot_cli.snapshot(memo, USER) == direct
    assert co_open in listed(direct["views"]["INC 3"])


def test_compare_one_sided_keys_are_notes(memory_store, tmp_path, capsys):
    """An older snapshot (taken before the groups existed) lacks the group keys: a key on one
    side only is a note, never a difference."""
    store, _co_open, _ = group_store(memory_store)
    cond = cond_snap(store)
    older = json.loads(json.dumps(cond))
    for key in ("involvement", "coverage", "numbers", "firstSeen", "accUpdated", "ignored"):
        older.pop(key, None)
    for view in older["views"].values():
        for key in ("groupIds", "groupBuckets", "expectedCoreviewer", "readsReceived"):
            view.pop(key, None)
    assert snapshot_cli.diff(older, cond) == []
    a, b = write(tmp_path, "a.json", older), write(tmp_path, "b.json", cond)
    assert snapshot_cli.main(["compare", a, b]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "identical"
    assert all(line.startswith("note: ") for line in out[1:])
    text = "\n".join(out[1:])
    for key in ("groupIds", "expectedCoreviewer", "involvement", "coverage"):
        assert key in text
    # both sides grouped: groupIds compared
    other = json.loads(json.dumps(cond))
    other["views"]["INC 3"]["groupIds"]["closed"] = ["zzz"]
    assert "INC 3" in snapshot_cli.diff(cond, other)


def test_rule_refresh_stamp_does_not_excuse_old_unexpected_addition(memory_store, clock):
    store, _, _ = group_store(memory_store)
    switch(store)
    r = fx.make_rfi(title="INC 3 - Old RFI", status="open", assignedTo=OTHER_P, coReviewers=[])
    store.upsert_detail_rows(P, [r], scope=lambda _: True, involved=lambda _: False)
    read_all_logs(store)
    before = cond_snap(store)
    clock.advance(hours=1)
    store.refresh_involvement(P, lambda _: True, "broadened")
    after = cond_snap(store)
    assert r["id"] in listed(after["views"]["INC 3"])
    assert after["firstSeen"][r["id"]] == clock().isoformat()
    failures, _ = snapshot_cli.gate(before, after)
    assert f"INC 3: + RFI {r['customIdentifier']} (not expected)" in failures


def test_unproven_first_seen_stamp_does_not_excuse_addition():
    before = gsnap({"INC 1": gv(["a"])})
    before["takenAt"] = BEFORE_AT
    after = gsnap({"INC 1": gv(["a", "b"], expected=[])})
    after["firstSeen"] = {"b": "2026-12-02T16:59:00+00:00"}
    assert snapshot_cli.gate(before, after)[0] == ["INC 1: + RFI B (not expected)"]


def test_displayed_received_fallback_is_not_arrival_evidence():
    before = gsnap({"INC 1": gv(["a"])})
    before["takenAt"] = BEFORE_AT
    after = gsnap({"INC 1": gv(["a", "b"], expected=[])},
                  received={"b": "2026-12-02T16:59:00+00:00"})
    assert snapshot_cli.gate(before, after)[0] == ["INC 1: + RFI B (not expected)"]


@pytest.mark.parametrize("source,expected", [("new_sync", True), ("old_sync", False),
                                             ("history", True), ("new_refresh", False)])
def test_snapshot_gate_uses_proven_arrival_times(memory_store, clock, source, expected):
    store, _, _ = group_store(memory_store)
    switch(store)
    r = fx.make_rfi(title="INC 3 - Arrival", status="open", coReviewers=[])
    if source in ("old_sync", "history"):
        store.upsert_detail_rows(P, [r], scope=lambda _: True, involved=lambda _: False)
        read_all_logs(store)
    before = cond_snap(store)
    clock.advance(hours=1)
    store.upsert_detail_rows(P, [{**r, "title": "INC 3 - Arrived"}], scope=lambda _: True,
                             involved=lambda _: source != "new_refresh")
    read_all_logs(store)
    if source == "history":
        store.set_received_v2(P, {r["id"]: (clock(), "history-definition")})
    if source == "new_refresh":
        store.refresh_involvement(P, lambda _: True, "broadened")
    after = cond_snap(store)
    failures, notes = snapshot_cli.gate(before, after)
    failure = f"INC 3: + RFI {r['customIdentifier']} (not expected)"
    note = f"note: INC 3: + RFI {r['customIdentifier']} (arrived after the before-snapshot)"
    assert (failure not in failures) is expected
    assert (note in notes) is expected


# ---------------------------------------------------------------- moves (increment rule change)

def _inc_rfi(ident, title, incs):
    return fx.make_rfi(customIdentifier=ident, title=title,
                       customAttributes=[fx.increment_attr(incs)],
                       assignedTo=[{"id": fx.NYA_USER_ID, "type": "user"}])


def _accept_in(store, n, rid, group):
    svc = ViewService(store, P)
    res = svc.get_view(f"INC {n}", USER, group=group)
    row = next(r for r in res["review"] if r["id"] == rid)
    svc.decide(f"INC {n}", rid, "accepted", None, row["signature"], USER)


def test_moves_lists_review_to_items_after_accepts(memory_store, tmp_path, capsys):
    """Accepting the doubts of INC 4 (open and closed) moves them review -> items, per group."""
    closed_rfi = {**_inc_rfi("05470", "INC 3 - Closed slab", [4, 5]), "status": "closed"}
    door = _inc_rfi("05999", "INC 3 - Door frames", [4, 5])  # mismatch: a doubt
    store = conditions_store(memory_store, queries={}, extra_rfis=[door, closed_rfi])
    migrate(store)
    read_all_logs(store)
    switch(store)  # the NYA scope: closed RFIs NYA had are listed under Closed
    before = snapshot_cli.snapshot(ViewService(store, P), USER)
    _accept_in(store, 4, door["id"], "with_nya")
    _accept_in(store, 4, closed_rfi["id"], "closed")
    after = snapshot_cli.snapshot(ViewService(store, P), USER)
    failures, lines = snapshot_cli.moves(before, after)
    assert failures == []
    rid = closed_rfi["id"]
    assert before["views"]["INC 4"]["groupBuckets"]["closed"]["review"] == [rid]
    assert after["views"]["INC 4"]["groupBuckets"]["closed"]["review"] == []
    assert rid in after["views"]["INC 4"]["groupIds"]["closed"]
    assert lines == ["INC 4, Closed: review -> items (1): RFI 05470",
                     "INC 4, With NYA now: review -> items (1): RFI 05999"]
    a, b = write(tmp_path, "a.json", before), write(tmp_path, "b.json", after)
    assert snapshot_cli.main(["moves", a, b]) == 0
    assert "RFI 05999" in capsys.readouterr().out
    # only the listed moves are allowed: the same pair read backwards fails
    assert snapshot_cli.main(["moves", b, a]) == 1
    assert "unexpected:" in capsys.readouterr().out
    assert snapshot_cli.main(["moves", b, a, "--allow", "items->review"]) == 0
    assert snapshot_cli.main(["moves", a, b, "--allow", "bogus"]) == 2


def _gview(items=(), review=(), rejected=(), **groups):
    """A conditions snapshot view entry: default-group buckets, then per other group
    (`closed=(items, review, rejected)`) its ids and its review / rejected ids."""
    entry = {"items": list(items), "review": list(review), "rejected": list(rejected),
             "groupIds": {}, "groupBuckets": {}}
    for g in snapshot_cli.OTHER_GROUPS:
        gi, gr, gx = groups.get(g, ((), (), ()))
        entry["groupIds"][g] = sorted({*gi, *gr, *gx})
        entry["groupBuckets"][g] = {"review": sorted(gr), "rejected": sorted(gx)}
    return entry


def _gsnap(**views):
    return {"format": 2, "views": views}


def test_moves_view_on_one_side_fails():
    failures, lines = snapshot_cli.moves(_gsnap(**{"INC 1": _gview()}), _gsnap())
    assert failures == ["INC 1: view only in before snapshot"] and lines == []


def test_moves_detects_a_move_in_the_closed_group():
    before = _gsnap(**{"INC 3": _gview(closed=(["a"], [], []))})
    after = _gsnap(**{"INC 3": _gview(closed=([], ["a"], []))})
    failures, lines = snapshot_cli.moves(before, after)
    assert failures == ["INC 3, Closed: items -> review (1): a"] and lines == []


def test_moves_included_gone_from_open_other_fails():
    before = _gsnap(**{"INC 2": _gview(open_other=(["a", "b"], [], []))})
    after = _gsnap(**{"INC 2": _gview(open_other=(["b"], [], []))})
    failures, _ = snapshot_cli.moves(before, after)
    assert failures == ["INC 2, Open, with others: items -> not listed (1): a"]


def test_moves_allowed_review_to_items_in_closed_passes(tmp_path):
    before = _gsnap(**{"INC 4": _gview(["x"], closed=([], ["a"], ["r"]))})
    after = _gsnap(**{"INC 4": _gview(["x"], closed=(["a"], [], ["r"]))})
    failures, lines = snapshot_cli.moves(before, after)
    assert failures == [] and lines == ["INC 4, Closed: review -> items (1): a"]
    a, b = write(tmp_path, "a.json", before), write(tmp_path, "b.json", after)
    assert snapshot_cli.main(["moves", a, b]) == 0


def test_moves_a_group_change_in_the_same_bucket_is_no_move():
    before = _gsnap(**{"INC 1": _gview(["a"])})
    after = _gsnap(**{"INC 1": _gview(closed=(["a"], [], []))})
    assert snapshot_cli.moves(before, after) == ([], [])


def test_moves_old_snapshot_without_group_buckets_not_comparable(tmp_path, capsys):
    old = {"format": 2, "views": {"INC 1": {"items": ["a"], "review": [], "rejected": [],
                                            "groupIds": {"open_other": [], "closed": []}}}}
    new = _gsnap(**{"INC 1": _gview(["a"])})
    for a_, b_ in ((old, new), (new, old)):
        with pytest.raises(snapshot_cli.NotComparable):
            snapshot_cli.moves(a_, b_)
    a, b = write(tmp_path, "a.json", old), write(tmp_path, "b.json", new)
    assert snapshot_cli.main(["moves", a, b]) == 2
    assert "not comparable" in capsys.readouterr().err


# ---------------------------------------------------------------- take reads the store once

class CallLog:
    """Records every call made on the wrapped store as (method, frozen args, frozen kwargs)."""

    def __init__(self, inner):
        self._inner = inner
        self.calls: list[tuple] = []

    def __getattr__(self, name):
        attr = getattr(self._inner, name)
        if name == "now" or not callable(attr):
            return attr

        def call(*args, **kwargs):
            self.calls.append((name, snapshot_cli._freeze(args),
                               snapshot_cli._freeze(sorted(kwargs.items()))))
            return attr(*args, **kwargs)
        return call


def _take_text(store, monkeypatch, tmp_path, *extra) -> str:
    monkeypatch.setattr(snapshot_cli, "_store_from_env", lambda: (store, None))
    out = tmp_path / f"take{len(extra)}.json"
    assert snapshot_cli.main(["take", "--project", P, "--out", str(out), *extra]) == 0
    return out.read_text(encoding="utf-8")


def _unwrapped_take_text(store, **changes) -> str:
    """Today's `take` before the memo: every view built straight on the store."""
    views = ViewService(store, P)
    snap = snapshot_cli.snapshot(snapshot_cli._rebuild(views, **changes), USER)
    return json.dumps(snap, indent=2, sort_keys=True)


def _take_fixture(memory_store):
    store, _co_open, _co_closed = group_store(memory_store)
    switch(store)
    return store


def test_take_through_memo_is_byte_identical_to_unwrapped(memory_store, monkeypatch, tmp_path):
    store = _take_fixture(memory_store)
    assert _take_text(store, monkeypatch, tmp_path) == _unwrapped_take_text(store)


def test_take_reads_each_store_method_once(memory_store, monkeypatch, tmp_path, capsys):
    store = _take_fixture(memory_store)
    before = CallLog(store)
    _unwrapped_take_text(before)
    log = CallLog(store)
    _take_text(log, monkeypatch, tmp_path)
    repeated = {c for c in log.calls if log.calls.count(c) > 1}
    assert repeated == set()
    assert all(c[0].startswith(snapshot_cli.READ_PREFIXES) for c in log.calls)  # never writes
    # the stored RFIs are read in bulk, not one round trip per RFI
    assert sum(1 for c in log.calls if c[0] == "get_rfi") == 0
    assert len(log.calls) < len(before.calls)
    assert re.search(r"took \d+\.\d s", capsys.readouterr().out)
