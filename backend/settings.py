"""Process settings read from the environment (and `.env` via python-dotenv)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import urlparse

from dotenv import load_dotenv

from backend.secrets_box import ENV_ALLOW_PLAINTEXT, ENV_KEYS, parse_keys

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
DEFAULT_PG_HOST = "nya-codesearch-cus.postgres.database.azure.com"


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

    @property
    def frontend_url(self) -> str:
        """The origin used for post-login redirects (the first configured one)."""
        return self.frontend_origins[0]

    @classmethod
    def from_env(cls, require_entra: bool = True) -> "Settings":
        load_dotenv()

        app_env = (_get("APP_ENV") or "prod").lower()
        if app_env not in ("dev", "prod"):
            raise RuntimeError(f"APP_ENV must be 'dev' or 'prod', got {app_env!r}")
        auth_mode = (_get("AUTH_MODE") or "entra").lower()
        if auth_mode not in ("entra", "dev"):
            raise RuntimeError(f"AUTH_MODE must be 'entra' or 'dev', got {auth_mode!r}")
        bind_host = _get("BIND_HOST") or ("127.0.0.1" if app_env == "dev" else "0.0.0.0")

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

        return cls(
            app_env=app_env,
            bind_host=bind_host,
            aps_client_id=_get("APS_CLIENT_ID"),
            aps_client_secret=_get("APS_CLIENT_SECRET"),
            aps_redirect_uri=_get("APS_REDIRECT_URI"),
            frontend_origins=origins,
            pg_host=_get("PG_HOST") or DEFAULT_PG_HOST,
            pg_db=_get("PG_DB") or "cadocmgr",
            pg_user=_get("PG_USER"),
            entra_tenant_id=_get("ENTRA_TENANT_ID"),
            entra_api_audience=_get("ENTRA_API_AUDIENCE"),
            auth_mode=auth_mode,
            firm_admins=_email_set("FIRM_ADMINS"),
            firm_principals=_email_set("FIRM_PRINCIPALS"),
            token_enc_keys=token_keys,
            token_plaintext_allowed=allow_plaintext and not token_keys,
        )
