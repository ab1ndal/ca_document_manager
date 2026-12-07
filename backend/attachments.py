"""RFI attachment downloads: every file of an RFI's attachment folder as one zip, or one file by
an opaque reference.

Rules
- Only the files of the folder are included; sub-folders are skipped (an RFI attachment folder
  holds files only; nothing is recursed).
- Memory: files are streamed from S3 in chunks into spooled temporary files (small ones stay in
  memory, larger ones spill to disk), so no file is ever held whole in memory.
- Limits: at most MAX_FILES files and MAX_BYTES bytes per download (a zip's total, and every
  single file) -> DownloadTooLarge (413). Known sizes (from the listing) are checked before
  anything is fetched; bytes are counted while streaming and the download stops once over.
- Files are fetched with at most CONCURRENCY at a time through the client (whose ACC calls take
  the process-wide semaphore; the pre-signed S3 GET does not).
- Time: a zip stops fetching after DEADLINE_SECONDS (Azure cuts requests at ~230 s); files not
  reached are listed in "missing files.txt" as not downloaded in time. A single file stops
  after FILE_DEADLINE_SECONDS (under the UI's wait) -> AccError (502 acc_error, no ACC text).
  The deadline goes to the client (`deadline=`): the folder listing, the 429-pause and permit
  waits, retries and their backoff never run past it, and each HTTP timeout (the S3 read
  included) fits in the time left.
- Partial failure: the zip still downloads and its "missing files.txt" names the files that could
  not be fetched (no ACC error text, no ids). When no file made it, the first error is raised
  (AccError -> 502, AccAuthExpired -> 409); AccAuthExpired always stops the download.
- Load: at most DOWNLOAD_SLOTS downloads (zip or single file) run at once process-wide; one
  more is refused at once with Busy (503 + Retry-After), never queued. While ACC's process-wide
  429 pause (`backend.acc.client.RATE_PAUSE`) has more than RATE_PAUSE_BUSY_SECONDS left, a new
  download is refused the same way (Retry-After = the pause left) instead of sitting through it.
- A file reference is opaque to the client: base64url of [name, n] = the n-th file of that name
  in the folder listing. The server resolves it against a fresh listing of the RFI's own folder,
  so a reference can never reach a file outside that folder.
- Where the bytes come from (`FileSource`): by default `client.iter_version(file["versionId"])`
  (an RFI folder file). Another document kind passes `source=` instead, a callable
  `(file, deadline) -> chunks` (`url_source`: the file's one-use signed URL, resolved only when
  the file is fetched, streamed by the caller's `stream(url, deadline=)`); limits, slots,
  deadline and partial failure are the same.
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
import math
import os
import re
import shutil
import tempfile
import threading
import time
import zipfile
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from typing import Callable, Iterable, Iterator

from backend.acc.client import NO_RESPONSE, RATE_PAUSE, safe_filename
from backend.errors import AccAuthExpired, AccError, Busy, DownloadTooLarge, NotFound

logger = logging.getLogger(__name__)

MAX_FILES = 50
MAX_BYTES = 500 * 1024 * 1024
CONCURRENCY = 3
DEADLINE_SECONDS = 200.0
# one file: under the UI's 120 s wait (frontend FILE_TIMEOUT_MS), so the server stops first
FILE_DEADLINE_SECONDS = 100.0
MISSING_NAME = "missing files.txt"
UNNAMED = "Unnamed file"
_ZIP_SPOOL_BYTES = 32 * 1024 * 1024  # zips larger than this spill to a temporary file
_FILE_SPOOL_BYTES = 8 * 1024 * 1024  # each fetched file likewise
_COPY_CHUNK = 1024 * 1024
# each download may hold up to a spooled zip plus CONCURRENCY spooled files (~56 MB of RAM)
DOWNLOAD_SLOTS = 2
_SLOTS = threading.BoundedSemaphore(DOWNLOAD_SLOTS)
BUSY_RETRY_SECONDS = 10  # Retry-After when every slot is taken
RATE_PAUSE_BUSY_SECONDS = 3.0  # an ACC 429 pause longer than this refuses a new download

# where a file's bytes come from: (listed file, deadline or None) -> chunks (an iterator whose
# `close`, when it has one, releases the connection); None = `client.iter_version`
FileSource = Callable[[dict, float | None], Iterator[bytes]]


def url_source(resolve: Callable[[dict], str],
               stream: Callable[..., Iterator[bytes]]) -> FileSource:
    """A FileSource over (name, url) pairs: `resolve(file)` gives the file's (one-use, signed)
    URL when the file is fetched, never earlier (it may expire); `stream(url, deadline=)`
    yields its bytes. The URL is a credential: it stays inside this call (never logged)."""
    def open_file(file: dict, deadline: float | None) -> Iterator[bytes]:
        return stream(resolve(file), deadline=deadline)
    return open_file


def rate_pause_left(monotonic: Callable[[], float] = time.monotonic) -> float:
    """Seconds left of ACC's process-wide 429 pause (0 when none); read only."""
    return max(0.0, RATE_PAUSE.until() - monotonic())


def take_download_slot(*, pause_left: Callable[[], float] = rate_pause_left
                       ) -> Callable[[], None]:
    """Take one of the DOWNLOAD_SLOTS, or raise Busy at once: during an ACC 429 pause longer
    than RATE_PAUSE_BUSY_SECONDS (Retry-After = the pause left), or when every slot is taken
    (Retry-After = BUSY_RETRY_SECONDS). Returns the release (idempotent): a download route
    keeps the slot until its streamed body has been sent."""
    left = pause_left()
    if left > RATE_PAUSE_BUSY_SECONDS:
        raise Busy(math.ceil(left))
    if not _SLOTS.acquire(blocking=False):
        raise Busy(BUSY_RETRY_SECONDS)
    lock = threading.Lock()
    held = [True]

    def release() -> None:
        with lock:
            if not held[0]:
                return
            held[0] = False
        _SLOTS.release()
    return release


@contextmanager
def download_slot(*, pause_left: Callable[[], float] = rate_pause_left):
    """`take_download_slot` held for a block."""
    release = take_download_slot(pause_left=pause_left)
    try:
        yield
    finally:
        release()


# ---------------------------------------------------------------- names and references

def unique_names(names: Iterable[str]) -> list[str]:
    """Safe file names, duplicates (case-insensitive: Windows extracts that way) renamed
    "name (2).ext", "name (3).ext", ... in order."""
    out: list[str] = []
    taken: set[str] = set()
    for raw in names:
        raw = str(raw or "")
        name = safe_filename(raw if raw.strip(". ") else UNNAMED)
        stem, ext = os.path.splitext(name)
        candidate, n = name, 1
        while candidate.lower() in taken:
            n += 1
            candidate = f"{stem} ({n}){ext}"
        taken.add(candidate.lower())
        out.append(candidate)
    return out


def file_refs(names: Iterable[str]) -> list[str]:
    """Opaque reference per name: base64url JSON [name, n-th occurrence of that name]."""
    seen: dict[str, int] = {}
    refs = []
    for name in names:
        n = seen.get(name, 0)
        seen[name] = n + 1
        raw = json.dumps([name, n], ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        refs.append(base64.urlsafe_b64encode(raw).decode("ascii").rstrip("="))
    return refs


def parse_ref(ref: str) -> tuple[str, int] | None:
    """(name, n) from a reference, or None when it is not one of ours."""
    try:
        raw = base64.urlsafe_b64decode(ref + "=" * (-len(ref) % 4))
        name, n = json.loads(raw.decode("utf-8"))
    except (ValueError, TypeError, binascii.Error, UnicodeDecodeError):
        return None
    if not isinstance(name, str) or not isinstance(n, int) or isinstance(n, bool) or n < 0:
        return None
    return name, n


def find_file(files: list[dict], ref: str) -> dict | None:
    """The listed file a reference points at, or None."""
    parsed = parse_ref(ref or "")
    if parsed is None:
        return None
    name, n = parsed
    matches = [f for f in files if f.get("name") == name]
    return matches[n] if n < len(matches) else None


def listing(files: list[dict]) -> list[dict]:
    """Client-facing file list: shown name (`shown`, else the folder name), opaque ref (by
    folder name), size and modified time (no ids)."""
    refs = file_refs(f.get("name") or "" for f in files)
    return [{"name": f.get("shown") or f.get("name") or UNNAMED, "ref": ref,
             "size": f.get("size"), "modifiedAt": f.get("modifiedAt")}
            for f, ref in zip(files, refs)]


# ---------------------------------------------------------------- shown names (attachment records)
#
# Files attached to an RFI response land in the RFI's attachment folder under ACC's internal
# name ("5c84c8fa-....pdf"); the real name is only in ACC's attachment records
# (`AccClient.rfi_attachments`). The folder stays the base list (the records may miss files
# added another way); a record names a folder file when its `fileName` (else its
# `displayName`) is that file's folder name. Folder names stay the download identity (refs
# and `find_file` resolve against a fresh folder listing); only what is shown changes.

_ID_NAME = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
                      r"(\.[A-Za-z0-9]{1,10})?$", re.I)
NEUTRAL_NAME = "Attachment {n}"
_RESPONSE_TYPES = frozenset({"rfiresponse", "rfiofficialresponse"})


def is_id_name(name) -> bool:
    """True when a file name is only an id (a UUID, optionally with an extension)."""
    return isinstance(name, str) and bool(_ID_NAME.match(name.strip()))


def _kind(record: dict) -> str | None:
    t = str(record.get("attachmentType") or "").strip().lower()
    if t in _RESPONSE_TYPES:
        return "response"
    return "rfi" if t == "rfi" else None


def _entry(file: str, record: dict | None = None, *, tie: bool = True) -> dict:
    if record is None:
        return {"file": file, "name": None, "kind": None, "responseId": None,
                "createdBy": None, "createdAt": None}
    kind = _kind(record) if tie else None
    name = str(record.get("displayName") or "").strip() or None
    return {"file": file, "name": name, "kind": kind,
            "responseId": (str(record.get("domainEntityId") or "") or None)
            if kind == "response" else None,
            "createdBy": (str(record.get("createdBy") or "") or None) if tie else None,
            "createdAt": record.get("createdAt") if tie else None}


def file_entries(folder_names: Iterable[str], records: list[dict] | None, *,
                 known: list[dict] | None = None) -> list[dict]:
    """One entry per folder file, in folder order: {"file": folder name, "name": real name or
    None, "kind": "rfi" | "response" | None, "responseId", "createdBy" (ACC user id),
    "createdAt"}. A live record (no `deletedAt`) names the file and ties it to its response;
    a deleted one only names it. `records` None (not read): entries of `known` (stored
    earlier) with the same folder name are kept, so a failed read never loses a real name.
    Records for files not in the folder are ignored."""
    live = [r for r in records or [] if isinstance(r, dict) and not r.get("deletedAt")]
    dead = [r for r in records or [] if isinstance(r, dict) and r.get("deletedAt")]
    spare = [dict(e) for e in known or [] if isinstance(e, dict) and e.get("file")]

    def take(pool: list[dict], key: str, value: str):
        for i, item in enumerate(pool):
            if str(item.get(key) or "").strip() == value:
                return pool.pop(i)
        return None

    out: list[dict] = []
    for file in folder_names:
        file = str(file or "")
        r = take(live, "fileName", file) or take(live, "displayName", file)
        if r is not None:
            out.append(_entry(file, r))
            continue
        r = take(dead, "fileName", file) or take(dead, "displayName", file)
        if r is not None:
            out.append(_entry(file, r, tie=False))
            continue
        k = take(spare, "file", file) if records is None else None
        base = _entry(file)
        if k is not None:
            base.update({key: k.get(key) for key in base if key != "file"})
        out.append(base)
    return out


def shown_names(entries: list[dict]) -> list[str]:
    """The name to show per entry: the real name, else the folder name; never an id (an
    id-only name -> neutral "Attachment N" with its extension, N = position)."""
    out = []
    for n, e in enumerate(entries, 1):
        name = str(e.get("name") or "").strip()
        if not name or is_id_name(name):
            name = str(e.get("file") or "").strip()
        if not name or is_id_name(name):
            ext = os.path.splitext(name)[1] if name else ""
            name = NEUTRAL_NAME.format(n=n) + ext
        out.append(name)
    return out


def display_files(derived: dict | None) -> list[dict] | None:
    """Files of a stored RFI (`Store.get_rfi_derived` row) as shown: [{"name" (shown), "ref"
    (opaque, by folder name), "kind", "responseId", "createdBy", "createdAt"}]. None = never
    read (no records and no folder names); [] = read, no files."""
    if not derived:
        return None
    entries = derived.get("attachmentFiles")
    if entries is None:
        names = derived.get("attachmentNames")
        if not names:
            return None
        entries = file_entries(names, None)
    refs = file_refs(e.get("file") or "" for e in entries)
    return [{"name": name, "ref": ref, "kind": e.get("kind"), "responseId": e.get("responseId"),
             "createdBy": e.get("createdBy"), "createdAt": e.get("createdAt")}
            for e, name, ref in zip(entries, shown_names(entries), refs)]


def shown_for_listing(files: list[dict], known: list[dict] | None) -> list[str]:
    """Shown names for a fresh folder listing (`client.folder_files`), using the stored
    records `known` (no ACC call)."""
    return shown_names(file_entries([f.get("name") or "" for f in files], None, known=known))


# ---------------------------------------------------------------- limits and fetching

def check_limits(files: list[dict], *, max_files: int | None = None,
                 max_bytes: int | None = None) -> None:
    max_files = MAX_FILES if max_files is None else max_files
    max_bytes = MAX_BYTES if max_bytes is None else max_bytes
    known = sum(f["size"] for f in files if isinstance(f.get("size"), int))
    if len(files) > max_files or known > max_bytes:
        raise DownloadTooLarge(max_files, max_bytes)


class _Budget:
    """Bytes allowed across the threads of one download."""

    def __init__(self, max_files: int, max_bytes: int):
        self.max_files, self.max_bytes = max_files, max_bytes
        self.used = 0
        self._lock = threading.Lock()

    def take(self, n: int) -> None:
        with self._lock:
            self.used += n
            if self.used > self.max_bytes:
                raise DownloadTooLarge(self.max_files, self.max_bytes)


class _Late(Exception):
    """The zip deadline passed while this file was streaming."""


class _Stopped(Exception):
    """Another file ended the download (a limit, a lost connection, the deadline)."""


def _fetch(client, file: dict, budget: _Budget, *, deadline: float | None = None,
           clock: Callable[[], float] = time.monotonic, stop: threading.Event | None = None,
           source: FileSource | None = None):
    """Stream one file into a rewound spooled temporary file (the caller closes it). The
    `deadline` also goes to the client, so its ACC calls, retries, waits and S3 reads stop by
    then; an ACC error at or past the deadline counts as late. `source`: where the bytes come
    from (None = `client.iter_version`)."""
    out = tempfile.SpooledTemporaryFile(max_size=_FILE_SPOOL_BYTES)
    if source is not None:
        try:
            chunks = source(file, deadline)
        except BaseException:
            out.close()
            raise
    else:
        chunks = (client.iter_version(file["versionId"]) if deadline is None
                  else client.iter_version(file["versionId"], deadline=deadline))
    try:
        for block in chunks:
            if stop is not None and stop.is_set():
                raise _Stopped()
            if deadline is not None and clock() > deadline:
                raise _Late()
            budget.take(len(block))
            out.write(block)
        out.seek(0)
        return out
    except AccError:
        out.close()
        if deadline is not None and clock() >= deadline:
            raise _Late() from None
        raise
    except BaseException:
        out.close()
        raise
    finally:
        close = getattr(chunks, "close", None)
        if close is not None:
            close()  # releases the S3 connection when we stop early


def download_one(client, file: dict, *, max_bytes: int | None = None,
                 deadline: float | None = None, clock: Callable[[], float] = time.monotonic,
                 source: FileSource | None = None):
    """One file as a rewound spooled temporary file (the caller closes it). Over the per-file
    cap (MAX_BYTES) -> DownloadTooLarge, checked before and while streaming. Past `deadline`
    (a `clock()` time; the route starts it before the folder listing) the stream is closed
    and AccError(NO_RESPONSE) is raised, as a zip with no file in time."""
    max_bytes = MAX_BYTES if max_bytes is None else max_bytes
    check_limits([file], max_files=1, max_bytes=max_bytes)
    try:
        return _fetch(client, file, _Budget(1, max_bytes), deadline=deadline, clock=clock,
                      source=source)
    except _Late:
        raise AccError(NO_RESPONSE, "file not downloaded in time") from None


# ---------------------------------------------------------------- zip

def build_zip(client, files: list[dict], folder: str, *, max_files: int | None = None,
              max_bytes: int | None = None, concurrency: int | None = None,
              deadline_seconds: float | None = None,
              clock: Callable[[], float] = time.monotonic, report: dict | None = None,
              deadline: float | None = None, source: FileSource | None = None):
    """Zip `files` (from `client.folder_files`) as `<folder>/<unique name>`. Returns a rewound
    binary file object (the caller closes it) and its size. Limits and the deadline default to
    the module values at call time. `report`, when given, receives the indexes (into `files`,
    ascending) of the files zipped ("included") and of those not ("failed", "late").
    `deadline` (a `clock()` time) overrides `deadline_seconds`: a route that started its clock
    before the folder listing (an ACC call that can sit out a 429 pause) passes it.
    `source`: where each file's bytes come from (None = `client.iter_version`)."""
    max_files = MAX_FILES if max_files is None else max_files
    max_bytes = MAX_BYTES if max_bytes is None else max_bytes
    concurrency = max(1, CONCURRENCY if concurrency is None else concurrency)
    if deadline is None:
        deadline = clock() + (DEADLINE_SECONDS if deadline_seconds is None
                              else deadline_seconds)
    if not files:
        raise NotFound()
    check_limits(files, max_files=max_files, max_bytes=max_bytes)
    names = unique_names(f.get("name") for f in files)
    budget = _Budget(max_files, max_bytes)
    stop = threading.Event()
    failed: list[int] = []
    late: list[int] = []
    included: list[int] = []
    zipped = 0
    first_error: Exception | None = None
    out = tempfile.SpooledTemporaryFile(max_size=_ZIP_SPOOL_BYTES)
    pool = ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="zip")
    running: dict = {}
    try:
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as zf:
            queue = list(range(len(files)))
            while queue or running:
                if clock() > deadline:
                    late.extend(queue)
                    queue = []
                while queue and len(running) < concurrency:
                    i = queue.pop(0)
                    running[pool.submit(_fetch, client, files[i], budget, deadline=deadline,
                                        clock=clock, stop=stop, source=source)] = i
                if not running:
                    break
                done, _ = wait(running, timeout=max(0.0, deadline - clock()),
                               return_when=FIRST_COMPLETED)
                if not done:  # deadline passed with files still streaming: leave them
                    stop.set()
                    late.extend(running.values())
                    running = {}
                    continue
                for fut in done:
                    i = running.pop(fut)
                    try:
                        data = fut.result()
                    except (AccAuthExpired, DownloadTooLarge):
                        stop.set()
                        raise
                    except (_Late, _Stopped):
                        late.append(i)
                        continue
                    except Exception as e:  # noqa: BLE001 - listed in missing files.txt
                        logger.warning("zip: file %d of %s failed: %s", i + 1, folder,
                                       type(e).__name__)
                        first_error = first_error or e
                        failed.append(i)
                        continue
                    with data, zf.open(f"{folder}/{names[i]}", "w") as entry:
                        shutil.copyfileobj(data, entry, _COPY_CHUNK)
                    zipped += 1
                    included.append(i)
            if not zipped:
                raise first_error or AccError(NO_RESPONSE, "no file downloaded in time")
            if failed or late:
                note = unique_names([*names, MISSING_NAME])[-1]  # never over a real file
                zf.writestr(f"{folder}/{note}", missing_text(
                    [names[i] for i in sorted(failed)], [names[i] for i in sorted(late)]))
    except BaseException:
        stop.set()
        out.close()
        raise
    finally:
        for fut in running:
            fut.cancel()
        pool.shutdown(wait=False, cancel_futures=True)
    size = out.tell()
    out.seek(0)
    if report is not None:
        report.update(included=sorted(included), failed=sorted(failed), late=sorted(late))
    return out, size


def missing_text(failed: list[str], late: Iterable[str] = ()) -> str:
    late = list(late)
    lines: list[str] = []
    if failed:
        lines += ["These files could not be downloaded from ACC:", *[f"- {n}" for n in failed], ""]
    if late:
        lines += ["These files were not downloaded in time (a zip has a time limit):",
                  *[f"- {n}" for n in late], ""]
    lines += ["Try the download again later, download the files one at a time from the RFI's",
              "details, or open the RFI in ACC."]
    return "\r\n".join(lines) + "\r\n"


def iter_file(fileobj, chunk: int = _COPY_CHUNK) -> Iterator[bytes]:
    """Read a file object to the end in chunks, then close it."""
    try:
        while True:
            block = fileobj.read(chunk)
            if not block:
                return
            yield block
    finally:
        fileobj.close()
