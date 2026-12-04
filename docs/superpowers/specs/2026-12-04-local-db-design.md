# Local database for tests and local sessions (2026-12-04)

User decision 2026-12-04 (TODO item 1): tests and local sessions run on a local PostgreSQL, never on the
live Azure database. Live access only on purpose, through a separate env file. Local PostgreSQL 16 and 18
are installed (ports 5432 / 5433, password auth; binaries under `C:\Program Files\PostgreSQL\<v>\bin`).

## Settings (`backend/settings.py`, `backend/db.py`)
- New `PG_PORT` (default 5432) and `PG_PASSWORD` (optional).
- A host is **local** when it is `localhost`, `127.0.0.1` or `::1`.
- Local host: password auth with `PG_PASSWORD` (required: startup error naming it), `sslmode=prefer`,
  no Entra token, no `azure.identity` import. Non-local host: Entra token auth exactly as today
  (`sslmode=require`); `PG_PASSWORD` with a non-local host is a startup error (Entra only on Azure).
- Guard: `APP_ENV=dev` with a non-local `PG_HOST` refuses to start unless `PG_ALLOW_REMOTE=1`
  (error says to use the local database, or `.env.prod` + `PG_ALLOW_REMOTE=1` on purpose).
  `APP_ENV=prod` (Azure) is unchanged. CLIs use the same Settings, so the same guard applies.
- Env file: `.env` by default; `ENV_FILE=<path>` loads another file instead (e.g. `.env.prod`).

## Tests (`tests/conftest.py`)
- Postgres variants (`PG_TEST_DB`) run only against a local host: a non-local `PG_HOST` with
  `PG_TEST_DB` set is a `pytest.UsageError` at configure time. `PG_TEST_DB` equal to `PG_DB` is refused
  too (the test DB is wiped). Fast suite unchanged.

## Scripts (`scripts/`, Python, run from the repo root with `poetry run python scripts/<name>.py`)
1. `local_db_setup.py [--port 5433]`: asks for the local `postgres` superuser password (getpass, never
   stored); creates (idempotent) login role `cadocmgr_app` with a random password, databases
   `cadocmgr_dev` and `cadocmgr_test` owned by it. Then writes the local config: if `.env` points at a
   non-local host and `.env.prod` does not exist, copies `.env` to `.env.prod` first (live settings kept
   for deliberate use) and prints that; then sets in `.env`: `PG_HOST=localhost`, `PG_PORT`, `PG_USER`,
   `PG_PASSWORD`, `PG_DB=cadocmgr_dev`, `PG_TEST_DB=cadocmgr_test`, `APP_ENV=dev`,
   `TOKEN_ENC_ALLOW_PLAINTEXT=1`, `SYNC_EVERY_SECONDS=0` (other keys untouched; values replaced in place,
   added if missing). `--dry-run` prints the plan. `.env.prod` is gitignored (add `.env.*` except
   `.env.example` if needed).
2. `local_db_refresh.py [--yes]`: copies live -> local `cadocmgr_dev`. Reads live connection settings
   from `.env.prod` (Entra token via `azure.identity`, read-only session:
   `PGOPTIONS=-c default_transaction_read_only=on`), runs `pg_dump -Fc` (newest local `pg_dump`) to a
   temp file, drops and recreates `cadocmgr_dev`, `pg_restore --no-owner --role cadocmgr_app`, then in the
   local DB deletes all rows of `acc_credentials` and `oauth_states` (a local token refresh would rotate
   the live refresh token and disconnect the live project) and prints row counts of the main tables.
   Refuses unless the target is local. Asks for confirmation unless `--yes`. Temp dump deleted after.

## Docs
- CLAUDE.md: Environment Variables (PG_PORT, PG_PASSWORD, PG_ALLOW_REMOTE, ENV_FILE, local vs Azure
  auth), Development Commands (setup + refresh scripts), rules 5 and 6 (local DB; live only via
  `.env.prod` + `PG_ALLOW_REMOTE=1` with the user's OK). `PG_DB` text: local `cadocmgr_dev`, Azure `cadocmgr`.
- `docs/runbooks/local-db.md`: first-time setup, refresh, going back to live on purpose.

## Tests to add
Settings: local vs remote auth choice, missing/forbidden `PG_PASSWORD`, dev+remote guard and its override,
`ENV_FILE`. db: conninfo for local (password kwargs, sslmode prefer, no credential import) vs remote
(token callable). conftest guard (pure helper). Scripts: `.env` rewrite helper (in-place replace, append,
keeps other lines/comments, backup to `.env.prod` rule) and SQL/role naming are pure functions with unit
tests; no test touches a real database or the network.
