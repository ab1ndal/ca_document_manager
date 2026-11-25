import time
from types import SimpleNamespace

import pytest
from jwt import PyJWKClientError

from backend.auth import TokenValidator, User, admin_user, current_user
from backend.errors import AuthRequired, Forbidden
from tests.fakes import TEST_KID, jwks, make_jwt, new_signing_key

TENANT = "96a11eb7-8237-408d-9d24-8414b5b510c7"
GUID = "ee957256-507b-493f-9d00-cf602ba9d06d"


class FakeJwksClient:
    def __init__(self, fail=False):
        self.fail = fail

    def get_signing_key_from_jwt(self, token):
        import jwt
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
         "preferred_username": "a@x.com", "name": "Ann", "scp": "access_as_user",
         "roles": ["User"]}
    c.update(over)
    return {k: v for k, v in c.items() if v is not None}


@pytest.fixture
def validator():
    return TokenValidator(TENANT, GUID, jwks_client=FakeJwksClient())


def test_valid_user_and_admin(validator):
    u = validator.validate(make_jwt(claims()))
    assert u == User("oid-1", "a@x.com", "Ann", False)
    a = validator.validate(make_jwt(claims(roles=["Admin"])))
    assert a.is_admin is True
    assert validator.validate(make_jwt(claims(preferred_username=None, upn="u@x.com"))).upn == "u@x.com"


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


def test_missing_roles_forbidden(validator):
    for r in (None, [], ["Other"]):
        with pytest.raises(Forbidden):
            validator.validate(make_jwt(claims(roles=r)))


def test_accepts_guid_and_api_uri_audience(validator):
    assert validator.validate(make_jwt(claims(aud=GUID))).oid == "oid-1"
    assert validator.validate(make_jwt(claims(aud=f"api://{GUID}"))).oid == "oid-1"


def test_jwks_error_auth_required():
    v = TokenValidator(TENANT, GUID, jwks_client=FakeJwksClient(fail=True))
    with pytest.raises(AuthRequired):
        v.validate(make_jwt(claims()))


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
    assert current_user(_req(s, None)) == User("dev", "dev@localhost", "Dev", True)
