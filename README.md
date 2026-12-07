# CA Document Manager

Web app for reviewing and exporting RFIs from Autodesk Construction Cloud (ACC) for many
projects. Users sign in with Microsoft Entra; each project connects to ACC with Autodesk (APS)
OAuth. A background sync copies RFIs into Postgres and every view reads Postgres.

Full reference (architecture, every variable, every CLI): [`CLAUDE.md`](CLAUDE.md).
CLI index: [`docs/cli.md`](docs/cli.md). Deploy: [`docs/deploy/azure.md`](docs/deploy/azure.md).
Runbooks: [`docs/runbooks/`](docs/runbooks/). Personal data: [`docs/privacy.md`](docs/privacy.md).

## Quick start (local dev)

### 1. Prerequisites

- Python 3.12 (CI and Azure run 3.12) and Poetry
- Node 22 and npm
- PostgreSQL 18 (local; tests and local sessions never use the live database)
- Git, GitHub CLI (`gh`), Azure CLI (`az`)
- APS app credentials and the Entra app registrations (ask an Admin)

New computer? Follow [Set up on another computer](#set-up-on-another-computer) first.

### 2. Backend `.env.local` (repo root, never committed)

The backend reads `.env.local` (or the file `ENV_FILE` names; `.env` is no longer read).
`scripts/local_db_setup.py` writes the local database values into it; see
`docs/runbooks/local-db.md`. The live settings live in `.env.production` and are used only on
purpose (`ENV_FILE=.env.production PG_ALLOW_REMOTE=1`). The other keys:

```ini
APP_ENV=dev
AUTH_MODE=entra                 # or dev: no sign-in, loopback + local origins only
ENTRA_TENANT_ID=<tenant id>
ENTRA_API_AUDIENCE=<API app id URI or client id>
APS_CLIENT_ID=<APS client id>
APS_CLIENT_SECRET=<APS client secret>
APS_REDIRECT_URI=http://localhost:8000/callback
FRONTEND_URL=http://localhost:5173
PG_HOST=localhost              # local_db_setup.py sets PG_* and PG_TEST_DB
PG_DB=cadocmgr_dev
TOKEN_ENC_KEYS=<same keys as production, from Key Vault>
# TOKEN_ENC_ALLOW_PLAINTEXT=1   # instead of TOKEN_ENC_KEYS: APP_ENV=dev with a PRIVATE database only
SYNC_EVERY_SECONDS=0            # production runs the scheduler; never both
FIRM_ADMINS=<your email>
FIRM_PRINCIPALS=
```

`cadocmgr` (in `.env.production`) is the live database: local code from a branch with new
migrations would migrate it. Read the "Working rules" in `CLAUDE.md` before running anything
against it.

### 3. Frontend `frontend/.env.local`

```ini
VITE_API_BASE_URL=http://localhost:8000
VITE_ENTRA_TENANT_ID=<tenant id>
VITE_ENTRA_CLIENT_ID=<SPA app client id>
VITE_ENTRA_API_SCOPE=api://<api app id>/access_as_user
```

### 4. Install and run

```bash
poetry install
(cd frontend && npm install)

poetry run python -m backend.main        # terminal 1, from the repo root: API on :8000
cd frontend && npm run dev               # terminal 2: http://localhost:5173
```

Open http://localhost:5173 and **Sign in** with your Microsoft (Entra) work account. Pick a
project in the header. Admins create projects and connect ACC on the project's setup page.

### 5. Tests

```bash
poetry run pytest -n auto                # fast suite, in-memory fakes (~30 s)
poetry run pytest -m timing              # wall-clock tests, on their own
cd frontend && npm test && npm run lint && npm run build
```

Postgres contract tests run only with `PG_TEST_DB=cadocmgr_test` (a test database they wipe;
never `cadocmgr`) and never with `-n`.

## Set up on another computer

Everything needed is in git **except** the files below; nothing else has to be copied.

| File (git-ignored) | What it holds | How to get it on the new computer |
|---|---|---|
| `.env.production` | live (Azure) settings: APS secret, Entra ids, `TOKEN_ENC_KEYS`, `FIRM_*` | copy securely (never email or a shared link), or rebuild from Key Vault `nya-cadocmgr-kv` and the App Service settings. Needed only to refresh the local copy from live or for deliberate live access |
| `.env.local` | local database settings (+ the other keys) | **do not copy**: `scripts/local_db_setup.py` writes it (step 4) |
| `frontend/.env.local` | Vite: API URL, Entra tenant / SPA client id / API scope | copy, or rewrite from [section 3](#3-frontend-frontendenvlocal) (ids only, no secrets) |
| `backups/` | database dumps, NYA logs, people / employment files | copy only what a task needs; it holds personal data (see `docs/privacy.md`) |

Steps (Git Bash on Windows; run from the repo root unless noted):

1. Install Python 3.12, Poetry, Node 22, PostgreSQL 18 (note the port and the `postgres`
   password), Git, `gh`, `az`. Then `gh auth login` and `az login` (your NYA account).
2. Clone and install:

   ```bash
   gh repo clone ab1ndal/ca_document_manager CA_document_manager
   cd CA_document_manager
   poetry install
   (cd frontend && npm ci)
   ```

3. Put `.env.production` and `frontend/.env.local` in place (table above).
4. Create the local database and `.env.local` (asks for the local `postgres` password):

   ```bash
   poetry run python scripts/local_db_setup.py --port 5433 --dry-run   # look first
   poetry run python scripts/local_db_setup.py --port 5433
   ```

5. Copy live data in (read-only dump; the copied ACC tokens are deleted):
   `poetry run python scripts/local_db_refresh.py`. The Azure Postgres firewall must allow the
   new computer's public IP; if the dump cannot connect, ask an Admin to add it (Azure portal ->
   `nya-codesearch-cus` -> Networking). Skip this step to start on an empty database.
6. Check it works: `poetry run pytest -n auto` (fast suite, no database), then run the app
   ([section 4](#4-install-and-run)) and sign in. `localhost:5173` and `localhost:8000/callback`
   are already registered with Entra and APS, so nothing changes there.

Rules that matter on any computer: `SYNC_EVERY_SECONDS=0` locally (setup sets it; never two
schedulers on the live data); never run a branch with new migrations against `.env.production`;
read "Working rules" in [`CLAUDE.md`](CLAUDE.md).

Claude Code: `CLAUDE.md` and `docs/` come with the clone. Its memory notes are per computer
(`~/.claude/projects/<folder-path>/memory/`); copy that folder over to keep them (the folder name
follows the repo's path, so rename it if the path differs).

## Supported browsers

Current Microsoft Edge and Google Chrome (111 or newer), and Safari 16.4 or newer. Older browsers
break the layout (the UI uses Tailwind CSS v4).
