"""Attachment zip / single-file downloads against a real AccClient over fake HTTP."""
import io
import threading
import time
import zipfile

import pytest

from backend import attachments as att
from backend.errors import AccAuthExpired, AccError, DownloadTooLarge, NotFound
from tests.fakes import FakeHttp
from tests.test_acc_client import FOLDER, make_client


def folder_http(names, *, page_size=2, sizes=None, fail=(), s3_delay=0.0, auth_fail=()):
    """A folder of files `names` (paged by `page_size`), each version `v<i>` stored at
    `bucket/o<i>`, S3 body `body-<i>`. `fail`: indexes whose S3 GET returns 500;
    `auth_fail`: indexes whose version call returns 401 twice (-> AccAuthExpired)."""
    sizes = sizes or {}
    stats = {"active": 0, "max": 0}
    lock = threading.Lock()

    def contents(method, url, headers, params, json, data):
        page = int((params or {}).get("page[number]", 0))
        chunk = list(enumerate(names))[page * page_size:(page + 1) * page_size]
        body = {"data": [{"type": "items", "id": f"urn:item:{i}",
                          "attributes": {"displayName": n},
                          "relationships": {"tip": {"data": {"id": f"v{i}"}}}}
                         for i, n in chunk],
                "included": [{"type": "versions", "id": f"v{i}",
                              "attributes": {"storageSize": sizes[i]}}
                             for i, _ in chunk if i in sizes]}
        if (page + 1) * page_size < len(names):
            body["links"] = {"next": {"href": f"https://x/contents?page%5Bnumber%5D={page + 1}"}}
        return 200, body

    def version(method, url, headers, params, json, data):
        i = int(url.rsplit("/v", 1)[1])
        if i in auth_fail:
            return 401, {}
        return 200, {"data": {"relationships": {"storage": {"data": {
            "id": f"urn:adsk.objects:os.object:bucket/o{i}"}}}}}

    def signed(method, url, headers, params, json, data):
        i = int(url.split("/objects/o", 1)[1].split("/", 1)[0])
        return 200, {"url": f"https://s3.example/o{i}?sig=x"}

    def s3(method, url, headers, params, json, data):
        i = int(url.split("/o", 1)[1].split("?", 1)[0])
        with lock:
            stats["active"] += 1
            stats["max"] = max(stats["max"], stats["active"])
        try:
            time.sleep(s3_delay)
            if i in fail:
                return 500, b"err", {}
            return 200, f"body-{i}".encode(), {}
        finally:
            with lock:
                stats["active"] -= 1

    http = FakeHttp()
    http.route("GET", "/contents", contents)
    http.route("GET", "/versions/", version)
    http.route("GET", "signeds3download", signed)
    http.route("GET", "s3.example", s3)
    http.route("POST", "authentication/v2/token", lambda *_: (400, {"error": "invalid_grant"}))
    return http, stats


def read_zip(fileobj):
    with zipfile.ZipFile(io.BytesIO(fileobj.read())) as zf:
        return {n: zf.read(n) for n in zf.namelist()}


def zip_of(http, folder="05887", **kw):
    client = make_client(http)
    files = client.folder_files(FOLDER)
    out, size = att.build_zip(client, files, folder, **kw)
    assert size > 0
    with out:
        return read_zip(out)


# ---------------------------------------------------------------- names / refs

def test_unique_names_dedupes_case_insensitively_and_sanitizes():
    assert att.unique_names(["A.pdf", "a.pdf", "A.pdf", "x/y.pdf", "", "README"]) == [
        "A.pdf", "a (2).pdf", "A (3).pdf", "x_y.pdf", "Unnamed file", "README"]
    assert att.unique_names(["n (2).pdf", "n.pdf", "n.pdf"]) == ["n (2).pdf", "n.pdf", "n (3).pdf"]


def test_refs_are_opaque_and_resolve_by_name_and_occurrence():
    files = [{"name": "A.pdf", "versionId": "v0"}, {"name": "B.pdf", "versionId": "v1"},
             {"name": "A.pdf", "versionId": "v2"}]
    refs = att.file_refs(f["name"] for f in files)
    assert len(set(refs)) == 3 and not any("v" in r and "A.pdf" in r for r in refs)
    assert [att.find_file(files, r)["versionId"] for r in refs] == ["v0", "v1", "v2"]
    for bad in ("", "not-base64!!", att.file_refs(["C.pdf"])[0], att.file_refs(["A.pdf"] * 3)[2],
                "WyJBLnBkZiIsLTFd"):  # ["A.pdf",-1]
        assert att.find_file(files, bad) is None
    listed = att.listing([{"name": "A.pdf", "versionId": "v0", "size": 5, "modifiedAt": None}])
    assert listed == [{"name": "A.pdf", "ref": refs[0], "size": 5, "modifiedAt": None}]


# ---------------------------------------------------------------- zip

def test_zip_has_every_file_of_every_page_deduped():
    http, _ = folder_http(["Sheet.pdf", "Photo.jpg", "Sheet.pdf", "Notes.txt", "sheet.PDF"])
    entries = zip_of(http)
    assert entries == {
        "05887/Sheet.pdf": b"body-0", "05887/Photo.jpg": b"body-1",
        "05887/Sheet (2).pdf": b"body-2", "05887/Notes.txt": b"body-3",
        "05887/sheet (3).PDF": b"body-4"}
    assert sum(1 for c in http.calls if "/contents" in c["url"]) == 3  # all pages read


def test_zip_concurrency_is_bounded():
    http, stats = folder_http([f"f{i}.pdf" for i in range(8)], page_size=10, s3_delay=0.05)
    assert len(zip_of(http, concurrency=3)) == 8
    assert 1 < stats["max"] <= 3


def test_zip_partial_failure_lists_missing_files():
    http, _ = folder_http(["A.pdf", "B.pdf", "C.pdf"], fail={1})
    entries = zip_of(http)
    assert set(entries) == {"05887/A.pdf", "05887/C.pdf", "05887/missing files.txt"}
    text = entries["05887/missing files.txt"].decode()
    assert "- B.pdf" in text and "500" not in text and "s3.example" not in text


def test_zip_every_file_failing_raises_acc_error():
    http, _ = folder_http(["A.pdf", "B.pdf"], fail={0, 1})
    with pytest.raises(AccError):
        zip_of(http)


def test_zip_auth_expired_stops_download():
    http, _ = folder_http(["A.pdf", "B.pdf"], auth_fail={0})
    with pytest.raises(AccAuthExpired):
        zip_of(http, concurrency=1)


def test_zip_limits_checked_before_fetching():
    http, _ = folder_http([f"f{i}.pdf" for i in range(4)], page_size=10)
    with pytest.raises(DownloadTooLarge) as ei:
        zip_of(http, max_files=3)
    assert ei.value.max_files == 3
    assert not any("s3.example" in c["url"] or "/versions/" in c["url"] for c in http.calls)

    http, _ = folder_http(["a.pdf", "b.pdf"], sizes={0: 60, 1: 50})
    with pytest.raises(DownloadTooLarge):
        zip_of(http, max_bytes=100)
    assert not any("s3.example" in c["url"] for c in http.calls)


def test_zip_unknown_sizes_counted_while_fetching():
    http, _ = folder_http(["a.pdf", "b.pdf", "c.pdf"])  # bodies are 6 bytes each
    with pytest.raises(DownloadTooLarge):
        zip_of(http, max_bytes=10, concurrency=1)
    assert len(zip_of(folder_http(["a.pdf", "b.pdf"])[0], max_bytes=12)) == 2


def test_zip_of_empty_folder_is_not_found():
    http, _ = folder_http([])
    with pytest.raises(NotFound):
        zip_of(http)


def test_download_one_respects_limit():
    http, _ = folder_http(["a.pdf"], sizes={0: 10})
    client = make_client(http)
    f = client.folder_files(FOLDER)[0]
    with pytest.raises(DownloadTooLarge):
        att.download_one(client, f, max_bytes=5)
    assert not any("s3.example" in c["url"] for c in http.calls)  # known size: no fetch
    with att.download_one(client, f, max_bytes=10) as out:
        assert out.read() == b"body-0"


class ChunkClient:
    """iter_version yields `chunks[version]`; records closes and how far each stream got."""

    def __init__(self, chunks, after=None):
        self.chunks, self.after = chunks, after or {}
        self.closed, self.yielded = [], []

    def iter_version(self, version_id):
        try:
            for block in self.chunks[version_id]:
                self.yielded.append(version_id)
                yield block
            hook = self.after.get(version_id)
            if hook:
                hook()
        finally:
            self.closed.append(version_id)


def test_download_one_stops_streaming_once_over_the_cap():
    client = ChunkClient({"v": [b"aaaa", b"bbbb", b"cccc", b"dddd"]})
    with pytest.raises(DownloadTooLarge):
        att.download_one(client, {"name": "x.pdf", "versionId": "v", "size": None}, max_bytes=6)
    assert client.yielded == ["v", "v"] and client.closed == ["v"]  # aborted, stream closed


def test_zip_deadline_lists_files_not_reached():
    now = [0.0]
    client = ChunkClient({"v0": [b"zero"], "v1": [b"one"], "v2": [b"two"]},
                         after={"v0": lambda: now.__setitem__(0, 500.0)})
    files = [{"name": f"f{i}.pdf", "versionId": f"v{i}", "size": None} for i in range(3)]
    out, _ = att.build_zip(client, files, "R1", concurrency=1, deadline_seconds=200,
                           clock=lambda: now[0])
    with out:
        entries = read_zip(out)
    assert set(entries) == {"R1/f0.pdf", "R1/missing files.txt"}
    text = entries["R1/missing files.txt"].decode()
    assert "not downloaded in time" in text and "- f1.pdf" in text and "- f2.pdf" in text
    assert "could not be downloaded" not in text
    assert client.yielded == ["v0"]  # nothing fetched after the deadline


def test_zip_with_nothing_in_time_is_an_error():
    now = [1000.0]
    client = ChunkClient({"v0": [b"zero"]})
    clock = iter([0.0] + [1000.0] * 10)
    with pytest.raises(AccError):
        att.build_zip(client, [{"name": "a", "versionId": "v0", "size": None}], "R",
                      deadline_seconds=200, clock=lambda: next(clock, now[0]))
