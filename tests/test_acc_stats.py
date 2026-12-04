import pytest

from backend.acc import stats
from backend.acc.client import RATE_PAUSE
from tests.fakes import FakeHttp
from tests.test_acc_client import PID, make_client


@pytest.fixture(autouse=True)
def _reset():
    stats.reset()
    RATE_PAUSE.reset()
    yield
    stats.reset()
    RATE_PAUSE.reset()


def test_template_replaces_ids_keeps_api_version():
    base = "https://developer.api.autodesk.com/"
    assert stats.template(base + "construction/rfis/v3/projects/abc-123/rfis/r-9/activities?limit=50") \
        == "construction/rfis/v3/projects/{id}/rfis/{id}/activities"
    assert stats.template(base + "data/v1/projects/b.x/versions/urn%3Aa%3Fversion%3D1") \
        == "data/v1/projects/{id}/versions/{id}"
    assert stats.template(base + "oss/v2/buckets/wip.dm.prod/objects/abc.pdf/signeds3download") \
        == "oss/v2/buckets/{id}/objects/{id}/signeds3download"
    assert stats.template("https://s3.example/file?X-Amz-Signature=secret") == "external"


def test_calls_and_retries_are_counted_without_ids():
    http = FakeHttp()
    seq = iter([(503, None), (200, {"ok": 1})])
    http.route("GET", "/rfis/x", lambda *_: next(seq))
    client = make_client(http)
    before = stats.calls_by_project(PID)
    assert client.rfi_detail("x") == {"ok": 1}
    delta = stats.diff(before, stats.calls_by_project(PID))
    assert delta == {"GET construction/rfis/v3/projects/{id}/rfis/{id}": 2}
    snap = stats.snapshot()
    assert {(c["status"], c["n"]) for c in snap["calls"]} == {("503", 1), ("200", 1)}
    assert snap["retries"][0]["n"] == 1
    assert all(not c["path"].endswith("/x") for c in snap["calls"])  # no rfi id in keys
    assert snap["totals"]["semaphore_acquires"] == 2


def test_gave_up_is_counted_and_logged(caplog):
    http = FakeHttp().route("GET", "/rfis/x", lambda *_: (503, None))
    client = make_client(http)
    with caplog.at_level("WARNING"):
        with pytest.raises(Exception):
            client.rfi_detail("x")
    assert stats.snapshot()["totals"]["gave_up"] == 1
    assert any("gave up" in r.getMessage() for r in caplog.records)
