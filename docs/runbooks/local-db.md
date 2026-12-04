# Local database (tests and local sessions)

Tests and local sessions run on a local PostgreSQL, never on the live Azure database. The live
database is used only on purpose, through `.env.prod`.

- Local: `.env` -> `localhost`, role `cadocmgr_app` (password), databases `cadocmgr_dev` (the app)
  and `cadocmgr_test` (wiped by the Postgres tests).
- Live: `.env.prod` -> the Azure server, your Entra user, database `cadocmgr`.

Run everything from the repo root.

## First-time setup

1. See what will happen (changes nothing):

   ```bash
   poetry run python scripts/local_db_setup.py --port 5433 --dry-run
   ```

   Use the port of the PostgreSQL you want (18 on 5433, 16 on 5432). Prefer the newest one: the
   refresh uses the newest `pg_dump` / `pg_restore` installed.

2. Run it. It asks for the local `postgres` password (not stored):

   ```bash
   poetry run python scripts/local_db_setup.py --port 5433
   ```

   It creates the role `cadocmgr_app` with a new random password and the two databases (safe to
   run again: the role gets a new password, the databases stay). If `.env` still points at Azure
   and there is no `.env.prod`, it copies `.env` to `.env.prod` first. Then it sets in `.env`:
   `PG_HOST`, `PG_PORT`, `PG_USER`, `PG_PASSWORD`, `PG_DB=cadocmgr_dev`,
   `PG_TEST_DB=cadocmgr_test`, `APP_ENV=dev`, `TOKEN_ENC_ALLOW_PLAINTEXT=1`,
   `SYNC_EVERY_SECONDS=0`. Every other line of `.env` stays as it was.

3. Copy the live data in (next section). Until then the app starts on an empty database.

## Refresh (copy live -> local)

```bash
az login            # once; the dump uses your Entra user from .env.prod
poetry run python scripts/local_db_refresh.py
```

It asks before replacing `cadocmgr_dev` (`--yes` skips the question). Steps: read-only
`pg_dump` of the live database, drop and recreate `cadocmgr_dev`, `pg_restore` into it, then
delete the copied ACC tokens (`acc_credentials`) and OAuth states, and print row counts.

- If the dump fails, the local database is left as it was.
- If deleting the tokens fails, the local copy is dropped (a local token refresh would rotate
  the live refresh token and disconnect the live project). Fix the problem and run it again.
- After a refresh the projects show as connected but cannot sync locally (no tokens). Do not
  reconnect ACC from a local session.
- `pg_restore` errors are printed and the script exits 1; the tokens are still deleted.

## Tests

- Fast suite: `poetry run pytest -n auto` (the `.env` `PG_TEST_DB` is ignored under `-n`).
- Postgres variants: `poetry run pytest tests/test_store_contract.py` (no `-n`). They use
  `PG_TEST_DB` from `.env` and refuse to run unless `PG_HOST` is local and `PG_TEST_DB` differs
  from `PG_DB`.

## Live database on purpose

Only with the user's OK. Use the saved live settings and allow the remote host for this one
command:

```bash
ENV_FILE=.env.prod PG_ALLOW_REMOTE=1 poetry run python -m backend.sync --project <id> --mode incremental
```

Without `PG_ALLOW_REMOTE=1`, `APP_ENV=dev` refuses a non-local `PG_HOST`. Never run code from a
branch whose migrations the live database does not have (repo rule 5). Prefer read-only `psql`
for looking.

## Back to live for good (undo)

Copy `.env.prod` back over `.env` (add `PG_ALLOW_REMOTE=1` if it has `APP_ENV=dev`). The local role and databases can stay; drop them with
`DROP DATABASE cadocmgr_dev; DROP DATABASE cadocmgr_test; DROP ROLE cadocmgr_app;` as
`postgres` if you no longer want them.
