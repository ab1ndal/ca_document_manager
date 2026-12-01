"""At-rest encryption of stored secret tokens (ACC OAuth access/refresh tokens).

Values are sealed with Fernet (AES-128-CBC + HMAC-SHA256) under `TOKEN_ENC_KEYS`, a
comma-separated list of Fernet keys: the first encrypts, any of them decrypts (MultiFernet),
so a key is rotated by prepending a new one, re-sealing (`python -m backend.tokens_cli
reseal`) and only then dropping the old key.

A sealed value is `enc:v1:<fernet token>`. A stored value without that prefix is a legacy
plaintext token (written before encryption): it still reads, and is sealed on its next
write or by `reseal`.

Never put a token, a ciphertext or a key into an exception message or a log line.
"""
from __future__ import annotations

from typing import Iterable

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

PREFIX = "enc:v1:"
ENV_KEYS = "TOKEN_ENC_KEYS"
ENV_ALLOW_PLAINTEXT = "TOKEN_ENC_ALLOW_PLAINTEXT"


class TokenCryptoError(RuntimeError):
    """A stored token cannot be sealed or opened. The message names the cause only."""


def generate_key() -> str:
    return Fernet.generate_key().decode("ascii")


def parse_keys(raw: str | Iterable[str] | None) -> tuple[str, ...]:
    """`TOKEN_ENC_KEYS` (comma-separated, or an iterable) -> validated keys, current first.
    A malformed key raises TokenCryptoError naming only its position."""
    if raw is None:
        return ()
    items = raw.split(",") if isinstance(raw, str) else list(raw)
    keys = tuple(k.strip() for k in items if k and k.strip())
    for i, k in enumerate(keys, 1):
        try:
            Fernet(k.encode("ascii"))
        except (ValueError, UnicodeEncodeError):
            raise TokenCryptoError(
                f"{ENV_KEYS}: key #{i} is not a valid Fernet key (32 url-safe base64 bytes)"
            ) from None
    return keys


class SecretBox:
    """Seals and opens stored tokens.

    `keys` empty: no encryption key. Opening legacy plaintext still works, opening a sealed
    value raises; sealing raises unless `allow_plaintext` (dev only, see Settings), in which
    case values are stored as plaintext."""

    def __init__(self, keys: Iterable[str] = (), *, allow_plaintext: bool = False):
        self._keys = parse_keys(list(keys))
        self.allow_plaintext = bool(allow_plaintext) and not self._keys
        self._multi = (MultiFernet([Fernet(k.encode("ascii")) for k in self._keys])
                       if self._keys else None)
        self._current = Fernet(self._keys[0].encode("ascii")) if self._keys else None

    @classmethod
    def from_settings(cls, settings) -> "SecretBox":
        """The box for `settings`. Refuses (TokenCryptoError) to run without keys unless
        plaintext was explicitly allowed in dev; prod never stores plaintext."""
        keys = tuple(getattr(settings, "token_enc_keys", ()) or ())
        allow = bool(getattr(settings, "token_plaintext_allowed", False))
        if not keys:
            if getattr(settings, "app_env", "prod") != "dev" or not allow:
                raise TokenCryptoError(
                    f"{ENV_KEYS} is not set: ACC tokens cannot be stored encrypted"
                    f" (in APP_ENV=dev set {ENV_ALLOW_PLAINTEXT}=1 to store plaintext)")
        return cls(keys, allow_plaintext=allow)

    @property
    def encrypting(self) -> bool:
        return self._multi is not None

    @property
    def can_seal(self) -> bool:
        return self._current is not None or self.allow_plaintext

    def require_sealable(self) -> None:
        """Raise before an irreversible step (e.g. a token refresh, which rotates the refresh
        token at ACC) whose result could not be stored."""
        if not self.can_seal:
            raise TokenCryptoError(f"{ENV_KEYS} is not set: cannot store a token")

    @staticmethod
    def is_sealed(stored: str) -> bool:
        return isinstance(stored, str) and stored.startswith(PREFIX)

    def seal(self, plaintext: str) -> str:
        if not isinstance(plaintext, str):
            raise TypeError("token must be a str")
        self.require_sealable()
        if self._current is None:
            return plaintext  # dev, explicitly allowed
        return PREFIX + self._current.encrypt(plaintext.encode("utf-8")).decode("ascii")

    def open(self, stored: str) -> str:
        if not self.is_sealed(stored):
            return stored  # legacy plaintext row
        if self._multi is None:
            raise TokenCryptoError(
                f"a stored token is encrypted but {ENV_KEYS} is not set")
        try:
            return self._multi.decrypt(stored[len(PREFIX):].encode("ascii")).decode("utf-8")
        except (InvalidToken, UnicodeError):
            raise TokenCryptoError(
                f"a stored token could not be decrypted with any {ENV_KEYS} key"
                " (wrong key, or the value was altered)") from None

    def needs_reseal(self, stored: str) -> bool:
        """True when `stored` is plaintext or sealed under a key other than the current one
        (only meaningful with keys; without keys nothing is re-sealed). Raises
        TokenCryptoError if it is sealed under none of the keys."""
        if self._current is None:
            return False
        if not self.is_sealed(stored):
            return True
        body = stored[len(PREFIX):].encode("ascii")
        try:
            self._current.decrypt(body)
            return False
        except InvalidToken:
            self.open(stored)  # raises if no key opens it
            return True

    def reseal(self, stored: str) -> str:
        """`stored` sealed under the current key (opens legacy plaintext or older keys)."""
        return self.seal(self.open(stored))
