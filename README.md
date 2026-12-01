# CA Document Manager

Lightweight Autodesk ACC RFI dashboard with a modern light-mode UI, collapsible filter rail, and a dedicated login screen (blue theme). The login page is the first entry point and redirects you back to the dashboard after a successful Autodesk auth.

## Prerequisites

- Python 3.11+
- Node 18+ and npm
- Poetry (`pip install poetry`)
- Autodesk APS credentials

## Environment

Create `.env` in the repo root with:

```
APS_CLIENT_ID=your_client_id
APS_CLIENT_SECRET=your_client_secret
APS_REDIRECT_URI=http://localhost:8000/callback
FRONTEND_URL=http://localhost:5173
PG_USER=your_pg_user
# dev only
APP_ENV=dev
AUTH_MODE=dev
# optional: comma-separated emails
FIRM_ADMINS=
FIRM_PRINCIPALS=
# only to register the existing (pre-projects) project with backend.projects_cli
ACC_PROJECT_ID=
```

New projects are created in the app (setup page), not through `.env`. See `CLAUDE.md` for the
full variable list, the CLIs and the note on Custom Integrations. Tokens and data live in Postgres.

## Install

```bash
poetry install
cd frontend
npm install
```

## Run (dev)

Terminal 1 (backend):

```bash
poetry run python -m backend.main
```

Terminal 2 (frontend):

```bash
cd frontend
npm run dev
```

Visit the Vite dev URL (default http://localhost:5173). If auth fails or no token is present, you’ll land on the blue login page. Click **Continue with Autodesk**, complete auth, and you’ll be routed to the main dashboard with filters on the left (~15%) and results on the right.

## Build frontend

```bash
cd frontend
npm run build
```

## Package desktop exe

```bash
poetry run pyinstaller ca_manager.spec --noconfirm --clean
```

## Tests

```bash
poetry run pytest
```
