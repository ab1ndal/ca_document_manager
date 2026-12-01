"""RFI attachment downloads: every file of an RFI's attachment folder as one zip, or one file by
an opaque reference.

Rules
- Only the files of the folder are included; sub-folders are skipped (an RFI attachment folder
  holds files only; nothing is recursed).
- Limits: at most MAX_FILES files and MAX_BYTES bytes per download -> DownloadTooLarge (413).
  Known sizes (from the listing) are checked before anything is fetched; unknown sizes are
  counted while fetching.
- Files are fetched with at most CONCURRENCY at a time through the client (whose ACC calls take
  the process-wide semaphore; the pre-signed S3 GET does not, as before).
- Partial failure: the zip still downloads and carries a "missing files.txt" naming the files that
  could not be fetched (no ACC error text, no ids). When every file fails, the first error is
  raised (AccError -> 502, AccAuthExpired -> 409); AccAuthExpired always stops the download.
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
import tempfile
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import zipfile
from typing import Iterable, Iterator

from backend.acc.client import safe_filename
from backend.errors import AccAuthExpired, DownloadTooLarge, NotFound

logger = logging.getLogger(__name__)

MAX_FILES = 50
MAX_BYTES = 500 * 1024 * 1024
CONCURRENCY = 3
MISSING_NAME = "missing files.txt"
UNNAMED = "Unnamed file"
_SPOOL_BYTES = 32 * 1024 * 1024  # zips larger than this spill to a temporary file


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


# ---------------------------------------------------------------- limits

def check_limits(files: list[dict], *, max_files: int | None = None,
                 max_bytes: int | None = None) -> None:
    max_files = MAX_FILES if max_files is None else max_files
    max_bytes = MAX_BYTES if max_bytes is None else max_bytes
    known = sum(f["size"] for f in files if isinstance(f.get("size"), int))
    if len(files) > max_files or known > max_bytes:
        raise DownloadTooLarge(max_files, max_bytes)


def download_one(client, file: dict, *, max_bytes: int | None = None) -> bytes:
    max_bytes = MAX_BYTES if max_bytes is None else max_bytes
    check_limits([file], max_files=1, max_bytes=max_bytes)
    data = client.download_version(file["versionId"])
    if len(data) > max_bytes:
        raise DownloadTooLarge(1, max_bytes)
    return data


# ---------------------------------------------------------------- zip

def build_zip(client, files: list[dict], folder: str, *, max_files: int | None = None,
              max_bytes: int | None = None, concurrency: int | None = None):
    """Zip `files` (from `client.folder_files`) as `<folder>/<unique name>`. Returns a
    rewound binary file object (the caller closes it) and its size. Limits default to the
    module values at call time."""
    max_files = MAX_FILES if max_files is None else max_files
    max_bytes = MAX_BYTES if max_bytes is None else max_bytes
    concurrency = max(1, CONCURRENCY if concurrency is None else concurrency)
    if not files:
        raise NotFound()
    check_limits(files, max_files=max_files, max_bytes=max_bytes)
    names = unique_names(f.get("name") for f in files)
    out = tempfile.SpooledTemporaryFile(max_size=_SPOOL_BYTES)
    missing: list[str] = []
    first_error: Exception | None = None
    total = 0
    try:
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as zf, \
                ThreadPoolExecutor(max_workers=concurrency,
                                   thread_name_prefix="zip") as pool:
            queue = list(enumerate(files))
            running: dict = {}
            try:
                while queue or running:
                    while queue and len(running) < concurrency:
                        i, f = queue.pop(0)
                        running[pool.submit(client.download_version, f["versionId"])] = i
                    done, _ = wait(running, return_when=FIRST_COMPLETED)
                    for fut in done:
                        i = running.pop(fut)
                        try:
                            data = fut.result()
                        except AccAuthExpired:
                            raise
                        except Exception as e:  # noqa: BLE001 - listed in missing files.txt
                            logger.warning("zip: file %d of %s failed: %s", i + 1, folder,
                                           type(e).__name__)
                            first_error = first_error or e
                            missing.append(names[i])
                            continue
                        total += len(data)
                        if total > max_bytes:
                            raise DownloadTooLarge(max_files, max_bytes)
                        zf.writestr(f"{folder}/{names[i]}", data)
            except BaseException:
                for fut in running:
                    fut.cancel()
                raise
            if len(missing) == len(files):
                raise first_error  # type: ignore[misc]
            if missing:
                order = {n: k for k, n in enumerate(names)}
                missing.sort(key=order.get)
                note = unique_names([*names, MISSING_NAME])[-1]  # never over a real file
                zf.writestr(f"{folder}/{note}", missing_text(missing))
    except BaseException:
        out.close()
        raise
    size = out.tell()
    out.seek(0)
    return out, size


def missing_text(names: list[str]) -> str:
    lines = ["These files could not be downloaded from ACC. Try the download again later,",
             "or open the RFI in ACC.", ""]
    return "\r\n".join(lines + [f"- {n}" for n in names]) + "\r\n"


def iter_file(fileobj, chunk: int = 1024 * 1024) -> Iterator[bytes]:
    try:
        while True:
            block = fileobj.read(chunk)
            if not block:
                return
            yield block
    finally:
        fileobj.close()
