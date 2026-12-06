# NYA Cell Edit Locks + Live Updates Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

Date: 2026-12-06. Status: draft, council round 1 applied (see Hardening log (council)), then the four
angle reviews applied late (see Hardening log: angle reviews (applied late)).
Builds on: `docs/superpowers/plans/2026-12-04-internal-columns.md` + `2026-12-04-internal-columns-build-notes.md`
(phase 1, merged into `release/next2`). It consumes `backend/app_internal.py`, `backend/internal_overlay.py`,
`backend/internal_columns.py`, the store's `set_internal_value` CAS, and the frontend NYA editors
(`frontend/src/components/internal/*`, `lib/internalEditing.js`, `lib/viewState.js`, `hooks/useView.js`).
Code verified against worktree `.claude/worktrees/release-next2` (branch `release/next2`, head `f5c8211`).

**User decision 2026-12-05 (binding):** "Do an edit lock per cell if someone is editing to avoid clashes.
All updates should be instantly visible to all after the edit is complete (when the engineer stops
editing). Pause means the lock is open."

**Goal:** When an engineer edits an NYA cell, everyone else with that project open sees
"<name> is editing" on that cell and can't type in it. The lock frees itself when the engineer saves,
leaves the cell, pauses for about 30 s, or closes the tab. A crashed tab's lock runs out on its own
(lease + heartbeat). Admins and PMs can take over a lock. A saved value shows up in every open table
and detail panel of that project within about a second, through Server-Sent Events (SSE), on one App
Service instance or several. The existing per-cell version compare-and-set stays as the backstop. The
view caches never move because of a lock or a live update.

**Architecture (one paragraph):** A new table `cell_locks` (migration **24**, expand-only; see Global Constraint 1)
holds one short lease per cell (`project_id, column_id, item_id`). Leases are written by small REST
routes (acquire / renew / release / take over) that take less than 1 ms of SQL each. Every lock change
and every NYA value or column write runs `pg_notify('cadocmgr_live', <small JSON>)` **inside its own
transaction**, so the event is delivered only after commit, in commit order. Each API process runs
one `LiveHub`. It has a dedicated autocommit Postgres connection on a daemon thread
(`LISTEN cadocmgr_live`), adds the cell value to cell events with one batched read, and fans events
out to that process's SSE subscribers (one per browser tab session + project + view; the table and the
detail panel of a tab share it). The hub reads through its own small `live` pool (2 connections), never
the request pool. Since all fan-out goes through Postgres, a second App Service instance works the same
way, with no ARR affinity needed. The browser reads the stream with `fetch()` streaming, not
`EventSource`, so it can send the Entra bearer header. It reconnects with a server-issued cursor, and
the server replays NYA values changed since then from `internal_values.updated_at` (30 s lookback,
idempotent by version) and sends a full lock snapshot. If the gap is too big it sends `resync`, and
the client does one quiet reload through the path that already exists. Values stay an overlay on top
of the view caches. `cell_locks` appears in neither `view_generation` nor `internal_stamp`. Lock and
live routes are in `runtime._NO_PREWARM`.

**Tech Stack:** FastAPI 0.165.2 (a plain route returning a hand-built `StreamingResponse(media_type="text/event-stream")`
with our own 15 s `: ping` comment; **not** FastAPI's SSE mode, see council C1; refusals and subscribe /
unsubscribe in a request-scoped `yield` dependency),
Starlette 1.10.0 (its `GZipMiddleware` already excludes `text/event-stream`, verified in source),
uvicorn 0.54, psycopg 3.3.9 (`Connection.notifies(timeout=, stop_after=)`, verified), Postgres
LISTEN/NOTIFY, pytest (+ `tests/fakes.py` InMemoryStore, `tests/test_store_contract.py`), React 19 +
AG Grid 34 (`readOnlyEdit` + `onCellEditRequest`, already used), vitest. No new Python or npm dependency.

---

## 0. What exists today (verified 2026-12-06 against `release/next2`)

| Fact | Where |
|---|---|
| Value write = one cell, CAS on `expectedVersion`, 409 `{"error":"conflict", value, version, updatedAt, updatedBy}` | `app_internal.py` `put_value` (~l.444); `pg_store.set_internal_value` (~l.1554) |
| Writes forget `internal_stamp`; values/columns are no view input; their routes are in `_NO_PREWARM` | `views.forget_internal_stamp`, `runtime._NO_PREWARM` (~l.400) |
| Open tabs see teammates' edits only by `views/refresh` (focus or 30 s staleness) comparing `internalStamp`, then a quiet reload | `app.py` `views_refresh` (~l.951), `useView.js` (~l.226) |
| `internal_stamp` = count + sum(xmin) of `internal_values` + `internal_columns` | `pg_store._INTERNAL_STAMP_SQL` (~l.315) |
| `view_generation` tables: `_GEN_ROWS`, `_GEN_CONTEXT`, identity, credentials | `pg_store.py` ~l.284-310 |
| Grid edits: `readOnlyEdit`, `onCellEditRequest` -> `onEditInternal`; `stopEditingWhenCellsLoseFocus`; `getRowId = id` | `RFITable.jsx` ~l.185, 373, 448-468 |
| Edit states `saving / failed / conflict`, attempts, "Use mine" | `viewState.js` `internal/*` reducers, `useView.js` `setInternal` / `retryInternal` |
| `editable` is a callback reading the grid context (no column-def churn) | `internalColumnDef.js` `internalEditable` |
| People shown by display name only, else "A teammate" | `app_internal.who` |
| Access: `edit_internal` = Admin, assigned Principal, PM, Staff; `edit_settings` = Admin, assigned Principal, PM | `access.py` |
| Middlewares (outer -> inner): `RequestLogMiddleware`, `PrewarmOnWrite`, `CompressResponses` (GZip, level 6, >= 1 KB), CORS | `app.py` ~l.413-431 |
| GZip in Starlette 1.10 skips `text/event-stream` (`DEFAULT_EXCLUDED_CONTENT_TYPES`) | `starlette/middleware/gzip.py` |
| FastAPI SSE: `fastapi.sse.EventSourceResponse`, `ServerSentEvent`, `KEEPALIVE_COMMENT = b": ping\n\n"`, `_PING_INTERVAL = 15.0` | `fastapi/sse.py` |
| FastAPI SSE **mode** (`response_class=EventSourceResponse`): the endpoint runs as a generator in a producer task and the answer is always `StreamingResponse(..., 200)`; an exception raised in it arrives after the 200 headers as a broken stream, and a returned `JSONResponse` is treated as an iterator. **Not used** (council C1) | `fastapi/routing.py` ~l.573-700 |
| `yield` dependencies default to request scope: teardown runs on the request exit stack (`fastapi_inner_astack`) after the response, streaming included, has finished or the client disconnected | `fastapi/routing.py` ~l.150-200, `params.Depends(scope=)` |
| `internal_columns.updated_at` is set by every column writer (create, update, archive / restore, add) | `pg_store.py` ~l.1455-1640 |
| App error bodies are `{"error": <code>}` (e.g. `NotFound` -> `{"error":"not_found"}`); a route FastAPI doesn't know answers `{"detail":"Not Found"}` | `app.py` `_add_exception_handlers` (~l.437) |
| Request threads capped at 16 (`REQUEST_THREADS`); pools: request (min 3), sync, prewarm (2) | `app.py` ~l.156, 363-371 |
| Pool auth: `_conninfo_and_auth(settings, options)` -> (conninfo, kwargs or `_connect_kwargs` Entra callable) | `db.py` ~l.81-112 |
| Server start: `python -m backend.main` -> `uvicorn.run(factory)`, no graceful-shutdown timeout | `main.py`, `docs/deploy/azure.md` l.115 |
| App Service created with `--http20-enabled true` | `docs/deploy/azure.md` l.159 |
| Migrations 1-20 applied; 21 reserved (people directory); 22 + 23 = submittals (merged into `release/next2` 2026-12-06), so `cell_locks` is **24** | `db.MIGRATIONS`; plans 2026-12-05-people-directory / 2026-12-06-submittals-view |
| `local_db_refresh` dumps live with `--exclude-table-data` for `SCRUB_TABLES` and asserts those tables exist | `local_db.py` ~l.56, 387, 528 |
| Request metrics: every request goes through the latency histogram (`obs._finish`); `SLOW_EXEMPT_MARK = "/attachments"` | `obs.py` ~l.44, 247 |

Nothing in the codebase does presence, locks, SSE, WebSockets or LISTEN today.

---

## Global Constraints

1. **Migration number (Step 0 of Task 2, blocking):** **24** (decided 2026-12-06 at build time: the
   submittals feature merged into `release/next2` took **22 and 23**, so `db.MIGRATIONS` printed
   `[1..20, 22, 23]`; 21 stays reserved for the people directory). This plan first assumed 23; every
   "migration 23" of this feature is now 24. At build time re-check:
   `poetry run python -c "from backend.db import MIGRATIONS; print([v for v,_ in MIGRATIONS])"`.
   - Prints `[1..20, 22, 23]` -> append `(24, _MIGRATION_CELL_LOCKS)`; list asserts become the actual list
     plus 24 (`[*range(1, 21), 22, 23, 24]`). Add a note to the people-directory plan's Task 2: "insert
     before `(24, ...)` and assert `list(range(1, 25))`". `migrate()` applies missing versions in list
     order, so a later-merged 21 still applies.
   - Prints `[1..23]` (21 merged meanwhile) -> append `(24, ...)`; asserts become `list(range(1, 25))`.
   - Prints anything >= 24 -> stop and take the next free number. Rename every "24" in this plan in the same commit.
   Never edit an applied migration (the test DB counts). Update the migration-list tests in the same commit.
2. **Expand-only migration:** new table + indexes only (`tests/test_migrations_lint.py`). No change to
   `internal_values` or any other existing table.
3. **Hot files** (`backend/db.py`, `backend/store.py`, `backend/pg_store.py`, `tests/fakes.py`,
   `tests/test_store_contract.py`, `backend/sync.py`): only Task 2 touches them. It runs **after** the
   submittals plan's hot tasks are merged into the integration branch, never in parallel with them.
   `backend/app.py` and `backend/runtime.py` are shared too: Task 4 runs alone.
4. **Views never move:** `cell_locks` is in no `_GEN_*` list and not in `_INTERNAL_STAMP_SQL`. Lock and
   live routes are in `_NO_PREWARM`. A lock write never calls `forget_generation` /
   `forget_internal_stamp`. A test asserts that `view_generation` and `internal_stamp` are byte-identical
   before and after acquire / renew / release / take-over (Task 2, Task 4).
5. **Not tied to ACC:** locks, events and routes speak of `itemId` + `columnId`, never "rfi" or ACC
   ids. RFIs, submittals (`item_kind`) and future Procore / email / Excel items all use the same path.
   The route that writes values keeps its body field `rfiId` (phase 1 contract). The lock routes use `itemId`.
   The submittals plan (migration 22) lands first and makes `put_value` kind-aware (its Task 10:
   `get_submittal_row`, `ctx.kind_runtime(kind)`, the column's `itemKind`, 409 `column_not_in_view` on a
   kind mismatch). Lock routes, the stream's column set and stamp adoption take the **same** kind-aware
   checks through one shared helper (`_check_cell_target`, Task 4), never a copy of the RFI-era code
   (council C4).
6. **No ids in the UI:** clients get the holder's **display name** only (`who()`, else "A teammate"),
   plus `you` / `otherTab` / `byYou` booleans. Holder oid / upn / session ids never leave the server.
   Lease ids are generated by the server only (`secrets.token_urlsafe(24)`), go only to the holder
   (same session **and** same `holder_key`), are never logged and never put in a NOTIFY payload.
   The `session` query parameter is redacted in the request / access logs (as `RedactOAuthQuery` does
   for OAuth codes).
7. **Loud failures:** if live updates are down for more than 60 s, the table says so in words. A
   refused edit says who holds the cell. Text typed into a refused or taken-over editor is never thrown
   away: it becomes an unsaved edit with Retry / Review, using the phase-1 edit states.
8. **Per project:** subscriptions, lock snapshots and events are scoped to one project + one view.
   The server checks the subscriber's access on connect, every 60 s, at once when that view is written
   (made private, deleted, columns changed), and ends the stream when the bearer token expires.
   **Item filter (decision, angle review S12):** live values are filtered by the view's covered
   columns, not by the view's listed items. Anyone with project `view` can already read the same
   values through another view, so this leaks nothing new. Items the store ignores (void / draft /
   ACC-private RFIs, `store.is_ignored`; other kinds' own ignore rule) are dropped from live and
   catch-up cells. Open question 9.
9. **Scale-out:** nothing correct may depend on one process. Locks live in Postgres, fan-out goes
   through NOTIFY, cursors are server times checked against stored `updated_at`. In-process state is
   only subscriber queues and an enrichment buffer.
10. **Kill switch:** `LIVE_UPDATES=0` (env; default `1`) turns off the stream (503 `live_off`) and
    the lock routes (503 `live_off`), and no `PgListener` / hub worker / `live` pool is started. Value
    writes then ignore locks entirely (as today). The stores still send their commit-time `pg_notify`
    (a store-level flag would mean more hot-file plumbing; a NOTIFY with no listener costs microseconds
    and is discarded by Postgres). The client
    falls back to today's behavior with no error shown: the acquire outcomes are spelled out in Task 6
    (`live_off` and a route-missing 404 are silent; council C6).
11. **Frontend work** (Tasks 6-7) uses the **impeccable** and **taste** skills (memory "Frontend skills").
12. **Fast suite green before every commit** (`poetry run pytest -n auto`; `cd frontend && npm test && npm run lint`).
    The PG variants of touched files run without `-n` against the local DB only.

---

## Design decisions (binding numbers)

| Name | Value | Why |
|---|---|---|
| `LOCK_TTL_SECONDS` | 20 | Lease length. A dead tab frees its cell within 20 s. |
| `LOCK_HEARTBEAT_SECONDS` | 7 (client) | Three renewals per TTL, so one lost heartbeat never drops a lock. |
| `LOCK_IDLE_SECONDS` | 30 (client) | "Pause means the lock is open". The countdown shows from **10 s** idle, so the user is warned with 20 s left (WCAG 2.2.1 Timing Adjustable; angle review U4). |
| `LOCK_MAX_HOLD_SECONDS` | 900 (server) | A renew **or a same-session re-acquire** is refused after 15 min without a save. Catches stuck or buggy clients. The client autosaves and re-acquires. |
| `LOCK_STREAM_CLOSE_GRACE_SECONDS` | 10 | After a stream closes, release that session's locks not renewed in the last 10 s of database time. |
| One lock per session | — | Acquiring **or taking over** a lock releases the same session's other lock in the same transaction (no hoarding). |
| `LOCK_MAX_PER_USER` | 4 live locks per `holder_key` | 429 `too_many_locks` on acquire / take-over. Bounds a buggy client or script that invents sessions. |
| Expired-row purge | on every acquire: `DELETE ... WHERE project_id = %(p)s AND expires_at < now() - interval '10 minutes'` | No scheduler; holder names don't linger in the table. |
| SSE ping (`PING_SECONDS`) | 15 s (our own `: ping` comment; FastAPI SSE mode is not used, council C1) | Far under the 230-240 s App Service / Azure LB idle timeout. |
| `STREAM_MAX_SECONDS` | random `uniform(480, 720)` per stream, and never past the bearer token's `exp` | The stream ends with `bye` and the client reconnects. This re-runs auth (bearer re-validated) and access. Random so streams opened together (after a deploy) don't reconnect together. |
| `bye` retry | `max_age` / `access` / `view_gone` / `replaced`: 2000 ms; `shutdown`: random 1000-8000 ms | Spreads the reconnect wave after a deploy. |
| `STREAM_ACCESS_RECHECK_SECONDS` | 60 | A user removed from the project stops getting events within a minute. |
| `STREAM_TICK_SECONDS` | 60 | `tick {now}` advances the client cursor while nothing happens. |
| `CATCHUP_LOOKBACK_SECONDS` | 30 | Covers transactions that commit late and instance clock skew (values carry versions, so replays are idempotent). |
| `CATCHUP_MAX_AGE_SECONDS` / `CATCHUP_MAX_CELLS` | 900 / 2000 | Past either limit, send `resync` (one quiet reload). |
| `SUBSCRIBER_QUEUE_MAX` | 500 events | On overflow the queue is cleared and one `resync` is queued. |
| `LIVE_MAX_STREAMS` | 300 per process, 8 distinct sessions per user (both per instance) | 503 `live_busy` / 429 `too_many_streams`. The client backs off and keeps working without live. A new stream with the same (session, view) replaces the older one (`bye{replaced}`, not counted), so a dropped-and-reconnected tab is never refused while Starlette has not yet noticed the old disconnect (up to one ping, 15 s). |
| `live` pool | `max_size=2, min_size=1`, 5 s statement timeout | Enrichment, catch-up, `hello` snapshots, sweeps and access rechecks never take request-pool connections (request pool = 5, 3 s checkout). Lock REST routes stay on the request pool. |
| Enrichment batch | 50 ms window, one read per project | Cell events are read in bulk. Notes come as a 200-char preview + `trunc` flag, the same as the overlay. A failed read is logged, counted and becomes `resync{gap}` for that project's subscribers. |
| Client reconnect backoff | 1, 2, 4, 8, 16, 30 s, ±30% jitter | Standard. Reset after 60 s of healthy stream. |
| Hidden tab | stream closed after 60 s hidden; catch-up on show | Saves connections and server work. Matters under the HTTP/1.1 6-connections-per-host limit if HTTP/2 were ever off. |

### Event contract (SSE `event:` name + JSON `data:`)

| event | data | when |
|---|---|---|
| `hello` | `{now, session, locks:[Lock], liveOff:false, columns:[columnId], columnsStamp, coveredFrom}` | first frame of every connection. `columns` = the column ids this stream covers; `columnsStamp` = `internal_columns_stamp(pid, kind)`; `coveredFrom` = the `since` the catch-up replayed from, or null (no `since`, `too_old`) |
| `cells` | `{cells:[Cell], until}` | catch-up (one frame), then one frame per enrichment batch |
| `lock` | `Lock` | acquire, renew, same-session re-acquire |
| `locks` | `{locks:[Lock]}` | a full lock snapshot that replaces the client's lock state; sent after a listener reconnect catch-up (lock events of the gap are otherwise invisible until the next renew) |
| `unlock` | `{columnId, itemId, lockId, reason:"released"\|"saved"\|"taken_over"\|"session_closed", by?, byYou?, version?}` | release / save / take-over / session sweep (`lockId` of the removed lock; `byYou` = the taker has the old holder's `holder_key`, "Edit here"). `reason:"saved"` carries the saved `version` and is sent by the hub only **after** the `cells` frame holding that (column, item) (council C3). No `expired` event: clients prune by TTL |
| `columns` | `{columns:[columnId], columnsStamp}` | an internal-column definition change (create, rename, options, archive, restore, copy, preset): project-scope -> every subscriber of the project, view-scope -> only subscribers of that view (angle review S11); any view write (`view` notify) to that view's subscribers after their access + visibility recheck; a column change found by the catch-up; a changed column set at an access recheck |
| `tick` | `{now}` | every 60 s |
| `resync` | `{reason:"gap"\|"overflow"\|"too_old"}` | the client must quietly reload rows (and adopt the new cursor), after a random 0-10 s delay |
| `bye` | `{reason:"max_age"\|"access"\|"shutdown"\|"view_gone"\|"replaced"\|"listener_down"\|"listener_reconnect"}` + SSE `retry:` (Design table; the listener ones random 1-8 s) | the server ends the stream. Best effort: the client treats an abrupt EOF or reset exactly like a `bye` |

`Lock = {columnId, itemId, name, you, otherTab, ttlMs, lockId}` (`you` = same session **and** same
`holder_key` as the viewer; `lockId` = `sha256(lease)[:16]`, never the lease itself; the REST acquire /
take-over answer adds `lease` for the caller). The client computes `expiresAt = Date.now() + ttlMs`, so clocks never get compared.
`Cell = {columnId, key:"nya:<id>", itemId, value, version, updatedAt, updatedBy, trunc}`. `value` is
the plain JSON value; for Notes it is the preview when `trunc`. `updatedBy` is a display name.

### REST contract (all under `/api/projects/{pid}/views/{view}`)

| route | access | body | answers |
|---|---|---|---|
| `GET live?session=&since=` | `view` | — | `text/event-stream` (200). Every refusal is a real status with a JSON body, sent **before** any stream byte (dependency, council C1): 503 `{"error":"live_off"}` / `{"error":"live_busy"}`, 429 `{"error":"too_many_streams"}`, 404 `{"error":"not_found"}` (view not visible), 400 `{"error":"bad_session"}` |
| `GET cell-locks` | `view` | — | `{locks:[Lock]}` (visible view only, 404 otherwise; columns from `_listable_on` ∩ `_readable` only) |
| `POST cell-locks` | `edit_internal` | `{itemId, columnId, session}` | 200 `Lock` (with `lease`, `maxHoldMs`) · 423 `{error:"locked", name, ttlMs, otherTab}` · 429 `{error:"too_many_locks"}` · 409 `column_archived` / `not_in_view` · 403 `column_not_in_view` |
| `POST cell-locks/renew` | `edit_internal` | `{itemId, columnId, lease}` | 200 `{ttlMs}` · 410 `{error:"lock_lost", name?, reason:"expired"\|"taken_over"\|"max_hold"}` |
| `POST cell-locks/release` | `edit_internal` | `{itemId, columnId, lease}` | 204 (idempotent; unknown lease = 204) |
| `POST cell-locks/take-over` | `edit_settings` + `edit_internal` | `{itemId, columnId, session}` | 200 `Lock` (with `lease`) · 404 nothing to take over (the caller then simply acquires) · 429 `too_many_locks` |
| `PUT internal-values` (existing) | `edit_internal` | adds optional `lease`, `session` | adds 423 `{error:"locked", name, ttlMs, otherTab}`. A save with the caller's lease **releases the lock in the same transaction** |

Body validation for all lock bodies (angle review S9), the same rules as `ValueBody`: `itemId: str =
Field(min_length=1, max_length=64)`, `columnId: str = Field(pattern=_ID)`, `session` matches
`^[A-Za-z0-9_-]{16,64}$`, `lease` max 64. A bad body gets the same validation error `ValueBody` gives
today (a 4xx), never a 500.
Renew, release and the lease branch of a save match the lease **and** the caller's `holder_key`
(`_by(ctx)`); a lease alone is not a bearer secret (angle review S1). Leases appear only in the REST
answers of acquire / take-over to the caller; stream events carry `lockId = sha256(lease)[:16]` instead
(the acquire / take-over answer carries it too), so the client matches events to its own lock by `lockId`.

Write rule (in the `set_internal_value` transaction, `FOR UPDATE` on the lock row):
- the caller holds a live lock (its lease + `holder_key`, or its session + `holder_key`) -> write, then delete the lock;
- someone else holds a live lock -> 423, nothing written;
- no live lock -> write (old clients, the kill switch, lock-less fallbacks); the CAS still applies.
The rule is enforced for every writer that meets a live lock row. For a lock-less writer it is best
effort: an acquire that commits between its lock check and its value write is not seen (no row to
lock), and the **CAS is the guarantee** there (the holder's later save gets the 409 review, never a
silent overwrite; angle review R10).

---

## File map

| File | New/mod | Purpose |
|---|---|---|
| `backend/cell_locks.py` | new | Pure rules: constants, `Lock` / event builders, payload encode/decode for NOTIFY (< 1 KB; `encode` raises `ValueError("payload_too_large")`, never an `assert`), `lock_json(row, viewer_session, viewer_hash)`, `new_lease()`, `holder_hash(key)`, cursor parse/format. No I/O. |
| `backend/db.py` | mod (hot) | `_MIGRATION_CELL_LOCKS`, `(24, ...)`, `DATA_TABLES`. `_conninfo_and_auth(..., application_name=)` parameter (default unchanged). `listen_connection(settings)` (dedicated autocommit connection, same auth as the pool, callable or dict kwargs). |
| `backend/store.py` | mod (hot) | Protocol: lock methods, `internal_cells`, `internal_changes_since`, `internal_columns_stamp`, `internal_columns_changed_since`. `CellLocked` in `errors.py`. |
| `backend/pg_store.py` | mod (hot) | SQL for the above. `pg_notify` inside the value / column / lock / view-write transactions. |
| `backend/views.py` | mod | `internalReadAt` and `internalColumnsStamp` next to `internal['internalStamp']` (~l.2292), where the rows answer is built. |
| `tests/fakes.py` | mod (hot) | InMemoryStore mirrors (TTL on an injectable clock). `add_live_listener(cb)` called after each write. |
| `backend/errors.py` | mod | `CellLocked(current)`, `LockLost(current)`. |
| `backend/live.py` | new | `LiveHub` (subscribers, fan-out, enrichment, session sweep, shutdown), `PgListener` (thread), `MemoryListener` (fakes). |
| `backend/app_live.py` | new | Lock routes + SSE route. `add_live_routes(app)`. |
| `backend/app_internal.py` | mod | `ValueBody.lease/session`. 423 mapping. |
| `backend/app.py` | mod | Lifespan builds the `live` pool (`app.state.pools["live"]`) and the hub + listener (none with `LIVE_UPDATES=0`), stops them (bounded) **before** the pools close. `add_live_routes`. Exception handlers for `LiveOff` / `LiveBusy` / `TooManyStreams` / `TooManyLocks` / `BadSession`. |
| `backend/auth.py` | mod | `User.exp` (from `claims["exp"]`), so the stream ends at token expiry. |
| `backend/app_internal.py` (helper) | mod | `_check_cell_target(store, ctx, saved, column_id, item_id)` shared by `put_value`, `detail_values` and the lock routes (kind-aware, from the submittals plan's Task 10 code). |
| `backend/runtime.py` | mod | `_NO_PREWARM` += lock routes. |
| `backend/obs.py` | mod | `STREAM_ROUTES`: kept out of latency histograms and slow counts; stream metrics. The renew route in `SKIP_LOG_ROUTES` (still logged when slow or failing). `session=` redacted in logged query strings. |
| `backend/main.py` | mod | `uvicorn.Server` subclass: SIGTERM ends streams first; `timeout_graceful_shutdown`. |
| `backend/settings.py` | mod | `LIVE_UPDATES` (bool, default on). |
| `backend/app_admin.py` | mod | `/api/admin/health` gains `live: {listener, subscribers, events_1h, resyncs_1h}`. |
| `backend/local_db.py` | mod | `DUMP_EXCLUDE_DATA = SCRUB_TABLES + ("cell_locks",)` used by `dump_command` (lock rows never reach the dump file; a pattern matching nothing is ignored by `pg_dump` without `--strict-names`), plus after restore `DELETE FROM cell_locks` **if the table exists** (not in `SCRUB_TABLES`, which requires existence). |
| `frontend/src/lib/liveStream.js` | new | fetch-stream SSE reader: parser, reconnect, backoff, cursor, visibility, auth refresh. |
| `frontend/src/lib/cellLocks.js` | new | Words, pure lock state (`locksReducer`, expiry prune, `lockFor(cellKey)`), idle timer logic. |
| `frontend/src/lib/api.js` | mod | `acquireCellLock`, `renewCellLock`, `releaseCellLock` (keepalive), `takeOverCellLock`, `cellLocks`; `setInternalValue` passes `lease`/`session`. `streamUrl`. |
| `frontend/src/lib/viewState.js` | mod | `live/cell`, `live/stamp`, `internal/held` (reason `locked`/`taken_over`). |
| `frontend/src/hooks/useLiveView.js` | new | Owns the stream per (project, view). Dispatches `live/*`. Exposes `liveStatus`, `locks`. |
| `frontend/src/hooks/useCellLock.js` | new | Lock lifecycle of the session's one editor: acquire, heartbeat, idle autosave, release, pagehide. |
| `frontend/src/hooks/useView.js` | mod | Stamp adoption while live covers the data. `internalReadAt` kept. `setInternal` passes the lease. |
| `frontend/src/components/RFITable.jsx` | mod | `onCellEditingStarted/Stopped`, lock-aware `editable`, locked-cell key handling (first branch of `handleCellKeyDown`, wired even without `onOpenRfi`; `suppressKeyboardEvent` Enter/F2 -> take over / "Edit here"), row-scoped refresh, focus kept by row id, one always-mounted `sr-only` `role="status"` span. |
| `frontend/src/components/internal/internalColumnDef.js` | mod | `internalEditable` also checks `context.locks`; `cellClass` for the flash mark. |
| `frontend/src/components/internal/InternalCell.jsx` | mod | Lock line (normal flow), "updated" mark, aria. |
| `frontend/src/components/internal/LockChip.jsx` | new | "Maria Lopez is editing" line + mouse-only take-over / "Edit here" button (keyboard path = Enter/F2 on the cell). |
| `frontend/src/components/internal/TakeOverDialog.jsx` | new | Built from the existing `components/ui/dialog.jsx` with `DialogContent role="alertdialog"` (as `SyncStatus.jsx` l.56). No new shadcn component, no new npm dependency. |
| `frontend/src/components/internal/IdleCountdown.jsx` | new | Holder's "Saving in 20 s" hint: one portal anchored under `.ag-popup-editor` / `.ag-cell-edit-wrapper` (or the panel field). |
| `frontend/src/components/internal/InternalFields.jsx` | mod | The detail panel uses the same lock hook (dirty-driven, see Task 7) and shows the same states. |
| `frontend/src/components/LiveStatus.jsx` | new | "Live" / "Live updates are off for now. Reconnecting…" / "Live updates stopped…" next to `SyncStatus`. |
| `frontend/src/lib/internalEditing.js` | mod | `openProblems` counts `held`; words. |
| `frontend/src/pages/MainPage.jsx` | mod | Wires `useLiveView` + `useCellLock` into the table, panel and status. |
| `tests/test_cell_locks.py`, `tests/test_live_hub.py`, `tests/test_app_live.py`, `tests/test_live_pg.py` | new | See tasks. |
| `frontend/src/lib/__tests__/liveStream.test.js`, `cellLocks.test.js`, `viewState.live.test.js`; `components/internal/__tests__/LockChip.test.jsx` | new | See tasks. |
| `docs/runbooks/live-updates.md`, `CLAUDE.md`, `docs/TODO.md` | mod/new | Ops, env var, kill switch, architecture lines. |

---

## What can go wrong (overall) and mitigations

| Risk | Mitigation (task) |
|---|---|
| Lock writes move `view_generation` or `internal_stamp`, so every heartbeat empties view caches | Separate table in neither list. `_NO_PREWARM` entries. Byte-equality tests (T2, T4). |
| A heartbeat POST kicks the pre-warm (`PrewarmOnWrite`) every 7 s per editor | `_NO_PREWARM` regex + test `test_lock_routes_never_prewarm` (T4). |
| GZip / proxy buffering holds SSE frames | Starlette 1.10 excludes `text/event-stream` (test asserts no `content-encoding`). Our hand-built `StreamingResponse` sets `Cache-Control: no-cache, no-transform` and `X-Accel-Buffering: no` once (FastAPI SSE mode, which adds its own copies, is not used). Release check with `curl -N` against Azure (T9). |
| Azure LB 230-240 s idle timeout kills streams | 15 s ping comments. The 8-12 min max age is far below any hard cap. The client reconnects anyway (T4, T5). |
| `EventSource` can't send the bearer token | fetch streaming with `Authorization`. The token is fetched fresh per connection. No token in the URL ever (T5). |
| uvicorn waits forever on open streams at deploy / restart | SIGTERM hook ends streams with `bye` (+ random `retry`), best effort: the client treats an abrupt EOF like `bye`. `timeout_graceful_shutdown=10` as the backstop, unless the Task 9 Azure restart check shows a longer platform grace (T4, T9). |
| Listener connection drops; NOTIFY events lost meanwhile | Reconnect with backoff, re-LISTEN, then a server-side catch-up from `last_ok_at - 30 s` plus a fresh lock snapshot to every local subscriber; `resync` only if that read fails or is over `CATCHUP_MAX_CELLS`. No planned rotation (T3). |
| Live work starves view loads on the 5-connection request pool | Separate `live` pool (2 connections). Step 0 connection-headroom check on the shared Postgres server. Load test: no `PoolTimeout` while 100 streams reconnect at once (T3, T4, T9). |
| A deploy (30-120 s downtime) kicks every active editor out of their cell | Heartbeat network errors / 5xx keep the editor open in unlocked mode and retry; `410 expired` re-acquires quietly; only a 423 on that re-acquire is "lost" (T6). |
| Late-committing write is missed by a cursor | 30 s lookback on `updated_at`. Clients apply only `version >` known (idempotent) (T2, T6). |
| A lock stays after the tab crashes or the network drops | 20 s lease. The stream-close sweep (10 s, only locks not renewed in the last 10 s of DB time). The best-effort pagehide keepalive release. Expired rows purged on acquire (T2-T6). |
| The sweep kills a lock whose client reconnected to another instance | The sweep runs `grace` s after the close, in database time: it deletes only rows with `renewed_at < now() - grace`. A live client renews every 7 s, so its lock survives (T3, test). |
| Two tabs of one user fight | Locks are per session. The other tab shows "You're editing this in another tab" and offers "Edit here" (take over of one's own lock needs no `edit_settings`) (T4, T7). |
| Old frontend tabs (before reload) save without a lease | Allowed when nobody holds the cell. 423 when someone does; old tabs show their generic "Couldn't save … Retry" (T4). |
| An event leaks values of columns the subscriber can't read | The per-subscriber column set = columns listed on that view and readable by the user (`_readable` + `_listable_on`), refreshed on `columns` events and at once after any write to that view (made private, deleted, columns changed: `view` notify -> access + visibility recheck -> `bye{view_gone}` or the new set) (T2-T4). |
| A removed member keeps receiving events | 60 s access recheck through the same chain as `project_access` (project, role, archived) -> `bye access`. Every reconnect re-runs `project_access`. The stream ends at the bearer token's `exp` (T4). |
| Forged NOTIFY payloads | Only database roles can NOTIFY, and they can already write the tables; payloads carry no upn and no lease (`h` = a 16-hex hash of `holder_key`), and bad payloads are logged by kind + length only (T1-T3). |
| Event storm (bulk import later, many editors) | 50 ms batching, bounded queues -> `resync`, per-process stream cap (T3). |
| Thread starvation: stream routes hold one of 16 request threads | The SSE generator is `async`. Only its access recheck and catch-up use `anyio.to_thread` briefly. Enrichment runs on the hub's own single worker thread (T3, T4). |
| Metrics skew (streams last minutes) | `obs.STREAM_ROUTES` excluded from latency / slow counts. Separate stream counters (T4). |
| HTTP/1.1 6-connection limit per host | App Service is on HTTP/2 (Step 0 check). Hidden tabs close their stream after 60 s (T5). |
| Clock skew between instances and the browser | Lock expiry is a TTL relative to receipt. Cursors are server times with a 30 s lookback. The browser clock is never compared with the server's (T1, T5). |
| A user edits for a long time without typing (reading) and loses the lock | That is the requested behavior ("pause means the lock is open"). Any key (Shift, arrows), selection change or scroll inside the editor counts as activity. Autosave on pause keeps their text. The countdown warns 20 s ahead (WCAG 2.2.1) (T6, T7). |
| The idle autosave saves half-finished text that others then see | That is the decision ("visible when the engineer stops editing"). Worded in the countdown: "Saving in 20 s". Open question Q1 (keep the editor open) (T6). |
| NOTIFY payload limit (8000 bytes) | Payloads carry ids + names only (< 1 KB; `encode` raises `payload_too_large`, which the routes never reach because ids are length-validated). Values are read by the hub (T1-T3). |
| `local_db_refresh` copies live locks into dev | Lock rows are left out of the dump file (`--exclude-table-data`) and deleted after restore if the table exists (T8). |
| A live update re-sorts / re-filters the grid and moves the user's focus or editor to another RFI | Focus and an open editor are kept by row id, re-focused after the model update; acceptance test with a sort on an NYA column (T7). |
| A live value overwrites a dirty draft in the detail panel | Live values apply to the panel's `fetched` only while the field is clean; a dirty field keeps its draft and says "Changed by X" (T7). |

---

## Task order

1 (pure) -> 2 (hot store, alone, after submittals' hot tasks) -> 3 (hub) -> 4 (routes/app, alone) -> 5 (client data) -> 6 (hooks) -> 7 (UI) -> 8 (ops/docs) -> 9 (release checks).
Tasks 1 and 5 can run in parallel (no shared files). Task 7 runs after 6. Task 3 can start once Task 2's protocol is committed.

---

### Task 1: Pure lock and event rules (`backend/cell_locks.py`)

**Files:** Create `backend/cell_locks.py`, `tests/test_cell_locks.py`. Move `who` / `TEAMMATE` from
`app_internal.py` to `backend/internal_columns.py` and keep the re-export in `app_internal` (so pure
modules never import routes).

**What can go wrong:**
- A payload over 8000 bytes makes NOTIFY fail and rolls back the **value write**. Mitigation: the
  encoder caps `name` at 120 characters and raises `ValueError("payload_too_large")` (not an `assert`,
  which `python -O` removes) when the encoded payload is 1000 bytes or more. Routes validate id lengths
  first, so a user can't reach it.
- Holder identity leaks into client JSON or NOTIFY. Mitigation: `lock_json` builds client dicts from an
  allow-list of keys, and a test checks that no `holder_key` or `session` appears. Payloads carry
  `h = holder_hash(holder_key)` (`sha256(...).hexdigest()[:16]`), the session, and never the upn or a lease.

- [ ] **Step 1: Write failing tests** in `tests/test_cell_locks.py`:
  - `test_constants`: TTL 20, max hold 900, heartbeat < TTL / 2, `LOCK_MAX_PER_USER` 4.
  - `test_notify_payload_roundtrip_and_small`: covers `cell`, `lock`, `unlock` (with `v` for `saved`), `columns` (with scope + view id) and `view`. A 200-character name is cut to 120. `len(encode(...).encode()) < 1000` with 64-character ids.
  - `test_encode_too_large_raises`: an oversize field -> `ValueError("payload_too_large")`.
  - `test_notify_payload_has_no_upn_or_lease`: no `lock` / `unlock` payload contains the holder key text or a lease; `h` equals `holder_hash(key)`.
  - `test_new_lease`: 32+ url-safe characters, distinct per call.
  - `test_lock_json_viewer`:
    - Same session **and** same `holder_key`: `you=True`.
    - Same session, different `holder_key`: `you=False` (angle reviews S1, R12).
    - Same `holder_key` in another session: `you=False, otherTab=True`.
    - Another user: both false.
    - Always `lockId`; never `lease`, `holder_key` or `session` in the output.
  - `test_unlock_json_by_you`: a take-over by the old holder's own `holder_key` -> `byYou=True` for the old holder's view.
  - `test_lock_json_name_fallback`: None or blank -> "A teammate".
  - `test_parse_cursor`:
    - An ISO time with an offset -> aware UTC.
    - Garbage, or more than 5 min in the future -> None.
    - Older than `CATCHUP_MAX_AGE_SECONDS` -> `"too_old"`.
  - `test_catchup_since`: cursor minus 30 s.
  - `test_no_io_imports`: the module source has no `psycopg` / `fastapi` / `starlette` import.
- [ ] **Step 2:** `poetry run pytest tests/test_cell_locks.py -q` -> fails (module missing).
- [ ] **Step 3: Implement.**
  - Constants from the Design table.
  - `encode(kind, **fields) -> str`: orjson with short keys `k,p,c,i,v,l,n,s,h,t,r,b`.
  - `decode(text) -> dict | None`: a bad payload returns None and logs one warning with the payload length only (never its text).
  - `lock_json(row, viewer_session, viewer_hash)`, `unlock_json(...)`: `you` needs the same session **and** the same holder hash; `lockId` from the payload's lease hash.
  - `new_lease() = secrets.token_urlsafe(24)`, `holder_hash(key)`.
  - `cell_json(cell, column)`: Notes become a preview via `ic.NOTES_PREVIEW` with `trunc`; `updatedBy=who(...)`.
  - `parse_cursor(text, now)`, `catchup_since(cursor)`.
  - `frame(event, data, retry=None) -> bytes` (SSE wire format: `event:`, one `data:` line of compact JSON, optional `retry:`, blank line) and `PING = b": ping\n\n"`, used by the hand-built stream (council C1). Test `test_frame_format`.
- [ ] **Step 4:** `poetry run pytest tests/test_cell_locks.py -q`, `poetry run pytest -n auto -q`, `poetry run ruff check backend tests`.
- [ ] **Step 5: Commit** `feat(live): pure cell lock and event rules`.

**Acceptance:** all tests above pass. `app_internal.who` still imports and behaves the same (the existing `tests/test_app_internal.py` is unchanged and green).

---

### Task 2: Migration 24 + lock store + NOTIFY in writes (hot files; runs alone)

**Files:**
- Modify: `backend/db.py`, `backend/store.py`, `backend/pg_store.py`, `backend/errors.py`, `tests/fakes.py`, `tests/test_store_contract.py`.
- Test: `tests/test_store_contract.py` (new `test_cell_lock_*`, `test_live_notify_*`). `tests/test_migrations_lint.py` stays unchanged and must pass.

- [ ] **Step 0 (blocking checks):**
  1. Check the migration number as in Global Constraint 1. Put the number you found in the commit message.
  2. `git log --oneline -5` on the integration branch: the submittals plan's hot tasks must be merged. If not, wait (rule 2).
  3. Find every NYA value and column writer **and every view writer**, by table rather than by today's method names (the submittals plan may add or rename writers): `grep -n "internal_values\|internal_columns\|_UPSERT_ICOL\|_UPSERT_VIEW\|UPDATE views\|INSERT INTO views\|DELETE FROM views" backend/pg_store.py` and the matching mutators in `tests/fakes.py`. Each value writer gets a `cell` notify, each column writer a `columns` notify (with scope and view id), and **every** view writer one `view` notify per written view: `update_view`, `update_views` (also used by `conditions_cli add-columns` / `inc-rule`), `delete_view`, `create_view` / `create_views_atomic` (whose `_UPSERT_ICOL` copy is also a column write), and any visibility (shared / private) change. List the methods found (with any per-kind ones the submittals plan added) in the commit body. Also confirm each column writer sets `updated_at` (catch-up relies on it, see `internal_columns_changed_since`).
  4. `poetry run python -c "import psycopg, inspect; print(inspect.signature(psycopg.Connection.notifies))"`. Expect `(*, timeout=None, stop_after=None)`.
  5. Confirm the submittals plan's kind-aware pieces exist on the integration branch: `grep -n "def get_submittal_row\|def internal_stamp\|def kind_runtime\|column_not_in_view" backend/*.py`. `internal_stamp` must take `kind`. If any is missing, stop: Tasks 2 and 4 are written against them (council C4).
  6. Postgres connection headroom on the shared server `nya-codesearch-cus` (read-only, with the user's OK for live access): `SHOW max_connections;` and `SELECT count(*), application_name FROM pg_stat_activity GROUP BY 2;`. Per API instance the app then holds request 5 + sync (`sync_pool_size`) + prewarm 2 + **live 2 + listener 1**. Azure Flexible Server reserves connections for itself (a Burstable B1ms allows about 35 user connections; https://learn.microsoft.com/azure/postgresql/configure-maintain/concepts-limits). Record the numbers in the commit body; if the new total leaves under 5 free, stop and ask.
  7. `PG_PORT` is not a PgBouncer port (6432): LISTEN does not work through transaction pooling. Assert it in `db.listen_connection` (raise with a clear message).

**Migration (append only):**
```sql
-- Migration 24: NYA cell edit leases (docs/superpowers/plans/2026-12-06-cell-lock-live-updates.md).
-- New table only (expand). Short-lived: a live row lasts seconds to minutes; expired rows are
-- purged on the next acquire in the project (older than 10 min) or by the session sweep. Never a
-- view input, never in internal_stamp, never in PROJECT_DATA_TABLES. holder_key = "oid|upn" (server only).
CREATE TABLE cell_locks (
    project_id   text NOT NULL,
    column_id    text NOT NULL,
    item_id      text NOT NULL,
    lease_id     text NOT NULL,
    holder_key   text NOT NULL,
    holder_name  text NULL,
    session_id   text NOT NULL,
    view_id      text NULL,
    acquired_at  timestamptz NOT NULL,
    renewed_at   timestamptz NOT NULL,
    expires_at   timestamptz NOT NULL,
    PRIMARY KEY (project_id, column_id, item_id)
);
CREATE UNIQUE INDEX cell_locks_lease ON cell_locks (lease_id);
CREATE INDEX cell_locks_session ON cell_locks (session_id);
-- Catch-up reads (internal_changes_since): decided before the first run, never added later
-- by editing this migration (council C5). New index on an existing table = expand-only.
CREATE INDEX internal_values_project_updated ON internal_values (project_id, updated_at);
```
- The index is in migration 24 from the start (cheap, expand-only; `CREATE INDEX` on an existing table passes `tests/test_migrations_lint.py`, which Step 5 confirms). It is decided **before** any database runs 24: once Step 2 runs the PG contract tests, `cadocmgr_test` has applied 24 and the migration is frozen (CLAUDE.md rule 1). Global Constraint 2 ("no change to `internal_values`") means no column or constraint change; an added index is allowed.
- The table is logged on purpose. A few writes per active editor every 7 s is negligible, and an unlogged table would add failover and dump edge cases for no gain.
- Add `"cell_locks"` to `DATA_TABLES`.
- Expiry is decided by database time (`now()`), never Python time, so instance clocks don't matter.
- Also add `db.listen_connection(settings) -> psycopg.Connection` in this task, since `db.py` is a hot file. `_conninfo_and_auth` gains an `application_name` parameter (default unchanged, `ca-document-manager`). `listen_connection` calls `conninfo, kwargs = _conninfo_and_auth(settings, "-c TimeZone=UTC", application_name="ca-document-manager-live")`, then `kw = kwargs() if callable(kwargs) else dict(kwargs)` (on Azure it is the `_connect_kwargs` Entra callable, which only `psycopg_pool` accepts as is) and `psycopg.connect(conninfo, autocommit=True, **kw)`. No statement timeout. Unit test with a fake callable and with a dict (both host kinds).

**Store protocol (`store.py`) + Pg + fake:**

`acquire_cell_lock(project_id, *, column_id, item_id, lease_id, holder_key, holder_name, session_id, view_id, ttl_s, max_hold_s, max_per_user) -> dict` returns the lock row plus `ttl_ms` and `max_hold_ms`. `lease_id` comes from `cell_locks.new_lease()` in the route (server only). One transaction:
0. Purge: `DELETE FROM cell_locks WHERE project_id = %(p)s AND expires_at < now() - interval '10 minutes'` (no notify; PK prefix).
1. Release the session's other lock (one lock per session): `DELETE FROM cell_locks WHERE session_id = %(s)s AND holder_key = %(h)s AND NOT (project_id = %(p)s AND column_id = %(c)s AND item_id = %(i)s) RETURNING ...`, then send one `unlock` notify (`reason "released"`) per deleted row.
2. Insert or take over an expired / own row:
   `INSERT ... VALUES (..., now(), now(), now() + make_interval(secs => %(ttl)s)) ON CONFLICT (project_id, column_id, item_id) DO UPDATE SET lease_id = CASE WHEN <same session> THEN cell_locks.lease_id ELSE excluded.lease_id END, holder_key = excluded.holder_key, holder_name = excluded.holder_name, session_id = excluded.session_id, view_id = excluded.view_id, acquired_at = CASE WHEN <same session> THEN cell_locks.acquired_at ELSE excluded.acquired_at END, renewed_at = now(), expires_at = excluded.expires_at WHERE cell_locks.expires_at <= now() OR (<same session> AND cell_locks.acquired_at > now() - make_interval(secs => %(max)s)) RETURNING *, (extract(epoch FROM expires_at - now()) * 1000)::int`.
   `<same session>` means `cell_locks.session_id = excluded.session_id AND cell_locks.holder_key = excluded.holder_key`.
   The max-hold term in the `DO UPDATE ... WHERE` stops a client looping on same-session acquire at max hold, like renew (angle review R9).
   First of all (before step 1): `pg_advisory_xact_lock(5, hashtext(holder_key))`, so one holder's acquires / take-overs run one at a time (session cleanup and the cap can't race; review fix round). Before step 2: `SELECT count(*) FROM cell_locks WHERE holder_key = %(h)s AND expires_at > now() AND NOT <pk>` (every project: the cap is per `holder_key`); at `max_per_user` or more raise `TooManyLocks` (429 `too_many_locks`; angle review S8). A live lock of the same session past the max hold is replaced with a new lease (a reopen after a 410 `max_hold`, before the release landed), never a 423 naming the caller.
3. If no row comes back, read the current row and raise `CellLocked(current)` (row + ttl). If that read finds no live row (released in between), retry the upsert once, then raise `CellLocked(None)` (angle review R9).
4. Otherwise send `pg_notify('cadocmgr_live', encode("lock", ...))`. The payload includes `s` (session), `h = holder_hash(holder_key)` and `l = sha256(lease)[:16]` (the `lockId`) for the hub; never the holder key text or the lease (angle review S7). The hub never forwards `s` or `h` to clients.

`renew_cell_lock(project_id, *, column_id, item_id, lease_id, holder_key, ttl_s, max_hold_s) -> int | None` returns ttl ms.
- SQL: `UPDATE ... SET renewed_at = now(), expires_at = now() + ttl WHERE <pk> AND lease_id = %s AND holder_key = %(h)s AND expires_at > now() AND acquired_at > now() - make_interval(secs => %(max)s) RETURNING ...`, then a `lock` notify.
- When it returns None, the route reads the current row for the 410 body (`reason`: `taken_over` if another lease holds it, `expired` if none does, `max_hold` if the same lease is past max hold).

`release_cell_lock(project_id, *, column_id, item_id, lease_id, holder_key, reason="released") -> bool`: `DELETE ... WHERE <pk> AND lease_id = %s AND holder_key = %(h)s`. Send an `unlock` notify only if a row was deleted.

`take_over_cell_lock(project_id, *, column_id, item_id, by_key, by_name, session_id, view_id, lease_id, ttl_s, audit, may_take_others) -> (previous | None, new | None)`, one transaction:
- The holder's advisory xact lock (as acquire), then `SELECT ... FOR UPDATE`. If there is no live row, return `(None, None)` and the route answers 404. A live row of another holder and not `may_take_others` (the caller lacks `edit_settings`) -> `Forbidden` (403): the route's own check ran before the row was locked, and the lock may have changed hands since (review fix round).
- Release the taker session's other lock (the same `DELETE ... WHERE session_id AND holder_key AND NOT <pk>` + `unlock released` notify as acquire step 1; one lock per session, angle review R11) and apply the `max_per_user` count (429).
- Delete the old row and send `unlock` (`reason "taken_over"`, `b` = by_name, `l` = the old `lockId`, `y` = 1 when the taker's `holder_key` equals the old holder's, which the hub turns into `byYou`).
- Insert the new lease and send `lock`.
- Audit only a take-over between different people (`holder_key` differs; an "Edit here" from one's own other tab is not audited, angle review S3): `_audit(conn, pid, by_key, "cell_lock_taken_over", {**audit, "from": previous holder_name, "to": by_name})`. The route builds `audit` exactly as `put_value` does: `view` / `viewName` are None when the view is not shared.

`release_session_locks(session_id, *, holder_key, grace_s) -> list[dict]`: `DELETE ... WHERE session_id = %s AND holder_key = %s AND renewed_at < now() - make_interval(secs => %(grace)s) RETURNING ...`, plus an `unlock` notify per row (`reason "session_closed"`). Database time only, no Python timestamp (angle reviews R8, O9): the hub calls it `grace_s` seconds after the close, so a lock renewed since the close (within the grace) survives.

`list_cell_locks(project_id, column_ids) -> list[dict]`: rows with `expires_at > now()`, each with ttl ms.

`set_internal_value(..., lease_id=None, session_id=None, ignore_locks=False)`:
- Right after the column `FOR SHARE`, unless `ignore_locks`: `SELECT lease_id, session_id, holder_key, holder_name, expires_at > now(), ttl FROM cell_locks WHERE <pk> FOR UPDATE`.
- If that lock is live and held by someone else (neither lease + holder_key nor session + holder_key match the caller's lease / session and `by`), raise `CellLocked(current)`. Nothing is written. A matching lease with another `holder_key` is someone else's lock (angle review S1).
- After a successful write, and also on the `noop` path: if the caller held the lock, `DELETE` it and send `unlock` (`reason "saved"`).
- If anything was written, `pg_notify(encode("cell", p, c, i, v=new_version))`.
- The `unlock` notify for a save carries `r="saved"` and `v` = the saved version (the current version on the `noop` path).
- Order inside the transaction: the cell notify first, then the unlock notify. NOTIFY order alone does **not** reach clients in that order: the hub delays `cell` events for enrichment. The hub therefore holds an `unlock{saved}` until the `cells` frame for that (column, item) has gone out (Task 3), and the client also keeps the cell non-editable until it has that version (Task 6). Both are council C3.

Column writers (`create_internal_column`, `update_internal_column`, `set_internal_column_archived`, `add_internal_columns`, plus any per-kind writer Step 0.3 found): `pg_notify(encode("columns", p, scope, view_id))` before commit. The hub sends project-scope changes to every subscriber of the project and view-scope changes only to subscribers of that view (angle review S11).

View writers (every writer Step 0.3 found except `reorder_views`, whose order changes no stream's access, view or columns (review fix round): `update_view`, `update_views`, `delete_view`, `create_view`, `create_views_atomic`, visibility changes): one `pg_notify(encode("view", p, view_id))` per written view, before commit (council C2, angle reviews S2, R3). A view write is not a column write, but it can list an existing project-scope NYA column on a view, make the view private (its view-scope columns become owner-only) or delete it, so open streams of that view must recheck access + visibility and recompute their column set at once (Task 4).

`internal_columns_stamp(project_id, kind="rfi") -> str`: count + sum(xmin) of `internal_columns` of that kind (the `internal_columns` half of `internal_stamp`, filtered by `item_kind` as the submittals plan's per-kind stamp does). Cheap; never a view input.

`internal_columns_changed_since(project_id, kind, since) -> bool`: `SELECT EXISTS (SELECT 1 FROM internal_columns WHERE project_id = %s AND item_kind = %s AND updated_at >= %s)`. Column writers set `updated_at` today (Python `now()`; the 30 s catch-up lookback covers skew).

`internal_cells(project_id, pairs: list[(column_id, item_id)], preview) -> dict[(c, i), cell]`: one statement (`(column_id, item_id) IN (SELECT * FROM unnest(%s::text[], %s::text[]))`). Notes are cut the same way as in `get_internal_values`. Items the store ignores (RFIs: `store.is_ignored`; other kinds: their own rule, if any) are left out (Global Constraint 8).

`internal_changes_since(project_id, column_ids, since, limit, preview) -> list[cell] | None` (None = more than `limit` rows):
- SQL: `WHERE project_id = %s AND column_id = ANY(%s) AND updated_at >= %s ORDER BY updated_at LIMIT limit + 1`.
- It uses the migration-24 index `internal_values (project_id, updated_at)` (with `column_id` as a filter). Step 4 measures it.
- `column_ids` is the stream's (per-kind) covered set, so the replay never crosses kinds. Ignored items are left out as in `internal_cells`.
- Cursor domain: `internal_values.updated_at` is written from the writer's Python `self.now()` (pg_store ~l.1571), so `hello.now` / `cells.until` / `tick.now` also come from the API's Python UTC clock; the 30 s lookback covers commit delay and clock skew between instances (angle review R8).

Fake store:
- Same semantics under its lock, using `self.now()` (injectable).
- `add_live_listener(cb)` registers a callback. `_emit(payload)` calls the callbacks **after** the write is applied, which mirrors delivery at commit.
- Payload strings are built by `cell_locks.encode`, identical to Pg.

- [ ] **Step 1: Failing contract tests** (both stores; PG variants run locally without `-n`):
  - Acquire and expiry:
    - `test_cell_lock_acquire_free`
    - `test_cell_lock_refused_while_live`: `CellLocked` carries the name and ttl.
    - `test_cell_lock_same_session_reacquire_keeps_lease`
    - `test_cell_lock_expired_is_taken`
    - `test_cell_lock_one_per_session`
  - Renew, release and take-over:
    - `test_cell_lock_renew_extends`
    - `test_cell_lock_renew_refused_after_max_hold`
    - `test_cell_lock_renew_lost_after_takeover`
    - `test_cell_lock_release_idempotent`
    - `test_cell_lock_take_over_audited`
    - `test_cell_lock_take_over_releases_takers_other_lock`
    - `test_edit_here_not_audited`: a take-over by the same `holder_key` writes no audit row.
    - `test_release_session_locks_spares_renewed` (database time: a row renewed within `grace_s` survives)
    - `test_renew_release_save_refused_with_lease_of_other_user`: the right lease with another `holder_key` renews nothing, releases nothing, and the save gets `CellLocked`.
    - `test_same_session_reacquire_refused_after_max_hold`
    - `test_acquire_too_many_locks`: a fifth live lock of one `holder_key` (other sessions) -> `TooManyLocks`.
    - `test_expired_locks_purged_on_acquire`: a row expired more than 10 min ago is gone after any acquire in the project.
    - `test_acquire_race_released_between_retries_once` (fake: release injected between the upsert and the read).
  - Value writes:
    - `test_set_value_refused_by_other_lock`: no write, no version bump, no audit row.
    - `test_set_value_with_lease_releases`
    - `test_set_value_without_lock_still_cas`
    - `test_set_value_same_session_without_lease_ok`
    - `test_set_value_ignore_locks`
  - Notifies:
    - `test_live_notify_order_cell_then_unlock`
    - `test_live_notify_columns_on_every_column_write`
    - `test_live_notify_view_on_view_write`: `update_view`, `update_views`, `delete_view`, `create_view` and a visibility change send one `view` notify per written view, `reorder_views` none; a refused (stale version) view write sends none.
    - `test_live_notify_columns_carries_scope_and_view`.
    - `test_notify_payload_has_no_upn_or_lease` (store level: captured payloads of acquire / take-over / save).
    - `test_internal_cells_and_changes_skip_ignored_items`: a void RFI's NYA value is in neither.
    - `test_unlock_saved_carries_version`: the `unlock` notify of a save has `r="saved"` and `v` = the new version.
    - `test_live_notify_not_on_failed_write`: conflict, locked and archived writes send no notify.
  - `test_lock_ops_do_not_move_generation_or_stamp`: `view_generation` and `internal_stamp` are equal before and after acquire, renew, release and take-over.
  - Reads:
    - `test_internal_changes_since_lookback_and_limit`
    - `test_internal_cells_bulk_preview`
    - `test_internal_columns_stamp_and_changed_since`: a rename, an option edit, an archive and a restore each move `internal_columns_stamp(pid, kind)` and make `internal_columns_changed_since(pid, kind, t_before)` true; a value write moves neither; a column write of the other kind moves neither (submittal vs RFI).
  - PG only: `test_pg_notify_delivered_after_commit_only`. A separate `LISTEN` connection sees nothing before commit and nothing on rollback.
  - Update the migration-list asserts (Constraint 1).
- [ ] **Step 2:** `poetry run pytest tests/test_store_contract.py -q -n auto` (the fake variants fail). Then `poetry run pytest tests/test_store_contract.py -q -k "cell_lock or live_notify or unlock_saved or internal_changes or internal_cells or internal_columns_stamp or set_value"` (PG, no `-n`) fails.
- [ ] **Step 3: Implement** as specified. In `errors.py` add `CellLocked(current: dict | None)`, `LockLost(current: dict | None)` and `TooManyLocks`.
- [ ] **Step 4: Measure** on `cadocmgr_dev` (6.5k RFIs; fill 20% of 6 columns as in the build notes). Targets:
  - acquire / renew / release p95 under 5 ms of SQL;
  - `internal_changes_since` over a 15 min window under 15 ms;
  - `set_internal_value` slower by under 2 ms.
  Put the numbers in the commit body. The `internal_values (project_id, updated_at)` index is already in migration 24. **Migration 24 is frozen from Step 2 on** (the test DB and `cadocmgr_dev` have run it). If a measurement is still over budget, any further index goes into the **next free migration number** (never an edit of 24), with the migration-list asserts updated in the same commit (CLAUDE.md rule 1; council C5).
- [ ] **Step 5:** fast suite green. Then `poetry run pytest tests/test_migrations_lint.py tests/test_store_contract.py` (PG, no `-n`) green.
- [ ] **Step 6: Commit** `feat(live): migration 24 cell locks, lock store, notify on NYA writes`.

**What can go wrong:**
- (a) A deadlock between `set_internal_value` (column `FOR SHARE`, then lock row `FOR UPDATE`) and acquire (lock rows only). Acquire never touches `internal_columns`, so there is no cycle. Archive locks the project row and then the column, but never a lock row.
- (b) A NOTIFY error aborts the value write. Mitigation: payload size is checked in Task 1 (`payload_too_large`, ids length-validated by the routes), and `pg_notify` runs after the writes, so a failure rolls everything back and the route answers 500 (loud, no partial state).
- (c) The notify queue fills up (8 GB). That is unreachable at this volume, and `pg_notification_queue_usage()` is shown in admin health (Task 8).
- (d) The fake drifts from PG semantics. Mitigation: every test runs on both stores.
- (e) A take-over races with the holder's save. Both lock the row `FOR UPDATE`, so one wins:
  - the save wins: the value is written, the lock deleted, and take-over finds nothing (404, the caller just acquires);
  - the take-over wins: the save gets 423 and the holder's text is kept.

**Acceptance:** contract tests green on both stores. Generation and stamp are unchanged by lock operations. Measurements are within budget.

**Build notes (Task 2, 2026-12-06):**
- Migration **24** (`db.MIGRATIONS` was `[1..20, 22, 23]`). The list asserts in `test_store_contract.py` now read `[*range(1, 21), 22, 23, 24]`, and `migrate()` from 19 now returns `[20, 22, 23, 24]`.
- Acquire: a **live** lock of the same session + holder keeps its lease and `acquired_at`. An expired one (even the same session's) starts over with the new lease and a new `acquired_at` (`CASE WHEN <same> AND l.expires_at > now()`). Otherwise an expired lock past max hold would be re-acquired already past max hold.
- The payload builders `lock_notify` / `unlock_notify` / `cell_notify` / `columns_notify` / `view_notify` were added to `backend/cell_locks.py`, so both stores send identical text. Unlock payloads carry the old holder's `s` + `h` (the hub needs `h` for `byYou`).
- The fake store's `add_live_listener(cb)` is test-only (not in the `Store` protocol). The contract tests read Postgres events through a LISTEN connection (`_Live`).
- Audit label `cell_lock_taken_over` ("NYA cell edit taken over", Fields category, summary "Took over editing NYA column ... from <name>") was added in this task, because `test_every_audit_action_has_a_label` requires it.
- Step 0.6 (live connection headroom on `nya-codesearch-cus`) was not run: it needs the user's OK for live access. It is still open before Task 9.
- Step 4 measured on a template copy of `cadocmgr_dev` (`cadocmgr_test_lock_perf`), not on `cadocmgr_dev` itself. Dev is at migration 20, and the measurement would have applied 22-24 and synthetic NYA values to it.

---

### Task 3: Live hub and Postgres listener (`backend/live.py`)

**Files:**
- Create: `backend/live.py`, `tests/test_live_hub.py` (fake store, fast suite), `tests/test_live_pg.py` (PG only, skipped without `PG_TEST_DB`, run without `-n`).
- No hot file (`db.listen_connection` landed in Task 2).

**Design:**

`Subscriber` (dataclass): `pid, view_id, kind, session, user_key, user_hash, columns: frozenset[str], queue: asyncio.Queue(maxsize=SUBSCRIBER_QUEUE_MAX), loop, opened_at`. `kind` is the view's `item_kind` (submittals plan); `columns` holds only columns of that kind.

`LiveHub(store, *, enabled, clock)` keeps a dict `pid -> set[Subscriber]` under a `threading.Lock`. `store` is a `PostgresStore` on the hub's own **`live` pool** (`max_size=2, min_size=1`, 5 s statement timeout, `app.state.pools["live"]`), used for enrichment, sweeps, `hello` snapshots, catch-ups and access rechecks, so a reconnect wave never takes request-pool connections (angle review O3). Methods:
- `subscribe(sub)`. First, an existing local subscriber with the same `(session, pid, view_id)` is ended with `bye{replaced}` and removed (its cap slot freed): Starlette notices a dropped client only when a write fails (up to one ping later), so a reconnecting tab must not be counted twice (angle reviews O5b, R14). Then raises `LiveBusy` after `begin_shutdown` or past `LIVE_MAX_STREAMS`, and `TooManyStreams` past 8 **distinct sessions** per user (typed, in `errors.py`). Caps are per instance. The cap check and the insert happen under the one lock, so the check can't race. Called from the stream dependency **before** the response starts (Task 4), never from the generator.
- `unsubscribe(sub)`. Idempotent (a second call is a no-op). Removes the subscriber and frees its cap slot at once. It schedules on the worker thread, `LOCK_STREAM_CLOSE_GRACE_SECONDS` later, a sweep that first checks (at sweep time, not at unsubscribe time: a view switch reopens within the grace) that no local subscriber has that session, then runs `store.release_session_locks(session, holder_key=user_key, grace_s=LOCK_STREAM_CLOSE_GRACE_SECONDS)` in database time. This is safe across instances: it only deletes locks not renewed in the last 10 s, and a client that reconnected elsewhere keeps renewing every 7 s.
- `on_notify(payload_text)`, called from the listener thread:
  - Decode it. If no local subscriber has that `pid`, drop it with no database read.
  - `lock` and `unlock` with any reason but `saved`: build at most three JSON variants per event (`you`, `otherTab`, everyone else; `you` = same session and same holder hash) and send the same bytes to every subscriber of a variant (angle review O15). No lease is ever in an event (`lockId` only). Deliver at once. Names come from the payload (see the forged-payload risk row: only database roles can NOTIFY).
  - `unlock{saved}` (council C3): if a `cell` for the same (c, i) is pending or in flight in the project's batch, attach the unlock to that batch; the flush delivers the `cells` frame first and the held unlocks right after it, in the same worker step. If no matching `cell` is pending (a `noop` save, or the cell already flushed), deliver at once. The unlock JSON carries `version`. If the batch read fails, the held unlocks are still delivered after the failure is handled (the client's version guard, Task 6, then keeps the cell read-only until a reload brings the version).
  - **Enrichment failure** (any exception from `internal_cells`: pool timeout, statement timeout, failover; angle review O7): log one warning with the pid and the pair count, count it in `stats()` (`enrichFailures1h`, admin health), and queue `resync{gap}` to that project's subscribers. Never a silent drop.
  - `columns`: project scope -> every subscriber of the project; view scope -> only subscribers of that view id (angle review S11).
  - `view` (council C2, angle reviews S2, R3): put an internal `recheck` marker into the queues of that (pid, view_id)'s subscribers only. Their stream route re-runs the full access + visibility check and recomputes `sub.columns` at once (Task 4): `bye{view_gone}` if the view is deleted or no longer visible to that user, else a `columns` frame with the new set; the client reloads columns + rows quietly.
  - `cell`: add `(c, i)` to the project's pending batch. The worker thread flushes it 50 ms after the first item: one `store.internal_cells(pid, pairs, preview=NOTES_PREVIEW)`, then one `cells` event per subscriber holding only that subscriber's columns, then any held `unlock{saved}` of that batch.
- Delivery: `sub.loop.call_soon_threadsafe(_put, sub, event)`. `_put` uses `put_nowait`. On `QueueFull` it empties the queue, puts one `resync{overflow}` and counts the overflow.
- Filtering: `column_id in sub.columns` for cells, locks and unlocks. The stream route replaces `sub.columns` (an atomic attribute swap) after a `columns` event and at every access recheck (Task 4).
- `on_listener_down()` / `on_reconnect(since)` (review fix round, replacing `catch_up_all`): while the listener is not LISTENing (startup, or after a drop) the hub refuses new streams (`LiveBusy`) and ends every open one with `bye{listener_down}`; on every LISTEN start it accepts streams again and ends any still open with `bye{listener_reconnect}`. Each client reconnects with its cursor and catches up through the stream route itself (access, view and columns checked again; values since the cursor; a lock snapshot read after it subscribed, so no later lock event is overwritten). `cursor_now()` = now, never past the listener's last proven-alive pass (`hello.now`, `cells.until`, `tick.now`). `begin_shutdown()` (sends `bye{shutdown}` with a random 1000-8000 ms `retry` to every queue and refuses new subscribers), `stats()` (counts for admin health).
- The worker is one `ThreadPoolExecutor(max_workers=1, thread_name_prefix="live")`, created by the hub and shut down in `close()`.

`PgListener(settings, on_notify, on_reconnect, *, pass_seconds=5, backoff=(1, 30))` runs on a daemon thread:
- Connect with `db.listen_connection(settings)`, run `LISTEN cadocmgr_live`, then loop: `for n in conn.notifies(timeout=pass_seconds): on_notify(n.payload)`, and between passes check a `threading.Event` (`stop_event`).
- After each pass, `conn.execute("SELECT 1")` and set `last_ok_at` (Python UTC, the cursor domain). This keeps the connection alive through Azure idle limits and detects a dead socket. Notifications that arrive between passes wait in psycopg's backlog; nothing is lost.
- On any error: close the connection (on the listener thread), call `on_down()` when it was LISTENing, back off within `backoff` with jitter, reconnect, `LISTEN` again, then call `on_reconnect(last_ok_at - CATCHUP_LOOKBACK_SECONDS)` (every LISTEN start, the first one too; review fix round).
- **No planned reconnect.** An Entra token is checked only at connect, so a LISTEN connection never needs rotating, and a planned rotation would reload every open tab at once.
- `stop()` only sets `stop_event` (optionally `conn.cancel_safe()` for a faster wake, never `close()` from another thread: psycopg 3.3.9's `close()` frees the libpq connection without the lock `notifies()` holds; angle reviews R6, O11) and joins with a 6 s timeout. The listener thread closes its own connection.
- State for health: `listening | reconnecting | stopped`, `last_ok_at`, and the time of the last notify.

`MemoryListener(store)`: `store.add_live_listener(hub.on_notify)`. Used when the app is built with an injected store (tests, in-memory dev).

- [ ] **Step 1: Failing tests.**
  `tests/test_live_hub.py` (anyio, fake store, fake clock, flush window patched to 0):
  - `test_cell_event_reaches_subscribers_of_listed_columns_only`
  - `test_cell_events_batched_one_read`: 5 notifies -> 1 `internal_cells` call.
  - `test_saved_unlock_after_cells_with_slow_read` (council C3): `internal_cells` patched to sleep 0.5 s; a `cell` then an `unlock{saved}` notify for the same (c, i) -> every subscriber's queue holds `cells` (with that cell) **before** `unlock{saved, version}`; an `unlock{released}` for another cell in the same window is not held.
  - `test_saved_unlock_without_pending_cell_immediate`: a `noop` save's `unlock{saved}` is delivered at once.
  - `test_view_notify_reaches_that_view_only`: a `view` notify gives one `recheck` to that view's subscribers and none to other views.
  - `test_unsubscribe_idempotent_frees_cap`.
  - `test_same_session_view_replaces_older_subscriber`: the older one gets `bye{replaced}` and is not counted; 8 sessions of one user are allowed, a 9th distinct session is refused.
  - `test_lock_event_you_only_for_own_session_and_holder`: same session with another holder hash -> `you=False`; no event ever has a `lease`.
  - `test_lock_event_variants_built_once`: 100 subscribers, one `lock` notify -> at most three `orjson.dumps` calls.
  - `test_enrichment_failure_becomes_resync`: `internal_cells` raises -> a warning, `stats()` counts it, every subscriber of that project gets `resync{gap}`.
  - `test_view_scope_columns_event_only_to_that_view` (`test_private_view_column_event_not_sent_to_other_views`).
  - `test_other_tab_flag`
  - `test_unknown_project_dropped_without_read`
  - `test_overflow_becomes_single_resync`
  - `test_columns_event_to_all_project_subscribers`
  - `test_session_sweep_after_grace_spares_renewed`
  - `test_session_sweep_skipped_when_session_still_subscribed` (checked at sweep time: unsubscribe then a resubscribe within the grace -> no release)
  - `test_listener_down_ends_streams_and_refuses_new`, `test_listener_reconnect_ends_open_streams_and_accepts_again`, `test_cursor_never_past_listener_ok_at` (review fix round).
  - `test_begin_shutdown_sends_bye_and_refuses_new`
  - `test_bad_payload_ignored`
  - `test_notes_preview_and_trunc`
  - `test_stream_caps`: per process and per user.

  `tests/test_live_pg.py`:
  - `test_two_hubs_share_events`: two `LiveHub` + two `PgListener` on one test DB. A value written through the store reaches a subscriber of the other hub within 2 s.
  - `test_lock_events_cross_hub`
  - `test_listener_drop_ends_streams_then_accepts_again`: `SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE application_name = 'ca-document-manager-live'` -> the subscriber gets `bye{listener_down}`, new streams are refused until the listener is back, then live events flow again (the catch-up itself is the stream route's, tested in `test_app_live.py`).
  - `test_listener_stop_joins_quickly`: `stop()` returns and the thread has joined within 6 s (no close from another thread).
  - `test_listen_connection_app_name`: the connection shows `application_name = 'ca-document-manager-live'` in `pg_stat_activity`.
  - `test_no_event_on_rollback`
- [ ] **Step 2:** run both -> fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4:** `poetry run pytest tests/test_live_hub.py -q -n auto`. `poetry run pytest tests/test_live_pg.py -q` (local PG, no `-n`).
- [ ] **Step 5: Commit** `feat(live): live hub and Postgres listener`.

**What can go wrong:**
- (a) Touching the asyncio loop from a thread. Mitigation: only `call_soon_threadsafe`; the loop is captured at subscribe.
- (b) Enrichment reads stall the listener so notifies pile up. Mitigation: reads run on the hub's worker thread; the listener only decodes and buckets.
- (c) A pooled connection's reset (`_reset`) or `max_lifetime` would drop `LISTEN`. Mitigation: a dedicated connection that is not pooled.
- (d) Entra token expiry. Tokens are checked only at connect, and each reconnect fetches a new one through `_connect_kwargs`.
- (e) Events missed during a reconnect gap: covered by the reconnect catch-up from `last_ok_at - 30 s` plus a lock snapshot; `resync` only when that fails.
- (f) The sweep releases a lock the user still holds through another instance. Mitigation: the database-time `renewed_at < now() - grace` rule, tested in Task 2 and here.
- (g) The `live` pool is too small under a reconnect wave: catch-ups queue on the hub's single worker; the Task 9 load test checks there is no `PoolTimeout` on either pool while 100 streams reconnect at once.

**Acceptance:** fast tests green. PG tests show cross-hub delivery within 2 s and a catch-up after a listener kill.

---

### Task 4: Routes, lock-aware writes, app wiring, shutdown (`backend/app_live.py`; runs alone)

**Files:**
- Create: `backend/app_live.py`, `tests/test_app_live.py`.
- Modify: `backend/app_internal.py`, `backend/app.py`, `backend/views.py`, `backend/errors.py`, `backend/runtime.py`, `backend/obs.py`, `backend/main.py`, `backend/settings.py`, `tests/test_app_internal.py`, `tests/test_obs.py`, and the main tests (`tests/test_main.py` if it exists, else new).

**One shared cell-target check (council C4).** Extract `_check_cell_target(store, ctx, saved, column_id, item_id) -> (column, item)` in `backend/app_internal.py` from `put_value` **as the submittals plan's Task 10 left it** (kind-aware), and call it from `put_value`, `detail_values` and the lock routes (acquire, take-over), so the three can't drift apart. It does, in order:
- visible view (404);
- column exists and is not archived (409 `column_archived`);
- the column's `itemKind` equals the view's `item_kind` (409 `column_not_in_view`, the submittals plan's code);
- `ic.may_list` (kind-aware) and listed on the view (403 `column_not_in_view`);
- the item exists, read per kind (`store.get_rfi` for RFIs, `store.get_submittal_row` for submittals; 404);
- `ctx.kind_runtime(kind).views.listed_in_view(saved, item_id)` (409 `not_in_view`).

Step 0 of this task: `grep -n "def put_value\|def detail_values\|kind_runtime\|get_submittal_row" backend/app_internal.py` and confirm the kind-aware branch is there; if the submittals plan's Task 10 isn't merged, stop. `put_value`'s existing tests (RFI, and the submittals plan's `test_internal_column_on_submittal_view` / `test_column_kind_mismatch_refused`) must stay green, unchanged, after the extraction.

Renew and release check only the lease, the caller's `holder_key` and the project. They must stay cheap and keep working after the view changed. `GET cell-locks` goes through the visible-view check (404 for another user's private view) and lists only `_listable_on` ∩ `_readable` columns (angle review S10).

**`session`:** a client-chosen random id matching `^[A-Za-z0-9_-]{16,64}$` (400 otherwise). It carries no authority on its own: every lock row also stores `holder_key = oid|upn`, and renew, release and save match both.

**Take-over:**
- Allowed with `edit_settings` (Admin, assigned Principal, PM).
- Also allowed when the live lock is the caller's own from another session (same `holder_key`). That needs only `edit_internal` ("Edit here").
- Audited as `cell_lock_taken_over` with column, columnName, view, viewName, item, number, from and to (names only), only between different people. `view` / `viewName` are built exactly as `put_value` builds them: None when the view is not shared (the audit is readable by PMs; angle review S3).
- The previous holder's tab receives `unlock{reason:"taken_over", by:<name>, byYou}` (`byYou` when it was the same person's other tab).
- Tests: `test_take_over_private_view_audit_has_no_view_name`, `test_edit_here_not_audited`.

**Stream route `GET /api/projects/{pid}/views/{view}/live?session=&since=` (council C1):**

FastAPI's SSE mode (`response_class=EventSourceResponse`) is **not** used. In 0.165.2 it runs the endpoint as a generator inside a producer task and always answers `StreamingResponse(..., 200)`, so an exception raised in the body (503, 429, 404, 400) arrives after the 200 headers as a broken stream, and a returned `JSONResponse` is treated as an iterator. Instead:

- **Dependency `live_subscription` (a `yield` dependency, default request scope). It runs before the endpoint and before any response byte.** In order:
  0. `user: User = Depends(require_user)` declared on the route, so a missing or bad token is always 401 first, before the kill switch or any cap (angle review S10);
  1. `LIVE_UPDATES` off -> raise `LiveOff` (503 `{"error":"live_off"}`);
  2. `session` doesn't match `^[A-Za-z0-9_-]{16,64}$` -> raise `BadSession` (400 `{"error":"bad_session"}`);
  3. `project_access("view")` (a sub-dependency; 404 / 403 as everywhere);
  4. the visible view (404 `{"error":"not_found"}`) and its `item_kind`;
  5. the column set: ids from the per-kind `_listable_on(store, pid, saved)` that are also in the per-kind `_readable(store, ctx)`, plus `internal_columns_stamp(pid, kind)`, read in a thread (`anyio.to_thread.run_sync`);
  6. `hub.subscribe(sub)`: raises `LiveBusy` (503 `{"error":"live_busy"}`) or `TooManyStreams` (429 `{"error":"too_many_streams"}`). Subscribing here, before the snapshot, means nothing between the snapshot and live delivery is lost (duplicates are harmless);
  7. `yield sub`;
  8. teardown: `hub.unsubscribe(sub)` (synchronous, no `await`). It runs on the request exit stack once the response has finished or Starlette has noticed the disconnect, so it is deterministic: no reliance on a generator `finally` or on garbage collection. Starlette 1.10 notices a dropped client only when a write fails (at the latest the next 15 s ping), so a tab that reconnects sooner is handled by `subscribe` replacing the same `(session, view)` (Task 3), not by the cap.

  The typed exceptions (`LiveOff`, `LiveBusy`, `TooManyStreams`, `TooManyLocks`, `BadSession` in `errors.py`) get exception handlers in `app._add_exception_handlers` that map them to the JSON bodies above.
- **Endpoint:** a plain `async def` that returns a hand-built `StreamingResponse(gen(sub), media_type="text/event-stream", headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"})`. `gen` formats SSE frames itself (`event:` / `data:` / `retry:` lines, `cell_locks.frame(...)`) and sends its own `: ping` comment every 15 s (`PING_SECONDS = 15`).
- Order inside `gen` (it never raises a refusal; any error after the first byte is logged and ends the stream, and the client reconnects):
  1. `hello{now, session, locks, columns, columnsStamp, coveredFrom}` (`list_cell_locks` for `sub.columns`, built with `lock_json`; `columns` = the covered column ids; `columnsStamp` from the dependency);
  2. catch-up: no `since` -> nothing, `coveredFrom: null`; `since` too old or over the limit -> `resync{too_old}`, `coveredFrom: null`; else `cells{cells, until: now}` and `coveredFrom = since`. Also, when `internal_columns_changed_since(pid, kind, catchup_since(since))` is true, send `columns{columns, columnsStamp}` (council C2: a rename, option edit, archive or restore during a gap sends no live `columns` event);
  3. the loop: `await asyncio.wait_for(sub.queue.get(), timeout=min(PING_SECONDS, time to the next tick / recheck / max age))` -> write the event; on timeout -> `: ping`, plus `tick{now}` every `STREAM_TICK_SECONDS`.
- Every `STREAM_ACCESS_RECHECK_SECONDS`, and at once when the hub queues a `recheck` (a `view` notify for this view), re-run the access check on the `live` pool in a thread through the same chain as `project_access`: `get_project` -> `member_role(pid, oid, emails, name)` -> `resolve_access(user, role, status)` -> `allowed(access, "view")` (archived projects and role changes included), then `_visible_view`, **then recompute the column set and `columnsStamp`** (angle review S4). Losing access -> `bye{access}`. View gone or no longer visible -> `bye{view_gone}`. A changed column set -> swap `sub.columns` and send `columns{columns, columnsStamp}` (council C2).
- After forwarding a `columns` event, recompute `sub.columns` and `columnsStamp` in a thread and send them in that `columns` frame.
- At this stream's max age (`uniform(480, 720)` s, and never past `user.exp`, the bearer token's expiry; `User` gains `exp` from `claims["exp"]`) -> `bye{max_age}` (angle reviews O5a, S4).
- `bye` frames carry `retry:` as in the Design table (2000 ms; `shutdown` random 1000-8000 ms).
- No SSE `id:` field. The client keeps its own cursor from `hello.now`, `cells.until` and `tick.now`, sent back as `since`, so Last-Event-ID isn't needed and no extra CORS header is required.

**Other routes:** `GET cell-locks` (snapshot, for the detail panel's first paint and for tests), `POST cell-locks`, `/renew`, `/release`, `/take-over` as in the REST contract. Lock routes use the request pool. The route generates the lease (`cell_locks.new_lease()`) and passes `_by(ctx)` as `holder_key` to every store call.

**`put_value`:**
- `ValueBody` gains `lease: str | None` (max 64) and `session: str | None` (same pattern).
- `CellLocked` -> 423 `{"error":"locked", "name", "ttlMs", "otherTab"}`.
- With `LIVE_UPDATES=0`, call the store with `ignore_locks=True`.

**`app.py`:**
- In the lifespan, after migrations and only when `settings.live_updates`: `live_pool = db.make_pool(settings, max_size=2, min_size=1, statement_timeout_ms=5000)` (`app.state.pools["live"]`), `app.state.live = LiveHub(PostgresStore(live_pool, ...), enabled=True)` and a started `PgListener`. With an injected store, use `MemoryListener` on that store. With `LIVE_UPDATES=0`: no pool, no hub worker, no listener (`app.state.live` is a disabled stub that answers `live_off`; angle review R15).
- Shutdown order: `hub.begin_shutdown()`, `listener.stop()` (bounded, 6 s join), `hub.close()` (worker shutdown, bounded), **then** the pools close (angle review O10).
- Register the module-level shutdown hook for `main.py`: `live.set_shutdown_hook(lambda: loop.call_soon_threadsafe(hub.begin_shutdown))`.
- Call `add_live_routes(app)` next to `add_internal_routes(app)`.
- Rows answers get `internalReadAt` and `internalColumnsStamp`. They are added in **`views.py` next to `internal['internalStamp']` (~l.2292)**, where the rows answer is built (not in `app.py`). `internalReadAt` = the server UTC time taken **before** the overlay reads values; `internalColumnsStamp` = `internal_columns_stamp(pid, kind)`, also read before the overlay (council C2).

**`runtime._NO_PREWARM`:** add `|views/[^/]+/cell-locks(/renew|/release|/take-over)?`.

**`obs.py`:** `STREAM_ROUTES = frozenset({"/api/projects/{pid}/views/{view}/live"})`. `_finish` leaves these out of the histogram, hour buckets and slow counts, and adds `streams_closed` and `stream_seconds` counters instead.

**`main.py`:**
```python
class _Server(uvicorn.Server):
    def handle_exit(self, sig, frame):
        live.run_shutdown_hook()  # best effort: streams end with `bye` (random retry 1-8 s) before uvicorn waits on them
        super().handle_exit(sig, frame)

def main() -> None:
    settings = Settings.from_env()
    logfmt.configure(settings.log_format)
    config = uvicorn.Config("backend.app:create_app", **uvicorn_kwargs(settings))
    _Server(config).run()
```
Add `timeout_graceful_shutdown: 10` to `uvicorn_kwargs` as the backstop. This is a behavior change: today an in-flight request is waited for without limit at shutdown. The `bye{shutdown}` is best effort: whether App Service delivers SIGTERM to python and how long it waits before SIGKILL is not documented, so Task 9 checks it with `az webapp restart` and an attached `curl -N`, and the value is raised (up to 20) only if that check shows a longer grace (angle review O10). A view load cut by it is retried by the client ("Preparing …").

**`settings.py`:** `live_updates: bool` from `LIVE_UPDATES` (default `"1"`; `"0"` / `"false"` / `"off"` -> off).

**CORS:** no change. fetch sends `Authorization` and `Accept`, both already allowed or safelisted. `session` and `since` travel as query parameters; `session=` is redacted in the request and access logs (extend `RedactOAuthQuery`).

**`obs.SKIP_LOG_ROUTES`** += the renew route template (one per 7 s per editor; still logged when slow or failing; angle review O14).

- [ ] **Step 1: Failing tests** in `tests/test_app_live.py` (TestClient, fake store, MemoryListener):
  - Lock routes:
    - acquire ok;
    - 423 body has the name (never an email or oid) and `otherTab`;
    - renew ok / 410 with each reason;
    - release 204, also for an unknown lease;
    - take-over by PM ok, by Staff 403, own other tab by Staff ok, audit row written;
    - `not_in_view`, `column_archived`, `column_not_in_view`;
    - bad session 400.
  - Kind-aware targets (council C4):
    - `test_lock_save_and_event_on_submittal_view`: on a submittal view with a submittal NYA column, acquire 200, save with the lease 200, and a subscriber of that view gets the `cells` frame and then `unlock{saved}`; an RFI view's subscriber gets nothing.
    - `test_lock_rfi_id_on_submittal_column_refused`: acquire with an RFI id on a submittal column -> 404 (not found as a submittal), and no lock row is written.
    - `test_lock_column_kind_mismatch_refused`: an RFI column on a submittal view -> 409 `column_not_in_view`.
    - `test_check_cell_target_shared`: `put_value`, `detail_values` and acquire all call `_check_cell_target` (patched spy), so the checks can't drift.
  - Caches:
    - `test_lock_routes_never_prewarm`: the kick counter stays 0, and `_NO_PREWARM.match("views/x/cell-locks/renew")`.
    - `test_lock_routes_keep_generation`: `view_generation` and `internal_stamp` are equal around all four lock routes.
  - Writes:
    - `test_put_value_423_when_other_holds`
    - `test_put_value_with_lease_releases_and_emits_unlock_saved`
    - `test_put_value_lockless_ok_when_free`
    - `test_live_off_ignores_locks`
  - Stream (use `client.stream("GET", ...)`, patch `STREAM_MAX_SECONDS` and the intervals small, always close):
    - `test_stream_hello_then_snapshot`
    - `test_stream_frames_arrive_before_end`: reads `hello` while the stream is open, so no middleware buffers it.
    - `test_stream_catchup_since`, `test_stream_too_old_resync`, `test_stream_filters_unlisted_columns`
    - `test_stream_not_gzipped`: with `Accept-Encoding: gzip`, no `content-encoding` and `content-type` starts with `text/event-stream`.
    - `test_stream_bye_on_access_loss`: remove the member; recheck patched to 0.1 s.
    - `test_stream_bye_max_age` (max age patched; also: the max age is random within 480-720 s and capped by `user.exp`)
    - `test_stream_ends_at_token_expiry`: a user whose `exp` is 1 s away gets `bye{max_age}` within 2 s.
    - `test_stream_unauthenticated_401_before_live_off`: no token with `LIVE_UPDATES=0` -> 401, not 503.
    - `test_stream_bye_when_view_made_private`: the owner makes a shared view private -> another user's open stream on it gets `bye{view_gone}` at once (well before the 60 s recheck).
    - `test_stream_bye_when_view_deleted`.
    - `test_stream_filter_shrinks_when_column_removed_from_view`: a view PUT dropping an NYA column -> a `columns` frame without it, and its later values are not sent.
    - `test_cell_locks_get_private_view_404`.
    - `test_lock_body_oversize_ids_refused`: a 65-character `itemId` or a bad `columnId` -> a 4xx validation error, no 500, nothing written.
    - `test_session_redacted_in_request_log`.
    - `test_renew_route_not_logged_when_fast`.
    - Refusals are real statuses with JSON bodies, never a 200 with a broken stream (council C1): `test_stream_live_off_503`, `test_stream_busy_503`, `test_stream_cap_429`, `test_stream_view_not_visible_404`, `test_stream_bad_session_400`. Each asserts the status, `content-type: application/json` and the body (`{"error": ...}`), and that the answer is not `text/event-stream`.
    - `test_stream_unsubscribe_deterministic`: 20 quick connect / abort cycles (open with `client.stream`, read `hello`, close) leave `hub.stats().subscribers == 0` right after the last close (no `gc.collect()`), and after 8 aborted connects of one user a 9th is 200, not 429.
    - `test_stream_same_session_view_replaces`: a second stream with the same session and view while the first is still open -> the first ends with `bye{replaced}`, the second is 200.
    - `test_columns_event_refreshes_filter`: a new column added to the view starts delivering.
    - `test_view_put_listing_project_column_starts_delivery` (council C2): a view PUT that lists an existing project-scope NYA column -> the open stream of that view gets `columns{columns}` with the column, and a later value write to it reaches the stream (well before `max_age`).
    - `test_catchup_sends_columns_after_gap` (council C2): close a stream, rename or archive a column, reconnect with `since` -> `hello.columnsStamp` differs from the old one and a `columns` frame follows the catch-up.
    - `test_hello_coverage_fields`: `hello` has `columns`, `columnsStamp`, and `coveredFrom` = `since` (null with no `since` or `too_old`).
    - `test_access_recheck_recomputes_columns`: a column that leaves the view between rechecks drops out of `sub.columns` at the next recheck, and a `columns` frame is sent.
  - `test_rows_answer_has_internalReadAt_and_columnsStamp` (the `views.py` answer).
  - `tests/test_obs.py`: `test_stream_route_not_in_latency`.
  - main: `test_server_subclass_runs_shutdown_hook`, `test_uvicorn_kwargs_graceful_timeout` (10).
  - app: `test_live_off_builds_no_listener_or_pool`; `test_lifespan_stops_live_before_pools`.
- [ ] **Step 2:** run -> fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4:** `poetry run pytest -n auto -q`. PG variants of touched test files (local DB, no `-n`).
- [ ] **Step 5: Manual smoke (local, dev auth):**
  - `poetry run python -m backend.main`, then `curl -N "http://localhost:8000/api/projects/<pid>/views/<view>/live?session=abcdefghijklmnop0001"`.
  - `hello` arrives at once and `: ping` every 15 s.
  - A `PUT internal-values` from a second shell shows a `cells` frame within 1 s.
  - Ctrl+C on the server: the curl output ends with `event: bye` and the server exits in under 3 s.
- [ ] **Step 6: Commit** `feat(live): lock routes, SSE stream, lock-aware value writes`.

**What can go wrong:**
- (0) A `StreamingResponse` whose generator raises after the first byte. Mitigation: `gen` raises no refusal on purpose; every refusal is in the dependency (council C1).
- (a) Every reconnect runs the sync `project_access` dependency in the threadpool. That is one quick call; the random 8-12 min max age keeps reconnects rare (about 0.1/min per open tab) and spread out.
- (b) `RequestLogMiddleware` / `PrewarmOnWrite` wrap `send`. Both pass messages through unchanged (`test_stream_frames_arrive_before_end`).
- (c) A TestClient stream hangs a test. Mitigation: small patched limits, always `with client.stream(...)`, and `pytest-timeout` markers on stream tests.
- (d) Lock routes add latency to editing. The client opens the editor optimistically (Task 6) and never waits on acquire to show it.
- (e) Clients of the old frontend send no `session`/`lease`. They are accepted while no lock is live.
- (f) The 10 s shutdown limit cuts a long request during a deploy. The client already retries view loads ("Preparing …"), and syncs run on daemon threads, which are unaffected (they are fenced by locks and resumable).

**Acceptance:** all tests green. The smoke check passes. The obs metrics exclude streams.

**Build notes (Task 4, 2026-12-06):**
- `_check_cell_target(store, ctx, saved, column_id, item_id) -> (column, item number)` takes the
  already visible view (`_visible_view` stays the 404 before it); `column_id=None` is the detail
  panel (item checks only). Refusals raise `CellTargetRefused(code, status)`, mapped by one
  handler. `put_value` now validates the value after the target checks (an invalid value on an
  item the view does not list answers 409 `not_in_view`, not 400); its existing tests are
  unchanged and green. `_audit_target` builds the value-write and take-over audit detail (view
  names only for shared views).
- Lock bodies take `session` as a plain string and answer 400 `bad_session` when it is not
  16-64 of `[A-Za-z0-9_-]` (the REST table's 400); `ValueBody.session` does the same. Ids keep
  `ValueBody`'s rules (422 on an oversize `itemId` or a bad `columnId`).
- The renew 410 `reason` is read after the refused renew: no live row -> `expired`; the same
  lease + holder -> `max_hold`; any other live row -> `taken_over` with its holder's name.
- `app.state.live` is a disabled `LiveHub(None, enabled=False)` from `create_app` until the
  lifespan starts the real one, so the stream answers 503 `live_off` without a lifespan
  (route tests) and with `LIVE_UPDATES=0`. With an injected store the lifespan feeds the hub
  from the store's `add_live_listener` (`MemoryListener`).
- `PgListener` runs with `pass_seconds=2` (`app.LIVE_LISTENER_PASS_SECONDS`): a shutdown waits
  for the end of the current pass; with the default 5 s the local smoke took 3.7 s to exit,
  with 2 s 0.6 s. The keepalive `SELECT 1` runs every 2 s per instance.
- `User.exp` is not part of a user's equality (`field(compare=False)`).
- `obs`: `SKIP_LOG_ROUTES` routes are now logged for any status >= 400 (before: >= 500), so a
  410 renew shows; stream ends are counted in `metrics()["streams"]`
  (`closed`, `seconds`, `errors`).
- `main`: uvicorn re-raises the captured signal after a graceful shutdown, so on Windows a
  CTRL_BREAK exit has code 3 (smoke only; App Service sends SIGTERM).
- The RFI golden file (`tests/golden/rfi_routes.json`) gained `internalReadAt` and
  `internalColumnsStamp` on the rows answers with NYA fields (regenerated on purpose).
- Smoke (local, dev auth, `cadocmgr_test_lock_perf`, a copy of `cadocmgr_dev`): `hello` at once,
  `: ping` every 15 s, a `PUT internal-values` -> `cells` within 0.1 s, acquire -> `lock`,
  save with the lease -> `cells` then `unlock{saved, version}`; CTRL_BREAK (Windows'
  SIGTERM) -> `event: bye` (`shutdown`, random retry) and exit in 0.6 s.
- Open: a take-over by Staff ("Edit here") checks the holder on a read before the store's
  take-over transaction; a lock that changes hands in between (to another person) would be
  taken by Staff. The store has no "expected holder" argument (hot file, Task 2).

---

### Task 5: Client data layer (`liveStream.js`, `cellLocks.js`, api, reducer)

**Files:**
- Create: `frontend/src/lib/liveStream.js`, `frontend/src/lib/cellLocks.js`, `frontend/src/lib/__tests__/liveStream.test.js`, `frontend/src/lib/__tests__/cellLocks.test.js`, `frontend/src/lib/__tests__/viewState.live.test.js`.
- Modify: `frontend/src/lib/api.js`, `frontend/src/lib/viewState.js`, `frontend/src/lib/internalEditing.js`, `frontend/src/lib/__tests__/api.test.js`.

**`liveStream.js`: `openLiveStream({ url, getToken, onEvent, onStatus, since, signal })` returns `{ close }`.**

Connecting:
- Call `fetch(url + "&since=" + cursor, { headers: { Authorization: "Bearer " + token, Accept: "text/event-stream" }, signal, cache: "no-store" })`. The token is fetched fresh for every attempt through the app's `getToken` (MSAL `acquireTokenSilent`).
- No token ever goes in the URL.

Responses:
| Answer | Action |
|---|---|
| 401 | Get a new token once, then back off. |
| 403, or 404 with the app's error body (`{"error": ...}`: view not visible) | Status `"stopped"`. No retry. |
| 404 with FastAPI's default body (`{"detail":"Not Found"}`: the route doesn't exist, i.e. an older API during a deploy) | Status `"off"`, silent. Retry after 10 min (council C6). |
| 400 `bad_session` | New session id (Task 6), then back off. |
| 503 `live_off` | Status `"off"`. Retry after 10 min. |
| 503 `live_busy`, 429, other 5xx, network error | Back off: 1, 2, 4, 8, 16, 30 s with ±30% jitter. The backoff resets after 60 s of a healthy stream. |

Parsing (HTML SSE rules):
- Use `TextDecoder("utf-8")` with `{ stream: true }` over `res.body.getReader()`.
- Split lines on CRLF, LF or CR, and handle a CR at a chunk boundary.
- `data:` lines are joined with `\n`. `event:` sets the name, `retry:` sets the delay, lines starting with `:` are comments.
- Strip a leading BOM. An empty line dispatches the event.

Health and cursor:
- A watchdog aborts and reconnects after 60 s without any bytes (pings come every 15 s).
- An abrupt EOF or connection reset is handled exactly like a `bye` (back off with jitter, then reconnect with the cursor): the server's `bye{shutdown}` is best effort (angle review O10).
- The cursor is the last of `hello.now`, `cells.until` and `tick.now`. These are server strings, never compared with the browser clock.

Visibility:
- When `document.hidden` stays true for 60 s, close the stream (status `"hidden"`).
- On `visibilitychange` to visible, reconnect with the cursor.

Statuses: `connecting | live | reconnecting | hidden | off | stopped` (`hidden` replaces the earlier `paused`, so the internal name never collides with shown words; angle review U13).

**`cellLocks.js`:**
- Words (see the UI/UX pass).
- `cellKey(itemId, key)`.
- `locksReducer(state, action)` for `snapshot | lock | unlock | prune`. `expiresAt = receivedAt + ttlMs`. An `unlock` removes the row only if its `lockId` matches the stored one (an older unlock never removes a newer lock). `snapshot` (from `hello` and the `locks` event) replaces the state.
- `lockFor(locks, itemId, key, now)`: null when there is no lock or it has expired.
- `idlePhase(lastInputAt, now)`: `"active"` under 10 s, `"warning"` from 10 to 30 s (the countdown shows 20 s), `"expired"` from 30 s (WCAG 2.2.1; angle review U4).

**`api.js`:**
- `acquireCellLock(api, viewId, { itemId, columnId, session }, { timeoutMs: 4000 })`, `renewCellLock`, `releaseCellLock(..., { keepalive: true })`, `takeOverCellLock`, `cellLocks(api, viewId)`, `liveUrl(viewId, session)`.
- `setInternalValue` passes `lease` and `session` when given.
- A typed `LockedError` for 423 (`body.name`, `body.ttlMs`, `body.otherTab`).
- `classifySaveError` gains `kind: "locked"` with its words.
- Release with `keepalive: true` must work on `pagehide`. `withDeadline` must not abort it, so add a `{ fireAndForget: true }` option that skips the timeout race. MSAL `acquireTokenSilent` is async and can't run inside `pagehide`, so the api keeps the last token it used in memory and the release sends that one (angle review O17). The release is best effort; the 20 s TTL plus the session sweep are the guarantee.

**`viewState.js` new actions:**
- `live/cell {itemId, key, value, version, updatedAt, updatedBy, trunc}`:
  - Applies only if `version > (row._internal?.[key] ?? 0)`.
  - Then: `patchInternal`, add or remove `key` in `_internalTrunc`, update `lastChange[k]`, and set `flash[k] = Date.now()`.
  - **Pending edits are untouched.** A cell with a `saving` / `failed` / `conflict` edit keeps showing "mine" (`rowsWithEdits`). Its base data now holds theirs, so a later conflict compares correctly.
- **Live cells during a rows load (angle review R4):** while a load is in flight (`load/start` .. `load/done`), `live/cell` payloads are applied to the current data **and** kept in `liveBuffer`. `load/done` re-applies every buffered cell whose `version > row._internal[key]` in the new data, then clears the buffer, so a value that arrived during the load is never lost to an older snapshot. The `resync` and `columns` reload paths use the same buffer.
- `live/stamp {stamp}`: sets `data.internalStamp` with no reload. Dispatched only under the adoption rule of Task 6 (council C2).
- `internal/held {rfiId, key, value, reason: "locked" | "taken_over" | "gone", by, byYou}` (`gone`: the acquire found the item or column gone / off the view; council C6): an edit with status `"held"`. It renders like `failed` (Retry), with the reason's words.
- **`internalEditing.openProblems` counts `held`** (with `failed` and `conflict`), so `UnsavedChip`, `guardLeave` (view / group switch) and `beforeExport` see held text, and `held` joins the `failed` subset where Retry applies; `retryKey` (Enter/F2 retries) covers `held` too (angle review U5, loud failures).
- `flash/expire {k}`.
- `load/start` with a changed view clears `flash`.

- [ ] **Step 1: Failing tests** (vitest).
  - liveStream:
    - multi-line `data`, event names, comments;
    - CRLF, and a chunk boundary inside a line and inside a CRLF;
    - BOM;
    - backoff sequence with fake timers;
    - cursor advance;
    - a 401 gets a new token once;
    - 404 with `{"error":"not_found"}` stops; 404 with `{"detail":"Not Found"}` -> `off` (council C6);
    - `live_off` -> `off`;
    - the watchdog reconnects after 60 s of silence;
    - hidden 60 s -> `hidden`, then visible -> reconnect with `since`;
    - an abort through `signal` closes and never reconnects.
  - cellLocks:
    - snapshot, lock, unlock, prune;
    - an `unlock` with another lease keeps the lock;
    - TTL expiry;
    - `idlePhase` at 9.9, 10, 29.9 and 30 s;
    - an `unlock` with an older `lockId` keeps the newer lock; a `snapshot` replaces all.
  - viewState.live:
    - a newer version applies, an equal or older one is ignored;
    - the trunc flag toggles;
    - a pending `saving` edit survives a `live/cell`;
    - `live/stamp` doesn't reload;
    - `internal/held`;
    - cell during load survives `load/done` (a buffered newer version is re-applied; an older one is not);
    - `openProblems` counts a held edit, and `LeaveEditsDialog` lists it.
  - liveStream: an abrupt EOF -> back off and reconnect with the cursor (like `bye`).
  - api:
    - lock calls send the right body;
    - release uses `keepalive` and the cached token (no `getToken` call);
    - 423 -> `LockedError`.
- [ ] **Step 2:** `cd frontend && npx vitest run src/lib/__tests__/liveStream.test.js src/lib/__tests__/cellLocks.test.js src/lib/__tests__/viewState.live.test.js src/lib/__tests__/api.test.js` -> fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4:** `npm test && npm run lint`.
- [ ] **Step 5: Commit** `feat(live): client stream reader, lock state, live reducer actions`.

**What can go wrong:**
- (a) A huge `cells` catch-up frame (up to 2000 Notes previews, about 500 KB) janks the page. Mitigation: one dispatch applies the whole batch in one reducer pass, and `CATCHUP_MAX_CELLS` caps it.
- (b) Reconnect storms after a deploy. Mitigation: jitter, the server's `bye{shutdown}` sets a random 1-8 s `retry`, stream max ages are random (8-12 min), and a `resync` reload waits a random 0-10 s.
- (c) A third-party SSE client would be one more dependency (`@microsoft/fetch-event-source` has had no release since 2021). Mitigation: our own reader of about 150 lines with full tests.

**Build notes (Task 5, as built; Task 6 uses these names):**
- The reducer has no `load/done`: loads end with `load/success` / `load/failure`. `load/start` sets `inFlight = reqId`; `live/cell` / `live/cells {cells, at, view?}` apply at once and, while `inFlight` is set, are also kept in `liveBuffer`; `load/success` re-applies the buffer by version, both clear it. `live/cells` is the batch form (one pass over the buckets).
- `LockedError` carries the holder as `err.holder` (`err.name` is the error class's own field) plus `ttlMs`, `otherTab`; `err.body.name` is kept.
- `liveUrl(api, viewId, session)` takes the project api (absolute URL through the new `api.url(path)`); scoped apis also gain `getToken` (remembers the last token) and `postNoContent`.
- `releaseCellLock` is always keepalive + no deadline (`fireAndForget`) + the cached token (`cachedToken`), resolves `true`/`false` and never throws.
- `openLiveStream` also takes `onBadSession()`, `url` as a function (read per attempt), and test seams `fetchImpl`, `doc`, `random`, `now`; it returns `{close, setCursor, cursor}`. After a 401 it calls `getToken({ forceRefresh: true })` once: the app's `getToken` ignores the argument today, so Task 6 should pass it to MSAL `acquireTokenSilent`.
- `lockAnswerKind(status, body)` (Task 6's helper) is in `cellLocks.js` already, with its tests.
- `isRetryable(status)` (failed | held) and `leavePending(problems, target)` in `internalEditing.js`; `UnsavedChip` Retry all, `retryKey` (Enter/F2), `MainPage` leave prompt + its Retry use them. The cell and panel rendering of `held` stays for Task 7.

---

### Task 6: Hooks — live view and the cell lock lifecycle

**Files:**
- Create: `frontend/src/hooks/useLiveView.js`, `frontend/src/hooks/useCellLock.js`, `frontend/src/hooks/__tests__/useLiveView.test.js`, `frontend/src/hooks/__tests__/useCellLock.test.js`.
- Modify: `frontend/src/hooks/useView.js`.

**`useLiveView({ api, getToken, projectId, viewId, session, dispatch, readAt, onColumns, onResync })`:**
- One stream per (tab session, project, view). The table and the detail panel of the tab share it (the panel reads `locks` and live values through this hook, never a second connection; angle reviews O5b, R14). It reopens when the view changes and closes on unmount.
- The **first** connect always sends `since = internalReadAt` of the loaded rows (never no `since`), so writes between the rows read and the subscribe are replayed (council C2).
- `cells` -> `dispatch({ type: "live/cells", cells })`, which applies `live/cell` for each.
- Keeps `locks` with `locksReducer` and prunes every 2 s.
- Keeps `covered = { columns: Set(hello.columns), columnsStamp: hello.columnsStamp }`, replaced by every `columns` frame.
- `locks` -> `locksReducer` snapshot (replaces the lock state).
- `columns` -> `onColumns()`, debounced 2 s: reload the column list, then a quiet rows reload.
- `resync` -> `onResync()` after a random 0-10 s delay (spreads a reload wave; angle review O4): `fetchView(args, { silent: true })`. The new `internalReadAt` becomes the cursor.
- Returns `{ status, locks, coveredSince, covered }`. `coveredSince` is the `internalReadAt` of the loaded data, as long as the stream has been `live` with no gap since that time **and** the connect that started the run had `hello.coveredFrom` set and `<=` that `internalReadAt`. Any reconnect whose `hello.coveredFrom` is null, any `resync`, any `columns` frame, or a status other than `live` clears it until the next load or catch-up.

**`useView.js`:**
- In the refresh path, when `internalStamp` moved, adopt the new stamp with no reload (`dispatch({ type: "live/stamp", stamp })`) **only if all** of these hold (council C2):
  - `live.coveredSince` covers the loaded data;
  - `live.covered.columnsStamp === data.internalColumnsStamp` (no column was renamed, re-optioned, archived, restored or added since the rows were read; the refresh answer's own columns stamp, when it carries one, must equal it too);
  - every `nya:` key on screen (the view's listed NYA columns) is in `live.covered.columns`.
  Otherwise behave as today (quiet reload).
- Rows loads keep `data.internalReadAt` and `data.internalColumnsStamp`.
- `setInternal` accepts `{ lease, session }` and passes them on.
- On `LockedError` -> `internal/held` (reason `locked`, `by` = name) plus a toast.

**`useCellLock({ api, viewId, session, onHeld, onLost, toast })`** handles at most one editor per session:

`begin({ row, column, readEditorValue, cancelEditor, commitEditor, editorEl })` is called from `onCellEditingStarted` and when a detail-panel field's draft first becomes dirty (not on focus; Task 7).
- Sets state `acquiring` and calls `acquireCellLock` with a 4 s timeout. **The editor is already open; nothing waits on the call.**

Acquire outcomes (binding; council C6). "Unlocked mode" = the editor stays and the save goes without a lease (the CAS still guards it):

| Answer | Outcome | Shown |
|---|---|---|
| 200 | `held {lease}`. Start a heartbeat every 7 s and the idle timer. | nothing |
| 423 `locked` | `refused`. Read the typed value (`readEditorValue()`), then `cancelEditor()`. If the value differs from the original -> `onHeld(row, column, value, "locked", name)`, else only the toast. With `otherTab` the toast offers "Edit here". | refused toast |
| 429 `too_many_locks` | Unlocked mode (the CAS still guards the save). | the "couldn't reserve" toast (throttled) |
| 503 `{"error":"live_off"}` | Unlocked mode. No further acquire calls until the stream reports `live` again (`useLiveView` status), so the kill switch costs one call per tab. | **nothing** (Constraint 10) |
| 404 with FastAPI's default body `{"detail":"Not Found"}` (route missing: new frontend against the old API during a deploy) | Treated as `off`: unlocked mode, no further acquire calls until the stream reports `live` again. | **nothing** (Rollout step 2) |
| 404 or 409 with the app's error body (`{"error":"not_found" \| "not_in_view" \| "column_archived" \| ...}`), 403 `column_not_in_view` | The item or column is gone or not on this view: close the editor and keep the text (`onHeld(..., "gone")` when the text changed), the same words as phase 1's refused save. | phase-1 words |
| 400 `bad_session` | New session id, then one retry. | nothing |
| Other 5xx, network error, timeout | Unlocked mode. | "Couldn't reserve…" toast, at most once per 5 min |

The 404 split is by body shape only (`"error"` key vs `"detail"` key), never by URL or status text. A helper `lockAnswerKind(res, body)` in `cellLocks.js` returns `held | refused | off | gone | bad_session | unreserved`, tested on its own.

Saved-unlock guard (council C3): when an `unlock{reason:"saved", version}` arrives for a cell while `row._internal[key] < version`, the cell stays non-editable (shown as "Saving…" by the holder's name, not as free) until a `cells` frame or reload brings that version. After 5 s without it, `useLiveView` triggers one quiet rows reload and the guard clears.

Input tracking:
- Capture-phase `keydown` (any key, Shift and arrows included), `input`, `paste`, `compositionupdate`, `pointerdown`, `wheel` / `scroll` inside `editorEl` (`.ag-cell-edit-wrapper`, `.ag-popup-editor`, or the panel field) and `selectionchange` while the active element is inside it set `lastInputAt = now`. Reading a long note (scrolling, moving the caret) counts as activity (angle review U4).
- Heartbeats are sent only while `idlePhase !== "expired"`.

Heartbeat failures (angle review O8; a deploy means 30-120 s of API downtime on one B1 instance):
- network error, timeout or 5xx -> the editor stays open in unlocked mode; retry on the next tick (no toast; the stream's `LiveStatus` already says when live is down for long);
- `410 {reason:"expired"}` -> re-acquire quietly; 200 -> `held` again; only a **423** on that re-acquire counts as lost (`onLost`);
- `410 {reason:"taken_over"}` -> lost; `410 {reason:"max_hold"}` -> autosave as for idle.

Idle:
- At 10 s, `phase "warning"` (the countdown shows 20 s and counts down; announced at 20, 10 and 5 s).
- At 30 s, `commitEditor()`, then the polite status "Saved. Others can edit this cell now." ("Closed. Others can edit this cell now." when nothing changed). In the grid that is `api.stopEditing(false)` -> `onCellEditRequest` -> save with the lease -> the server releases the lock. If nothing changed, call `releaseCellLock`. The editor closes (Q1 default).

`end()` is called from `onCellEditingStopped`:
- If a save with the lease is underway (`savingWithLease` set by `handleEditRequest`), do nothing; the server releases the lock.
- Otherwise call `releaseCellLock`.
- Stop the timers.
- AG Grid's order of `cellEditingStopped` and `cellEditRequest` is not relied on: `end` defers one microtask before checking.

Losing the lock:
- Renew answers `410 taken_over` (or a 423 on the quiet re-acquire after `410 expired`), or an `unlock{reason:"taken_over"}` arrives with my `lockId` -> `onLost(name, byYou)`. Read the editor value, `cancelEditor()`, `onHeld(..., "taken_over", name, byYou)` if the text changed, and show a toast (`byYou`: "You continued in another tab…", never the user's own name; angle review U11).
- 410 with `max_hold` -> autosave as for idle. Reopening the editor starts a fresh acquire.

Retry of a `held` edit (angle review U12):
- While `lockFor` still shows someone else's lock on that cell, Retry makes no request and shows the locked toast.
- When the `unlock` for that cell arrives, the cell line changes to "Maria Lopez finished. Retry or Review". Retry then saves with the old `expectedVersion`; if the holder saved meanwhile, that is the existing 409 conflict review.

Leaving:
- `pagehide` -> `releaseCellLock(..., { keepalive: true })` with the cached token, best effort. (`MainPage` already registers `beforeunload` while editing, l.222; this hook adds none.)
- `pageshow` with `event.persisted` (back-forward cache restore) and an editor still open -> re-acquire for it; on any refusal, unlocked mode (423: the refused path) (angle review U16).

Session id: `crypto.randomUUID().replaceAll("-", "")` per tab, kept in `sessionStorage` under `nya.editSession`. A reload keeps it, so the tab still owns its lock. A duplicated tab copies `sessionStorage`, so on first load a tab also checks a `BroadcastChannel("nya-edit-session")` ping. If another live tab answers with the same id, it makes a new one.

- [ ] **Step 1: Failing tests** (fake timers, mocked api):
  - acquire, then heartbeats every 7 s;
  - refused -> cancel, with the typed text held;
  - idle: warning at 10 s, commit at 30 s; any key (Shift, arrows), `selectionchange` and scroll inside the editor reset the idle timer;
  - heartbeat 503 x3 -> editor stays open (unlocked), no toast; `410 expired` -> silent re-acquire; `410 expired` then 423 -> lost (angle review O8);
  - 429 `too_many_locks` -> unlocked mode;
  - `pageshow` persisted -> re-acquire;
  - Retry on a held edit while the cell is locked -> no request; after the unlock -> request with the old `expectedVersion`;
  - a taken-over `unlock` with `byYou` -> the own-tab words;
  - `resync` reload waits 0-10 s; `columns` reloads debounce to one;
  - a save with the lease -> no release call; Esc -> release;
  - renew `410 taken_over` -> lost; a taken-over `unlock` with my `lockId` -> lost, with the name;
  - network error -> unlocked mode with a single toast;
  - `live_off` 503 -> unlocked mode, **no toast**, and no second acquire until the stream is `live` (council C6);
  - route-missing 404 (`{"detail":"Not Found"}`) -> unlocked mode, no toast, editor stays open (council C6);
  - `not_in_view` 409 / app 404 -> editor closed, typed text held (council C6);
  - an `unlock{saved, version}` before the `cells` frame keeps the cell non-editable until the version arrives; 5 s without it -> one quiet reload (council C3);
  - `pagehide` -> keepalive release;
  - a second `begin` releases the first lock;
  - `end` before and after `cellEditRequest` (both orders);
  - the stamp is adopted when covered and reloaded when not;
  - not adopted (reload instead) when `columnsStamp` changed during a gap, when a `nya:` key on screen isn't in `covered.columns`, or when the first connect's `hello.coveredFrom` is null (council C2);
  - the first connect sends `since = internalReadAt`;
  - `resync` -> a silent reload;
  - a duplicated session id is replaced.
- [ ] **Step 2:** run -> fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4:** `npm test && npm run lint`.
- [ ] **Step 5: Commit** `feat(live): live view and cell lock hooks`.

**What can go wrong:**
- (a) Background-tab timer throttling stops heartbeats. The lease then expires after 20 s and others may edit. That fits "pause means the lock is open". The later save meets the CAS / 423 path with the text kept.
- (b) The editor element isn't found for the input listeners (a custom editor added later). Mitigation: fall back to listening on `document` while editing, filtered by `activeElement` inside the grid. A test covers this.
- (c) A fast reopen double-acquires. Same-session re-acquire is idempotent on the server.

**Build notes (Task 6, as built; Task 7 wires these names in `MainPage`):**
- `useView` returns `dispatch`, `readAt` (= `data.internalReadAt`), `setLiveCoverage({coveredSince, covered})` (kept in a ref, read at refresh time; adoption via the exported `liveCovers`), `reloadQuietly()`, `holdInternal(row, column, value, reason, by, byYou)`; `setInternal(..., {lease, session})`; a 423 save becomes `internal/held` (reason `locked`) + the refused toast.
- `useLiveView({api, projectId, viewId: v.view, session, dispatch, readAt, data, onColumns, onResync, onReload, onUnlock, onBadSession})` -> `{status, statusAt, locks, coveredSince, covered}`. No `readAt` (view without NYA columns) = no stream, status `idle`. The stream stays open across a group switch of the same view. The saved-unlock guard is a lock entry `{saving: true, version, name}` in `locks` (render "X is saving"); none for the tab's own lock.
- `useEditSession()` -> `[session, renew]` (in `useCellLock.js`); pass `renew` as both `onBadSession` (useLiveView) and `renewSession` (useCellLock).
- `useCellLock({api, viewId, session, renewSession, liveStatus, locks, onHeld, onLost, onAnnounce, onEditHere, toast, kind})` -> `{begin, end, saveOptions(itemId, columnId), handleUnlock, retryAllowed(itemId, key), editing}`. The grid's edit request must call `saveOptions` and pass its result to `setInternal`; useLiveView's `onUnlock` -> `handleUnlock`; Retry of a `held` edit goes through `retryAllowed` first. `onAnnounce` carries the countdown (20 / 10 / 5 s) and idle-save words for the `sr-only` status span. New word `OTHER_TAB_TOAST` ("You're editing this cell in another tab.", with the "Edit here" action through `onEditHere`).
- `App.jsx` `getToken({forceRefresh})` passes it to MSAL `acquireTokenSilent` (the stream's 401 path).

---

### Task 7: UI — locked cells, idle countdown, take over, live flash, status (impeccable + taste)

**Files:**
- Create: `frontend/src/components/internal/LockChip.jsx`, `frontend/src/components/internal/TakeOverDialog.jsx`, `frontend/src/components/internal/IdleCountdown.jsx`, `frontend/src/components/LiveStatus.jsx`, `frontend/src/components/internal/__tests__/LockChip.test.jsx`, `frontend/src/components/internal/__tests__/IdleCountdown.test.jsx`, `frontend/src/components/__tests__/LiveStatus.test.jsx`.
- Modify: `RFITable.jsx`, `internal/internalColumnDef.js`, `internal/InternalCell.jsx`, `internal/InternalFields.jsx`, `pages/MainPage.jsx`, `lib/internalEditing.js` (words), `index.css` (flash and lock tints).

- [ ] **Step 0:** invoke the `impeccable` skill to critique and polish the states below, and the `taste` skill on the finished diff. Put their findings in the commit body.

**Grid:**
- The grid context gets `locks`, `session`, `canTakeOver` (`edit_settings`), `flash` and `cellLock`.
- `internalEditable(p)` and `cutEditable(p)` return false when `lockFor(...)` is someone else's lock (not `you`).
- **Locked-cell keys (angle reviews U1, U2):** the first branch of `handleCellKeyDown` (RFITable ~l.411): when the cell is an NYA cell, `context.canEditInternal` is true and `lockFor(...)` is someone else's lock, then Enter, F2, Backspace, Delete and printable keys get `e.preventDefault()` and the locked toast (at most once per cell every 5 s), and the handler returns; it never calls `openRow`. Users who can't edit keep today's behavior (Enter opens the RFI). `onCellKeyDown` is wired even when `onOpenRfi` is absent. `onCellDoubleClicked` on a locked cell shows the same toast.
- **Keyboard take-over:** `suppressKeyboardEvent` (next to `retryKey`) makes Enter or F2 on someone else's locked cell open the take-over dialog when `canTakeOver`, or run "Edit here" directly for the user's own other tab. The chip's tooltip and `sr-only` text say "Press Enter to take over" / "Press Enter to edit here". There is no menu inside the cell (AG Grid focuses the cell, not elements inside a cell renderer).
- `onCellEditingStarted` -> `cellLock.begin(...)`. `onCellEditingStopped` -> `cellLock.end()`. `handleEditRequest` passes the lease and sets `savingWithLease`.
- When `locks` or `flash` change, call `gridApi.refreshCells({ rowNodes, columns, force: true })` for the changed cells only, found with `getRowNode(id)`. Never refresh the whole grid. The existing `lastChange` effect (RFITable ~l.363-369, which today refreshes whole NYA columns) is narrowed to the changed rows and columns in the same way (angle review U8).
- **Focus and the editor follow the RFI, not the row index (angle review U7):** before a live update changes `rowData`, remember the focused cell's row id + column and any open editor's row id. After the model update (sort / filter may move or drop the row), if the focused row moved, `setFocusedCell(rowIndexOf(getRowNode(id)), colId)`; an open editor whose row moved is re-anchored the same way (or, if AG Grid cannot keep it, its text is read and the editor reopened on that row with the text). A live value for another cell of the row being edited keeps the editor and its text. Decide between `rowData` replacement and `applyTransaction` with this test in hand.
- One always-mounted `sr-only` `role="status"` span in RFITable carries the focused-cell change line ("<column name> changed by Maria Lopez"); the locked-key message goes through the toast only (the `Toaster` is already `aria-live="polite"`, so no second announcement; angle review U10).
- A lock that arrives for a cell whose editor is open in **this** tab without a lease (unlocked mode, someone else's lock) leaves the editor alone. The save then gets 423 and the text is held.

**`InternalCell`:**
- A locked cell shows its value plus a `LockChip` line **in normal flow**, like the existing "Saving…" / "Not saved" lines (rows are `autoHeight` with 8px padding, so an absolutely positioned line would cover the clamped text; angle review U9): a `Lock` icon and "Maria Lopez is editing" (`text-xs`, slate-700 on amber-50, the name truncated, `title` = the long text, plus an `sr-only` full sentence with the keyboard hint). The row grows once; impeccable judges the jump. The cell element gets `aria-readonly="true"`. A mouse-only button in the chip (take over / "Edit here") stops propagation like Retry.
- My other tab: "Editing in your other tab".
- Updated mark (angle review U8): a contrasting static mark on the cell (`cellClass`, not the inner div): a 2px inset amber-400 ring for 1.5 s, which then fades. With `prefers-reduced-motion`, the ring shows for 1.5 s with no transition (reduced motion means no animation, not no highlight). The remaining time is computed from `flash[k]` at render, so a re-created renderer never restarts the fade. NYA cells' own `rgb(240 248 255 / .85)` background (index.css l.46) is why a sky tint would be invisible.
- The `held` status shows "Not saved" + Retry, using the reason's words.

**Holder:**
- `IdleCountdown` uses one placement for every editor type: a portal anchored under `.ag-popup-editor` or `.ag-cell-edit-wrapper` (Notes use AG Grid's `agLargeTextCellEditor`, which has no footer slot; angle review U15). Check that it doesn't cover the next row's focused cell.
- It shows only during `warning` (10-30 s idle): "Saving in 20 s. Press any key to keep editing." and counts down.
- `aria-live="polite"` announces at 20, 10 and 5 s only. When the idle autosave closes the editor, the RFITable status span says "Saved. Others can edit this cell now."

**Take-over:**
- Reached by Enter / F2 on the locked cell (keyboard, above) or the chip's mouse button: "Take over editing" (for `edit_settings`) or "Edit here" (own other tab, no dialog).
- "Take over editing" opens `TakeOverDialog`, built from the existing `components/ui/dialog.jsx` with `DialogContent role="alertdialog"` (as `SyncStatus.jsx` l.56; no new component or npm dependency): title "Take over from Maria Lopez?", body "Their text that isn't saved stays with them and they'll see that you took over.", buttons "Take over" / "Cancel".
- Focus return (angle review U3): the trigger is gone by the time the dialog closes (lock events re-render the cell), so `onCloseAutoFocus` calls `e.preventDefault()` and then `gridApi.setFocusedCell(rowIndexOf(getRowNode(itemId)), colId)`, with the row index looked up by id at close time. On success it calls `startEditingCell` on that cell instead.

**Detail panel (`InternalFields`; angle review U6).** `FieldRow` shows an always-open input with a Save button and has no edit start / stop moment, so:
- acquire the lock (`useCellLock.begin`) when the draft first becomes dirty, never on focus (tabbing through fields must not lock cells);
- release on Save (the save carries the lease), on revert to clean, and on blur while clean; the idle timeout submits the form;
- a live value is applied to `fetched` only while the field is clean (`!dirty`); while dirty, the draft is kept (the `useEffect(() => setDraft(...), [type, shown])` at ~l.61 must not overwrite a dirty draft) and the field says "Changed by Maria Lopez. Your text is kept", which leads into the existing conflict UI on save;
- someone else's lock -> `readOnly` plus `aria-describedby` pointing at the chip line under the label, never `disabled` (focus and the reason stay reachable), and never on a dirty field;
- a `trunc` Notes event re-reads the full value from `internal-values` (the panel already has Retry for that read);
- `held` (both reasons) renders with Retry, Keep theirs and Copy my text;
- take-over from the chip line's button (the panel is not a grid, so a normal focusable button works).

**`LiveStatus`** sits next to `SyncStatus` in `MainPage`:
| Status | Shows |
|---|---|
| `live` | A small dot + "Live". Tooltip: "Teammates' changes to NYA columns show here as they're saved". |
| `connecting` / `reconnecting`, under 60 s | Nothing new (no flicker). |
| `reconnecting`, over 60 s | Amber "Live updates are off for now. Reconnecting…". Tooltip: "Teammates' changes show when you refresh. Your edits still save." |
| `off` | Nothing (kill switch). |
| `stopped` | "Live updates stopped. Reload the page to resume." |
| `hidden` (hidden tab) | Nothing. |

Only the over-60 s and `stopped` texts sit in a `role="status"` live region; the "Live" dot is outside any live region, so reconnects are never announced (angle review U13).

- [ ] **Step 1: Failing tests:**
  - LockChip words and aria (normal-flow line, `sr-only` sentence with the keyboard hint);
  - a locked cell is not editable (`internalEditable` false), and a keydown on it shows the message;
  - Enter on a locked cell does not call `onOpenRfi` (and `onCellKeyDown` is wired without `onOpenRfi`);
  - Enter on a locked cell with `canTakeOver` opens the dialog; on the own other tab it runs "Edit here";
  - the take-over dialog words; focus returns to the cell by row id on Cancel, and the editor opens on Take over;
  - the countdown appears at 10 s idle showing 20 s, and announces at 20, 10 and 5 s; the autosave announces "Saved. Others can edit this cell now.";
  - the updated mark is present, then removed; with reduced motion it shows with no transition; a re-created renderer doesn't restart it;
  - with a sort on an NYA column, a live value that re-sorts another row keeps focus and an open editor on the same RFI; a live value for another cell of the row being edited keeps the editor text;
  - LiveStatus for each status (the "Live" dot not in a live region);
  - detail panel: focus alone doesn't lock; the first dirty change acquires; a locked field is `readOnly` with `aria-describedby`, never `disabled`; a live value doesn't replace a dirty draft and shows "Changed by …"; a held edit shows Retry / Keep theirs / Copy my text.
- [ ] **Step 2:** run -> fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4:** `npm test && npm run lint && npm run build`.
- [ ] **Step 5: Two-browser manual check (local).** Use two browser profiles signed in with two Entra test accounts against the local API (`.env.local`, `AUTH_MODE=entra`). Use two tabs of one account for the "other tab" path. The script is in `docs/runbooks/live-updates.md`. Record:
  - the time from the lock until the chip shows elsewhere (target under 1 s);
  - the time from saving until the value shows elsewhere (under 1 s);
  - the idle release at 30 s;
  - closing the tab while editing -> the cell frees within 20 s;
  - a take-over;
  - after a refused edit, the typed text is kept;
  - **accessibility (angle review U17):** one keyboard-only run and one NVDA or Narrator run: refusal on a locked cell, take-over by keyboard (Enter) with focus back on the cell, the countdown announcements at 20 / 10 / 5 s, the autosave announcement and the focused-cell change line.
- [ ] **Step 6: Commit** `feat(live): locked cells, idle countdown, take over, live status`.

**What can go wrong:**
- (a) Refreshing many cells per event causes grid churn. Mitigation: row- and column-scoped `refreshCells`; batched catch-up.
- (b) The chip line makes rows taller and the table jumps once. Accepted: an absolutely positioned chip can't fit the 8px padding and would cover the clamped text. The line is in normal flow like the existing state lines; impeccable judges the jump.
- (c) Color-only meaning. Mitigation: an icon plus words always.

**Build notes (Task 7, as built):**
- `MainPage` holds `useEditSession` + `useLiveView` + `useCellLock` and passes `locks`, `flash` (`useView` now returns `flash` and `expireFlash`), `edits`, `canTakeOver` (`edit_settings`), `cellLock`, `lockEditing`, `onTakeOver`, `takeOverRef`, `onFlashExpire`, `onReviewInternal`, `announcement` to `RFITable`, and `row` (the item's current view row), `lastChange`, `locks`, `cellLock`, `canTakeOver`, `onTakeOver`, `lockEditing` to `InternalFields`. `LiveStatus` sits before `SyncStatus`.
- Focus by RFI: AG Grid fires `cellFocused` asynchronously (after a re-sort), so the focused cell is read by row id in a `useLayoutEffect` on `data` / `flash` (before the grid applies the new rows) and put back in `onModelUpdated`, only when the user didn't move focus meanwhile and no editor is open. An open editor already stays on its row node (AG Grid), tested; no re-open needed. `rowData` replacement is kept (no `applyTransaction`).
- Take over / "Edit here": the table runs it (`runTakeOver`, exposed to the page through `takeOverRef` for the toast's "Edit here"); the taken cell is "claimed" for 5 s (`context.claimed`, a ref) so the editor can open before the stream's own `lock` event replaces the holder. A take-over 404 counts as success (nothing to take; the editor then reserves).
- The countdown is silent (`aria-hidden`); the 20 / 10 / 5 s and idle-save words go through the table's one `sr-only` `role="status"` span (`onAnnounce`), so they are said once.
- The updated mark ring is amber-500 (not 400): amber-400 is under 2:1 on the NYA tint.
- Panel: the draft keeps its base (`pinned`) from the first dirty change; a newer live value replaces a clean field only; a shortened Notes value is re-read quietly (no loading state).
- Not done here: Step 5 (two-browser / screen-reader manual check) needs two Entra test accounts; it moves to Task 9.

---

### Task 8: Ops, admin health, local refresh, docs

**Files:** `backend/app_admin.py` (+ `tests/test_app_admin.py`), `backend/local_db.py` (+ its test), `docs/runbooks/live-updates.md` (new), `CLAUDE.md`, `docs/TODO.md`.

- [x] Admin health gets `live`: `{enabled, listener: "listening"|"reconnecting"|"stopped", lastNotifyAgoS, subscribers, perProject: {pid: n}, events1h, resyncs1h, overflow1h, enrichFailures1h, locksActive, notifyQueueUsage}`. `locksActive` = `SELECT count(*) FROM cell_locks WHERE expires_at > now()`; `notifyQueueUsage` = `SELECT pg_notification_queue_usage()`, Pg only (None on the fake). Test with the fake store.
- [x] `local_db.py`: `DUMP_EXCLUDE_DATA = SCRUB_TABLES + ("cell_locks",)`, used by `dump_command` for `--exclude-table-data`, so lock rows (holder upns) never reach the dump file; `pg_dump` ignores a pattern that matches nothing (no `--strict-names`), so this is safe before live has migration 24 (angle review S6). After the restore and scrub, also run `DELETE FROM public.cell_locks` when `SELECT to_regclass('public.cell_locks')` is not null. Don't add it to `SCRUB_TABLES`: that list must exist in the live copy (asserted). Tests: `dump_command` contains `--exclude-table-data=public.cell_locks`; table present -> emptied; table absent -> no error.
- [x] `docs/runbooks/live-updates.md`:
  - what it does;
  - the kill switch `LIVE_UPDATES=0` (App Service setting, restart about 1 min; clients fall back silently);
  - a `curl -N` check with a bearer token (`az account get-access-token --resource <api audience>` or one taken from the browser);
  - reading admin health;
  - symptoms -> causes:
    - no `hello`: auth or CORS;
    - `hello` but no pings: buffering;
    - many resyncs: the listener is reconnecting, which means Postgres connectivity;
    - locks never clear: the sweep, the stream or the pagehide release.
  - Scale-out: the live feature needs no configuration for scale-out (ARR affinity isn't needed; each instance holds a 2-connection `live` pool + 1 listener connection, and stream caps are per instance). Scale-out itself is still blocked by the scheduler / prewarm note in `docs/deploy/azure.md` (~l.302) (angle review O16).
  - The `bye{shutdown}` behavior found by the Task 9 restart check, and the chosen `timeout_graceful_shutdown`.
  - The two-browser test script.
- [x] `CLAUDE.md`:
  - the env var `LIVE_UPDATES`;
  - architecture lines for `live.py`, `app_live.py` and `cell_locks.py` (migration 24);
  - a "Key Concepts" paragraph "NYA cell locks + live updates": lease 20 s, heartbeat 7 s, idle 30 s autosave (countdown from 10 s), the save releases, Admin/PM take over, values reach other tables over SSE as an overlay (not a view input), the `live` pool, the kill switch.
- [x] `docs/TODO.md`: the item, plus the open questions under "For Monday".
- [x] Commit `docs(live): runbook, admin health, local refresh, CLAUDE.md`.

**Build notes (Task 8, as built):**
- Admin health `live` is built by `app_admin.live_health(app)`; the lock count and the NOTIFY queue come from one new
  store read, `Store.cell_lock_health()` (firm-wide; generation-neutral; contract-tested on both stores). A failing
  read leaves `locksActive` / `notifyQueueUsage` null (logged). `HubStats` gained `per_project`; `MemoryListener`
  now stamps `lastNotifyAt` (hub clock), so `lastNotifyAgoS` is testable without Postgres.
- `local_db`: `DUMP_EXCLUDE_DATA` + `CLEARED_IF_PRESENT = ("cell_locks",)` (deleted with the scrub, same commit).
- Runbook section 7 (`bye{shutdown}` on App Service) records "not yet measured": it is filled by Task 9's Azure
  restart check. `docs/runbooks/local-db.md` and `observability.md` point at the new behavior.

---

### Task 9: Release checks (no merge to `main` without the user)

- [ ] Fast suite: `poetry run pytest -n auto`. Frontend: `cd frontend && npm test && npm run lint && npm run build`.
- [ ] PG variants of touched files (local DB, no `-n`): `tests/test_store_contract.py`, `tests/test_live_pg.py`, `tests/test_migrations_lint.py`. The full PG suite runs once for the release, in the background, while the reviews run (rule 6).
- [ ] **Scale-out simulation (local).**
  - Setup: two API processes on one DB: `poetry run python -m backend.main` (port 8000) and `PORT=8001 poetry run python -m backend.main`. Two frontends: `VITE_API_BASE_URL=http://localhost:8000 npm run dev -- --port 5173` and `VITE_API_BASE_URL=http://localhost:8001 npm run dev -- --port 5174`, with both origins in `FRONTEND_URL`.
  - A lock taken in A shows in B within 1 s.
  - A save in B shows in A within 1 s.
  - Stop and restart 8000: A reconnects and its catch-up shows the edits B made meanwhile.
  - `pg_terminate_backend` on 8001's listener: B catches up (values + locks) without a reload and keeps working.
  - Edit in A while 8000 is down: the save fails, as it does today (Retry), and nothing is lost.
- [ ] **Views unchanged.**
  - `poetry run python -m backend.snapshot_cli take --project <pid> --out backups/snap-before-live.json`.
  - Make 20 edits with lock churn.
  - `take` again, then `compare` -> exit 0 (NYA values aren't in snapshots).
  - The server log shows `hit` or `incremental` group loads after the lock churn, never a `full` rebuild caused by lock writes.
- [ ] **Load (dev only).** `scripts/live_load.py`, a new dev script with no production use, opens 100 streams and runs 20 simulated editors (renew every 7 s each), 5 lock cycles/s and 2 saves/s for 5 min, then closes and reopens all 100 streams at once. The API runs limited to one core (e.g. `taskset -c 0` in WSL or a 1-CPU container), as on App Service B1 (angle review O16). Pass criteria:
  - API CPU under 20% of that one core;
  - no `PoolTimeout` on the request or the `live` pool, including during the 100-stream reconnect (angle review O3);
  - p95 from save to remote display under 1 s, measured by the script's own subscriber;
  - no `resync{overflow}`;
  - RSS growth under 30 MB;
  - no request-thread starvation (a parallel view load stays within its normal timing).
- [ ] **Azure checks** (Monday, with the user's OK, after the deploy):
  - `MSYS_NO_PATHCONV=1 az webapp config show -g projectfinder -n nya-cadocmgr-api --query http20Enabled` -> `true`.
  - `curl -N -H "Authorization: Bearer <token>" "https://<app>/api/projects/<pid>/views/<view>/live?session=<16+ chars>"`: `hello` at once, then `: ping` every 15 s for 5 min. This proves there is no buffering and no 240 s cut.
  - Two engineers' browsers: lock and live value.
  - A settings change (restart): streams reconnect within 30 s.
  - `az webapp restart` with a `curl -N` stream attached: record whether `event: bye` arrives or the connection just resets, and how long the platform waits before the kill; set `timeout_graceful_shutdown` from that (10 s unless the grace is longer) (angle review O10).
  - Postgres connection count on `nya-codesearch-cus` after the deploy (`pg_stat_activity` by `application_name`), against the Task 2 Step 0.6 headroom.
- [ ] Reviews (rule 11, feature tier): one Codex and one Claude review in parallel on the complete branch, then one fix round.

---

## UI/UX pass (wording, states, accessibility; binding for Tasks 6-7)

**Words** live in `lib/internalEditing.js` / `lib/cellLocks.js`. Names are display names, else "A teammate".

| State | Where | Text |
|---|---|---|
| Someone else editing | cell line | "Maria Lopez is editing" |
| Same | tooltip | "Maria Lopez is editing this cell. You can edit it when they finish." |
| Typing or Enter on it | toast only (at most once per cell every 5 s) | "Maria Lopez is editing this cell right now. Try again when they finish." |
| Keyboard hint on a locked cell | chip `sr-only` / tooltip | "Press Enter to take over" (with `edit_settings`) · "Press Enter to edit here" (own other tab) |
| My other tab | cell line / action | "Editing in your other tab" · "Edit here" |
| Refused after typing | toast; cell "Not saved" + Retry | "Maria Lopez started editing first. Your text is kept: Retry when they finish." |
| Holder pausing | countdown under the editor (from 10 s idle) | "Saving in 20 s. Press any key to keep editing." |
| Idle autosave done | status span (polite) | "Saved. Others can edit this cell now." |
| Taken over | toast; cell "Your change wasn't saved" + Review | "Alex Chen took over this cell. Your text is kept: Review." |
| Taken over by my other tab (`byYou`) | toast; cell + Review | "You continued in another tab. Your text here is kept: Review." |
| Holder finished while my text is held | cell line | "Maria Lopez finished. Retry or Review" |
| Panel: live value while my draft is dirty | under the field | "Changed by Maria Lopez. Your text is kept" |
| Take over | menu / dialog | "Take over editing" · "Take over from Maria Lopez?" · "Their text that isn't saved stays with them and they'll see that you took over." · "Take over" / "Cancel" |
| Couldn't reserve | toast (at most once per 5 min; never for `live_off` or a route-missing 404) | "Others can't see that you're editing this cell. If someone changes it first, you'll choose which to keep." |
| Saved elsewhere, value not here yet (saved-unlock guard, up to 5 s) | cell line | "Maria Lopez is saving" |
| A teammate's value arrived | tooltip (existing) | "Changed by Maria Lopez, 2:14 PM" |
| Live ok | status | "Live" |
| Live down over 60 s | status | "Live updates are off for now. Reconnecting…" |
| Stream stopped | status | "Live updates stopped. Reload the page to resume." |

Never shown to users: "lock", "lease", "session", "SSE", "stream", ids, emails, status codes.

**States:** free · editing (mine, reserved) · editing (mine, couldn't reserve) · pausing (mine, 10-30 s idle) · locked by someone else · locked by my other tab · held after refusal · held after take-over · saving / failed / conflict (phase 1, unchanged) · just changed (flash).

**Accessibility:**
- A locked cell has `aria-readonly="true"`.
- The chip is real text, not only color, and its `Lock` icon is `aria-hidden`.
- Messages from refused key presses go through the toast only (the `Toaster` is `aria-live="polite"`), at most once per cell every 5 s, with no focus steal.
- Take-over and "Edit here" are reachable by keyboard (Enter / F2 on the locked cell).
- The countdown warns 20 s ahead (WCAG 2.2.1) and announces only at 20, 10 and 5 s; the autosave is announced.
- The updated mark honors `prefers-reduced-motion` by not animating, never by disappearing.
- The take-over dialog (`role="alertdialog"`) traps focus and returns it to the cell by row id (`onCloseAutoFocus`).
- Detail-panel fields locked by someone else are `readOnly` + `aria-describedby`, never `disabled`.
- Chip contrast: slate-700 on amber-50, at least 7:1.
- Teammates' changes are not announced row by row (too noisy). Only a change to the focused cell is, in the always-mounted `sr-only` `role="status"` span: "<column name> changed by Maria Lopez".

---

## Rollout and rollback

1. Branch `feat/cell-locks-live` from the latest `release/next2`, after the submittals plan has merged into it (rule 3).
2. One PR to `main` with backend and frontend together. Both deploy workflows run.
   - Tabs opened before the release keep working. Their saves without a lock are accepted while nobody holds the cell. They see the generic "Couldn't save … Retry" only when they run into a live lock.
   - A new frontend against the old API (a short window during the deploy) gets 404 with FastAPI's default body (`{"detail":"Not Found"}`) from the live and lock routes. That is treated like `off`: no error is shown, edits go on in unlocked mode, and the stream retries after 10 min. A 404 with the app's error body (`{"error": ...}`) is a real "gone" and is not confused with it (Task 6 acquire outcomes; council C6).
3. `LIVE_UPDATES` unset means on (memory "no dormant pushes": merge only switched on).
4. **Fast rollback:** set `LIVE_UPDATES=0` in the App Service settings (restart about 1 min). The stream and lock routes answer 503 `live_off`, saves ignore locks, and clients silently fall back to today's refresh path. Migration 24 stays (expand-only, harmless).
5. **Full rollback:** revert the PR. The `cell_locks` table stays unused; the old code never reads it.
6. Monday live re-checks: Task 9 "Azure checks".

---

## Open questions for the user (defaults used meanwhile)

1. **After a 30 s pause, should the editor close after saving, or stay open?** Default: **save and close.** The cell is then free and shows to everyone, and the engineer reopens it to go on. If it stayed open, a second person could take the cell while the first still sees an editor.
2. **Same 30 s pause for long Notes as for short fields?** Default: **yes, 30 s for all.** Alternative: 60 s for Notes.
3. **Who can take over someone else's cell?** Default: **Admins, PMs and assigned Principals.** Anyone can take over their own cell from another tab.
4. **Should people who can only view see "X is editing"?** Default: **yes.** It explains why a value is about to change.
5. **Accept edits made without reserving the cell** (tabs opened before the release, or reserving failed) as long as nobody else holds it? Default: **yes.** The version check still catches overwrites.
6. **Live updates for Accept/Reject decisions and view changes too?** Default: **not in this plan.** A follow-up can reuse the same stream.
7. **Brief highlight when a teammate's change arrives?** Default: **on, 1.5 s amber ring; with reduced motion the ring shows without animation.**
8. **Show typing as it happens?** Default: **no.** Only saved values show (your decision: "visible after the edit is complete").
9. **Live values for items not listed in the view:** the stream filters by the view's columns, not its listed items, so a viewer can receive NYA values of project items outside the view (never ignored ones). They could read the same values through another view, so nothing new is exposed. Default: **keep column-only filtering** (cheaper, no group lookups). Alternative: filter by the view's listed items from the cached group membership.

---

## Cross-plan dependencies

- **Submittals (2026-12-06):** migration 22 first, and its hot tasks **and its Task 10** (kind-aware `put_value` / `detail_values`) merge before Tasks 2 and 4 (Step 0 checks in both).
  - If it renames `rfiId` to `itemId` in `PUT internal-values`, Task 4 follows the rename.
  - Its per-kind `internal_stamp(project_id, kind)` is used for stamp adoption (Task 6) with the view's kind; `internal_columns_stamp(pid, kind)` (Task 2) is filtered the same way.
  - Task 4's lock routes, the stream's column set (per-kind `_readable` / `_listable_on`) and `put_value` share `_check_cell_target`, built from its Task 10 code (`get_submittal_row`, `ctx.kind_runtime(kind)`, 409 `column_not_in_view` on a kind mismatch); never the RFI-only `get_rfi` / `ctx.runtime.views` path (council C4).
  - Lock keys already use `item_id`, and a column's `itemKind` makes cells unique.
  - Migration numbers: 21 = people directory, 22 + 23 = submittals, 24 = this plan's `cell_locks` + the `internal_values (project_id, updated_at)` index (Global Constraint 1 is the Step 0 check). Any later index goes into the next free number, never into 24.
- **People directory (2026-12-05, migration 21):** lock names come from `ctx.user.name` (the Entra display name). If the directory adds per-project display names, `holder_name` switches to that name (one line in `app_live.py`).
- **Internal columns phase 1:** `_NO_PREWARM`, `internal_stamp` and the CAS semantics are unchanged, apart from the 423 branch and releasing the lease on save.

---

## Sources

- Azure App Service idle timeout (230 s on Windows, 240 s on Linux; Azure Load Balancer 4 min): https://learn.microsoft.com/troubleshoot/azure/app-service/web-request-times-out-app-service
- The 230 s limit is an idle timeout; keep-alive comments: https://learn.microsoft.com/en-us/answers/questions/825154/azure-app-service-prevent-timeout-after-230s , https://learn.microsoft.com/en-us/answers/questions/5573038/issues-with-sse-server-side-events-on-azure-app-se
- SSE behind Azure proxies (headers, buffering, keep-alive comment): https://learn.microsoft.com/azure/application-gateway/use-server-sent-events , https://learn.microsoft.com/azure/api-management/how-to-server-sent-events , https://learn.microsoft.com/azure/application-gateway/for-containers/server-sent-events
- FastAPI SSE and sse-starlette (keep-alive, disconnects, replay, proxy buffering): https://github.com/sysid/sse-starlette , https://www.server-sent-events.com/backend-stream-generation-connection-management/python-fastapi-sse-implementation-guide/streaming-sse-responses-with-fastapi-and-sse-starlette/ , https://app-lab.ai/blog/fastapi-streaming-llm-sse/
- EventSource can't send headers; fetch-based clients; short-lived tickets: https://www.server-sent-events.com/sse-protocol-fundamentals-architecture/security-headers-for-event-streams/authenticating-sse-streams-with-tokens-and-cookies/ , https://www.server-sent-events.com/frontend-consumption-client-patterns/fetch-based-sse-clients/adding-auth-headers-to-sse-requests/ , https://milanjovanovic.tech/blog/fetch-event-source
- The SSE wire format (HTML Living Standard): https://html.spec.whatwg.org/multipage/server-sent-events.html
- Postgres NOTIFY (delivered at commit, commit order, 8000-byte payload, queue): https://www.postgresql.org/docs/current/sql-notify.html , https://encore.dev/articles/postgres-listen-notify , https://monpg.app/blog/postgresql-listen-notify-queue-pitfalls
- psycopg 3 notifications (`notifies(timeout, stop_after)`, autocommit): https://www.psycopg.org/psycopg3/docs/advanced/async.html
- Collaborative locking patterns (presence vs soft lock, lease + heartbeat + take-over, a revision check as the safety net, cell locking in spreadsheets): https://github.com/epistola-app/epistola-suite/issues/1135 , https://github.com/FrederikBertelsen/rememberall/issues/7 , https://dev.to/kumakint/build-collaborative-spreadsheets-and-data-grids-1pj8 , https://www.researchgate.net/publication/220817932_A_Collaborative_Environment_for_Spreadsheet-Based_Activities , https://helpcenter.onlyoffice.com/docs/userguides/spreadsheet_editor/CollaborativeEditing.aspx
- AG Grid editing (start/stop, the `editable` callback, `readOnlyEdit` / `cellEditRequest`, events): https://www.ag-grid.com/react-data-grid/cell-editing-start-stop/ , https://www.ag-grid.com/react-data-grid/cell-editing/ , https://www.ag-grid.com/javascript-data-grid/grid-events/
- Verified locally in the project venv: `fastapi/sse.py` (0.165.2: `EventSourceResponse`, `KEEPALIVE_COMMENT`, 15 s `_PING_INTERVAL`), `starlette/middleware/gzip.py` (1.10.0: `text/event-stream` in `DEFAULT_EXCLUDED_CONTENT_TYPES`), `psycopg.Connection.notifies` signature (3.3.9).

## Hardening log (round 0)
- Written 2026-12-06 from the user's decision of 2026-12-05. Not yet reviewed.
- Rejected alternatives:
  - WebSockets: two-way traffic isn't needed, and they bring their own auth and proxy work.
  - A short-lived query-string ticket for native `EventSource`: one more endpoint and a ticket store across instances, while fetch streaming does the job.
  - An outbox events table: the stored `updated_at` + version already make catch-up idempotent.
  - In-memory locks: they break with a second instance.
  - Showing typing as it happens: the user asked for visibility after the edit is complete.

## Hardening log (council)

Council round 1 (2026-12-06). Six major findings, all applied:

| # | Severity | Finding | Applied |
|---|---|---|---|
| C1 | major | FastAPI 0.165.2's SSE mode (`response_class=EventSourceResponse`, `fastapi/routing.py` ~l.573-700) runs the endpoint as a generator in a producer task and always answers `StreamingResponse(..., 200)`. A refusal raised in it (`live_off`, `live_busy`, `too_many_streams`, 404, 400) arrives after the 200 headers as a broken stream, and a returned `JSONResponse` is treated as an iterator. `hub.unsubscribe` in the generator's `finally` runs late (on cancellation inside the generator or at garbage collection), leaking per-user cap slots, so quick reloads get 429. | SSE mode dropped (Tech Stack, section 0 facts). Task 4: every refusal + `hub.subscribe` in a request-scoped `yield` dependency `live_subscription` that raises typed exceptions (`LiveOff`, `LiveBusy`, `TooManyStreams`, `BadSession`) mapped to JSON bodies by exception handlers; deterministic `hub.unsubscribe` in its teardown; the endpoint returns a hand-built `StreamingResponse` with its own 15 s ping. REST contract row. Task 3 `subscribe` raises typed errors, `unsubscribe` idempotent. Tests: `test_stream_live_off_503`, `test_stream_busy_503`, `test_stream_cap_429`, `test_stream_view_not_visible_404`, `test_stream_bad_session_400` (status + JSON body, not event-stream), `test_stream_unsubscribe_deterministic` (20 connect/abort cycles -> `subscribers == 0`), `test_unsubscribe_idempotent_frees_cap`. |
| C2 | major | Stamp adoption (`coveredSince`) can hide changes the stream never carried: (1) `internal_stamp` also covers `internal_columns`, but catch-up replays values only, so a rename / option edit / archive / restore in a gap is adopted silently; (2) `sub.columns` is recomputed only after a `columns` event, so a view PUT listing an existing project-scope column never delivers its cells until `max_age`; (3) the first connect sent no `since`, losing writes between the rows read and the subscribe. | Event contract: `hello` carries `columns`, `columnsStamp`, `coveredFrom`; `columns` frames carry both. Task 2: `internal_columns_stamp(pid, kind)`, `internal_columns_changed_since(pid, kind, since)`, a `view` notify in `update_view` / `update_views` (Step 0.3 greps view writers by table). Task 3: `view` notify -> `columns` event to that view's subscribers. Task 4: catch-up sends `columns` when columns changed since; `sub.columns` recomputed at every access recheck and after every `columns` event; `internalReadAt` + `internalColumnsStamp` in `views.py` next to `internal['internalStamp']` (~l.2292). Task 6: first connect always sends `since = internalReadAt`; adoption only when the columns stamp is unchanged and every `nya:` key on screen is covered. Tests: `test_internal_columns_stamp_and_changed_since`, `test_live_notify_view_on_view_write`, `test_view_notify_reaches_that_view_only`, `test_catchup_sends_columns_after_gap`, `test_view_put_listing_project_column_starts_delivery`, `test_hello_coverage_fields`, `test_access_recheck_recomputes_columns`, `test_rows_answer_has_internalReadAt_and_columnsStamp`, and the three adoption cases in Task 6. |
| C3 | major | The "cell notify before unlock notify" order is undone by the hub: `unlock` goes out at once while `cell` waits for the 50 ms batch plus an `internal_cells` read on the request pool (up to its 3 s checkout under load). Other tabs see the unlock first with the old value, and a teammate who opens the cell then edits a stale base and gets the 409 the feature exists to prevent. | `unlock{reason:"saved"}` carries `version` (event contract, Task 1 payload, Task 2 store). Task 3: the hub holds an `unlock{saved}` behind the pending `cells` frame for the same (column, item) and sends it right after; immediate when nothing is pending. Task 6: client guard keeps the cell non-editable until `row._internal[key] >= version` (5 s cap, then one quiet reload); word "Maria Lopez is saving". Tests: `test_saved_unlock_after_cells_with_slow_read`, `test_saved_unlock_without_pending_cell_immediate`, `test_unlock_saved_carries_version`, and the `useCellLock` guard test. |
| C4 | major | The lock routes copied today's RFI-only `put_value` checks (`store.get_rfi` -> 404, `ctx.runtime.views.listed_in_view`, kind-blind `_readable` / `_listable_on` / `may_list`), but the submittals plan (migration 22, merged first) makes them kind-aware in its Task 10. A lock on a submittal NYA cell would 404 and cancel the editor as "held", breaking Global Constraint 5. Step 0.3 grepped only RFI-era writer names. | Global Constraint 5 and the cross-plan section name the kind-aware path. Task 4: one shared `_check_cell_target(store, ctx, saved, column_id, item_id)` extracted from the submittals-era `put_value` and used by `put_value`, `detail_values` and the lock routes; Step 0 confirms the submittals Task 10 code is merged. The stream's column set uses per-kind `_readable` / `_listable_on` and `internal_stamp(pid, kind)` / `internal_columns_stamp(pid, kind)`; `Subscriber.kind`. Task 2 Step 0.3 greps writers by table and Step 0.5 checks `get_submittal_row` / per-kind `internal_stamp` / `kind_runtime`. Tests: `test_lock_save_and_event_on_submittal_view`, `test_lock_rfi_id_on_submittal_column_refused`, `test_lock_column_kind_mismatch_refused`, `test_check_cell_target_shared`. |
| C5 | major | Task 2 Step 4 allowed editing migration 23 to add an `internal_values (project_id, updated_at)` index after measuring, but by then Step 2 had run it on `cadocmgr_test` and Step 4 on `cadocmgr_dev`, against CLAUDE.md rule 1. | The index is in migration 23 from the start (expand-only, a new index on an existing table; Global Constraint 2 clarified). Step 4 rewritten: migration 23 is frozen from Step 2 on; any further index goes into the next free number with the list asserts in the same commit. `internal_changes_since` text names the index. |
| C6 | major | The client's acquire outcomes were undefined for the kill switch and the deploy window: 503 `live_off` showed "Couldn't reserve this cell" (against Constraint 10), and a route-missing 404 from the old API during a deploy had no outcome and looked like a real "item gone" 404, which could cancel every NYA edit during each deploy. | Task 6 acquire-outcome table: `live_off` 503 and FastAPI's `{"detail":"Not Found"}` 404 -> unlocked mode, silent, no further acquires until the stream is `live`; app-body 404 / 409 / 403 -> editor closed, text held (`internal/held` reason `gone`); other 5xx / network / timeout -> unlocked mode with the throttled toast. `lockAnswerKind` helper. Task 5 stream table splits the two 404 bodies. Constraint 10, Rollout step 2 and the UI words updated. Tests: `useCellLock` `live_off`, route-missing 404, `not_in_view`; liveStream 404 split. |

Assumption kept (Step 0 check, Global Constraint 1): migration **23** for `cell_locks` (21 = people directory, 22 = submittals); verified against `db.MIGRATIONS` (1-20 applied on `release/next2` today) at build time. **Superseded 2026-12-06 at build time:** submittals took 22 and 23, so `cell_locks` is migration **24** (Global Constraint 1); the hardening rows below that say "23" mean this migration.

## Hardening log: angle reviews (applied late)

Four angle reviews (U = UI/UX, S = security, O = ops, R = correctness/concurrency) were written against
an earlier draft; their fixer crashed, so they were checked and applied on 2026-12-06 after the council
round. Reviewer code facts spot-checked against `release/next2` (`openProblems` l.40, `components/ui` has
`dialog.jsx` but no alert-dialog / dropdown-menu, `SyncStatus.jsx` l.56 `role="alertdialog"`, request
pool `max_size=5` + 3 s checkout, `SKIP_LOG_ROUTES`, `SCRUB_TABLES` in `dump_command`, Notes use
`agLargeTextCellEditor`, `MainPage` `beforeunload` l.233). Totals: 54 resolved-now, 7 already-resolved,
0 rejected outright (3 sub-points rejected, noted inline).

| # | Sev | Finding (short) | Outcome |
|---|---|---|---|
| U1 | major | Enter on a locked cell opens the RFI panel | resolved-now: first branch of `handleCellKeyDown`, wired without `onOpenRfi`; test (Task 7) |
| U2 | major | Take-over not keyboard-reachable; `AlertDialog` would be a new dependency | resolved-now: Enter/F2 via `suppressKeyboardEvent`; `TakeOverDialog` from `dialog.jsx` + `role="alertdialog"`; menu removed (File map, Task 7) |
| U3 | major | Focus lost after the take-over dialog | resolved-now: `onCloseAutoFocus` -> `setFocusedCell` by row id; `startEditingCell` on success; tests |
| U4 | major | Countdown fails WCAG 2.2.1 (10 s to react) | resolved-now: warning from 10 s idle (20 s left), any key / selection / scroll counts, announcements at 20/10/5 s + autosave; Design table, `idlePhase`, words |
| U5 | major | `held` invisible to leave / export guards | resolved-now: `openProblems` counts `held`, Retry + `retryKey` cover it; tests (Task 5) |
| U6 | major | Detail panel has no edit start/stop; live value wipes a dirty draft; `disabled` loses focus | resolved-now: dirty-driven acquire, clean-only live apply, `readOnly` + `aria-describedby`, `trunc` re-read, held actions (Task 7) |
| U7 | major | Live re-sort moves focus / editor to another RFI | resolved-now: focus + editor kept by row id; sort-on-NYA acceptance test (Task 7) |
| U8 | major | Flash invisible on the NYA tint, restarts, nothing for reduced motion | resolved-now: amber ring on `cellClass`, static under reduced motion, time from `flash[k]`; `lastChange` effect narrowed |
| U9 | major | Absolute chip covers clamped text | resolved-now: normal-flow line, truncated name, `sr-only` sentence; risk (b) rewritten |
| U10 | minor | Locked-key message announced twice / per keystroke | resolved-now: toast only, once per cell per 5 s; one `sr-only` status span for the focused-cell line |
| U11 | minor | Own-tab take-over names the user | resolved-now: `byYou` on `unlock`; own-tab words |
| U12 | minor | Retry on `held` just hits the lock again | resolved-now: no request while locked; "finished. Retry or Review" after unlock |
| U13 | minor | "paused" wording / status collision; reconnects announced | resolved-now: status `hidden`; "Live updates are off for now. Reconnecting…"; dot outside live regions |
| U14 | minor | "Couldn't reserve" uses system terms | resolved-now: new words |
| U15 | minor | No footer slot in `agLargeTextCellEditor` | resolved-now: one portal placement for all editors |
| U16 | minor | bfcache restore leaves an editor without a lock | resolved-now: `pageshow` persisted -> re-acquire, else unlocked mode |
| U17 | minor | No accessibility pass in the manual script | resolved-now: keyboard-only + NVDA/Narrator run (Task 7 Step 5) |
| S1 | major | Lease works as a bearer secret; client-supplied sessions get leases | resolved-now: renew/release/save match `holder_key`; server-only `new_lease()`; `you` needs session + holder; events carry `lockId`, never the lease; tests |
| S2 | major | Private / deleted view keeps streaming up to 60 s | resolved-now (C2 covered `update_view(s)` only): every view writer sends `view`; hub queues an immediate access + visibility recheck -> `bye{view_gone}` or new columns; tests |
| S3 | minor | Take-over audit leaks private-view names | resolved-now: audit dict built as `put_value`; "Edit here" not audited; tests |
| S4 | minor | Stream outlives the bearer token | resolved-now: `User.exp`, stream ends at `min(max age, exp)`; recheck uses the full `project_access` chain; test |
| S5 | minor | Expired rows (upns) never deleted | resolved-now: purge > 10 min old on every acquire; migration comment corrected; test |
| S6 | minor | Local refresh dump file holds lock rows | resolved-now: `DUMP_EXCLUDE_DATA` incl. `cell_locks` + post-restore delete; test |
| S7 | minor | NOTIFY payload carries upn + lease; forged payloads trusted | resolved-now: `h` = 16-hex hash, `l` = `lockId`, decode logs length only. Sub-point **rejected**: re-reading the lock row for every `lock` event (renews every 7 s per editor) costs a read per event for a threat that already requires a database role able to write the tables directly; recorded as a risk row |
| S8 | minor | Unlimited sessions -> unlimited locks | resolved-now: `LOCK_MAX_PER_USER = 4` (not 3: several tabs of one person editing at once stay possible), 429 `too_many_locks`, client outcome = unlocked mode; test. Sub-point **rejected**: the 2/s per-process acquire rate limit (the count cap already bounds the harm; in-process limits don't hold across instances) |
| S9 | minor | Lock bodies unvalidated; size check is an `assert` | resolved-now: `ValueBody` rules on lock bodies; `encode` raises `payload_too_large`; test |
| S10 | minor | Caps could answer before authentication; `GET cell-locks` unchecked | resolved-now: `require_user` first (401 before 503); `GET cell-locks` via `_visible_view` + `_listable_on`; tests |
| S11 | minor | `columns` events go to the whole project | resolved-now: payload scope + view id; view-scope only to that view; client debounce 2 s; test |
| S12 | minor | Stream sends values of items not in the view | resolved-now with option (a): decision in Constraint 8, ignored items dropped (store reads), test; **open question 9 for the user** |
| O1 | blocker | SSE mode can't send 503/429/404 | already-resolved (council C1: hand-built `StreamingResponse`, refusals in the `yield` dependency) |
| O2 | major | Step 4 allowed editing migration 23 | already-resolved (council C5: index in 23 from the start, later indexes in a new number) |
| O3 | major | Live work shares the 5-connection request pool | resolved-now: `live` pool (2), Step 0.6 connection headroom check, load-test `PoolTimeout` criterion |
| O4 | major | Planned 45-min listener rotation reloads every tab | resolved-now: rotation dropped; reconnect = catch-up from `last_ok_at - 30 s` + `locks` snapshot, `resync` only on failure; client resync delay 0-10 s |
| O5 | major | `max_age` waves; stale streams trip the per-user cap | resolved-now: random 480-720 s max age, random `bye{shutdown}` retry; same (session, view) replaces (`bye{replaced}`); caps over distinct sessions, per instance; one stream per tab shared with the panel |
| O6 | major | Enrichment batching reverses value/unlock order | already-resolved (council C3: `unlock{saved}` held behind its `cells` frame + client version guard; other lock events arriving early only make a cell read-only sooner) |
| O7 | major | Failed enrichment read has no outcome | resolved-now: warning + `enrichFailures1h` + `resync{gap}`; test |
| O8 | major | A deploy kicks every active editor out | resolved-now: heartbeat network/5xx -> stay in unlocked mode; `410 expired` -> quiet re-acquire; only a 423 is lost; tests |
| O9 | minor | Sweep mixes Python and DB clocks | resolved-now: `release_session_locks(..., grace_s)` in DB time |
| O10 | minor | SIGTERM / grace on Azure unverified | resolved-now: `bye` best effort, EOF handled like `bye` (test), Azure restart check, backstop 10 s, live stops before pools |
| O11 | minor | `PgListener.stop()` closes from another thread | resolved-now: event flag + `notifies(timeout=5)` passes, close on own thread, 6 s join; timings as constructor params |
| O12 | minor | `listen_connection` can't take the Entra callable; app name | resolved-now: `application_name` param, callable-or-dict kwargs, unit test; PgBouncer port assert |
| O13 | minor | Duplicate SSE headers; wrong ping patch target; async `finally` | already-resolved (council C1: no FastAPI SSE mode, so no FastAPI headers or `_PING_INTERVAL`; own `PING_SECONDS`; unsubscribe is synchronous in the dependency teardown) |
| O14 | minor | Heartbeats flood request logs | resolved-now: renew route in `SKIP_LOG_ROUTES` |
| O15 | minor | One JSON build per subscriber per renew | resolved-now: at most three variants per event; renew traffic in the load test; test |
| O16 | minor | Load test not on one core; scale-out wording contradicts azure.md | resolved-now: one-core run; runbook wording |
| O17 | minor | `pagehide` release needs a sync token | resolved-now: cached token, best effort, TTL + sweep are the guarantee |
| R1 | major | Unlock before saved value | already-resolved (council C3) |
| R2 | major | SSE refusals inside the generator; duplicate `Cache-Control` | already-resolved (council C1; the hand-built response sets each header once) |
| R3 | major | View column / visibility changes never reach `sub.columns` | resolved-now (C2 covered `update_view(s)`): `create_view`, `create_views_atomic`, `delete_view`, `reorder_views`, visibility changes notify; grep includes `_UPSERT_VIEW`; immediate recheck |
| R4 | major | Live events during a rows load are overwritten | resolved-now: `liveBuffer` re-applied after `load/done` (also for `resync` / `columns` reloads); first connect always has `since` (C2); test. Sub-point **rejected**: a server 400 for a missing `since` (kept optional for `curl` checks and tests; the client always sends it) |
| R5 | major | Migration 23 edit after it ran | already-resolved (council C5) |
| R6 | major | Closing the listener from another thread can crash | resolved-now (same fix as O11; optional `cancel_safe()`) |
| R7 | minor | `listen_connection` app name / callable | resolved-now (same fix as O12) |
| R8 | minor | Sweep clocks; sweep's subscriber check too early; cursor domain | resolved-now: DB-time sweep, subscriber check at sweep time, cursor domain stated (Python `now()`, 30 s lookback) |
| R9 | minor | Same-session acquire dodges max hold; `CellLocked(None)` race | resolved-now: max-hold term in the upsert `WHERE`, `maxHoldMs` returned; one retry then raise; tests |
| R10 | minor | Lock-less save not fully guarded | resolved-now (reword option): the write rule says best effort for lock-less writers, the CAS is the guarantee; no advisory lock (one more lock per save for a case the CAS already makes loud) |
| R11 | minor | Take-over breaks one lock per session | resolved-now: take-over releases the taker session's other lock; test |
| R12 | minor | `you` / lease on session alone; `session` in logs | resolved-now (with S1); `session=` redacted; test |
| R13 | minor | `unlock{expired}` has no sender; rows stay forever | resolved-now: `expired` dropped from the event contract (renew's 410 reason stays), purge on acquire |
| R14 | minor | Caps per process / per stream | resolved-now (with O5): caps stated per instance; one stream per (tab session, project, view) |
| R15 | minor | Kill switch still builds the listener | resolved-now: no pool / hub worker / listener when off; store notifies keep being sent (documented in Constraint 10: no hot-file flag plumbing; a NOTIFY with no listener is discarded) |

## Review fix round (Codex + Claude review of the built branch)

| Id | Severity | Finding | Resolution |
|---|---|---|---|
| X1 / C1 | major | Take-over: "own other tab" check raced with a teammate's acquire | fixed: `take_over_cell_lock(may_take_others)` judges the holder on the row locked FOR UPDATE (Forbidden); contract + route race test |
| X2 | major | Grid editor saved against the live row, not the one it opened with | fixed: the grid keeps the opening value + version and sends `baseVersion` / `baseValue`; test |
| X3 | major | `hello.now` moved the cursor before the catch-up arrived | fixed: a hello with `coveredFrom` keeps the old cursor; coverage starts only with the catch-up's `cells` frame; tests |
| X4 / C6 | major / minor | Listener catch-up replayed with stale access; lock snapshot could overwrite newer events | fixed by design change: no hub catch-up. Listener down -> streams end `bye{listener_down}` and new ones are refused (LiveBusy); every LISTEN start -> `bye{listener_reconnect}` for any still open; each client catches up through the stream route (access re-checked, snapshot after subscribe) |
| X5 | major | Late HTTP answers overwrote newer live values | fixed: `patchInternal` applies only a newer version (equal only over a cut preview); edit status settles separately; tests |
| X6 / C8 | major / nit | Session cleanup + cap not serialized; cap per project | fixed: per-holder `pg_advisory_xact_lock(5, hashtext(holder))` first in acquire / take-over; cap counts every project; contract test |
| X7 | major | Obsolete acquire answer released the reopened editor's shared lease | fixed: release skips a lease the open editor of that cell shares; an acquire waits for that cell's release in flight; tests |
| X8 | major | A finished save's unqualified `end()` ended another field's editor | fixed: `begin` returns a handle, `end(handle)` ignores older editors; panel fields end only their own; test |
| X9 | major | Streams stayed "live" while the listener was down; streams before LISTEN | fixed with X4: hub `listening` flag (false until the first LISTEN), `cursor_now()` never past the listener's last proven pass; tests |
| X10 | minor | Panel users heard no countdown (modal hides the table's status) | fixed: a polite status line inside the panel's NYA fields; test |
| C2 | major | Failed save kept the lock; retry got 423 "your other tab" | fixed: `saveOptions().onSettled(saved)` (called by `setInternal`) frees a reservation a failed save kept; every re-send carries the tab's session; tests |
| C3 | major | Saved unlock for an unloaded item reloaded every tab after 5 s | fixed: guard and reload only for a loaded row; test |
| C4 | major | Live work on request threads, 10 s checkout on 2 connections | fixed: own `CapacityLimiter(4)` per loop for stream reads, live store `checkout_timeout` 2 s, 0-1 s jitter before mark rechecks |
| C5 | minor | Every view write sent `columns`; reorder notified every view | fixed: RECHECK sends `columns` only on a change; `reorder_views` sends no notify (spec text updated) |
| C7 | minor | Replacement ignored the user | fixed: only the same user's (session, view) stream is replaced; test |
| C9 | nit | Same-session reopen after max hold got 423 naming oneself | fixed: a new lease replaces it (old release a no-op); contract test |
| C10 | nit | Over-long `session` gave 422 (client stops) | fixed: no `max_length` on `session` / `since`; 400 `bad_session`; test |
