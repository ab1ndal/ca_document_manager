"""Submittal routes (submittals plan, Task 10): find, detail, stored files and the two download
routes (`backend.app_submittals`), the views/{view} routes resolved by the view's kind (rows,
by-name view, decisions), NYA internal columns per kind, the download audit and the admin
activity words. InMemoryStore + FakeSource (tests.test_sync_submittals); never live ACC.
The RFI routes are pinned by the existing tests and the golden file."""
from __future__ import annotations

import dataclasses
import io
import json
import zipfile
from datetime import datetime, timezone

import pytest

from backend import access, conditions_cli
from backend import log_layouts as LL
from backend import sync_submittals as ss
from backend import views as views_mod
from backend import internal_columns as ic
from backend.sources.submittals import SourceError, SubmittalFile
from backend.submittal_revisions import row_key
from backend.sync import NO_PICK_CHECK
from tests import fixtures as fx
from tests.test_app import (ADMIN_AUTH, AUTH, BASE, OUTSIDER_AUTH, PM_AUTH, P)
from tests.test_app_conditions_submittal import _env
from tests.test_sync_submittals import FakeSource, NYA_U, OTHER_U, env as setup_project, rec, rev, task

UTC = timezone.utc
BY = "admin@nya.com"
SID = "5b1d0c9e-1111-4a4a-8c8c-000000000001"     # with NYA, title tag INC 3 -> included
SID2 = "5b1d0c9e-1111-4a4a-8c8c-000000000002"    # with NYA, tag only in the description
SID3 = "5b1d0c9e-1111-4a4a-8c8c-000000000003"    # someone else's (never with NYA)
# their table rows (one per revision; the seeded records are at revision 1)
KEY, KEY2, KEY3 = (row_key(s, 1) for s in (SID, SID2, SID3))
ATT1, ATT2 = "f0a1b2c3-9999-4e4e-aaaa-0000000000a1", "f0a1b2c3-9999-4e4e-aaaa-0000000000a2"
URL = "https://oss-signed.example-bucket.s3.amazonaws.com/{ref}?X-Amz-Signature=secret"
BODIES = {ATT1: b"%PDF shop drawings", ATT2: b"%PDF calcs"}
R1 = fx.RFI_05887["id"]


class FileSource(FakeSource):
    """FakeSource with downloads: `download_url` resolves a listed file to a signed URL."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.download_error: Exception | None = None

    def download_url(self, source_id, ref):
        self._call("download_url", (source_id, ref))
        if self.download_error is not None:
            raise self.download_error
        f = next((f for f in self.files(source_id) if f.ref == ref), None)
        if f is None:
            raise SourceError("not_found", status=404, body="attachment not listed")
        return URL.format(ref=ref), f.name


def sfile(ref, name, category="for_review", revision=1, uploaded=True):
    return SubmittalFile(ref=ref, name=name, category=category, revision=revision,
                         uploaded=uploaded, review_task=False,
                         modified=datetime(2026, 11, 21, tzinfo=UTC))


FILES = {SID: (sfile(ATT1, "Shop drawings.pdf"), sfile(ATT2, "Calcs.pdf", "submission"))}


def records():
    return [rec(SID, ball=[("user", NYA_U), ("company", "C1")], number="00280",
                title="INC3 - Steel shop drawings", manager=("company", "C1")),
            dataclasses.replace(rec(SID2, ball=[("user", NYA_U)], number="00281",
                                    title="Doors"), description="for INC 3"),
            rec(SID3, ball=[("user", OTHER_U)], number="00282", title="INC 3 Paint")]


def boot(env, recs=None, *, revisions=None, files=None, seed_views=True):
    """Store the records through a full sync, point the app's source at the same fake and
    let the client stream signed URLs from BODIES."""
    revisions = revisions if revisions is not None else {
        SID: (rev(1, [task("user", NYA_U, "in_progress"), task("company", "C1")]),)}
    src = FileSource(recs if recs is not None else records(), revisions=revisions,
                     files=FILES if files is None else files)
    res = ss.run_submittal_sync(src, env.store, P, "full", expect_platform=NO_PICK_CHECK,
                                now=env.clock)
    assert res["status"] in ("ok", "warning"), res
    if seed_views:
        code, _ = conditions_cli.seed_submittal_views(env.store, P, confirm=True)
        assert code == 0
    env.src = src
    env.app.state.registry.source_factory = lambda _client: src
    env.app.state.registry.invalidate(P)
    env.streamed = []

    def iter_signed_url(url, chunk_size=1024 * 1024, *, deadline=None):
        env.streamed.append(url)
        ref = url.split("/")[-1].split("?")[0]
        yield BODIES[ref]
    env.acc.iter_signed_url = iter_signed_url
    return src


@pytest.fixture
def senv(clock):
    env = _env(clock)
    boot(env)
    return env


@pytest.fixture(autouse=True)
def _fresh_caches():
    for cache in (views_mod.GROUP_CACHE, views_mod.ROW_MEMOS, views_mod.ROW_SNAPSHOTS,
                  views_mod.PARTY_FACTS):
        cache.clear()
    views_mod.GENERATIONS.clear()
    views_mod.INTERNAL_STAMPS.clear()
    views_mod.HEALTH_CACHE.clear()
    yield


def audits(env, action):
    return [a for a in env.store.list_audit(P, limit=1000) if a["action"] == action]


def strings(obj, path=()):
    """Every (path, string) of a JSON body."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from strings(v, (*path, k))
    elif isinstance(obj, list):
        for v in obj:
            yield from strings(v, path)
    elif isinstance(obj, str):
        yield path, obj


def file_refs(env, sid=SID):
    r = env.http.get(f"{BASE}/submittals/{sid}/attachments", headers=AUTH)
    assert r.status_code == 200, r.text
    return {f["name"]: f["ref"] for f in r.json()["files"]}


def rows(env, view="sub-inc-3", headers=AUTH, **params):
    q = "&".join(f"{k}={v}" for k, v in {"group": "all", **params}.items())
    r = env.http.get(f"{BASE}/views/{view}/rows?{q}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def row_of(body, sid):
    return next(x for b in ("items", "review", "rejected") for x in body[b] if x["id"] == sid)


# ====================================================================== find / detail

def test_find_submittals_route(senv):
    r = senv.http.get(f"{BASE}/submittals/find?number=00280", headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.json() == {"items": [{"id": KEY, "number": "00280", "revision": 1,
                                   "revisionLabel": "00280 rev 1",
                                   "title": "INC3 - Steel shop drawings", "state": "In review",
                                   "group": "with_nya", "match": "exact"}]}
    # someone else's item is found too (the find is not a view), with no group
    [other] = senv.http.get(f"{BASE}/submittals/find?number=00282",
                            headers=AUTH).json()["items"]
    assert other["id"] == KEY3 and other["group"] is None
    for bad in ("", "x" * 101):
        r = senv.http.get(f"{BASE}/submittals/find?number={bad}", headers=AUTH)
        assert (r.status_code, r.json()["error"]) == (400, "bad_number")
    senv.store.set_item_kinds(P, ["rfi"], BY)
    r = senv.http.get(f"{BASE}/submittals/find?number=00280", headers=AUTH)
    assert (r.status_code, r.json()["error"]) == (404, "kind_not_enabled")


def test_find_skips_ignored_and_unnumbered(clock):
    env = _env(clock)
    boot(env, [rec(SID, ball=[("user", NYA_U)], number="00290", state="void"),
               rec(SID2, ball=[("user", NYA_U)], number=None, title="00290 unnumbered"),
               rec(SID3, ball=[("user", NYA_U)], number="00291")], revisions={},
         seed_views=False)
    got = env.http.get(f"{BASE}/submittals/find?number=0029", headers=AUTH).json()["items"]
    assert [i["id"] for i in got] == [KEY3]


def test_submittal_detail_route_no_ids(senv):
    detail = senv.http.get(f"{BASE}/submittals/{SID}", headers=AUTH)
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["submittal"]["number"] == "00280"
    assert [f["name"] for f in body["files"]] == ["Shop drawings.pdf", "Calcs.pdf"]
    files = senv.http.get(f"{BASE}/submittals/{SID}/attachments", headers=AUTH).json()
    assert [(f["name"], f["category"], f["revision"]) for f in files["files"]] == [
        ("Shop drawings.pdf", "For review", 1), ("Calcs.pdf", "Submission", 1)]
    assert set(files["files"][0]) == {"ref", "name", "category", "revision", "uploaded"}
    found = senv.http.get(f"{BASE}/submittals/find?number=00280", headers=AUTH).json()
    raw_ids = (NYA_U, OTHER_U, "C1", "C-NYA", ATT1, ATT2, "t-user", "t-company", "st-1")
    for payload in (body, files, found):
        for path, text in strings(payload):
            if path and path[-1] in ("id", "submittalId") and text in (SID, KEY):
                continue  # the row's / item's own id: what the detail and download routes take
            assert SID not in text, (path, text)
            assert not any(raw in text for raw in raw_ids if len(raw) > 2), (path, text)
            assert text not in ("C1",), (path, text)
            assert "urn:" not in text and "https://" not in text, (path, text)
    assert '"raw"' not in json.dumps(body) and "source" not in body["submittal"]
    before = len(senv.src.log)
    senv.http.get(f"{BASE}/submittals/{SID}/attachments", headers=AUTH)
    assert len(senv.src.log) == before  # the list is the stored one: no source call


def test_submittal_detail_404_ignored(clock):
    env = _env(clock)
    void, draft, private, gone = (f"5b1d0c9e-2222-4a4a-8c8c-00000000000{i}" for i in range(4))
    boot(env, [rec(void, ball=[("user", NYA_U)], state="void"),
               rec(draft, ball=[("user", NYA_U)], state="draft"),
               rec(private, ball=[("user", NYA_U)]), rec(gone, ball=[("user", NYA_U)]),
               rec(SID, ball=[("user", NYA_U)])], revisions={}, seed_views=False)
    env.store.set_submittal_detail_error(P, private, "forbidden", inaccessible=True,
                                         now=clock())
    env.store.mark_submittals_deleted(P, {gone}, now=clock())
    # an item of another project is not this project's
    setup_project(env.store, "p-other")
    other = FileSource([rec("only-there", ball=[("user", NYA_U)])])
    ss.run_submittal_sync(other, env.store, "p-other", "full", expect_platform=NO_PICK_CHECK,
                          now=clock)
    assert env.http.get(f"{BASE}/submittals/{SID}", headers=AUTH).status_code == 200
    for sid in (void, draft, private, gone, "only-there", "nope"):
        for path in (f"/submittals/{sid}", f"/submittals/{sid}/attachments"):
            r = env.http.get(f"{BASE}{path}", headers=AUTH)
            assert r.status_code == 404, (sid, path, r.text)


# ====================================================================== files

def _file_calls(env, headers, ref):
    return [env.http.get(f"{BASE}/submittals/{SID}/attachments", headers=headers),
            env.http.post(f"{BASE}/submittals/{SID}/attachments/zip", headers=headers),
            env.http.post(f"{BASE}/submittals/{SID}/attachments/file", headers=headers,
                          json={"ref": ref})]


def test_submittal_attachments_need_export(senv, monkeypatch):
    refs = file_refs(senv)
    for r in _file_calls(senv, OUTSIDER_AUTH, refs["Calcs.pdf"]):
        assert r.status_code == 403, r.text
    policy = dict(access._POLICY)
    policy[("staff", True)] = policy[("staff", True)] - {"export"}
    monkeypatch.setattr(access, "_POLICY", policy)
    for r in _file_calls(senv, AUTH, refs["Calcs.pdf"]):
        assert (r.status_code, r.json()) == (403, {"error": "forbidden"}), r.text
    # viewing stays open: detail and find need only `view`
    assert senv.http.get(f"{BASE}/submittals/{SID}", headers=AUTH).status_code == 200
    assert senv.http.get(f"{BASE}/submittals/find?number=00280",
                         headers=AUTH).status_code == 200
    assert senv.src.names("download_url") == [] and senv.streamed == []


def test_submittal_download_audited(senv):
    refs = file_refs(senv)
    r = senv.http.post(f"{BASE}/submittals/{SID}/attachments/file", headers=AUTH,
                       json={"ref": refs["Calcs.pdf"]})
    assert r.status_code == 200, r.text
    assert r.content == BODIES[ATT2]
    assert "Calcs.pdf" in r.headers["content-disposition"]
    [row] = audits(senv, "attachments_downloaded")
    assert row["detail"] == {"itemKind": "submittal", "itemId": SID, "kind": "file",
                             "files": 1, "names": ["Calcs.pdf"]}
    z = senv.http.post(f"{BASE}/submittals/{SID}/attachments/zip", headers=AUTH)
    assert z.status_code == 200, z.text
    with zipfile.ZipFile(io.BytesIO(z.content)) as zf:
        assert sorted(zf.namelist()) == ["00280/Calcs.pdf", "00280/Shop drawings.pdf"]
        assert zf.read("00280/Shop drawings.pdf") == BODIES[ATT1]
    rows_ = audits(senv, "attachments_downloaded")
    zrow = next(a for a in rows_ if a["detail"]["kind"] == "zip")
    assert {k: zrow["detail"][k] for k in ("itemKind", "itemId", "kind", "files")} == {
        "itemKind": "submittal", "itemId": SID, "kind": "zip", "files": 2}
    assert sorted(zrow["detail"]["names"]) == ["Calcs.pdf", "Shop drawings.pdf"]
    text = json.dumps([a["detail"] for a in rows_])
    assert "https" not in text and "X-Amz" not in text and ATT1 not in text
    # the admin activity log words it
    entries = senv.http.get("/api/admin/audit?action=attachments_downloaded",
                            headers=ADMIN_AUTH).json()["entries"]
    assert any(e["summary"] == "Downloaded 1 attachments of Submittal 00280" for e in entries)


def test_zip_resolves_fresh_listing(senv):
    refs = file_refs(senv)
    senv.src.file_map[SID] = (FILES[SID][1],)  # "Shop drawings.pdf" gone from the source
    r = senv.http.post(f"{BASE}/submittals/{SID}/attachments/file", headers=AUTH,
                       json={"ref": refs["Shop drawings.pdf"]})
    assert (r.status_code, r.json()) == (404, {"error": "file_gone"})
    for bad in ("not-a-ref", ""):
        r = senv.http.post(f"{BASE}/submittals/{SID}/attachments/file", headers=AUTH,
                           json={"ref": bad})
        assert r.status_code in (404, 422), r.text
    z = senv.http.post(f"{BASE}/submittals/{SID}/attachments/zip", headers=AUTH,
                       json={"refs": [refs["Shop drawings.pdf"]]})
    assert (z.status_code, z.json()) == (404, {"error": "file_gone"})
    # the whole zip is the fresh listing
    z = senv.http.post(f"{BASE}/submittals/{SID}/attachments/zip", headers=AUTH)
    with zipfile.ZipFile(io.BytesIO(z.content)) as zf:
        assert zf.namelist() == ["00280/Calcs.pdf"]
    assert not audits(senv, "attachments_downloaded")[1:]  # only the zip delivered


def test_download_unavailable_409(senv):
    refs = file_refs(senv)
    senv.src.download_error = SourceError("forbidden", status=403,
                                          body="OSS refused: bucket wip.dm.prod key x")
    r = senv.http.post(f"{BASE}/submittals/{SID}/attachments/file", headers=AUTH,
                       json={"ref": refs["Calcs.pdf"]})
    assert (r.status_code, r.json()) == (409, {"error": "download_unavailable"})
    z = senv.http.post(f"{BASE}/submittals/{SID}/attachments/zip", headers=AUTH)
    assert (z.status_code, z.json()) == (409, {"error": "download_unavailable"})
    assert audits(senv, "attachments_downloaded") == []


def test_private_source_error_text_admin_only(senv):
    refs = file_refs(senv)
    senv.src.download_error = SourceError("forbidden", status=403,
                                          body="OSS refused: bucket wip.dm.prod key x")
    for headers in (AUTH, PM_AUTH):
        r = senv.http.post(f"{BASE}/submittals/{SID}/attachments/file", headers=headers,
                           json={"ref": refs["Calcs.pdf"]})
        assert r.json() == {"error": "download_unavailable"}
        assert "wip.dm" not in r.text
    r = senv.http.post(f"{BASE}/submittals/{SID}/attachments/file", headers=ADMIN_AUTH,
                       json={"ref": refs["Calcs.pdf"]})
    assert r.status_code == 409
    assert r.json()["error"] == "download_unavailable" and "wip.dm.prod" in r.json()["detail"]
    # a listing failure the same way
    senv.src.file_map[SID] = SourceError("failed", status=500, body="upstream text 123")
    r = senv.http.post(f"{BASE}/submittals/{SID}/attachments/zip", headers=AUTH)
    assert r.status_code in (409, 502) and "upstream" not in r.text
    r = senv.http.post(f"{BASE}/submittals/{SID}/attachments/zip", headers=ADMIN_AUTH)
    assert "upstream text 123" in r.json()["detail"]


def test_submittal_zip_not_gzipped(senv):
    refs = file_refs(senv)
    gz = {**AUTH, "Accept-Encoding": "gzip"}
    for r in (senv.http.post(f"{BASE}/submittals/{SID}/attachments/zip", headers=gz),
              senv.http.post(f"{BASE}/submittals/{SID}/attachments/file", headers=gz,
                             json={"ref": refs["Calcs.pdf"]})):
        assert r.status_code == 200, r.text
        assert "content-encoding" not in r.headers
        assert int(r.headers["content-length"]) == len(r.content)
    # a JSON answer of the same family still is (the detail is over 1 KB)
    d = senv.http.get(f"{BASE}/submittals/{SID}", headers=gz)
    assert d.headers.get("content-encoding") == "gzip"
    assert json.loads(d.content)["submittal"]["number"] == "00280"


# ====================================================================== decisions

def test_decide_on_submittal_view(senv):
    body = rows(senv)
    assert body["hasReview"] is True
    assert [r["id"] for r in body["items"]] == [KEY]
    row = row_of(body, KEY2)
    assert row in body["review"]
    gen_rfi = senv.store.view_generation(P)
    gen_sub = senv.store.view_generation(P, "submittal")
    decide = {"rfiId": KEY2, "decision": "accepted", "expectedVersion": None,
              "signature": row["signature"]}
    r = senv.http.post(f"{BASE}/views/sub-inc-3/decisions", headers=AUTH, json=decide)
    assert r.status_code == 200, r.text
    assert r.json()["bucket"] == "items"
    d = senv.store.get_view_decision(P, "sub-inc-3", KEY2)
    assert d is not None and d.decision == "accepted"
    assert senv.store.view_generation(P) == gen_rfi
    assert senv.store.view_generation(P, "submittal") != gen_sub
    r = senv.http.post(f"{BASE}/views/sub-inc-3/decisions", headers=AUTH, json=decide)
    assert r.status_code == 409, r.text
    # an RFI id on the submittal view is not one of its items
    r = senv.http.post(f"{BASE}/views/sub-inc-3/decisions", headers=AUTH,
                       json={**decide, "rfiId": R1})
    assert r.status_code == 409, r.text
    # a bare submittal id never decides (one decision per revision row)
    r = senv.http.post(f"{BASE}/views/sub-inc-3/decisions", headers=AUTH,
                       json={**decide, "rfiId": SID2, "expectedVersion": d.version})
    assert r.status_code == 409, r.text
    assert senv.store.get_view_decision(P, "sub-inc-3", SID2) is None


def test_submittal_decision_read_your_writes(senv, monkeypatch):
    monkeypatch.setattr(views_mod, "GENERATION_TTL_SECONDS", 1.0)
    first = senv.http.get(f"{BASE}/views/sub-inc-3?kind=submittal&group=all", headers=AUTH)
    assert first.status_code == 200, first.text
    row = row_of(first.json(), KEY2)
    assert row["decision"] is None
    r = senv.http.post(f"{BASE}/views/sub-inc-3/decisions", headers=AUTH,
                       json={"rfiId": KEY2, "decision": "rejected", "expectedVersion": None,
                             "signature": row["signature"]})
    assert r.status_code == 200, r.text
    again = senv.http.get(f"{BASE}/views/sub-inc-3?kind=submittal&group=all", headers=AUTH)
    after = again.json()
    assert [x["id"] for x in after["rejected"]] == [KEY2]
    assert row_of(after, KEY2)["decision"] == "rejected"
    # the by-name route without the kind stays on RFIs (no submittal view by that name)
    assert senv.http.get(f"{BASE}/views/sub-inc-3", headers=AUTH).status_code == 404


def test_submittal_decision_audit_kind(senv):
    row = row_of(rows(senv), KEY2)
    r = senv.http.post(f"{BASE}/views/sub-inc-3/decisions", headers=AUTH,
                       json={"rfiId": KEY2, "decision": "accepted", "expectedVersion": None,
                             "signature": row["signature"]})
    assert r.status_code == 200, r.text
    [audit] = audits(senv, "decision_set")
    assert audit["detail"] == {"view": "sub-inc-3", "rfi": KEY2, "from": None,
                               "to": "accepted", "itemKind": "submittal"}
    entries = senv.http.get("/api/admin/audit?action=decision_set",
                            headers=ADMIN_AUTH).json()["entries"]
    view_name = senv.store.get_view_def(P, "sub-inc-3")["name"]
    assert entries[0]["summary"].startswith("Accepted Submittal 00281 rev 1 in ")
    assert view_name in entries[0]["summary"]
    # an RFI decision's detail is today's (no itemKind)
    rfi_rows = senv.http.get(f"{BASE}/views/inc-3/rows?group=all", headers=AUTH).json()
    target = next((x for x in rfi_rows["review"]), None)
    if target is not None:
        r = senv.http.post(f"{BASE}/views/inc-3/decisions", headers=AUTH,
                           json={"rfiId": target["id"], "decision": "accepted",
                                 "expectedVersion": None, "signature": target["signature"]})
        assert r.status_code == 200, r.text
        rfi_audit = next(a for a in audits(senv, "decision_set")
                         if a["detail"].get("view") == "inc-3")
        assert rfi_audit["detail"] == {"view": "inc-3", "rfi": target["id"], "from": None,
                                       "to": "accepted"}


# ====================================================================== internal columns

def create(env, headers=PM_AUTH, **body):
    body = {"name": "Engr", "type": "text", "scope": "project", **body}
    return env.http.post(f"{BASE}/internal-columns", headers=headers, json=body)


def list_on(env, view_id, *keys):
    v = env.store.get_view_def(P, view_id)
    cols = [*v["columns"], *({"key": k, "enabled": True} for k in keys)]
    return env.store.update_view(P, view_id, {"columns": cols}, v["version"], BY)


def put(env, value, *, view="sub-inc-3", item=KEY, column="engr", expected=None,
        headers=AUTH):
    return env.http.put(f"{BASE}/views/{view}/internal-values", headers=headers, json={
        "rfiId": item, "columnId": column, "value": value, "expectedVersion": expected})


def test_internal_column_kind_route_rules(senv):
    r = create(senv, itemKind="bogus")
    assert r.status_code == 400, r.text
    senv.store.set_item_kinds(P, ["rfi"], BY)
    r = create(senv, itemKind="submittal")
    assert (r.status_code, r.json()["error"]) == (404, "kind_not_enabled")
    assert senv.http.get(f"{BASE}/internal-columns?kind=submittal",
                         headers=AUTH).status_code == 404
    assert senv.http.get(f"{BASE}/internal-columns?kind=bogus", headers=AUTH).status_code == 400


def test_internal_column_on_submittal_view(senv):
    r = create(senv, itemKind="submittal")
    assert r.status_code == 201, r.text
    column = r.json()["column"]
    assert column["itemKind"] == "submittal" and column["key"] == "nya:engr"
    list_on(senv, "sub-inc-3", "nya:engr")
    w = put(senv, "AB")
    assert w.status_code == 200, w.text
    body = rows(senv, fields="title,nya:engr")
    assert row_of(body, KEY)["nya:engr"] == "AB"
    assert "internalStamp" in body
    d = senv.http.get(f"{BASE}/views/sub-inc-3/internal-values?rfiId={KEY}", headers=AUTH)
    assert d.status_code == 200, d.text
    assert [(f["key"], f["value"]) for f in d.json()["fields"]] == [("nya:engr", "AB")]
    [audit] = audits(senv, "internal_value_set")
    assert audit["detail"]["itemKind"] == "submittal"
    assert audit["detail"]["itemNumber"] == "00280 rev 1" and audit["detail"]["rfi"] == KEY
    assert "rfiNumber" not in audit["detail"]
    entries = senv.http.get("/api/admin/audit?action=internal_value_set",
                            headers=ADMIN_AUTH).json()["entries"]
    assert entries[0]["summary"].startswith(
        'Set NYA column "Engr" on Submittal 00280 rev 1')
    # the RFI side never lists it
    rfi_cols = senv.http.get(f"{BASE}/internal-columns", headers=AUTH).json()["columns"]
    assert "nya:engr" not in [c["key"] for c in rfi_cols]
    sub_cols = senv.http.get(f"{BASE}/internal-columns?kind=submittal",
                             headers=AUTH).json()["columns"]
    assert [c["key"] for c in sub_cols] == ["nya:engr"]
    # an RFI id on the submittal column -> 404; an item the view does not list -> 409
    assert put(senv, "CD", item=R1).status_code == 404
    assert put(senv, "CD", item=KEY3).status_code == 409
    assert put(senv, "CD", item=SID).status_code == 409  # a bare id is no table row
    # the admin's value list names the submittal
    vals = senv.http.get(f"{BASE}/internal-columns/engr/values", headers=PM_AUTH).json()
    assert [(v["itemNumber"], v["value"]) for v in vals["values"]] == [("00280 rev 1", "AB")]
    assert "rfiNumber" not in vals["values"][0]
    # the refresh carries the submittal NYA stamp too
    ref = senv.http.post(f"{BASE}/views/refresh?kind=submittal", headers=AUTH).json()
    assert ref.get("internalStamp") == body["internalStamp"]


def test_internal_column_on_derived_filtered_view(senv):
    senv.store.merge_people(P, {NYA_U: "Nia Young"}, "export")
    view = senv.http.post(f"{BASE}/views?kind=submittal", headers=PM_AUTH, json={
        "name": "Nia's", "visibility": "shared", "query": "", "kind": "submittal",
        "filter": {"v": 1, "kind": "submittal",
                   "root": {"field": "ballInCourt", "op": "contains", "values": ["Nia"]}},
        "base_filter": None})
    assert view.status_code == 201, view.text
    vid = view.json()["id"]
    c = create(senv, scope="view", viewId=vid, name="Hot")
    assert c.status_code == 201, c.text
    assert c.json()["column"]["itemKind"] == "submittal"  # the owning view's kind
    list_on(senv, vid, "nya:hot")
    assert put(senv, "yes", view=vid, column="hot").status_code == 200
    d = senv.http.get(f"{BASE}/views/{vid}/internal-values?rfiId={KEY}", headers=AUTH)
    assert d.json()["fields"][0]["value"] == "yes"
    r = put(senv, "no", view=vid, column="hot", item=KEY3)  # ball with someone else
    assert (r.status_code, r.json()["error"]) == (409, "not_in_view")


def test_column_kind_mismatch_refused(senv):
    rfi_col = create(senv, name="Hot")
    assert rfi_col.status_code == 201 and rfi_col.json()["column"]["itemKind"] == "rfi"
    sub_col = create(senv, name="Engr", itemKind="submittal")
    assert sub_col.status_code == 201
    r = put(senv, "x", column="hot")  # an RFI column on a submittal view
    assert (r.status_code, r.json()["error"]) == (409, "column_not_in_view")
    r = put(senv, "x", view="inc-3", item=R1, column="engr")  # the reverse
    assert (r.status_code, r.json()["error"]) == (409, "column_not_in_view")
    # listing an RFI column on a submittal view is refused by the view write
    v = senv.store.get_view_def(P, "sub-inc-3")
    with pytest.raises(ValueError, match="foreign_internal_column"):
        senv.store.update_view(P, "sub-inc-3",
                               {"columns": [*v["columns"], {"key": "nya:hot"}]},
                               v["version"], BY)
    # a view-scope column of another kind than its view -> refused at create
    r = create(senv, name="Odd", scope="view", viewId="sub-inc-3", itemKind="rfi")
    assert (r.status_code, r.json()["error"]) == (409, "column_not_in_view")


def test_submittal_preset_beside_rfi_column(senv):
    """The Submittals log preset next to UCSF's RFI "Addl Notes" (same names, other kind)."""
    sub_log = LL.SUBMITTAL_LOG
    senv.store.set_config(P, LL.CONFIG_KEY, ["inc3-log", sub_log.id])
    rfi_notes = create(senv, name="Addl Notes", type="notes")
    assert rfi_notes.status_code == 201
    v = senv.store.get_view_def(P, "sub-inc-3")
    r = senv.http.post(f"{BASE}/views/sub-inc-3/internal-columns/preset", headers=PM_AUTH,
                       json={"layout": sub_log.id, "version": v["version"]})
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["skipped"] == []
    assert sorted(c["name"] for c in out["created"]) == ["Addl Notes", "Bluebeam Studio",
                                                         "Drawing/ Spec Impact", "Engr",
                                                         "INFO/NMA/ ACD"]
    assert all(c["itemKind"] == "submittal" for c in out["created"])
    sub_keys = {c["name"]: c["key"] for c in out["created"]}
    lay = senv.http.get(f"{BASE}/views/sub-inc-3/log-layouts", headers=AUTH).json()
    sub_lay = next(x for x in lay["layouts"] if x["id"] == sub_log.id)
    assert sub_lay["mapping"]["Addl Notes"] == {"key": sub_keys["Addl Notes"]}
    rfi_key = rfi_notes.json()["column"]["key"]
    assert json.dumps({"key": rfi_key}) not in json.dumps(sub_lay)
    assert all(p["onView"] for p in sub_lay["presetColumns"])


def test_rfi_view_never_lists_submittal_column(senv):
    sub = create(senv, name="Addl Notes", type="notes", itemKind="submittal").json()["column"]
    rfi = create(senv, name="Hot").json()["column"]
    rfi_view = senv.store.get_view_def(P, "inc-3")
    sub_view = senv.store.get_view_def(P, "sub-inc-3")
    assert not ic.may_list(sub, rfi_view) and ic.may_list(sub, sub_view)
    assert not ic.may_list(rfi, sub_view) and ic.may_list(rfi, rfi_view)
    keys = [c["key"] for c in senv.http.get(f"{BASE}/internal-columns",
                                            headers=AUTH).json()["columns"]]
    assert sub["key"] not in keys and rfi["key"] in keys
    keys = [c["key"] for c in senv.http.get(f"{BASE}/internal-columns?kind=submittal",
                                            headers=AUTH).json()["columns"]]
    assert sub["key"] in keys and rfi["key"] not in keys
    # the RFI view's INC 3 log preset: "Addl Notes" is not on it (the submittal one is not)
    lay = senv.http.get(f"{BASE}/views/inc-3/log-layouts", headers=AUTH).json()
    inc3 = next(x for x in lay["layouts"] if x["id"] == "inc3-log")
    notes = next(p for p in inc3["presetColumns"] if p["name"] == "Addl Notes")
    assert notes["onView"] is False
    assert sub["key"] not in json.dumps(inc3)
    # the RFI view's rows never carry the submittal column's values
    r = senv.http.get(f"{BASE}/views/inc-3/rows?group=all&fields=title,{sub['key']}",
                      headers=AUTH)
    assert r.status_code == 200 and sub["key"] not in r.text


# ====================================================================== export audit (Task 13)

def test_export_audit_submittal(senv):
    body = {"kind": "submittal_log", "view": "INC 3", "group": "all", "rows": 9,
            "itemKind": "submittal"}
    r = senv.http.post(f"{BASE}/audit/export", headers=AUTH, json=body)
    assert r.status_code == 200 and r.json() == {"ok": True}
    (a,) = audits(senv, "rfis_exported")
    assert a["detail"] == body
    r = senv.http.post(f"{BASE}/audit/export", headers=AUTH,
                       json={"kind": "excel", "view": "All submittals", "rows": 3,
                             "itemKind": "submittal"})
    assert r.status_code == 200
    assert senv.http.post(f"{BASE}/audit/export", headers=AUTH,
                          json={"kind": "excel", "rows": 1, "itemKind": "bogus"}).status_code == 422
    from backend import admin_portal as ap
    names = ap.AuditNames(projects={}, rfis={}, views={}, fields={}, options={})
    text = ap.audit_summary(a, names)
    assert text == "Exported 9 submittals to the Submittals log"


def test_export_audit_rfi_unchanged(senv):
    body = {"kind": "excel", "view": "INC 3", "group": "with_nya", "rows": 42}
    r = senv.http.post(f"{BASE}/audit/export", headers=AUTH, json=body)
    assert r.status_code == 200
    (a,) = audits(senv, "rfis_exported")
    assert a["detail"] == body
    r = senv.http.post(f"{BASE}/audit/export", headers=AUTH, json={**body, "itemKind": "rfi"})
    assert r.status_code == 200
    assert audits(senv, "rfis_exported")[0]["detail"] == body


def test_export_audit_submittal_needs_the_kind_on(clock):
    from tests.test_app import make
    env = make(clock)
    r = env.http.post(f"{BASE}/audit/export", headers=AUTH,
                      json={"kind": "excel", "view": "x", "rows": 1, "itemKind": "submittal"})
    assert r.status_code == 404 and r.json()["error"] == "kind_not_enabled"


# ====================================================================== per revision rows

def _two_revisions(clock):
    """SID at revision 2 (NYA on both rounds), a file per revision."""
    env = _env(clock)
    files = {SID: (sfile(ATT1, "Shop drawings.pdf", revision=1),
                   sfile(ATT2, "Calcs.pdf", "submission", revision=2))}
    boot(env, [rec(SID, revision=2, ball=[("user", NYA_U)], number="00280",
                   title="INC3 - Steel shop drawings")],
         revisions={SID: (rev(1, [task("user", NYA_U, "completed")]),
                          rev(2, [task("user", NYA_U, "in_progress")]))},
         files=files)
    return env


def test_detail_route_accepts_row_key(clock):
    env = _two_revisions(clock)
    for key, focus in ((row_key(SID, 1), 1), (row_key(SID, 2), 2), (SID, 2)):
        r = env.http.get(f"{BASE}/submittals/{key}", headers=AUTH)
        assert r.status_code == 200, (key, r.text)
        body = r.json()
        assert (body["focusRevision"], body["currentRevision"]) == (focus, 2), key
        assert [x["revision"] for x in body["revisionRows"]] == [1, 2]
        assert {x["id"] for x in body["revisionRows"]} == {row_key(SID, 1), row_key(SID, 2)}
        assert body["involvement"] is not None
        flagged = {f["name"] for f in body["files"] if f.get("thisRevision")}
        assert flagged == {"Shop drawings.pdf" if focus == 1 else "Calcs.pdf"}, key


def test_attachments_route_accepts_row_key(clock):
    env = _two_revisions(clock)
    r = env.http.get(f"{BASE}/submittals/{row_key(SID, 1)}/attachments", headers=AUTH)
    assert r.status_code == 200, r.text
    files = r.json()["files"]
    # the item's files, the focus revision's flagged
    assert [(f["name"], f["thisRevision"]) for f in files] == [
        ("Shop drawings.pdf", True), ("Calcs.pdf", False)]
    bare = env.http.get(f"{BASE}/submittals/{SID}/attachments", headers=AUTH).json()["files"]
    assert [f["name"] for f in bare] == ["Shop drawings.pdf", "Calcs.pdf"]
    assert all("thisRevision" not in f for f in bare)


def test_malformed_row_key_404(clock):
    env = _two_revisions(clock)
    for key in (f"{SID}~x", f"~1", f"{SID}~", f"{SID}~-1", row_key(SID, 7)):
        for path in (f"/submittals/{key}", f"/submittals/{key}/attachments"):
            r = env.http.get(f"{BASE}{path}", headers=AUTH)
            assert r.status_code == 404, (key, path, r.text)
        r = env.http.post(f"{BASE}/submittals/{key}/attachments/zip", headers=AUTH)
        assert r.status_code == 404, (key, r.text)


# ====================================================================== NYA values per revision

def _carry_env(clock, *, notes=True):
    """SID at revision 2 (both rows listed in sub-inc-3), project columns Engr (+ Notes)."""
    env = _two_revisions(clock)
    assert create(env, itemKind="submittal").status_code == 201
    keys = ["nya:engr"]
    if notes:
        assert create(env, name="Notes", itemKind="submittal").status_code == 201
        keys.append("nya:notes")
    list_on(env, "sub-inc-3", *keys)
    return env


def carry(env, item, view="sub-inc-3", headers=AUTH):
    return env.http.post(f"{BASE}/views/{view}/internal-values/carry-forward",
                         headers=headers, json={"itemId": item})


def undo(env, item, cells, view="sub-inc-3"):
    return env.http.post(f"{BASE}/views/{view}/internal-values/carry-forward/undo",
                         headers=AUTH, json={"itemId": item, "cells": cells})


def cell_of(env, item, column):
    return env.store.get_internal_cell(P, [column], item).get(column) or {}


def test_internal_value_per_revision_row(clock):
    env = _carry_env(clock, notes=False)
    k1, k2 = row_key(SID, 1), row_key(SID, 2)
    since = clock()
    assert put(env, "AB", item=k1).status_code == 200
    assert put(env, "CD", item=k2).status_code == 200
    body = rows(env, fields="title,nya:engr")
    assert (row_of(body, k1)["nya:engr"], row_of(body, k2)["nya:engr"]) == ("AB", "CD")
    got = env.store.internal_changes_since(P, ["engr"], since, 100, None)
    assert {(c["itemId"], c["value"]) for c in got} == {(k1, "AB"), (k2, "CD")}


def test_internal_value_bare_id_refused(clock):
    env = _carry_env(clock, notes=False)
    r = put(env, "AB", item=SID)
    assert (r.status_code, r.json()["error"]) == (409, "not_in_view")


def test_internal_values_list_names_revision(clock):
    env = _carry_env(clock, notes=False)
    assert put(env, "AB", item=row_key(SID, 1)).status_code == 200
    r = env.http.get(f"{BASE}/internal-columns/engr/values", headers=PM_AUTH)
    assert r.status_code == 200, r.text
    [v] = r.json()["values"]
    assert v["itemNumber"] == "00280 rev 1"


def test_carry_forward_copies_into_empty_cells(clock, monkeypatch):
    env = _carry_env(clock)
    k1, k2 = row_key(SID, 1), row_key(SID, 2)
    assert put(env, "AB", item=k1).status_code == 200
    assert put(env, "x", item=k1, column="notes").status_code == 200
    assert put(env, "y", item=k2, column="notes").status_code == 200
    forgets = []
    import backend.app_internal as ai
    real = ai.forget_internal_stamp
    monkeypatch.setattr(ai, "forget_internal_stamp", lambda pid: (forgets.append(pid),
                                                                  real(pid)))
    r = carry(env, k2)
    assert r.status_code == 200, r.text
    engr = cell_of(env, k2, "engr")
    assert r.json() == {"copied": [{"column": "engr", "version": engr["version"]}],
                        "skippedFilled": 1, "skippedLocked": 0, "fromRevision": 1}
    assert forgets == [P]
    assert engr["value"] == "AB" and cell_of(env, k2, "notes")["value"] == "y"
    copied = [a for a in audits(env, "internal_value_set") if a["detail"].get("copiedFrom")]
    assert [(a["detail"]["rfi"], a["detail"]["copiedFrom"], a["detail"]["itemNumber"])
            for a in copied] == [(k2, k1, "00280 rev 2")]


def test_carry_forward_into_cleared_cell(clock):
    env = _carry_env(clock, notes=False)
    k1, k2 = row_key(SID, 1), row_key(SID, 2)
    assert put(env, "AB", item=k1).status_code == 200
    w = put(env, "zz", item=k2)
    c = put(env, None, item=k2, expected=w.json()["version"])
    assert c.status_code == 200, c.text
    r = carry(env, k2)
    assert r.status_code == 200, r.text
    assert [x["column"] for x in r.json()["copied"]] == ["engr"]
    assert r.json()["skippedFilled"] == 0
    assert cell_of(env, k2, "engr")["value"] == "AB"


def test_carry_forward_skips_locked_cell(clock):
    env = _carry_env(clock, notes=False)
    k1, k2 = row_key(SID, 1), row_key(SID, 2)
    assert put(env, "AB", item=k1).status_code == 200
    got = env.http.post(f"{BASE}/views/sub-inc-3/cell-locks", headers=PM_AUTH, json={
        "itemId": k2, "columnId": "engr", "session": "sessionBBBBBBBBBBBB2"})
    assert got.status_code == 200, got.text
    r = carry(env, k2)
    assert r.status_code == 200, r.text
    assert (r.json()["copied"], r.json()["skippedLocked"]) == ([], 1)
    assert cell_of(env, k2, "engr").get("value") is None


def test_carry_forward_lock_race(clock, monkeypatch):
    from backend.errors import CellLocked
    env = _carry_env(clock, notes=False)
    k1, k2 = row_key(SID, 1), row_key(SID, 2)
    assert put(env, "AB", item=k1).status_code == 200

    def locked(*a, **kw):  # the lock taken between the read and the write
        raise CellLocked({"holderName": "Pat"})
    monkeypatch.setattr(env.store, "set_internal_value", locked)
    r = carry(env, k2)
    assert r.status_code == 200, r.text
    assert (r.json()["copied"], r.json()["skippedLocked"]) == ([], 1)


def test_carry_forward_needs_previous_listed_row(clock):
    env = _carry_env(clock, notes=False)
    r = carry(env, row_key(SID, 1))  # the first row: nothing before it
    assert (r.status_code, r.json()["error"]) == (409, "no_previous_revision")
    assert (carry(env, SID).status_code, carry(env, SID).json()["error"]) == (409, "not_in_view")


def test_carry_forward_skips_unlisted_revision(clock):
    """The source is the highest listed revision below, not necessarily the one before."""
    env = _env(clock)
    boot(env, [rec(SID, revision=3, ball=[("user", NYA_U)], number="00280",
                   title="INC3 - Steel shop drawings")],
         revisions={SID: (rev(1, [task("user", NYA_U, "completed")]),
                          rev(2, [task("user", OTHER_U, "completed")]),
                          rev(3, [task("user", NYA_U, "in_progress")]))})
    assert create(env, itemKind="submittal").status_code == 201
    list_on(env, "sub-inc-3", "nya:engr")
    body = rows(env)
    listed = {x["id"] for b in ("items", "review", "rejected") for x in body[b]}
    assert listed == {row_key(SID, 1), row_key(SID, 3)}
    assert put(env, "AB", item=row_key(SID, 1)).status_code == 200
    r = carry(env, row_key(SID, 3))
    assert r.status_code == 200, r.text
    assert r.json()["fromRevision"] == 1 and len(r.json()["copied"]) == 1


def test_carry_forward_undo(clock):
    env = _carry_env(clock)
    k1, k2 = row_key(SID, 1), row_key(SID, 2)
    assert put(env, "AB", item=k1).status_code == 200
    assert put(env, "x", item=k1, column="notes").status_code == 200
    copied = carry(env, k2).json()["copied"]
    assert {c["column"] for c in copied} == {"engr", "notes"}
    notes = next(c for c in copied if c["column"] == "notes")
    assert put(env, "mine", item=k2, column="notes",
               expected=notes["version"]).status_code == 200  # changed since the copy
    r = undo(env, k2, copied)
    assert r.status_code == 200, r.text
    assert [c["column"] for c in r.json()["cleared"]] == ["engr"]
    assert (r.json()["skippedChanged"], r.json()["skippedLocked"]) == (1, 0)
    assert cell_of(env, k2, "engr")["value"] is None
    assert cell_of(env, k2, "notes")["value"] == "mine"


def test_carry_forward_rfi_view_404(clock):
    env = _carry_env(clock, notes=False)
    assert carry(env, row_key(SID, 2), view="inc-3").status_code == 404
    assert undo(env, row_key(SID, 2), [{"column": "engr", "version": 1}],
                view="inc-3").status_code == 404


# ====================================================================== review fixes

def test_carry_forward_same_value_race_not_undone(clock, monkeypatch):
    """Someone fills the empty target with the same value between the read and the copy:
    their write is never claimed as the copy's (so Undo can never clear it)."""
    env = _carry_env(clock, notes=False)
    k1, k2 = row_key(SID, 1), row_key(SID, 2)
    assert put(env, "AB", item=k1).status_code == 200
    real = env.store.set_internal_value

    def raced(*a, **kw):
        real(P, column_id="engr", rfi_id=k2, value="AB", expected_version=None, by="other",
             by_name="Pat", audit={}, ignore_locks=True)
        monkeypatch.setattr(env.store, "set_internal_value", real)
        return real(*a, **kw)
    monkeypatch.setattr(env.store, "set_internal_value", raced)
    r = carry(env, k2)
    assert r.status_code == 200, r.text
    assert (r.json()["copied"], r.json()["skippedFilled"]) == ([], 1)
    assert cell_of(env, k2, "engr")["value"] == "AB"


def test_carry_forward_skips_hidden_columns(clock):
    """Only the columns the view shows are copied (a hidden cell is never filled)."""
    env = _carry_env(clock)
    k1, k2 = row_key(SID, 1), row_key(SID, 2)
    assert put(env, "AB", item=k1).status_code == 200
    assert put(env, "x", item=k1, column="notes").status_code == 200

    def hide(key):
        v = env.store.get_view_def(P, "sub-inc-3")
        cols = [{**c, "enabled": False} if c.get("key") == key else c for c in v["columns"]]
        env.store.update_view(P, "sub-inc-3", {"columns": cols}, v["version"], BY)

    hide("nya:notes")
    r = carry(env, k2)
    assert r.status_code == 200, r.text
    copied = r.json()["copied"]
    assert [c["column"] for c in copied] == ["engr"]
    assert cell_of(env, k2, "notes").get("value") is None
    hide("nya:engr")  # Undo still reaches a column hidden after the copy
    assert [c["column"] for c in undo(env, k2, copied).json()["cleared"]] == ["engr"]


def test_noncanonical_row_key_refused(clock):
    """A key such as SID~02 names no row: never an alias of SID~2."""
    env = _carry_env(clock, notes=False)
    alias = f"{SID}~02"
    r = put(env, "AB", item=alias)
    assert r.status_code in (404, 409), r.text
    assert cell_of(env, row_key(SID, 2), "engr").get("value") is None
    assert cell_of(env, alias, "engr").get("value") is None
    assert env.http.get(f"{BASE}/submittals/{alias}", headers=AUTH).status_code == 404
    got = env.http.post(f"{BASE}/views/sub-inc-3/cell-locks", headers=AUTH, json={
        "itemId": alias, "columnId": "engr", "session": "sessionAAAAAAAAAAAA1"})
    assert got.status_code != 200, got.text


def test_bare_id_values_never_read(clock):
    """A value keyed by the bare submittal id (written before migration 26) is kept in place
    but never surfaces: not in live catch-up, not in the column values list."""
    env = _carry_env(clock, notes=False)
    since = clock()
    env.store.set_internal_value(P, column_id="engr", rfi_id=SID, value="OLD",
                                 expected_version=None, by=BY, by_name="Old", audit={},
                                 ignore_locks=True)
    assert put(env, "AB", item=row_key(SID, 1)).status_code == 200
    got = env.store.internal_changes_since(P, ["engr"], since, 100, None)
    assert [c["itemId"] for c in got] == [row_key(SID, 1)]
    assert env.store.internal_cells(P, [("engr", SID)], None) == {}
    r = env.http.get(f"{BASE}/internal-columns/engr/values", headers=PM_AUTH)
    assert [v["itemNumber"] for v in r.json()["values"]] == ["00280 rev 1"]
    assert cell_of(env, SID, "engr")["value"] == "OLD"  # kept, never deleted


def test_detail_listed_per_view(clock, monkeypatch):
    """With ?view= each revision row is listed only when that view lists it (scope, filter,
    base), as the carry-forward source; without it, mark and group only."""
    from backend.views import ViewService
    env = _two_revisions(clock)
    k1 = row_key(SID, 1)
    real = ViewService.listed_in_view
    monkeypatch.setattr(ViewService, "listed_in_view",
                        lambda self, view, key: key != k1 and real(self, view, key))
    url = f"{BASE}/submittals/{row_key(SID, 2)}"
    plain = env.http.get(url, headers=AUTH).json()["revisionRows"]
    assert [x["listed"] for x in plain] == [True, True]
    per_view = env.http.get(f"{url}?view=sub-inc-3", headers=AUTH)
    assert per_view.status_code == 200, per_view.text
    assert [x["listed"] for x in per_view.json()["revisionRows"]] == [False, True]
    # an unknown view: judged by mark and group only, never an error
    other = env.http.get(f"{url}?view=nope", headers=AUTH).json()["revisionRows"]
    assert [x["listed"] for x in other] == [True, True]


def test_view_search_by_revision_label(clock):
    env = _two_revisions(clock)

    def ids(body):
        return {x["id"] for b in ("items", "review", "rejected") for x in body[b]}
    assert ids(rows(env, q="00280")) == {row_key(SID, 1), row_key(SID, 2)}
    assert ids(rows(env, q="00280 rev 1")) == {row_key(SID, 1)}
    assert ids(rows(env, q="00280 REV 2")) == {row_key(SID, 2)}
