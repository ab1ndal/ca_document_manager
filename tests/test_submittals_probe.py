"""The submittals probe's pure parts (plan Task 0): GET-only guard, call cap, anonymizer,
signed-URL shape, report shaping. A fake ACC built on the documented-example fixtures; no
network, no database."""
import copy
import json
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import unquote

import pytest

from backend import submittals_probe as sp
from backend.errors import AccAuthExpired, AccError

FIX = Path(__file__).parent / "fixtures" / "submittals"
UTC = timezone.utc
NOW = datetime(2026, 12, 5, 12, tzinfo=UTC)
SECRET = "X-Amz-Signature=deadbeefSECRET"


def fx(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def page(rows, params):
    off = int((params or {}).get("offset", 0))
    lim = int((params or {}).get("limit", 50))
    return {"pagination": {"limit": lim, "offset": off, "totalResults": len(rows)},
            "results": copy.deepcopy(rows[off:off + lim])}


class FakeAcc:
    """`AccClient.request` stand-in: routes GET paths to documented-example payloads."""

    def __init__(self, *, private_status=403, admin_status=403, signed=True):
        self.calls = []
        self.items = fx("items_page.json")["results"]
        self.private_status = private_status
        self.admin_status = admin_status
        atts = fx("attachments.json")["results"]
        if signed:
            atts = copy.deepcopy(atts)
            atts[0]["uploadUrn"] = "urn:adsk.objects:os.object:wip.dm.prod/abc-1.pdf"
        self.atts = atts

    def __call__(self, method, path, *, params=None, pause=None):
        assert method == "GET"
        self.calls.append((path, dict(params or {})))
        params = params or {}
        if path.startswith("oss/v2/"):
            return {"url": "https://cdn.us.oss.api.autodesk.com/obj?" + SECRET}
        if path.startswith("construction/admin/") or path.startswith("hq/"):
            raise AccError(self.admin_status, '{"detail": "forbidden"}')
        base, _, sub = path.partition("/projects/")
        sub = unquote(sub.split("/", 1)[1])
        if sub == "users/me":
            return fx("users_me.json")
        if sub == "metadata":
            return fx("metadata.json")
        if sub == "responses":
            return page(fx("responses.json")["results"], params)
        if sub in ("item-types", "specs", "packages"):
            rows = {"item-types": [{"id": "type-shop", "value": "Shop Drawings"}],
                    "specs": [{"id": "spec-0953", "identifier": "09-5300",
                               "title": "Acoustical Ceilings"}],
                    "packages": [{"id": "pkg-1", "identifier": "P1",
                                  "title": "Ceilings package"}]}[sub]
            return page(rows, params)
        if sub == "items":
            flt = params.get("filter[stateId]")
            if flt == "bogus":
                raise AccError(400, '{"detail": "Invalid value for stateId"}')
            rows = self.items
            if flt is not None:
                want = set(flt) if isinstance(flt, list) else set(flt.split(","))
                rows = [r for r in rows if r["stateId"] in want]
            if "filter[statusId]" in params:
                rows = []
            if "filter[updatedAt]" in params:
                a, b = params["filter[updatedAt]"].split("..")
                rows = [r for r in rows if a <= r["updatedAt"][:10] <= b]
            return page(rows, params)
        parts = sub.split("/")
        if parts[0] == "items" and len(parts) == 2:
            if parts[1] == "private-1":
                raise AccError(self.private_status, '{"detail": "no access"}')
            for r in self.items:
                if r["id"] == parts[1]:
                    return copy.deepcopy(r)
            raise AccError(404, '{"detail": "not found"}')
        if parts[0] == "items" and parts[2] == "revisions":
            return page(fx("revisions.json")["results"] if parts[1] == "item-0001" else [],
                        params)
        if parts[0] == "items" and parts[2] == "steps" and len(parts) == 3:
            if parts[1] != "item-0001":
                return page([], params)
            return page(fx("steps.json")["results"], params)
        if parts[0] == "items" and parts[-1] == "tasks":
            return page(fx("tasks.json")["results"], params)
        if parts[0] == "items" and parts[2] == "attachments":
            return page(self.atts if parts[1] == "item-0001" else [], params)
        raise AccError(404, "no route")


def make_probe(fake=None, *, opts=None, max_calls=600, stored_user="user-nya-1"):
    fake = fake or FakeAcc()
    t = sp.ProbeTransport(fake, "proj-1", max_calls=max_calls)
    ctx = sp.ProbeContext(project_id="p1", platform_id="proj-1", hub_id="b.hub-1",
                          region="US", stored_user_id=stored_user,
                          people={"user-gc-1": "Gina Contractor"},
                          user_companies={"user-gc-1": "Acme Builders"})
    return sp.Probe(t, ctx, opts or sp.ProbeOptions(), now=lambda: NOW), fake


# ---------------------------------------------------------------- GET-only guard

def test_assert_get():
    sp.assert_get("GET")
    sp.assert_get("get")
    for m in ("POST", "PATCH", "DELETE", "PUT"):
        with pytest.raises(sp.NotAGet):
            sp.assert_get(m)


def test_transport_refuses_non_get_before_sending():
    sent = []
    t = sp.ProbeTransport(lambda *a, **k: sent.append(a) or {}, "proj-1")
    for m in ("POST", "PATCH", "DELETE"):
        with pytest.raises(sp.NotAGet):
            t._call(m, "items", None, api="submittals", project=None)
    assert sent == [] and t.calls == 0


def test_transport_get_path_and_errors():
    seen = []

    def request(method, path, *, params=None, pause=None):
        seen.append((method, path, pause))
        raise AccError(403, "nope")
    t = sp.ProbeTransport(request, "b/x", submittals_pause="P")
    a = t.get("items/1")
    assert (a.status, a.ok, a.text) == (403, False, "nope")
    assert seen == [("GET", "construction/submittals/v2/projects/b%2Fx/items/1", "P")]
    t.get("construction/admin/v1/projects/x/companies", api="raw")
    assert seen[-1] == ("GET", "construction/admin/v1/projects/x/companies", None)
    assert t.statuses[403] == 2


def test_transport_auth_expired_propagates():
    def request(*a, **k):
        raise AccAuthExpired()
    with pytest.raises(AccAuthExpired):
        sp.ProbeTransport(request, "p").get("items")


def test_call_cap():
    t = sp.ProbeTransport(lambda *a, **k: {}, "p", max_calls=2)
    t.get("a")
    t.get("b")
    with pytest.raises(sp.CallBudgetExceeded):
        t.get("c")
    assert t.calls == 2


def test_each_call_takes_a_rate_token():
    taken = []
    t = sp.ProbeTransport(lambda *a, **k: {}, "p", take=lambda: taken.append(1))
    t.get("a")
    t.get("b", api="raw")
    assert len(taken) == 2


class _Session:
    def __init__(self):
        self.sent = []

    def request(self, method, url, **kw):
        self.sent.append((method, url))
        self.kw = kw
        return "resp"


def test_get_only_session():
    inner = _Session()
    s = sp.GetOnlySession(inner, "https://token")
    assert s.request("GET", "https://x/items") == "resp"
    assert s.request("POST", "https://token", data={"grant_type": "refresh_token"}) == "resp"
    assert s.token_refreshes == 1
    assert inner.kw["allow_redirects"] is False  # a redirected refresh never re-POSTs
    for method, url, data in (("POST", "https://x/search", {}),
                              ("POST", "https://token", {"grant_type": "authorization_code"}),
                              ("PATCH", "https://x/items/1", None),
                              ("DELETE", "https://x/items/1", None)):
        with pytest.raises(sp.NotAGet):
            s.request(method, url, data=data)
    assert [m for m, _ in inner.sent] == ["GET", "POST"]


# ---------------------------------------------------------------- anonymizer

def test_anonymizer_stable_fakes_and_enums_kept():
    an = sp.Anonymizer(known={"NYAUSER123": "user-nya-1"})
    item = {"id": "3f2a9c1e-1b2c-4d5e-8f90-1234567890ab", "stateId": "rev", "statusId": "2",
            "manager": "GCUSER9999", "managerType": "1", "subcontractor": "c-uuid-7777",
            "subcontractorType": "2", "ballInCourtUsers": ["NYAUSER123"],
            "watchers": [{"id": "ROLE-55555", "userType": "3"}],
            "createdBy": "GCUSER9999", "revision": 2, "isFileUploaded": "true"}
    out = an.anonymize(item, "item")
    assert out["id"] == "item-0001"
    assert out["manager"] == out["createdBy"] == "user-0001"
    assert out["subcontractor"] == "company-0001"
    assert out["ballInCourtUsers"] == ["user-nya-1"]
    assert out["watchers"] == [{"id": "role-0001", "userType": "3"}]
    assert (out["stateId"], out["statusId"], out["revision"], out["managerType"]) == \
        ("rev", "2", 2, "1")
    again = an.anonymize({"itemId": "3f2a9c1e-1b2c-4d5e-8f90-1234567890ab"})
    assert again["itemId"] == "item-0001"  # same real value -> same fake, across payloads


def test_anonymizer_keeps_field_names_and_fakes_ball_in_court():
    """The live probe turned `createdAt` into `id-0011dAt` (a permission id `create` was faked
    and then replaced inside keys) and kept a real id in `ballInCourt`: keys stay ACC's field
    names, `ballInCourt` ids are faked like `ballInCourtUsers`."""
    an = sp.Anonymizer()
    out = an.anonymize({"permittedActions": [{"id": "create"}], "createdAt": "2024-01-01",
                        "createdBy": "REALUSER01", "ballInCourt": ["REALUSER02"]}, "item")
    assert {"createdAt", "createdBy", "ballInCourt"} <= set(out)
    assert out["ballInCourt"] == ["user-0002"] and out["createdBy"] == "user-0001"


def test_anonymizer_strips_urls_urns_emails_names_text():
    an = sp.Anonymizer(names=["UCSF Mission Bay", "Acme Builders"])
    payload = {
        "title": "UCSF Mission Bay INC 3 steel by Acme Builders",
        "description": "Call jane@acme.com, see https://acc.autodesk.com/x?y=1 INC 4",
        "uploadUrn": "urn:adsk.objects:os.object:bucket/key.pdf",
        "revisionsFoldersUrns": ["urn:adsk.wipprod:fs.folder:co.abc"],
        "email": "Jane.Doe@acme.com", "name": "Jane Doe",
        "note2": "url https://bucket.s3.amazonaws.com/f?X-Amz-Signature=abc&X-Amz-Date=1",
        "ref": "4b1c2d3e-0000-4111-8222-123456789abc",
        "results": [{"id": "att-real-1", "name": "Shop Drawing Rev 2.PDF"}],
        "packageTitle": "Zenith Rebar Supply", "specTitle": "Zenith Steel Erectors",
        "items": [{"title": "INC5 - Zenith Hoods Shop Drawings - L6"}],
    }
    out = an.anonymize(payload, "att")
    text = json.dumps(out)
    assert sp.fixture_leaks(text) == []
    for real in ("UCSF", "Acme", "jane", "Jane", "amazonaws", "bucket"):
        assert real not in text
    assert "INC 3" in out["title"]
    assert "Zenith" not in text  # item / package / spec titles carry vendor names
    assert out["packageTitle"].startswith("title-") and out["specTitle"].startswith("title-")
    assert out["items"][0]["title"].startswith("INC5 - title-")  # the leading tag kept
    assert out["description"].startswith("text-") and "INC 4" in out["description"]
    assert out["uploadUrn"] == "urn-stripped"
    assert out["email"].startswith("email-")
    assert sp.FAKE_UUID_RE.fullmatch(out["ref"])
    assert out["results"][0]["name"].startswith("file-") and \
        out["results"][0]["name"].endswith(".pdf")


def test_anonymizer_same_email_same_fake():
    an = sp.Anonymizer()
    a = an.anonymize({"email": "A@B.com"})
    b = an.anonymize({"text": "write to a@b.com"})
    assert a["email"] in b["text"]


def test_fixture_leaks_on_real_shapes():
    assert sp.fixture_leaks('{"id": "item-0001"}') == []
    assert sp.fixture_leaks('{"u": "https://x"}') == ["a URL"]


# ---------------------------------------------------------------- pure helpers

def test_signed_url_shape_keeps_no_secret():
    shape = sp.signed_url_shape("https://cdn.us.oss.api.autodesk.com/a/b?" + SECRET)
    assert shape == {"scheme": "https", "hostSuffix": "autodesk.com", "adapterAccepts": True}
    assert sp.signed_url_shape("http://evil.example.net/x")["adapterAccepts"] is False


def test_key_fill_top_and_nested():
    kf = sp.key_fill([{"a": "2026-01-01", "b": None, "o": {"x": 1}, "watchers": [{"id": "u"}]},
                      {"a": "", "b": 3, "o": {"x": None}}])
    assert kf["sampleSize"] == 2
    assert kf["keys"]["a"] == {"filled": 1, "type": "date"}
    assert kf["keys"]["b"] == {"filled": 1, "type": "number"}
    assert kf["nested"] == {"o.x": {"filled": 1, "type": "number"}}  # party lists not nested


def test_updated_filter_verdict():
    items = [{"updatedAt": "2026-12-05T03:00:00Z"},  # UTC 12-05, Pacific 12-04
             {"updatedAt": "2026-12-05T20:00:00Z"}]
    d = date(2026, 12, 5)
    assert sp.updated_filter_verdict(items, d, d, 2, 10)["match"] == "UTC"
    assert sp.updated_filter_verdict(items, d, d, 1, 10)["match"] == "Pacific"
    assert sp.updated_filter_verdict(items, d, d, 10, 10)["match"] == "ignored"


# ---------------------------------------------------------------- the probe end to end (fake)

def test_probe_report_shape_without_inputs():
    probe, fake = make_probe()
    report = probe.run()
    assert set(report["checks"]) == {str(n) for n in range(1, 21)}
    allowed = {sp.ANSWERED, sp.PARTIAL, sp.NEEDS_INPUT, "skipped", "error"}
    assert all(c["status"] in allowed for c in report["checks"].values())
    assert report["checks"]["5"]["status"] == sp.NEEDS_INPUT
    assert report["checks"]["11"]["status"] == sp.NEEDS_INPUT
    assert report["checks"]["6"]["answer"]["rows"] == len(fake.items)
    assert report["calls"]["total"] == len(fake.calls) <= sp.MAX_CALLS
    for key in ("A1", "A2", "A6", "A7", "A8", "A10", "S1", "S5", "S7", "T1", "T2", "C3",
                "V2", "D1", "R1", "R4"):
        assert key in report["assumptions"], key
    assert report["assumptions"]["S1"]["verdict"] == sp.HOLDS
    # the live payloads: the revisions list never holds the current revision (A7 wrong)
    assert report["assumptions"]["A7"]["verdict"] == sp.WRONG
    assert report["assumptions"]["T2"]["verdict"] == sp.NEEDS_INPUT
    assert report["notes"] == []
    text = sp.format_report(report)
    assert "check  1" in text and "check 20" in text


def test_probe_never_keeps_the_signed_url():
    probe, _ = make_probe()
    report = probe.run()
    blob = json.dumps(report, default=str) + json.dumps(probe.fixtures, default=str)
    assert "SECRET" not in blob and "X-Amz" not in blob
    assert report["checks"]["4"]["answer"]["shape"]["hostSuffix"] == "autodesk.com"


def test_probe_with_inputs():
    opts = sp.ProbeOptions(nya_items=("item-0001",), private_item="private-1",
                           responded_item="item-0001", tool_off_project="other-proj")
    probe, fake = make_probe(opts=opts)
    report = probe.run()
    assert report["checks"]["11"]["answer"]["privateStatus"] == 403
    assert report["assumptions"]["A12"]["verdict"] == sp.HOLDS  # 403 private, 404 unknown
    assert report["checks"]["5"]["status"] == sp.ANSWERED
    assert "error_private.json" in probe.fixtures
    assert any("other-proj" in p for p, _ in fake.calls)


def test_probe_stops_cleanly_at_the_call_cap():
    probe, fake = make_probe(max_calls=5)
    report = probe.run()
    assert len(fake.calls) == 5
    assert any("call cap" in n for n in report["notes"])
    assert set(report["checks"]) == {str(n) for n in range(1, 21)}


def test_probe_fixtures_anonymize_clean():
    probe, _ = make_probe(opts=sp.ProbeOptions(private_item="private-1"))
    probe.run()
    expected = {"items_page.json", "item.json", "revisions.json", "steps.json",
                "tasks.json", "attachments.json", "responses.json",
                "metadata.json", "users_me.json", "error_bad_filter.json", "item_keys.json",
                "error_private.json"}
    assert set(probe.fixtures) == expected
    an = sp.Anonymizer(known={"user-nya-1": "user-nya-1"}, names=["Acme Builders"])
    fixtures, report = sp.anonymized_outputs(probe, an)
    for name, body in fixtures.items():
        assert sp.fixture_leaks(json.dumps(body)) == [], name
    assert sp.fixture_leaks(json.dumps(report, default=str)) == []
    # the step fixtures are what ACC sent: the probe's fetched tasks are not added to them
    assert fixtures["steps.json"]["results"][0]["tasks"] == \
        an.anonymize(fx("steps.json"), "step")["results"][0]["tasks"]


def test_write_fixtures_refuses_leaks(tmp_path):
    written, refused = sp.write_fixtures({"a.json": {"x": 1}, "b.json": {"u": "x@y.com"}},
                                         tmp_path)
    assert written == ["a.json"] and refused and refused[0].startswith("b.json")
    assert not (tmp_path / "b.json").exists()


def test_main_refuses_non_local_host(monkeypatch, capsys):
    class S:
        pg_host = "nya-codesearch-cus.postgres.database.azure.com"
    from backend import settings as settings_mod
    monkeypatch.setattr(settings_mod.Settings, "from_env", classmethod(lambda cls, **k: S()))
    assert sp.main(["--project", "p1", "--anonymize"]) == 2
    assert "not a local database" in capsys.readouterr().err


def test_main_refuses_raw_fixtures_under_tests(capsys):
    assert sp.main(["--project", "p1", "--out", str(FIX)]) == 2
    assert "must be anonymized" in capsys.readouterr().err


def test_anonymizer_keeps_short_enum_ids():
    meta = {"statuses": [{"id": "1", "value": "Open"}, {"id": "12", "value": "Void"}],
            "responses": [{"id": "3", "categoryId": "2", "value": "Revise"}]}
    assert sp.Anonymizer().anonymize(copy.deepcopy(meta), "meta") == meta
