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

The backend requires a `.env` file in the repo root with:
- `APS_CLIENT_ID` / `APS_CLIENT_SECRET` — Autodesk OAuth app credentials
- `APS_REDIRECT_URI` — OAuth callback URL (e.g., `http://localhost:8000/callback`)
- `ACC_PROJECT_ID` — The target ACC project UUID
- `REDIS_URL` — Redis connection string (used for token and config storage)
- `FRONTEND_URL` — Frontend URL for post-login redirect (e.g., `http://localhost:5173/`)

The frontend uses `VITE_API_BASE_URL` (defaults to `http://localhost:8000` if unset).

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
