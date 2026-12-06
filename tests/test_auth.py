import time
from types import SimpleNamespace

import pytest
from jwt import PyJWKClientConnectionError, PyJWKClientError

from backend.auth import TokenValidator, User, admin_user, current_user, is_guest, user_emails
from backend.errors import AuthRequired, AuthUnavailable, Forbidden
from tests.fakes import TEST_KID, jwks, make_jwt, new_signing_key

TENANT = "96a11eb7-8237-408d-9d24-8414b5b510c7"
GUID = "ee957256-507b-493f-9d00-cf602ba9d06d"


class FakeJwksClient:
    def __init__(self, fail=False, unreachable=False):
        self.fail = fail
        self.unreachable = unreachable

    def get_signing_key_from_jwt(self, token):
        import jwt
        if self.unreachable:
            raise PyJWKClientConnectionError("Fail to fetch data from the url, err: timed out")
        if self.fail:
            raise PyJWKClientError("jwks down")
        kid = jwt.get_unverified_header(token)["kid"]
        for k in jwks()["keys"]:
            if k["kid"] == kid:
                return SimpleNamespace(key=jwt.PyJWK(k).key)
        raise PyJWKClientError("unknown kid")


def claims(**over):
    now = int(time.time())
    c = {"iss": f"https://login.microsoftonline.com/{TENANT}/v2.0", "aud": GUID,
         "exp": now + 3600, "iat": now, "nbf": now, "tid": TENANT, "oid": "oid-1",
         "preferred_username": "a@x.com", "name": "Ann", "scp": "access_as_user"}
    c.update(over)
    return {k: v for k, v in c.items() if v is not None}


@pytest.fixture
def validator():
    return TokenValidator(TENANT, GUID, jwks_client=FakeJwksClient())


def test_valid_user(validator):
    u = validator.validate(make_jwt(claims()))
    assert u == User("oid-1", "a@x.com", "Ann", False, frozenset({"a@x.com"}), False)
    assert validator.validate(make_jwt(claims(preferred_username=None, upn="u@x.com"))).upn == "u@x.com"


def test_user_carries_token_expiry(validator):
    """A live stream ends at the bearer token's expiry (`User.exp`, not identity)."""
    exp = int(time.time()) + 1234
    u = validator.validate(make_jwt(claims(exp=exp)))
    assert u.exp == float(exp)
    assert u == User("oid-1", "a@x.com", "Ann", False, frozenset({"a@x.com"}), False)


@pytest.mark.parametrize("over", [
    {"exp": int(time.time()) - 3600},
    {"aud": "other"},
    {"iss": "https://login.microsoftonline.com/zzz/v2.0"},
    {"tid": "other-tenant"},
    {"nbf": int(time.time()) + 3600},
    {"oid": None},
])
def test_rejects_bad_tokens(validator, over):
    with pytest.raises(AuthRequired):
        validator.validate(make_jwt(claims(**over)))


def test_rejects_bad_signature(validator):
    other = new_signing_key("other-kid")
    tok = make_jwt(claims(), key=other, kid=TEST_KID)
    with pytest.raises(AuthRequired):
        validator.validate(tok)
    with pytest.raises(AuthRequired):
        validator.validate("not-a-jwt")


def test_rejects_id_and_app_tokens(validator):
    with pytest.raises(AuthRequired):
        validator.validate(make_jwt(claims(scp=None)))  # id-token-like / app-only
    with pytest.raises(AuthRequired):
        validator.validate(make_jwt(claims(scp="other_scope")))
    with pytest.raises(AuthRequired):
        validator.validate(make_jwt(claims(idtyp="app")))


def test_any_tenant_member_signs_in_without_app_roles(validator):
    for r in (None, [], ["Other"]):
        u = validator.validate(make_jwt(claims(roles=r)))
        assert u.oid == "oid-1" and not u.is_admin and not u.is_principal
    # an Entra "Admin" app role no longer grants anything
    assert validator.validate(make_jwt(claims(roles=["Admin"]))).is_admin is False


def _fw(**kw):
    return TokenValidator(TENANT, GUID, jwks_client=FakeJwksClient(), **kw)


def test_firm_admin_matched_by_preferred_username_or_upn():
    v = _fw(firm_admins=frozenset({"a@x.com", "u@x.com"}))
    assert v.validate(make_jwt(claims())).is_admin is True
    t = make_jwt(claims(preferred_username="other@x.com", upn="U@X.com"))
    assert v.validate(t).is_admin is True
    assert v.validate(make_jwt(claims(preferred_username="z@x.com"))).is_admin is False


def test_email_claim_not_used_for_roles():
    v = _fw(firm_admins=frozenset({"e@x.com"}), firm_principals=frozenset({"e@x.com"}))
    u = v.validate(make_jwt(claims(email="e@x.com")))
    assert not u.is_admin and not u.is_principal
    assert "e@x.com" not in u.emails


def test_firm_principal():
    v = _fw(firm_principals=frozenset({"a@x.com"}))
    u = v.validate(make_jwt(claims()))
    assert u.is_principal is True and u.is_admin is False


@pytest.mark.parametrize("over", [
    {"acct": 1},
    {"upn": "x_y.com#EXT#@nyase.onmicrosoft.com"},
    {"preferred_username": "x_y.com#ext#@nyase.onmicrosoft.com"},
])
def test_guest_rejected(over):
    with pytest.raises(Forbidden):
        _fw(firm_admins=frozenset({"a@x.com"})).validate(make_jwt(claims(**over)))


def test_user_emails_lowercases_and_drops_blanks():
    assert user_emails({"preferred_username": " A@X.com ", "upn": "", "email": "e@x.com"})         == frozenset({"a@x.com"})
    assert user_emails({}) == frozenset()
    assert is_guest({"acct": 1}) and not is_guest({"acct": 0, "upn": "a@x.com"})


def test_accepts_guid_and_api_uri_audience(validator):
    assert validator.validate(make_jwt(claims(aud=GUID))).oid == "oid-1"
    assert validator.validate(make_jwt(claims(aud=f"api://{GUID}"))).oid == "oid-1"


def test_jwks_error_auth_required():
    v = TokenValidator(TENANT, GUID, jwks_client=FakeJwksClient(fail=True))
    with pytest.raises(AuthRequired):
        v.validate(make_jwt(claims()))


def test_jwks_unreachable_is_service_unavailable_not_signed_out():
    v = TokenValidator(TENANT, GUID, jwks_client=FakeJwksClient(unreachable=True))
    with pytest.raises(AuthUnavailable):
        v.validate(make_jwt(claims()))


def test_default_jwks_client_has_a_short_timeout():
    v = TokenValidator(TENANT, GUID)
    assert v.jwks_client.timeout == 5


def _req(settings, validator, auth=None):
    headers = {"authorization": auth} if auth else {}
    state = SimpleNamespace(settings=settings, validator=validator)
    return SimpleNamespace(headers=headers, app=SimpleNamespace(state=state))


def test_current_user_bearer(validator):
    s = SimpleNamespace(auth_mode="entra")
    assert current_user(_req(s, validator, "Bearer " + make_jwt(claims()))).oid == "oid-1"
    for bad in (None, "Basic abc", "Bearer"):
        with pytest.raises(AuthRequired):
            current_user(_req(s, validator, bad))
    assert admin_user(User("a", "a", "a", True)).is_admin
    with pytest.raises(Forbidden):
        admin_user(User("a", "a", "a", False))


def test_dev_mode_user():
    s = SimpleNamespace(auth_mode="dev")
    assert current_user(_req(s, None)) == User(
        "dev", "dev@localhost", "Dev", True, frozenset({"dev@localhost"}), False)
