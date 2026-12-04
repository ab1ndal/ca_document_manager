"""backend.secrets_box (token encryption at rest) and backend.tokens_cli."""
import pytest

from backend import tokens_cli
from backend.secrets_box import (PREFIX, SecretBox, TokenCryptoError, generate_key,
                                 parse_keys)
from tests.fakes import InMemoryStore


def test_roundtrip_and_randomized():
    box = SecretBox([generate_key()])
    a, b = box.seal("tok-123"), box.seal("tok-123")
    assert a.startswith(PREFIX) and b.startswith(PREFIX)
    assert a != b and "tok-123" not in a  # random IV: equal tokens give different values
    assert box.open(a) == box.open(b) == "tok-123"
    assert box.open(box.seal("")) == ""
    assert box.open(box.seal("ünï")) == "ünï"
    assert not box.needs_reseal(a)


def test_rotation_decrypts_with_any_encrypts_with_first():
    old, new = generate_key(), generate_key()
    sealed_old = SecretBox([old]).seal("t")
    rotated = SecretBox([new, old])
    assert rotated.open(sealed_old) == "t"
    assert rotated.needs_reseal(sealed_old)
    resealed = rotated.reseal(sealed_old)
    assert not rotated.needs_reseal(resealed)
    assert SecretBox([new]).open(resealed) == "t"  # the old key is no longer needed
    with pytest.raises(TokenCryptoError):
        SecretBox([old]).open(resealed)


def test_legacy_plaintext_reads_and_needs_reseal():
    box = SecretBox([generate_key()])
    assert box.open("legacy-token") == "legacy-token"
    assert box.needs_reseal("legacy-token")
    assert box.open(box.reseal("legacy-token")) == "legacy-token"
    # without keys: plaintext still reads, nothing is ever "due"
    assert SecretBox().open("legacy-token") == "legacy-token"
    assert not SecretBox().needs_reseal("legacy-token")


def test_tamper_and_wrong_key_give_a_clear_error_without_secrets():
    key = generate_key()
    box = SecretBox([key])
    sealed = box.seal("secret-token")
    body = sealed[len(PREFIX):]
    flipped = PREFIX + body[:20] + ("A" if body[20] != "A" else "B") + body[21:]
    for bad in (flipped, PREFIX + "garbage", PREFIX):
        with pytest.raises(TokenCryptoError, match="could not be decrypted") as e:
            box.open(bad)
        assert "secret-token" not in str(e.value) and body not in str(e.value)
        assert key not in str(e.value)
    with pytest.raises(TokenCryptoError, match="could not be decrypted"):
        SecretBox([generate_key()]).open(sealed)
    with pytest.raises(TokenCryptoError):
        SecretBox([generate_key()]).needs_reseal(sealed)  # sealed under none of the keys
    with pytest.raises(TokenCryptoError, match="not set"):
        SecretBox().open(sealed)


def test_no_key_refuses_to_seal_unless_plaintext_allowed():
    with pytest.raises(TokenCryptoError):
        SecretBox().seal("t")
    assert not SecretBox().can_seal
    box = SecretBox(allow_plaintext=True)
    assert box.can_seal and not box.encrypting and box.seal("t") == "t"
    # with keys the escape hatch is ignored
    keyed = SecretBox([generate_key()], allow_plaintext=True)
    assert not keyed.allow_plaintext and keyed.seal("t").startswith(PREFIX)


def test_parse_keys():
    k1, k2 = generate_key(), generate_key()
    assert parse_keys(None) == () and parse_keys("") == () and parse_keys(" , ") == ()
    assert parse_keys(f"{k1}, {k2},") == (k1, k2)
    with pytest.raises(TokenCryptoError, match="#2") as e:
        parse_keys(f"{k1},short")
    assert "short" not in str(e.value)


# ---------------------------------------------------------------- tokens_cli

def test_cli_genkey(capsys):
    assert tokens_cli.main(["genkey"]) == 0
    key = capsys.readouterr().out.strip()
    assert SecretBox([key]).encrypting


def test_cli_reseal(monkeypatch, capsys):
    store = InMemoryStore()
    store.replace_connection("p1", "x", "y", 3600, "U", "N")
    store.set_raw_tokens("p1", "at-plain", "rt-plain")
    monkeypatch.setattr(tokens_cli, "_store_from_env", lambda: (store, None))

    assert tokens_cli.main(["reseal", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "would reseal: 1" in out and "plain" not in out
    assert store.raw_tokens("p1") == ("at-plain", "rt-plain")

    assert tokens_cli.main(["reseal"]) == 0
    assert "resealed: 1" in capsys.readouterr().out
    assert all(v.startswith(PREFIX) for v in store.raw_tokens("p1"))
    assert tokens_cli.main(["reseal"]) == 0
    assert "resealed: 0" in capsys.readouterr().out

    store._box = SecretBox([generate_key()])  # a row no configured key opens
    assert tokens_cli.main(["reseal"]) == 1
    assert "unreadable: 1" in capsys.readouterr().out

    store._box = SecretBox()
    assert tokens_cli.main(["reseal"]) == 2
    assert "refused" in capsys.readouterr().err
