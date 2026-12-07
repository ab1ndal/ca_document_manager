"""Microsoft Graph user reader for the NYA firm list (plan Task 2b, R2.3 / R2.4 / R2.8).

`GraphDirectory.list_users` reads every user of the tenant (`GET /users`, `$select` + `$top=999`,
no `$filter`: guests are dropped client-side by `entra_people.from_graph`) and follows each
`@odata.nextLink` verbatim after checking it points back at Graph's `/v1.0/users` (never a token
sent elsewhere; no redirects followed). A failure on any page raises `GraphError(code)`: the caller
applies nothing from a partial read.

Error codes (shown to Admins as plain words, `lib/people.js`): `graph_no_credential` (no Azure
identity / sign-in), `graph_unauthorized` (401 after one fresh token), `graph_forbidden` (403 after
one fresh token: IT must grant `User.Read.All`), `graph_throttled` (429 / 503 / 504 four times on
one page), `graph_timeout` (the run's deadline would pass), `graph_unreachable` (network /
timeout), `graph_bad_next_link`, `graph_too_many_pages`, `graph_failed` (any other answer).

The credential (R2.8 S6) is `ManagedIdentityCredential` on App Service (`WEBSITE_HOSTNAME` set),
else `AzureCliCredential`; never `DefaultAzureCredential` (a stray `AZURE_CLIENT_*` setting would
read Graph as another principal). Logs carry codes, page counts and elapsed ms only: never the
token, a URL, names, emails or object ids.
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from typing import Callable, Literal, Mapping
from urllib.parse import urlsplit

import requests

from backend.entra_people import GRAPH_PAGE_SIZE, GRAPH_SELECT, EntraUser, from_graph

log = logging.getLogger(__name__)

GRAPH_BASE = "https://graph.microsoft.com/v1.0"
GRAPH_SCOPE = "https://graph.microsoft.com/.default"
TOKEN_EARLY_S = 300  # a cached token is renewed 5 minutes before it expires
THROTTLE_STATUSES = (429, 503, 504)
THROTTLE_TRIES = 4  # per page
RETRY_AFTER_DEFAULT_S = 10.0
RETRY_AFTER_CAP_S = 60.0
DEFAULT_DEADLINE_S = 240.0  # the whole read (R2.4 C7); the lease is renewed per page

GRAPH_ERRORS = ("graph_no_credential", "graph_unauthorized", "graph_forbidden",
                "graph_throttled", "graph_timeout", "graph_unreachable", "graph_bad_next_link",
                "graph_too_many_pages", "graph_failed")


class GraphError(Exception):
    """A Graph read that cannot be used: `code` (one of GRAPH_ERRORS), `status` (HTTP, or None)."""

    def __init__(self, code: str, status: int | None = None):
        super().__init__(code if status is None else f"{code} ({status})")
        self.code = code
        self.status = status


@dataclass
class ListResult:
    users: list[EntraUser]
    skipped: dict[str, int] = field(default_factory=dict)  # from_graph reason -> count
    pages: int = 0
    complete: bool = False  # True only when the last page had no nextLink


def default_credential(environ: Mapping[str, str] | None = None):
    """The Graph credential (R2.8 S6): the App Service managed identity when `WEBSITE_HOSTNAME`
    is set, else the developer's Azure CLI sign-in."""
    environ = os.environ if environ is None else environ
    from azure.identity import AzureCliCredential, ManagedIdentityCredential
    if environ.get("WEBSITE_HOSTNAME"):
        return ManagedIdentityCredential()
    return AzureCliCredential()


def _retry_after(response) -> float:
    raw = (getattr(response, "headers", None) or {}).get("Retry-After")
    try:
        wait = float(raw)
    except (TypeError, ValueError):
        return RETRY_AFTER_DEFAULT_S
    return min(max(wait, 0.0), RETRY_AFTER_CAP_S)


class GraphDirectory:
    """Reads the tenant's users from Microsoft Graph (application permission `User.Read.All`)."""

    def __init__(self, credential=None, *, session: requests.Session | None = None,
                 base: str = GRAPH_BASE, timeout: tuple[float, float] = (5, 30),
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic,
                 wall: Callable[[], float] = time.time,
                 credential_factory: Callable[[], object] = default_credential):
        self._credential = credential
        self._credential_factory = credential_factory
        self._session = session
        self._base = base.rstrip("/")
        parts = urlsplit(self._base)
        self._host = parts.netloc.lower()
        self._users_path = parts.path.rstrip("/") + "/users"
        self._timeout = timeout
        self._sleep = sleep
        self._clock = clock
        self._wall = wall
        self._token: str | None = None
        self._token_expires: float = 0.0

    # --- token

    def _get_token(self, *, fresh: bool = False) -> str:
        if not fresh and self._token and self._wall() < self._token_expires - TOKEN_EARLY_S:
            return self._token
        self._token = None
        try:
            if self._credential is None:
                self._credential = self._credential_factory()
            access = self._credential.get_token(GRAPH_SCOPE)
        except Exception as e:  # noqa: BLE001 - every credential failure is one code
            log.warning("graph token unavailable: %s", type(e).__name__)
            raise GraphError("graph_no_credential") from None
        self._token = access.token
        self._token_expires = float(access.expires_on)
        return self._token

    def drop_token(self) -> None:
        self._token = None

    # --- paging

    def _first_url(self) -> tuple[str, dict]:
        return (self._base + "/users",
                {"$select": ",".join(GRAPH_SELECT), "$top": str(GRAPH_PAGE_SIZE)})

    def _check_next_link(self, link) -> str:
        if not isinstance(link, str):
            raise GraphError("graph_bad_next_link")
        try:
            parts = urlsplit(link)
        except ValueError:
            raise GraphError("graph_bad_next_link") from None
        path = parts.path
        if (parts.scheme != "https" or parts.netloc.lower() != self._host
                or parts.username or parts.password or parts.fragment
                or "/../" in path + "/" or "\\" in path
                or not (path == self._users_path or path.startswith(self._users_path + "/"))):
            raise GraphError("graph_bad_next_link")
        return link

    def _remaining(self, deadline: float) -> float:
        return deadline - self._clock()

    def _get(self, url: str, params: dict | None, priority: str, deadline: float,
             on_wait: Callable[[], None] | None = None):
        """One page with the retry rules; -> the decoded JSON body. `on_wait()` runs before and
        after each throttled wait (the refresher renews its lease there)."""
        auth_retried = False
        throttled = 0
        session = self._session or requests.Session()
        self._session = session
        while True:
            remaining = self._remaining(deadline)
            if remaining <= 0:
                raise GraphError("graph_timeout")
            token = self._get_token()
            timeout = (min(self._timeout[0], remaining), min(self._timeout[1], remaining))
            try:
                r = session.get(url, params=params, timeout=timeout, allow_redirects=False,
                                headers={"Authorization": f"Bearer {token}",
                                         "Accept": "application/json",
                                         "x-ms-throttle-priority": priority})
            except requests.RequestException as e:
                log.warning("graph request failed: %s", type(e).__name__)
                raise GraphError("graph_unreachable") from None
            status = r.status_code
            if status == 200:
                try:
                    body = r.json()
                except ValueError:
                    raise GraphError("graph_failed", status) from None
                if not isinstance(body, dict) or not isinstance(body.get("value"), list):
                    raise GraphError("graph_failed", status)
                return body
            if status in (401, 403):
                # a cached token may predate a grant / revoke: one retry with a fresh one (O5)
                self.drop_token()
                if not auth_retried:
                    auth_retried = True
                    continue
                raise GraphError("graph_unauthorized" if status == 401 else "graph_forbidden",
                                 status)
            if status in THROTTLE_STATUSES:
                throttled += 1
                if throttled >= THROTTLE_TRIES:
                    raise GraphError("graph_throttled", status)
                wait = _retry_after(r)
                if wait >= self._remaining(deadline):
                    raise GraphError("graph_timeout", status)
                log.info("graph throttled: status=%d wait_s=%g try=%d", status, wait, throttled)
                if on_wait is not None:
                    on_wait()
                self._sleep(wait)
                if on_wait is not None:
                    on_wait()
                continue
            raise GraphError("graph_failed", status)

    def list_users(self, *, priority: Literal["low", "high"] = "low", max_pages: int = 100,
                   deadline_s: float = DEFAULT_DEADLINE_S,
                   on_page: Callable[[int], None] | None = None,
                   on_wait: Callable[[], None] | None = None) -> ListResult:
        """Every user of the tenant as `EntraUser` (guests and unusable objects counted in
        `skipped`). `on_page(pages_read)` runs after each page and `on_wait()` before and after
        each throttled wait (the refresher renews its lease there, so Retry-After waits never
        outlast it; whatever they raise stops the read). Raises GraphError; never returns a
        partial list."""
        if priority not in ("low", "high"):
            raise ValueError(f"unknown priority {priority!r}")
        started = self._clock()
        deadline = started + deadline_s
        users: list[EntraUser] = []
        skipped: dict[str, int] = {}
        pages = 0
        url, params = self._first_url()
        try:
            while True:
                if pages >= max_pages:
                    raise GraphError("graph_too_many_pages")
                body = self._get(url, params, priority, deadline, on_wait)
                pages += 1
                for obj in body["value"]:
                    user, reason = from_graph(obj)
                    if user is None:
                        skipped[reason] = skipped.get(reason, 0) + 1
                    else:
                        users.append(user)
                if on_page is not None:
                    on_page(pages)
                link = body.get("@odata.nextLink")
                if not link:
                    break
                url, params = self._check_next_link(link), None
        except GraphError as e:
            log.warning("graph list_users failed: code=%s status=%s pages=%d ms=%d", e.code,
                        e.status, pages, int((self._clock() - started) * 1000))
            raise
        log.info("graph list_users: pages=%d users=%d skipped=%d ms=%d", pages, len(users),
                 sum(skipped.values()), int((self._clock() - started) * 1000))
        return ListResult(users=users, skipped=dict(sorted(skipped.items())), pages=pages,
                          complete=True)
