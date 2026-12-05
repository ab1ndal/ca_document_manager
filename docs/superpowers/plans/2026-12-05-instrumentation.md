# Instrumentation and Observability: Spec + Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax.
> Frontend tasks (8, 9) MUST use the impeccable + taste skills.

**Goal:** Answer "is it fast, is it syncing, is it breaking, and for whom" from inside the app, at ~$0 extra
Azure cost: one structured JSON log line per event with request id / project / route / duration / status,
per-route latency percentiles kept in-process, a persisted sync run history (`sync_runs`), browser error and
view-load timing reports, Operations sections in the one firm Admin page (`?page=admin`, owned by the admin
portal plan) that show all of it, and a closed hole in the health alert (database down currently reads as
healthy).

**Ownership with the admin portal (`2026-12-05-admin-portal.md`), fixed order:** this plan's backend lands
**first**. It creates `backend/app_admin.py` (`add_admin_routes(app)`: `/api/admin/health` and
`/api/admin/metrics` moved there unchanged, once, by Task 6, plus the sync-runs routes), owns
`obs` counters (incl. `obs.record_view_build`, the only view-build counter) and takes **migration 19**
(`sync_runs`; checked as next free at build time, see the master sequence below). The admin
portal then **extends** `app_admin.py` (does not create it), reads `obs.metrics()["views"]` for its
cache/build numbers (no second `Counter`), and takes **migration 20** (audit index); it does not move or re-declare the two moved routes. There is one Admin page (`?page=admin`, one header entry, from the admin portal); this plan
adds no `?page=ops`, no `OpsPage.jsx` and no "Operations" switcher entry, and no frontend section files: the
portal builds them (its Tasks 7 and 9, reading `/api/admin/server` and the sync-runs routes); this plan's Task 9
only checks that data contract (converge r2). Both plans state this order.

**Master sequence across plans (consistency pass 2026-12-05; binding; the same in every plan, see
"Consistency pass" below and `docs/TODO.md`):**
0. **Branch and PR topology.** One integration branch `release/next2`; build order small-batch ->
   retire-legacy A-D -> internal-columns -> **this plan (stage 4: Tasks 0-8)** -> admin portal (stage 5:
   its Tasks 1-9 without the People tab, then this plan's Task 9 inside the portal) -> response dashboard
   (stage 6: its Tasks 1-4, then admin Task 4b, then its Tasks 5-7, then admin Task 10 and this plan's Task
   10) -> people-directory (after Monday). Each task branch is cut from the latest `release/next2` after
   the previous task merged into it, and merges back into it. This plan never merges to `main` alone (its UI
   lives in the portal; no dormant API): instrumentation + admin portal + response dashboard go to `main`
   as one PR after Monday (default; TODO "For Monday" item 1).
   **Frontend page files:** this plan edits neither `App.jsx` nor `ProjectSwitcher.jsx` except `App.jsx`'s
   telemetry init (Task 8, stage 4, before the portal adds `?page=admin`; one line, no conflict).
1. Hot-file / migration order, one at a time: small-batch (17) -> retire-legacy B2 / C2 / C3 / D1 (no
   migration) -> internal-columns (18) -> **this plan's Task 4 -> Task 5** (`sync_runs`, **19**) -> admin
   portal Task 3 (audit index, 20) -> response-dashboard Task 3b (no migration) -> people-directory (21).
   Each migration task asserts its predecessor (`db.MIGRATIONS[-1][0]`) at Step 0; a mismatch stops the
   builder (no renumber).
2. `backend/views.py` edits, one at a time: retire A2 -> B2 -> C2 -> D1 -> internal-columns Task 4 ->
   **this plan's Task 2** (two log lines) -> admin portal Task 2 -> response-dashboard Task 3 ->
   people-directory. Each re-verifies its cited line numbers against the latest `release/next2` as Step 0.
3. Admin health: retire-legacy C2 / D1 have already dropped `conditionsShadow` and the highlight shadow
   from `/api/admin/health` in `backend/app.py` when Task 6 moves the route to `backend/app_admin.py`;
   Task 6 moves what is there unchanged. `conditionsMode` stays one release (retire C2), then goes from
   `app_admin.py`.

**Architecture:** Extend what exists instead of adding a telemetry SDK. `backend/obs.py` already has a
pure-ASGI request middleware, per-route counters, GC timings and `/api/admin/metrics`; this plan adds a JSON
log formatter, fixed-bucket latency histograms (all-time + rolling last hour), view-build counters, an
hourly metrics snapshot log line, a `Server-Timing` header, a `sync_runs` table written only from sync
threads, a rate-limited `POST /api/client-events` that only logs and aggregates in memory, and sections of
the admin portal page. Nothing new writes the database on the request path (the Admin sync-runs reads are
Postgres reads, bounded and aggregated in SQL), and nothing writes a `view_generation` input.

**Tech Stack:** Python 3 / FastAPI 0.128 / uvicorn 0.54 / psycopg 3 / pytest (+ `tests/fakes.py`,
`tests/test_store_contract.py`); React 19 + Vite + vitest; Azure App Service (Linux B1, B2 planned), Log
Analytics workspace `projectfinder-logs` (shared), Application Insights availability test `cadocmgr-health`.

**Out of scope (other plans):** the RFI response-rate dashboard (business metric, reads `respondedByNyaAt`;
it is not a view build and calls no `obs.record_view_build`: it logs its own timing line, which after Task 1
comes out as JSON like every other line; its requests still land in the per-route request histograms of
Task 2 under the dashboard route template), the admin portal
shell (its own plan; see Ownership above), people directory, internal columns, legacy-mode
retirement, the small batch. This plan is ops telemetry only.

---

## Consistency pass 2026-12-05 (binding; supersedes any conflicting order, branch, migration-number or gate text below)

User decisions 2026-12-05: the user is away until Monday and wants unattended work. Legacy mode is
retired in practice (UCSF, the only project, runs conditions mode; `FIELD_CATALOG_SOURCE` is unset =
catalog), so retire-legacy Phases A-D are approved to **build now**, including deleting
`fieldList.json` and the legacy paths. No live database access, no deploy and no merge to `main`
without the user. Questions only the user can answer go to this plan's open questions (collected in
`docs/TODO.md` "For Monday") with the default used meanwhile; they never block the build.

- **One integration branch: `release/next2`** (worktree
  `C:/Users/abindal/Documents/00_Python/CA_document_manager/.claude/worktrees/release-next2`):
  origin/main + fastapi 0.165.2 / starlette 1.10.0, the scheduler full-sync window fix, the
  single-file download deadline, the migrate-legacy decision-copy audit, and refactors that
  **removed** `Store.detail_states`, `Store.rfi_folder_urns`, `Store.scope_without_detail`, added the
  `acc/client.py` paging helpers `_offset_pages` / `_link_pages`, and moved the toast stacks into
  `frontend/src/hooks/useToast.js`. Every feature branch is cut from the latest `release/next2` after
  the previous plan merged into it, and merges back into it. There is no `release/next3` or
  `release/next4`. Verify file:line against that worktree; cited lines are hints, Step 0 re-greps by
  symbol name.
- **Build order (one plan at a time; hot files strictly sequential):**
  1 small-batch -> 2 retire-legacy (A, then B0/B1/B2, C1/C2, C3, D1, all stacked on `release/next2`)
  -> 3 internal-columns phase 1 -> 4 instrumentation -> 5 admin portal -> 6 response dashboard ->
  7 people-directory (plan only; built after Monday) -> Excel-log import (own plan, after
  people-directory).
- **Migration numbers, assigned in build order:** 17 small-batch (audit log append-only) ·
  retire-legacy none · 18 internal-columns · 19 instrumentation `sync_runs` · 20 admin portal audit
  index · response dashboard none · 21 people-directory. Each still takes the **next free number at
  build time**: its Step 0 asserts `db.MIGRATIONS[-1][0]` equals the predecessor in this list; on a
  mismatch the builder stops and reports (never renumbers a migration any database has run;
  `migrate()` skips recorded versions without comparing DDL). The same commit bumps every
  `list(range(1, N))` in `tests/test_store_contract.py` (found by grep).
- **`backend/views.py` order:** retire A2 -> B2 -> C2 -> D1 -> internal-columns Task 4 ->
  instrumentation Task 2 -> admin portal Task 2 -> response dashboard Task 3 -> people-directory.
- **Cross-plan interfaces (resolved):**
  - *Instrumentation* owns `backend/obs.py` (incl. `obs.record_view_build`, the only view-build
    counter), the `sync_runs` table, `POST /api/client-events`, and creates `backend/app_admin.py`
    (its Task 6 moves `/api/admin/health` and `/api/admin/metrics` out of `app.py` and adds
    `/api/admin/sync-runs`). It adds no page of its own. *Admin portal* extends `app_admin.py`, reads
    `obs.metrics()["views"]`, owns `?page=admin` / `pages/AdminPage.jsx`, the audit search index and
    `GET /api/admin/responses`. *Response dashboard* owns `GET /api/projects/{pid}/dashboard`,
    `backend/dashboard*.py`, `?page=dashboard`, and never touches `app_admin.py`.
  - Admin before dashboard: admin Task 4b (`/api/admin/responses`, reads `DashboardService`) and the
    Projects-overview headline numbers are built **right after dashboard Task 4** (in stage 6), not in
    stage 5. Admin Task 6 adds `?page=admin` to `App.jsx` / `ProjectSwitcher.jsx` first; dashboard
    Task 7 rebases onto it. Instrumentation Task 9 (its sections inside the portal) is built in stage
    5 right after admin Tasks 6-9; instrumentation Task 8 (`App.jsx` telemetry init) in stage 4.
  - Dashboard before people-directory: the dashboard creates `backend/nya_ball.py`
    (`STAMP_TOLERANCE`, `observed_entry`, `with_nya_since`, `ball_state`, `is_overdue`, `due_day`)
    and `Store.conditions_since` (its Task 1 / 3b); people-directory Task 9b imports them instead of
    defining them. The dashboard builds the `byEngineer` contract but, until people-directory, only
    its `{"column": null, "reason": "no_person_column"}` answer can occur (internal-columns phase 1
    refuses `person` columns); the Person / directory wiring (`people_map`, `directory_labels`,
    `people_tally.counts`, parity test `test_engineer_counts_match_people_tally`) is a
    people-directory task. The admin portal's People tab (`GET /api/admin/members`, Task 9 part)
    reads the directory, so it is built in stage 7 with people-directory (admin Q4 default "wait").
  - Retire-legacy C2/D1 land before stages 3-6, so no later plan builds: a `legacy_mode` 409
    branch, a `LegacyMode` error, a `mirror_config` filter, a `migrate-legacy` / `conditions_cli
    mode` guard or warning, a `catalog_source` cache-key element, a `legacy` arm of
    `loadFieldSource`, a `fieldList.json` entry, the admin "Increment rules" column, a
    `notAvailable: "legacy_mode"` answer, or a `legacy` view-build kind. `conditionsShadow` and the
    highlight shadow are already gone from admin health when instrumentation Task 6 moves the route
    (it moves what is there; `conditionsMode` stays one release as retire C2 says).
- **Live and deploy:** none in this build. Retire-legacy's live gates run on the local copy of live
  (`cadocmgr_dev` via `.env.local`), and each is listed again as a **Monday live re-check** before
  any merge to `main`. PRs to `main` are user steps after Monday, in build order (default split:
  `docs/TODO.md` "For Monday" item 1).

**For this plan (stage 4):** branch from `release/next2` after internal-columns merged into it.
Stage 4 builds Tasks 0-8 in order (Task 2 = `views.py`; Tasks 4-5 hot; Task 6 creates
`app_admin.py`). **Migration 19** (`sync_runs`): Task 4's gate is `db.MIGRATIONS[-1][0] == 18`. View
builds are counted by `how` in `hit|incremental|full` (anything else `other`): retire-legacy C2 has
removed the legacy view path, so there is no `legacy` kind. Admin health no longer has
`conditionsShadow` when Task 6 moves it. Task 9 (Operations sections inside the portal) runs in stage
5 right after admin portal Tasks 6-9; Task 10 runs with admin Task 10 at the end of stage 6. This
plan never merges to `main` alone (its UI lives in the portal; no dormant API): it ships with the
admin portal and the response dashboard (TODO "For Monday" item 1). Open questions Q9 and Q10 are
superseded by the build order.

## 1. Spec

### 1.1 Inventory: what exists today (read 2026-12-05)

| What | Where | Notes |
|---|---|---|
| Root logging | `backend/main.py:13-14` `basicConfig(INFO, "%(asctime)s %(levelname)s %(name)s: %(message)s")` | Text. A `logger.exception` traceback is many stdout lines; App Service turns each line into its own `AppServiceConsoleLogs` record (hard to query, more records). |
| uvicorn logs | `backend/main.py:16` `uvicorn.run(...)` with uvicorn's default `log_config` | uvicorn's own handlers (`propagate: False`), so its lines never get our format. `uvicorn.access` prints every request **including `/api/health` (health check every minute + availability test)**, duplicating the obs line. `RedactOAuthQuery` (`backend/app.py:178-189`, attached at `app.py:359-361`) masks OAuth codes in it. |
| Request log | `backend/obs.py:60-106` `RequestLogMiddleware` (outermost, `app.py:432`) | Pure ASGI. Request id from a sane `X-Request-Id` or new (`obs.py:55-57,68`), echoed back; route **template** (never raw path); one line `{"rid","method","route","status","ms"}` as the message of a text line (`obs.py:104-106`); WARNING when >= 8 s (`SLOW_REQUEST_MS`) or 5xx; `/api/health` not logged (`SKIP_LOG_ROUTES`). No project id, no percentiles. |
| Per-route counters | `obs.py:37-40, 89-102, 149-157` | count, errors (5xx), slow, total ms, max ms per (method, route). Avg + max only; reset on restart. |
| GC / RSS / threads | `obs.py:111-146` | GC pause totals per generation (no lock, by design `obs.py:122-124`). |
| Admin metrics | `backend/app.py:1079-1091` `GET /api/admin/metrics` (Admin) | `obs.metrics()`, `acc_stats.snapshot()` (ACC calls per project/method/path template/status, retries, rate limits: `backend/acc/stats.py`), pool stats, anyio thread limiter. No UI consumes it. |
| Admin health | `app.py:1064-1077` `GET /api/admin/health` (Admin) | Per project: syncable, connected, `sync_health`, conditions mode, highlight shadow counts. No UI consumes it. |
| Public health | `app.py:1048-1062` `GET /api/health` | Unauthenticated aggregate: `running`, last success times, `lastError` marker, `stale`, `version`, `db`. **Hole:** when the DB is down (`ok` False, `app.py:1052-1061`) the body is `_EMPTY_HEALTH` (`app.py:587-588`) with `"stale": false`, so the availability test's content match `"stale":false` **passes while the database is unreachable**. |
| Sync done line | `backend/runtime.py:52-58` `_log_sync_done` (called at `runtime.py:158`) | One JSON-in-text line per server-run sync: project, mode, status, changed, `durations_ms`, ACC calls by template. CLI runs (`backend/sync.py:2229-2311`) print the result JSON instead. TODO item 5 ("verify nightly full sync") greps these lines. |
| Scheduler line | `backend/scheduler.py:119-120` `scheduled %s sync for %s: %s, changed=%s` | Duplicates the sync done line for scheduled runs. |
| Sync state | `sync_state` table, one row per (project, kind), overwritten each run (`backend/pg_store.py:2480-2545`) | **Only the last run survives**: no history, no durations, no per-run error trail. `start_sync` marks a still-`running` row `interrupted` (`pg_store.py:2489-2492`). |
| View build timing | `views.py:2122-2127` (conditions: `hit|incremental|full`, evaluated / reused; the legacy line `views.py:1524-1525` is gone after retire-legacy C2) | Log lines only; no aggregate, no hit ratio. |
| Pre-warm | `views.py:1073-1104` | Log lines (`built N of M groups in X ms`). |
| Frontend errors | `frontend/src/components/ErrorBoundary.jsx:19-21` | `console.error` only. No `window.onerror` / `unhandledrejection`. Nothing reaches the server. |
| Frontend view timing | `frontend/src/hooks/useView.js:89-161` | 8 s budget then one 30 s retry ("Preparing"); timings never measured or reported. |
| Azure (`docs/ops/2026-12-04-azure-costs.md`) | | Availability test `cadocmgr-health` 2 locations / 10 min ($0.0005/run, ~$8.76/month), content match `"stale":false`; alert `cadocmgr-health-failing`; metric alerts `cadocmgr-memory-high` (plan memory > 90 %), `cadocmgr-http5xx` (> 10 / 5 min); diagnostic setting `cadocmgr-to-la`: AppServiceConsoleLogs + AppServiceHTTPLogs + AppServicePlatformLogs -> `projectfinder-logs` (shared with projectfinder, 30-day retention, **no daily cap**). LA ingestion ~$0 today (inside the 5 GB/month free tier; $2.76/GB after). |

### 1.2 Decisions

**D1. In-app metrics, not OpenTelemetry + Azure Monitor exporter (recommended).**

Assumptions (Task 0 replaces them with measured numbers; the conclusion holds within 3x either way):
~10 active users, 2,000-6,000 API requests/day; per project 84 scheduled incrementals + on-open refreshes
(<= ~100/day, 90 s debounce) + 1 full sync/day; ~100 ACC calls per incremental, 3,000-8,000 per full
sync (UCSF ~6,300 RFIs); 3-15 DB statements per request; thousands of upserts per full sync.

| | OpenTelemetry (`azure-monitor-opentelemetry` distro, auto-instrumented FastAPI + psycopg + requests/httpx + logging) | In-app (this plan) |
|---|---|---|
| Ingestion / day, 1 project, no sampling | requests 6k x ~1 KB = 6 MB; DB dependencies 6k x 10 x ~0.7 KB = 42 MB; sync ACC dependencies (84 x 100 + 8k) x ~0.8 KB = 13 MB; sync DB statements 20-50 MB; exported log records ~5 MB -> **~85-115 MB/day = 2.6-3.5 GB/month** | request lines 6k x ~300 B = 1.8 MB; sync done lines ~185 x 1.5 KB = 0.3 MB; hourly snapshot 24 x 3 KB = 0.07 MB; client errors < 0.1 MB -> **~2-2.5 MB/day = 0.06-0.08 GB/month** (the request line already exists today; net new ~0.5 MB/day) |
| 2 projects | ~5-7 GB/month: past the 5 GB free tier **shared with projectfinder**; $0-5.5/month at $2.76/GB, and it would hit a 0.1-0.2 GB/day workspace cap within hours of a full sync, silencing projectfinder's logs too | ~0.1 GB/month |
| With 10 % fixed-rate sampling | ~9-12 MB/day (fits), but low-traffic routes get a handful of samples/day (p95 meaningless) and 90 % of exceptions are sampled out | n/a: every request counted exactly, every error logged |
| Memory / CPU on B1 (80 % avg, 94-99 % daily peak memory) | distro + instrumentations + batch exporter: estimated +40-80 MB RSS, ~20-50 µs/span; real out-of-memory risk until B2 | +~100 KB (histograms); ~2-5 µs per request (Task 2 test budget: < 50 µs) |
| Percentiles | App Insights computes them (sampled) | fixed log-scale buckets: p50/p95/p99 exact to the bucket bound (e.g. "<= 600 ms") |
| Survives restart | yes (in LA) | sync runs yes (Postgres); request percentiles reset on deploy, but the hourly snapshot line keeps them in LA |
| Distributed traces | yes | no (request id joins log lines; sync run id joins sync log lines) |
| Multi-instance | yes | per instance (we run 1 instance; Basic has no slots) |

The in-app column above counts only request, sync done and snapshot lines. The JSON envelope (`ts, level,
logger, rid, run`) makes **every** existing line ~80-120 B bigger too (view-build line per view request,
pre-warm `built N of M` lines, sync warnings, scheduler lines), and `/api/client-events` POSTs would add their
own request lines. Mitigations in this plan: `/api/client-events` is in `SKIP_LOG_ROUTES` (still counted in the
histograms); the per-request view-build line drops to DEBUG for `hit` / `incremental` builds under
`SLOW_VIEW_BUILD_MS = 2000` (the counter carries them; `full` and slow builds stay INFO); a code-side
ceiling test keeps INFO lines per ordinary request <= 2. Task 0 measures volume **by logger** (parsed `logger`
key) so the real split replaces the estimate. Even at +50 % the app stays < 5 MB/day.

Recommendation: **in-app**. Revisit OpenTelemetry only when (a) the API runs on more than one instance, or
(b) we need cross-service traces; then turn it on behind `OTEL_ENABLED=1` with sampling 10-20 % and a
workspace daily cap agreed with projectfinder (open question Q1).

**D2. Structured logs:** every server log record becomes one JSON line:
`{"ts":"2026-12-05T18:03:11.412Z","level":"INFO","logger":"backend.request","msg":"request","rid":"…","project":"…","method":"GET","route":"/api/projects/{pid}/views/{view_id}/rows","status":200,"ms":412.3}`.
Structured fields go through `extra={"data": {...}}` and are merged at the top level with compact
separators, so `grep '"mode":"full"'` keeps working on sync done lines (TODO item 5). Tracebacks go into one
`"exc"` field (one LA record per error, max 8 KB). `LOG_FORMAT=json|text` (Settings; `json` default on the
server, `text` for local readability). `LOG_FORMAT=text` is also the documented **rollback lever**: an App
Setting change on `nya-cadocmgr-api` (restart, no deploy) returns every line to today's text shape if the JSON
switch breaks a saved query or triage recipe (runbook, Task 10; the TODO item 5 recipe is updated in Task 1's
commit, the same PR that switches the format). Logging is configured before `uvicorn.run`, so uvicorn's own
startup / bind-failure lines come out in the same format. CLIs keep their text format (humans read them).
Never logged: query strings, headers, bodies, user names/emails/oids, tokens, ACC response bodies (already the
rule, `app.py:452-456`, `runtime.py:52-54`). Project id **is** logged (few distinct values; needed to slice),
never shown in the UI.

**D3. Request ids everywhere:** `obs.request_id` (contextvar, `obs.py:35`) is injected into every record by a
logging filter, so the view-build line (`views.py:2124`) carries the request's `rid`. Sync threads set a
`sync_run` contextvar (the `sync_runs.id`) so their lines join the run row.

**D4. Latency percentiles in-process:** per (method, route template) a 21-bucket histogram
(bounds ms: 5, 10, 25, 50, 75, 100, 150, 250, 400, 600, 1000, 1500, 2500, 4000, 6000, 8000, 12000, 20000,
30000, 60000, +inf) for all-time and for a rolling hour (12 slots of 5 min). p50/p95/p99 reported as the
bucket's upper bound. Per-project request counts (n, 5xx, slow) are capped at 200 distinct project keys and
only counted for status < 400 or >= 500 (a made-up `pid` gives 404 and is not counted: bounded memory).
View builds counted by `how` (`hit|incremental|full`, anything else `other`; no `legacy` after retire C2) with their own
histogram (the response dashboard is not counted here; its route has its own request histogram); this is the
**only** view-build counter (the admin portal's `cache_stats` / Server tab read `obs.metrics()["views"]`, no
second `Counter` or lock on the view path). Exposed through the existing `/api/admin/metrics`; an hourly `metrics snapshot` log line (top 30 routes by count, their p50/p95,
view-build counts, client counts) keeps history across restarts in LA for ~3 KB/hour.

**D5. `sync_runs` table** (migration **19**, next free at build time after small-batch 17 and internal
columns 18; retire-legacy has none; the admin portal's audit index takes 20, people-directory 21; master
sequence):
one row per `run_sync` run that passed the pick check (server or CLI): started/finished, kind, trigger, status,
changed, counts, warnings (<= 20 x 300 chars), error (`MAX_ERROR_LEN`), durations_ms, ACC call total + by
template, app version, and the platform project id the run synced (`connector_settings.project_id` read at
`begin_sync_run`, shown as the platform project's name on the page) so history stays attributable if a
project is ever re-pointed. Ordering and paging are by `id` (monotonic with `started_at` for one project, since
runs of a project start under its sync lock); indexes `(project_id, id DESC)`, `(project_id, kind, id DESC)`,
`(project_id, kind, started_at)` for prune, and a partial `(project_id) WHERE status = 'running'` for the
interrupt sweep and the "stopped (no heartbeat)" check. **Stopped** (converge r1) is never judged from
`started_at` (a healthy full sync runs many minutes): a `running` row is stopped when it is not the newest run
of its (project, kind), or the matching `sync_state(project_id, kind)` row is not `running`, or its
`heartbeat_at` is NULL or older than `RUNNING_HEARTBEAT_SECONDS` (`store.py:56`) -- the same rule as
`sync_health` (`pg_store.py:2506-2509`). Table lists: in `db.DATA_TABLES` (test truncation);
**not** in `store.PROJECT_DATA_TABLES` (`register_existing` only counts those; history pins nothing) nor in
the platform-pinning check; **not** deleted by `unregister_existing` or `set_platform_project` (both keep the
project's other history rows, e.g. `rfis`, `review_decisions`, `audit_log`; `set_platform_project` refuses a
change once `sync_state` exists, and every run row implies a `sync_state` row). `scripts/local_db_refresh.py`
copies it like every non-scrubbed table (Admin-only data, local DB only). Inserted `running` at start
(under the sync lock), finished at the end; any older `running` row of the same project (incremental/full)
is marked `interrupted` when a new run begins (we hold the project's sync lock, so it is dead: a deploy or a
crash). Not a view input (never in `_GEN_ROWS` / `_GEN_CONTEXT`, `pg_store.py:274-286`), not a platform
pinning table (`app.py:624`). Retention: incremental/on-open rows 90 days, full rows 400 days, pruned by the
project's full sync once a day. Volume: <= ~200 rows/day/project x ~1.5 KB = 0.3 MB/day -> ~27 MB/project
at 90 days (Postgres is at 21 % of 32 GiB). Backfill CLIs are not recorded in v1 (they release the lock
between batches; their stdout result is the record).

**D6. Client reporting:** `POST /api/client-events` (signed-in users; **not** under `/api/projects/{pid}/`,
so `PrewarmOnWrite` never forgets a generation or kicks a pre-warm, `runtime.py:361-393`). Body: up to 20
events of kind `error | rejection | render | view_load`. Errors are scrubbed server-side (emails, JWTs,
UUIDs, long hex, `code=/state=` query values) and logged as WARNING `client error` + kept in a 50-entry ring
buffer for the admin page Server tab; `view_load` timings only update histograms (a load > 8 s is also logged at
INFO). Rate limits in-process: 30 events/min per user (token bucket keyed by oid hash, never logged),
600/min global, 16 KB body enforced while streaming (Content-Length > 16384 -> 413 before reading; otherwise
`request.stream()` is read and stopped past 16 KB -> 413; the limiter runs before parsing); over the rate
limit -> still 204, events dropped and counted (`client.dropped`), so the browser never retries. An event's
`projectId` is kept only when it is a project the signed-in user can view (a per-user set of viewable ids,
cached 60 s, from the same read `/api/projects` uses); otherwise it is stored as null, so made-up ids never
take per-project slots. The route is in `SKIP_LOG_ROUTES` (counted, no request line). No DB writes.

**D7. Health:** `/api/health` reports `"stale": true` when the database check fails (freshness cannot be
proven), plus `"ok": db and not stale`. It also reports `"stale": true` when a project **stopped syncing
without anyone choosing it**: status in `SYNCABLE_STATUSES` (`setup`/`active`, not archived), it has synced
before (a `sync_state` row of either kind exists: `store.get_sync_state(pid, "incremental")` or `"full"`),
and it is not syncable now (disconnected, unidentified, or no platform project). Today such a project drops
out of the aggregate (`app.py` `health()` keeps only `if syncable`), so a dead ACC refresh token
(`refresh_locked` -> store disconnects, audited `disconnected` by "system"; `acc/client.py` "refresh token
dead") or an ACC admin removing the integration leaves `"stale": false` while the project's numbers freeze.
The body gains an aggregate count `"disconnected": <n>` (no ids, names or accounts). A `setup` project that
never synced is not counted (no `sync_state` row). An Admin's deliberate disconnect of a synced project
also counts (loud by design; archive the project to silence it; Q11). The availability test keeps matching `"stale":false` (no Azure change
needed for the fix); `"ok":true` is the documented alternative match. Status stays 200 (the App Service health
check must not restart the instance for a sync problem or a DB outage it cannot fix).
No new paid alert rules: availability (DB down now included), memory > 90 %, Http5xx already exist. A log
search alert (~$0.50-1.50/month per rule depending on frequency; verify on the pricing page) is **not** added;
repeated sync errors already turn `stale` true within 30 min inside the sync hours
(`store.py:57,72-92`).

**D8. Operations sections in the admin portal (Admins), no page of its own:** one page `?page=admin` with
one header entry (admin portal plan). This plan adds: in the **project side sheet** a "Recent syncs" section
(last 14 days, filter by kind, paged; warnings / ACC breakdown loaded on row expand); on the **Projects tab** a
14-day full-sync "Changed" trend per project (TODO item 5; a loud marker over 100); in the **Server tab**
sections Requests (route, count, 5xx, slow, p50/p95/p99, last hour / since start), View builds (hit ratio, p95
by `how`), Browser (errors last hour + latest 50 scrubbed messages, view-load p50/p95 of `view` and `total`
server time, retried and timed-out share) and Process (uptime, memory, threads, pools, GC, ACC calls). Refresh
rules follow the portal: the Projects tab polls its overview every 60 s while visible, the trend's summary
every 5 min (sync cadence is 10 min), the side sheet loads on open, the Server tab refreshes by hand with
"Updated 12:03 PT". Times: `formatDateTime` (Pacific, " PT") as the tooltip/title, relative age ("12 min ago")
as visible text; durations through one helper ("412 ms", "1.2 s") in `lib/admin.js`. Narrow widths: wide
tables (Server routes, sync runs) in `overflow-x-auto` with a sticky first column; charts use `viewBox` with
width 100 %, and below `sm` the trend shows the last 7 days with "(wider screen for more)".

### 1.3 Invariants (Review Focus)
1. No instrumentation code writes Postgres on the request path; `view_generation` is unchanged by every new
   write (contract test in Task 4, route test in Task 7).
2. Request overhead: `obs._finish` + formatter < 50 µs per request (timing test, Task 2).
3. Bounded memory: route keys bounded by templates (+ `unmatched`), project keys capped at 200, ring buffer 50,
   rate-limit buckets evicted after 10 min idle (Tasks 2, 7).
4. A failing metric, sync-run write or client report never fails the request or the sync (Tasks 5, 7, 8).
5. No ids in UI (project names in the portal sections); no PII in logs (scrub tests, Tasks 1, 7).
6. LA ingestion stays < 5 MB/day for this app (Task 0 baseline, Task 10 re-measure); INFO lines per ordinary
   request <= 2 (ceiling test, Task 2).
7. Every new `/api` route has a `PROTECTED` row in `tests/test_app.py` (route-coverage test) plus an Admin
   positive test for Admin-only routes (Tasks 6, 7).

---

## 2. Global Constraints
- Migration: **19**, checked as next free at build time (Task 4 Step 0 asserts `db.MIGRATIONS[-1][0] == 18`;
  master sequence at the top). Expand only (`tests/test_migrations_lint.py`;
  rule for migrations after 16, `CLAUDE.md`). Update every `list(range(1, N))` in
  `tests/test_store_contract.py` in the same commit. Never edit an applied migration.
- Hot files (`backend/sync.py`, `backend/pg_store.py`, `backend/store.py`, `backend/db.py`, `tests/fakes.py`,
  `tests/test_store_contract.py`) only in Tasks 4 and 5, which run **after** small-batch, retire-legacy A-D
  and internal columns merged into `release/next2`, and before the admin portal's Task 3 and the response
  dashboard's Task 3b (master sequence). Tasks 1-3 and 6-9 are free of hot files, except: Task 2 edits
  `backend/views.py` at two log lines and takes its slot in the views.py order (after internal-columns
  Task 4, before admin portal Task 2; rebase, do not share a worktree).
- Branches: every task branches from **`release/next2`** after the previous task merged into it, and
  merges back into it. Instrumentation + admin portal + response dashboard go to `main` as one PR after
  Monday (= deploy), once all are complete and switched on (no dormant pushes: every task ships enabled;
  this plan's UI lives in the portal, so it never merges to `main` alone with an API no page reads).
  `LOG_FORMAT=text` is the rollback lever for the log format (App Setting, restart, no deploy), not a feature
  flag.
- Commit only on a green `poetry run pytest -n auto` (no `PG_TEST_DB` in the environment). Per change run
  only the Postgres variants of touched test files (local DB, no `-n`).
- **Postgres runs from a worktree** (worktrees under `.claude/worktrees/` have no `.env.local`, and agent
  Bash calls keep no exported variables; without both variables the `pg_store` fixture skips with
  "PG_TEST_DB not set" / "Postgres store unavailable", `tests/conftest.py`, and the run reads green having
  run nothing). This plan's own test DB is `cadocmgr_test_instr` (parallel plans never share
  `cadocmgr_test`, which is wiped per test). Create it once as the app role (it has `CREATEDB`):
  `PGPASSWORD=<PG_PASSWORD from the main checkout's .env.local> createdb -h localhost -p <PG_PORT> -U cadocmgr_app cadocmgr_test_instr`.
  Every Postgres command names both variables inline, never exported, no `-n`:
  `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local PG_TEST_DB=cadocmgr_test_instr poetry run pytest tests/<file>.py -rs`
  (e.g. `tests/test_store_contract.py tests/test_sync.py` for Tasks 4-5). The fast suite is
  `ENV_FILE=<same path> poetry run pytest -n auto` (no `PG_TEST_DB` inline; the file's value is ignored
  under `-n`). **Acceptance:** the `-rs` summary must show 0 skips whose reason is "PG_TEST_DB not set" or
  "Postgres store unavailable" (or any other Postgres-fixture skip); any such skip fails the step, it is not
  a pass. The same holds for the new-migration checks (`sync_runs`) and `-m timing` Postgres tests.
  Timing tests carry `@pytest.mark.timing` (skip under `-n`; run with `-m timing`).
- Frontend: impeccable + taste skills; `npm run lint`, `npx vitest run`, `npm run build` green.
- Review tier: feature -> one Codex + one Claude review in parallel on the complete branch.
- Never run code from this branch against the live DB (migration); Azure changes only with the user's OK.

## 3. File map
| File | Change |
|---|---|
| `backend/logfmt.py` | **new**: `JsonFormatter`, `TextFormatter`, `install_record_factory()`, `configure(fmt)` |
| `backend/api_deps.py` | `syncable_health(store)` hoisted here from the `_add_routes` closure (Task 6), shared by `/api/health` (`app.py`) and `app_admin.py` |
| `backend/main.py` | configure logging from Settings; `uvicorn_kwargs()` (`log_config=None`, `access_log=False`) |
| `backend/settings.py` | `log_format` (`LOG_FORMAT`) |
| `backend/obs.py` | histograms, rolling hour, per-project counters, view-build counters, client aggregates, snapshot thread, `Server-Timing`, `sync_run` contextvar |
| `backend/app.py` | health fix; CORS `expose_headers`; `/api/admin/health` + `/api/admin/metrics` moved out (once, Task 6); calls `add_admin_routes(app)` and `add_client_event_routes(app)`; lifespan starts snapshot thread |
| `backend/app_admin.py` | **new** (created by this plan; the admin portal extends it): `/api/admin/health`, `/api/admin/metrics` (moved unchanged; they import `api_deps.syncable_health`, which `/api/health` in `app.py` keeps using), `/api/admin/sync-runs`, `/api/admin/sync-runs/summary`, `/api/admin/sync-runs/{run_id}` (declared in that order) |
| `backend/client_events.py` | **new**: pydantic models, scrubber, rate limiter, bounded body reader, `add_client_event_routes(app)` (`POST /api/client-events`) |
| `backend/views.py` | two calls `obs.record_view_build(...)` next to the existing log lines (`views.py:1524`, `:2122-2127`); the conditions line drops to DEBUG for non-slow `hit`/`incremental` |
| `tests/test_app.py` | `PROTECTED` rows for the new routes; `_template` substitution for `sync-runs/<id>` |
| `backend/runtime.py` | `_log_sync_done` via `extra`; triggers; run id contextvar; acc stats onto the run row; prune after full |
| `backend/scheduler.py` | pass `trigger="scheduled"`; drop the duplicate line at 119 to DEBUG |
| `backend/db.py`, `store.py`, `pg_store.py`, `tests/fakes.py` | `sync_runs` table + 5 store methods |
| `backend/sync.py` | `_run_locked` begins/finishes the run row; `run_sync(trigger=...)`; CLI acc numbers |
| `frontend/src/lib/telemetry.js` | **new**: queue, scrub, dedupe, flush, `parseServerTiming` |
| `frontend/src/lib/api.js` | `opts.onResponse`, `opts.keepalive` |
| `frontend/src/hooks/useView.js` | view-load timing |
| `frontend/src/components/ErrorBoundary.jsx`, `frontend/src/main.jsx` | report errors / global handlers |
| (none: converge r2) | the Operations UI (Recent syncs, Changed trend, Server tab sections) is built by the admin portal's Tasks 7 and 9 (one owner, one set of files); this plan's Task 9 only checks the data contract and fills test gaps in the portal's files after they merge. The Server tab reads `GET /api/admin/server`; `/api/admin/metrics` stays raw JSON for ops |
| `docs/runbooks/observability.md` | **new**: KQL queries, alert map, how to read the page |
| `CLAUDE.md`, `docs/TODO.md` | env var, routes, table, item 5 recipe |

---

## 4. Tasks

### Task 0: Baseline (read-only, no code)

**Files:** none (numbers go into Task 10's runbook).

- [ ] **Step 1:** With the user's OK (read-only Azure), measure this app's LA ingestion for 7 days:
  ```bash
  MSYS_NO_PATHCONV=1 az monitor log-analytics query -w <projectfinder-logs workspace guid> --analytics-query \
   "union AppServiceConsoleLogs, AppServiceHTTPLogs, AppServicePlatformLogs | where TimeGenerated > ago(7d) \
    | where _ResourceId has 'nya-cadocmgr-api' | summarize MB=sum(_BilledSize)/1048576.0, rows=count() by Type, bin(TimeGenerated, 1d)"
  ```
  and by logger (text lines today: the third token of `ResultDescription` is the logger name):
  ```kusto
  AppServiceConsoleLogs | where TimeGenerated > ago(7d) | where _ResourceId has 'nya-cadocmgr-api'
  | extend logger = extract(@"^\S+ \S+ \S+ (\S+):", 1, ResultDescription)
  | summarize MB=sum(_BilledSize)/1048576.0, rows=count() by logger | order by MB desc
  ```
- [ ] **Step 2:** Request volume: as an Admin, `GET /api/admin/metrics` on calog; record the sum of `routes[].n`
  per uptime hour, and the ACC calls of one incremental and one full sync from the latest `sync done` lines.
- [ ] **Step 3:** Put the measured numbers in place of the D1 assumptions in the runbook draft. If
  AppServiceHTTPLogs is > 50 % of the volume, note it for Q2.

**What can go wrong:** the workspace query needs reader rights on `projectfinder-logs` -> fall back to the
Azure portal "Usage and estimated costs" blade; Task 0 never blocks Tasks 1-9 (D1 holds within 3x).

---

### Task 1: JSON log formatter, request/run ids on every line, uvicorn cleanup

**Files:**
- Create: `backend/logfmt.py`, `tests/test_logfmt.py`
- Modify: `backend/main.py:11-17`, `backend/settings.py` (new field), `backend/obs.py:104-106`,
  `backend/runtime.py:52-58`

**Interfaces:**
- `logfmt.JsonFormatter(logging.Formatter)`: `format(record) -> str` (one line; keys `ts, level, logger, msg,
  rid?, run?, exc?` + `record.data` merged; a `data` key colliding with a base key is prefixed `data_`;
  non-JSON values via `default=str`; total line capped at 16 KB, `exc` at 8 KB, with `"truncated":true`).
- `logfmt.install_record_factory() -> None` (Round 3; replaces the earlier `ContextFilter`): wraps
  `logging.getLogRecordFactory()` once (idempotent: a module flag, and the wrapper is not wrapped again) so
  **every** record, from any logger (`backend.*`, `uvicorn.error`, third-party), gets `record.rid =
  obs.request_id.get()` and `record.run = obs.sync_run.get()` (new contextvar in obs; both default `None`)
  **when it is created**, in the thread that logs it. Why not a filter: a filter on the root logger never
  runs for records propagated from child loggers (Python only consults the originating logger's filters
  plus each handler's), and pytest's `caplog` handler would carry no filter, so record-attribute tests
  would fail. Called from `logfmt.configure` **and** at import of `backend.obs` (so tests that never call
  `configure` still see `rid` / `run` on caplog records). A record created with `extra={"rid": ...}` would
  raise `KeyError` ("Attempt to overwrite 'rid' in LogRecord"): no code passes `rid` / `run` in `extra`
  (only the single `data` key is used), tested.
- `logfmt.TextFormatter(logging.Formatter)`: used for `LOG_FORMAT=text` (the rollback lever). Today's
  format `%(asctime)s %(levelname)s %(name)s: %(message)s`, plus `" " + json.dumps(record.data,
  separators=(",", ":"), sort_keys=True, default=str)` appended when the record has `data`. Since Task 1
  moves the request, `sync done` and `metrics snapshot` payloads out of the message into `extra={"data":
  ...}`, a plain `%(message)s` formatter would print only `backend.runtime: sync done` and silently drop
  project, mode, status, changed, durations and ACC calls; with this formatter a text `sync done` line reads
  as today (`... sync done {"acc":...,"mode":"full",...}`), so TODO item 5's grep works in both formats.
- `logfmt.configure(fmt: str) -> None`: idempotent root setup (one StreamHandler to stdout, INFO;
  `JsonFormatter` for `json`, `TextFormatter` for `text`; calls `install_record_factory()`; adds no logger
  filter). Formatters read `record.rid` / `record.run` with `getattr(record, ..., None)` (records made
  before the factory was installed lack them).
- `main.uvicorn_kwargs(settings) -> dict`: `{"factory": True, "host": ..., "port": ..., "log_config": None,
  "access_log": False}`.
- `Settings.log_format: str` from `LOG_FORMAT` (`json` default; `text` allowed; anything else -> startup
  error naming the variable, like the other Settings checks).

- [ ] **Step 1: Write failing tests** (`tests/test_logfmt.py`):
  - `test_json_line_has_base_keys_and_merged_data`
  - `test_data_key_collision_is_prefixed`
  - `test_exception_is_one_line_with_exc_field_truncated_at_8kb`
  - `test_line_capped_at_16kb_and_marked_truncated`
  - `test_rid_from_request_contextvar_and_run_from_sync_contextvar`
  - `test_child_logger_records_carry_rid_and_run` (Round 3: with the contextvars set, a record logged on
    `logging.getLogger("backend.views")` and one on `uvicorn.error` both have `record.rid` / `record.run`
    as seen by caplog **and** in the formatted JSON line; this is the case a root-logger filter misses)
  - `test_record_factory_installed_once` (`configure` twice + importing obs: one wrapper, records still
    built; the original factory is called exactly once per record)
  - `test_rid_absent_outside_request_is_omitted` (no contextvar: `rid` / `run` keys left out of the JSON
    line, no `"rid":null`)
  - `test_text_format_unchanged_when_log_format_text` (a record without `data` is byte-for-byte today's line)
  - `test_text_format_sync_done_keeps_payload` (`configure("text")`, `_log_sync_done("p","full",{...},{})`:
    the line contains `sync done` and the literal `"mode":"full"`, `"project":"p"`, `"changed":`)
  - `test_text_format_request_line_keeps_route_and_ms` (`configure("text")`, one request through the
    middleware: the line contains `"route":` and `"ms":`)
  - `test_uvicorn_kwargs_disable_access_log_and_own_log_config`
  - `test_settings_rejects_unknown_log_format`
  - `test_main_configures_logging_before_uvicorn_run` (monkeypatch `uvicorn.run` to log
    `logging.getLogger("uvicorn.error").error("bind failed")`; the captured stdout line is JSON with
    `"logger":"uvicorn.error"`: proves `logfmt.configure` ran first and uvicorn lines propagate)
  - `test_sync_done_line_greppable_mode_full` (formats `_log_sync_done("p","full",{...},{})` and asserts the
    literal substrings `"msg":"sync done"` and `"mode":"full"` are in the line: TODO item 5's grep)
  - in `tests/test_obs.py`: `test_request_line_is_structured_record` (caplog record has `data` with `rid,
    method, route, status, ms, project`), `test_project_id_logged_from_path_params`,
    `test_rid_reaches_sync_endpoint_logs` (a sync `def` route logs; the record's `rid` equals the response
    `x-request-id`: proves anyio copies the contextvar into the worker thread)
- [ ] **Step 2:** `poetry run pytest tests/test_logfmt.py tests/test_obs.py -q` -> FAIL.
- [ ] **Step 3: Implement.** `obs._finish` logs `logger.log(level, "request", extra={"data": {...}})`; add
  `project = (scope.get("path_params") or {}).get("pid")` read in the middleware's `finally` (Starlette's
  router updates the shared scope in place; same mechanism as `_route_template`, `obs.py:46-49`), only when it
  matches `store.PROJECT_ID_RE`. `_log_sync_done` -> `logger.info("sync done", extra={"data": line})`.
  `obs` declares `request_id` / `sync_run` contextvars and calls `logfmt.install_record_factory()` at import
  (`logfmt` imports `obs` lazily inside the factory, or `obs` owns the contextvars and `logfmt` imports them;
  no import cycle either way: `logfmt` must not import `obs` at module level if `obs` imports `logfmt`).
  `main.main()`: `settings = Settings.from_env(); logfmt.configure(settings.log_format);
  uvicorn.run("backend.app:create_app", **uvicorn_kwargs(settings))`. Keep `RedactOAuthQuery` (harmless; a
  re-enabled access log stays safe).
- [ ] **Step 4:** tests pass; `poetry run pytest -n auto` green. In the same commit update `docs/TODO.md`
  item 5's recipe to `grep '"msg":"sync done"' | grep '"mode":"full"'` (plus the `LOG_FORMAT=text` rollback
  note), so the recipe and the format change ship together.
- [ ] **Step 5: Commit** `feat(obs): JSON log lines with request and sync-run ids; drop duplicate uvicorn access log`

**What can go wrong:**
- *TODO item 5's grep breaks* -> the merged-top-level design keeps `"mode":"full"` literal; test
  `test_sync_done_line_greppable_mode_full`; the recipe is updated in this task's commit (Step 4).
- *The JSON switch breaks a saved query or triage step after deploy* -> set the App Setting `LOG_FORMAT=text`
  (restart, no deploy); runbook (Task 10) documents it. The text format keeps every structured payload
  (`TextFormatter` appends `record.data` as compact JSON; tests `test_text_format_sync_done_keeps_payload`,
  `test_text_format_request_line_keeps_route_and_ms`), so the rollback drops no data.
- *Lines logged before Settings load (`settings.py:72-73` warning)* -> still printed by logging's last-resort
  handler as today; documented, not changed.
- *`log_config=None` loses uvicorn startup/error lines* -> they propagate to root and come out as JSON;
  `test_uvicorn_kwargs_...` + a manual `poetry run python -m backend.main` smoke check (look for the
  "Uvicorn running" line as JSON).
- *anyio does not copy the contextvar to worker threads* -> `test_rid_reaches_sync_endpoint_logs` catches it;
  fallback: set the rid in a tiny dependency that runs in the worker (`api_deps.py`), no route changes.
- *A log call passes `extra` keys that clash with LogRecord attributes* -> only the single `data` key is used.
- *rid / run missing on lines from child loggers* (a root-logger filter only sees records logged on root)
  -> set at record creation by the record factory, not by a filter; `test_child_logger_records_carry_rid_and_run`.
- *Another library replaces the record factory later* -> none in our dependency set does today; the factory
  test fails if a later import overrides it (it checks records from a fresh `logging.getLogger(...)` after
  importing `backend.app`).

---

### Task 2: Latency histograms, view-build counters, hourly snapshot, Server-Timing

**Files:**
- Modify: `backend/obs.py` (counters `obs.py:37-40`, `_finish` `obs.py:89-106`, `metrics()` `obs.py:149-157`,
  middleware `send_wrapper` `obs.py:74-80`), `backend/views.py:1524` and `views.py:2124` (one call each),
  `backend/app.py:356-361` (lifespan starts/stops the snapshot thread), `backend/app.py:416-423` (CORS
  `expose_headers=["Server-Timing", "X-Request-Id"]`)
- Test: `tests/test_obs.py`, `tests/test_app.py`

**Interfaces:**
- `obs.BUCKETS_MS: tuple[float, ...]` (the 21 bounds of D4); `obs.Histogram` (`add(ms)`,
  `percentile(q) -> float | None`, `merge(other)`, `to_list()`).
- `obs.record_view_build(how: str, ms: float) -> None` (`how` in `hit|incremental|full`, else `other`).
- `obs.record_client_view_load(project: str | None, outcome: str, ms: float, retried: bool) -> None` and
  `obs.record_client_error() / obs.record_client_dropped(n)` (used by Task 7).
- `obs.metrics()` adds per route `p50_ms, p95_ms, p99_ms, hour: {n, errors, p50_ms, p95_ms, p99_ms}`;
  top-level `projects: [{project, n, errors, slow}]` (ids: Admin API only; the page maps them to names),
  `views: {how: {n, p50_ms, p95_ms}}`, `client: {...}`.
- `obs.start_snapshot_logger(every_s=3600) -> Callable[[], None]` (daemon thread; returns stop).
- Response header on every HTTP response: the middleware (outermost, outside `CompressResponses`) adds
  `Server-Timing: total;dur=<ms to headers, 1 decimal>` on `http.response.start`. It is named `total`, not
  `app`, because it includes gzip time (level 6, ~24 ms per 3 MB view); the route-level `view;dur=` entries
  (`app.py:986`, `app_conditions.py:747`) stay and keep meaning build time. The middleware **appends** to an
  existing `server-timing` header value (`view;dur=412.0, total;dur=440.3`) instead of adding a second header,
  so one header carries a comma-separated list either way.
- `SKIP_LOG_ROUTES` gains `/api/client-events` (still counted). `SLOW_VIEW_BUILD_MS = 2000`: the conditions
  view-build line (`views.py:2122-2127`) logs at DEBUG for `hit` / `incremental` under it, INFO otherwise
  (`full`, slow); the counter records every build.

- [ ] **Step 1: Write failing tests:**
  - `test_histogram_percentiles_report_bucket_upper_bound`
  - `test_histogram_overflow_bucket_reports_max_seen`
  - `test_rolling_hour_drops_slots_older_than_60_min` (monkeypatch `obs._now_slot`)
  - `test_project_counters_capped_at_200_and_skip_403_404`
  - `test_record_view_build_counts_by_how_and_unknown_is_other`
  - `test_metrics_reports_percentiles_per_route_and_last_hour`
  - `test_server_timing_total_on_every_response`
  - `test_server_timing_appends_total_to_route_view_entry` (a view rows response has exactly one
    `server-timing` header whose value lists `view;dur=` then `total;dur=`)
  - `test_view_build_line_debug_for_fast_hit_info_for_full_and_slow`
  - `test_info_lines_per_request_at_most_two` (a conditions-mode view rows request and a project GET: caplog
    INFO+ records per request <= 2)
  - `test_client_events_route_counted_not_logged`
  - `test_snapshot_logger_emits_one_line_with_top_routes` (every_s tiny; asserts `msg == "metrics snapshot"`,
    at most 30 routes, line < 16 KB)
  - `@pytest.mark.timing test_finish_and_format_cost_under_50us` (10,000 `_finish` calls + JsonFormatter on a
    real handler to `io.StringIO`; mean < 50 µs)
  - `tests/test_app.py`: `test_admin_metrics_includes_percentiles_views_and_client` (extends
    `test_admin_metrics_requires_admin_and_reports_counters`, `tests/test_app.py:3278`),
    `test_cors_exposes_server_timing_and_request_id`,
    `test_view_rows_request_records_view_build` (a conditions-mode view request -> `views` count +1 with
    `how` `full`, second identical request `hit`)
- [ ] **Step 2:** run -> FAIL.
- [ ] **Step 3: Implement.** All counters stay under the existing `_lock` (one dict lookup + `bisect` on 21
  floats + list increment). The rolling hour = 12 slot histograms keyed `int(time.time() // 300) % 12`, each
  tagged with its slot number and zeroed when a write finds an older tag. The GC callback keeps its lock-free
  design (`obs.py:122-124`); the snapshot thread takes `_lock` only inside `metrics()`. In `views.py` call
  `obs.record_view_build(how, duration_ms)` right after each existing log call; the conditions line's level
becomes `logging.DEBUG if how in ("hit", "incremental") and duration_ms < SLOW_VIEW_BUILD_MS else
logging.INFO` (no other logic change).
- [ ] **Step 4:** green (fast suite; `poetry run pytest tests/test_obs.py -m timing`).
- [ ] **Step 5: Commit** `feat(obs): per-route latency percentiles, view-build counters, hourly snapshot, Server-Timing`

**What can go wrong:**
- *Lock contention on the request path* -> the work under `_lock` is O(1) and bounded; timing test enforces it.
- *GC callback deadlock (the R-series fix, `obs.py:122-124`)* -> histograms never allocate under the GC
  callback; existing `test_gc_during_metrics_lock_does_not_deadlock` still runs.
- *Snapshot thread dies silently* -> body wrapped in `try/except` + `logger.exception`; loop continues; the
  thread is daemon and stopped in lifespan teardown (no hang on shutdown).
- *Percentiles misleading on streamed downloads* -> attachment routes keep `SLOW_EXEMPT_MARK` handling; the
  page labels them "download (time to last byte)".
- *Server-Timing leaks internals* -> numbers only (`view;dur=`, `total;dur=`), no names.
- *`total` read as build time* -> named `total` and labelled "Server total (incl. compression)" in the Server
  section, next to "View build".

---

### Task 3: Health: database down must read as unhealthy

**Files:** Modify `backend/app.py:1048-1062` (and `_EMPTY_HEALTH` `app.py:587-588` untouched). Test:
`tests/test_app.py`.

- [ ] **Step 1: Write failing tests:**
  - `test_health_db_down_reports_stale_and_not_ok` (DbState.ensure -> False: body `stale: true, ok: false,
    db: false`, status 200)
  - `test_health_db_check_exception_reports_stale` (store.sync_health raises)
  - `test_health_ok_true_when_db_up_and_fresh`
  - `test_health_body_has_no_project_ids` (keep `test_health_aggregate_has_no_project_ids`,
    `tests/test_app.py:505`, green)
  - `test_health_stale_when_active_project_disconnected` (fake store: an `active` project with a fresh
    `sync_state` row, then its identity marked disconnected as `refresh_locked` does: body `stale: true,
    ok: false, disconnected: 1`, no project id or name in the body)
  - `test_health_setup_project_not_counted` (a `setup` project, never synced, not connected:
    `disconnected: 0`, `stale` false when the other projects are fresh)
  - `test_health_archived_project_not_counted` (archived project with sync history, disconnected:
    `disconnected: 0`)
- [ ] **Step 2:** FAIL. **Step 3:** in the `if ok:` branch, from the existing `_syncable_health(store)` list (still the `_add_routes` closure here; Task 6 hoists it to
  `api_deps.syncable_health` and this code follows it)
  count `disconnected = sum(1 for p, _, syncable in rows if not syncable and p.get("status") in
  SYNCABLE_STATUSES and (store.get_sync_state(p["id"], "incremental") or store.get_sync_state(p["id"],
  "full")))` (inside the same `try`, so a read failure is the DB-down case); after computing `out`,
  `if not ok or disconnected: out = {**out, "stale": True}`; return `{**out, "disconnected": disconnected,
  "version": APP_VERSION, "db": ok, "ok": ok and not out["stale"]}` (`disconnected` 0 when the DB is down).
- [ ] **Step 4:** green. Postgres variant of `tests/test_app.py` health tests if it has a `pg_store` variant
  (Global Constraints command). **Step 5: Commit** `fix(health): database down or a synced project
  disconnected reads as stale, add ok`
- Runbook line (Task 10): "`cadocmgr-health-failing` fires when the database is unreachable, a project's
  syncs are stale, or a project that synced before is no longer connected (`"disconnected": n` in the body):
  open the admin page, find the project marked Not connected, reconnect ACC on its setup page (check the
  owner's ACC Custom Integrations still lists our APS client id), or archive it if it was retired."

**What can go wrong:**
- *Deploy restarts now fail one availability run* -> they already did (the site is down during a B1 restart);
  the alert needs 2 of 2 locations over 15 min, unchanged.
- *App Service health check restarts the instance on DB outages* -> status stays 200 (test asserts), so no
  restart loop.
- *A fresh project (no full sync yet) makes `stale` true* -> unchanged behavior (only syncable projects count
  for freshness; a never-synced `setup` project is not counted as disconnected either).
- *Health gets slower (every minute + availability test)* -> two indexed `sync_state` reads per
  non-syncable project only (syncable ones already read it through `sync_health`); bounded by project count.
- *An intentional disconnect alerts* -> by design (loud failure); archive the project or reconnect; Q11.

---

### Task 4: `sync_runs` table and store methods (hot files; after 17, retire-legacy A-D and 18 merged; adds 19)

**Files:**
- Modify: `backend/db.py` (new `_MIGRATION_SYNC_RUNS`, `MIGRATIONS` list `db.py:627-645`, `DATA_TABLES`
  `db.py:647-652`), `backend/store.py` (Protocol next to `start_sync`/`finish_sync`, `store.py:1596-1602`),
  `backend/pg_store.py` (next to sync state, `pg_store.py:2463-2545`), `tests/fakes.py`
- Test: `tests/test_store_contract.py` (bump `list(range(1, N))`), `tests/test_migrations_lint.py` (unchanged,
  must pass)

**Migration 19 (next free number at build time: re-read `db.MIGRATIONS`, assert the last is 18; the admin
portal's audit index takes 20):**
```sql
CREATE TABLE sync_runs (
    id           bigserial PRIMARY KEY,
    project_id   text NOT NULL,
    platform_project_id text,                -- connector_settings.project_id at begin
    kind         text NOT NULL,              -- incremental | full
    trigger      text NOT NULL DEFAULT 'unknown',
    status       text NOT NULL DEFAULT 'running',  -- running|ok|warning|error|interrupted
    started_at   timestamptz NOT NULL,
    finished_at  timestamptz,
    changed      int,
    counts       jsonb NOT NULL DEFAULT '{}',
    warnings     jsonb NOT NULL DEFAULT '[]',
    error        text,
    durations_ms jsonb NOT NULL DEFAULT '{}',
    acc_calls    int,
    acc          jsonb,
    app_version  text
);
CREATE INDEX sync_runs_project_id ON sync_runs (project_id, id DESC);            -- list, keyset
CREATE INDEX sync_runs_project_kind_id ON sync_runs (project_id, kind, id DESC);  -- list by kind
CREATE INDEX sync_runs_project_kind_started ON sync_runs (project_id, kind, started_at); -- prune, summary
CREATE INDEX sync_runs_running ON sync_runs (project_id) WHERE status = 'running'; -- sweep, stopped check
```
Table lists: add `"sync_runs"` to `db.DATA_TABLES` (`db.py:647-652`; `truncate_all` / test isolation). Do
**not** add it to `store.PROJECT_DATA_TABLES` (`store.py:101`, only counted by `register_existing`), to the
platform-pinning check, or to the delete lists of `unregister_existing` (`pg_store.py:636`) /
`set_platform_project` (`pg_store.py:733`): run history is kept under the project id like `rfis`,
`review_decisions` and `audit_log` are.

**Interfaces (Store protocol + both implementations):**
- `begin_sync_run(project_id, kind, trigger, app_version) -> int` (inserts `running` at `self.now()` with
  `platform_project_id` read from the project's `connector_settings` in the same statement; in the same
  transaction marks other `running` rows of this project with kind in (incremental, full) as `interrupted`,
  `finished_at = now`; the sweep uses the partial index)
- `finish_sync_run(run_id, status, changed, counts, warnings, error, durations_ms) -> None` (warnings
  truncated to 20 x 300 chars; error to `MAX_ERROR_LEN`)
- `set_sync_run_acc(run_id, total: int, by_template: dict[str, int]) -> None`
- `list_sync_runs(project_ids: list[str] | None, kind: str | None, limit: int, before_id: int | None)
  -> list[dict]` (newest first: `ORDER BY id DESC`, keyset `id < before_id`, served by the `(project_id[,
  kind], id DESC)` indexes; limit clamped 1..200; **display columns only**: id, project, platform project,
  kind, trigger, status, started/finished, changed, error, acc_calls, app_version, warning count, and
  `stopped: bool` (D5 rule, computed in the same statement: `LEFT JOIN sync_state ss ON (ss.project_id,
  ss.kind) = (r.project_id, r.kind)` plus `r.id <> (SELECT max(id) FROM sync_runs WHERE project_id =
  r.project_id AND kind = r.kind)`, with `now` from `self.now()`; never from `started_at`). The fake
  orders, pages and computes `stopped` the same way from its `sync_state` dict.)
- `get_sync_run(run_id) -> dict | None` (one row with `counts`, `warnings`, `durations_ms`, `acc`: loaded on
  row expand)
- `sync_run_summary(project_ids, since, tz="America/Los_Angeles") -> list[dict]` (aggregated **in SQL**, one
  statement: `SELECT project_id, date_trunc('day', started_at AT TIME ZONE tz) AS day, kind, count(*),
  count(*) FILTER (WHERE status = 'error'), sum(changed) FILTER (WHERE kind = 'full'),
  percentile_disc(0.95) WITHIN GROUP (ORDER BY finished_at - started_at) ... WHERE started_at >= since
  GROUP BY 1, 2, 3`; the fake computes the same in Python)
- `prune_sync_runs(project_id, now) -> int` (incremental older than 90 days, full older than 400 days)

- [ ] **Step 1: Write failing contract tests** (both stores):
  - `test_sync_run_begin_finish_roundtrip`
  - `test_begin_sync_run_marks_previous_running_interrupted_same_project_only`
  - `test_sync_run_warnings_and_error_truncated`
  - `test_list_sync_runs_newest_first_keyset_and_filters` (pages by id; the second page starts below the
    first page's last id; filters by project and kind)
  - `test_list_sync_runs_returns_display_columns_only` / `test_get_sync_run_has_detail_fields`
  - `test_sync_run_summary_daily_counts_errors_changed_and_p95_pacific_days` (a run at 23:30 PT counts on
    that Pacific day, not the UTC one)
  - `test_begin_sync_run_records_platform_project_id`
  - `test_list_sync_runs_long_running_with_fresh_heartbeat_not_stopped` (converge r1: a `running` full run
    whose `started_at` is 30 min old and whose `sync_state(full)` is `running` with `heartbeat_at` 10 s old
    -> `stopped` false) and `test_list_sync_runs_stopped_when_heartbeat_old_or_state_not_running_or_superseded`
    (heartbeat 121 s old -> true; `sync_state` `ok` -> true; a newer run of the same kind -> true)
  - `test_truncate_all_clears_sync_runs`
  - `test_unregister_existing_keeps_sync_runs` and `test_sync_runs_not_in_project_data_tables`
  - `test_prune_sync_runs_keeps_full_400_days_incremental_90`
  - Postgres only: `test_sync_runs_indexes_exist` (`pg_indexes` has the four indexes, incl. the partial one)
  - `test_sync_run_writes_do_not_move_view_generation` (`view_generation(pid)` equal before/after begin +
    finish + acc + prune)
  - `test_sync_runs_do_not_pin_platform_project` (a project with only `sync_runs` rows can change its pick)
  - `test_migrations_list_includes_sync_runs` (the bumped `list(range(1, N))`)
- [ ] **Step 2:** `poetry run pytest tests/test_store_contract.py -q` (fake) -> FAIL; then Postgres variant
  `poetry run pytest tests/test_store_contract.py` (local DB, no `-n`) -> FAIL.
- [ ] **Step 3: Implement** in `db.py`, `store.py`, `pg_store.py`, `fakes.py`, with the table-list decisions
  stated under the migration above (decided here, not by the builder).
- [ ] **Step 4:** fast suite + Postgres variants of `tests/test_store_contract.py` and
  `tests/test_migrations_lint.py` green.
- [ ] **Step 5: Commit** `feat(store): sync_runs history table (migration N)` with the bumped range.

**What can go wrong:**
- *Migration number collides with a sibling plan* -> the Step 0 assert fails (last is not 18): stop and
  report to the orchestrator; never renumber a migration any database has run.
- *The table accidentally becomes a view input* -> it is not added to `_GEN_ROWS`/`_GEN_CONTEXT`; contract test
  pins it.
- *Older code (previous deploy) running during the swap has no idea of the table* -> it only creates; old code
  ignores it (expand-only).
- *`interrupted` sweep hits a live run from another process* -> `begin_sync_run` is only called under the
  project's sync lock (Task 5), which every incremental/full run holds; backfills are excluded by kind.

---

### Task 5: Record every sync run (hot file `sync.py`; after Task 4)

**Files:**
- Modify: `backend/sync.py` (`_run_locked` `sync.py:1800-1858`, `run_sync` `sync.py:1861`, `_result`
  `sync.py:300`, CLI `main` `sync.py:2283-2302`), `backend/runtime.py` (`_launch`/`work` `runtime.py:125-175`,
  `start`/`start_unless_recent`/`start_soon`/`refresh` `runtime.py:184-290`), `backend/scheduler.py:119-120,170`,
  `backend/app.py` (Sync now route + reconnect `start_soon` callers: grep `\.start(`, `start_soon(`)
- Test: `tests/test_sync.py` (run_sync, CLI), `tests/test_app.py` (`RefreshCoordinator` / `Scheduler` tests live there today)

**Interfaces:**
- `run_sync(..., trigger: str = "cli")`; `_result(...)` gains `"runId": int | None`.
- `RefreshCoordinator.start(mode, *, allow_full_fallback=True, trigger="manual")`, `_launch(mode,
  allow_full_fallback, trigger)`; `refresh()` uses `"on_open"`; scheduler `"scheduled"`; reconnect
  `"reconnect"`; rules-save sync (`app_conditions.py:893`) `"after_rules"`.
- `TRIGGERS = ("scheduled", "on_open", "manual", "reconnect", "after_rules", "cli")` in `runtime.py`.

- [ ] **Step 1: Write failing tests:**
  - `test_run_sync_records_run_ok_with_counts_and_durations`
  - `test_run_sync_records_error_run_with_truncated_error`
  - `test_run_sync_skip_records_no_run` (pick changed / full required: nothing written, as `sync_state`)
  - `test_run_sync_continues_when_begin_sync_run_fails` (store raises in `begin_sync_run`: sync result ok,
    `runId` None, a WARNING logged)
  - `test_run_sync_continues_when_finish_sync_run_fails`
  - `test_coordinator_sets_trigger_and_acc_calls_on_run` (on-open refresh -> `on_open`, acc total = diff)
  - `test_sync_thread_log_lines_carry_run_id` (caplog: records from the sync thread, logged on
    `backend.sync` / `backend.runtime`, have `run == runId`; holds because Task 1's record factory sets
    `record.run` at creation, not a root filter). Converge r1: it asserts explicitly that the `sync done`
    record (logged in `work()`'s `finally`, `runtime.py:157-158`, after `_run_locked` has reset the
    contextvar) has `run == runId` and its `data` carries `"run_id": runId`; and
    `test_cli_sync_result_line_carries_run_id` (the CLI's printed result JSON, `sync.py:2297`, has `runId`)
  - `test_full_sync_prunes_old_runs_once`
  - `test_scheduler_passes_scheduled_trigger`
  - `test_cli_sync_records_cli_trigger_and_acc_calls` (converge r2: needs the CLI change in Step 3)
  - `test_cli_full_sync_prunes_old_runs`
  - `test_cli_sync_error_path_writes_no_acc_numbers` (`run_sync` raises: no `set_sync_run_acc` call)
- [ ] **Step 2:** FAIL.
- [ ] **Step 3: Implement.** In `_run_locked`, right after `store.start_sync(...)` (`sync.py:1817`):
  `run_id = _safe(store.begin_sync_run, project_id, kind, trigger, APP_VERSION)` (helper logs a WARNING and
  returns None on any exception); set `obs.sync_run` contextvar for the thread; after `store.finish_sync(...)`
  (`sync.py:1852`) call `_safe(store.finish_sync_run, run_id, status, run.counts["changed"], ...)`; reset the
  contextvar in `finally`. Put `runId` in the result. In `runtime.work()`'s `finally` (converge r1): read
  `run_id = (job.result or {}).get("runId")`, set `obs.sync_run` to it (token kept) **before**
  `_log_sync_done`, add `"run_id": run_id` to the `_log_sync_done` data, and reset the token after
  `set_sync_run_acc` / prune (the crash path has no `runId`: `run` stays None). In `runtime.work()` after
  `_log_sync_done`, if `runId`: `_safe(store.set_sync_run_acc, ...)`; if `kind == "full"` and status
  ok/warning: `_safe(store.prune_sync_runs, pid, now())`. **CLI (converge r2):** `sync.main`'s loop calls
  `run_sync` directly (`sync.py:2294`) and never passes through `runtime.work()`
  (`runtime.py:146-158`), so it records the ACC numbers itself: `before =
  acc_stats.calls_by_project(args.project)` right before `run_sync(...)`; after it (also on the
  `except` path, where `result` has no `runId` and nothing is written), if `run_id :=
  result.get("runId")`: `diff = acc_stats.diff(before, acc_stats.calls_by_project(args.project))`,
  `_safe(store.set_sync_run_acc, run_id, sum(diff.values()), diff)`, and for `mode == "full"` with status
  ok/warning `_safe(store.prune_sync_runs, args.project, now())` (one small helper
  `_record_run_extras(store, project_id, result, diff)` in `sync.py` used by both `work()` and the CLI, so
  the two paths cannot drift). `from backend.acc import stats as acc_stats` in `sync.py` (no cycle: `stats`
  imports nothing from `sync`). The CLI's printed result already carries `runId`.
  `test_cli_sync_records_cli_trigger_and_acc_calls` (Step 1) calls `sync.main([...])` with a fake ACC
  client that bumps `acc_stats` for the project and asserts the run row has `trigger == "cli"` and
  `acc_calls` = the diff total (not NULL); `test_cli_full_sync_prunes_old_runs` likewise for prune. `APP_VERSION` moves from `app.py:150` to a small
  `backend/version.py` (re-exported by `app.py`, so `backend.app.APP_VERSION` keeps working) to avoid an
  import cycle with `sync.py`. Scheduler line `scheduler.py:119` -> DEBUG (the sync done line has it all).
- [ ] **Step 4:** fast suite; Postgres variants of `tests/test_sync.py` and `tests/test_store_contract.py`.
- [ ] **Step 5: Commit** `feat(sync): persist every sync run with trigger, counts, durations and ACC calls`

**What can go wrong:**
- *Recording slows a sync or breaks it* -> 3 small writes per run on the sync pool; every call through `_safe`;
  tests for both failure points.
- *Detail worker threads (`acc-detail` executor, `sync.py:1819`) lack the run contextvar* -> accepted (their
  warnings carry project + RFI); noted in the runbook; no change to the executor.
- *`APP_VERSION` move breaks imports* -> re-export in `app.py`; `test_app.py` uses `backend.app.APP_VERSION`.
- *Interrupted runs never closed when the process dies and no new run starts* -> the admin page (Recent syncs) shows a
  `running` row as "stopped (no heartbeat)" by the D5 rule: its `sync_state(project, kind)` heartbeat
  (`sync.py:507-509`, written per batch) is older than `RUNNING_HEARTBEAT_SECONDS` (`store.py:56`), the
  state is not `running`, or a newer run of the kind exists. Never by `started_at` age (converge r1: a
  healthy UCSF full sync runs many minutes and would read as stopped).

---

### Task 6: Admin API module and sync-runs routes

**Files:**
- Create: `backend/app_admin.py` (`add_admin_routes(app)`; this plan creates it, the admin portal plan
  extends it afterwards)
- Modify: `backend/app.py:1064-1091` (move `/api/admin/health` and `/api/admin/metrics` unchanged into
  `app_admin.py`; this is the only move of these routes: the admin portal extends the file and does not
  touch them), `backend/app.py` `_add_routes` (call `add_admin_routes(app)`), `backend/api_deps.py`
  (Round 3: hoist the `_syncable_health(store)` closure, `app.py:1041-1047`, nested in `_add_routes`, to a
  module-level `syncable_health(store) -> list[tuple[dict, dict | None, bool]]` in `api_deps.py`, importing
  `is_syncable` from `backend.store` (no cycle: `store` imports nothing from `api_deps`). `/api/health`
  stays in `app.py` and calls `syncable_health(st.store)` (incl. Task 3's disconnected count);
  `app_admin.py` imports the same function. Not moved as a closure and not duplicated: moving the nested
  def with the admin routes would leave `/api/health` with a `NameError` at request time, which its own
  `except Exception` would swallow into `db: false`.)
- Test: `tests/test_app_admin.py` (new); `tests/test_app.py`: `PROTECTED` rows and `_template`

**Interfaces:**
- `GET /api/admin/sync-runs?project=<id>&kind=incremental|full&limit=50&before=<id>` (Admin) ->
  `{"runs": [{id, projectId, projectName, platformProjectName, kind, trigger, status, startedAt, finishedAt,
  durationMs, changed, error, accCalls, appVersion, warningCount, stopped: bool}], "next": <id|null>}`
  (display columns only, `store.list_sync_runs`); unknown kind -> 400 `invalid_kind`; unknown project -> 404.
  `platformProjectName` from the project's current `connector_settings` when the id matches, else
  "Earlier platform project" (never the raw id).
- `GET /api/admin/sync-runs/{run_id}` with `run_id: int` in the handler signature (Admin) -> the row plus
  `counts`, `warnings`, `durationsMs`, `acc` (`store.get_sync_run`; loaded when a row is expanded); unknown
  -> 404; a non-integer id -> 422. Declared **after** `/summary`. No `{run_id:int}` path convertor:
  Starlette keeps the convertor in `APIRoute.path`, and `test_requires_bearer_except_oauth_routes`
  (`tests/test_app.py:265-271`) compares `r.path` with the `_template`d `PROTECTED` paths.
- `GET /api/admin/sync-runs/summary?days=14` (Admin; `days` 1..30) -> per project per Pacific day: full runs
  `changed`, incremental count, error count, p95 duration: `store.sync_run_summary` (one SQL aggregate; at
  most projects x days x 2 small rows, no jsonb read).

- [ ] **Step 1: Write failing tests:**
  - `test_admin_routes_moved_behave_the_same` (health + metrics shape and `require_admin` as before; the
    existing `tests/test_app.py` admin tests and `PROTECTED` rows stay green unmodified)
  - `test_public_health_still_aggregates_after_move` (Round 3: after Task 6, `/api/health` with one syncable
    project with a recent success and one disconnected project with history returns `db: true`, the
    aggregate of the syncable one and Task 3's `disconnected: 1`; the existing `test_health_*` tests stay
    green unmodified) and `test_syncable_health_is_module_level` (`from backend.api_deps import
    syncable_health`; `app.py` defines no nested `_syncable_health`, a grep-style assertion on the source)
  - `test_sync_runs_requires_admin` (PM, Staff, Principal -> 403, anonymous -> 401) and
    `test_sync_runs_admin_gets_200` (Admin positive, for each of the three routes)
  - `test_sync_runs_lists_newest_first_with_project_names_and_next_cursor`
  - `test_sync_runs_list_has_no_jsonb_detail_and_detail_route_has_it`
  - `test_sync_runs_rejects_unknown_kind_and_project`
  - `test_sync_runs_summary_daily_changed_for_full_runs` (from `sync_run_summary`, no row listing)
  - `test_sync_runs_marks_running_without_heartbeat_as_stopped` (the route passes `list_sync_runs`'
    `stopped` through: `sync_state` heartbeat 121 s old -> `stopped: true`) and
    `test_sync_runs_long_full_run_with_fresh_heartbeat_not_stopped` (converge r1: running full run started
    10 min ago, `sync_state(full)` running with a fresh heartbeat -> `stopped: false`)
  - `test_sync_runs_never_shows_platform_project_ids`
  - `tests/test_app.py`: add `PROTECTED` rows `("GET", "/api/admin/sync-runs", None, "admin")`,
    `("GET", "/api/admin/sync-runs/summary", None, "admin")`, `("GET", "/api/admin/sync-runs/1", None,
    "admin")`, and a `_template` substitution `sync-runs/1` -> `sync-runs/{run_id}` (matches the declared
    path because the route has no convertor); `test_sync_runs_summary_not_taken_as_run_id` (`/summary`
    returns the summary, `/sync-runs/abc` -> 422, never 500);
    `test_requires_bearer_except_oauth_routes` stays green (declared == covered). (The admin portal plan adds
    its own rows, `firm_viewer` in `_expect_forbidden` and the `/api/admin/projects/{pid}` substitution.)
- [ ] **Step 2:** FAIL. **Step 3:** implement (DB reads via `request.app.state.store`, request pool,
  read-only). **Step 4:** green. **Step 5: Commit** `feat(admin): sync run history API; admin routes in app_admin.py`

**What can go wrong:**
- *Route order*: admin routes are not under `/api/projects/{pid}/...`; within them `/summary` is declared
  before `/{run_id}` (otherwise `summary` would reach the int-typed handler and 422); tested.
- *Admin health edited by two plans*: retire-legacy C2 / D1 drop `conditionsShadow` and the highlight
  shadow from `/api/admin/health` (`app.py:1067-1075` before them) **before** this task (consistency pass
  2026-12-05: retire is stage 2); `conditionsMode` stays one release, then its removal happens in
  `backend/app_admin.py`. This task moves the route unchanged.
  Step 0 of this task greps `app.py` for `conditionsShadow` / `conditionsMode` to see which fields are still
  there and moves exactly those.
- *Raw error text*: Admins may see it (`public_error` policy); the route is Admin-only, tested.
- *Slow on large history / polling load* -> keyset on the `(project_id[, kind], id DESC)` indexes, limit
  clamp 200, list without jsonb, summary aggregated in SQL over <= 30 days and polled every 5 min (Task 9),
  all through the request pool's bounded reads.
- *The admin portal builder recreates `app_admin.py`* -> both plans state the order; the portal extends the
  file and calls `add_admin_routes` once.

---

### Task 7: Client events endpoint (rate-limited, in-memory only)

**Files:**
- Create: `backend/client_events.py`, `tests/test_client_events.py`
- Modify: `backend/app.py` (call `client_events.add_client_event_routes(app)`), `backend/obs.py` (ring
  buffer + aggregates from Task 2), `tests/test_app.py` (`PROTECTED` row)

**Interfaces:**
- `POST /api/client-events` (any signed-in user; 16 KB max body, else 413, enforced before parsing: see
  `read_bounded`) body
  `{"events": [Event, ... <= 20], "build": str<=40, "page": "main|setup|highlights|admin|dashboard|login|other"}`;
  `Event = {"kind": "error|rejection|render|view_load", "message"?: str<=300, "source"?: str<=80 (basename),
  "line"?: int, "col"?: int, "stack"?: str<=1500, "projectId"?: str (PROJECT_ID_RE), "requestId"?: str
  (obs `_RID_RE`), "ms"?: 0..600000, "serverMs"?: 0..600000 (`view;dur`), "totalMs"?: 0..600000
  (`total;dur`), "outcome"?: "ok|timeout|error|offline",
  "retried"?: bool, "cachedFirst"?: bool, "group"?: "with_nya|open_other|closed|all"}` (the enum is built from
  `rfi_rules.GROUP_KEYS`, the keys `useView` sends, `frontend/src/lib/viewGroups.js`; never a second list).
  Always 204 (also when dropped).
- `async client_events.read_bounded(request, limit=16384) -> bytes`: 413 when `Content-Length` > limit
  (nothing read); otherwise reads `request.stream()` and raises 413 as soon as the running total passes the
  limit (chunked bodies too). Order in the route: auth -> rate limiter (`allow(user_key, 1)` pre-check, so a
  limited user costs no body read) -> `read_bounded` -> `ClientEvents.model_validate_json` -> per-event
  accounting.
- `client_events.viewable_ids(user, store) -> frozenset[str]`: the project ids the user can view (same
  policy as `GET /api/projects`), cached per user key for 60 s (bounded, idle-evicted with the rate-limit
  buckets). An event's `projectId` outside the set becomes null before logging/aggregation; per-project
  client aggregates exist only for known, viewable projects.
- `client_events.scrub(text) -> str`: replaces emails, `eyJ…` JWTs, UUIDs, hex >= 16, `(code|state|nonce|
  token)=…` values with `<redacted>`.
- `client_events.RateLimiter(per_user_per_min=30, global_per_min=600, idle_evict_s=600)`;
  `allow(user_key: str, n: int) -> int` (how many of n are accepted). `user_key = sha256(oid)[:16]`, never
  logged.
- `obs.recent_client_errors() -> list[dict]` (50-entry ring: ts, page, kind, message, source, line, build,
  project id, count of repeats).

- [ ] **Step 1: Write failing tests:**
  - `test_client_events_requires_sign_in`
  - `test_error_event_logged_scrubbed_and_in_ring_buffer`
  - `test_scrub_removes_emails_jwts_uuids_and_oauth_values`
  - `test_view_load_updates_histogram_not_log_unless_over_8s`
  - `test_rate_limit_per_user_and_global_drops_counted_still_204`
  - `test_oversized_body_413_and_too_many_events_422`
  - `test_content_length_over_16kb_413_without_reading_body`
  - `test_chunked_1mb_body_413_reads_at_most_16kb_plus_one_chunk` (an async generator body; assert the
    stream was not drained)
  - `test_rate_limited_user_body_not_parsed` (spy on `model_validate_json`)
  - `test_project_id_not_viewable_by_user_stored_as_null` and `test_viewable_project_id_kept`
  - `test_viewable_ids_cached_60s_one_store_read`
  - `tests/test_app.py`: `PROTECTED` row `("POST", "/api/client-events", {"events": []}, "user")`
  - `test_rate_limiter_evicts_idle_users` (bounded memory)
  - `test_client_events_do_not_kick_prewarm_or_move_generation` (spy on `kick_prewarm` and
    `forget_generation`; fake store `view_generation` unchanged)
  - `test_unknown_project_id_format_ignored_not_rejected`
  - `test_dashboard_page_accepted` (`page: "dashboard"` -> 204, events counted)
  - `test_view_load_default_group_with_nya_accepted` (a `view_load` event with `group: "with_nya"` -> 204 and
    counted in the view-load histogram; also `open_other`; an error event in the same batch is logged)
  - `test_group_enum_matches_rfi_rules_group_keys`
  - `test_largest_client_batch_accepted_204` (converge r2: the biggest body the client can send, Task 8's
    `MAX_POST_BYTES` = 12288 UTF-8 bytes, built from max-length events: message 300, stack 1500 full of
    newlines and quotes (escaped to `\n` / `\"`), source 80, every optional field set, plus 3-byte
    non-ASCII characters -> 204 and every event counted; a shared constant file
    `tests/fixtures/client_events_limits.json` (`{"maxPostBytes": 12288, "serverLimit": 16384}`) is read by
    this test and by Task 8's vitest, and asserts `maxPostBytes <= serverLimit - 4096`)
- [ ] **Step 2:** FAIL. **Step 3:** implement; `async def` route taking `request: Request` (no thread hop;
  no pydantic body parameter, so FastAPI never buffers the body itself), `read_bounded`, then
  `model_validate_json`; the `viewable_ids` cache miss runs its one Postgres read via
  `run_in_threadpool`; one WARNING line per accepted error event (`msg: "client error"`, `data` with the scrubbed fields).
- [ ] **Step 4:** green. **Step 5: Commit** `feat(obs): rate-limited client error and view-load reports`

**What can go wrong:**
- *A broken release floods the endpoint (every user, every render)* -> client cap (20 errors per page load,
  dedupe 60 s, Task 8) + per-user 30/min + global 600/min; worst case 600 lines/min x ~600 B = 0.36 MB/min ->
  a bounded ~0.5 GB/day ceiling only during a total breakage; the global limit also caps log lines at 60/min
  for errors (`LOG_CLIENT_ERRORS_PER_MIN = 60`, counted beyond that, not logged). That bounds LA at
  ~50 MB/day even in the worst case.
- *PII in error messages (names in RFI titles shown in an exception)* -> server scrub + client scrub; messages
  truncated to 300 chars; never shown outside the Admin page.
- *Spoofed project ids* -> kept only when the user can view that project (`viewable_ids`), else null; made-up
  ids never take one of the 200 per-project slots.
- *Large or chunked bodies buffered on B1* -> `read_bounded` stops at 16 KB; tested with a chunked 1 MB body.
- *CSRF-like abuse* -> bearer token required (no cookies), CORS origins unchanged.

---

### Task 8: Frontend reporting (errors + view-load timing)

**Skills:** impeccable + taste (no visible UI, but the code style/taste review applies).

**Files:**
- Create: `frontend/src/lib/telemetry.js`, `frontend/src/lib/__tests__/telemetry.test.js`
- Modify: `frontend/src/lib/api.js:124-165` (`opts.onResponse(res)` called before `read(res)`;
  `opts.keepalive` passed to `fetch`), `frontend/src/hooks/useView.js:89-161`,
  `frontend/src/components/ErrorBoundary.jsx:19-21`, `frontend/src/main.jsx` (global handlers + flush on
  `visibilitychange`), `frontend/src/App.jsx` (init with the api + build id), `frontend/vite.config.js`
  (converge r1: no build id exists today; add `define: { __BUILD_ID__: JSON.stringify(process.env.VITE_BUILD_ID
  || process.env.GITHUB_SHA?.slice(0, 12) || "dev") }`; `eslint.config.js` declares `__BUILD_ID__` a readonly
  global)
- api (converge r1): `POST /api/client-events` answers 204 with no body, but `api.post` always calls
  `res.json()` (`api.js:146`), so every delivered batch would reject. Add `postNoContent(path, body, opts)`
  to the base calls (`send(path, jsonInit(body), opts, () => null)`, like `del`'s 204 handling, `api.js:150`);
  App.jsx calls `initTelemetry({ post: api.postNoContent, build: __BUILD_ID__, page })`. The route stays 204.

**Interfaces:**
- `initTelemetry({ post, build, page })`; `reportError(error, { kind, page, projectId, requestId })`;
  `TELEMETRY_PAGES = ["main", "setup", "highlights", "admin", "dashboard", "login", "other"]` (the server
  enum); `pageName(value) -> string` maps any value not in the list (a page added later, `null`) to
  `"other"`, applied in `initTelemetry` and on every `page` passed to `reportError`, so a new page never
  422s a batch.
  `reportViewLoad({ projectId, ms, serverMs, totalMs, outcome, retried, cachedFirst, group })`; `flush()`;
  `reportViewLoad` maps a `group` not in `GROUPS` keys (`lib/viewGroups.js`) to `null` (as `pageName` maps
  unknown pages to `"other"`), so a group added later never 422s a batch.
  `parseServerTiming(value: string | null) -> Record<string, number>` (splits the comma-separated list,
  `name;dur=x` entries, ignores malformed ones).
- Queue flushes at 10 events, every 30 s, and on `visibilitychange` -> hidden (`keepalive: true`,
  `timeoutMs: 5000`). Failures are swallowed with one `console.warn` per session (telemetry must never toast:
  it is not user data).
- **Size split (converge r2):** 10 max-size error events serialize to ~21 KB, over the server's 16 KB limit,
  so a whole batch from a broken release would get 413 and be lost. Each flush therefore builds POST bodies
  by serialized size: events are added to a body while `new TextEncoder().encode(JSON.stringify(body))
  .length <= MAX_POST_BYTES` (12288, exported; ~4 KB under the 16384 server limit and under the 64 KB
  `keepalive` budget); the remainder stays queued for the next POST of the same flush (sent one after
  the other, at most 20 events per body). Client caps match the server (message 300, stack 1500, source 80)
  and are applied before sizing, so one event is always < 2.5 KB and always fits. A 413 is counted in the
  once-per-session warn and never retried (it would only fail again).
- `serverMs` = `view` and `totalMs` = `total` from `parseServerTiming(res.headers.get("server-timing"))` of
  the final attempt via `onResponse` (`Headers.get` joins repeated headers with ", ", so the parser never
  assumes one entry).

- [ ] **Step 1: Write failing vitest tests:**
  - `telemetry > batches up to 10 and flushes on visibility hidden`
  - `telemetry > every POST body stays under the server limit` (converge r2: queue 10 events with the
    largest message and stack (newlines, quotes, 3-byte characters) and flush; assert >= 2 POSTs, each
    body's UTF-8 length <= `MAX_POST_BYTES` < 16384 (read from `tests/fixtures/client_events_limits.json`,
    shared with Task 7's server test), and all 10 events sent exactly once, in order)
  - `telemetry > a 413 is warned once and not retried`
  - `telemetry > dedupes same message+source within 60 s and caps 20 errors per page load`
  - `telemetry > scrubs emails, JWTs and UUIDs before sending`
  - `telemetry > post failure never throws and warns once`
  - `telemetry > an unknown page is sent as 'other'` (`initTelemetry({ page: "reports" })` and
    `reportError(e, { page: "x" })` -> the posted batch has `page: "other"`; `"dashboard"` is kept)
  - `telemetry > view_load keeps group with_nya and sends an unknown group as null`
  - `telemetry > parseServerTiming reads view and total from "view;dur=412.0, total;dur=440.3" and from two
    joined headers; ignores malformed entries`
  - `useView > reports view_load ok with ms, serverMs, totalMs and cachedFirst`
  - `useView > reports retried timeout path once (outcome ok, retried true)`
  - `useView > does not report silent reloads or aborted loads`
  - `ErrorBoundary > reports render errors with kind render`
  - `api > onResponse receives the response; keepalive passed to fetch`
  - `api > postNoContent resolves on 204 without reading a body` (converge r1; a mocked `fetch` returning
    `new Response(null, { status: 204 })` -> resolves, no JSON parse error, no warn)
- [ ] **Step 2:** `cd frontend && npx vitest run` -> FAIL.
- [ ] **Step 3: Implement.** In `useView.fetchView`: `t0 = performance.now()` at start; mark `cachedFirst`
  when `load/cached` dispatches first; report at `load/success` / `load/failure` for non-silent loads of the
  current `reqId` only; never on abort.
- [ ] **Step 4:** `npm run lint && npx vitest run && npm run build` green.
- [ ] **Step 5: Commit** `feat(web): report browser errors and view-load timings`

**What can go wrong:**
- *Report loops (reporting an error raised by the reporter)* -> the reporter never reports its own failures;
  global handlers ignore errors whose stack includes `telemetry.js`.
- *Token expired at unload* -> `getToken()` failure is swallowed; the batch is lost (acceptable, telemetry).
- *Extra request competes with the 8 s view budget* -> flush is deferred with `requestIdleCallback` (fallback
  `setTimeout 2 s`) and never runs while a view load is in flight.

---

### Task 9: Operations sections: data contract check in the admin portal (Admins)

**Owner (converge r2):** the admin portal plan builds every UI section, one set: Recent syncs (side sheet)
and the 14-day "Changed" trend in its Task 7 (`RecentSyncs.jsx`, the trend inside `ProjectsHealth.jsx` /
`ProjectStatusSheet.jsx`), and the Server tab sections Requests, View builds, Browser, ACC calls, View
caches, Warm-up, Scheduler and Process in its Task 9 (`ServerStats.jsx`). This plan creates **no**
frontend component file and no own render test file (the earlier `RecentSyncs.jsx`, `SyncTrend.jsx`,
`ServerRequests.jsx`, `ServerViewBuilds.jsx`, `ServerBrowser.jsx`, `ServerProcess.jsx` and
`opsSections.render.test.jsx` are dropped: they would collide with files admin Tasks 7/9 already created).
**Data routes:** the Server tab reads only `GET /api/admin/server` (admin portal; it wraps `obs.metrics()`
incl. this plan's histograms, `views` build counts and client aggregates, plus `acc_stats.snapshot()` with
names); `GET /api/admin/metrics` stays as the raw JSON for ops/curl and is never read by the UI. Recent
syncs and the trend read `/api/admin/sync-runs`, `/sync-runs/{run_id}` and `/sync-runs/summary` (Task 6).
No page, route value or menu entry of its own: no `?page=ops`, no `OpsPage.jsx`, no "Operations" switcher
entry.

**Runs after** the admin portal's Tasks 6, 7 and 9 on the same integration branch (stage 5).

**Behaviour the portal sections must show** (the contract this task checks; the same text is the admin
plan's §2.8 / Tasks 7 and 9):
- Recent syncs (side sheet): last 14 days of the project, filter by kind, "Load more" via `next`; a row
  expands to warnings, counts, durations and ACC calls (`/sync-runs/{id}`); loads when the sheet opens, no
  polling; error text in full (Admin), long text wraps, never cut silently; a `stopped: true` row reads
  "Stopped (no heartbeat)".
- Changed trend (Projects tab): per project the 14-day full-sync `changed` from `/sync-runs/summary`, fetched
  on open and every 5 min while the tab is visible (the overview keeps its 60 s poll); a loud marker over
  100; a day without a full run reads "No full sync", never 0.
- Server tab: Requests sorted by p95 with a last hour / since start toggle; "Server total (incl.
  compression)" and "View build" labelled apart; Browser = errors last hour + latest 50 scrubbed messages
  and view-load p50/p95; Process incl. ACC calls by project name; manual Refresh with "Updated 12:03 PT".
- Times as relative age with `formatDateTime` (PT) in the `title`; durations via `formatDuration` ("412 ms" /
  "1.2 s", `lib/admin.js`); no project or platform ids rendered.

- [ ] **Step 1: Check.** After admin Tasks 7 and 9 merge into `release/next2`, list the portal's render tests
  (`projectsHealth.render.test.jsx`, `adminTabs.render.test.jsx`) and match each contract bullet above to
  a test. Expected from the admin plan: `recent syncs list in the sheet with stopped runs worded`, `changed
  trend has an accessible label with the numbers`, `server tab view builds come from obs views`, `server tab
  maps ACC rows to project names`, `server tab refresh is manual with updated time`, `no ids rendered`.
- [ ] **Step 2: Fill gaps in the portal's files** (admin Tasks 7/9 are merged, so these edits are sequential,
  not shared): for each bullet without a test, add it to the existing admin test file first (failing), then
  the smallest change in the portal component. Candidates if missing: `recent syncs filters by kind, pages
  with next, expands a row via the detail request`, `trend shows "No full sync" for empty days and a marker
  over 100`, `trend summary refetches every 5 min only while visible; overview poll unchanged`, `requests
  sorted by p95, last hour toggle, total and view build labelled apart`, `server tab reads /api/admin/server
  only, never /api/admin/metrics` (spy on the api).
- [ ] **Step 3:** `npm run lint && npx vitest run && npm run build`; `/run` the app locally (dev auth) and
  look at `?page=admin` with real local data (`cadocmgr_dev`): screenshots at 375 px and 1280 px width.
- [ ] **Step 4: Commit** (only if Step 2 changed anything) `test(admin): operations data contract checks`.

**What can go wrong:**
- *Two owners re-create the same files* -> this task creates none; the admin plan owns them (stated in both
  plans).
- *The portal shows a metric this plan no longer records (or the reverse)* -> Step 1 maps each bullet to a
  test; `server tab reads /api/admin/server only` pins the one data route.
- *Built before the portal shell exists* -> the builder checks `AdminPage.jsx`, `ServerStats.jsx` and
  `RecentSyncs.jsx` are merged first.

---

### Task 10: Docs, runbook, Azure settings (Azure only with the user's OK)

**Files:** Create `docs/runbooks/observability.md`; modify `CLAUDE.md` (env `LOG_FORMAT`; `obs.py`,
`app_admin.py`, `client_events.py`, `sync_runs`, the Operations sections of the admin page), `docs/TODO.md`
(item 5: point at the admin page trend (the grep recipe itself changed in Task 1); mark the
Later "Log Analytics daily cap" with Q1), `docs/ops/2026-12-04-azure-costs.md` (one line: measured volume).

- [ ] **Step 1:** Runbook: KQL for the JSON lines, e.g.
  ```kusto
  AppServiceConsoleLogs | where _ResourceId has "nya-cadocmgr-api"
  | extend j = parse_json(ResultDescription) | where j.msg == "sync done" and j.mode == "full"
  | project TimeGenerated, project=tostring(j.project), changed=toint(j.changed), status=tostring(j.status)
  ```
  plus slow requests (`j.msg == "request" and todouble(j.ms) > 8000`), client errors, and joining by `rid` /
  `run`. Alert map (availability incl. DB down, memory, 5xx; what each means, who acts). Rollback of the
  log format: App Setting `LOG_FORMAT=text` on `nya-cadocmgr-api` (restart, no deploy).
- [ ] **Step 2:** TODO item 5: add "Once sync_runs is live: the admin page's Projects tab 'Changed' trend
  shows the same" (the grep recipe was already updated in Task 1).
- [ ] **Step 3 (needs OK):** after one week live, re-run the Task 0 query; record MB/day.
- [ ] **Step 4 (needs OK + projectfinder owner, Q1):** workspace daily cap
  `az monitor log-analytics workspace update -g projectfinder -n projectfinder-logs --quota 0.2`.
- [ ] **Step 5: Commit** `docs: observability runbook, LOG_FORMAT, sync_runs, item 5 recipe`

**What can go wrong:** a cap hit stops ingestion for both apps until UTC midnight -> 0.2 GB/day is ~40x this
app's expected volume; an LA "daily cap reached" event goes to the existing action group (free).

---

## 5. Order and parallelism
Cross-plan order: the master sequence at the top of this plan (consistency pass 2026-12-05) governs hot
files, migrations and `views.py`. Within it (stage 4, then stages 5-6):
1. Task 0 (any time, read-only).
2. Tasks 1 -> 2 -> 3 (one branch, `obs.py`/`app.py` shared, sequential), after internal-columns merged into
   `release/next2`; Task 2's two `views.py` lines come after internal-columns Task 4 and before admin
   portal Task 2.
3. Tasks 4 -> 5 (hot files; migration 19), before the admin portal's Task 3 (20) and the dashboard's Task 3b.
4. Task 6 after 5 (needs the store methods; creates `app_admin.py`, moves the two admin routes once, as
   retire-legacy C2 / D1 left them); Task 7 after 2 (needs obs aggregates).
5. Task 8 after 7 (`App.jsx` telemetry init, before the portal adds `?page=admin`). End of stage 4; the
   admin portal plan follows (extends `app_admin.py`, reads `obs.metrics()["views"]`, builds `?page=admin`).
6. Task 9 in stage 5, after the portal's Tasks 6, 7 and 9 (checks the portal's sections against this plan's
   data; creates no component files: converge r2).
7. Task 10 at the end of stage 6 (with admin Task 10, after the dashboard's Task 7). One PR `release/next2`
   -> `main` after Monday (instrumentation + admin portal + response dashboard, all switched on); reviews:
   one Codex + one Claude in parallel on the complete branch; full Postgres suite in the background during
   review.

## 6. Open questions for the user (Monday)
- **Q1. Log Analytics daily cap on the shared `projectfinder-logs`.** Recommend 0.2 GB/day (agree with
  projectfinder's owner: the cap stops both apps' logs when hit). *Default meanwhile:* no Azure change; this
  plan keeps the app at ~2-3 MB/day with hard ceilings in code.
- **Q2. Keep `AppServiceHTTPLogs` in the diagnostic setting?** It duplicates the JSON request lines and stores
  full query strings (incl. used OAuth codes on `/callback`), but it also sees outages the app cannot log
  (502/503 while restarting). *Default:* keep; revisit with Task 0 numbers.
- **Q3. Should project PMs see their project's sync history?** *Default:* Admins only (raw ACC error text is
  Admin-only today).
- **Q4. Retention of `sync_runs`:** 90 days (incremental / on-open), 400 days (full). *Default:* as stated.
- **Q5. Browser error reports with stack traces** (bundle file names and line numbers, scrubbed, no user
  names): OK? *Default:* yes.
- **Q6. OpenTelemetry later?** Trigger = second App Service instance or P0v3. *Default:* in-app only (D1).
- **Q7 (settled in hardening):** the Operations panels are sections of the admin portal (`?page=admin`); no
  separate `?page=ops`. Listed only so the decision is visible.
- **(Superseded by the build order, consistency pass 2026-12-05: retire A-D are built before this plan.)**
  **Q9. Interleaving the feature hot-file tasks inside the retire-legacy order.** The retire plan's 1a lists
  A -> B -> C -> D back to back; the master sequence puts instrumentation 4/5, admin portal 3 and dashboard
  3b between A and B (each retire phase still branches from the latest `main`). *Default:* interleave as
  stated, so the features are not blocked on the user-gated retire phases B-D (B0 and C0 need the user
  present).
- **(Superseded by the build order: stage 6 after this plan and the portal; PR split is TODO "For Monday"
  item 1.)** **Q10. Dashboard first, or one combined release PR?** (Round 3: default flipped, all three plans state it
  the same way, master sequence item 0.) *Default:* the response dashboard ships first as its own PR from
  `main` after the retire A deploy (Tasks 1-7, incl. 3 and 3b, no admin or instrumentation dependency); then
  instrumentation + admin portal as one PR from `release/next2` (cut after the dashboard deploy; admin 4b
  finds `DashboardService` on `main`). The dashboard is the principals' deliverable; the other two are ops
  and need not hold it back. Alternative: one combined `release/next2` PR for all three (one deploy fewer,
  dashboard waits for the ~30 admin + instrumentation tasks); choosing it means the orchestrator rewrites
  item 0 in all three plans at once.
- **Q11. Should an Admin's deliberate disconnect of a synced project trip the health alert?** D7 counts every
  non-archived project that synced before and is no longer syncable. *Default:* yes (loud; archive the
  project to silence it), since the system cannot tell a dead token from a chosen disconnect without an
  audit read on every health check.
- **Q8. Keep `sync_runs` after `unregister_existing`?** Run history stays under the project id like `rfis`,
  `review_decisions` and `audit_log` do (re-registering re-attaches it). *Default:* keep; no delete.

## 7. Hardening log
Round 0 (2026-12-05), one line per finding:
1. (blocker) Admin portal / instrumentation collide on `app_admin.py`, migration 20, health/metrics, view-build
   counters, two Admin pages -> **applied**: fixed order (instrumentation backend first, owns `app_admin.py`,
   `obs.record_view_build`, `sync_runs` = N; portal extends the file, reads `obs.metrics()["views"]`, audit
   index = N+1); one page `?page=admin`; Ownership paragraph, §5, Task 6, Task 9.
2. (minor) Keyset by id but indexes on `started_at` -> **applied**: indexes `(project_id, id DESC)`,
   `(project_id, kind, id DESC)`; same ordering in the fake and contract test (Task 4).
3. (minor) `sync_runs` not cleaned up / old platform project history -> **applied in part**: `platform_project_id`
   column set at `begin_sync_run` and shown by name; kept out of `PROJECT_DATA_TABLES` and the pinning check;
   contract tests. **Rejected** the delete in `unregister_existing`: that method keeps every other history row
   (`rfis`, `review_decisions`, `audit_log`; `pg_store.py:636-664`), and `set_platform_project` refuses a change
   once `sync_state` exists (`pg_store.py:744-751`), which every run row implies, so no mixing can happen
   there; Q8 asks the user.
4. (minor) Two Server-Timing headers; dashboard timing line format -> **applied**: middleware appends to one
   header; `parseServerTiming` parses the comma list (test with `view` + `total`); dashboard logging /
   `record_view_build("dashboard")` stated as the convention in Out of scope and D4 (that plan is edited by
   its owner).
5. (major) Summary computed in Python from ~4 MB of rows per poll -> **applied**: `store.sync_run_summary` one SQL
   aggregate (Pacific days, `percentile_disc`); list returns display columns, detail route on expand; summary
   polled every 5 min.
6. (minor) LA estimate ignores the JSON envelope and other lines -> **applied**: D1 note, Task 0 by-logger
   query, `/api/client-events` in `SKIP_LOG_ROUTES`, view-build line DEBUG for fast hit/incremental, ceiling
   test <= 2 INFO lines per request.
7. (minor) No index for the `running` sweep -> **applied**: partial index `sync_runs_running`; prune index on
   `(project_id, kind, started_at)`.
8. (minor) `app;dur` includes gzip -> **applied**: renamed `total`; `view;dur` kept; both reported and
   labelled apart.
9. (blocker) Duplicate of 1 (incl. non-goal contradiction "no metrics table") -> **applied** with 1; the move of
   `/api/admin/health` and `/metrics` is written once (Task 6), the portal plan already defers to it.
10. (major) New routes fail the route-coverage test -> **applied** for this plan: `PROTECTED` rows for the
    three sync-runs routes (`admin`) and client-events (`user`), `_template` substitution, Admin positive
    tests. `firm_viewer` / `/api/admin/projects/{pid}` belong to the admin portal plan (noted in Task 6).
11. (major) 16 KB limit after pydantic buffers the body -> **applied**: `read_bounded` (Content-Length check,
    streamed cut-off), limiter before parsing, chunked 1 MB test.
12. (major) JSON switch rollback / uvicorn lines before configure -> **applied**: `LOG_FORMAT=text` documented
    as the rollback lever (D2, constraints, runbook); `test_main_configures_logging_before_uvicorn_run`; TODO
    item 5 recipe moved into Task 1's commit.
13. (minor) Unvalidated client `projectId` fills the 200 slots -> **applied**: `viewable_ids` (60 s cache);
    unknown or not-viewable ids stored as null.
14. (minor) `sync_runs` DATA_TABLES / local refresh undecided -> **applied**: in `DATA_TABLES`, not in
    `PROJECT_DATA_TABLES`, not in the `set_platform_project` deletes; `local_db_refresh` copies it (it dumps
    every table except `SCRUB_TABLES`, `backend/local_db.py:56`); `test_truncate_all_clears_sync_runs`.
15. (blocker) Two Admin surfaces -> **applied**: no `?page=ops` / `OpsPage.jsx` / switcher entry; Recent syncs
    in the side sheet, Changed trend on Projects, Server-tab sections; portal refresh rules (60 s overview,
    manual Server refresh; summary 5 min). Ownership of `app_admin.py` stays with this plan (creates it), as
    finding 1 and the portal plan's current text say; the portal owns the page.
16. (major) No narrow-width behaviour -> **applied** for this plan's sections (overflow-x-auto + sticky first
    column, `viewBox` charts, 7 days below `sm`, 375 / 1280 px screenshots); portal and dashboard pages are
    their plans' scope.
17. (major) Local-zone times vs PT elsewhere -> **applied**: relative age visible, `formatDateTime` PT as title;
    one `formatDuration` helper in `lib/admin.js`.

Round 1 (2026-12-05), one line per finding:
18. (minor) Client-events `page` enum lacks the dashboard's `?page=dashboard` (whole batch 422, swallowed) ->
    **applied**: `dashboard` added to the server enum (Task 7 + `test_dashboard_page_accepted`); client
    `pageName` maps any unknown page to `other` (Task 8 + vitest `an unknown page is sent as 'other'`);
    verified against the dashboard plan Task 7 (`DASHBOARD_PAGE = "dashboard"`) and `App.jsx:34` `PAGES`.
19. (major) Cross-plan order conflicts with retire-legacy 1a; "expected 20/21" collides with retire A1;
    admin health edited by two plans -> **applied**: one master sequence (hot files + migrations, plus a
    views.py order) at the top of the plan, referenced from D5, Global Constraints, Task 4, Task 6 and §5;
    "expected" numbers dropped (next free at build time, after retire A1); Task 6 note: whichever of Task 6 /
    retire B-D lands second applies the `conditionsShadow` / `conditionsMode` removal in `app_admin.py`;
    Q9 asks the user about interleaving inside the retire order. The admin portal, dashboard and retire plans
    are their owners' to align (not edited here; the dashboard's "before retire-legacy A" slot becomes
    Task 3 after retire A2 and Task 3b after admin portal Task 3).
20. (minor) `{run_id:int}` breaks the route-coverage test -> **applied** (verified: `tests/test_app.py:265-271`
    compares `r.path`, which keeps the convertor): route declared `/sync-runs/{run_id}` with `run_id: int`,
    after `/summary`; `_template` -> `sync-runs/{run_id}`; `test_sync_runs_summary_not_taken_as_run_id`.

Round 2 (2026-12-05), one line per finding (each verified against `release/next2` code and the sibling plans):
21. (minor) `dashboard` as a view-build `how` vs Task 2's allowed set vs the dashboard plan's "no
    `obs.record_view_build`" -> **applied**: `dashboard` removed from D4 and Out of scope (the dashboard logs its
    own timing line and is counted in the per-route request histograms); Task 2's set unchanged
    (`hit|incremental|full|legacy`, else `other`). Supersedes the convention in line 4.
22. (major) A project disconnected by the system (dead refresh token, integration removed) drops out of
    `/api/health` and stays `"stale":false` -> **applied** (verified: `health()` aggregates only `if syncable`;
    `is_syncable` needs a connected, identified account; `sync_health` per project): D7 + Task 3 count
    non-archived projects with a `sync_state` row that are not syncable now -> `stale: true` +
    `"disconnected": n` (no ids); tests `test_health_stale_when_active_project_disconnected`,
    `test_health_setup_project_not_counted`, `test_health_archived_project_not_counted`; runbook line; Q11 on
    deliberate disconnects. Scope widened from `active` to `setup`/`active` with history (a `setup` project can
    sync too, `SYNCABLE_STATUSES`).
23. (major) Plans disagree on retire A vs the views.py tasks; no branch / PR named -> **applied** (verified:
    retire 1a stacks SB -> IC -> PD -> A on `release/next3`, B-D from deployed `main`): master sequence item 0
    (retire A deploys first; `release/next4` cut from `main` after it; one combined release PR for the three
    plans; dashboard adds its page / switcher entry first, admin rebases), views.py order "after retire A",
    Global Constraints, §5; Q10 on shipping the dashboard first. The admin-portal and dashboard plans are
    their owners' to align (not edited here).
24. (major) No worktree Postgres command; PG fixtures skip silently -> **applied** (verified:
    `tests/conftest.py` `pg_store` skips on "PG_TEST_DB not set" / "Postgres store unavailable"): Global
    Constraints inline `ENV_FILE=... PG_TEST_DB=cadocmgr_test_instr ... -rs`, one-time `createdb` as
    `cadocmgr_app`, acceptance = 0 Postgres-fixture skips.
25. (major) `LOG_FORMAT=text` rollback drops the payloads moved into `extra["data"]` -> **applied** (verified:
    `runtime.py` `_log_sync_done` puts the JSON in the message today): `logfmt.TextFormatter` appends
    `record.data` as compact JSON; tests `test_text_format_sync_done_keeps_payload`,
    `test_text_format_request_line_keeps_route_and_ms`.
26. (major) Client-events `group` enum `now|open|closed|all` rejects the real keys -> **applied** (verified:
    `rfi_rules.GROUP_KEYS = ("with_nya", "open_other", "closed", "all")`, `viewGroups.js DEFAULT_GROUP =
    "with_nya"`): enum built from `GROUP_KEYS`; `reportViewLoad` maps unknown groups to null; tests
    `test_view_load_default_group_with_nya_accepted`, `test_group_enum_matches_rfi_rules_group_keys`, vitest
    `view_load keeps group with_nya and sends an unknown group as null`.

Round 3 (2026-12-05), one line per finding (verified against `release/next2` code and the current sibling plans):
27. (major, all) Circular build orders across the three plans (admin 2 waits for dashboard on `main`, dashboard 3
    waits for admin 2; same for admin 3 vs dashboard 3b) -> **applied**: one topology chosen = the admin
    portal's §5 item 0 (dashboard first as its own PR; then instrumentation + admin on `release/next4`, cut
    after the dashboard deploy). Master sequence items 0-2, Global Constraints (hot files, branches), §5 items
    2, 3, 7 and Task 3 rewritten to it; views.py order now internal-columns 4 -> retire A -> dashboard 3 (own
    PR) -> instrumentation 2 -> admin 2 -> retire B-D; hot order ... -> retire A -> dashboard 3b -> instrumentation
    4-5 -> admin 3 -> retire B-D. The dashboard plan (Global Constraints 1-3, Release, Tasks 3/3b preconditions)
    and `docs/TODO.md` are their owners' / the orchestrator's to write identically (not edited here).
28. (major, all) Combined PR holds back the principals' deliverable -> **applied** with 27: Q10 default flipped to
    dashboard first; the alternative (one combined PR) requires rewriting item 0 in all three plans at once.
29. (blocker, all) Same deadlock as 27, recommending the combined PR -> **applied in part**: the deadlock is
    removed (27); **rejected** the choice of the combined topology, because the admin portal plan already
    states dashboard-first in full (§5 0b/0c, 1, 2, 3a, Tasks 2/3/4b), the dashboard needs no admin or
    instrumentation code (3b is read-only store methods, no migration), and finding 28 shows it delays the
    business deliverable; aligning on dashboard-first changes one plan (the dashboard's), combined would change
    two. All three must state the same order before dispatch (orchestrator check).
30. (major) `_syncable_health` is a closure in `_add_routes` (verified `app.py:1041`, used by `/api/health`
    `:1058` and `/api/admin/health` `:1077`); moving it with the admin routes breaks `/api/health` ->
    **applied**: Task 6 hoists it to module-level `api_deps.syncable_health(store)` (imports
    `store.is_syncable`, no cycle), used by both `app.py` and `app_admin.py`; Task 3 notes the follow-up;
    tests `test_public_health_still_aggregates_after_move`, `test_syncable_health_is_module_level`; file map.
31. (major) Root-logger `ContextFilter` never sees records propagated from child loggers, and caplog has no
    filter (verified: Python consults only the originating logger's and the handlers' filters) -> **applied**:
    `logfmt.install_record_factory()` (wraps `logging.setLogRecordFactory` once, sets `record.rid` /
    `record.run` from the contextvars at creation; installed by `configure` and at `obs` import);
    `ContextFilter` removed from Task 1 and the file map; tests `test_child_logger_records_carry_rid_and_run`,
    `test_record_factory_installed_once`, `test_rid_absent_outside_request_is_omitted`; Task 5's run-id test
    relies on it.

Consistency pass (2026-12-05):
- consistency pass: build order small-batch -> retire-legacy A-D -> internal-columns -> this plan (stage 4)
  -> admin portal -> response dashboard -> people-directory, all on `release/next2` (no next3/next4, no
  "dashboard first" PR); master sequence and §5 rewritten; `sync_runs` = migration 19 (gate 18), admin
  audit index 20, people 21; Task 9 moves to stage 5 (after admin Tasks 6-9), Task 10 to the end of stage 6;
  the `legacy` view-build kind dropped (retire C2 removes the legacy view path first); admin-health
  shadow fields already gone when Task 6 moves the route; one PR with the admin portal and the dashboard
  after Monday; Q9 / Q10 superseded.
converge r1: "stopped" judged from `started_at` vs RUNNING_HEARTBEAT_SECONDS would flag every long full sync -> applied (D5 rule: not newest of (project, kind), or `sync_state` not running / heartbeat older than 120 s, as `sync_health`; computed in `list_sync_runs` via LEFT JOIN `sync_state`; tests: 30-min-old run with a fresh heartbeat -> not stopped)
converge r1: duplicate finding on Task 6 `stopped` definition (10-min-old full run with fresh heartbeat) -> applied (same D5 rule; route test `test_sync_runs_long_full_run_with_fresh_heartbeat_not_stopped`)
converge r1: `sync done` line logged in `work()`'s finally after `_run_locked` resets `obs.sync_run`, so it never carries `run` -> applied (work() sets the contextvar from `job.result["runId"]` around `_log_sync_done` + acc/prune and adds `run_id` to the line data; test asserts the sync done record; CLI result JSON already has `runId`, test added)
converge r1: `/api/client-events` 204 vs `api.post` calling `res.json()` -> applied (`api.postNoContent` + vitest; App.jsx uses it; build id from a new Vite `define` `__BUILD_ID__`, default "dev")
converge r2: client batch of 10 max-size error events (~21 KB) over the 16 KB server limit -> 413, batch lost silently -> applied (Task 8 splits each flush by UTF-8 size into POSTs <= MAX_POST_BYTES 12288, remainder carried to the next POST, 413 warned once and not retried; vitest `every POST body stays under the server limit`; Task 7 `test_largest_client_batch_accepted_204`; both read `tests/fixtures/client_events_limits.json`)
converge r2: Task 9 created RecentSyncs/SyncTrend/Server* files the admin portal Tasks 7/9 already build -> applied (option A: the portal owns every section, one set; Task 9 shrinks to a data-contract check + gap tests in the portal's files after they merge; Server tab reads `/api/admin/server` only, `/api/admin/metrics` stays raw ops JSON; file map, ownership paragraph and §5 updated; admin-portal.md already states it, Task 9 text and §2.8)
converge r2: Task 5 said the CLI needs no change, but `sync.main` calls `run_sync` directly (sync.py:2294), never `runtime.work()` (runtime.py:146-158), so CLI rows had `acc_calls` NULL and `test_cli_sync_records_cli_trigger_and_acc_calls` could not pass -> applied (CLI takes `acc_stats.calls_by_project` before/after and calls a shared `_record_run_extras` (set_sync_run_acc + full-run prune) also used by `work()`; tests added for prune and the error path)
