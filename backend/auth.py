"""Microsoft Entra v2 access-token validation and user mapping."""
from __future__ import annotations

from dataclasses import dataclass

import jwt
from fastapi import Depends, Request
from jwt import PyJWKClient, PyJWKClientError

from backend.errors import AuthRequired, Forbidden

REQUIRED_SCOPE = "access_as_user"
USER_ROLES = frozenset({"User", "Admin"})


@dataclass(frozen=True)
class User:
    oid: str
    upn: str
    name: str
    is_admin: bool


class TokenValidator:
    def __init__(self, tenant_id: str, audience: str, jwks_client=None):
        self.tenant_id = tenant_id
        self.audience = audience
        self.issuer = f"https://login.microsoftonline.com/{tenant_id}/v2.0"
        self.jwks_client = jwks_client or PyJWKClient(
            f"https://login.microsoftonline.com/{tenant_id}/discovery/v2.0/keys",
            lifespan=3600)

    def validate(self, raw_jwt: str) -> User:
        try:
            key = self.jwks_client.get_signing_key_from_jwt(raw_jwt)
            claims = jwt.decode(
                raw_jwt, key.key, algorithms=["RS256"],
                audience=[self.audience, f"api://{self.audience}"],
                issuer=self.issuer, leeway=60,
                options={"require": ["exp", "iat", "nbf", "aud", "iss", "tid", "oid"]})
        except (jwt.PyJWTError, PyJWKClientError):
            raise AuthRequired() from None
        if claims.get("tid") != self.tenant_id:
            raise AuthRequired()
        scp = claims.get("scp")
        if not isinstance(scp, str) or REQUIRED_SCOPE not in scp.split():
            raise AuthRequired()
        if claims.get("idtyp") == "app":
            raise AuthRequired()
        roles = claims.get("roles") or []
        if not isinstance(roles, list):
            roles = []
        if not USER_ROLES & set(roles):
            raise Forbidden()
        return User(
            oid=claims["oid"],
            upn=claims.get("preferred_username") or claims.get("upn") or "",
            name=claims.get("name") or "",
            is_admin="Admin" in roles,
        )


def current_user(request: Request) -> User:
    state = request.app.state
    if state.settings.auth_mode == "dev":
        return User("dev", "dev@localhost", "Dev", True)
    header = request.headers.get("authorization") or ""
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise AuthRequired()
    return state.validator.validate(token.strip())


def admin_user(user: User = Depends(current_user)) -> User:
    if not user.is_admin:
        raise Forbidden()
    return user
