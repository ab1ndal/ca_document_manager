"""Autodesk ACC HTTP client (v2).

- Every call uses timeouts (10, 60) and retries 429/500/502/503/504 and connection errors /
  timeouts up to 3 attempts (delay: Retry-After, else 0.5*2**attempt, capped at 8 s; a 429's
  Retry-After is honored up to 60 s).
- A 429 also sets a process-wide pause (`RATE_PAUSE`): every ACC send in the process waits for
  it first (at most 60 s, through the client's injectable `sleep`), so one rate-limited call
  slows every caller instead of each one hitting the limit on its own. Counted in
  `stats` totals `rate_limited` / `rate_limit_wait_s`.
- Submittals calls (`submittals_get`) use their own pause, `SUBMITTALS_RATE_PAUSE`: a Submittals
  429 extends only that one, so RFI and other ACC calls never wait for it (they keep
  `RATE_PAUSE`).
- A process-wide BoundedSemaphore(8) is held only around one HTTP send; it is released
  before backoff sleeps and before the token refresh. The token endpoint and the S3 GET
  bypass it.
- Capped paged readers (activities, comments, attachment records, folder listings, hub
  projects) that stop at their page cap while ACC says more pages remain log a warning (path
  template, no ids) and count it: `client.truncations` (path template -> n, cumulative per
  client) and `stats` (`truncated`). What they return is unchanged.
- A 401 triggers one serialized refresh through `store.refresh_locked`, then one retry.
- Token endpoint calls use TOKEN_TIMEOUT (10, 20). A refresh whose answer is lost after the
  request may have reached ACC (read timeout, dropped connection) is logged as such - ACC may
  have rotated the refresh token, so the stored one may be stale - and recorded in
  `client.refresh_response_lost_at` and `stats` (`token_refresh_lost`).
- A token within REFRESH_AHEAD_SECONDS of `expires_at` is refreshed before the call (same
  serialized path), so the hourly expiry does not waste a 401 on every in-flight call. A failed
  early refresh (other than a dead refresh token) is logged and the call goes on with the old token.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Iterator
from urllib.parse import quote, urlencode, urlsplit

import requests

from backend.acc import stats
from backend.errors import AccAuthExpired, AccError
from backend.settings import Settings
from backend.store import Store

logger = logging.getLogger(__name__)

BASE_URL = "https://developer.api.autodesk.com"
TOKEN_URL = f"{BASE_URL}/authentication/v2/token"
AUTHORIZE_URL = f"{BASE_URL}/authentication/v2/authorize"
SCOPES = "data:read account:read offline_access"
TIMEOUT = (10, 60)
# The token endpoint answers fast; a long read wait there only widens the window in which a
# refresh is accepted (the refresh token rotates) but its answer is lost.
TOKEN_TIMEOUT = (10, 20)
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
MAX_ATTEMPTS = 3
MAX_DELAY = 8.0
RATE_LIMIT_MAX_DELAY = 60.0  # a 429's Retry-After is honored up to this (5xx stay at MAX_DELAY)
PAGE_LIMIT = 200
FOLDER_MAX_PAGES = 10
PROJECT_MAX_PAGES = 50
ACTIVITY_PAGE_LIMIT = 50  # conservative: the activities endpoint's max limit is not verified
ACTIVITY_MAX_PAGES = 20
COMMENTS_PAGE_LIMIT = 200  # APS docs: limit 1-200 (default 10)
COMMENTS_MAX_PAGES = 10
NO_RESPONSE = 0  # AccError status when ACC never answered (connection error / timeout)

ACC_SEMAPHORE = threading.BoundedSemaphore(8)

_TRANSIENT_EXC = (requests.ConnectionError, requests.Timeout, ConnectionError, TimeoutError)


def _q(value: str) -> str:
    return quote(str(value), safe="")


def safe_filename(name: str | None) -> str:
    if not name:
        return "download.bin"
    for c in '<>:"/\\|?*':
        name = name.replace(c, "_")
    name = "".join("_" if ord(c) < 0x20 or c == "\x7f" else c for c in name)  # no control chars
    name = name.strip()[:180]
    return name if name.strip(". ") else "download.bin"  # never "", "." or ".." (a path part)


def _retry_after(headers) -> float | None:
    value = (headers or {}).get("Retry-After")
    if value is None:
        return None
    value = str(value).strip()
    try:
        return max(0.0, float(int(value)))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())


def _backoff(attempt: int, headers, status=None) -> float:
    delay = _retry_after(headers)
    if delay is None:
        return min(0.5 * 2 ** attempt, MAX_DELAY)
    return min(delay, RATE_LIMIT_MAX_DELAY if status == 429 else MAX_DELAY)


class _RatePause:
    """Process-wide "no ACC call before" deadline (monotonic seconds), set by any 429."""

    def __init__(self):
        self._lock = threading.Lock()
        self._until = 0.0

    def extend(self, until: float) -> float:
        """Push the deadline to `until` (never earlier); returns the deadline now in force."""
        with self._lock:
            if until > self._until:
                self._until = until
            return self._until

    def until(self) -> float:
        with self._lock:
            return self._until

    def reset(self) -> None:
        """Tests only."""
        with self._lock:
            self._until = 0.0


RATE_PAUSE = _RatePause()
# Submittals endpoints only (`submittals_get`): their 429s never pause RFI / other ACC calls.
SUBMITTALS_RATE_PAUSE = _RatePause()
SUBMITTALS_BASE = "construction/submittals/v2/projects"


def redact_url(url: str) -> str:
    """scheme://host/path only: drops the query (pre-signed URLs carry credentials there)."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return "<unparseable url>"
    return f"{parts.scheme}://{parts.hostname or ''}{parts.path}"


def _results(page: dict) -> list:
    """A paged response's `results` (none -> [])."""
    return page.get("results") or []


def _dict_results(page: dict) -> list[dict]:
    """A paged response's `results` that are objects."""
    return [r for r in (page.get("results") or []) if isinstance(r, dict)]


def _body(resp) -> dict:
    if resp.status_code == 204 or not resp.content:
        return {}
    try:
        data = resp.json()
    except ValueError:
        raise AccError(502, "non-JSON response body") from None
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise AccError(502, f"unexpected JSON body type {type(data).__name__}")
    return data


def authorize_url(settings: Settings, state: str) -> str:
    return AUTHORIZE_URL + "?" + urlencode({
        "response_type": "code",
        "client_id": settings.aps_client_id,
        "redirect_uri": settings.aps_redirect_uri,
        "scope": SCOPES,
        "state": state,
    })


REFRESH_AHEAD_SECONDS = 120


class _CoolingDown(Exception):
    """Raised inside the serialized refresh when an early refresh failed moments ago."""


class _OutOfTime(Exception):
    """A wait (429 pause, ACC permit) would end after the call's deadline."""
# After a failed early refresh, skip early refreshes for this long: during an OAuth outage every
# caller would otherwise wait out the token endpoint's retries while its token still works.
EARLY_REFRESH_COOLDOWN_SECONDS = 60
# Storage urns of file versions seen in folder listings (a version id never changes its storage),
# so a download right after a listing skips one GET versions/{id} call per file.
STORAGE_URN_MEMO_MAX = 5000
STORAGE_URN_PREFIX = "urn:adsk.objects:os.object:"


class AccClient:
    """Implements `backend.store.AccLike`, plus OAuth connect and file download.

    `project_id` is our project (its connection row in the store); `platform_project_id` is the
    ACC project the RFI, location and data paths address."""

    def __init__(self, settings: Settings, store: Store, project_id: str,
                 platform_project_id: str | None, http=None,
                 sleep: Callable[[float], None] = time.sleep,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 monotonic: Callable[[], float] = time.monotonic):
        self.settings = settings
        self.monotonic = monotonic
        self.now = now
        self._early_refresh_failed_at: datetime | None = None
        # last time a refresh request may have reached ACC but its answer was lost
        self.refresh_response_lost_at: datetime | None = None
        self._storage_urns: dict[str, str] = {}
        # path template -> reads cut short at the page cap (cumulative; diff around a run)
        self.truncations: Counter[str] = Counter()
        self._truncations_lock = threading.Lock()
        self.store = store
        self.project_id = project_id
        self.platform_project_id = platform_project_id
        self.http = http if http is not None else requests.Session()
        self.sleep = sleep

    # ------------------------------------------------------------ transport

    def _url(self, path: str) -> str:
        return f"{BASE_URL}/{path.lstrip('/')}"

    def _out_of_time(self, method: str, url: str) -> AccError:
        """The call's deadline (`request(..., deadline=)`) passed or would pass before the next
        step: reported as a call that got no answer (status 0, no ACC text)."""
        stats.record_gave_up()
        logger.warning("ACC %s %s: out of time", method, stats.template(url))
        return AccError(NO_RESPONSE, f"{method} {redact_url(url)}: out of time")

    def _timeout(self, deadline: float | None):
        """TIMEOUT, each part cut to the time left before `deadline` (None = no deadline), so
        no connect and no single read can outlast it."""
        if deadline is None:
            return TIMEOUT
        left = max(0.001, deadline - self.monotonic())
        return (min(TIMEOUT[0], left), min(TIMEOUT[1], left))

    def _wait_for_rate_pause(self, honored: float, spent: float,
                             deadline: float | None = None,
                             pause: _RatePause | None = None) -> tuple[float, float]:
        """Sleep out the process-wide 429 pause while it ends later than `honored` (a deadline
        this call already slept for), re-reading it after each sleep: a concurrent 429 may have
        extended it meanwhile. `spent` seconds of this attempt's RATE_LIMIT_MAX_DELAY budget are
        already used; never waits past it. A pause ending after the call's `deadline` raises
        _OutOfTime at once (no point waiting). Returns (deadline now honored, seconds spent).
        `pause`: the pause this call honors (None = the process-wide RATE_PAUSE)."""
        pause = RATE_PAUSE if pause is None else pause
        while True:
            until = pause.until()
            if until <= honored:
                return honored, spent
            if deadline is not None and until > self.monotonic() and until >= deadline:
                raise _OutOfTime()
            wait = min(until - self.monotonic(), RATE_LIMIT_MAX_DELAY - spent)
            if wait <= 0:  # the pause is over, or this attempt's budget is used up
                return until, spent
            stats.record_rate_limit_wait(wait)
            self.sleep(wait)
            spent += wait
            honored = until

    def _acquire_acc_permit(self, honored: float, deadline: float | None = None,
                            pause: _RatePause | None = None) -> float:
        """Wait out the 429 pause, then take an ACC_SEMAPHORE permit; if the pause was extended
        while queued for the permit, give it back and wait again (same per-attempt budget).
        With a `deadline`, neither wait goes past it (_OutOfTime). Returns the deadline
        honored; the caller releases the permit. `pause` as in `_wait_for_rate_pause`."""
        pause = RATE_PAUSE if pause is None else pause
        spent = 0.0
        while True:
            honored, spent = self._wait_for_rate_pause(honored, spent, deadline, pause)
            waited = time.perf_counter()
            if deadline is None:
                ACC_SEMAPHORE.acquire()
            else:
                left = deadline - self.monotonic()
                if left <= 0 or not ACC_SEMAPHORE.acquire(timeout=left):
                    raise _OutOfTime()
            stats.record_semaphore_wait((time.perf_counter() - waited) * 1000)
            until = pause.until()
            if (until <= honored or until <= self.monotonic()
                    or spent >= RATE_LIMIT_MAX_DELAY):
                return honored
            ACC_SEMAPHORE.release()

    def _send(self, method: str, url: str, *, headers: dict | None = None, params=None,
              json=None, use_semaphore: bool = True, stream: bool = False,
              deadline: float | None = None, pause: _RatePause | None = None):
        """One HTTP attempt loop with retries. Returns the last response; raises AccError when
        every attempt failed without a response. The permit covers one send only. ACC calls
        (`use_semaphore`) first wait out the process-wide 429 pause (re-checked after the wait
        and after taking the permit, at most RATE_LIMIT_MAX_DELAY per attempt); a 429 extends
        it. `deadline` (a `self.monotonic()` time, None = none): no attempt, pause, permit wait
        or backoff runs past it, and each attempt's timeouts fit in the time left; out of time
        -> AccError(NO_RESPONSE). `pause`: the 429 pause this call waits for and extends
        (None = the process-wide RATE_PAUSE; Submittals calls pass SUBMITTALS_RATE_PAUSE)."""
        pause = RATE_PAUSE if pause is None else pause
        last_exc: Exception | None = None
        honored = 0.0  # the 429 pause deadline this call has already waited for
        for attempt in range(MAX_ATTEMPTS):
            resp = None
            if deadline is not None and self.monotonic() >= deadline:
                raise self._out_of_time(method, url)
            try:
                if use_semaphore:
                    honored = self._acquire_acc_permit(honored, deadline, pause)
                    try:
                        resp = self.http.request(method, url, headers=headers, params=params,
                                                 json=json, timeout=self._timeout(deadline),
                                                 stream=stream)
                    finally:
                        ACC_SEMAPHORE.release()
                else:
                    resp = self.http.request(method, url, headers=headers, params=params,
                                             json=json, timeout=self._timeout(deadline),
                                             stream=stream)
            except _OutOfTime:
                raise self._out_of_time(method, url) from None
            except _TRANSIENT_EXC as e:
                last_exc = e
            stats.record_call(self.project_id, method, url,
                              resp.status_code if resp is not None else type(last_exc).__name__)
            if resp is not None and resp.status_code not in RETRY_STATUSES:
                return resp
            status = resp.status_code if resp is not None else None
            delay = _backoff(attempt, resp.headers if resp is not None else None, status)
            if status == 429:
                stats.record_rate_limited()
                if use_semaphore:  # ACC itself is limiting us: every caller pauses
                    mine = self.monotonic() + delay
                    pause.extend(mine)
                    honored = max(honored, mine)  # this call sleeps `delay` below
            if attempt == MAX_ATTEMPTS - 1:
                break
            if stream and resp is not None:
                resp.close()  # a streamed body is not read; free its connection before retrying
            if deadline is not None and self.monotonic() + delay >= deadline:
                raise self._out_of_time(method, url)  # the retry would start too late
            stats.record_retry(self.project_id, method, url, delay)
            # Never log the raw URL or exception text: a pre-signed URL is a credential.
            logger.warning("ACC %s %s: %s; retry in %.1fs", method, redact_url(url),
                           resp.status_code if resp is not None else type(last_exc).__name__,
                           delay)
            self.sleep(delay)
        stats.record_gave_up()
        logger.warning("ACC %s %s: gave up after %d attempts (%s)", method, stats.template(url),
                       MAX_ATTEMPTS, resp.status_code if resp is not None
                       else type(last_exc).__name__)
        if resp is not None:
            return resp
        raise AccError(NO_RESPONSE, f"{method} {redact_url(url)}: {type(last_exc).__name__}")

    @staticmethod
    def _auth_headers(token: str) -> dict:
        return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    @staticmethod
    def _checked(resp) -> dict:
        if not (200 <= resp.status_code < 300):
            raise AccError(resp.status_code, resp.text)
        return _body(resp)

    def request(self, method: str, path: str, *, params=None, json=None,
                deadline: float | None = None, pause: _RatePause | None = None) -> dict:
        """One ACC call (see `_send`; `deadline` bounds it, `pause` picks the 429 pause)."""
        creds = self.store.get_credentials(self.project_id)
        if creds is None:
            raise AccAuthExpired()
        creds = self._refresh_if_expiring(creds)
        url = self._url(path)
        resp = self._send(method, url, headers=self._auth_headers(creds.access_token),
                          params=params, json=json, deadline=deadline, pause=pause)
        if resp.status_code == 401:
            # Outside the semaphore: serialized refresh (no-op if someone else already did).
            creds = self.store.refresh_locked(self.project_id, creds.version, self._refresh)
            resp = self._send(method, url, headers=self._auth_headers(creds.access_token),
                              params=params, json=json, deadline=deadline, pause=pause)
            if resp.status_code == 401:
                raise AccAuthExpired()
        return self._checked(resp)

    def _cooling_down(self) -> bool:
        failed_at = self._early_refresh_failed_at
        return failed_at is not None and self.now() - failed_at < timedelta(
            seconds=EARLY_REFRESH_COOLDOWN_SECONDS)

    def _refresh_if_expiring(self, creds):
        expires_at = creds.expires_at
        if expires_at is None:
            return creds
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        now = self.now()
        if expires_at - now > timedelta(seconds=REFRESH_AHEAD_SECONDS):
            return creds
        if self._cooling_down():
            return creds  # a 401 still refreshes through the normal path

        def refresh(refresh_token: str) -> dict:
            # checked again under the refresh lock: callers queued behind a failed attempt
            # must not each retry it while the credentials are unchanged
            if self._cooling_down():
                raise _CoolingDown()
            return self._refresh(refresh_token)

        try:
            # serialized: a no-op returning the new creds if another caller already refreshed
            return self.store.refresh_locked(self.project_id, creds.version, refresh)
        except AccAuthExpired:
            raise  # refresh token dead: the store disconnected; a 401 path would end the same
        except _CoolingDown:
            return creds
        except Exception as e:  # noqa: BLE001 - the old token may still work; 401 path retries
            self._early_refresh_failed_at = self.now()  # when it failed, not when it started
            logger.warning("ACC early token refresh failed (%s); using the current token",
                           type(e).__name__)
            return creds

    def _note_truncated(self, path: str, max_pages: int) -> None:
        """A paged read stopped at `max_pages` while ACC said more pages remain: what was read
        is returned as is, but say so (template only: no ids)."""
        url = self._url(path)
        tmpl = stats.template(url)
        with self._truncations_lock:
            self.truncations[tmpl] += 1
        stats.record_truncated(self.project_id, url)
        logger.warning("ACC GET %s: stopped at the %d-page cap with more pages left; the "
                       "result is incomplete", tmpl, max_pages)

    def truncated_total(self) -> int:
        """Reads cut short at a page cap so far (all paths), for a before/after diff."""
        with self._truncations_lock:
            return sum(self.truncations.values())

    def _offset_pages(self, path: str, *, limit: int, max_pages: int | None = None,
                      offset_first: bool = False, follow_token: bool = False,
                      rows: Callable[[dict], list] = _results) -> Iterator[list]:
        """`rows(page)` of every page of a GET paged by `limit` + `offset` against
        `pagination.totalResults` (stops on an empty page, no total, or the total reached).
        `offset_first`: the first request sends `offset=0` too. `follow_token`: a
        `pagination.nextToken` wins over the offset (stops on a repeated token or an empty
        page). `max_pages` (None = unbounded): stopping there with more left is noted
        (`_note_truncated`). Offsets count the `rows` of each page."""
        params: dict[str, Any] = {"limit": limit}
        if offset_first:
            params["offset"] = 0
        seen_tokens: set[str] = set()
        offset = 0
        pages = 0
        while max_pages is None or pages < max_pages:
            pages += 1
            page = self.request("GET", path, params=dict(params))
            results = rows(page)
            yield results
            pagination = page.get("pagination") or {}
            token = pagination.get("nextToken") if follow_token else None
            if token:
                if token in seen_tokens or not results:
                    return
                seen_tokens.add(token)
                params = {"limit": limit, "nextToken": token}
                continue
            total = pagination.get("totalResults")
            offset += len(results)
            if not results or total is None or offset >= int(total):
                return
            params = {"limit": limit, "offset": offset}
        self._note_truncated(path, max_pages)

    def _link_pages(self, path: str, max_pages: int,
                    deadline: float | None = None) -> Iterator[dict]:
        """Pages of a Data Management listing: follows `links.next` by page number (no
        `page[number]` on the first request), stops on an empty `data` or no next link; up to
        `max_pages` (stopping there with more left is noted, `_note_truncated`). `deadline`
        bounds every page read (`_send`)."""
        for page_no in range(max_pages):
            page = self.request("GET", path, params={"page[number]": page_no} if page_no else None,
                                deadline=deadline)
            yield page
            if not page.get("data") or not ((page.get("links") or {}).get("next") or {}).get("href"):
                return
        self._note_truncated(path, max_pages)

    # ------------------------------------------------------------ AccLike

    def _platform_id(self) -> str:
        if not self.platform_project_id:
            raise AccError(0, "platform project not set")
        return self.platform_project_id

    def _rfi_path(self, suffix: str) -> str:
        return f"construction/rfis/v3/projects/{_q(self._platform_id())}/{suffix}"

    def search_rfis(self, body: dict) -> dict:
        return self.request("POST", self._rfi_path("search:rfis"), json=body)

    def rfi_detail(self, rfi_id: str) -> dict:
        return self.request("GET", self._rfi_path(f"rfis/{_q(rfi_id)}"))

    def rfi_types(self) -> dict[str, str]:
        types: dict[str, str] = {}
        for results in self._offset_pages(self._rfi_path("rfi-types"), limit=PAGE_LIMIT,
                                          offset_first=True):
            for item in results:
                if item.get("id") and item.get("name"):
                    types[item["id"]] = item["name"]
        return types

    def rfi_activities(self, rfi_id: str) -> list[dict]:
        """Every activity-log entry of one RFI. Follows `pagination.nextToken` (or limit/offset
        when the response gives `totalResults`), up to ACTIVITY_MAX_PAGES pages."""
        path = self._rfi_path(f"rfis/{_q(rfi_id)}/activities")
        out: list[dict] = []
        for results in self._offset_pages(path, limit=ACTIVITY_PAGE_LIMIT,
                                          max_pages=ACTIVITY_MAX_PAGES, follow_token=True,
                                          rows=_dict_results):
            out.extend(results)
        return out

    def rfi_comments(self, rfi_id: str) -> list[dict]:
        """Every comment of one RFI (`GET rfis/{id}/comments`, APS RFIs v3: limit/offset paging
        with `pagination.totalResults`), up to COMMENTS_MAX_PAGES pages. AccError(404) when
        the RFI is gone."""
        path = self._rfi_path(f"rfis/{_q(rfi_id)}/comments")
        out: list[dict] = []
        for raw in self._offset_pages(path, limit=COMMENTS_PAGE_LIMIT,
                                      max_pages=COMMENTS_MAX_PAGES):
            out.extend(r for r in raw if isinstance(r, dict))
        return out

    def rfi_attachments(self, rfi_id: str) -> list[dict]:
        """The attachment records of one RFI (`GET rfis/{id}/attachments`, read-only): the
        real file name (`displayName`) of each file, its internal `fileName` in the attachment
        folder, `attachmentType` ("rfi" / "rfiResponse"), `domainEntityId` (the response),
        `createdBy/At`, `deletedAt`. Follows `pagination` (nextToken, or limit/offset with
        `totalResults`) up to FOLDER_MAX_PAGES pages; none = one page. AccError(404) when the
        RFI is gone. It may not list files added to the folder another way."""
        path = self._rfi_path(f"rfis/{_q(rfi_id)}/attachments")
        out: list[dict] = []
        for raw in self._offset_pages(path, limit=PAGE_LIMIT, max_pages=FOLDER_MAX_PAGES,
                                      follow_token=True):
            out.extend(r for r in raw if isinstance(r, dict))
        return out

    def _dm_project_id(self) -> str:
        """Data Management endpoints need the "b."-prefixed project id; RFI endpoints do not."""
        pid = self._platform_id()
        return pid if pid.startswith("b.") else f"b.{pid}"

    def _folder_pages(self, folder_urn: str, deadline: float | None = None):
        """Pages of a Data Management folder listing (the project id needs the "b." prefix
        there). Follows `links.next` by page number, up to FOLDER_MAX_PAGES."""
        path = f"data/v1/projects/{_q(self._dm_project_id())}/folders/{_q(folder_urn)}/contents"
        return self._link_pages(path, FOLDER_MAX_PAGES, deadline)

    def folder_contents(self, folder_urn: str) -> list[dict]:
        """Items of an RFI attachment folder, every page (see `_folder_pages`)."""
        items: list[dict] = []
        for page in self._folder_pages(folder_urn):
            items.extend(d for d in page.get("data") or [] if isinstance(d, dict))
        return items

    def folder_files(self, folder_urn: str, *, deadline: float | None = None) -> list[dict]:
        """The files of an RFI attachment folder, every page, in listing order:
        `{"name", "versionId", "size": int|None, "modifiedAt": str|None}`. Sub-folders (and
        items without a tip version) are skipped: an RFI folder holds files only. Size comes
        from the tip version in the page's `included` list when ACC sends it. `deadline`
        (a `self.monotonic()` time) bounds every page read."""
        files: list[dict] = []
        for page in self._folder_pages(folder_urn, deadline):
            versions = {v.get("id"): v for v in page.get("included") or []
                        if isinstance(v, dict) and v.get("id")}
            for item in page.get("data") or []:
                if not isinstance(item, dict) or str(item.get("type") or "") == "folders":
                    continue
                version_id = (((item.get("relationships") or {}).get("tip") or {})
                              .get("data") or {}).get("id")
                if not version_id:
                    continue
                attrs = item.get("attributes") or {}
                version = versions.get(version_id) or {}
                v_attrs = version.get("attributes") or {}
                self._remember_storage(version_id, version)
                size = v_attrs.get("storageSize")
                files.append({
                    "name": str(attrs.get("displayName") or v_attrs.get("name") or "").strip(),
                    "versionId": version_id,
                    "size": int(size) if isinstance(size, (int, float)) and size >= 0 else None,
                    "modifiedAt": attrs.get("lastModifiedTime") or v_attrs.get("lastModifiedTime"),
                })
        return files

    def location_nodes(self) -> list[dict]:
        """Every node of the default locations tree (paged by limit/offset)."""
        path = (f"construction/locations/v2/projects/{_q(self._platform_id())}"
                "/trees/default/nodes")
        nodes: list[dict] = []
        for results in self._offset_pages(path, limit=PAGE_LIMIT, offset_first=True):
            nodes.extend(r for r in results if isinstance(r, dict))
        return nodes

    def submittals_get(self, path: str, params: dict | None = None) -> dict:
        """One GET under `construction/submittals/v2/projects/{platform id}/` (same token,
        retry and permit machinery), honoring and extending only SUBMITTALS_RATE_PAUSE."""
        base = f"{SUBMITTALS_BASE}/{_q(self._platform_id())}"
        return self.request("GET", f"{base}/{path.lstrip('/')}", params=params,
                            pause=SUBMITTALS_RATE_PAUSE)

    def oss_signed_download(self, bucket: str, object_key: str) -> str:
        """A one-use pre-signed download URL of an OSS object (`data:read`). The URL is a
        credential: never log, audit or return it to a client."""
        signed = self.request(
            "GET", f"oss/v2/buckets/{_q(bucket)}/objects/{_q(object_key)}/signeds3download",
            params={"minutesExpiration": 5, "public-resource-fallback": "true"})
        url = signed.get("url")
        if not url:
            raise AccError(502, "signed url missing")
        return str(url)

    def credentials_version(self) -> int:
        """Connection generation (bumped only by replace/clear_connection, not by refresh)."""
        ident = self.store.get_acc_identity(self.project_id)
        if ident is None or not ident.get("connected"):
            raise AccAuthExpired()
        return int(ident["version"])

    # ------------------------------------------------------------ OAuth

    def _token_post(self, form: dict):
        """Direct token endpoint POST: form body, no semaphore, no retries."""
        try:
            return self.http.request("POST", TOKEN_URL, data=form, timeout=TOKEN_TIMEOUT,
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        except _TRANSIENT_EXC as e:
            # a connect timeout never sent the request; anything else may have reached ACC
            if form.get("grant_type") == "refresh_token" and not isinstance(
                    e, requests.ConnectTimeout):
                self.refresh_response_lost_at = self.now()
                stats.record_token_refresh_lost()
                logger.error("ACC token refresh response lost (%s); the stored refresh token "
                             "may be stale", type(e).__name__)
            raise AccError(NO_RESPONSE, f"token endpoint: {type(e).__name__}") from None

    @staticmethod
    def _token_body(resp) -> dict:
        try:
            tok = resp.json()
        except ValueError:
            tok = None
        if not isinstance(tok, dict) or not tok.get("access_token") or "expires_in" not in tok:
            raise AccError(502, "token response missing access_token/expires_in")
        return tok

    def _refresh(self, refresh_token: str) -> dict:
        resp = self._token_post({
            "grant_type": "refresh_token",
            "client_id": self.settings.aps_client_id,
            "client_secret": self.settings.aps_client_secret,
            "refresh_token": refresh_token,
            "scope": SCOPES,
        })
        if resp.status_code in (400, 401):
            try:
                err = (resp.json() or {}).get("error")
            except (ValueError, AttributeError):
                err = None
            if err == "invalid_grant":
                raise AccAuthExpired()
        if not (200 <= resp.status_code < 300):
            raise AccError(resp.status_code, resp.text)
        return self._token_body(resp)

    def authorize_url(self, state: str) -> str:
        return authorize_url(self.settings, state)

    def exchange_code(self, code: str) -> dict:
        """Exchange an authorization code for tokens (`access_token`, `refresh_token`,
        `expires_in`). Stores nothing: the caller verifies the account first."""
        resp = self._token_post({
            "grant_type": "authorization_code",
            "client_id": self.settings.aps_client_id,
            "client_secret": self.settings.aps_client_secret,
            "code": code,
            "redirect_uri": self.settings.aps_redirect_uri,
        })
        if not (200 <= resp.status_code < 300):
            raise AccError(resp.status_code, resp.text)
        tok = self._token_body(resp)
        if not tok.get("refresh_token"):
            raise AccError(502, "token response missing refresh_token")
        return {"access_token": tok["access_token"], "refresh_token": tok["refresh_token"],
                "expires_in": int(tok["expires_in"])}

    def connect_with_code(self, code: str, *, by: str = "system") -> None:
        """Exchange the code and store the tokens with no identified platform user (a
        project without a platform project: identified once one is chosen)."""
        tok = self.exchange_code(code)
        self.store.replace_connection(self.project_id, tok["access_token"],
                                      tok["refresh_token"], tok["expires_in"], None, "", by=by)

    def _request_with_token(self, method: str, path: str, token: str, *, json=None) -> dict:
        """One call with a raw (not stored) access token: no refresh; 401 -> AccAuthExpired."""
        resp = self._send(method, self._url(path), headers=self._auth_headers(token), json=json)
        if resp.status_code == 401:
            raise AccAuthExpired()
        return self._checked(resp)

    def identify(self, access_token: str | None = None) -> dict:
        """The platform account behind the connection - or behind `access_token`, a token not
        stored yet - proven against `platform_project_id` (`users/me` plus a 1-row RFI
        search). ACC 403 -> AccError(403)."""
        if access_token is None:
            call = self.request
        else:
            def call(method, path, *, json=None):
                return self._request_with_token(method, path, access_token, json=json)
        me = call("GET", self._rfi_path("users/me"))
        user = me.get("user") or {}
        user_id = user.get("id")
        if not user_id:
            raise AccError(502, "users/me returned no user id")
        email = user.get("email") or ""
        call("POST", self._rfi_path("search:rfis"),
             json={"limit": 1, "offset": 0, "filter": {"includeHidden": True}})
        return {"user_id": user_id, "name": user.get("name") or email, "email": email}

    # ------------------------------------------------------------ hubs / projects

    def list_hubs(self) -> list[dict]:
        page = self.request("GET", "project/v1/hubs")
        return [{"id": h["id"], "name": (h.get("attributes") or {}).get("name") or "",
                 "region": (h.get("attributes") or {}).get("region") or ""}
                for h in (page.get("data") or []) if isinstance(h, dict) and h.get("id")]

    def list_projects(self, hub_id: str) -> list[dict]:
        """Every project of a hub (Data Management, paged by `links.next`); ids come back
        without the "b." prefix."""
        path = f"project/v1/hubs/{_q(hub_id)}/projects"
        out: list[dict] = []
        for page in self._link_pages(path, PROJECT_MAX_PAGES):
            for p in page.get("data") or []:
                if isinstance(p, dict) and p.get("id"):
                    pid = p["id"]
                    out.append({"id": pid[2:] if pid.startswith("b.") else pid,
                                "name": (p.get("attributes") or {}).get("name") or ""})
        return out

    # ------------------------------------------------------------ download

    @staticmethod
    def _storage_urn(version: dict) -> str | None:
        storage = (((version.get("data") or version).get("relationships") or {})
                   .get("storage") or {})
        return (storage.get("data") or {}).get("id")

    def _remember_storage(self, version_id: str, version: dict) -> None:
        urn = self._storage_urn(version) if version else None
        if not urn or not urn.startswith(STORAGE_URN_PREFIX) or "/" not in urn:
            return
        if len(self._storage_urns) >= STORAGE_URN_MEMO_MAX:
            self._storage_urns.clear()  # rare; a miss only costs the GET versions call
        self._storage_urns[version_id] = urn

    def iter_version(self, version_id: str, chunk_size: int = 1024 * 1024, *,
                     deadline: float | None = None) -> Iterator[bytes]:
        """The bytes of one file version, streamed in chunks (never the whole file in memory):
        version -> storage urn -> signed S3 URL (ACC calls, semaphore) -> S3 GET (pre-signed,
        unauthenticated, outside the semaphore). Closing the generator closes the response.
        `deadline` (a `self.monotonic()` time) bounds every call, its retries and waits, and
        each S3 read (its read timeout fits in the time left when the GET starts)."""
        storage_urn = self._storage_urns.get(version_id)
        if storage_urn is None:
            pid = _q(self._dm_project_id())  # Data Management needs the "b." prefixed id
            version = self.request("GET", f"data/v1/projects/{pid}/versions/{_q(version_id)}",
                                   deadline=deadline)
            storage_urn = self._storage_urn({"data": version.get("data") or {}})
        prefix = STORAGE_URN_PREFIX
        if not storage_urn or not storage_urn.startswith(prefix) or "/" not in storage_urn:
            raise AccError(502, f"invalid storage urn {storage_urn!r}")
        bucket, object_id = storage_urn[len(prefix):].split("/", 1)

        signed = self.request(
            "GET", f"oss/v2/buckets/{_q(bucket)}/objects/{_q(object_id)}/signeds3download",
            params={"minutesExpiration": 5, "public-resource-fallback": "true"}, deadline=deadline)
        url = signed.get("url")
        if not url:
            raise AccError(502, "signed url missing")
        yield from self.iter_signed_url(url, chunk_size, deadline=deadline)

    def iter_signed_url(self, url: str, chunk_size: int = 1024 * 1024, *,
                        deadline: float | None = None) -> Iterator[bytes]:
        """The bytes behind a pre-signed download URL (S3 / OSS; unauthenticated, outside the
        semaphore), streamed in chunks; closing the generator closes the response. The URL is
        a credential: errors name only its redacted form."""
        # Never put the raw URL or exception text in errors: a pre-signed URL is a credential.
        failed = f"S3 download failed: GET {redact_url(url)}"
        try:
            resp = self._send("GET", url, use_semaphore=False, stream=True,
                              deadline=deadline)
        except requests.RequestException as e:
            raise AccError(NO_RESPONSE, f"{failed}: {type(e).__name__}") from None
        try:
            if not (200 <= resp.status_code < 300):
                # S3 error bodies can echo the signature; keep them out of the exception.
                raise AccError(resp.status_code, failed)
            try:
                for block in resp.iter_content(chunk_size):
                    if block:
                        yield block
            except requests.RequestException as e:
                raise AccError(NO_RESPONSE, f"{failed}: {type(e).__name__}") from None
        finally:
            resp.close()
