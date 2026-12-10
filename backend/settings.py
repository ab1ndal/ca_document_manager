"""Process settings read from the environment (and an env file via python-dotenv: `ENV_FILE`,
else `.env.local`; `.env` is retired)."""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import urlparse

from dotenv import load_dotenv

from backend.secrets_box import ENV_ALLOW_PLAINTEXT, ENV_KEYS, parse_keys

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
DEFAULT_PG_HOST = "nya-codesearch-cus.postgres.database.azure.com"
DEFAULT_PG_PORT = 5432
LOCAL_ENV_FILE = ".env.local"  # the local database and test values (scripts/local_db_setup.py)
PROD_ENV_FILE = ".env.production"  # the live (Azure) settings, only via ENV_FILE on purpose
RETIRED_ENV_FILE = ".env"  # no longer read
RETIRED_CATALOG_SOURCE = "FIELD_CATALOG_SOURCE"  # the legacy field list switch; ignored

log = logging.getLogger(__name__)


def is_local_host(host: str | None) -> bool:
    """A database on this machine (password auth); anything else is Azure (Entra token)."""
    return bool(host) and host.strip().lower() in LOOPBACK_HOSTS


def loopback_hostaddr(host: str) -> str:
    """The loopback address a local connection pins as `hostaddr` (localhost / 127.0.0.1 ->
    127.0.0.1, ::1 -> ::1): an inherited PGHOSTADDR then never redirects it."""
    if not is_local_host(host):
        raise ValueError("not a local host")
    return "::1" if host.strip() == "::1" else "127.0.0.1"


_PLAIN_DB_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,62}")


def is_plain_db_name(name: str | None) -> bool:
    """A bare identifier: never a URI or `key=value` connection string (pg_restore / pg_dump
    `-d` would read those as connection parameters)."""
    return bool(name) and _PLAIN_DB_NAME.fullmatch(name) is not None


def env_file_path(environ, base) -> str | None:
    """The env file to load: `ENV_FILE` (as given), else `<base>/.env.local` when it exists,
    else None (environment only, as on Azure). The retired `.env` is never chosen."""
    explicit = (environ.get("ENV_FILE") or "").strip()
    if explicit:
        return explicit
    local = os.path.join(str(base), LOCAL_ENV_FILE)
    return local if os.path.isfile(local) else None


def _load_env_file() -> None:
    """`ENV_FILE` (missing = error), else `.env.local` in the current directory, else nothing;
    a lone `.env` is only warned about. Values already in the environment win."""
    cwd = os.getcwd()
    path = env_file_path(os.environ, cwd)
    if _get("ENV_FILE") is not None:
        if not os.path.isfile(path):
            raise RuntimeError(f"ENV_FILE names a file that does not exist: {path!r}")
        load_dotenv(path)
        return
    if path is not None:
        load_dotenv(path)
        return
    if os.path.isfile(os.path.join(cwd, RETIRED_ENV_FILE)):
        # logging's last-resort handler prints this to stderr when logging is not set up yet
        log.warning(".env is no longer read: run scripts/local_db_setup.py (creates"
                    " .env.local) or use ENV_FILE=.env.production")


def _port(raw: str | None) -> int:
    if raw is None:
        return DEFAULT_PG_PORT
    try:
        port = int(raw)
    except ValueError:
        port = 0
    if not 0 < port < 65536:
        raise RuntimeError(f"PG_PORT must be a port number (1-65535), got {raw!r}")
    return port


def _get(name: str) -> str | None:
    value = os.environ.get(name)
    if value is None:
        return None
    value = value.strip()
    return value or None


def _email_set(name: str) -> frozenset[str]:
    return frozenset(e.strip().lower() for e in (_get(name) or "").split(",") if e.strip())


def _origin_is_local(origin: str) -> bool:
    try:
        host = urlparse(origin).hostname
    except ValueError:
        return False
    return host in LOOPBACK_HOSTS


_DOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+$")


def _firm_directory() -> tuple[str, int, frozenset[str]]:
    """FIRM_DIRECTORY_SOURCE / FIRM_DIRECTORY_REFRESH_HOUR / FIRM_EMAIL_DOMAINS; a bad value is
    a startup error naming the variable."""
    source = (_get("FIRM_DIRECTORY_SOURCE") or "off").lower()
    if source not in ("off", "graph"):
        raise RuntimeError(f"FIRM_DIRECTORY_SOURCE must be 'off' or 'graph', got {source!r}")
    raw_hour = _get("FIRM_DIRECTORY_REFRESH_HOUR")
    try:
        hour = 5 if raw_hour is None else int(raw_hour)
    except ValueError:
        hour = -1
    if not 0 <= hour <= 23:
        raise RuntimeError("FIRM_DIRECTORY_REFRESH_HOUR must be a Pacific hour 0-23,"
                           f" got {raw_hour!r}")
    domains = set()
    for part in (_get("FIRM_EMAIL_DOMAINS") or "").split(","):
        d = part.strip().lower().lstrip("@")
        if not d:
            continue
        if not _DOMAIN_RE.match(d):
            raise RuntimeError("FIRM_EMAIL_DOMAINS must be a comma list of email domains"
                               f" (e.g. example.com), got {part.strip()!r}")
        domains.add(d)
    return source, hour, frozenset(domains)


@dataclass(frozen=True)
class Settings:
    app_env: Literal["dev", "prod"]
    bind_host: str
    aps_client_id: str
    aps_client_secret: str
    aps_redirect_uri: str
    frontend_origins: tuple[str, ...]
    pg_host: str
    pg_db: str
    pg_user: str
    entra_tenant_id: str | None
    entra_api_audience: str | None
    auth_mode: Literal["entra", "dev"]
    firm_admins: frozenset[str] = frozenset()
    firm_principals: frozenset[str] = frozenset()
    # Fernet keys for stored ACC tokens (backend/secrets_box.py), current first. Empty only
    # with APP_ENV=dev and TOKEN_ENC_ALLOW_PLAINTEXT=1 (then tokens are stored as plaintext).
    token_enc_keys: tuple[str, ...] = field(default=(), repr=False)
    token_plaintext_allowed: bool = False
    pg_port: int = DEFAULT_PG_PORT
    # Local database only (password auth); None on Azure (Entra token, backend/db.py).
    pg_password: str | None = field(default=None, repr=False)
    # server log lines: "json" (one JSON object per line) or "text" (the rollback lever)
    log_format: Literal["json", "text"] = "json"
    # LIVE_UPDATES (default on; "0" / "false" / "off" / "no" = off): the live stream and the
    # NYA cell locks (docs/superpowers/plans/2026-12-06-cell-lock-live-updates.md). Off: both
    # answer 503 live_off, no live pool or listener is started and value writes ignore locks.
    live_updates: bool = True
    # RFI_ROUNDS (default on; "0" / "false" / "off" / "no" = off): reopened RFIs as one table
    # row per review round (docs/runbooks/rfi-review-rounds.md). Off: one row per RFI exactly
    # as before (views, exports, dashboard, tally); the sync keeps writing `rfi_rounds`.
    rfi_rounds: bool = True
    # The NYA firm list's Microsoft Entra refresh (docs/runbooks/firm-directory.md):
    # FIRM_DIRECTORY_SOURCE "off" (default: no Graph call ever; CSV upload and manual adds
    # still work) | "graph" (the daily loop and "Refresh now" read Entra);
    # FIRM_DIRECTORY_REFRESH_HOUR the Pacific hour the daily refresh is due from (0-23,
    # default 5); FIRM_EMAIL_DOMAINS (lower-cased) only feed the review suggestions.
    firm_directory_source: Literal["off", "graph"] = "off"
    firm_directory_refresh_hour: int = 5
    firm_email_domains: frozenset[str] = frozenset()

    @property
    def frontend_url(self) -> str:
        """The origin used for post-login redirects (the first configured one)."""
        return self.frontend_origins[0]

    @classmethod
    def from_env(cls, require_entra: bool = True) -> "Settings":
        _load_env_file()
        if _get(RETIRED_CATALOG_SOURCE) is not None:
            # loud, never a startup failure: a leftover App Service setting must not take the
            # API down (every project reads its field catalog)
            log.warning("%s is retired and ignored", RETIRED_CATALOG_SOURCE)

        app_env = (_get("APP_ENV") or "prod").lower()
        if app_env not in ("dev", "prod"):
            raise RuntimeError(f"APP_ENV must be 'dev' or 'prod', got {app_env!r}")
        auth_mode = (_get("AUTH_MODE") or "entra").lower()
        if auth_mode not in ("entra", "dev"):
            raise RuntimeError(f"AUTH_MODE must be 'entra' or 'dev', got {auth_mode!r}")
        bind_host = _get("BIND_HOST") or ("127.0.0.1" if app_env == "dev" else "0.0.0.0")
        log_format = (_get("LOG_FORMAT") or "json").lower()
        if log_format not in ("json", "text"):
            raise RuntimeError(f"LOG_FORMAT must be 'json' or 'text', got {log_format!r}")

        required = ["APS_CLIENT_ID", "APS_CLIENT_SECRET", "APS_REDIRECT_URI",
                    "FRONTEND_URL", "PG_USER"]
        if require_entra and auth_mode == "entra":
            required += ["ENTRA_TENANT_ID", "ENTRA_API_AUDIENCE"]
        missing = [k for k in required if not _get(k)]
        if missing:
            raise RuntimeError("Missing required environment variables: " + ", ".join(missing))

        origins = tuple(o.strip().rstrip("/") for o in _get("FRONTEND_URL").split(",") if o.strip())
        if not origins:
            raise RuntimeError("Missing required environment variables: FRONTEND_URL")

        if auth_mode == "dev":
            problems = []
            if app_env != "dev":
                problems.append("APP_ENV is not 'dev'")
            if bind_host not in LOOPBACK_HOSTS:
                problems.append(f"bind host {bind_host!r} is not loopback")
            bad = [o for o in origins if not _origin_is_local(o)]
            if bad:
                problems.append(f"non-local frontend origins {bad}")
            if problems:
                raise RuntimeError("AUTH_MODE=dev refused: " + "; ".join(problems))

        token_keys = parse_keys(_get(ENV_KEYS))  # malformed key -> error naming its position
        allow_plaintext = (_get(ENV_ALLOW_PLAINTEXT) or "").lower() in ("1", "true", "yes")
        if not token_keys:
            if app_env != "dev":
                raise RuntimeError(
                    f"Missing required environment variables: {ENV_KEYS} (APP_ENV=prod never"
                    " stores ACC tokens unencrypted; generate one with"
                    " `python -m backend.tokens_cli genkey`)")
            if not allow_plaintext:
                raise RuntimeError(
                    f"{ENV_KEYS} is not set. Use the same keys as production (the database is"
                    f" shared), or set {ENV_ALLOW_PLAINTEXT}=1 to store tokens as plaintext"
                    " (APP_ENV=dev with a private database only)")

        pg_host = _get("PG_HOST") or DEFAULT_PG_HOST
        pg_port = _port(_get("PG_PORT"))
        pg_password = _get("PG_PASSWORD")
        if is_local_host(pg_host):
            if not pg_password:
                raise RuntimeError(
                    f"Missing required environment variables: PG_PASSWORD (PG_HOST {pg_host!r}"
                    " is a local database: password auth; see scripts/local_db_setup.py)")
        else:
            if pg_password:
                raise RuntimeError(
                    f"PG_PASSWORD is set but PG_HOST {pg_host!r} is not local: the Azure"
                    " database takes Entra tokens only; remove PG_PASSWORD")
            allow_remote = (_get("PG_ALLOW_REMOTE") or "").lower() in ("1", "true", "yes")
            if app_env == "dev" and not allow_remote:
                raise RuntimeError(
                    f"APP_ENV=dev refused the remote database {pg_host!r}: use the local"
                    " database (PG_HOST=localhost, scripts/local_db_setup.py), or for live"
                    " access on purpose ENV_FILE=.env.production with PG_ALLOW_REMOTE=1")

        firm_source, firm_hour, firm_domains = _firm_directory()

        return cls(
            app_env=app_env,
            bind_host=bind_host,
            aps_client_id=_get("APS_CLIENT_ID"),
            aps_client_secret=_get("APS_CLIENT_SECRET"),
            aps_redirect_uri=_get("APS_REDIRECT_URI"),
            frontend_origins=origins,
            pg_host=pg_host,
            pg_db=_get("PG_DB") or "cadocmgr",
            pg_user=_get("PG_USER"),
            entra_tenant_id=_get("ENTRA_TENANT_ID"),
            entra_api_audience=_get("ENTRA_API_AUDIENCE"),
            auth_mode=auth_mode,
            firm_admins=_email_set("FIRM_ADMINS"),
            firm_principals=_email_set("FIRM_PRINCIPALS"),
            token_enc_keys=token_keys,
            token_plaintext_allowed=allow_plaintext and not token_keys,
            pg_port=pg_port,
            pg_password=pg_password,
            log_format=log_format,
            live_updates=(_get("LIVE_UPDATES") or "1").strip().lower()
            not in ("0", "false", "off", "no"),
            rfi_rounds=(_get("RFI_ROUNDS") or "1").strip().lower()
            not in ("0", "false", "off", "no"),
            firm_directory_source=firm_source,
            firm_directory_refresh_hour=firm_hour,
            firm_email_domains=firm_domains,
        )
