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

    def iter_version(self, version_id, *, deadline=None):
        self.deadlines = getattr(self, "deadlines", []) + [deadline]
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


def test_download_one_stops_at_its_deadline():
    """A single file has a server deadline too (as the zip): past it the stream is closed and
    the download fails like a zip with nothing in time (AccError, no ACC text)."""
    client = ChunkClient({"v": [b"aaaa", b"bbbb", b"cccc"]})
    ticks = iter([0.0, 50.0, 500.0])
    with pytest.raises(AccError) as e:
        att.download_one(client, {"name": "x.pdf", "versionId": "v", "size": None},
                         deadline=200.0, clock=lambda: next(ticks, 500.0))
    assert e.value.status == 0
    assert client.yielded == ["v", "v", "v"] and client.closed == ["v"]


def test_download_one_gives_the_client_its_deadline():
    client = ChunkClient({"v": [b"aaaa"]})
    with att.download_one(client, {"name": "x.pdf", "versionId": "v", "size": None},
                          deadline=200.0, clock=lambda: 0.0) as out:
        assert out.read() == b"aaaa"
    assert client.deadlines == [200.0]


def test_download_one_deadline_stops_a_slow_retrying_s3_get():
    """A real client whose S3 GET keeps answering 503: the deadline stops the retries (no
    backoff past it), the file fails as not in time (AccError 0), nothing further is sent."""
    from tests.test_acc_client import VERSION, _clocked, download_http
    http = download_http({"url": "https://s3.example/file?sig=1"})
    http.route("GET", "s3.example", lambda *_: (503, b"", {"Retry-After": "6"}))
    http._routes.insert(0, http._routes.pop())
    client, clock, sleeps = _clocked(http)
    deadline = clock[0] + 10.0
    with pytest.raises(AccError) as e:
        att.download_one(client, {"name": "x.pdf", "versionId": VERSION, "size": None},
                         deadline=deadline, clock=lambda: clock[0])
    assert e.value.status == 0
    s3 = [c for c in http.calls if "s3.example" in c["url"]]
    assert len(s3) == 2 and clock[0] <= deadline
    assert all(c["timeout"][1] <= 10.0 for c in http.calls)


def test_zip_file_out_of_time_in_the_client_is_late_not_failed():
    """An ACC error raised because the client ran out of time lists the file as not
    downloaded in time, like a stream cut at the deadline."""
    now = [0.0]

    class Client:
        def iter_version(self, version_id, *, deadline=None):
            now[0] = deadline  # the client used up the time, then gave up
            raise AccError(0, "out of time")
            yield b""  # makes this a generator

    file = {"name": "a.pdf", "versionId": "v0", "size": 1}
    with pytest.raises(att._Late):
        att._fetch(Client(), file, att._Budget(1, 10), deadline=5.0, clock=lambda: now[0])
    now[0] = 0.0  # an ACC error well before the deadline stays a failure

    class Down:
        def iter_version(self, version_id, *, deadline=None):
            raise AccError(503, "down")
            yield b""  # makes this a generator
    with pytest.raises(AccError):
        att._fetch(Down(), file, att._Budget(1, 10), deadline=5.0, clock=lambda: now[0])


def test_file_deadline_under_the_ui_wait():
    # the UI waits 120 s for one file (FILE_TIMEOUT_MS): the server gives up first
    assert 0 < att.FILE_DEADLINE_SECONDS < 120
    assert att.FILE_DEADLINE_SECONDS <= att.DEADLINE_SECONDS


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


# ---------------------------------------------------------------- attachment records -> names

UUID_PDF = "5c84c8fa-0392-4b0b-a175-59178229cd8c.pdf"


def rec(file_name, display, *, kind="rfiResponse", response="resp-1", deleted=None, **kw):
    return {"attachmentId": "a-" + display, "rfiId": "r1", "attachmentType": kind,
            "displayName": display, "domainEntityId": response, "fileName": file_name,
            "createdBy": "U1", "createdAt": "2026-03-04T05:06:07Z", "deletedAt": deleted, **kw}


def test_is_id_name():
    assert att.is_id_name(UUID_PDF)
    assert att.is_id_name("5C84C8FA-0392-4B0B-A175-59178229CD8C")
    assert att.is_id_name("5c84c8fa-0392-4b0b-a175-59178229cd8c.PDF")
    for name in ("RFI-5369-NYA SSK.pdf", "", None, "5c84c8fa-0392-4b0b-a175.pdf",
                 "x5c84c8fa-0392-4b0b-a175-59178229cd8c.pdf"):
        assert not att.is_id_name(name)


def test_file_entries_real_names_kinds_and_responses():
    folder = ["L2 HSS support.pdf", UUID_PDF, "Sheet.pdf", "Other.pdf"]
    records = [rec(UUID_PDF, "RFI-5369-NYA SSK.pdf"),
               rec("Sheet.pdf", "Sheet.pdf", kind="rfi", response=None, createdAt=None),
               rec("Other.pdf", "Other.pdf", kind="rfiOfficialResponse", response="resp-2"),
               rec("not-in-folder.pdf", "Ghost.pdf")]
    got = att.file_entries(folder, records)
    assert got == [
        {"file": "L2 HSS support.pdf", "name": None, "kind": None, "responseId": None,
         "createdBy": None, "createdAt": None},
        {"file": UUID_PDF, "name": "RFI-5369-NYA SSK.pdf", "kind": "response",
         "responseId": "resp-1", "createdBy": "U1", "createdAt": "2026-03-04T05:06:07Z"},
        {"file": "Sheet.pdf", "name": "Sheet.pdf", "kind": "rfi", "responseId": None,
         "createdBy": "U1", "createdAt": None},
        {"file": "Other.pdf", "name": "Other.pdf", "kind": "response", "responseId": "resp-2",
         "createdBy": "U1", "createdAt": "2026-03-04T05:06:07Z"},
    ]
    assert att.shown_names(got) == ["L2 HSS support.pdf", "RFI-5369-NYA SSK.pdf", "Sheet.pdf",
                                    "Other.pdf"]


def test_file_entries_matches_display_name_unknown_type_and_duplicates():
    folder = ["A.pdf", "A.pdf", "B.pdf"]
    records = [rec("x-1", "A.pdf", kind="rfi", response=None),
               rec("x-2", "A.pdf", kind="somethingNew", response="e1"),
               rec("x-3", "B.pdf", kind="", response="e2")]
    got = att.file_entries(folder, records)
    assert [(e["name"], e["kind"], e["responseId"]) for e in got] == [
        ("A.pdf", "rfi", None), ("A.pdf", None, None), ("B.pdf", None, None)]


def test_file_entries_deleted_records_name_only():
    """A deleted record never ties a file to a response; its name still beats an id."""
    other = UUID_PDF.replace("5c84", "6d95")
    folder = [UUID_PDF, other]
    records = [rec(UUID_PDF, "Old.pdf", deleted="2026-01-01T00:00:00Z"),
               rec(UUID_PDF, "New.pdf"),
               rec(other, "Gone.pdf", deleted="2026-01-01T00:00:00Z")]
    got = att.file_entries(folder, records)
    assert [(e["name"], e["kind"]) for e in got] == [("New.pdf", "response"), ("Gone.pdf", None)]


def test_file_entries_without_records_keeps_known_names():
    known = [{"file": UUID_PDF, "name": "RFI-5369-NYA SSK.pdf", "kind": "response",
              "responseId": "resp-1", "createdBy": "U1", "createdAt": None}]
    got = att.file_entries(["New.pdf", UUID_PDF], None, known=known)
    assert got[0]["name"] is None and got[1] == known[0]
    assert att.file_entries([UUID_PDF], None) == [
        {"file": UUID_PDF, "name": None, "kind": None, "responseId": None, "createdBy": None,
         "createdAt": None}]
    assert att.file_entries([], [rec(UUID_PDF, "X.pdf")]) == []


def test_shown_names_never_an_id():
    entries = att.file_entries(["Plan.pdf", UUID_PDF, UUID_PDF.replace(".pdf", "")], None)
    assert att.shown_names(entries) == ["Plan.pdf", "Attachment 2.pdf", "Attachment 3"]
    # a real name that is itself an id is no better
    entries = att.file_entries([UUID_PDF], [rec(UUID_PDF, UUID_PDF)])
    assert att.shown_names(entries) == ["Attachment 1.pdf"]


def test_display_files_from_a_derived_row():
    names = ["Plan.pdf", UUID_PDF]
    files = att.file_entries(names, [rec(UUID_PDF, "RFI-5369-NYA SSK.pdf")])
    got = att.display_files({"attachmentNames": names, "attachmentFiles": files})
    assert [(f["name"], f["kind"], f["responseId"]) for f in got] == [
        ("Plan.pdf", None, None), ("RFI-5369-NYA SSK.pdf", "response", "resp-1")]
    assert [f["ref"] for f in got] == att.file_refs(names)  # refs follow the folder names
    # rows written before the records existed: folder names only, ids neutral
    got = att.display_files({"attachmentNames": names, "attachmentFiles": None})
    assert [f["name"] for f in got] == ["Plan.pdf", "Attachment 2.pdf"]
    assert att.display_files({"attachmentNames": [], "attachmentFiles": []}) == []
    assert att.display_files({}) is None
    assert att.display_files(None) is None


def test_dot_only_names_are_never_path_parts():
    from backend.acc.client import safe_filename
    assert att.unique_names(["..", ".", " . ", "a.pdf"]) == [
        att.UNNAMED, f"{att.UNNAMED} (2)", f"{att.UNNAMED} (3)", "a.pdf"]
    for bad in ("..", ".", "...", " .. "):
        assert safe_filename(bad) == "download.bin"
    assert safe_filename(".env") == ".env"


# ---------------------------------------------------------------- download slots (R3, C2)

def test_download_slot_refuses_when_every_slot_is_taken():
    from backend.errors import Busy
    with att.download_slot(pause_left=lambda: 0.0):
        with att.download_slot(pause_left=lambda: 0.0):
            with pytest.raises(Busy) as e:
                with att.download_slot(pause_left=lambda: 0.0):
                    pass
            assert e.value.retry_after == att.BUSY_RETRY_SECONDS
    with att.download_slot(pause_left=lambda: 0.0):  # released again
        pass


def test_download_slot_refuses_during_a_long_acc_pause():
    from backend.errors import Busy
    with att.download_slot(pause_left=lambda: att.RATE_PAUSE_BUSY_SECONDS):  # short: waits
        pass
    with pytest.raises(Busy) as e:
        with att.download_slot(pause_left=lambda: 41.2):
            pass
    assert e.value.retry_after == 42
    with att.download_slot(pause_left=lambda: 0.0):  # a refused call holds no slot
        with att.download_slot(pause_left=lambda: 0.0):
            pass


def test_rate_pause_left_reads_the_client_pause():
    from backend.acc.client import RATE_PAUSE
    RATE_PAUSE.reset()
    try:
        assert att.rate_pause_left(lambda: 100.0) == 0.0
        RATE_PAUSE.extend(130.0)
        assert att.rate_pause_left(lambda: 100.0) == 30.0
    finally:
        RATE_PAUSE.reset()


# ---------------------------------------------------------------- FileSource seam (submittals Task 10)

def test_url_source_zips_name_url_pairs():
    """Another kind's files come as (name, url) pairs: each URL is resolved only when its file
    is fetched and streamed by the caller's `stream`; the client is never used."""
    urls = {"Shop.pdf": "https://oss.example/1", "Calc.pdf": "https://oss.example/2"}
    bodies = {"https://oss.example/1": [b"shop"], "https://oss.example/2": [b"calc"]}
    resolved, streamed = [], []

    def resolve(file):
        resolved.append(file["name"])
        return urls[file["name"]]

    def stream(url, *, deadline=None):
        streamed.append((url, deadline is not None))
        yield from bodies[url]

    files = [{"name": n, "size": None} for n in urls]
    report: dict = {}
    out, _ = att.build_zip(None, files, "S-1", source=att.url_source(resolve, stream),
                           report=report)
    with zipfile.ZipFile(out) as zf:
        assert {n: zf.read(n) for n in zf.namelist()} == {"S-1/Shop.pdf": b"shop",
                                                          "S-1/Calc.pdf": b"calc"}
    assert sorted(resolved) == ["Calc.pdf", "Shop.pdf"] and all(d for _, d in streamed)
    assert report["included"] == [0, 1]
    one = att.download_one(None, files[0], source=att.url_source(resolve, stream))
    assert one.read() == b"shop"


def test_url_source_resolve_failure_is_a_missing_file():
    def resolve(file):
        if file["name"] == "Gone.pdf":
            raise RuntimeError("refused")
        return "https://oss.example/ok"

    def stream(url, *, deadline=None):
        yield b"ok"

    files = [{"name": "Ok.pdf"}, {"name": "Gone.pdf"}]
    out, _ = att.build_zip(None, files, "S-1", source=att.url_source(resolve, stream))
    with zipfile.ZipFile(out) as zf:
        assert "S-1/Ok.pdf" in zf.namelist()
        assert "Gone.pdf" in zf.read("S-1/missing files.txt").decode()
    with pytest.raises(RuntimeError):
        att.download_one(None, files[1], source=att.url_source(resolve, stream))
