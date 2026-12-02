# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

CA Document Manager is a web app for reviewing and exporting RFIs (Requests for Information) from Autodesk Construction Cloud (ACC), for many projects. Users sign in with Microsoft Entra; each project's ACC connection uses Autodesk Platform Services (APS) OAuth 2.0. A background sync copies RFIs into Postgres and every view reads Postgres only.

## Development Commands

### Backend (Python/FastAPI)
Run from the **repo root** (not the `backend/` folder):
```bash
poetry run python -m backend.main
```
The server (uvicorn) runs on port 8000 by default (configurable via `PORT` env var).

Tests: `poetry run pytest` (in-memory fakes; the Postgres contract variants run only when `PG_TEST_DB` names a test database - never the dev/prod one).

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
- `PG_HOST`, `PG_DB` (default `cadocmgr`, the single v2 database; tests use `PG_TEST_DB=cadocmgr_test`, which they wipe — never point it at `cadocmgr`), `PG_USER` — Postgres; `SYNC_EVERY_SECONDS` (default 600, 0 disables) / `FULL_SYNC_EVERY_SECONDS` (default 86400) — sync scheduler
- `FIELD_CATALOG_SOURCE` (`catalog` default: field names/options from the per-project catalog; `legacy` = `fieldList.json` + learned labels, the rollback until it is removed)
- `FIRM_ADMINS` / `FIRM_PRINCIPALS` — comma-separated emails; firm admins can create projects and manage any project, principals can see all projects
- `TOKEN_ENC_KEYS` — comma-separated Fernet keys sealing the stored ACC tokens (`backend/secrets_box.py`); the first encrypts, any decrypts. Required (startup fails without it) unless `APP_ENV=dev` and `TOKEN_ENC_ALLOW_PLAINTEXT=1` (plaintext tokens; only for a private local database). Local dev and Azure share the `cadocmgr` database, so they must use the same keys (keep them in Key Vault). Generate: `python -m backend.tokens_cli genkey`. Rotate: prepend a new key, run `reseal`, then drop the old key. Rows written before encryption still read (no `enc:v1:` prefix) and are sealed on their next write or by `reseal`.
- `ACC_PROJECT_ID` — only for the existing (pre-projects) project: used by `projects_cli register-existing`/`unregister-existing`. New projects are created in the app (setup page) and do not use it.

The frontend uses `VITE_API_BASE_URL` (defaults to `http://localhost:8000` if unset).

## Projects, setup and CLIs

Everything is per project (`/api/projects/<id>/...`); roles are per project plus the firm-level settings above. Admins create a project, connect ACC, pick the platform project and manage people on the setup page. A new project's ACC connection only works after the owner's ACC account admin adds our APS client id under Custom Integrations.

Run from the repo root (all take the project id; `--project` is required unless noted):
- `python -m backend.sync --project <id> --mode incremental|full [--every SECONDS]` — manual sync. Like the server it takes the project's sync lock and re-checks under it that the project is still syncable and its platform project is the one the client was built for (otherwise `skipped`, nothing written; `--every` then rebuilds the client).
- `python -m backend.sync --project <id> --backfill-attachments` — one-off: reads the attachment folder + attachment records of every stored RFI whose crawl signature is not current (all of them after a `CRAWL_SIGNATURE_VERSION` bump), signatures from one read-only ACC search pass (as a full sync), `--batch` RFIs per batch (default 200), each batch under the sync lock (waits up to 5 min for a running sync), released for `--yield-seconds` (default 90) between batches so scheduled syncs and on-open refreshes still run; exits 1 with the pending count when RFIs are still due, the lock never came free, the search row count did not match ACC's total (`search_count_mismatch`), or most records reads fail (`records_failing`). Exit 1 = just run it again (it resumes; RFIs a regular sync changed meanwhile count as pending). Without it, full syncs re-read at most 600 a day.
- `python -m backend.sync --project <id> --backfill-history` — one-off: reads the activity log + comments of every RFI whose stored history is not current (never read, changed, or marked stale; stale first) and does per RFI what the sync's activity crawl does (trimmed log + comments, people names, received-by-NYA dates, history-learned field/option names). Signatures from one read-only ACC search pass (as a full sync), `--batch` (default 200) per batch under the sync lock (waits up to 30 min; released for `--yield-seconds`, default 90, between batches so scheduled syncs, on-open refreshes and a concurrent `--backfill-attachments` get in); failed RFIs (5xx/timeouts/401/403) are retried by the next run. Prints counts (read, failed, pending, names learned, received dates); exits 1 when RFIs are still pending, the lock never came free, the search row count did not match ACC's total (`search_count_mismatch`), or most RFIs tried in a batch fail (`history_failing`, checked after every 16-RFI chunk). Exit 1 = just run it again (it resumes; RFIs a regular sync changed meanwhile count as pending). Without it, full syncs read at most 600 a day.
- `python -m backend.snapshot_cli take --project <id> --out backups/<file>.json [--catalog-source legacy|catalog] [--conditions-mode legacy|conditions]` / `compare <a> <b>` (exit 1 if different) — per-view snapshot for before/after proofs; reads the DB only (the source/mode overrides apply to this run only, never stored). `prove --project <id> --axis catalog|conditions` builds the views both ways from one read and diffs them (exit 1 if different, 2 unknown project/axis); `--axis conditions` is the gate before switching a project to conditions mode: buckets, flags, counts, decisions (value and staleness), scope and received dates; a decision already stale at migration whose RFI changed since is a `note:` line, never a failure.
  `prove --axis catalog` reports a difference (`field 'Unnamed field N' only in catalog`) for any project with unnamed custom fields: the legacy source hides them, the catalog shows them. Expected, not a regression.
- `python -m backend.conditions_cli migrate-legacy --project <id> [--dry-run] [--replace] [--out <file>]` / `received-check --project <id> [--live] [--sample 300]` / `mode --project <id> legacy|shadow|conditions [--confirm]` — condition builder migration. `migrate-legacy` writes today's rules as the `inc` tag set, scope, received definition and views `inc-1..inc-6` with their decisions and visits (summary JSON to `--out`, default `backups/conditions-<id>.json`); it never changes the mode, refuses when views exist (`--replace` rebuilds them, legacy mode only) and must run while no one is deciding (a decision made during the run is not copied; prove shows it; rerun with `--replace` in legacy mode). `received-check` compares stored received dates with the definition (DB only; `--live` reads ACC activity read-only; exit 1 on differences). `mode` prints the shadow counters and changes the mode (audited) only with `--confirm`. Unknown project or refused: exit 2.
- `python -m backend.tokens_cli genkey` / `reseal [--dry-run]` — new `TOKEN_ENC_KEYS` key; re-encrypt every stored ACC token pair that is plaintext or under an older key with the current key (idempotent, row-locked, safe while the server runs; exit 1 if a row opens with none of the keys, 2 if no key is set).
- `python -m backend.catalog_cli seed-legacy --project <id> [--dry-run] [--out <file>]` / `discover --project <id>` — field catalog: `seed-legacy` writes `fieldList.json` names as manual names and learned export labels as import names, then rescans stored RFIs (idempotent; writes the catalog JSON to `--out`, default `backups/catalog-seed-<id>.json`; `--dry-run` writes nothing); `discover` only rescans. DB only; unknown project exit 2. `names-from-history --project <id> [--dry-run] [--per 6] [--no-live]` — backfill under the project's sync lock (sync running: exit 1, nothing done): harvests every stored activity log first (DB only), then for custom fields/options still unnamed reads up to `--per` example RFIs without a stored log live (read-only ACC; `--no-live` skips), and writes the names as `name_sync` (as the sync does) only if the ACC connection is unchanged (else exit 2); prints counts and the labels that stay unnamed; exit 1 if every live read failed and no stored log was read.
- `python -m backend.projects_cli register-existing --name "<name>" [--seed-people <file>] [--by <upn>] [--dry-run]` / `unregister-existing` — registers the pre-projects project in place using `ACC_PROJECT_ID` (no data rewritten; exit 2 if refused).

## Architecture

### Backend (`backend/`)

- **`main.py`** — starts uvicorn with the `app.create_app` factory.
- **`app.py`** — FastAPI app. Entra bearer auth on every `/api` route except `/api/health` and the OAuth `/api/acc/connect/start` + `/callback`. Per-project routes `/api/projects/{pid}/...` check access server-side via `project_access(action)` (unknown or archived-for-non-admin -> 404, not allowed -> 403). Also holds `RefreshCoordinator` (one per project: runs syncs under the project's sync lock on daemon threads, serves the on-open `views/refresh`) and `Scheduler` (interval incremental + off-hours full sync for every syncable project, capped concurrency, per-project back-off). Raw ACC/sync error text goes to Admins only (`public_error`). Every member, connection, project and platform-project change is audited.
- **`secrets_box.py`** — `SecretBox`: Fernet/MultiFernet sealing (`enc:v1:` prefix) of the stored ACC tokens, used by the stores; **`tokens_cli.py`** — its key/re-encrypt CLI.
- **`projects.py`** — `ProjectRegistry`: lazily builds each project's runtime (ACC client for its platform project, `ViewService`, the one `RefreshCoordinator`) and rebuilds it when the project row changes.
- **`access.py`** — pure role policy: Admin (firm, `FIRM_ADMINS`), Principal (firm, `FIRM_PRINCIPALS`; assigned or not), project PM / Staff -> allowed actions (`view`, `export`, `decide`, `edit_rules`, `manage_members`, `edit_settings`, `connect`, `manage_project`, `create_project`).
- **`auth.py`** — Entra v2 access-token validation -> `User` (admin/principal by `preferred_username` or `upn`).
- **`store.py`** — the `Store` protocol plus shared rules and validators; **`pg_store.py`** — its Postgres implementation (tests use `tests/fakes.py:InMemoryStore`, both checked by `tests/test_store_contract.py`). **`db.py`** — Entra-token connection pool and append-only versioned migrations (run at startup).
- **`acc/client.py`** — `AccClient` for one project: OAuth code exchange, `identify()` (the account proven against the platform project), RFI search/detail/types/activities/attachment records, locations, folders, hubs/projects, zip download; retries, a shared concurrency cap, one serialized token refresh per 401.
- **`sync.py`** — `run_sync`: incremental (updatedAt window + candidate reconcile; background runs also re-read every open RFI and a rotating slice of open details, since ACC changes assignedTo/responses/draftResponses without moving updatedAt; such rows get their history marked stale so the crawls re-read it) or full sync into Postgres, fenced by the sync lock and the connection generation; plus people/location/attachment/activity lookups (the activity crawl also names custom fields/options via **`history_names.py`**). Also the sync CLI.
- **`views.py`** — `ViewService`: increment views (INC 1-6) built from the store only, with the shared Accept/Reject decisions; **`classify.py`** (increment classifier), **`flags.py`** (row flags from `userInput/flags.json`), **`fields.py`** (field list, custom-attribute flattening), **`lookups.py`** / **`activity.py`** (people and location names), **`rfi_columns.py`** (indexed columns of a stored RFI).
- **`conditions/`** — condition builder: `model.py` (condition JSON, operators, validation, plain-language text), `engine.py` (pure compile/evaluate), `fields.py` (value accessors, Discipline/Category value lists), `tags.py` (tag-set parser, e.g. "INC 3"), `history.py` ("Received by NYA" from activity history), `project.py` (per-project context, scope/received hashes, materialised `in_scope`, received re-derivation, `conditions_mode`). **`conditions_legacy.py`** — today's INC rules written as condition data (migration source, decision freshness, rollback config mirror). **`app_conditions.py`** — saved views, Try it, editor schema, tag parsing and the scope / received / tag-set settings routes.
- **`import_acc_export.py`** (learn custom-attribute labels from an ACC RFI export), **`inc3_log.py`** (INC 3 log export rows), **`projects_cli.py`**, **`snapshot_cli.py`**, **`catalog_cli.py`**, **`conditions_cli.py`** — see the CLIs above.
- **`userInput/fieldList.json`** — `groups`: the selectable RFI fields (key, label, type, category); `custom_groups`: known custom-attribute ids -> labels. **`userInput/flags.json`** — row flag rules.

### Frontend (`frontend/src/`)

- **`App.jsx`** — MSAL (Entra) sign-in gate, then the workspace: loads `/api/me` and the visible projects, keeps the selected project in the URL (`?project=`) and localStorage, shows the OAuth result notice (`?acc=`), and renders `MainPage` or `ProjectSetupPage` (`?page=setup`, for `manage_members`).
- **`lib/api.js`** — fetch wrapper (bearer token, timeouts, typed errors) with project-scoped paths; `VITE_API_BASE_URL`.
- **`pages/MainPage.jsx`** — the project's increment views: shows cached/DB data first, then fires `views/refresh` ("show, then refresh"); `components/RFITable.jsx` (AG Grid; attachment zip download), `ReviewPanel.jsx` (shared Accept/Reject), `SyncStatus.jsx`, `ExportButton.jsx` (ExcelJS, incl. the INC 3 log export), `ConfigTab.jsx` (per-increment search term + fields), `filters/FiltersPanel.jsx`.
- **`components/ProjectSwitcher.jsx`** — header project picker, "Project setup" and "New project" (Admins).
- **`pages/ProjectSetupPage.jsx`** + **`components/setup/`** — project details, ACC connection (connect/disconnect), platform project pick, people (members and roles).
- **`lib/setup.js`**, **`lib/syncStatus.js`** — words for server error codes; raw ids, codes and ACC text are never shown.
- **`components/ui/`** — shadcn/ui components.

### Key Concepts

**Projects and roles**: everything is per project; project roles (PM, Staff) are stored per project, firm roles (Admin, Principal) come from settings. Only Admins create projects, connect ACC and pick the platform project.

**Connection and syncability**: a project's ACC connection is its tokens plus the identified ACC account (proven against the chosen platform project). A project is syncable only when it is setup/active, has a platform project, and a connected, identified account. Identities are published with a compare-and-set (pick and connection generation unchanged while verifying); a reconnect is verified with the new token before anything is stored. The platform project is locked once synced data exists.

**Increments**: project phases (INC 1-6); each view classifies the project's RFIs into included / needs review / rejected, with shared Accept/Reject decisions applied first. A dash range in a tag is inclusive ("INC 2-4" = 2, 3, 4). When a clean title INC tag agrees with the Increment field (or type), increments named only in the question are not placed at all.

**Custom attributes**: ACC stores custom RFI fields with UUID keys; labels come from `fieldList.json:custom_groups` and from imported ACC exports (learned per project). Fields/options removed from the ACC template lose their names in search/exports; the activity logs still carry them (latest `published` wins, remembered in config `catalog:history_names`), written as `name_sync` only on unnamed or history-named rows (manual > import > sync); two that would share a folded name: only the newest gets it, a tie or clash (hidden rows' names count as taken) names none, and a history name that loses is cleared (shows "Unnamed ..." again); `published` is compared as a time.

**Attachments**: every RFI with an attachment folder is crawled (ACC's `attachmentsCount` leaves out response files); signature = version + count + updatedAt + responses (`lookups.crawl_signature`). Response files sit in the folder under ACC's internal name (a UUID); the real name and the response come from ACC's attachment records (`rfis/{id}/attachments`, `rfiResponse`/`rfiOfficialResponse`), stored per file in `rfi_derived.attachment_files` (migration 11) next to the folder names (`attachment_names`, still the download identity: refs and zip/file downloads resolve against a fresh folder listing). Shown names (`attachments.shown_names`): real name, else folder name, never an id-only name ("Attachment N"). A failed records read keeps the folder names and earlier real names (warning, retried). The panel lists each response's files under it; INC 3 SSK# uses the shown names.

**Field types**: fields have a `type` (`string`, `datetime`, `date`, `userId`, `int`, `boolean`, `array[object]`) used by the table and the export to format values consistently.
