"""Microsoft Entra v2 access-token validation and user mapping."""
from __future__ import annotations

from dataclasses import dataclass, field

import jwt
from fastapi import Depends, Request
from jwt import PyJWKClient, PyJWKClientConnectionError, PyJWKClientError

from backend.errors import AuthRequired, AuthUnavailable, Forbidden

REQUIRED_SCOPE = "access_as_user"
# Seconds to wait for Entra's signing keys (fetched under the client's lock: keep it short).
JWKS_TIMEOUT_SECONDS = 5


@dataclass(frozen=True)
class User:
    oid: str
    upn: str
    name: str
    is_admin: bool = False
    emails: frozenset[str] = frozenset()
    is_principal: bool = False
    # the bearer token's expiry (`exp`, epoch seconds); None = no token (dev auth). A live
    # stream ends by then (`bye{max_age}`), so a reconnect re-validates the token. Not part
    # of the user's identity (equality, hash).
    exp: float | None = field(default=None, compare=False)


def user_emails(claims: dict) -> frozenset[str]:
    """Lower-cased identities usable for authorization: `preferred_username` and `upn` only
    (the `email` claim is mutable/unverified)."""
    out = set()
    for key in ("preferred_username", "upn"):
        v = claims.get(key)
        if isinstance(v, str) and v.strip():
            out.add(v.strip().lower())
    return frozenset(out)


def is_guest(claims: dict) -> bool:
    if claims.get("acct") == 1:
        return True
    return any("#ext#" in (claims.get(k) or "").lower()
               for k in ("preferred_username", "upn") if isinstance(claims.get(k), str))


class TokenValidator:
    def __init__(self, tenant_id: str, audience: str, jwks_client=None, *,
                 firm_admins: frozenset[str] = frozenset(),
                 firm_principals: frozenset[str] = frozenset()):
        self.firm_admins = frozenset(firm_admins)
        self.firm_principals = frozenset(firm_principals)
        self.tenant_id = tenant_id
        self.audience = audience
        self.issuer = f"https://login.microsoftonline.com/{tenant_id}/v2.0"
        self.jwks_client = jwks_client or PyJWKClient(
            f"https://login.microsoftonline.com/{tenant_id}/discovery/v2.0/keys",
            lifespan=3600, timeout=JWKS_TIMEOUT_SECONDS)

    def validate(self, raw_jwt: str) -> User:
        try:
            key = self.jwks_client.get_signing_key_from_jwt(raw_jwt)
            claims = jwt.decode(
                raw_jwt, key.key, algorithms=["RS256"],
                audience=[self.audience, f"api://{self.audience}"],
                issuer=self.issuer, leeway=60,
                options={"require": ["exp", "iat", "nbf", "aud", "iss", "tid", "oid"]})
        except PyJWKClientConnectionError:
            # Entra's keys can't be fetched: our outage, not a bad token (a 401 would look
            # like the user was signed out)
            raise AuthUnavailable() from None
        except (jwt.PyJWTError, PyJWKClientError):
            raise AuthRequired() from None
        if claims.get("tid") != self.tenant_id:
            raise AuthRequired()
        scp = claims.get("scp")
        if not isinstance(scp, str) or REQUIRED_SCOPE not in scp.split():
            raise AuthRequired()
        if claims.get("idtyp") == "app":
            raise AuthRequired()
        if is_guest(claims):
            raise Forbidden()
        emails = user_emails(claims)
        return User(
            oid=claims["oid"],
            upn=claims.get("preferred_username") or claims.get("upn") or "",
            name=claims.get("name") or "",
            is_admin=bool(emails & self.firm_admins),
            emails=emails,
            is_principal=bool(emails & self.firm_principals),
            exp=float(claims["exp"]) if isinstance(claims.get("exp"), (int, float)) else None,
        )


def current_user(request: Request) -> User:
    state = request.app.state
    if state.settings.auth_mode == "dev":
        return User("dev", "dev@localhost", "Dev", True, frozenset({"dev@localhost"}), False)
    header = request.headers.get("authorization") or ""
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise AuthRequired()
    return state.validator.validate(token.strip())


def admin_user(user: User = Depends(current_user)) -> User:
    if not user.is_admin:
        raise Forbidden()
    return user
