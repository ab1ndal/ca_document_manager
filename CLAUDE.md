# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

CA Document Manager is a web app for searching and exporting RFIs (Requests for Information) from Autodesk Construction Cloud (ACC). It uses the Autodesk Platform Services (APS) API with OAuth 2.0.

## Development Commands

### Backend (Python/Bottle)
Run from the **repo root** (not the `backend/` folder):
```bash
python -m backend.main
```
The server runs on port 8000 by default (configurable via `PORT` env var).

### Frontend (React/Vite)
```bash
cd frontend
npm run dev       # dev server on port 5173
npm run build     # production build to frontend/dist/
npm run lint      # eslint
npm run preview   # preview production build
```

## Environment Variables

The backend reads `.env` in the repo root (see `backend/settings.py`):
- `APS_CLIENT_ID` / `APS_CLIENT_SECRET` / `APS_REDIRECT_URI` — Autodesk OAuth app (callback e.g. `http://localhost:8000/callback`)
- `FRONTEND_URL` — frontend origin(s), comma-separated; the first is the post-login redirect
- `APP_ENV` (`dev`|`prod`, default `prod`), `BIND_HOST`, `AUTH_MODE` (`entra`|`dev`; `dev` only with `APP_ENV=dev`, loopback bind and local origins), `ENTRA_TENANT_ID` / `ENTRA_API_AUDIENCE` (required for `entra`)
- `PG_HOST`, `PG_DB` (default `cadocmgr_dev` in dev, `cadocmgr` in prod), `PG_USER` — Postgres; `SYNC_EVERY_SECONDS` (default 600, 0 disables) / `FULL_SYNC_EVERY_SECONDS` (default 86400) — sync scheduler
- `FIRM_ADMINS` / `FIRM_PRINCIPALS` — comma-separated emails; firm admins can create projects and manage any project, principals can see all projects
- `ACC_PROJECT_ID` — only for the existing (pre-projects) project: used by `projects_cli register-existing`/`unregister-existing`. New projects are created in the app (setup page) and do not use it.

The frontend uses `VITE_API_BASE_URL` (defaults to `http://localhost:8000` if unset).

## Projects, setup and CLIs

Everything is per project (`/api/projects/<id>/...`); roles are per project plus the firm-level settings above. Admins create a project, connect ACC, pick the platform project and manage people on the setup page. A new project's ACC connection only works after the owner's ACC account admin adds our APS client id under Custom Integrations.

Run from the repo root (all take the project id; `--project` is required unless noted):
- `python -m backend.sync --project <id> --mode incremental|full [--every SECONDS]` — manual sync. It skips the server's platform-pick re-check; do not run it alongside the server.
- `python -m backend.snapshot_cli take --project <id> --out backups/<file>.json` / `compare <a> <b>` (exit 1 if different) — per-view snapshot for before/after proofs; reads the DB only.
- `python -m backend.projects_cli register-existing --name "<name>" [--seed-people <file>] [--by <upn>] [--dry-run]` / `unregister-existing` — registers the pre-projects project in place using `ACC_PROJECT_ID` (no data rewritten; exit 2 if refused).

## Architecture

### Backend (`backend/`)

- **`main.py`** — Bottle HTTP server. Defines all API routes (`/api/login`, `/callback`, `/api/rfis`, `/api/config/*`, `/api/acc/*`). Handles CORS manually via an `after_request` hook. Calls `API` class methods and flattens ACC custom attributes using `fieldList.json` mappings before returning data.

- **`api.py`** — `API` class orchestrates business logic. Delegates HTTP calls to `Client`, search logic to `search_rfis()`, and config persistence to `token_store`. When a date filter is provided, it runs two separate searches (by `createdAt` and `updatedAt`) and merges the results.

- **`platforms/acc/client.py`** — `Client` dataclass wraps all Autodesk API calls. Handles OAuth 2.0 (authorize → callback → token exchange → refresh). All requests go through `_request_with_auto_refresh()` which retries once on 401 with a refreshed token. Tokens and session state are persisted in Redis via `token_store`.

- **`platforms/acc/rfis.py`** — `search_rfis()` builds the ACC RFI search body, converts date filters from PT to UTC, and returns a list of RFI IDs. The main route then fetches full RFI detail for each ID individually.

- **`token_store.py`** — Redis-backed store for OAuth tokens (`session:{id}` keys) and arbitrary config (`config:{key}` keys). Increment configs are stored under the key `config:increments`.

- **`redis_client.py`** — Creates the shared `redis_client` singleton from `REDIS_URL`.

- **`userInput/fieldList.json`** — Defines two things: (1) `groups` — the complete list of available RFI fields with metadata (key, label, type, category) used by the ConfigTab; (2) `custom_groups` — UUID-keyed custom ACC attributes with their option value mappings, used to flatten custom attributes into human-readable strings.

### Frontend (`frontend/src/`)

- **`App.jsx`** — Top-level auth gate. Reads `session_id` from URL params (set after OAuth callback) into `localStorage`, then polls `/api/auth/status`. Shows `LoginPage` or `MainPage`.

- **`pages/MainPage.jsx`** — Main layout. Manages search state, calls `POST /api/rfis` with active filters + enabled field keys, and passes results to `RFITable`. Loads increment configs on mount and switches active config when the increment filter changes. The `userMap` (ACC user ID → name) is hardcoded here.

- **`components/RFITable.jsx`** — AG Grid table. Builds column definitions dynamically from the `fields` prop. Has special cell renderers: `DownloadCell` (for `virtualFolderUrn` fields — downloads a zip via `/api/acc/download-zip`) and `ResponsesCell` (for `array[object]` typed fields with expand/collapse).

- **`components/ExportButton.jsx`** — Client-side Excel export using ExcelJS. Formats cells by field type (date, userId, boolean, array[object]) using the same `userMap`.

- **`components/ConfigTab.jsx`** — Configuration UI for "Increments" (INC 1–6 + Custom Search). Each increment stores a `searchTerm` (boolean search query string) and an ordered list of fields. Saves to `/api/config/increments`. Fields can be reordered by drag-and-drop; `customIdentifier`, `title`, `question`, `createdAt`, `dueDate` are required and cannot be removed.

- **`components/filters/FiltersPanel.jsx`** — Sidebar filters: increment selector (which drives config loading), free-text search, "Updated After" datetime (interpreted as PT), and assignee.

- **`components/ui/`** — shadcn/ui component library (Button, Card, Input, Select, Checkbox, etc.).

### Key Concepts

**Increments**: Project phases (INC 1–6 + "Custom Search"), each with its own saved configuration (search term + visible/ordered fields). Switching increments in `FiltersPanel` auto-populates the search text and table columns.

**Session flow**: Backend uses `X-Session-Id` header (value `"global"` by default). Frontend stores session ID in `localStorage` after the OAuth redirect and sends it with every API request.

**Custom attributes**: ACC stores custom RFI fields with UUID keys. `fieldList.json:custom_groups` maps these UUIDs to human-readable option labels. `flatten_custom_attributes()` in `main.py` applies this mapping before returning RFI data.

**Field types**: Fields have a `type` property (`string`, `datetime`, `date`, `userId`, `int`, `boolean`, `array[object]`) used by both `RFITable` and `ExportButton` to format values consistently.
