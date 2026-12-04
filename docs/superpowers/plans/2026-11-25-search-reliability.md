# CA Document Manager v2 (background sync, tiered classification, Microsoft login): Implementation Plan (rev 3)

> **For agentic workers:** REQUIRED SUB-SKILL: use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to work through this plan task by task. Steps use checkbox (`- [ ]`) syntax for tracking. **Every implementer reads: Global constraints + Task 0 + their own task.**

**Goal:**
- A background job keeps every ACC RFI in Postgres.
- Users signed in with Microsoft see each increment view instantly.
- Typo-tagged RFIs are caught, and uncertain ones go to a shared Accept/Reject list.
- Nothing is dropped silently.
- RFIs that are new or changed since a user's last visit are flagged.

**Architecture:**
- **Backend:** FastAPI reads views from Postgres (`nya-codesearch-cus`, Entra-token auth) and classifies at read time. Views never call ACC.
- **Sync:** runs inside the API on a fixed interval, plus a fast delta when a user opens or queries a view (Task 8b); `python -m backend.sync` remains for manual runs. It syncs new and changed RFIs and reconciles the pending set every run. It runs one copy at a time (advisory lock) and is fenced by the credential generation.
- **Frontend:** React signs in with MSAL (redirect flow) and calls the API with a bearer token.

**Tech stack:**
- Backend: Python 3.11, FastAPI 0.128 (sync `def` routes), uvicorn, requests, psycopg 3 + psycopg-pool ≥ 3.3, azure-identity, PyJWT[crypto], pytest 9 (+ httpx dev).
- Frontend: React ≥ 19.2.1, Vite 7, AG Grid 34, ExcelJS, @azure/msal-browser 5 + @azure/msal-react 5, Vitest 5.

**Spec:** `docs/superpowers/specs/2026-11-25-search-latency-design.md`. Read "Architecture v2" first; it supersedes the live-search steps 1–4. The Decisions table still applies, except where this plan says otherwise.

**Rev 3** folds in round-2 reviews (Codex adversarial, a docs check, a consistency review) and live checks from 2026-11-25:
- The `updatedAt` filter needs a closed `start..end` range.
- About 50 RFIs change per day.
- The local "assigned to NYA" filter matches ACC's `assignedTo` filter (65/65; all assignments are type `user`).
- `includeHidden:true` is accepted (same total today).
- User decision: **"New" = new or changed since last seen.**

## Global constraints

**Dependencies**
- Python `>=3.11,<3.14`; use `poetry run`; tests live in `tests/`.
- Backend runtime deps, and only these: `uvicorn`, `psycopg[binary]`, `psycopg-pool>=3.3,<4`, `azure-identity`, `pyjwt[crypto]`.
- Backend dev deps: `httpx`.
- Remove `redis`. `bottle` is an undeclared import; delete the imports only.
- Frontend: `@azure/msal-browser@^5`, `@azure/msal-react@^5`, `react`/`react-dom@^19.2.1`; dev `vitest@^5`.
- Routes are plain `def`, never `async def`.

**ACC**
- Search path `construction/rfis/v3/projects/{pid}/search:rfis`. Response: `{"results":[...], "pagination":{"limit","offset","totalResults"}}`.
- Page `limit=200`. Every search sends `"filter": {..., "includeHidden": true}`.
- Date filter strings are **closed ranges** `YYYY-MM-DDTHH:MM:SSZ..9999-12-31T23:59:59Z`, whole seconds.
- Timeouts `(10, 60)` s on every HTTP call.
- Retry `429/500/502/503/504`, `ConnectionError` and `Timeout` up to **3 attempts**. Delay: `Retry-After` (int or HTTP-date), else `0.5*2**attempt`, capped at 8 s.
- A process-wide `BoundedSemaphore(8)` caps concurrent ACC calls. A permit is held **only for the duration of one HTTP send**, released before any backoff sleep and before `refresh_locked`. The token endpoint and the S3 GET bypass it.

**Domain**
- Open statuses `["open","openRev1","openRev2"]`.
- A candidate is an open, non-deleted row whose `assigned_ids` contains `acc_identity.user_id`. `void` is a normal status, not a deletion.
- Increments are 1–6. The dropdown attribute is `ba7a05f1-6973-45f6-afbd-62d30cf79979`. `CLASSIFIER_VERSION = 2`.

**Postgres**
- Host `nya-codesearch-cus.postgres.database.azure.com`; databases `cadocmgr` / `cadocmgr_dev` / `cadocmgr_test`; `sslmode=require`.
- Scope `https://ossrdbms-aad.database.windows.net/.default`, with one module-level `DefaultAzureCredential`.
- Pool: `ConnectionPool(open=False, min_size=1, max_size=5, timeout=10, max_lifetime=2700, kwargs=<callable>, reset=<SELECT pg_advisory_unlock_all()>)`. The sync CLI pool has `max_size=2`. Budget: the B1ms server allows 35 user connections and already peaks at 20.
- `rfis` writes run in batches of 500, using `… WHERE rfis.data IS DISTINCT FROM excluded.data` to skip unchanged rows.
- Migrations are versioned (`schema_migrations`), run under advisory lock key 2, by both the API lifespan and the sync CLI.

**Identity**
- Env `ENTRA_TENANT_ID`; `ENTRA_API_AUDIENCE` = the API client-id **GUID**; scope `api://<guid>/access_as_user`.
- App roles `User` and `Admin`.
- Stored user identity = `oid`. `decided_by` is stored as `"<oid>|<upn>"`.

**Errors**

| Exception | HTTP response |
|---|---|
| `AuthRequired` | 401 `{"error":"unauthenticated"}` |
| `Forbidden` | 403 |
| `AccAuthExpired` | 409 `{"error":"acc_disconnected"}` |
| `AccError` | 502 `{"error":"acc_error","status":n}` |
| `Conflict` | 409 `{"error":"conflict","row":Row\|null}` |
| `NotFound` | 404 |
| `ServiceUnavailable` / `psycopg.OperationalError` / `psycopg_pool.PoolTimeout` | 503 `{"error":"db_unavailable"}` |

**View contract** (`GET /api/views/{view}?q=&fields=a,b`; `view` is URL-encoded, e.g. `INC%203`):
```
{"view": str, "increment": int|null, "generatedAt": iso, "items": [Row], "review": [Row], "rejected": [Row],
 "warnings": [str], "sync": SyncHealth, "counts": {"items","review","rejected","new","updated"},
 "flagDefs": [{"key","label","color","active"}]}
Row = picked fields + always: id, customIdentifier, title, status, matchedBy, reason, signature,
      decision ("accepted"|"rejected"|null), decisionVersion (int|null), decisionStale (bool),
      newState ("new"|"updated"|null), flags ([flag key])
      (+ on request via `fields`: receivedByNyaAt (iso|null), inc3Log ({master-sheet column: value}))
SyncHealth = {"running": bool, "lastIncrementalSuccessAt": iso|null, "lastFullSuccessAt": iso|null,
              "lastError": str|null, "stale": bool}
```
- `matchedBy` always describes the evidence (never `"accepted"`). The UI shows acceptance from `decision`.

**Decision mutation** (`POST /api/views/{view}/decisions` with body `{rfiId, decision, expectedVersion, signature}`): returns `{"row": Row, "bucket": "items"|"review"|"rejected"}`. That is the server-reclassified row after the write.

**Availability (user rule, 2026-11-25: "The app should never stop functioning")**
- v1 (`v1-legacy`, deployed from `main`) stays live until v2 passes a side-by-side run. Never merge to `main` before Render/Vercel are pinned to `v1-legacy`.
- **Deployment targets (user decision 2026-11-25):** Render (API) and Vercel (frontend) stay pinned to `v1-legacy` permanently as the v1 fallback. The new Azure deployment points to v2 only (`feat/v2-sync` until merged, then `main`). Before merging v2 to `main`, confirm in the Render and Vercel dashboards that the pin is in place (auto-deploy from `main` off). Render/Vercel (and Upstash) are retired only after v2 is fully tested on Azure and users have accepted it; that retirement is a separate, user-confirmed step.
- Views read Postgres only, so ACC outages, ACC disconnects and stalled syncs degrade to a warning banner, never an error page.
- Postgres unreachable (`psycopg.OperationalError`, pool timeout) → 503 `{"error":"db_unavailable"}` (`ServiceUnavailable` in `errors.py`); the API process stays up and recovers when the DB returns. The lifespan retries `migrate` (3 attempts, 2/4/8 s) and starts anyway if it still fails, with `/api/health` reporting `{"db": false}`.
- The frontend keeps the last good response per view (`viewCache.js`, localStorage, try/catch) and shows it with an "Offline — showing data from <generatedAt>" banner on `ApiError(0)`/503.
- The sync CLI never exits the scheduler loop on error (`--every` mode logs and continues).

**Responsiveness (user rule 2026-11-25: "Users should not feel stuck or face an unresponsive system")**
- No request the UI waits on may block for long. Server: view/decision/seen routes use a pool checkout timeout of 3 s and `SET statement_timeout = '5s'` (sync connections keep the 10 s pool timeout, no statement timeout). Failures go to the 503 path, which the UI turns into the cached view + banner.
- ACC is never on a user-blocking path except `/api/views/refresh`, which is fired in the background by the UI and capped at 12 s server-side.
- Frontend: every fetch has an `AbortController` timeout (views 8 s, decisions 8 s, refresh 15 s); a new view/query aborts the previous in-flight load.
- No full-screen or table-covering spinner after the first load. First load shows a skeleton table; later loads keep the current rows visible with a thin progress bar.
- Accept/Reject/Undo update the row optimistically at once; the server result settles it (existing reducer). Buttons never stay disabled waiting on the network beyond the request timeout.
- Anything taking > 1 s shows what is happening ("Loading INC 3…", "Checking ACC for updates…"); on timeout, show a short message with Retry, never a silent hang.
- Tests: Task 8 `test_view_statement_timeout_returns_503_fast`; Task 10 manual check with the API stopped and with a throttled network (DevTools "Slow 3G"): UI stays interactive, cached data + banner, Retry works.

**Out of scope:** Azure hosting, scheduling, alerting wiring and networking; the desktop exe (untouched, unsupported); multi-project UI. Items marked **[infra]** need explicit user confirmation first.

## Review focus

1. **A displayed RFI changes in ACC without a newer `updatedAt`, or ACC indexing lags more than 15 min** (e.g. reassigned away from NYA, closed). Expected: candidate reconciliation in every incremental run corrects it within one run. Test: Task 6 `test_reconcile_removes_candidate_closed_without_window_hit`.
2. **Offset paging misses a row while totals still match (A,B,C,D → delete A, add E).** Expected: no false deletion. Missing ids are confirmed by a detail call (404 = deleted). If over max(20, 2%) are missing, quarantine: no deletions, plus a warning. Test: Task 6 `test_shifted_paging_does_not_false_delete`.
3. **A decision races a sync, or another user (ABA after clear).** Expected: 409 with the current row. The signature, eligibility and version checks run in one transaction; versions increase monotonically through clears. Tests: Task 3 `test_decision_aba_after_clear`; Task 7 `test_decide_rejects_when_row_changed_in_same_tx`.
4. **Production accidentally runs `AUTH_MODE=dev`.** Expected: the process refuses to start unless `APP_ENV=dev` and the bind host is loopback. Test: Task 0 `test_dev_auth_refused_outside_loopback_dev`.
5. **An ID token, an app-only token, or a token without the API scope reaches the API.** Expected: 401. Test: Task 5 `test_rejects_id_and_app_tokens`.

---

## Preflight (orchestrator + user)

- [ ] **P1: Git and rollback safety.**
  - Ask the user to commit their uncommitted frontend edits (`App.jsx`, `MainPage.jsx`, `RFITable.jsx`, `ConfigTab.jsx`, `App.css`, `eslint.config.js`, `lib/fieldDefaults.js`) to `main`.
  - Tag `v1-legacy`.
  - Ask which branch Render and Vercel deploy from. Pin them to `v1-legacy` (or turn off auto-deploy) **before** v2 is ever merged.
  - Keep Upstash alive until 2 weeks after cutover.
  - Branch `feat/v2-sync`. Record the `npm run lint` baseline.
- [ ] **P2 [infra]: Postgres.** As the Entra admin on `nya-codesearch-cus`:
  - `CREATE DATABASE cadocmgr_dev; CREATE DATABASE cadocmgr_test; CREATE DATABASE cadocmgr;`
  - In each DB: `SELECT pgaadauth_create_principal('<dev UPN>', false, false);`, then `ALTER DATABASE … OWNER TO "<dev UPN>";`.
  - `.env`: `PG_HOST`, `PG_DB=cadocmgr_dev`, `PG_USER=<UPN, case-sensitive>`, `PG_TEST_DB=cadocmgr_test`, `APP_ENV=dev`.
- [ ] **P3 [infra]: Entra app registration "CA Document Manager".**
  - SPA redirect URI `http://localhost:5173/redirect.html`.
  - Expose an API with scope `access_as_user`.
  - Manifest: `"requestedAccessTokenVersion": 2`.
  - App roles `User` and `Admin`.
  - Enterprise app with **Assignment required**. The team group gets `User` (P1/P2 licence; direct members only); the admin gets `Admin`.
  - `.env`: `ENTRA_TENANT_ID`, `ENTRA_API_AUDIENCE=<GUID>`.
  - `frontend/.env.local`: `VITE_ENTRA_CLIENT_ID`, `VITE_ENTRA_TENANT_ID`, `VITE_ENTRA_API_SCOPE=api://<GUID>/access_as_user`.
  - Then sign in once and decode a real access token (jwt.ms) to confirm `ver=2`, `aud=<GUID>`, `scp=access_as_user` and `roles`.
- [ ] **P3b: `updatedAt` behaviour.** Watch real changes, or use a test RFI, to see whether a response, an assignee change and a status change each bump `updatedAt`. Record the results in `docs/superpowers/plans/baseline.md`. Reconciliation covers candidates either way.
- [ ] **P4: Dependencies.**
  - `poetry add uvicorn "psycopg[binary]" "psycopg-pool>=3.3,<4" azure-identity "pyjwt[crypto]" && poetry add --group dev httpx && poetry remove redis`
  - `cd frontend && npm i @azure/msal-browser@^5 @azure/msal-react@^5 react@^19.2.1 react-dom@^19.2.1 && npm i -D vitest@^5`
  - Script `"test":"vitest run --passWithNoTests"`.
  - pytest config: `testpaths=["tests"]`, markers `db` and `live`.
- [ ] **P5: Baseline timing.** Time the **old** app's `POST /api/rfis` for INC 3 and Custom Search (3 runs each). Record it in `baseline.md`.

## Execution order (tests first, then parallel code)

| Wave | Tasks | Notes |
|---|---|---|
| 0 | Task 0 | One agent; owns `tests/fakes.py`, `tests/conftest.py`, `backend/store.py`, `backend/errors.py`, `backend/settings.py`, `backend/rfi_columns.py` |
| T | Tests of 1, 2, 3, 4, 5, 9 | Parallel |
| A | Code of 1, 2, 3, 4, 5, 9 | Parallel; disjoint files |
| B | 6, 7 | Parallel |
| C | 8, then 10 | 10's manual check needs 8 running |
| D | 11 | |

A task is done when its tests pass and a reviewer approves it. If a contract test exposes a gap in a Task 0 file, only the Task 0 owner changes it.

---

### Task 0: Scaffolding, contracts, fakes

**Files:**
- Create: `backend/errors.py`, `backend/settings.py`, `backend/store.py`, `backend/rfi_columns.py`, `tests/__init__.py`, `tests/conftest.py`, `tests/fakes.py`, `tests/fixtures.py`
- Test: `tests/test_contracts.py`

**Interfaces (final):**
- **`errors.py`:** `AuthRequired`, `Forbidden`, `NotFound`, `AccAuthExpired`, `AccError(status: int, body: str = "")`, `Conflict(row: dict | None = None)`, `ServiceUnavailable`.
- **`settings.py`:** `Settings` (frozen) with `from_env(require_entra: bool = True)`. It calls `load_dotenv()`.
  - Fields: `app_env: Literal["dev","prod"]`, `bind_host: str` (default `127.0.0.1` when dev, `0.0.0.0` when prod), `aps_client_id, aps_client_secret, aps_redirect_uri, project_id, frontend_origins: tuple[str,...]` (`FRONTEND_URL`, comma-separated; the first one is used for redirects), `pg_host, pg_db, pg_user, entra_tenant_id, entra_api_audience, auth_mode: Literal["entra","dev"]`.
  - Missing values → `RuntimeError` naming them.
  - **Dev auth guard:** `auth_mode=="dev"` requires `app_env=="dev"` **and** `bind_host in {"127.0.0.1","localhost","::1"}` **and** all origins localhost; otherwise `RuntimeError`.
- **`rfi_columns.py`:** `extract_columns(rfi: dict) -> dict` returns `{custom_identifier, status, assigned_ids: [a["id"] for a in assignedTo or []], rfi_type_id, created_at, acc_updated_at}`. Timestamps are parsed to tz-aware datetimes. Both stores use it.
- **App wiring:** `app.state.settings`, `app.state.store`, `app.state.client`, `app.state.validator`, `app.state.views`. Dependencies read from `request.app.state`.
- **ACC client protocol** (`store.py` also exports `AccLike(Protocol)`):
  - `search_rfis(body: dict) -> dict`
  - `rfi_detail(rfi_id: str) -> dict` (raises `AccError(404)` when the RFI no longer exists)
  - `rfi_types() -> dict[str,str]`
  - `credentials_version() -> int`
- **`store.py`, `Store(Protocol)`.** Every method takes an injectable clock via the constructor `now: Callable[[], datetime]`.
  - **Credentials and identity:**
    - `get_credentials() -> Credentials | None`, where `Credentials(access_token, refresh_token, expires_at: datetime, version: int)`
    - `replace_connection(access_token, refresh_token, expires_in, user_id, name) -> int`: one atomic step. It saves the credentials, sets `acc_identity`, bumps the version and deletes all pending oauth states. Returns the new version.
    - `clear_connection() -> int`: deletes the credentials and pending oauth states and bumps the version. The identity is kept for display, with `connected=false`.
    - `refresh_locked(stale_version: int, do_refresh: Callable[[str], dict]) -> Credentials`
    - `get_acc_identity() -> dict | None` returns `{user_id, name, connected: bool, version: int}`.
  - **OAuth state:**
    - `create_oauth_state(admin_oid: str) -> tuple[str, str]` returns `(state, browser_nonce)`, with a 10-minute expiry.
    - `consume_oauth_state(state: str, browser_nonce: str) -> str | None` returns the admin oid. It is single-use and requires a nonce match.
  - **Config:** `get_config(project_id, key) -> Any | None`, `set_config(project_id, key, value)`. Keys in use: `"increments"`, `"rfi_types"`.
  - **Decisions:**
    - `Decision(rfi_id, increment, decision: str | None, signature, version: int, decided_at, decided_by)`. A cleared decision stays as a tombstone (`decision=None`), and its version keeps increasing.
    - `get_decisions(project_id, increment) -> dict[str, Decision]` (includes tombstones).
    - `decide_atomic(project_id, increment, rfi_id, decision: str | None, expected_version: int | None, expected_signature: str, evaluate: Callable[[StoredRfi | None], tuple[str | None, bool]], decided_by: str) -> Decision`. Inside **one transaction** (`SELECT … FOR UPDATE` on the rfis row and the decision row):
      1. `sig, eligible = evaluate(row)`.
      2. If `not eligible` or `sig != expected_signature` → `Conflict`.
      3. If `expected_version` ≠ the current version (`None` means "no row ever") → `Conflict`.
      4. Otherwise write `version+1`.
      - A `decision` outside {accepted, rejected, None} → `ValueError` before any SQL.
  - **RFIs:**
    - `StoredRfi(data: dict, first_seen_at, became_candidate_at: datetime | None, acc_updated_at, has_detail: bool, deleted_at)`
    - `upsert_search_rows(project_id, rows) -> int`: **merges** `data = old || new`, keeping detail-only keys (`customAttributes`, `draftResponses`, …) and `has_detail`. Recomputes the columns, clears `deleted_at`, keeps `first_seen_at`.
    - `upsert_detail_rows(project_id, rows) -> int`: `data = detail`, `has_detail = true`.
    - Both upserts set `became_candidate_at = now` when a row goes from not-candidate to candidate (needs `candidate_user_id`, read from `acc_identity`).
    - `open_without_detail(project_id) -> list[str]`
    - `candidate_ids(project_id, user_id) -> set[str]`
    - `open_candidates(project_id, user_id) -> list[StoredRfi]`
    - `get_rfi(project_id, rfi_id) -> StoredRfi | None`
    - `all_ids(project_id) -> set[str]` (non-deleted)
    - `mark_deleted(project_id, ids: set[str]) -> int`
  - **Sync state:** for each `kind ∈ {"incremental","full"}`, `get_sync_state(project_id, kind) -> dict | None` returns the keys `last_started_at, last_finished_at, last_success_at, heartbeat_at, watermark, status, counts, warnings, error`.
    - `start_sync(project_id, kind)`: if the previous run is unfinished, records it as `status="error", error="interrupted"`.
    - `heartbeat(project_id, kind)`
    - `finish_sync(project_id, kind, status, counts, warnings, error, watermark: datetime | None)`: a `None` watermark means unchanged. `last_success_at` is set only when status ∈ {ok, warning}.
    - `sync_health(project_id) -> dict` returns `SyncHealth`:
      - `running` = a heartbeat within 2 min;
      - `stale` = the last incremental success is older than 30 min or the last full success older than 36 h.
  - **Visits:** `get_last_seen(project_id, user_oid, view) -> datetime | None`; `set_last_seen(project_id, user_oid, view, cutoff)` keeps the larger value.
  - **Locks:** `try_sync_lock(project_id) -> ContextManager[SyncLock | None]`, where `SyncLock.alive() -> bool` checks that the lock connection still responds.
- **`tests/fakes.py`:**
  - `InMemoryStore(now=...)`: the full protocol, using `threading.Lock`.
  - `FakeHttp`:
    - `request(method, url, *, headers=None, params=None, json=None, data=None, timeout=None, stream=False) -> FakeResponse(status_code, headers, json(), content, text, iter_content())`.
    - Routes are registered with `.route(method, path_substr, handler)`. The handler gets `(method, url, headers, params, json, data)` and returns `(status, body: dict | bytes | None, headers)`.
    - Records `calls`; thread-safe.
  - `FakeAcc(AccLike)`: in-memory RFIs with `edit`, `delete` and `shift_on_page(n)` hooks that simulate paging under change.
  - `make_jwt(claims, key, kid)` and `jwks()`.
- **`tests/fixtures.py`:** real-world RFIs with their exact strings:

  | RFI | Title | Type | Dropdown | Question |
  |---|---|---|---|---|
  | 05887 | `NC3 - ALL - MC13x31.8 Increase Due To Lack Of Availability` | `INC 3 - Structural RFI` | INC 3 | — |
  | 05891 | `INC 3 - Seq 34 - North Penthouse EOS dimensions` | `INC 3 - Structural RFI` | empty | — |
  | 05819 | `INC2 - WP 17-20 - Boundary Vertical Bars and #7 TOW Dowels Clarification` | `INC 2 - Structural RFI ` | empty | `Coordinate with INC3 slab edge.` |
  | 00928 | `INC2 - ALL - Box Column Corner Welds and Inspection Requirements` | `INC 3 - Structural RFI` | — | — |

  Plus type map: `303cc6f7-…`→`INC 3 - Structural RFI`, `8e8abf76-…`→`INC 2 - Structural RFI `, `35ac6840-…`→`Default RFI workflow`.
- **`tests/conftest.py`:**
  - Fixtures `memory_store`, `fake_acc`, `rfi_factory`.
  - `pg_store`: imports inside the fixture, calls `db.migrate` + `db.truncate_all`, and skips without `PG_TEST_DB`.
  - The `live` gate (`RUN_LIVE=1`).

- [ ] **Step 1:** Write `tests/test_contracts.py`:
  - `test_extract_columns`
  - `test_dev_auth_refused_outside_loopback_dev`
  - `test_settings_missing_env`
  - `test_settings_sync_cli_without_entra`
  - `InMemoryStore` contract smoke tests: candidate transition sets `became_candidate_at`; tombstone versioning; search upsert preserves `customAttributes`.
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** PASS. `poetry run pytest` has no import errors.
- [ ] **Step 5:** Commit: `test: v2 contracts, settings guard, fakes, fixtures`.

---

### Task 1: Classifier (pure)

**Files:**
- Create: `backend/classify.py`
- Test: `tests/test_classify.py`

**Interfaces:**
- `Evidence(source: Literal["type","dropdown","title","question"], raw: str, incs: frozenset[int], kind: Literal["exact","typo"])`
- `normalize(text) -> str`: NFKC; `‐-―`, `−`, `‑` → `-`; whitespace runs → one space.
- `text_evidence(text, source) -> list[Evidence]`
- `type_evidence(name) -> list[Evidence]`
- `dropdown_evidence(custom_attributes, options) -> list[Evidence]`
- `collect_evidence(rfi, type_names, options) -> list[Evidence]`
- `evidence_signature(evidence) -> str`: sha1, first 16 hex characters, of JSON `[CLASSIFIER_VERSION, sorted((source, raw, sorted(incs)))]`. It is defined even when classification returns None.
- `Classification(tier: Literal["high","review"], matched_by: str, reason: str)`
- `classify(evidence, n) -> Classification | None`
- `parse_view_increment(view) -> int | None`

**Token grammar** (applied to `normalize(text)`):
- **Prefix:** exact = `INC`; typo = `NC`, `LNC`, `lNC`, `1NC`, `|NC`, `INK`, `IMC`, `ICN`, `I NC`, `Increment`.
- **Left boundary:** not preceded by an alphanumeric, and not preceded by `/`, `\`, `_` or `.` (URLs, filenames). A hyphen is allowed: `RFI-INC3` counts.
- **Separator:** `[\s#:.-]*`.
- **Digit list:** `d((\s*(/|&|,|\band\b)\s*(INC\s?)?d)|(-d))*`, where `d` = `[1-6]` not followed by a digit. `d-d` without spaces is a list.
- **No evidence when:**
  - the list is followed by `/\d{2,4}` (a date);
  - it is followed by `\.\d` (a sheet number such as `NC3.1`);
  - the prefix is `Inc.` (with a period).
- **Type:** `(?<![A-Za-z0-9])INC\s*([1-6])(?!\d)`, case-insensitive.

**Tier rule** (unchanged from rev 2; the question can only ever give review):
```
T,D,Tt,Te,Q = incs of type, dropdown, title(any), title(exact), question
None if n ∉ T∪D∪Tt∪Q
disagree(S) = S non-empty and n ∉ S
high if (n∈T and not disagree(D) and not disagree(Tt)) or (not T and n∈D and n∈Te and not disagree(Tt))
else review
```
- `matched_by`: the sources containing n, in the order type, dropdown, title, question; a typo-only source gets `~raw` appended.
- `reason`: `"; "`-joined parts.
- The signature covers **all** evidence. A change to another increment's evidence marks a decision stale; this is accepted and documented in the reason as "signals changed".

- [ ] **Step 1: Write failing tests.**
  - User typos: `NC3, NC 3, LNC 3, LNC3, lNC3, lNC 3, INC3, INC 3, ICN3, IMC3, inc-3, INC #3, INC–3, INC‑3, "INC  3", RFI-INC3, Increment 3`.
  - Multi: `INC2/3, INC2/INC3, INC2&3, INC2/3/4, INC 3/4, INC2-3, INC 3 and 4, INC2 and 3`.
  - Negatives: `Seq 13, RFI 004, since 3, concrete 3, zinc 3 coats, INC10, INC 7, Acme Inc. 3-inch sleeve, Refer to sheet S-NC3.1, https://x.com/INC3/a.pdf, vendor_INC3_revA.pdf, INC 3/4/2026 minutes, Lvl2/INC3`.
  - Type: `"INC 2 - Structural RFI "`→{2}, `"INC10 - X"`→∅, `"ZINC3"`→∅.
  - Dropdown: multiple values, and an unknown id is ignored.
  - Tiers using `tests/fixtures.py`: 05887 high; 05891 high; 05819 review for 3 and high for 2; 00928 review for 3.
  - Agreement: typed 3 with title `INC2/3` → high.
  - `test_no_type_dropdown_with_title_inc4_review`
  - `test_question_only_is_review`
  - `test_question_cannot_promote`
  - `test_typo_only_title_review`
  - `test_not_shown`
  - `test_signature_defined_when_unclassified`
  - `test_signature_changes_with_evidence_and_version`
  - `test_parse_view_increment`
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** Implement, with named sub-patterns.
- [ ] **Step 4:** PASS.
- [ ] **Step 5:** Commit: `feat: classifier v2`.

---

### Task 2: Fields and query (pure)

**Files:**
- Create: `backend/fields.py`
- Test: `tests/test_fields.py`

**Interfaces:**
- `load_field_list() -> dict` (cached)
- `increment_options() -> dict[str, str]`
- `flatten_custom_attributes(rfi) -> dict`: returns a new dict; labels joined with `", "`; unknown ids kept raw.
- `ROW_META` (the always-keys in the Row contract)
- `pick_fields(row, keys | None) -> dict`: `None` means the default field set; `ROW_META` is always kept.
- `parse_query(q) -> list[str]`: splits on uppercase `OR` outside double quotes.
- `matches_query(row, terms) -> bool`
- `strip_increment_terms(terms, n) -> list[str]`: drops only whole-term tags for n.

- [ ] **Step 1:** Write failing tests:
  - `test_flatten_multi_unknown_nomutation`
  - `test_pick_fields_keeps_meta`
  - `test_parse_query`: `'"INC 3" OR  "INC3"'` → 2 terms; `"door or window"` → 1 term; `'"a OR b"'` → 1 term.
  - `test_matches_query`
  - `test_strip_increment_terms`: `["INC3"]` → `[]`; `["INC3 steel"]` kept; `["INC2"]` kept for n=3.
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** PASS.
- [ ] **Step 5:** Commit: `feat: fields and query`.

---

### Task 3: Postgres store and migrations

**Files:**
- Create: `backend/db.py`, `backend/pg_store.py`
- Test: `tests/test_store_contract.py` (parametrized over `memory_store` and `pg_store`)

**Interfaces:**
- `db.make_pool(settings, max_size=5) -> ConnectionPool` (Global constraints).
- `db.migrate(pool)`: versioned, under advisory lock key 2. Migration 1 creates:
  - `schema_migrations`
  - `acc_credentials(id 'global', access_token, refresh_token, expires_at, version)`
  - `acc_identity(id 'global', user_id, name, connected bool, version)`
  - `oauth_states(state pk, browser_nonce, admin_oid, expires_at)`
  - `app_config(project_id, key, value jsonb, row_updated_at, pk)`
  - `review_decisions(project_id, increment int check 1–6, rfi_id, decision text null check in (accepted, rejected), signature, version int, decided_at, decided_by, pk)`
  - `rfis(project_id, id, custom_identifier, status, assigned_ids text[], rfi_type_id, created_at, acc_updated_at, first_seen_at, became_candidate_at, last_synced_at, row_updated_at, deleted_at, has_detail, data jsonb, pk)`, with index `(project_id,status) where deleted_at is null` and a GIN index on `assigned_ids`
  - `sync_state(project_id, kind, …keys above…, pk)`
  - `user_visits(project_id, user_oid, view, last_seen_at, pk)`
- `db.truncate_all(pool)` (used by tests).
- `PostgresStore(pool, now=…)` implements `Store`:
  - **`refresh_locked`:**
    1. Takes an in-process `threading.Lock`.
    2. Runs one READ COMMITTED transaction with `SET LOCAL lock_timeout='15s'` and `SELECT … FOR UPDATE`.
    3. If the version differs, returns the stored credentials.
    4. Otherwise calls `do_refresh` and saves `version+1`.
    - `AccAuthExpired` from `do_refresh` → delete the credentials, **commit**, re-raise.
    - Any other exception → roll back and re-raise.
  - **`try_sync_lock`:**
    1. `pg_try_advisory_lock(1, crc32(project_id))` on a dedicated connection.
    2. `finally` → `pg_advisory_unlock` on the same connection.
    3. If the unlock fails, close the connection.
    - `alive()` runs `SELECT 1` on that connection.
  - **`decide_atomic`:** a single transaction as in Task 0.
  - **Upserts** compute the candidate transition in SQL, against `acc_identity.user_id`.

- [ ] **Step 1: Write failing contract tests:**
  - `test_replace_connection_atomic_and_clears_states`
  - `test_refresh_locked_newer_version_no_call`
  - `test_refresh_invalid_grant_clears_committed`
  - `test_transient_refresh_error_keeps_credentials`
  - `test_oauth_state_single_use_expiry_and_nonce`
  - `test_config_scoped`
  - `test_decision_cas_create_update_clear`
  - `test_decision_aba_after_clear`: v1 → clear makes v2 → recreate makes v3; a writer still expecting v1 → `Conflict`.
  - `test_decide_atomic_rejects_signature_or_ineligible`
  - `test_search_upsert_preserves_detail_fields`
  - `test_became_candidate_at_on_transition_only`
  - `test_open_without_detail`
  - `test_mark_deleted_and_undelete`
  - `test_sync_state_success_vs_error_and_interrupted`
  - `test_sync_health_stale_and_running`
  - `test_visits_monotonic`
- [ ] **Step 2: Write the pg-only tests:**
  - `test_refresh_serialised_across_two_store_instances`: two `PostgresStore` instances on separate pools, 8 threads, a single refresh.
  - `test_sync_lock_exclusive_released_on_exception_and_reusable`
  - `test_migrate_concurrent_idempotent`
- [ ] **Step 3:** FAIL (run with `PG_TEST_DB`).
- [ ] **Step 4:** Implement.
- [ ] **Step 5:** PASS for both stores.
- [ ] **Step 6:** Commit: `feat: Postgres store and migrations`.

---

### Task 4: ACC client

**Files:**
- Create: `backend/acc/__init__.py`, `backend/acc/client.py`
- Test: `tests/test_acc_client.py`

**Interfaces:**
- `AccClient(settings, store, http=None, sleep=time.sleep)` implements `AccLike`.
- `request(method, path, *, params=None, json=None) -> dict`:
  - Sends with the semaphore and retries (Global constraints).
  - On 401, outside the semaphore: `store.refresh_locked(version_used, self._refresh)`, then retries once.
  - No credentials → `AccAuthExpired`. 204 or an empty body → `{}`.
- `search_rfis(body) -> dict`: POSTs to the search path.
- `rfi_detail(id) -> dict`
- `rfi_types() -> dict[str, str]`: follows pagination.
- `credentials_version() -> int`
- `_refresh(refresh_token) -> dict`: form body only. `invalid_grant` (400/401) → `AccAuthExpired`; anything else → `AccError`.
- `authorize_url(state) -> str`
- `connect_with_code(code) -> None`:
  1. Exchange the code with a direct token POST that does not go through `request`.
  2. Call `/users/me` with the **new** token.
  3. Run a 1-row search to check project access.
  4. Only then `store.replace_connection(...)`. Any failure → `AccError`, with nothing stored.
- `download_first_file(folder_urn) -> tuple[bytes, str]`, ported from `backend/main.py:24-79`:
  - Quote the ids (`safe=""`).
  - `signeds3download?minutesExpiration=5&public-resource-fallback=true`.
  - A missing `url` → `AccError(502)`.
  - The S3 GET is unauthenticated and bypasses the semaphore.

- [ ] **Step 1:** Write failing tests:
  - `test_retry_429_retry_after_int_and_date`
  - `test_retries_connection_errors`
  - `test_gives_up_after_3`
  - `test_parallel_401_refreshes_once_no_deadlock`: 8 threads behind a `Barrier(8)`; old token → 401, new token → 200. Asserts one token call and finishes within 5 s.
  - `test_invalid_grant_acc_auth_expired`
  - `test_transient_token_error_is_acc_error`
  - `test_semaphore_caps_at_8`
  - `test_connect_validates_before_publish`
  - `test_rfi_types_paginates`
  - `test_download_quotes_and_no_bearer_on_s3`
  - `test_download_missing_url_502`
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** PASS.
- [ ] **Step 5:** Commit: `feat: ACC client`.

---

### Task 5: Entra auth

**Files:**
- Create: `backend/auth.py`
- Test: `tests/test_auth.py`

**Interfaces:**
- `User(oid, upn, name, is_admin)`
- `TokenValidator(tenant_id, audience, jwks_client=None)`:
  - One `PyJWKClient(".../{tenant}/discovery/v2.0/keys", lifespan=3600)`.
  - `validate(raw_jwt) -> User` calls `jwt.decode(..., algorithms=["RS256"], audience=[guid, f"api://{guid}"], issuer=f"https://login.microsoftonline.com/{tenant}/v2.0", leeway=60, options={"require":["exp","iat","nbf","aud","iss","tid","oid"]})`, then checks:
    - `tid == tenant`;
    - `"access_as_user" in scp.split()` (rejects ID tokens and app-only tokens);
    - `idtyp != "app"`.
  - `roles` ∩ {User, Admin} empty → `Forbidden`. Any `jwt` or `PyJWKClientError` → `AuthRequired`.
- `current_user(request) -> User`: parses `Authorization: Bearer`. Dev mode → `User("dev","dev@localhost","Dev",True)`.
- `admin_user(...)`

- [ ] **Step 1:** Write failing tests:
  - `test_valid_user_and_admin`
  - `test_rejects_bad_tokens` (expired, aud, iss, tid, signature, nbf)
  - `test_rejects_id_and_app_tokens`
  - `test_missing_roles_forbidden`
  - `test_accepts_guid_and_api_uri_audience`
  - `test_jwks_error_auth_required`
  - `test_dev_mode_user`
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** PASS.
- [ ] **Step 5:** Commit: `feat: Entra auth`.

---

### Task 6: Sync job

**Files:**
- Create: `backend/sync.py`
- Test: `tests/test_sync.py` (uses `FakeAcc` + `InMemoryStore`)

**Interfaces:**
- `run_sync(acc: AccLike, store, project_id, mode, *, lock=None, now=…, max_attempts=3) -> dict` returns `{"status": "ok"|"warning"|"error"|"skipped", "counts": {...}, "warnings": [...], "durations_ms": {...}}`.
- **Common steps:**
  1. Acquire `try_sync_lock`, unless a lock is passed in; none → `"skipped"`.
  2. `start_sync`.
  3. Capture `gen = acc.credentials_version()`.
  4. Before each batch: `heartbeat`. If `lock.alive()` is false or `credentials_version()` ≠ gen → abort with `status="error", error="fenced"`.
  5. Store `acc.rfi_types()` into config `"rfi_types"`.
  6. Detail fetches run on a per-run `ThreadPoolExecutor(8)`. Each success → `upsert_detail_rows`; each failure → a warning naming the ids.
- **Incremental** (if there is no successful full sync yet, run full instead):
  1. **Window:** `updatedAt ∈ [watermark−15min, ∞)` with `includeHidden`, sorted `updatedAt ASC`, paged. If the unique count ≠ `totalResults`, retry up to `max_attempts`.
  2. **Reconcile candidates:** search `status ∈ open` + `assignedTo=[user_id]` (with `includeHidden`, one or two pages) → `upsert_search_rows`.
  3. Every stored candidate id **missing** from that set gets a detail fetch, which corrects a closure or reassignment. A 404 → `mark_deleted`.
  4. **Details:** for window rows that are open, plus `open_without_detail()`.
  5. **Watermark:** advance to run start **only if** the window count was verified and the run did not error. Otherwise keep it, with status `warning`.
- **Full:**
  1. Page everything sorted `createdAt ASC` with `includeHidden`, with count verification (retries) → `upsert_search_rows` in batches.
  2. `missing = all_ids() − seen`. Fetch detail for each missing id: 404 → delete; found → upsert. If `len(missing) > max(20, 2% of total)` → quarantine (no deletes, warning `"reconciliation quarantined: N missing"`).
  3. Fetch details for every stored open row (search status open, or stored status open).
  4. On success, set **both** the full and the incremental watermarks to run start (via `finish_sync` for both kinds).
- **Failures:**
  - `AccAuthExpired` → `status="error", error="acc_disconnected"`.
  - Other exceptions → `error=str(e)[:500]`.
  - Credentials are never touched here.
- **CLI:** `python -m backend.sync --mode incremental|full [--every SECONDS]`:
  1. Run migrations.
  2. Build a `max_size=2` pool with `Settings.from_env(require_entra=False)`.
  3. Print the result as JSON.
  4. Exit 0 on ok/warning/skipped, 1 on error.

- [ ] **Step 1:** Write failing tests:
  - `test_first_run_full_then_incremental_uses_watermark`
  - `test_window_uses_closed_range_and_include_hidden`
  - `test_reconcile_removes_candidate_closed_without_window_hit`
  - `test_reconcile_picks_up_assignment_without_updatedAt_change`
  - `test_details_only_for_open_and_retried_from_open_without_detail`
  - `test_detail_failure_keeps_search_row_and_warns`
  - `test_incremental_count_mismatch_retries_then_keeps_watermark`
  - `test_shifted_paging_does_not_false_delete`
  - `test_mass_missing_quarantined`
  - `test_previously_open_now_closed_found_by_full`
  - `test_lock_held_skips`
  - `test_fenced_on_credential_change`
  - `test_acc_disconnected_recorded`
  - `test_types_snapshot_saved`
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** PASS.
- [ ] **Step 5:** Commit: `feat: sync job`.

---

### Task 7: View service (Postgres only)

**Files:**
- Create: `backend/views.py`
- Test: `tests/test_views.py`

**Interfaces:**
- `ViewService(store, project_id)`. It never calls ACC; type names come from `get_config(project_id, "rfi_types")` (empty → warning `"RFI types not synced yet"`).
- **`get_view(view, user, q="", fields=None) -> dict`** (view contract):
  1. Get the identity. Not connected → warning `"ACC disconnected — ask an admin"`; rows are still served from the database.
  2. Load `open_candidates`.
  3. `n = parse_view_increment(view)`. Custom Search has `n is None`; any other non-INC name → `NotFound`.
  4. For each row: `ev = collect_evidence(...)`, `sig = evidence_signature(ev)`, `cls = classify(ev, n)` when n is set.
  5. **Decision first**, using a non-tombstone decision `d`:

     | Situation | Bucket |
     |---|---|
     | `d.signature == sig` and `cls` is not None | accepted → items; rejected → rejected |
     | `d` exists and (signature differs or `cls` is None) | review, `decisionStale=True`; reason + `"; signals changed"` or `"; signals removed"` |
     | No decision | high → items; review → review; None → skip |
     | `n is None` | items, `matchedBy="text"`, `signature=sig` |

  6. Query filter: `parse_query` (+ `strip_increment_terms` when n is set), applied to all buckets.
  7. `last = get_last_seen(...)`:
     - `newState = "new"` if `max(first_seen_at, became_candidate_at) > last`;
     - `"updated"` if `acc_updated_at > last`;
     - else `None`. If `last` is None, everything is `"new"`.
  8. Flatten, then `pick_fields`. Sort each bucket by `customIdentifier` descending.
  9. `sync = store.sync_health()`. Warnings when it is stale, and `"details pending for N RFIs"` for open rows without detail.
  10. `generatedAt = now`. Log the duration, and return it for the `Server-Timing` header.
- **`decide(view, rfi_id, decision, expected_version, signature, user) -> {"row", "bucket"}`:**
  - `n` must be set, else `NotFound`.
  - Calls `store.decide_atomic(...)` with `evaluate(row)` = (the signature of the row, and whether the row is a current candidate classified for n, or `decision is None`).
  - Returns the recomputed row and its bucket.
  - On `Conflict`, the current row is attached.
- **`mark_seen(view, user, cutoff: datetime)`:** clamped to `now`; monotonic.

- [ ] **Step 1:** Write failing tests:
  - `test_inc3_buckets_from_fixtures`
  - `test_accept_same_signature_items_matchedBy_unchanged`
  - `test_reject_then_high_stays_rejected`
  - `test_accepted_then_signals_change_review_stale`
  - `test_signals_removed_resurfaces`
  - `test_decide_rejects_when_row_changed_in_same_tx`
  - `test_decide_returns_reclassified_row_and_bucket`
  - `test_undo_returns_to_natural_bucket` (undo on a high row → items)
  - `test_saved_inc_term_does_not_hide_typos`
  - `test_custom_search_or_quotes`
  - `test_new_vs_updated_vs_none`
  - `test_mark_seen_cutoff_not_click_time`
  - `test_no_acc_calls`: a store-only fixture; a `FakeAcc` that raises on any call.
  - `test_contract_keys_always_present`
  - `test_multi_increment_in_both_views`
  - `test_unknown_view_404`
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** PASS.
- [ ] **Step 5:** Commit: `feat: view service`.

---

### Task 8: FastAPI app

**Files:**
- Create: `backend/app.py`, `scripts/import_upstash_config.py`
- Modify: `backend/main.py` (calls `uvicorn.run("backend.app:create_app", factory=True, host=settings.bind_host, port=PORT)` after `logging.basicConfig(level=INFO)`)
- Delete: `backend/api.py`, `backend/token_store.py`, `backend/redis_client.py`, `backend/cors.py`, `backend/platforms/`, `backend/wsgi.py`. Note the deletion in `docs/research/2026-11-25-azure-migration.md`: the app is now ASGI.
- Test: `tests/test_app.py`

**Interfaces:**
- `create_app(settings=None, store=None, client=None, validator=None) -> FastAPI`:
  - **lifespan:** if `store` is None, build the pool, run `migrate` and open it; close it on shutdown.
  - Set `app.state.*`.
  - `CORSMiddleware(allow_origins=settings.frontend_origins, allow_methods=["GET","POST","OPTIONS"], allow_headers=["Authorization","Content-Type"], allow_credentials=False)`.
  - Exception handlers per Global constraints.
- **Routes.** All require `current_user` except the two "no bearer" routes, which are protected by the state, the nonce and the cookie instead:

  | Route | Behaviour |
  |---|---|
  | `GET /api/me` | `{oid, upn, name, isAdmin}` |
  | `GET /api/acc/status` | `{connected, accountName, sync: SyncHealth}` |
  | `POST /api/acc/connect` (admin) | `create_oauth_state` → `{"startUrl": f"/api/acc/connect/start?state={state}&nonce={nonce}"}` |
  | `GET /api/acc/connect/start?state&nonce` (no bearer) | Sets cookie `acc_oauth_nonce=<nonce>; HttpOnly; Secure (if https); SameSite=Lax; Path=/callback; Max-Age=600`, then 302 to `authorize_url(state)` |
  | `GET /callback?code&state&error` (no bearer) | `consume_oauth_state(state, cookie nonce)` must succeed, else a 400 page with no side effects. `error` → 302 `FRONTEND?acc=denied`. Otherwise `connect_with_code`; if the identity's `user_id` changed, start a full sync thread; then 302 `FRONTEND?acc=connected` |
  | `POST /api/acc/disconnect` (admin) | `clear_connection` |
  | `GET /api/views/{view}` | Adds a `Server-Timing: view;dur=…` header |
  | `POST /api/views/{view}/decisions` | Calls `views.decide(...)`, which returns `{"row","bucket"}` |
  | `POST /api/views/{view}/seen` | Body `{"cutoff": generatedAt}` |
  | `POST /api/sync` | Acquires `try_sync_lock` in the route; on success, hands the lock to a daemon thread `run_sync(..., lock=lock)`, which unlocks in `finally` → `{"started": bool}` |
  | `GET /api/health` | `SyncHealth` + `{"version"}`, for external monitoring at deployment |
  | `GET /api/rfis/attributes` | `{"attributes": groups}` |
  | `GET/POST /api/config/increments` | GET returns the bare map or `{}`; POST `{"configs": {...}}` stores the inner map |
  | `POST /api/acc/download-zip` | `{storageUrn, customIdentifier}` → `application/zip` |

- **`scripts/import_upstash_config.py --redis-url URL [--force]`:**
  - Runs `json.loads` on `config:increments`.
  - Writes a backup to `backups/increments-<ts>.json` (gitignored).
  - Refuses to overwrite existing config unless `--force`.
  - Uses an ad-hoc `pip install redis`.

- [ ] **Step 1:** Write failing tests:
  - `test_requires_bearer_except_oauth_routes`
  - `test_admin_only_connect_disconnect`
  - `test_connect_start_sets_cookie_and_redirects`
  - `test_callback_requires_state_and_matching_cookie_no_side_effects`
  - `test_callback_error_param_redirects`
  - `test_callback_identity_change_triggers_full_sync`
  - `test_view_contract_and_url_encoded_name` (`/api/views/INC%203`)
  - `test_decision_conflict_409_with_row`
  - `test_acc_disconnected_409`
  - `test_acc_error_502`
  - `test_increments_config_unwraps_configs`
  - `test_cors_preflight_post_allowed_and_foreign_origin_blocked`
  - `test_sync_endpoint_lock_handoff`
  - `test_download_zip`
  - `test_lifespan_skips_migrate_with_injected_store`
  - `test_server_timing_header`
  - `test_db_down_returns_503_and_recovers` (store raising `psycopg.OperationalError` → 503 `db_unavailable`; next call succeeds)
  - `test_lifespan_starts_when_migrate_fails` (`/api/health` → `db: false`)
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** Implement and delete the old modules. `poetry remove redis` here (kept until now so the P5 baseline could run v1).
- [ ] **Step 4:** Verify:
  - `poetry run pytest -v` passes.
  - `grep -rn "bottle\|redis\|token_store" backend` returns nothing.
  - `poetry run python -c "import backend.app"` succeeds.
- [ ] **Step 5:** Commit: `feat: FastAPI app`.

---

### Task 8b: Near-real-time refresh on open (user decision 2026-11-25)

User rule: "Show and then refresh, but it should happen fast so that it feels near real time." The view is served from Postgres immediately; a scoped ACC delta runs right after and the UI swaps in changed rows. RFIs that did not change are never re-fetched.

**Sync speed (`backend/sync.py`):**
- Skip the detail call for a row whose stored `has_detail` is true and stored `acc_updated_at` equals the search row's `updatedAt` (the 15-min overlap no longer re-fetches).
- `rfi_types` snapshot at most once per hour (config key `"rfi_types_at"`); always when the snapshot is missing.
- The window search and the candidate search run concurrently (2 threads; `guard()` still before every page).
- The result gains `"changed": int` = rows whose stored data changed (search + detail upserts) + deletions.

**API (`backend/app.py`):**
- `RefreshCoordinator` (one per process): `refresh(max_wait=12) -> {"done": bool, "changed": int, "syncedAt": iso|null}`.
  - If the last incremental *start* is < 20 s ago and nothing is running → return immediately with the last result (debounce).
  - If this process is running a sync → join it (wait on its `Event`).
  - Else `try_sync_lock`: got it → run incremental in a daemon thread and wait. Not got (another process) → poll `sync_state` every 0.5 s until it finishes or `max_wait`.
  - Never raises to the route; ACC errors become `{"done": true, "changed": 0, "error": ...}`.
- `POST /api/views/refresh` (any signed-in user) → the coordinator result.
- **Fixed-interval scheduler (user rule 2026-11-25, final: "The scheduler should run constantly at set intervals, but when users are on the app and query, it should sync only the changes and refresh quickly").**
  - A lifespan thread runs an incremental every `SYNC_EVERY_SECONDS` (default 600; `0` disables), regardless of user activity, skipped if a sync is already running (lock).
  - Full sync every `FULL_SYNC_EVERY_SECONDS` (default 86400), run by the same thread when the last full success is older than that **and** the Pacific hour is 01:00–05:00 (so it never blocks on-open deltas during the workday); immediately if it never ran or is > 2x overdue.
  - On-open/query refresh (`/api/views/refresh`) always runs an **incremental delta only** (never full), with the debounce above.
  - The sync CLI stays for manual/admin use and first-time load.
- Tests: `test_refresh_debounced`, `test_refresh_joins_running_sync`, `test_refresh_other_process_polls_state`, `test_refresh_never_raises`, `test_scheduler_disabled_with_zero`, `test_scheduler_runs_on_interval`, `test_scheduler_full_when_older_than_interval`, `test_refresh_never_runs_full`; sync: `test_overlap_does_not_refetch_unchanged_detail`, `test_types_snapshot_hourly`, `test_changed_count`.

**UI (Task 10 additions):**
- `useView.load` → render cached/DB data at once, then call `/api/views/refresh`; while pending show a small "Checking ACC…" indicator (no spinner over the table). If `changed > 0` → silent reload (no loading state, keep scroll/selection), changed rows get their New/Updated badge.
- Also refresh on window focus / tab visible when the last refresh was > 30 s ago.
- Refresh failure is silent apart from the SyncStatus line.

**Target:** typical delta (≈50 changes/day) completes in ≤ 3 s; measure in Task 11 and record in `baseline.md`.

---

### Task 9: Frontend auth and pure helpers

**Files:**
- Create: `frontend/redirect.html`, `frontend/src/lib/authConfig.js`, `frontend/src/lib/api.js`, `frontend/src/lib/viewState.js`, `frontend/src/lib/exportSheets.js`, `frontend/src/lib/dates.js` (user rule 2026-11-25: all dates shown in Pacific Time. `formatDate(value) -> "MM/DD/YYYY"` and `formatDateTime(value) -> "MM/DD/YYYY h:mm AM PT"` via `Intl.DateTimeFormat("en-US", {timeZone: "America/Los_Angeles"})`; a date-only string `YYYY-MM-DD` is formatted as that calendar date with no timezone shift; null/invalid → `""`/the raw string. Tests: `2026-03-01T09:00:00Z` → `03/01/2026`; `2026-03-01T05:00:00Z` → `02/28/2026` (PST shift); DST: `2026-07-01T06:30:00Z` → `06/30/2026 11:30 PM PT`; `2026-03-01` → `03/01/2026`; invalid → raw), `frontend/src/lib/viewCache.js` (`saveView(view, q, data)`, `loadView(view, q) -> data | null`; localStorage key `cadm:view:<view>:<q>`, every access in try/catch, max 10 entries, evict oldest; tests: round-trip, storage throwing → null, eviction)
- Modify: `frontend/vite.config.js` (multi-page input `{main:"index.html", redirect:"redirect.html"}`)
- Tests: `frontend/src/lib/__tests__/*.test.js`

**Interfaces:**
- `redirect.html` calls `broadcastResponseToMainFrame()` from `@azure/msal-browser/redirect-bridge`.
- `authConfig.js`:
  - `msalConfig`: `auth.clientId`, `auth.authority = https://login.microsoftonline.com/<tenant>`, `auth.redirectUri = origin + "/redirect.html"`, `cache.cacheLocation = "sessionStorage"`.
  - `apiScopes`.
- `api.js`:
  - `API_BASE = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000"`.
  - `createApi(getToken) -> {get, post, blob}`, with view names passed through `encodeURIComponent`.
  - Errors: `AuthError` (401), `ForbiddenError` (403), `AccDisconnectedError`, `ConflictError(row)`, `NotFoundError`, `ApiError(status)`. A network `TypeError` becomes `ApiError(0)`.
- `viewState.js`: a pure reducer `viewReducer(state, action)`. Actions:
  - `load/start {reqId, view}`: clears the data when the view changes.
  - `load/success {reqId, data}`: ignored if `reqId` is stale.
  - `decide/optimistic {rfiId, decision, viewGen}`
  - `decide/settled {row, bucket, viewGen}`: replaces the row and moves it to that bucket; ignored if `viewGen` is stale.
  - `decide/failed {snapshot, viewGen}`: rollback.
  - `seen/success {cutoff}`: clears `newState` on rows with timestamps ≤ cutoff.
- `exportSheets.js`: `buildSheets(data, fields, meta)`:
  - `"Included"`: enabled fields, plus `Matched by`, plus `New/Updated`.
  - `"Needs review"`: adds `Reason`; included only if non-empty.
  - `"About"`: view, q, exported at, `generatedAt`, sync health, counts, warnings.
  - Each column has a `type`.

- [ ] **Step 1:** Write failing Vitest tests:
  - The reducer: stale `reqId` ignored; optimistic → settled moves the row; failed → rollback; a settled row from an old `viewGen` is ignored; seen clears rows only up to the cutoff.
  - `buildSheets`: three sheets / two sheets; About carries the warnings.
  - `api`: empty base (`vi.stubEnv` + `resetModules` + dynamic import); bearer attached; the error mapping; encoding of `INC 3`.
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** PASS. `npm run build` emits `dist/redirect.html`.
- [ ] **Step 5:** Commit: `feat: frontend auth config, api, view reducer, export`.

---

### Task 10: Frontend UI

**Files:**
- Create: `frontend/src/hooks/useView.js`, `frontend/src/components/ReviewPanel.jsx`, `frontend/src/components/SyncStatus.jsx`, `frontend/src/components/AccConnection.jsx`
- Modify:
  - `main.jsx`: a module-scope `PublicClientApplication`; `await pca.initialize()` before render; `MsalProvider`.
  - `App.jsx`: MSAL redirect sign-in. `getToken` = `acquireTokenSilent`, falling back to `acquireTokenRedirect` on `InteractionRequiredAuthError`. Remove `session_id`. Toast from `?acc=`.
  - `MainPage.jsx`:
    - keep the module-level `USER_MAP`;
    - load on view change and on Refresh;
    - server-side `q`;
    - counts + New/Updated badges + "Mark all seen" (sends `generatedAt`);
    - `SyncStatus` with Sync now;
    - warnings banner;
    - `ReviewPanel` **rendered even when items is empty**;
    - a `Matched by` column.
  - `RFITable.jsx`: download via `api.blob`; a Decision column (an "accepted" badge with **Undo**).
  - Every displayed or exported date/time (table, responses, export cells, About sheet, SyncStatus, offline banner) goes through `dates.js` (Pacific Time). No `toLocaleDateString`/`toLocaleString` left in `src/` (grep check).
  - `ExportButton.jsx`: `buildSheets`; `formatCellForExport` reused for every sheet; enabled when items or review is non-empty.
  - `ConfigTab.jsx`: uses `api`.
  - `FiltersPanel.jsx`: remove "Updated After" (replaced by New/Updated) and the unused Assignee select.

**Interfaces:**
- `useView(api) -> {data, loading, error, load(view, q, fieldKeys), decide(row, decision), markSeen(), syncNow()}`, built on `viewReducer`.
  - Every mutation settles from the server's `{row, bucket}`.
  - `ConflictError` → settle with `err.row` and toast "This RFI changed — please re-check".
  - Other errors → rollback + toast.
  - `load` success → `saveView`. `load` failure with `ApiError(0)` or status 503 → `loadView`; if found, show it with banner "Offline — showing data from <generatedAt>" and disable Accept/Reject; else the error state.
- `ReviewPanel({review, rejected, onDecide})`:
  - "Needs review (n)": rows with reason, a "signals changed" tag when `decisionStale`, and Accept/Reject buttons.
  - A collapsed "Rejected (n)" list with Undo.
- `AccConnection`:
  - Admins: account name, Connect/Reconnect (POST `/api/acc/connect`, then navigate to `API_BASE + startUrl`), Disconnect.
  - Non-admins: status only.
  - `AccDisconnectedError` → banner.

- [ ] **Step 1:** Baseline: lint and `npm test`.
- [ ] **Step 2:** Implement.
- [ ] **Step 3:** Lint shows no new errors; build and tests pass.
- [ ] **Step 4:** Manual check (`AUTH_MODE=entra`, `cadocmgr_dev` after Task 11 Step 2):
  - Sign in.
  - On INC 3: 05887 and 05891 in the table, 05819 in review.
  - Accept survives a reload; Undo works.
  - Conflict path: accept the same row in two tabs.
  - Export sheets.
  - Sync now; Mark all seen.
  - A non-admin cannot see Connect.
- [ ] **Step 5:** Commit: `feat: v2 UI`.

---

### Task 11: Live verification, capacity, import, docs

**Files:**
- Create: `tests/live/test_live.py` (read-only against ACC; writes to `cadocmgr_dev`)
- Modify: `CLAUDE.md`, `README.md`, `.env.example`, `.gitignore` (add `backups/`)

- [ ] **Step 1:** As admin, connect ACC through the UI.
- [ ] **Step 2:** `python -m backend.sync --mode full`. Expect status ok, `fetched` ≈ 6.46k, no quarantine. Then run `--mode incremental` and check the result is small.
- [ ] **Step 3:** Write the live tests:
  - `test_full_sync_count_matches_acc_total`
  - `test_candidates_equal_acc_assignedTo_search` (ids equal)
  - `test_stored_open_rows_equal_detail` (all fieldList keys)
  - `test_inc3_structural_all_present`
  - `test_view_latency_under_500ms`
- [ ] **Step 4:** `RUN_LIVE=1 poetry run pytest -m live -v` → PASS.
- [ ] **Step 5: Capacity check.** Run a full sync while requesting a view every second for 2 minutes. Record the server's peak CPU, memory, connections and CPU credits (`az monitor metrics`, read-only) in `baseline.md`. It fails if connections exceed 30 or memory stays over 95%.
- [ ] **Step 6:** Run `scripts/import_upstash_config.py` into dev; check the INC 2, INC 3 and Custom Search views.
- [ ] **Step 7:** Docs:
  - run commands;
  - env vars;
  - sync scheduling requirements for deployment: incremental every 5 min, full nightly, plus an alert on `/api/health` `stale=true`;
  - desktop exe unsupported;
  - rollback = the `v1-legacy` deploys, Upstash kept for 2 weeks, the config backup.
- [ ] **Step 8:** Commit: `test: live checks, capacity; docs`.

---

## Self-review (rev 3)

- **Round-2 review findings**, each addressed:
  - **Codex 1–14:** dev guard; aud/v2/scp; CORS methods; browser-bound OAuth with nonce cookie; full-sync upsert, detail, watermark; includeHidden + confirmed deletions + quarantine; reconciliation without `updatedAt`; checkpointed watermark; separate search/detail upserts + `open_without_detail`; lock unlock/alive/fencing; success-based health + heartbeat + `/api/health`; types snapshot; atomic `replace_connection` + fencing.
  - **Codex 15–23:** tombstone CAS; atomic decide; `became_candidate_at` + `newState`; seen cutoff; reducer reconciliation; mutation contract + `evidence_signature`; `acc_updated_at`; batched, change-only upserts + capacity check; versioned migrations + rollback pinning.
  - **Consistency 1–31:** semaphore scope; FakeHttp shape; `search_rfis`; Entra; detail retry; search-merge; watermark semantics; sync-state keys; `extract_columns`; assignee equivalence (live test); store-only views; `app.state`; decision response / undo; ABA; CORS; lock; two-instance refresh test; fixture ownership; New/Updated (user decision); ReviewPanel spec; MSAL; seen race; timings (`Server-Timing`, `durations_ms`); rollback pinning; and the minor items.
- **Docs check v2:** MSAL 5 bridge, `initialize`, React floor; token v2 / GUID aud; roles + `User` role; PyJWT options; closed date range (live); `includeHidden`; advisory unlock + reset; connection budget; batched upserts; lock handoff.
