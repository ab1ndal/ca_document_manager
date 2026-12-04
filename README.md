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
- Access to the Postgres server (an Entra account with a role there), `az login` done
- APS app credentials and the Entra app registrations (ask an Admin)

### 2. Backend `.env` (repo root, never committed)

```ini
APP_ENV=dev
AUTH_MODE=entra                 # or dev: no sign-in, loopback + local origins only
ENTRA_TENANT_ID=<tenant id>
ENTRA_API_AUDIENCE=<API app id URI or client id>
APS_CLIENT_ID=<APS client id>
APS_CLIENT_SECRET=<APS client secret>
APS_REDIRECT_URI=http://localhost:8000/callback
FRONTEND_URL=http://localhost:5173
PG_HOST=<server>.postgres.database.azure.com
PG_DB=cadocmgr                  # shared with production
PG_USER=<your Entra upn>
TOKEN_ENC_KEYS=<same keys as production, from Key Vault>
# TOKEN_ENC_ALLOW_PLAINTEXT=1   # instead of TOKEN_ENC_KEYS: APP_ENV=dev with a PRIVATE database only
SYNC_EVERY_SECONDS=0            # production runs the scheduler; never both
FIRM_ADMINS=<your email>
FIRM_PRINCIPALS=
```

`PG_DB=cadocmgr` is the live database: local code from a branch with new migrations would migrate
it. Read the "Working rules" in `CLAUDE.md` before running a branch against it.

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

## Supported browsers

Current Microsoft Edge and Google Chrome (111 or newer), and Safari 16.4 or newer. Older browsers
break the layout (the UI uses Tailwind CSS v4).
