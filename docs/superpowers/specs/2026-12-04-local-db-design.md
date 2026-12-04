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
  (error says to use the local database, or `ENV_FILE=.env.production` + `PG_ALLOW_REMOTE=1` on
  purpose).
  `APP_ENV=prod` (Azure) is unchanged. CLIs use the same Settings, so the same guard applies.
- Env files (user decision 2026-12-04, revised: two files, **`.env` retired**):
  - `.env.local` = the local database and test values; local runs and the tests rely on it.
  - `.env.production` = the live (Azure) settings, used only on purpose
    (`ENV_FILE=.env.production PG_ALLOW_REMOTE=1 ...`).
  - Load order (`_load_env_file`): `ENV_FILE` set -> exactly that file (missing = startup error);
    else `.env.local` in the current directory if it exists; else **no file** (environment only, as on
    Azure). `.env` is never read: when neither applies and a `.env` exists in the current directory,
    a warning says `.env is no longer read: run scripts/local_db_setup.py (creates .env.local) or use
    ENV_FILE=.env.production`. Values already in the environment win. Azure (no files) unchanged.
  - Both are gitignored (`.env.*` except `.env.example`). They are the backend's files at the repo
    root; Vite's `frontend/.env.local` / `.env.production` are separate.

## Tests (`tests/conftest.py`)
- The guard reads the same file Settings would, from the repo root: `ENV_FILE`, else `.env.local`
  (never `.env`).
- Postgres variants (`PG_TEST_DB`) run only against a local host: a non-local `PG_HOST` with
  `PG_TEST_DB` set is a `pytest.UsageError` at configure time. `PG_TEST_DB` equal to `PG_DB` is refused
  too (the test DB is wiped). Fast suite unchanged.

## Scripts (`scripts/`, Python, run from the repo root with `poetry run python scripts/<name>.py`)
1. `local_db_setup.py [--port 5433]`: asks for the local `postgres` superuser password (getpass, never
   stored); creates (idempotent) login role `cadocmgr_app` with a random password, databases
   `cadocmgr_dev` and `cadocmgr_test` owned by it. Then writes the local config and **never modifies
   `.env`** (it only reads an existing `.env` once, as the migration source): if `.env.production` does
   not exist and `.env` points at a non-local host, copies `.env` verbatim to `.env.production` and
   prints that. Then `.env.local`: when it does not exist it starts from the contents of
   `.env.production` (else `.env`, else empty) so the non-DB keys (APS, Entra, `FIRM_*`,
   `TOKEN_ENC_KEYS`, `FRONTEND_URL`, ...) carry over; when it exists only the local keys change. The
   local keys `PG_HOST=localhost`, `PG_PORT`, `PG_USER`, `PG_PASSWORD`, `PG_DB=cadocmgr_dev`,
   `PG_TEST_DB=cadocmgr_test`, `APP_ENV=dev`, `TOKEN_ENC_ALLOW_PLAINTEXT=1`, `SYNC_EVERY_SECONDS=0` are
   replaced in place or added; any `PG_ALLOW_REMOTE` line is removed from `.env.local`. `.env.production`
   never gets `PG_PASSWORD` / `PG_TEST_DB` from setup (it is a verbatim copy of `.env`; the test guard
   refuses remote hosts anyway). A `.env.prod` from the first layout is not moved: setup tells the user
   to rename it to `.env.production`. `--dry-run` prints the plan. After setup the old `.env` can be
   deleted.
2. `local_db_refresh.py [--yes]`: copies live -> local `cadocmgr_dev`. Reads live connection settings
   from `.env.production` (Entra token via `azure.identity`, read-only session:
   `PGOPTIONS=-c default_transaction_read_only=on`), runs `pg_dump -Fc` (newest local `pg_dump`) to a
   temp file with `--exclude-table-data` for `public.acc_credentials` and `public.oauth_states` (live
   tokens never reach the dump), drops and recreates `cadocmgr_dev`, `pg_restore --no-owner --role
   cadocmgr_app`, then in the local DB deletes all rows of `public.acc_credentials` and
   `public.oauth_states` again (a local token refresh would rotate the live refresh token and disconnect
   the live project; fails closed: a missing table or rows left drop the local copy, exit 1) and prints
   row counts of the main tables. Both `PG_DB` values must be plain identifiers
   (`^[A-Za-z_][A-Za-z0-9_]{0,62}$`; a URI / `key=value` string is refused, exit 2, never echoed).
   The tools get an environment without any `PG*` variable plus only `PGPASSWORD` (and `PGSSLMODE` /
   `PGOPTIONS` for the dump); `pg_restore -d` is a conninfo naming host, `hostaddr` (loopback), port,
   user and database. Every local Python connection (`db.make_pool`, setup, refresh) names host,
   `hostaddr`, port, user, database, password and sslmode (setup/refresh also `options=''`), so an
   inherited `PGHOSTADDR` / `PGSERVICE` / `PGOPTIONS` ... cannot redirect it.
   Target settings come from `.env.local`. Refuses unless the target is local. Asks for confirmation unless `--yes`. Temp dump deleted after.

## Docs
- CLAUDE.md: Environment Variables (PG_PORT, PG_PASSWORD, PG_ALLOW_REMOTE, ENV_FILE, local vs Azure
  auth), Development Commands (setup + refresh scripts), rules 5 and 6 (local DB; live only via
  `ENV_FILE=.env.production` + `PG_ALLOW_REMOTE=1` with the user's OK). `PG_DB` text: local `cadocmgr_dev`, Azure `cadocmgr`.
- `docs/runbooks/local-db.md`: first-time setup (then delete `.env`), refresh, tests, live on purpose,
  undo (delete `.env.local`; live then only through `ENV_FILE=.env.production`); the root env files
  are for the backend only.

## Tests to add
Settings: local vs remote auth choice, missing/forbidden `PG_PASSWORD`, dev+remote guard and its override,
load order (`ENV_FILE` precedence, `.env.local`, no file + warning when only `.env` exists). db: conninfo for local (password kwargs, sslmode prefer, no credential import) vs remote
(token callable). conftest guard (pure helper). Scripts: `.env` rewrite helper (in-place replace, append,
keeps other lines/comments, removing a key, `.env` -> `.env.production` copy rule, `.env.local` seed
source) and SQL/role naming are pure functions with unit
tests; no test touches a real database or the network.
