"""Stored ACC token encryption CLI (see backend/secrets_box.py).

    python -m backend.tokens_cli genkey               # print a new Fernet key
    python -m backend.tokens_cli reseal [--dry-run]   # seal every row with the current key

`reseal` is idempotent and safe while the server runs (one short row-locked transaction per
connection; tokens, versions and the audit log are unchanged). Exit 1 when a row is sealed
under none of the configured keys. Never prints a token or a key (except `genkey`'s new key).
"""
from __future__ import annotations

import argparse
import sys

from backend.secrets_box import SecretBox, TokenCryptoError, generate_key


def _store_from_env():
    from backend import db
    from backend.pg_store import PostgresStore
    from backend.settings import Settings

    settings = Settings.from_env(require_entra=False)  # also loads .env; refuses prod w/o keys
    pool = db.make_pool(settings, max_size=2)
    pool.open()
    try:
        db.migrate(pool)
        return PostgresStore(pool, box=SecretBox.from_settings(settings)), pool
    except BaseException:
        pool.close()
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m backend.tokens_cli",
                                     description="Stored ACC token encryption.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("genkey", help="print a new key for TOKEN_ENC_KEYS")
    reseal = sub.add_parser("reseal", help="encrypt plaintext / old-key rows with the current key")
    reseal.add_argument("--dry-run", action="store_true", help="count only, write nothing")
    args = parser.parse_args(argv)

    if args.cmd == "genkey":
        print(generate_key())
        return 0

    store, pool = _store_from_env()
    try:
        try:
            counts = store.reseal_tokens(dry_run=args.dry_run)
        except TokenCryptoError as e:
            print(f"refused: {e}", file=sys.stderr)
            return 2
    finally:
        if pool is not None:
            pool.close()
    verb = "would reseal" if args.dry_run else "resealed"
    print(f"connections: {counts['rows']}, {verb}: {counts['resealed']},"
          f" unreadable: {counts['unreadable']}")
    return 1 if counts["unreadable"] else 0


if __name__ == "__main__":
    sys.exit(main())
