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
  reached are listed in "missing files.txt" as not downloaded in time.
- Partial failure: the zip still downloads and its "missing files.txt" names the files that could
  not be fetched (no ACC error text, no ids). When no file made it, the first error is raised
  (AccError -> 502, AccAuthExpired -> 409); AccAuthExpired always stops the download.
- A file reference is opaque to the client: base64url of [name, n] = the n-th file of that name
  in the folder listing. The server resolves it against a fresh listing of the RFI's own folder,
  so a reference can never reach a file outside that folder.
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
import os
import shutil
import tempfile
import threading
import time
import zipfile
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from typing import Callable, Iterable, Iterator

from backend.acc.client import NO_RESPONSE, safe_filename
from backend.errors import AccAuthExpired, AccError, DownloadTooLarge, NotFound

logger = logging.getLogger(__name__)

MAX_FILES = 50
MAX_BYTES = 500 * 1024 * 1024
CONCURRENCY = 3
DEADLINE_SECONDS = 200.0
MISSING_NAME = "missing files.txt"
UNNAMED = "Unnamed file"
_ZIP_SPOOL_BYTES = 32 * 1024 * 1024  # zips larger than this spill to a temporary file
_FILE_SPOOL_BYTES = 8 * 1024 * 1024  # each fetched file likewise
_COPY_CHUNK = 1024 * 1024


# ---------------------------------------------------------------- names and references

def unique_names(names: Iterable[str]) -> list[str]:
    """Safe file names, duplicates (case-insensitive: Windows extracts that way) renamed
    "name (2).ext", "name (3).ext", ... in order."""
    out: list[str] = []
    taken: set[str] = set()
    for raw in names:
        name = safe_filename(raw or UNNAMED)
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
    """Client-facing file list: name, opaque ref, size and modified time (no ids)."""
    refs = file_refs(f.get("name") or "" for f in files)
    return [{"name": f.get("name") or UNNAMED, "ref": ref, "size": f.get("size"),
             "modifiedAt": f.get("modifiedAt")} for f, ref in zip(files, refs)]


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
           clock: Callable[[], float] = time.monotonic, stop: threading.Event | None = None):
    """Stream one file into a rewound spooled temporary file (the caller closes it)."""
    out = tempfile.SpooledTemporaryFile(max_size=_FILE_SPOOL_BYTES)
    chunks = client.iter_version(file["versionId"])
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
    except BaseException:
        out.close()
        raise
    finally:
        close = getattr(chunks, "close", None)
        if close is not None:
            close()  # releases the S3 connection when we stop early


def download_one(client, file: dict, *, max_bytes: int | None = None):
    """One file as a rewound spooled temporary file (the caller closes it). Over the per-file
    cap (MAX_BYTES) -> DownloadTooLarge, checked before and while streaming."""
    max_bytes = MAX_BYTES if max_bytes is None else max_bytes
    check_limits([file], max_files=1, max_bytes=max_bytes)
    return _fetch(client, file, _Budget(1, max_bytes))


# ---------------------------------------------------------------- zip

def build_zip(client, files: list[dict], folder: str, *, max_files: int | None = None,
              max_bytes: int | None = None, concurrency: int | None = None,
              deadline_seconds: float | None = None,
              clock: Callable[[], float] = time.monotonic):
    """Zip `files` (from `client.folder_files`) as `<folder>/<unique name>`. Returns a rewound
    binary file object (the caller closes it) and its size. Limits and the deadline default to
    the module values at call time."""
    max_files = MAX_FILES if max_files is None else max_files
    max_bytes = MAX_BYTES if max_bytes is None else max_bytes
    concurrency = max(1, CONCURRENCY if concurrency is None else concurrency)
    deadline = clock() + (DEADLINE_SECONDS if deadline_seconds is None else deadline_seconds)
    if not files:
        raise NotFound()
    check_limits(files, max_files=max_files, max_bytes=max_bytes)
    names = unique_names(f.get("name") for f in files)
    budget = _Budget(max_files, max_bytes)
    stop = threading.Event()
    failed: list[int] = []
    late: list[int] = []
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
                                        clock=clock, stop=stop)] = i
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
