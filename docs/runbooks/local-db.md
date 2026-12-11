# Local database (tests and local sessions)

Tests and local sessions run on a local PostgreSQL, never on the live Azure database. The live
database is used only on purpose, through `.env.production`.

Two env files at the repo root, both gitignored:

- `.env.local` -> `localhost`, role `cadocmgr_app` (password), databases `cadocmgr_dev` (the app)
  and `cadocmgr_test` (wiped by the Postgres tests). Local runs and the tests read it.
- `.env.production` -> the Azure server, your Entra user, database `cadocmgr`. Read only when you
  name it: `ENV_FILE=.env.production`.

**`.env` is retired**: the backend never reads it (it prints a warning when it finds only a `.env`).
The backend loads `ENV_FILE` if set, else `.env.local` if it exists, else no file (environment
only, as on Azure); values already in the environment win.

These root files are for the backend only. The frontend's Vite files (`frontend/.env.local`,
`frontend/.env.production`) are separate and unchanged.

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
   run again: the role gets a new password, the databases stay). It never modifies `.env`:

   - If there is no `.env.production` and `.env` points at Azure, it copies `.env` verbatim to
     `.env.production` (your live settings, kept for deliberate use).
   - If you have a `.env.prod` from the first version of this setup, it tells you to rename it to
     `.env.production` (do that before running it for real).
   - `.env.local`: when it does not exist it is created from a copy of `.env.production` (else
     `.env`), so the APS, Entra, `FIRM_*`, `TOKEN_ENC_KEYS`, `FRONTEND_URL` ... keys carry over.
     Then it sets `PG_HOST`, `PG_PORT`, `PG_USER`, `PG_PASSWORD`, `PG_DB=cadocmgr_dev`,
     `PG_TEST_DB=cadocmgr_test`, `APP_ENV=dev`, `TOKEN_ENC_ALLOW_PLAINTEXT=1`,
     `SYNC_EVERY_SECONDS=0` and removes any `PG_ALLOW_REMOTE`. When `.env.local` exists only these
     keys change.

3. Check `.env.local` and `.env.production`, then **delete `.env`** (it is no longer read).

4. Copy the live data in (next section). Until then the app starts on an empty database.

## Refresh (copy live -> local)

```bash
az login            # once; the dump uses your Entra user from .env.production
poetry run python scripts/local_db_refresh.py
```

Target: `.env.local` (must be a local host with a password). Source: `.env.production` (must be a
remote host, Entra user, no `PG_PASSWORD`). Both `PG_DB` values must be plain database names
(letters, digits, underscores; never a `postgresql://` URI or `key=value` string). Otherwise it
refuses and changes nothing. Inherited `PG*` variables (`PGHOSTADDR`, `PGSERVICE`, ...) are
ignored: every local connection names its host, loopback address, port, user and database.

It asks before replacing `cadocmgr_dev` (`--yes` skips the question). Steps: read-only
`pg_dump` of the live database without the rows of `acc_credentials` (ACC tokens),
`oauth_states` (they never leave the server) and `cell_locks` (migration 24; they name who is
editing), drop and recreate `cadocmgr_dev`, `pg_restore` into it, then delete any rows of those
tables again (second line of defence; `cell_locks` only when the table exists), and print row
counts.

- If the dump fails, the local database is left as it was.
- If deleting the tokens fails, either table is missing or still has rows, the local copy is
  dropped (a local token refresh would rotate
  the live refresh token and disconnect the live project). Fix the problem and run it again.
- After a refresh the projects show as connected but cannot sync locally (no tokens). Do not
  reconnect ACC from a local session.
- `pg_restore` errors are printed and the script exits 1; the tokens are still deleted.
- The NYA list (`firm_people`, `firm_initials`, migration 25) and every project's people
  (`directory_people`, `directory_initials`) are copied, so names, initials, assignments and
  "Left NYA" stay real for local access checks. Employment details stay on the live server: the
  refresh clears `job_title`, `department`, `entra_created_at` and who set a status and when
  (`status_by`, `status_at`), and turns "Inactive at NYA" into "Active" (`firm_status = 'left'` is
  kept). `.env.local` carries over the live `FIRM_*` keys (setup does not change them): if the live
  `FIRM_DIRECTORY_SOURCE` is `graph`, set it to `off` in `.env.local` unless you mean a local Entra
  refresh (it reads Graph with your `az login` and writes the local list; only with the user's OK,
  `docs/runbooks/firm-directory.md`).

## Tests

- Fast suite: `poetry run pytest -n auto` (the `.env.local` `PG_TEST_DB` is ignored under `-n`).
- Postgres variants: `poetry run pytest tests/test_store_contract.py` (no `-n`). They use
  `PG_TEST_DB` from the environment, else from the file Settings would load (`ENV_FILE`, else the
  repo's `.env.local`; never `.env`), and refuse to run unless `PG_HOST` is local and
  `PG_TEST_DB` differs from `PG_DB` (both plain database names). A variable set in the
  environment, even empty, wins over the file (as Settings loads it).

**Test database names.** `PG_TEST_DB` must be `*_test` or `*_test_<suffix>` (e.g. a per-plan
`cadocmgr_test_smallbatch`, created once with `createdb -h localhost -p <PG_PORT> -U cadocmgr_app
<name>`); the guard refuses any other name, and `db.truncate_all` refuses to run elsewhere.

**"audit_log is append-only: TRUNCATE refused"** = your branch predates migration 17 (the
audit-log guard) but the test database already has it: rebase onto the integration branch, or
use your own `PG_TEST_DB`. To run the old branch anyway, as `cadocmgr_app` (the database owner;
no superuser needed) run `DROP DATABASE cadocmgr_test WITH (FORCE)`, then
`poetry run python scripts/local_db_setup.py` (it only creates a missing database; the old branch
then migrates it to its own last version, a newer branch later migrates it to 17 again).

## Live database on purpose

Only with the user's OK. Name the live settings and allow the remote host for this one command:

```bash
ENV_FILE=.env.production PG_ALLOW_REMOTE=1 poetry run python -m backend.sync --project <id> --mode incremental
```

Without `PG_ALLOW_REMOTE=1`, `APP_ENV=dev` refuses a non-local `PG_HOST`. Never run code from a
branch whose migrations the live database does not have (repo rule 5). Prefer read-only `psql`
for looking.

## Dev sign-in (no Microsoft Entra)

To use the app locally without signing in with Entra:

1. Backend `.env.local`: `AUTH_MODE=dev` (the existing guards stay: `APP_ENV=dev`, loopback `BIND_HOST`, local `FRONTEND_URL`). The API then treats every request as a fixed local Admin and ignores the bearer token.
2. `frontend/.env.local`: `VITE_AUTH_MODE=dev` and `VITE_API_BASE_URL=http://localhost:8000`.
3. Run `poetry run python -m backend.main` from the repo root and `npm run dev` in `frontend/`.

The page shows an amber "Dev sign-in — local only" bar; Sign out reloads the page. The bypass works only on the Vite dev server (`import.meta.env.DEV`) with a localhost API; a production build never contains it.

## Undo

Delete `.env.local`. The backend then reads no env file by default; the live settings are used
only through `ENV_FILE=.env.production` (add `PG_ALLOW_REMOTE=1` if it has `APP_ENV=dev`). The
local role and databases can stay; drop them with
`DROP DATABASE cadocmgr_dev; DROP DATABASE cadocmgr_test; DROP ROLE cadocmgr_app;` as
`postgres` if you no longer want them.
