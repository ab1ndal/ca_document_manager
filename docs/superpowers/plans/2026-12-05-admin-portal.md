# Firm Admin Portal: Spec + Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax.
> Frontend tasks (6-9) MUST use the `impeccable` and `taste` skills (user preference, binding).

**Status:** spec + plan, 2026-12-05. Nothing built. Not started until the user OKs the open questions
(Monday); the defaults below are used meanwhile.

**Goal:** One firm-level page (`?page=admin`) where Admins see every project's health at a glance
(status, sync freshness, errors and back-off, ACC connection + identity, coverage counts, view caches and
warm-up), read and export the audit log across projects, see members across projects and the effective
server settings (never secrets), and run the few operations that are already safe from the UI (Sync now,
Full sync, Clear back-off, Warm views now). Principals get a read-only projects overview. No new
telemetry pipeline: in-process counters read on demand.

**Architecture:** The portal **extends** the route module `backend/app_admin.py` that the
instrumentation plan (`2026-12-05-instrumentation.md`, Task 6) creates (`add_admin_routes(app)`, with
`/api/admin/health` and `/api/admin/metrics` moved there once, by that plan, plus `/api/admin/sync-runs`).
This plan adds a pure helper module `backend/admin_portal.py` (settings allow-list, audit summaries, CSV
rows, health classification), small read-only `snapshot()` / `stats()` methods on the scheduler, the
refresh coordinator, the view caches and the pre-warmer (process memory only), a read-only
`ProjectRegistry.peek`, and one store task (cross-project audit search, facets, id->name lookups + one
index migration). View-build counts come from instrumentation's `obs.record_view_build` /
`obs.metrics()["views"]` (no second counter). Frontend: the **only** firm-level page, a lazily loaded
`pages/AdminPage.jsx` (`?page=admin`) with tabs (Projects, Activity log, People, Settings, Server);
instrumentation's Operations panels are mounted inside it (Server tab sections, "Recent syncs" in the
project side sheet, the 14-day full-sync "Changed" trend on the Projects tab), so there is no separate
`?page=ops`, no `OpsPage.jsx` and no "Operations" switcher entry. `lib/admin.js` holds words and requests.
Every read is Postgres or process memory; nothing calls ACC on the request path.

**Depends on (lands first):** instrumentation Tasks 1-2 (obs aggregates incl. `record_view_build`),
4-5 (`sync_runs`, migration 19) and 6 (`app_admin.py` created, admin routes moved,
`/api/admin/sync-runs`). This plan's audit index is **migration 20** (checked as next free at build time:
Task 3 asserts the last is 19; retire-legacy adds none). **Lands after this plan (consistency pass
2026-12-05):** the response dashboard (stage 6): its Task 4 (`DashboardService`) merges before this
plan's Task 4b, which is therefore built in stage 6; this plan's Task 6 adds `?page=admin` to
`App.jsx` / `ProjectSwitcher.jsx` first and the dashboard's Task 7 rebases onto it. The
people-directory plan (migration 21) is built after Monday; the People tab waits for it (Q4). One
integration branch `release/next2`; instrumentation + this plan + the response dashboard go to `main`
as **one PR** after Monday (TODO "For Monday" item 1).

**Tech stack:** FastAPI, psycopg 3, Postgres; React 19 + Vite, shadcn/ui (`components/ui/tabs.jsx`,
`table.jsx`, `sheet.jsx`, `dialog.jsx`), vitest; pytest (+ xdist).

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
    `notAvailable: "legacy_mode"` answer, a `legacy` view-build kind, or a "field catalog source"
    setting / `catalog_source` argument in the admin Settings tab (converge r1; at most a
    "FIELD_CATALOG_SOURCE set (ignored)" yes/no). `conditionsShadow` and the
    highlight shadow are already gone from admin health when instrumentation Task 6 moves the route
    (it moves what is there; `conditionsMode` stays one release as retire C2 says).
- **Live and deploy:** none in this build. Retire-legacy's live gates run on the local copy of live
  (`cadocmgr_dev` via `.env.local`), and each is listed again as a **Monday live re-check** before
  any merge to `main`. PRs to `main` are user steps after Monday, in build order (default split:
  `docs/TODO.md` "For Monday" item 1).

**For this plan (stage 5):** branch from `release/next2` after instrumentation Tasks 0-8 merged
into it. Stage 5 builds Tasks 1, 2 (`views.py`), 3 (hot; **migration 20**, gate
`db.MIGRATIONS[-1][0] == 19`), 4, 5, 6 (adds `?page=admin` to `App.jsx` / `ProjectSwitcher.jsx`
first), 7, 8 and 9 **without the People tab**, then instrumentation Task 9 inside the portal. Task
4b and the Projects-overview headline numbers (the part of Task 7 that reads
`/api/admin/responses`) are built in stage 6 right after response-dashboard Task 4; Task 10 at the
end of stage 6. The People tab (Task 9's `PeopleAcrossProjects.jsx`, `GET /api/admin/members`) is
built in stage 7 with people-directory (Q4 default "wait"; until then the tab is not shown, no
plain-members fallback). Because legacy mode is retired first, do not build the "Increment rules"
column, `admin_portal.classify`'s mode input, any `notAvailable: "legacy_mode"` answer or its tests
(`test_coverage_skips_legacy_archived_unsyncable` keeps only its archived / not-syncable halves;
`test_responses_legacy_and_unsyncable_not_available` becomes `test_responses_archived_or_never_connected_not_available`,
converge r4.2: a disconnected project keeps its numbers, see §2.2a / Task 4b), and drop `conditions_cli migrate-legacy / mode /
inc-rule` and `catalog_cli seed-legacy` from the CLI-only list (deleted by retire B2 / C2). Q12 is
superseded by the build order.

## 1. Inventory: what exists and is reused

| Existing piece | Where | Reuse |
|---|---|---|
| `require_admin` (firm Admin dependency) | `backend/api_deps.py:36-39` | All Admin routes. A sibling `require_firm_viewer` (Admin or Principal) is added in `app_admin.py` (not in `api_deps.py`, to keep that module's surface stable). |
| `public_error(access, error)` (raw ACC/sync text only for `connect`) | `backend/api_deps.py:121-129` | Principal rows go through it with `Access("principal", False)` -> codes only. Admin rows keep raw text but the UI words it first and shows the raw text only under "Technical detail". |
| `GET /api/health` (unauthenticated aggregate) | `backend/app.py:1048-1062` | Unchanged. |
| `GET /api/admin/health` (per project: syncable, connected, sync, conditions mode, shadow counters) | `backend/app.py:1064-1077` today; moved unchanged into `app_admin.py` by instrumentation Task 6 | Kept as the ops/script endpoint (tests at `tests/test_app.py:519-531`). This plan does not move or edit it; its `conditionsShadow` / `conditionsMode` keys are removed by retire B / D (see §5 item 3). |
| `GET /api/admin/metrics` (routes, ACC calls, pools, threads, GC, RSS; after instrumentation: histograms, `views` build counts by `how`, client aggregates) | `backend/app.py:1079-1092` today (moved by instrumentation Task 6), `backend/obs.py:149-157`, `backend/acc/stats.py:104-114` | Read by the Server tab through `GET /api/admin/server`; ACC call rows keyed by project id are mapped to names server-side (no ids shown). |
| `GET /api/admin/sync-runs`, `/sync-runs/summary` (instrumentation Task 6) | `backend/app_admin.py` | Project side sheet "Recent syncs" and the Projects tab 14-day "Changed" trend. Not re-implemented here. |
| `ProjectRegistry.get` builds a runtime (AccClient, ViewService, RefreshCoordinator) and registers it with the pre-warmer | `backend/projects.py:52-96` | **Not** used by the overview (it would build and keep a runtime per project, archived ones included, on every poll). New read-only `peek(pid)` instead (Task 2). |
| `POST /api/projects/{pid}/sync` (Admins: any mode; others: debounced incremental) | `backend/app.py:1026-1038` | The portal's Sync now / Full sync buttons call it as is. Full sync gets an audit row (Task 4). It is in `_NO_PREWARM` (`backend/runtime.py:356-357`). |
| `store.sync_health(pid)` (running by heartbeat, last successes, last error, stale) | `backend/pg_store.py:2524-2544` | Health classification. `store.get_sync_state(pid, kind)` (`backend/pg_store.py:2475-2478`, all `_SYNC_COLS` at `:202-203`: started/finished/success/heartbeat/watermark/status/counts/warnings/error) for the per-kind detail. |
| `store.get_acc_identity(pid)` (name, email, connected, connected_at/by, version) + `is_syncable` | `backend/pg_store.py:501-514`, `backend/store.py:179-184` | Connection column. |
| `store.view_health(pid)` + `HEALTH_CACHE` keyed by view generation | `backend/pg_store.py:2205-2211`, `backend/views.py:443-471`, `:1783-1788` | Coverage counts through one new module-level `views.coverage_counts(store, cache_store, pid)` (no runtime build) that uses the same cache key as the view route, so a warm project costs one generation read (cached ~1 s in `GENERATIONS`); read on demand, never on the 60 s poll. |
| `store.list_audit(pid, limit)` (per project, newest first) and `GET /api/projects/{pid}/audit` | `backend/pg_store.py:951-957`, `backend/app.py:948-951` | Kept. The portal needs cross-project filters and keyset paging: new `search_audit` (Task 3). The frontend never called the per-project route (no audit UI exists today). |
| `store.list_projects()`; people directory `list_directory(pid)` + `list_firm_people()` (people-directory plan, migration 21; after it `list_members` also returns inactive people) | `backend/pg_store.py:711`; directory plan Task 2 | People tab, one directory read per project + one firm read. |
| Setup page (status, connection, platform project, people, fields, conditions settings) | `frontend/src/pages/ProjectSetupPage.jsx`, `components/setup/*` | The portal links to it (`?project=<id>&page=setup`) for every edit; it does not duplicate archive/connect/members/fields editing. |
| `SyncStatus` (one-line state + Sync now + Full sync confirm) | `frontend/src/components/SyncStatus.jsx:12-82` | Its confirm wording and `describeSynced` / `describeRefresh` (`lib/syncStatus.js:21,38`) and `describeSyncError(code)` (`lib/setup.js:132`) are reused for the project rows. |
| Page routing (`?page=setup|highlights`) | `frontend/src/App.jsx:32-35`, `:211-223`; `lib/projects.js:41-54` | `?page=admin` added; it must work with no project selected (today `App.jsx:222-223` clears `page` when `projectId` is null: fixed in Task 6). |
| Header entries "All projects" (back to Choose a project, `LayoutList`), "Project setup", "New project" | `frontend/src/components/ProjectSwitcher.jsx:58-92` (`All projects` at `:73-78`) | Gains "Admin" (Admins, `ShieldCheck` icon) / "Projects overview" (Principals, `Activity` icon); never a second "All projects". Same pattern as the other actions: text hidden below `lg`, kept as `sr-only`. |

## 2. Spec

### 2.1 Who sees what

| Part | Admin (`FIRM_ADMINS`) | Principal (`FIRM_PRINCIPALS`) | Everyone else |
|---|---|---|---|
| Page entry + Projects tab | full | read-only, **RFI numbers first** (§2.2a, Round 3): non-archived projects (archived are invisible to Principals today, `backend/access.py:33-34`); sync health collapsed to one badge + "as of" per row (the badge's tooltip: sync freshness, error as a **code** (worded), connected yes/no; no account name/email, no increment mode) | no entry; routes 403 |
| RFI response numbers across projects (§2.2a) | yes ("RFI numbers" / "Sync health" toggle, default "Sync health") | yes, the landing view (non-archived projects) | 403 |
| Coverage counts, scheduler/back-off, caches, warm-up | yes | no (ops data) | 403 |
| Activity log (audit) viewer + export | yes | no (audit details name people and decisions in every project) | 403 |
| People across projects | yes | no | 403 |
| Settings overview | yes | no | 403 |
| Server tab (metrics, pools, caches) | yes | no | 403 |
| Actions | Sync now, Full sync, Clear back-off, Warm views now | none from the portal (they keep the project page's Sync now) | 403 |

Defaults pending the user (Open questions Q1, Q2).

### 2.2 Projects tab (the landing tab)

One row per project (problems first: error, back-off, stale, disconnected, then by name). Columns:

- **Project** (name; never the id), **Status** (`setup` / `active` / `archived`, worded as on the setup page,
  `lib/setup.js:17`).
- **ACC**: "Connected as <account name>" (Admin) / "Connected" (Principal) / "Not connected" /
  "Connected, account not confirmed" (tokens but no identity) / "No platform project picked".
  Admin hover/expand: account email, connected at (PT) and by.
- **Last sync**: incremental success (relative + PT absolute), full success, "Syncing now (incremental,
  started 2 min ago)" when the coordinator runs or the heartbeat is fresh.
- **Health** badge, one of (first match wins, `admin_portal.classify_health`): `running`, `error` (last run
  status error; last error worded via `describeSyncError`, raw text under "Technical detail" for Admins
  only), `backoff` ("Paused after 3 failed syncs: tries again in ~40 min", from the scheduler snapshot),
  `disconnected` (a non-archived project with a platform project whose ACC connection is gone, i.e. not
  connected or account not confirmed, **and** that has synced before: `sync_health` has an incremental or
  full last success. This is the system disconnect of a dead refresh token, `pg_store.py:441-447`, audited
  `disconnected {reason: "refresh_failed"}`: "ACC disconnected: data frozen since <last success PT>"),
  `stale` (as `sync_health.stale`), `not_syncable` (never synced, with the reason: archived / no platform
  project / not connected / account not confirmed; a setup project), `off_hours` (informational: "Next
  scheduled sync 06:00 PT"), `ok`. Visual spec (every badge = visible label + `aria-hidden` icon, never
  colour alone; tinted chip as `Badges.jsx`):

  | State | Icon (lucide) | Label | Tone |
  |---|---|---|---|
  | `error` | `CircleAlert` | Sync failed | red |
  | `backoff` | `PauseCircle` | Paused | amber |
  | `disconnected` | `PlugZap` | ACC disconnected: data frozen since <PT> | red |
  | `stale` | `Clock` | Out of date | amber |
  | `not_syncable` | `Settings2` | Not set up + reason | slate |
  | `running` | `Loader` (spin only under `motion-safe`) | Syncing | sky |
  | `off_hours` | `Moon` | Waiting for 06:00 PT | slate |
  | `ok` | `Check` | Up to date | emerald, subdued |

  Sort order: error, backoff, disconnected, stale, not_syncable, running, off_hours, ok, then by name. One
  summary line above the table: "2 need attention · 5 up to date" (need attention = error + backoff +
  disconnected + stale). Admins see a "Reconnect on the setup page" link in the row; Principals the label
  only.
- **Coverage** (Admin, on demand): history unread, gone from ACC, closed RFIs waiting for a detail re-read,
  live RFIs in no group, private to the ACC account (ops-only count `history_inaccessible`, labelled "Not
  visible to the ACC account"). Not part of the 60 s poll: read by the "Show coverage" button above the
  table (one `GET /api/admin/coverage` for every syncable, conditions-mode, non-archived project) and in the
  side sheet. Before it is loaded the column reads "Show coverage" (a button, never a blank or a zero);
  not-syncable projects read "Not available" with the reason. Zero shows as an en dash.
  A count that could not be read shows "Couldn't read" (loud, never blank).
- **Changed (14 days)**: a sparkline of the full sync's `changed` per day from instrumentation's
  `/api/admin/sync-runs/summary?days=14` (TODO item 5), with the numbers in its accessible label.
- **(Not built, consistency pass 2026-12-05: retire-legacy C2 / D1 land before this plan.)**
  **Increment rules**: Conditions / Legacy / Shadow (`projects.conditions_mode`), until the retire-legacy
  plan removes the axis: after retire B the value "Shadow" can no longer occur (the label stays harmless);
  retire D removes the column, `admin_portal.classify`'s mode input and the `notAvailable: "legacy_mode"`
  branches of §2.2/§2.2a (whichever lands second applies the removal, see §5).

### 2.2a RFI response numbers across projects (Admin and Principal)

Round 3: for Principals this **is** the Projects tab's lead: `GET /api/admin/responses` is loaded **once
when the tab opens** (and on Retry / the manual Refresh), never on the 60 s overview poll; the route only
reads `FIRM_HEADLINES` and queues the background builder, so loading it costs no request-thread build.
Admins get the same table behind a "RFI numbers" / "Sync health" toggle above the Projects table (default
"Sync health"; the choice is kept in the URL, `view=numbers`); the first switch to "RFI numbers" makes
the one call. For Principals each row leads with the RFI columns below and collapses sync health into
one badge (the §2.2 Health badge) plus "as of <PT>"; the ops columns (Last sync, ACC, Increment rules,
Changed trend) are not shown to them. The call adds per project the
**headline** of the response-dashboard plan's project-scope summary (`DashboardService.summary(None, ...,
weeks=26)`, `can_see_initials=False`), read from a small per-project headline cache (`FIRM_HEADLINES`,
Task 4b), never by building through the request caches:

| Column | Source (dashboard payload) | Words |
|---|---|---|
| Awaiting NYA | `now.awaitingNya` (sub-line / tooltip: `now.answeredWaitingOnOthers.count`; `withNyaNow` = total, tooltip only) | "9" + "+3 answered, waiting on others" |
| Overdue | `now.overdue` (+ `dueToday` in the tooltip; awaiting-only, as the dashboard) | "3 overdue" with `CircleAlert`, en dash at 0 |
| Oldest waiting | `now.oldestAgeDays` (awaiting-only) | "14 business days" |
| On time (26 weeks) | `window.onTime` (`rate`, `onTime`, `late`; `noDueDate` in the tooltip) | "81% · 34 of 42"; `rate: null` (or `onTime: null`) -> "—" with the reason "No answers with a due date in this period" (or the dashboard's disconnected reason), never 0% |
| Median response (26 weeks) | `responseTime.medianDays` + `responses` | "4 business days · from 38 responses"; `null` -> "No responses in this period" |
| Received (26 weeks) | `window.received` (intake volume, for staffing; Round 3) | "42"; 0 -> en dash |
| PM | `pms` (route; names, never ids; Round 3. converge r1: stage 6 reads `store.list_members(pid)` with role `pm` (no directory yet, so every member is current); stage 7 switches it to the directory's active PMs, `list_directory(pid)`) | "Jane Doe, Sam Lee"; none -> "No PM listed" (muted, never blank) |

"Answered so far" (`window.answeredRate`) is not a column (a cohort rate with moved-on / too-recent
exclusions, still an open dashboard question): it stays on the project dashboard. Rows sort by Overdue,
then Awaiting NYA, then Oldest waiting, then name; each project name links to
`?project=<id>&page=dashboard`. **converge r4.2 (firm-headline eligibility, overrides "syncable" below):**
a project gets a numbers row when it is non-archived, has a platform project and an ACC identity with a
`user_id` (connected **or not**; `admin_portal.firm_headline_eligible(project, identity)`, Task 1 / 4b), not
`is_syncable`. A project whose refresh token died (`pg_store.py:441-447` deletes the credentials, sets
`connected = false`, keeps `user_id`) keeps its row with the same numbers as its project dashboard, the
`WARN_DISCONNECTED` warning ("ACC is disconnected; numbers are as of the last sync.") and the §2.2
`disconnected` badge with "as of" the last success; it stays in the Overdue-first sort. Only archived
projects and projects that never connected (no identity / no `user_id`) or have no platform project
read "Not available" with the reason (never blank, never 0); one project that fails reads "Couldn't read" in its row with Retry
(loud), the others still show. A project whose headline is not built yet reads "Preparing: open the
project's dashboard or Retry in a minute" (never dropped); a headline from an older generation or an
earlier Pacific day is shown with "as of <PT time>" and a muted "Updating" mark while the background
builder refreshes it. Above the table: "RFI numbers as of 12:03 PT (last 26 weeks)" (the oldest row's
time when rows differ).

Row click opens a side sheet (`components/ui/sheet.jsx`; full width below `sm`) with: per kind
(incremental, full) started, finished, last success, status, counts (`changed`, `read`, ... as stored),
warnings (Admin), error; the coordinator's running job (mode, since) and last job result; scheduler
state (last tick result for the project: started / running / backoff / capped / off_hours / error,
consecutive failures, ticks left); warm-up (last pass time, built X of Y groups in Z ms, failures);
coverage; **Recent syncs** (instrumentation's `/api/admin/sync-runs?project=<id>`, last 14 days, kind
filter; runs without a heartbeat shown "Stopped (no heartbeat)"); and the action buttons.

Auto-refresh (one rule for the whole page): the Projects tab polls the overview every 60 s while the tab
is visible (`document.visibilityState`), plus after an action; one overview poller (instrumentation's 30 s Ops
poll is dropped with `?page=ops`). The one other timer is instrumentation's 14-day "Changed" trend summary
(`/sync-runs/summary`, one SQL aggregate): fetched on tab open and every 5 min while the tab is visible
(instrumentation D8 / Task 9; sync cadence is 10 min); the side sheet's Recent syncs load on open, no
polling. Other tabs: manual Refresh button + "Updated 12:03 PT". Never faster (database cost and log volume).

Narrow widths: below `md` each project row becomes a stacked card (name + Health badge on line 1, last
sync on line 2, "Details" opens the sheet); coverage and trend live in the sheet there.

### 2.3 Actions (Admin only, all already safe in the product)

| Action | Route | Notes |
|---|---|---|
| Sync now | existing `POST /api/projects/{pid}/sync` `{mode:"incremental"}` | Not audited (same as today: users press it all day). |
| Full sync | existing route `{mode:"full"}`, behind the same confirm dialog wording as `SyncStatus` | Newly audited `sync_requested` `{mode:"full", started}` (Task 4) because it holds the sync lock for minutes. |
| Clear back-off | new `POST /api/admin/projects/{pid}/backoff/clear` | 404 for an unknown project (`store.get_project` read first, before any write; `audit_log.project_id` has no FK and audit rows are append-only after migration 17). Resets the scheduler's consecutive failures for the project at its next tick, **after** that tick has harvested any finished job, and the result of a scheduled job that was already running at the request is ignored (no sync started by itself). Audited `sync_backoff_cleared` `{failures}` only when failures > 0; with no back-off it answers `{cleared: false, failures: 0}` and writes nothing. 409 `scheduler_off` when `SYNC_EVERY_SECONDS=0`. |
| Warm views now | new `POST /api/admin/projects/{pid}/prewarm` | 404 unknown project; 409 `not_syncable`. `registry.kick_prewarm(pid)` now returns `GroupPrewarmer.kick`'s bool (background, debounced, one build at a time, yields to requests: `backend/views.py:750-790`). On `False` (no registered service / landing / recents, e.g. after a restart before anyone opened the project) the route registers the project's entry point as `prewarm_all` does (`registry.get(pid)` for this one syncable project, then `kick`) and tries again; still `False` -> `{kicked: false, reason: "nothing_to_warm"}`, worded "Nothing to warm yet: nobody has opened this project's views since the server started". Not audited (writes nothing). 409 `prewarm_off` when `VIEW_PREWARM=0`. |
| Archive / un-archive, connect, members, fields | none: link to the project's setup page | Single place for edits; already audited there. |

### 2.4 CLIs that stay CLI-only (and why)

| CLI | Why not in the portal |
|---|---|
| `sync --backfill-attachments`, `sync --backfill-history` | Run for minutes to hours in batches under the sync lock with yields and "exit 1 = run again" resumes; the API process restarts on every deploy (would kill it half-way) and shares one B1/B2 CPU with requests; heavy ACC call volume. A server-side background job table is a separate design (Q5). |
| `sync --every` | A loop; the scheduler already does this. |
| `snapshot_cli take/compare/prove/gate/moves`, `reconcile-log` | Operator rollout gates that read/write files on the operator's disk (snapshots, NYA's Excel log); the before/after proof must not depend on the server being changed. |
| `conditions_cli rules save|template|switch / add-columns / received-check` (`migrate-legacy`, `mode`, `inc-rule` are deleted by retire-legacy C2 before this plan) | One-way data migrations with dry-run + `--confirm`, backup files and preconditions ("no one is deciding"). `received-check --live` reads ACC. The portal shows the *result* (mode column, coverage) only. |
| `tokens_cli genkey / reseal` | Key material: keys live in Key Vault; nothing secret ever crosses HTTP. |
| `catalog_cli discover / names-from-history` (`seed-legacy` deleted by retire-legacy B2) | Live ACC reads; `discover` is a whole-project rescan (candidate for later, Q5). |
| `projects_cli register-existing / unregister-existing` | One-off; `unregister` deletes a project's data. |
| `scripts/local_db_*` | Dev machine only. |

### 2.5 Activity log (audit) tab

- Filters: Project (combobox with type-ahead: All, Firm-wide (rows with no project), each project by
  name), Action (grouped, worded labels; groups defined in `AUDIT_GROUPS` next to `AUDIT_LABELS`:
  Decisions, Views and rules, Fields, Members and access, Connection and sync, Exports and downloads,
  Other), Person (combobox with type-ahead over the `by_user` values seen, "System" first; matches the
  stored value exactly), From / To dates (Pacific calendar days, converted to UTC bounds in
  `lib/admin.js`). Filters live in the URL (`?page=admin&tab=activity&...`) so a link reproduces the
  view. A "Clear filters" link shows when any filter is set.
- Result line: "1,240 entries match" (`count_audit`, capped: "More than 20,000 entries match"), fetched
  when the filters change (debounced 300 ms); "End of the log" after the last page.
- Table: When (PT), Who, Project, Action (label), Summary. Summary is built server-side with names, never
  ids: RFI numbers (`custom_identifier`), view names, field/option names from the catalog, member emails.
  A view that is not shared reads "a private view" (Admins never see other users' private view names in
  the app: `_own_view`, `backend/views.py:1664`); the CSV keeps the raw id only. An id that no longer
  resolves reads "an RFI no longer stored" / "a deleted view" (never the id). Unknown actions get a
  generic label from the action string ("member_added" -> "Member added") and the summary "Details are
  in the export". Below `md`: a two-line row (When · Who / Action · Summary).
- Paging: 100 rows per page, "Load more" with a keyset cursor `(at, id)`; never OFFSET.
- Export: "Export CSV" with the current filters; server-side, all columns incl. the raw `detail` JSON
  (ids are acceptable in a file the Admin asked for; the screen stays id-free). Cap 20,000 rows: the
  button is disabled with the reason ("1,240,000 entries match; narrow the dates or filters (limit
  20,000)") when the result line is over the cap; the route still answers 409
  `audit_export_too_large {count, cap}` (rows added meanwhile). A second limit is on size, not rows
  (`internal_value_set` rows carry up to ~10 kB of detail, so 20,000 rows can be ~200 MB on one B1
  core): when the matching rows' `detail` exceeds 50 MB (`sum(octet_length(detail::text))`, the decoded
  bytes the CSV carries, read once at count time; never `pg_column_size`, which reports the TOAST-compressed
  size and undercounts compressible notes several times over) the route answers 409 `audit_export_too_large {count, cap, bytes, byteCap}`, worded "These
  entries are too large to export at once (about 180 MB; limit 50 MB); narrow the dates or filters". The
  export pins its upper bound at count
  time (`until = min(until, now)` and `max_id`), streams only rows with `id <= max_id`, so the file has
  exactly the counted rows (loud, never silently truncated or grown). Cells starting with
  `= + - @ \t \r` are prefixed with `'` (CSV formula injection). Each export is audited
  `audit_exported {filters, rows}` with project `NULL`, written **after** the generator finished, with
  `rows` = rows actually written (a broken download records what was sent, `complete: false`; written
  off the event loop from a route-owned async generator, also on client disconnect, Task 4).

### 2.6 People tab

Source: the people directory (`2026-12-05-people-directory.md`, migration 21). **Consistency pass
2026-12-05:** the directory is built after Monday (stage 7), so this tab is built then, as part of that
stage (Q4 default "wait"); until then the tab is not shown. (Once the directory lands: after it `remove_member` marks inactive instead of deleting, so `list_members` is no
longer "current membership"). Per project `store.list_directory(pid)` (members: role, initials,
`status` active / inactive / former, `signIn` signed_in / invited) plus `store.list_firm_people()`
(left-the-company marks, incl. people with no project).

One row per person (email, case-folded): name, firm role (Admin / Principal from settings, including firm
people with no project), "Left the company" when `firm_people.left_at` is set, and a chip per project
with the role (PM / Staff), initials and the status worded on the chip (Active / Inactive / Left the
company; inactive and former chips muted with the word, never hidden, never coloured alone). The sign-in
state is a separate small label ("Signed in" / "Invited"), as the directory plan renames it. Outside
people and companies are counted per project ("3 outside people or companies", link to the setup page),
not listed. Text filter plus a status filter (default All). Read-only; each chip links to that project's
setup page "People" section; firm "left" marks are edited where the directory plan puts them.

### 2.7 Settings tab (effective values, allow-list, never secrets)

Built by `admin_portal.settings_overview(...)` from an explicit **allow-list** (a new `Settings` field is
never shown until someone adds it): app version, `APP_ENV`, `AUTH_MODE`, database kind (local / Azure),
host and database name, frontend origins, APS client id (public; with Copy, the UX item from
`docs/TODO.md`) and redirect URI, firm Admins and Principals (emails), token encryption (number of keys,
plaintext allowed yes/no: never key values), scheduler (every / full every seconds, incremental hours and
full-sync hours Pacific, max concurrent syncs, enabled), view pre-warm on/off and its pool size, group
build wait, and "FIELD_CATALOG_SOURCE set (ignored)" yes/no (read from the environment, matching
retire-legacy's startup warning; converge r1: retire-legacy B2 deletes `catalog.default_source()` and the
source switch before this plan, so there is no catalog source to show). Values are the **effective** ones
read from the running objects (`app.state.scheduler`, `registry.prewarm`), not re-read env. Never:
`APS_CLIENT_SECRET`, `PG_PASSWORD`, `PG_USER`, `TOKEN_ENC_KEYS`, any token.

### 2.8 Server tab (instrumentation, in memory, this instance, since start)

Header: version, started at (PT), uptime, memory (RSS), request threads busy/limit, DB pools
(request / sync / prewarm: size, available, waiting). Then:

These sections are instrumentation's Operations panels (its D8 / Task 9), mounted here instead of on a
`?page=ops` page:

- **Requests**: route, count, 5xx, slow, p50/p95/p99, last hour / since start (instrumentation
  histograms in `obs.metrics()["routes"]`); the 10 slowest by p95 first.
- **View builds**: hit ratio and p95 by `how` (`obs.metrics()["views"]`, fed by instrumentation's
  `obs.record_view_build`; this plan adds no counter of its own).
- **Browser**: errors in the last hour + latest 50 scrubbed messages, view-load p50/p95, retried and
  timed-out share (instrumentation's client aggregates).
- **ACC calls** per project (names) and path template: calls, retries, truncated (`acc_stats.snapshot()`).
- **View caches**: cached groups N of 12 (`GROUP_CACHE`), hits / misses / waits on a build in flight /
  fallback builds / evictions, per project entries; row memos N of 6; row snapshots per project;
  coverage cache entries.
- **Warm-up**: enabled, per project last pass (time, built of total, ms, restarted by a newer write,
  failures + last failure time, exception class only), groups remembered.
- **Scheduler**: enabled, interval, last tick at and per project result.
- **Process**: uptime, memory, threads, pools, GC.

All of it is process memory: reset on restart, per App Service instance (one worker: `backend/main.py:17`).
The page says so ("Since the server started at 06:02 PT"). Read only on demand (manual Refresh +
"Updated 12:03 PT", no auto-poll) so it adds no steady load or log volume. Wide tables (routes, ACC
calls) sit in `overflow-x-auto` with a sticky first column.

### 2.9 Non-goals

- No per-project response dashboard here (the response-dashboard plan owns `?page=dashboard`, its charts
  and export). The portal only shows the cross-project headline numbers (§2.2a), read from the same
  `DashboardService`, with a link into each project's dashboard (Q6).
- No new log lines on the request path, no Application Insights / OpenTelemetry export, and no metrics
  table of this plan's own (Azure Log Analytics cost; `docs/TODO.md` "Later"). The one history table,
  `sync_runs`, belongs to the instrumentation plan; the portal only reads it.
- No second firm-level page: `?page=ops` is not built; its panels live here.
- No editing of members, projects, connections or fields from the portal (setup page owns edits).
- No change to `access.py` ACTIONS (the internal-columns plan adds `edit_internal` there; firm-level
  access stays in `User.is_admin` / `is_principal`).

---

## 3. Global constraints

- **Hot files** (`CLAUDE.md` working rule 2): only Task 3 touches `backend/store.py`, `backend/pg_store.py`,
  `backend/db.py`, `tests/fakes.py`, `tests/test_store_contract.py`. It runs **after** the small-batch
  (migration 17), retire-legacy A-D (no migration), internal-columns (18) and instrumentation `sync_runs`
  store tasks (Tasks 4-5, migration 19) have merged into `release/next2`, one after the other (master
  sequence, §5); the response dashboard's Task 3b runs **after** this task (on
  `release/next2`). Tasks 1, 2, 4-10
  touch no hot file and may run in parallel with other plans' non-hot tasks, except as §5 orders them.
- **Shared files with instrumentation:** `backend/app_admin.py` is created by instrumentation Task 6;
  this plan only adds routes to it (Task 4 starts after that task merged). `backend/views.py` view-build
  counting is instrumentation's `obs.record_view_build` at the single log site (`views.py:2120-2127`);
  this plan adds nothing at that line.
- **Migration number:** 20 (next free at build time after `sync_runs` = 19; Task 3 Step 0 asserts
  `db.MIGRATIONS[-1][0] == 19`, a mismatch stops the builder). Expand-only (`CREATE INDEX`), passes
  `tests/test_migrations_lint.py`; the migration-list tests in `tests/test_store_contract.py`
  (`list(range(1, N))`, today at `:3750,3778,3791,3812`) are updated in the same commit.
- **Reads:** Postgres and process memory only; no ACC call in any portal route (tested with the fake
  client's call log). Admin routes live under `/api/admin/...`, which `PrewarmOnWrite`
  (`backend/runtime.py:361-396`) never matches, so no portal write moves a project's pre-warm except
  the explicit "Warm views now".
- **Caches untouched:** `audit_log` is not a view input (`backend/pg_store.py:276-302`), so audit rows the
  portal writes never move `view_generation`, `GROUP_CACHE` or `ROW_MEMOS`. The new counters are plain
  ints updated under the locks those caches already take (no new lock on the view hot path).
- **No runtime builds from the portal:** reads use `ProjectRegistry.peek(pid)` (no build; no runtime =
  "idle") and module-level coverage reads; the overview never calls `registry.get`, so it creates no
  AccClient, ViewService, coordinator or pre-warm registration (only "Warm views now", for one
  syncable project on an Admin's click, and the firm headline builder behind `/api/admin/responses` and
  the once-a-day post-sync queue, which runs on its own background thread, one at a time process-wide,
  never on the request thread: Task 4b).
- **Every `/api/admin/projects/{pid}/...` route** reads `store.get_project(pid)` first and answers 404
  before any write or audit row.
- **Errors:** raw sync/ACC text only to Admins (`public_error`); Principal payloads are built through it.
  Loud failures: a part that could not be read shows "Couldn't read" with Retry, never a blank or zero.
- **No ids in UI:** project, RFI, view, field, option, user oids are resolved to names on the server;
  the CSV export is the only place raw ids appear.
- **Tests:** fast suite `poetry run pytest -n auto` green before every commit; Postgres variants only of
  touched test files, local DB, no `-n`. Frontend: `cd frontend && npm run lint && npm test && npm run build`.
- **Postgres variants from a worktree** (worktrees under `.claude/worktrees/` have no `.env.local`; without
  it the `pg_store` fixture skips, `tests/conftest.py:117-126`, and a run "passes" with no Postgres test
  executed). Use this plan's own test database (never the shared `cadocmgr_test`, which a parallel plan
  wipes), created once, non-interactively (a bare `createdb` stops at a password prompt and hangs an
  unattended Bash call): `PGPASSWORD=<PG_PASSWORD of the main checkout's .env.local> createdb -h localhost
  -p <PG_PORT of that file> -U cadocmgr_app cadocmgr_test_admin` (skip it when
  `PGPASSWORD=<same> psql -h localhost -p <same> -U cadocmgr_app -lqt` already lists the database). Every Postgres command in this plan is run as
  `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local PG_TEST_DB=cadocmgr_test_admin poetry run pytest tests/<file>.py -rs`
  (no `-n`; the fast suite is `ENV_FILE=<same path> poetry run pytest -n auto`, where the file's
  `PG_TEST_DB` is ignored). **Acceptance rule:** the `-rs` summary shows 0 skipped Postgres tests (no
  "PG_TEST_DB not set" / "Postgres store unavailable" lines); otherwise the step fails. The timing files
  (`tests/test_audit_search_perf.py`, `tests/test_audit_export_perf.py`) and the migration checks
  (audit indexes) are run the same way with `-m timing` where marked.
- **Review tier:** feature: one Codex + one Claude review on the complete branch (rule 11), then one fix
  round. Ship only complete and switched on (no flag, no dormant push).

---

## 4. Tasks

### Task 1: Pure helpers `backend/admin_portal.py`

**Files:** create `backend/admin_portal.py`, `tests/test_admin_portal.py`.

**Interfaces:**
```python
SETTINGS_ALLOWED: tuple[str, ...]  # output keys, in display order
def settings_overview(settings: Settings, *, app_version: str, scheduler: dict | None,
                      prewarm_enabled: bool, prewarm_pool_size: int,
                      group_build_wait: float, catalog_source_env_set: bool) -> dict
    # converge r1: no `catalog_source` (retire-legacy B2 removes `default_source()`); the key
    # `fieldCatalogSourceIgnored` (bool) is in SETTINGS_ALLOWED, never a source value
def classify_health(project: dict, identity: dict | None, health: dict, sched: dict | None,
                    running: bool, *, now: datetime, incremental_hours: tuple[int, int]) -> dict
    # {"state": "running|error|backoff|disconnected|stale|not_syncable|off_hours|ok",
    #  "reason": str | None, "frozenSince": iso | None}  (disconnected: last success, PT-worded by the UI)
AUDIT_LABELS: dict[str, str]          # action -> label ("member_added": "Member added")
AUDIT_GROUPS: dict[str, tuple[str, ...]]  # "Decisions", "Views and rules", "Fields",
                                          # "Members and access", "Connection and sync",
                                          # "Exports and downloads", "Other" -> actions
def audit_label(action: str) -> str   # fallback: humanized action
def audit_summary(entry: dict, names: "AuditNames") -> str
@dataclass(frozen=True) class AuditNames: projects, rfis, views, fields, options  # id -> name maps
    # views: id -> (name, visibility); a non-shared view is worded "a private view"
def audit_ids(entries: list[dict]) -> dict[str, dict[str, set[str]]]  # per project: rfis/views/... to resolve
    # works on full entries (`detail`) and on export refs (`refs`) alike
AUDIT_REF_KEYS: tuple[str, ...]  # every detail key audit_summary resolves to a name ("rfi", "view", ...);
                                 # test: audit_summary reads no other id-valued key
def firm_headline(summary: dict) -> dict
    # the small, viewer-independent part of a project-scope summary kept in FIRM_HEADLINES (a few
    # hundred bytes): awaitingNya, answeredWaitingOnOthers (count only), withNyaNow, overdue, dueToday,
    # oldestAgeDays, onTime {onTime, late, noDueDate, rate}, medianDays, responses, received
    # (window.received, 26 weeks), warnings (codes; Round 3: only codes in FIRM_WARNINGS_ALLOWED, an
    # allow-list that excludes the admin-only WARN_SCOPE_BROKEN / WARN_GROUPS_BROKEN, views.py:1718,1760,
    # and includes WARN_DISCONNECTED (converge r4.2; test_firm_headline_keeps_disconnected_warning)),
    # generatedAt, today
def firm_headline_eligible(project: dict, identity: dict | None) -> str | None
    # converge r4.2: None = eligible (non-archived, platform project set, identity with user_id;
    # `connected` NOT required, so a disconnected project keeps its numbers); else the reason:
    # "archived" | "no_platform_project" | "never_connected"
def firm_response_row(project: dict, headline: dict | None, *, error: str | None,
                      fresh: bool) -> dict
    # one §2.2a row: the headline keys + {"asOf", "updating": not fresh}
    # | {"notAvailable": reason} | {"error": code} | {"pending": true}
def sort_firm_responses(rows) -> list   # overdue desc, awaitingNya desc, oldestAgeDays desc
                                        # (None last), name
CSV_HEADER: tuple[str, ...]  # at_utc, at_pt, by, project, action, label, summary, detail_json
def csv_cell(value: str) -> str      # formula-injection guard
def audit_csv_rows(entries, names) -> Iterator[list[str]]
```

- [ ] **Step 1: Failing tests** in `tests/test_admin_portal.py`:
  `test_settings_overview_allow_list_only` (a `Settings` with `aps_client_secret="SECRET-A"`,
  `pg_password="SECRET-B"`, `token_enc_keys=("SECRET-C",)`, `pg_user="SECRET-D"`: none of the sentinels in
  `json.dumps(out)`; `set(out) == set(SETTINGS_ALLOWED)`),
  `test_settings_overview_token_keys_counted_not_shown`,
  `test_settings_overview_db_kind_local_vs_azure`,
  `test_settings_overview_has_no_catalog_source` (no key naming a catalog source; only
  `fieldCatalogSourceIgnored`, true when `FIELD_CATALOG_SOURCE` is in the environment; `admin_portal`
  does not import `catalog.default_source`),
  `test_classify_health_order` (running beats error beats backoff beats stale ...),
  `test_classify_health_not_syncable_reasons` (archived / no platform / not connected / unidentified,
  each on a project that never synced),
  `test_classify_health_disconnected_after_sync_needs_attention` (active project, platform project
  picked, `connected=False`, `sync_health` with an incremental last success -> `disconnected` with
  `frozenSince` = that success; ranked above `stale`; counted by the attention summary; the same project
  with no last success -> `not_syncable`; an archived one -> `not_syncable` "archived"),
  `test_classify_health_off_hours_only_when_otherwise_ok`,
  `test_every_audit_action_has_a_label` (scan `backend/**/*.py` with the regex used to build the inventory:
  `(_audit\(conn, [^"]*|add_audit\([^"]*)"([a-z_]+)"` plus the decision/view/catalog action constants in
  `backend/store.py` (`view_created`, `view_updated`, `view_deleted`, `view_decisions`, `field_updated`,
  `option_updated`, ...): each in `AUDIT_LABELS`; the test fails loudly when a new action ships unlabelled),
  `test_audit_summary_uses_names_never_ids` (decision entry `{"view": "v-uuid", "rfi": "r-uuid", "from":
  None, "to": "accepted"}` -> "Accepted RFI 05221 in INC 3"; neither uuid in the text),
  `test_audit_summary_unresolved_ids_are_worded`, `test_audit_summary_unknown_action_generic`,
  `test_audit_summary_private_view_not_named` (a decision in a non-shared view -> "a private view", the
  view's name absent from the text),
  `test_every_labelled_action_is_in_exactly_one_group`,
  `test_csv_cell_guards_formulas` (`=1+1`, `+x`, `-x`, `@x`, `\tx` -> prefixed `'`),
  `test_audit_csv_rows_has_raw_detail_json`,
  `test_audit_ref_keys_cover_summary` (for every action with a summary, ids are read only from
  `AUDIT_REF_KEYS`), `test_firm_headline_keys` (from a dashboard summary fixture: `awaitingNya`,
  `answeredWaitingOnOthers` count only (no RFI numbers), `withNyaNow`, `onTime` dict, no `answeredRate`,
  no `byInitials`; `received` present; `len(json.dumps(h)) < 1024`),
  `test_firm_headline_eligible_disconnected_kept` (converge r4.2: `firm_headline_eligible` None (eligible) for
  `connected=False` with `user_id` and a platform project; the reason `archived` / `no_platform_project`
  / `never_connected` (no identity or no `user_id`) otherwise), `test_firm_headline_keeps_disconnected_warning` (a summary carrying
  `WARN_DISCONNECTED` keeps it in the headline),
  `test_firm_headline_drops_admin_only_warnings` (a summary carrying `WARN_SCOPE_BROKEN` and
  `WARN_GROUPS_BROKEN` plus `WARN_GROUPS_UPDATING` -> only the last kept; an unknown code is dropped,
  allow-list not deny-list),
  `test_firm_response_row_on_time_null_stays_null` (`window.onTime.rate` None, and `onTime` None with
  `attributable=False` -> None, never 0), `test_firm_response_row_not_available_error_pending`,
  `test_firm_response_row_stale_marked_updating`, `test_sort_firm_responses_overdue_then_awaiting`.
- [ ] **Step 2:** `poetry run pytest tests/test_admin_portal.py -q` fails (module missing).
- [ ] **Step 3: Implement.** Pure, no I/O, no imports from route modules. Times as UTC ISO + PT text
  (`zoneinfo` `America/Los_Angeles`, as `backend/scheduler.py:21`).
- [ ] **Step 4:** `poetry run pytest -n auto` green.
- [ ] **Step 5: Commit** `feat(admin): pure portal helpers (settings allow-list, health, audit words)`.

**What can go wrong**
- *A secret leaks through a new Settings field.* Mitigation: allow-list (not deny-list) + the sentinel test;
  `SETTINGS_ALLOWED` equality test forces review of any new key.
- *Audit detail shapes differ by action and drift.* Mitigation: summaries tolerate missing keys (generic
  text, never raise); the label lint test catches new actions; unknown shapes fall back to "Details are in
  the export".
- *Health rules disagree with `sync_health.stale`.* Mitigation: `classify_health` takes `stale` from the
  store's own `sync_health` (`backend/pg_store.py:2532-2534`) instead of recomputing it.

### Task 2: In-process snapshots and stats (scheduler, sync jobs, caches, warm-up, registry)

**Starts after** retire-legacy A-D and instrumentation Tasks 1-2 have merged into `release/next2`
(converge r1: no deploy is needed or possible before Monday; the post-deploy check moves to the Monday
live re-check, §5 item 4) (`obs.record_view_build` at the views.py log site, `obs.metrics()["views"]`). The
response dashboard's Task 3 (`views.py`) runs **after** this task; see §5 for the branch topology.

**Files:** modify `backend/scheduler.py`, `backend/runtime.py`, `backend/views.py`, `backend/projects.py`;
tests `tests/test_scheduler_snapshot.py` (new), `tests/test_views_cache.py`, `tests/test_views_prewarm.py`,
`tests/test_runtime_coordinator_snapshot.py` (new), the existing registry test file (new tests only).

**Interfaces:**
```python
# backend/scheduler.py
class Scheduler:
    def snapshot(self) -> dict   # {"enabled", "every", "fullEvery", "incrementalHours", "fullHours",
                                 #  "maxConcurrent", "lastTickAt", "projects": {pid: {"result",
                                 #  "failures", "skipTicks", "clearRequested"}}}
    def request_clear_backoff(self, project_id: str) -> int   # failures at request time (0 = none)
# backend/runtime.py
class SyncJob: started_at: datetime | None    # set in RefreshCoordinator._launch
class RefreshCoordinator:
    def snapshot(self) -> dict   # {"running": bool, "mode", "since", "last": {"mode", "status",
                                 #  "changed", "error", "finishedAt"} | None}
# backend/projects.py
class ProjectRegistry:
    def peek(self, project_id: str) -> ProjectRuntime | None   # read-only, never builds
    def kick_prewarm(self, project_id: str, *, write: bool = False) -> bool  # was None: kick's bool
# backend/views.py
class GroupResultCache:  stats() -> dict  # size, max, hits, misses, waits, fallbacks, evictions,
                                          # building, byProject {pid: n}
class RowMemoCache:      stats() -> dict  # size, max, contextResets
class _HealthCache:      stats() -> dict  # size, max
class RowSnapshotCache:  stats() -> dict  # projects held
class GroupPrewarmer:    stats() -> dict  # enabled, remembered, landing {pid: bool},
                                          # passes {pid: {"at", "built", "total", "ms",
                                          #  "restarted", "failures", "lastFailureAt", "lastFailure"}}
def cache_stats() -> dict                 # all of the above; build kinds are NOT counted here
                                          # (the route reads obs.metrics()["views"])
def coverage_counts(store, cache_store, project_id: str, *, generation_ttl: float) -> dict
    # module-level: GENERATIONS.get + HEALTH_CACHE with the exact key of views.py:1786-1788
    # ((id(cache_store), project_id, gen)); no ViewService, no runtime build
```

- [ ] **Step 1: Failing tests:**
  `tests/test_scheduler_snapshot.py`: `test_snapshot_reports_last_tick_results`,
  `test_snapshot_reports_backoff_failures_and_skip`, `test_request_clear_backoff_applies_next_tick`
  (two failing ticks -> skip 2; request clear; next tick result is `started`, failures 0),
  `test_clear_backoff_survives_failed_job_finishing_same_tick` (a scheduled job that errors finishes
  between the request and the next tick -> that tick harvests it, then applies the clear: `started`,
  failures 0), `test_clear_backoff_ignores_job_running_at_request` (job running at the request, errors
  after it -> its result is not folded into failures; the following tick `started`),
  `test_request_clear_backoff_unknown_project_returns_zero`, `test_snapshot_is_a_copy` (mutating it does
  not change the scheduler).
  `tests/test_runtime_coordinator_snapshot.py`: `test_snapshot_idle_then_running_then_last`,
  `test_snapshot_last_error_kept_raw` (raw kept; the route decides who sees it).
  `tests/test_views_cache.py`: `test_group_cache_counts_hits_misses_evictions`,
  `test_group_cache_counts_waits_and_fallbacks`, `test_group_cache_stats_by_project`,
  `test_row_memo_stats_context_resets`,
  `test_coverage_counts_reuses_health_cache` (a second call at the same generation does not call
  `store.view_health`; the entry is the one `ViewService` reads for its notices),
  `test_health_cache_put_drops_older_generation_of_same_project` (put at gen B removes the gen A entry of
  the same (cache store, project); other projects' entries untouched),
  `test_health_cache_other_projects_survive_overview_sweep` (20 projects' coverage read, then a managed
  project's entry is still a hit).
  `tests/test_views_prewarm.py`: `test_prewarm_stats_record_pass`, `test_prewarm_stats_record_failure_class_only`
  (the exception message is not stored), `test_prewarm_stats_restart_counted`.
  Registry: `test_peek_never_builds` (`peek` on an unopened project -> None; `_runtimes` and
  `prewarm._services` unchanged), `test_kick_prewarm_returns_kick_result` (False with nothing
  registered, True after `get`).
- [ ] **Step 2:** run those files: failing.
- [ ] **Step 3: Implement.**
  - Scheduler: a `self._snap_mu` lock guarding `self._last_tick_at`, `self._last_results` (written once at
    the end of `tick`, `backend/scheduler.py:191-192`) and `self._clear_requested: dict[str, object]`
    (pid -> the `ps.job` running at request time, or None). In the per-project loop the clear is consumed
    **after** `self._harvest(pid, ps)` and **before** the `ps.skip` check (`:157-163`): zero
    `ps.failures` / `ps.skip`; if the job recorded at request time is still `ps.job`, mark it ignored
    (`ps.ignore_job = job`; `_harvest` drops an ignored job's result without `_failed`). So
    `_ProjectSchedule` is only ever mutated on the scheduler thread.
  - Coordinator: `SyncJob.started_at` set in `_launch` (`backend/runtime.py:125`); `snapshot()` reads
    `self._job` / `self.last_job` under `self._mu`.
  - Registry: `peek` returns `self._runtimes.get(pid)` under `self._lock` (no build, no `_stale`
    handling); `kick_prewarm` returns `self.prewarm.kick(...)` (False when pre-warm is off). Existing
    callers ignore the value.
  - Caches: counters as ints incremented inside the existing `with self._mu:` blocks of
    `GroupResultCache.get/put/claim/take_fallback` (`backend/views.py:523-574`) and `RowMemoCache.get`
    (`:368-377`). **No** build-kind Counter: instrumentation's `obs.record_view_build` already counts
    `hit|incremental|full` at the log site (`:2120-2127`); one counter, one lock, per request.
    `byProject` = count of keys by `key[1]` (key layout `(id(store), project_id, view, ...)`, `:1948`,
    `:1970`).
  - `_HealthCache.get`: on put, drop the entries with the same `(key[0], key[1])` and another generation
    (only the latest generation is ever read again), so the cache holds at most one entry per
    (cache store, project); `max_items` becomes `max(16, 2 x projects)` (the registry sets it at startup
    and when a project is created), so an overview over many projects never evicts the entries the
    managers' notices use.
  - Pre-warmer: `_pass` (`:1071-1105`) records `{"at": wall(), built, total, ms}` under `self._mu`; the
    `except Exception` branch records `type(e).__name__` and the time; restarts counted where
    "restarted by a newer write" is logged.
  - `coverage_counts(...)`: module-level, `gen = GENERATIONS.get(cache_store, store, pid, ttl)` then
    `HEALTH_CACHE.get((id(cache_store), pid, gen), lambda: store.view_health(pid), cache_store)`, the
    exact key of `:1786-1788`, so the portal and the managers' notices share one entry. `ViewService`'s
    own read (`:1783-1788`) is refactored to call it (one code path).
- [ ] **Step 4:** `poetry run pytest -n auto` green; timing check once:
  `poetry run pytest tests/test_views_groups_perf.py -m timing` (no `-n`).
- [ ] **Step 5: Commit** `feat(admin): in-process snapshots for scheduler, sync jobs, caches, warm-up`.

**What can go wrong**
- *Counter code slows the view path or adds lock contention.* Mitigation: increments only inside locks
  already taken; build kinds counted once, by instrumentation; timing check run once before the commit.
- *Data race on scheduler state from a request thread.* Mitigation: requests never touch
  `_ProjectSchedule`; they read a copy published under `_snap_mu` and enqueue clears.
- *A clear undone by a job finishing in the same tick.* Mitigation: applied after `_harvest`; a job
  running at request time is ignored (two tests above).
- *Stats leak ids or user names.* Mitigation: stats hold counts keyed by project id only (resolved to names
  in the route); no view ids, oids or query text; failure messages are not stored (class name only).
- *Memory growth.* Mitigation: per-project dicts bounded by the number of projects; dropped in
  `Scheduler.tick` when a project stops being syncable (`:138-140` already prunes `_state`; prune
  `_last_results` and `_clear_requested` the same way); `HEALTH_CACHE` one entry per (store, project).

### Task 3: Store: cross-project audit search, facets, name lookups, index (hot files; sequential)

**Run only after** the small-batch (17), retire-legacy A-D, internal-columns (18) and instrumentation
`sync_runs` store tasks (4-5, migration 19) are merged into `release/next2`; the response dashboard's Task
3b follows this task (rule 2; master sequence §5). Re-read `db.MIGRATIONS`: the last must be 19; this
task adds 20.

**Files:** `backend/db.py` (migration `_MIGRATION_AUDIT_SEARCH`), `backend/store.py` (protocol),
`backend/pg_store.py`, `tests/fakes.py`, `tests/test_store_contract.py`, `tests/test_migrations_lint.py`
(nothing to change unless the grandfather number moved), `tests/test_audit_search_perf.py` (new,
Postgres only, `timing` marker).

**Interfaces:**
```python
@dataclass(frozen=True)
class AuditQuery:
    project_id: str | None = None      # None = all projects
    firm_only: bool = False            # rows with project_id IS NULL
    actions: tuple[str, ...] = ()
    by: str | None = None              # exact match on the stored by_user (picked from the facets)
    since: datetime | None = None      # inclusive
    until: datetime | None = None      # exclusive
    before: tuple[datetime, int] | None = None   # keyset cursor (at, id)
    max_id: int | None = None          # export: only rows with id <= max_id (pinned at count time)
def search_audit(self, q: AuditQuery, limit: int) -> list[dict]
    # [{"id", "at", "by", "projectId", "action", "detail"}], newest first (at DESC, id DESC)
def count_audit(self, q: AuditQuery, cap: int) -> tuple[int, bool, int | None]
    # (count up to cap, over_cap, max id of the matching rows); count runs as
    # SELECT count(*) FROM (SELECT 1 ... LIMIT cap + 1): never a whole-table count
def audit_detail_bytes(self, q: AuditQuery) -> int
    # sum(octet_length(detail::text)) over the matching rows with id <= q.max_id (export byte budget:
    # the uncompressed text size; never pg_column_size, which is the compressed on-disk size);
    # called only after count_audit said "not over cap", so it scans at most 20,000 rows
def audit_export_refs(self, q: AuditQuery, limit: int) -> list[dict]
    # narrow keyset page for the export's name pass: [{"id", "at", "projectId", "action", "refs"}] where
    # refs = only the detail keys summaries resolve (detail->>'rfi', 'view', 'field', 'option', ...:
    # the key list is admin_portal.AUDIT_REF_KEYS, passed in as fixed SQL fragments); never the full detail
def audit_by_values(self) -> list[str]  # distinct by_user, sorted (cached by the route, see Task 4)
def audit_actions_seen(self) -> list[str]  # distinct action (same cache)
    # Round 3: both are a recursive "skip scan" over their own index (`audit_log_by_at`,
    # `audit_log_action_at`): one index probe per distinct value, never a SELECT DISTINCT over the
    # table, so their cost grows with the number of people / actions, not with audit_log's size
def rfi_numbers(self, project_id: str, ids: Iterable[str]) -> dict[str, str | None]
def view_names(self, project_id: str, ids: Iterable[str]) -> dict[str, tuple[str, str]]
    # id -> (name, visibility); the summary words non-shared views "a private view"
```
Migration (expand-only, four indexes; converge r3: starts with `SET LOCAL lock_timeout = '5s';`, as
small-batch migration 17 does, because `migrate` runs with `statement_timeout = 0`, `backend/db.py:664`):
```sql
SET LOCAL lock_timeout = '5s';
CREATE INDEX audit_log_at ON audit_log (at DESC, id DESC);
CREATE INDEX audit_log_project_at_id ON audit_log (project_id, at DESC, id DESC);
CREATE INDEX audit_log_by_at ON audit_log (by_user, at DESC, id DESC);
CREATE INDEX audit_log_action_at ON audit_log (action, at DESC, id DESC);
```
The second serves project-filtered keyset pages without a sort (the existing `audit_log_project_at
(project_id, at DESC)`, `backend/db.py:307`, has no `id`, so `ORDER BY at DESC, id DESC` needed a sort on
ties). The old index is kept (expand-only; dropping it is a later contract step, not this plan).
Round 3 (verified `db.py:303-307`: no index covers `by_user` or `action`): the third and fourth serve
the `by` / `action` filtered page and count (an index range scan on the equality + keyset, not a walk of
the whole `(at, id)` index until the cap) and the facets' skip scans:
```sql
WITH RECURSIVE t(v) AS (
  (SELECT by_user FROM audit_log ORDER BY by_user LIMIT 1)
  UNION ALL
  SELECT (SELECT by_user FROM audit_log WHERE by_user > t.v ORDER BY by_user LIMIT 1)
  FROM t WHERE t.v IS NOT NULL)
SELECT v FROM t WHERE v IS NOT NULL;   -- same shape on action
```
(`by_user` and `action` are `NOT NULL`, `db.py:303-306`, so a NULL ends the recursion.) Four indexes on an
append-only table written ~2k rows a day cost nothing measurable on insert.

Volume assumption (corrected): `audit_log` is no longer "thousands of rows". The internal-columns plan
expects ~1-2k `internal_value_set` rows a day with up to 10 kB detail, and `migrate-legacy` audits each
decision copy (~0.7-1.5M rows within 1-2 years). Every query here is bounded: page = keyset + LIMIT on
an index; count = capped subquery on the index matching the filter; facets = skip scans (one probe per
distinct value), cached (5 min, per process), and the action list is built from `AUDIT_LABELS` plus the
cached distinct actions (so new or unknown actions still appear); `by` is an exact match on the stored value (the UI
picks it from the facet list; `upn` is stored as Entra sends it), so it is an index-friendly equality
filter applied on the ordered scan, not a `lower()` walk. Case (converge r2): `by_user` keeps Entra's spelling
(`backend/auth.py:84`, often `First.Last@Firm.com`) while `FIRM_ADMINS` / `FIRM_PRINCIPALS` are lowercased
(`backend/settings.py:97-98`), so the facets route (Task 4) folds case when it merges them: a settings email
is added only when no stored `by_user` equals it case-insensitively (`casefold()`), otherwise the stored
spelling is listed (it is the one that matches rows); stored values are never rewritten. Two stored
spellings of one address that differ only by case are both listed (each matches its own rows exactly).

- [ ] **Step 1: Failing contract tests** (`tests/test_store_contract.py`, run on fake and Postgres):
  `test_search_audit_all_projects_newest_first`, `test_search_audit_filters_project_action_by_dates`,
  `test_search_audit_by_is_exact_match`, `test_search_audit_firm_only_rows`,
  `test_search_audit_keyset_cursor_no_gaps_no_dupes` (two rows with equal `at`: ordering by id breaks the
  tie; paging returns each once; also with a project filter), `test_search_audit_max_id_bound`,
  `test_count_audit_matches_search_and_caps` (cap 3 over 5 rows -> `(3, True, max_id)`),
  `test_audit_detail_bytes_sums_matching_rows_only` (filters and `max_id` respected; fake uses
  `len(json.dumps(detail).encode())`, Postgres `octet_length(detail::text)`: the contract asserts both
  agree within 10% on the same rows (jsonb text adds spaces after `:`/`,`), monotonic and > 0;
  Postgres only: a row whose detail is 10 kB of `repeat('a', 10000)` measures >= 10,000 bytes although
  its `pg_column_size(detail)` is under 1,000), `test_audit_export_refs_narrow` (returns the ref keys only: a row whose detail has a
  10 kB `before` text comes back without it; same ids and order as `search_audit`),
  `test_audit_by_values_distinct_sorted`, `test_rfi_numbers_missing_ids_absent`,
  `test_view_names_returns_visibility` (private views come back with `visibility != "shared"`),
  `test_audit_search_indexes_exist` (Postgres only: `pg_indexes` has `audit_log_at`,
  `audit_log_project_at_id`, `audit_log_by_at` and `audit_log_action_at`),
  `test_audit_actions_seen_distinct_sorted`; migration-list tests bumped to `list(range(1, N+1))`.
  Converge r3 (lock timeout, mirrors small-batch's migration-17 lock test; Postgres only, no `-n`):
  `test_migration_20_sets_lock_timeout` (the migration's SQL starts with `SET LOCAL lock_timeout`) and
  `test_migration_20_lock_timeout_fails_fast_and_retries` (a second connection opens a transaction holding
  ROW EXCLUSIVE on `audit_log` (an uncommitted INSERT); `db.migrate` raises within ~6 s, `pg_indexes` has
  none of the four new indexes and `schema_migrations` lacks 20; after the holder rolls back, `migrate`
  succeeds and all four indexes exist).
  `tests/test_audit_search_perf.py` (Postgres only, `-m timing`, no `-n`): **1,500,000** audit rows over
  10 projects and ~40 people (Round 3: the 1-2 year volume), generated server-side with
  `INSERT ... SELECT generate_series` (small `detail` for most rows, 20,000 rows of 10 kB
  `internal_value_set` detail, so the database stays near 1 GB), then `VACUUM ANALYZE audit_log`:
  first page all projects, first page one project, a page with `by` + `action`, a page and
  `count_audit(cap=20000)` with a **rare** `by` (10 rows in the whole table) and with a rare action,
  `count_audit(cap=20000)` unfiltered, `audit_by_values()` and `audit_actions_seen()`, and
  `audit_detail_bytes` over 20,000 rows each under 200 ms (the bytes sum under 1 s: it detoasts every
  matching row; if it misses that, add a nullable `detail_bytes integer` column to `audit_log` in the same
  migration, written by `add_audit`, and sum `coalesce(detail_bytes, octet_length(detail::text))`; log the
  choice in the commit; every one far
  below the 5 s `REQUEST_STATEMENT_TIMEOUT_MS`); `EXPLAIN` of the project page shows no Sort node and
  `EXPLAIN` of the facets shows no Seq Scan on `audit_log`; `audit_export_refs` over 20,000 rows of 10 kB detail
  in pages of 200 fetches under 5 MB in total (sum of returned row sizes).
- [ ] **Step 2:** `poetry run pytest tests/test_store_contract.py -n auto -q` (fake variants) fails.
- [ ] **Step 3: Implement.** SQL built from fixed fragments with parameters only (no string-interpolated
  values); `limit` clamped 1..1000 in the store; `rfi_numbers` selects `id, custom_identifier` (no `data`
  payload); `view_names` reads `views (id, name, visibility)`. Fake mirrors the ordering and filters
  exactly.
- [ ] **Step 4:** fast suite `poetry run pytest -n auto` green; Postgres:
  `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local PG_TEST_DB=cadocmgr_test_admin poetry run pytest tests/test_store_contract.py tests/test_migrations_lint.py -rs`
  (no `-n`) green with 0 Postgres skips (§3 acceptance rule); the same prefix with
  `tests/test_audit_search_perf.py -m timing -rs` once (0 skipped).
- [ ] **Step 5: Commit** `feat(admin): audit search, facets and name lookups (migration 20)`.

**What can go wrong**
- *Migration number collision with parallel plans.* Mitigation: taken at build time after 17-19 and
  `sync_runs` merged; the migration is self-contained (depends only on `audit_log`, migration 4) so its
  number can move at merge, like `backend/db.py:337-348` notes.
- *Index build blocks audit inserts on the live DB.* Migrations do **not** run before traffic: during
  the App Service deploy overlap the old instance keeps writing audited rows (decisions, view saves,
  member changes, downloads; audit rows are written in the same transaction, `backend/store.py:868-882`,
  `backend/pg_store.py:1096-1145`). `CREATE INDEX` takes a SHARE lock: without a limit it would wait
  behind any open old-instance transaction that inserted into `audit_log` (`migrate` sets
  `statement_timeout = 0`, `backend/db.py:664`) and every audited write would queue behind it and fail
  on the old instance's 5 s request statement timeout. Mitigation (converge r3): the migration starts
  with `SET LOCAL lock_timeout = '5s'`, so a blocked attempt rolls back cleanly (no index left behind)
  and `DbState` retries (`backend/runtime.py:431-447`, then background re-attempts). The builds
  themselves hold the lock for well under a second per index at tens of thousands of rows (measure with
  `SELECT count(*) FROM audit_log` read-only before the release); if the count is over ~1M, the release
  note says so and the operator deploys in the quiet hours.
- *The audit-log protection trigger (small-batch migration 17) refuses UPDATE/DELETE.* No conflict: this
  task only reads and inserts. `test_search_audit_*` must not clean up with DELETE (the fixture recreates
  the DB).
- *Slow cross-project scans with selective filters (a rare action over a long range).* Mitigation: the
  `(by_user, ...)` and `(action, ...)` indexes (Round 3) and the 1.5M-row perf test with rare values; the
  page is LIMITed. A combination still slow (e.g. rare action + rare person) is a perf-test failure to fix,
  not a full scan accepted silently.
- *Facets grow with the table.* Mitigation: skip scans over their own index (cost = distinct values),
  `EXPLAIN` test, 5-min cache.

### Task 4: Admin API (routes added to `backend/app_admin.py`)

**Starts after** instrumentation Task 6 merged (it creates `backend/app_admin.py`, moves
`/api/admin/health` + `/api/admin/metrics` there once and adds `/api/admin/sync-runs`), and after Tasks
1-3. This task neither creates the module nor moves those routes.

**Files:** modify `backend/app_admin.py` (portal routes inside `add_admin_routes(app)`), `backend/app.py`
(audit full-sync starts in `sync_now`, `:1026-1038`), `tests/test_app.py` (`PROTECTED` rows,
`_template`, `_expect_forbidden`, Admin positive tests); create `tests/test_app_admin_portal.py`
(instrumentation owns `tests/test_app_admin.py`; a separate file avoids a shared hot test file).

**Routes (all `json_response`, all DB/process memory only):**

| Route | Who | Body |
|---|---|---|
| `GET /api/admin/overview` | Admin, Principal | `{version, now, viewer: "admin"|"principal", summary: {attention, upToDate}, projects: [...]}`; Principal rows: name, status, health state + worded code, sync times, `connected` bool, mode. Admin rows add: account name/email, connected at/by, raw last error, scheduler + coordinator snapshot (`registry.peek`; no runtime = idle), warm-up pass. **No coverage** (on demand, below). Each part fails alone: `{"scheduler": {"error": "unavailable"}}` (logged), never the whole response. |
| `GET /api/admin/coverage` | Admin | `{projects: {pid: counts | {"error": "unavailable"} | {"notAvailable": "not_syncable"|"archived"}}}`; counts through `views.coverage_counts(store, cache_store, pid)` only for syncable, conditions-mode, non-archived projects; never `registry.get`. |
| `GET /api/admin/projects/{pid}/status` | Admin | per kind `get_sync_state` (times, status, counts, warnings, raw error), coordinator snapshot (`peek`), scheduler entry, warm-up stats, coverage (as above, one project). 404 unknown. |
| `POST /api/admin/projects/{pid}/backoff/clear` | Admin | 404 unknown project before anything else; 409 `scheduler_off`; `{cleared: bool, failures}`; audited `sync_backoff_cleared {failures}` only when failures > 0 (no back-off: `{cleared: false, failures: 0}`, nothing written). |
| `POST /api/admin/projects/{pid}/prewarm` | Admin | 404 unknown; 409 `prewarm_off`; 409 `not_syncable`; `{kicked: true}` or, after the register-and-retry of §2.3, `{kicked: false, reason: "nothing_to_warm"}`. |
| `GET /api/admin/audit` | Admin | query `project` (id or `firm`), `action` (repeatable), `by`, `since`, `until`, `cursor`, `limit` (1-200, default 100) -> `{entries: [{at, by, project: {id, name} | null, action, label, summary}], next: cursor | null}`. Bad dates/cursor -> 400. |
| `GET /api/admin/audit/count` | Admin | same filters -> `{count, overCap, cap: 20000}` (`count_audit(q, cap)`; the result line and the Export button state). |
| `GET /api/admin/audit/facets` | Admin | `{actions: [{action, label, group}], by: [...], projects: [{id, name}]}`; actions = `AUDIT_LABELS` keys + the cached `audit_actions_seen()` (skip scan); `by` from the cached `audit_by_values()` (skip scan) plus each firm Admin / Principal from settings whose email matches no stored `by_user` case-insensitively (a match lists the stored spelling only, never the lowercased settings copy, so every entry filters to its rows; converge r2); cache 5 min per process (module dict + timestamp, lock). |
| `GET /api/admin/audit/export` | Admin | same filters; `text/csv; charset=utf-8` with BOM (Excel), `Content-Disposition` `activity-log-<PT stamp>.csv`; 409 `audit_export_too_large {count, cap, bytes?, byteCap?}` over 20,000 rows or over 50 MB of detail; audited `audit_exported` after the stream (below). CSV is compressible; `CompressResponses` only skips attachment downloads (`backend/runtime.py:396-397`). |
| `GET /api/admin/responses` | Admin, Principal | Task 4b. `{asOf, weeks: 26, projects: [row]}` (§2.2a), rows from `admin_portal.firm_response_row`, sorted by `sort_firm_responses`. |
| `GET /api/admin/members` | Admin | `{people: [{email, name, firmRole, leftCompany: bool, projects: [{id, name, projectStatus, role, initials, status: "active"|"inactive"|"former", signIn: "signed_in"|"invited"}], outsideCounts: {pid: n}}]}` from `list_directory(pid)` per project + `list_firm_people()`; incl. firm Admins/Principals with no membership. |
| `GET /api/admin/settings` | Admin | `admin_portal.settings_overview(...)` |
| `GET /api/admin/server` | Admin | `{process: obs.metrics() (incl. instrumentation's histograms, "views" build counts, client aggregates), pools, threads, acc: acc_stats.snapshot() with project names added, caches: views.cache_stats() with names, scheduler: snapshot}`. |

The cursor is an opaque base64url of `"<at iso>|<id>"`, validated on decode (400 `bad_cursor`).

**Names for audit summaries:** one `audit_ids` pass per page, then per project one `rfi_numbers`, one
`view_names` (with visibility) and the catalog. `load_catalog` is **not** cached (`backend/catalog.py:
318-327`: `get_catalog` + `get_config("rfi_types")` + `build_catalog` on every call; the earlier claim
"already cached per process" was wrong). The route keeps a small LRU (16 entries, lock) keyed by
`(id(store), pid, context part of GENERATIONS)` (`store.split_generation`, the same context key the
view caches use), so a catalog is rebuilt only when that project's context changed.

**Export streaming:** 1. `count_audit(q, 20000)` -> over cap: 409; else pin `until = min(until, now)` and
`max_id`, then `audit_detail_bytes(q)` -> over `AUDIT_EXPORT_BYTE_CAP = 50 MB`: 409
`audit_export_too_large {count, cap, bytes, byteCap}` (nothing streamed, nothing audited). 2. Collect the
ids to resolve in a **narrow** keyset pass (`audit_export_refs(q, 200)` pages: id, at, project, action and
only the `AUDIT_REF_KEYS` values; never the full `detail`) and resolve names **once per project** for the
whole export. 3. Stream pages of **200** via `StreamingResponse` (≤ ~2 MB of detail per page at 10 kB rows,
far below the 5 s statement timeout; each page's rows are dropped before the next is read, so peak memory
is one page plus the name maps);
each page is its own short `store.search_audit(..., max_id=max_id)` call (connection checked out and
returned inside the call; **no transaction or connection held across a `yield`**), so a slow client
never pins one of the 5 request-pool connections and no single query nears the 5 s
`REQUEST_STATEMENT_TIMEOUT_MS` (`backend/app.py:159`). 4. The body is an **async** generator owned by
the route (converge r3), never a sync generator: Starlette 1.10 wraps a sync iterable in
`iterate_in_threadpool`, which never closes it, and uvicorn reports ASGI spec 2.3, so on
`http.disconnect` the task group cancels the wrapper and the sync generator's `finally` would run
whenever it is garbage-collected, usually on the event-loop thread (a blocking pool checkout + INSERT
stalling the single worker), late or never. So each page is fetched with
`await anyio.to_thread.run_sync(store.search_audit, ...)`, and the generator's `finally` writes
`audit_exported {filters, rows: written, complete: bool}` with project `NULL` inside
`with anyio.CancelScope(shield=True): await anyio.to_thread.run_sync(store.add_audit, ...)`, so it runs
off the event loop, exactly once, also on cancellation (complete only when the last page was sent).

**Route-coverage test (`tests/test_app.py`):** `test_requires_bearer_except_oauth_routes` (`:265-271`)
asserts every declared `/api` route is in `PROTECTED` or `PUBLIC`. Add a `PROTECTED` row per new route
(`"admin"` or `"firm_viewer"`); extend `_template` (`:255-262`) with
`.replace("/api/admin/projects/" + P, "/api/admin/projects/{pid}")` (before the generic project
replacement); teach `_expect_forbidden` (`:420-426`) `"firm_viewer"` = forbidden unless the role is a
principal (`principal`, `principal_assigned`). Add Admin positive checks (`test_admin_routes_ok_for_admin`,
parametrized over the `"admin"` / `"firm_viewer"` rows: Admin gets 2xx/409, never 403), so Admin-only
routes are proven to work for Admins, not only refused for others.

- [ ] **Step 1: Failing tests** in `tests/test_app_admin_portal.py` (using `tests/test_app.py`'s `make`,
  `ADMIN_AUTH`, `PRINCIPAL_AUTH`, `PM_AUTH`, `AUTH`):
  `test_overview_admin_full_principal_limited` (Principal: no `accountEmail`, no coverage, error as code
  `sync_failed` for raw text, archived project absent),
  `test_overview_other_roles_403`, `test_overview_never_calls_acc` (fake client call log empty after the
  request), `test_overview_builds_no_runtime` (20 projects incl. archived / setup / unconnected:
  `registry._runtimes` and `registry.prewarm._services` unchanged after the request),
  `test_overview_part_failure_is_loud_not_fatal` (scheduler snapshot raising -> that part
  `{"error": "unavailable"}`, status 200),
  `test_coverage_on_demand_part_failure` (store `view_health` raising -> that project's
  `{"error": "unavailable"}`), `test_coverage_skips_legacy_archived_unsyncable` (worded
  `notAvailable`, no `view_health` call),
  `test_overview_backoff_from_scheduler` (scheduler with failures -> `health.state == "backoff"`),
  `test_overview_reads_bounded_per_project` (20 fake projects; store calls per project bounded),
  `test_project_status_detail_admin_only`, `test_clear_backoff_audited_and_applied`,
  `test_clear_backoff_no_backoff_not_audited`, `test_clear_backoff_unknown_project_404_no_audit`,
  `test_clear_backoff_scheduler_off_409`, `test_prewarm_unknown_project_404`,
  `test_prewarm_kick_admin_only_and_off_409`, `test_prewarm_registers_entry_point_when_nothing_known`
  (fresh registry: first kick False -> project registered -> `{kicked: true}`),
  `test_prewarm_nothing_to_warm_worded` (kick stays False -> `reason == "nothing_to_warm"`),
  `test_admin_writes_do_not_kick_project_prewarm` (PrewarmOnWrite not triggered by `/api/admin/...`
  except the explicit prewarm route),
  `test_audit_search_filters_and_cursor`, `test_audit_summary_has_no_ids` (decision rows: the JSON
  contains neither RFI nor view ids outside `project.id`), `test_audit_summary_private_view_worded`,
  `test_audit_bad_cursor_400`, `test_audit_count_capped`, `test_audit_facets_include_labelled_actions_and_cached`
  (second call within 5 min reads no store), `test_audit_facets_by_folds_case_with_settings` (stored row
  `by_user="First.Last@Firm.com"` + `FIRM_ADMINS=first.last@firm.com` -> exactly one `by` entry,
  `First.Last@Firm.com`; `GET /api/admin/audit?by=<that entry>` returns the row; a settings admin with no
  rows is still listed),
  `test_audit_export_csv_headers_bom_and_injection_guard`, `test_audit_export_over_cap_409`,
  `test_audit_export_pinned_to_count` (rows inserted during the export are not in the file; CSV rows ==
  count), `test_audit_export_audited_after_stream_with_rows_written`,
  `test_audit_export_disconnect_audits_once_off_loop` (converge r3: drives the ASGI app directly, not
  `TestClient`, with ASGI spec 2.3 like uvicorn; `receive` yields `http.disconnect` after the first body
  chunk; asserts exactly one `audit_exported` row with `complete: false` and `rows` = rows sent, and that
  the fake store recorded `threading.current_thread()` for that `add_audit` call as a worker thread, not
  the event-loop thread),
  `test_audit_export_releases_connection_between_chunks` (a pool-checkout counter on the store returns
  to zero between chunks), `test_audit_export_over_byte_budget_409` (`audit_detail_bytes` over the cap ->
  409 with `bytes` / `byteCap`, no `search_audit` call, no audit row), `test_audit_export_name_pass_is_narrow`
  (the name pass calls `audit_export_refs`, never `search_audit`; stream pages are `limit=200`), `test_audit_export_resolves_names_once_per_project` (store call counter),
  `test_audit_names_catalog_cached_by_context_generation`,
  `test_members_across_projects_includes_firm_people`,
  `test_members_lists_inactive_and_former_with_status` (an inactive member and a former person: both
  present, `status` set, `signIn` separate),
  `test_settings_never_contains_secrets` (sentinel secrets in the app's `Settings`; none in the body),
  `test_server_stats_names_projects`, `test_server_reads_view_build_counts_from_obs`.
  In `tests/test_app.py`: `test_full_sync_start_audited_incremental_not` (next to
  `test_full_sync_requires_admin`, `:493`), the `PROTECTED` rows, `_template` and `_expect_forbidden`
  changes, `test_admin_routes_ok_for_admin`.
- [ ] **Step 2:** `poetry run pytest tests/test_app_admin_portal.py tests/test_app.py -n auto -q` fails.
- [ ] **Step 3: Implement.** `require_firm_viewer` = `require_user` + `is_admin or is_principal` else
  `Forbidden` (in `app_admin.py`). Principal rows built with `public_error(Access("principal", False),
  err)`. Overview reads per project: `list_projects` (once), `get_acc_identity`, `sync_health`;
  snapshots from `app.state.scheduler` and `registry.peek(pid)` (memory). It never calls `registry.get`.
  Every `/api/admin/projects/{pid}/...` route starts with `store.get_project(pid)` -> 404.
- [ ] **Step 4:** fast suite green; Postgres variants of touched test files with any (none: fake store).
  Export perf once (new `tests/test_audit_export_perf.py`, Postgres only, `-m timing`, no `-n`, run with
  the §3 `ENV_FILE=... PG_TEST_DB=cadocmgr_test_admin ... -rs` prefix; 0 skipped or the step fails): 20,000
  rows of 2.5 kB detail (50 MB uncompressed, exactly at the byte budget) and, separately, 20,000 rows of
  10 kB (must 409 on the byte budget without reading any row's detail); the fixture text is hard to
  compress (concatenated `md5(random()::text)`, never `repeat()`), and the test first asserts that
  `sum(pg_column_size(detail))` and `audit_detail_bytes` disagree on a compressible control set (10 kB
  `repeat()` rows: compressed size under a fifth of the measure), so the 409 proves the limit acts on the
  decoded size: the at-budget export completes under 60 s,
  peak Python allocation growth under 60 MB, measured with `tracemalloc` (stdlib; works on the Windows
  dev machine, where `psutil` is not installed and `backend/obs.py` `rss_mb()` returns None):
  `tracemalloc.start()` before the request, `tracemalloc.get_traced_memory()[1]` (peak) read per
  streamed page, `tracemalloc.reset_peak()` not used, assert `peak - baseline < 60 * 2**20`;
  `tracemalloc.stop()` in a `finally`. No new dependency. And no single store call over 1 s.
- [ ] **Step 5: Commit** `feat(admin): admin portal API`.

**What can go wrong**
- *The overview gets slow with more projects (~3 small reads each on the request pool).* Mitigation:
  coverage moved off the poll (on demand); Admin-only parts skipped for Principals; 60 s client polling
  only while visible; `test_overview_reads_bounded_per_project`. If it ever exceeds ~1 s, add a bulk
  `sync_states_all()` store method (hot file, later).
- *The poll builds runtimes or pre-warm work for unused projects.* Mitigation: `peek`, module-level
  coverage, `test_overview_builds_no_runtime`.
- *Raw error text reaches a Principal.* Mitigation: one code path (`public_error`) and the role test.
- *A request thread blocks on the scheduler or coordinator.* Mitigation: snapshots copy under their own
  short locks; no waits.
- *Audit export pins a pool connection or grows past the count.* Mitigation: per-page store calls, no
  transaction across `yield`; `max_id` pin; the two tests above.
- *A large export saturates the single B1 core / memory (200 MB of jsonb decoded twice).* Mitigation: 50 MB
  byte budget checked before any detail is read; narrow name pass (no `detail`); 200-row stream pages; the
  RSS/timing perf test.

### Task 4b: Firm response numbers (`GET /api/admin/responses`)

**Starts after** Task 4 and after the response dashboard's Task 4 has merged into `release/next2`
(consistency pass 2026-12-05: built in stage 6, right after dashboard Task 4, together with the Projects
tab's headline-number columns that read this route; §5 item 0: `DashboardService`, `ProjectRuntime.dashboard`, `DASHBOARD_FACTS`, `views.FOREGROUND_BUILDS`; not
"on `main`": the three plans ship in one PR). Touches `backend/app_admin.py`,
`backend/dashboard.py` (the dashboard plan's module, not a hot file; a small additive change),
`backend/projects.py` (the daily queue in the coordinator's `on_finished` hook, Round 3),
`tests/test_app_admin_portal.py`, `tests/test_dashboard_firm_headlines.py` (new), and `backend/views.py`
only if Step 0 finds the row-snapshot bypass below needs it (then this task takes the `views.py` slot right
after Task 2, §5).

**Why not compute on the request thread** (Round 2, verified): `DashboardService` reads its rows through
`ViewService._group_rows(..., gen)` -> `ROW_SNAPSHOTS` (`views.py:1752-1754`), which holds only
`LIVE_ROWS_MAX_PROJECTS = 2` projects (`views.py:168,307`); `DASHBOARD_FACTS` / `DASHBOARD_MEMOS` hold 4. A
sequential loop over 3+ projects would push out the snapshots and dashboard memos of the projects people
have open (their next table request re-reads every live row with its payload, on B1), and with 5+
projects every click and every Retry would rebuild every project. So the firm route never builds.

**Design:**
- `FIRM_HEADLINES` (module-level in `backend/dashboard.py`, lock-guarded dict, bounded by the number of
  projects): key `(id(cache store), project_id)` -> `(gen, pt_today, admin_portal.firm_headline(summary),
  built_at)`. Filled by every project-scope (`view_id is None`), `weeks == 26`
  `DashboardService.summary` call **of a non-admin viewer** (`not user.is_admin`; the dashboard page's
  default) after `summarize`, and by the firm builder below (`FIRM_VIEWER`, non-admin). Round 3 (verified
  `views.py:1718,1760`: `WARN_SCOPE_BROKEN` / `WARN_GROUPS_BROKEN` are added only for admins, and the
  dashboard keys its facts by `bool(user.is_admin)`): an Admin's summary never fills it, and
  `firm_headline` keeps only `FIRM_WARNINGS_ALLOWED` codes, so the row is the same whoever last opened the
  project. A few hundred bytes per project; no RFI numbers, nothing viewer-specific (only the
  `can_see_initials=False` parts and the allowed warning codes).
- **Daily refresh (Round 3):** the coordinator's `on_finished` hook (`backend/projects.py:86`, already
  called after every sync run to kick the pre-warm) also calls `FIRM_BUILDER.daily(pid)`: when that run
  succeeded (`coordinator.last_job.result` status ok, `runtime.py:64-71`; skipped / error runs do not count; any trigger) and the project has not been queued yet this
  Pacific day (in-memory `{pid: pt_day}`, under the builder's lock; reset on restart, so the first sync
  after a deploy queues it), the project is queued (non-archived, firm-headline eligible: platform project
  + identity with `user_id`, connected or not; converge r4.2. A sync run cannot succeed while disconnected,
  so a disconnected project is built by `request` on a tab open, not daily). Cost ≈
  one background build per project per day (one at a time, yields to foreground builds, `snapshot=False`),
  so the Monday-morning view is current at first look without anyone opening each dashboard. Never raises
  into the hook (logged).
- `GET /api/admin/responses` (request thread, cheap): projects = non-archived, firm-headline eligible
  (converge r4.2: `admin_portal.firm_headline_eligible(project, identity)` = platform project set and
  `identity.user_id` present, `connected` not required; replaces "conditions-mode, syncable"),
  visible to the viewer (Principal: non-archived). Ineligible rows: `{"notAvailable": "archived" |
  "no_platform_project" | "never_connected"}`, no builder request. Per project one `GENERATIONS.get` (cached ~1 s; a
  `view_generation` read otherwise; no row read) and a `FIRM_HEADLINES` lookup: same gen and same PT day
  -> fresh row; older -> the row with `updating: true` and its `asOf`; missing -> `{"pending": true}`.
  If any row is missing or stale: `FIRM_BUILDER.request(pids)`, and the route returns at once (no
  waiting). It reads no RFI rows and no `rfi_received`, and touches no `ROW_SNAPSHOTS` / `GROUP_CACHE` /
  `ROW_MEMOS` / `DASHBOARD_MEMOS` / `DASHBOARD_FACTS` entry. Round 3: each row also carries `pms`: the
  names (display name, else e-mail; never an oid) of the project's PMs. **converge r1 (stage 6 source):**
  `store.list_members(pid)` filtered to `role == "pm"` (`backend/pg_store.py:774`, `_member_view`:
  `name`, `email`, `role`); `list_directory` does not exist until people-directory (stage 7, after
  Monday), and before it nobody is inactive, so every member is current. **Stage 7 task (with
  people-directory):** switch the read to `store.list_directory(pid)` (status `active`, role `pm`) and
  extend `test_responses_lists_active_pm_names` with the inactive-PM case. One read per project,
  cached per process 5 min (the facets' cache pattern), so a principal knows whom to call about overdue
  items.
- `FIRM_BUILDER` (one daemon thread per process, started lazily; **one build at a time process-wide**): a
  `request` while it runs only adds pids to its queue (deduplicated), so a double click or two viewers
  never start a second loop. Per project: `FOREGROUND_BUILDS.wait_idle(10)` (`views.py:599`) so it never
  competes with a request build; `rt = registry.get(pid)` (firm-headline eligible, non-archived only; converge r4.2: a disconnected
  project too: `registry.get` does not require syncability (`projects.py:52-72`, the client is built
  but never called), and the summary is DB only, so it is built once per generation with no ACC call,
  then reused from `FIRM_HEADLINES` while its generation is unchanged, which a frozen project's is); `(rt.dashboard or DashboardService(rt.views))` (`ProjectRuntime.dashboard`
  is optional, default None: the dashboard route's own fallback) `.summary(None, FIRM_VIEWER, weeks=26,
  snapshot=False)`. New keyword `snapshot=False` on `summary`: rows read with `_group_rows(..., gen=None)`
  (the direct `store.view_rows` path, `views.py:1755-1756`: no `ROW_SNAPSHOTS` get or put,
  `versions=None`), so the memo path is off exactly as during a re-derivation (no `DASHBOARD_MEMOS`
  get/put) and the facts list is **not** put in `DASHBOARD_FACTS`; only `FIRM_HEADLINES` is written. Reads
  go through the pre-warm store (`PREWARM_POOL_SIZE` 2, `app.py:157,376`) when the pre-warmer exists, else
  the request store. A failure is logged with the project id and exception class only and kept as
  `{"error": "unavailable", at}` for that project (row "Couldn't read" + Retry; a later success replaces it).
- `FIRM_VIEWER`: a fixed non-admin `User` (no initials), so the headline is the same for every viewer.

- [ ] **Step 0:** verify against the merged dashboard code: `DashboardService.summary` signature,
  `dashboard_members` / `_group_rows(gen=None)` path, `ProjectRuntime.dashboard` default. If the snapshot
  bypass needs a `views.py` change it is one keyword passed through (callers unchanged).
- [ ] **Step 1: Failing tests** (`tests/test_app_admin_portal.py`, `tests/test_dashboard_firm_headlines.py`):
  `test_responses_admin_and_principal_ok_others_403` (+ a `PROTECTED` `"firm_viewer"` row in
  `tests/test_app.py`), `test_responses_principal_never_sees_archived`,
  `test_responses_rows_match_project_dashboard` (after the builder ran: each row's `awaitingNya`,
  `answeredWaitingOnOthers` count, `withNyaNow`, `overdue`, `dueToday`, `oldestAgeDays`, `onTime`
  (`rate`, `onTime`, `late`, `noDueDate`), `medianDays`, `responses` equal
  `GET /api/projects/{pid}/dashboard` for the same project, as Admin and as Principal: one source;
  converge r4.2: plus one project with `connected=False` and `user_id` kept, whose row equals its
  dashboard too and carries `WARN_DISCONNECTED`),
  `test_responses_archived_or_never_connected_not_available` (converge r4.2, replaces
  `test_responses_legacy_and_unsyncable_not_available`: archived, no platform project, no identity /
  no `user_id` -> worded reason, no builder request),
  `test_responses_disconnected_project_keeps_numbers` (converge r4.2: a synced project, then its refresh
  token dies (credentials deleted, `connected=False`, `user_id` kept) -> the row has the same numbers as
  `GET /api/projects/{pid}/dashboard`, warnings include `WARN_DISCONNECTED`, never `notAvailable`; cold
  cache -> `pending` and the builder builds it with no ACC call (the fake client raises on any call);
  a second click at the same generation -> no builder request; it sorts by its Overdue among the others),
  `test_responses_one_project_failure_is_loud` (the builder's summary raises for one project -> that row
  `{"error": "unavailable"}`, others present, 200),
  `test_responses_missing_rows_pending_and_builder_requested` (cold: every row `pending`; the route returns
  without waiting; the builder queue holds those pids),
  `test_responses_stale_row_shown_updating` (headline at an older gen or PT day -> row with
  `updating: true` and `asOf`, builder requested),
  `test_project_dashboard_fills_firm_headline` (a project-scope `weeks=26` dashboard request by Staff /
  Principal puts the headline; a view-scope or `weeks=52` request does not; an Admin's request does not),
  `test_admin_dashboard_call_leaks_no_admin_warning_to_principal` (broken scope: an Admin opens the
  project dashboard (gets `WARN_SCOPE_BROKEN`), then the builder runs, then a Principal's
  `/api/admin/responses` row carries no `WARN_SCOPE_BROKEN` / `WARN_GROUPS_BROKEN`),
  `test_firm_builder_daily_after_first_successful_sync` (two successful sync runs the same PT day -> one
  queue; an error / skipped run -> none; next PT day -> queued again; archived / never connected -> never; a
  raising builder does not break `on_finished`'s pre-warm kick),
  `test_responses_lists_active_pm_names` (stage 6: a PM member and a Staff member -> only the PM's name,
  e-mail when no display name; no oids; a project without a PM -> "No PM listed"; the members read is
  cached with the facets' 5-min cache, a second call reads no store; stage 7 adds: an active PM and an
  inactive PM -> only the active one's name, read from `list_directory`),
  `test_firm_click_keeps_open_projects_caches` (6 projects; user A has project P open: its
  `ROW_SNAPSHOTS` entry, `GROUP_CACHE` group and `DASHBOARD_MEMOS` / `DASHBOARD_FACTS` entries warm; a
  firm click + builder run over all 6 -> P's snapshot, group and dashboard memo are still hits
  (`ROW_SNAPSHOTS.reads` unchanged for P; dashboard memo hit), and no other project was added to
  `ROW_SNAPSHOTS` / `DASHBOARD_FACTS`),
  `test_firm_second_click_no_row_reads` (all 6 built, generations unchanged: a second click makes zero
  `view_rows` / `rfi_rows*` / `rfi_received` store calls and no builder request),
  `test_firm_builder_single_flight` (two concurrent requests and a double click -> one builder thread, each
  project built once; never two builds at once),
  `test_firm_builder_yields_to_foreground_build` (`FOREGROUND_BUILDS` active -> the builder waits),
  `test_firm_builder_uses_dashboard_fallback_when_runtime_has_none` (`ProjectRuntime({"id": pid}, None,
  views, FakeSync())` positional, `dashboard` None -> built through `DashboardService(rt.views)`),
  `test_responses_never_calls_acc`, `test_responses_no_ids_in_words` (rows carry `project.id` for the
  link only), `test_responses_not_on_overview_poll` (the overview handler never touches
  `FIRM_HEADLINES` or the builder).
- [ ] **Step 2:** run them: failing.
- [ ] **Step 3: Implement** as above. Route JSON `{asOf, weeks: 26, building: bool, projects: [row]}`
  (`building` = builder busy; the UI says "Preparing N projects" with Retry, which calls the route again:
  fresh rows are cache reads, never a rebuild). No `registry.get` on the request thread.
- [ ] **Step 4:** fast suite green; timing check once:
  `poetry run pytest tests/test_views_groups_perf.py -m timing` (no `-n`; the dashboard module changed).
- [ ] **Step 5: Commit** `feat(admin): RFI response numbers across projects (headline cache, background builder)`.

**What can go wrong**
- *A click over many projects evicts the caches of people working.* Mitigation: the route never builds;
  the builder bypasses `ROW_SNAPSHOTS`, `DASHBOARD_MEMOS` and `DASHBOARD_FACTS`;
  `test_firm_click_keeps_open_projects_caches`.
- *The builder loads B1 while people work.* Mitigation: one build at a time process-wide, waits for
  foreground builds, pre-warm pool (2 connections), only on a tab open / Retry (never polled) for missing
  or stale headlines plus at most one daily build per project after its first successful sync; the
  per-project dashboard keeps headlines fresh for projects in use.
- *Admin-only warnings reach Principals through the shared headline.* Mitigation: non-admin fills only,
  `FIRM_WARNINGS_ALLOWED` allow-list, `test_admin_dashboard_call_leaks_no_admin_warning_to_principal`.
- *Stale numbers read as current.* Mitigation: per-row "as of" and the "Updating" mark.
- *Numbers disagree with the project dashboard.* Mitigation: same `summarize` output; equality test.
- *Audit rows for a made-up project id.* Mitigation: 404 before any write; test.
- *Raw ids leak via `project.id` in the JSON.* Accepted: ids in API JSON are needed for links; the UI
  never renders them (Task 6-8 tests assert the rendered text).

### Task 5: Frontend data layer `lib/admin.js`

**Files:** create `frontend/src/lib/admin.js`, `frontend/src/lib/__tests__/admin.test.js`.

**Interfaces:** `fetchOverview(api, {signal})`, `fetchCoverage(api, {signal})`,
`fetchProjectStatus(api, pid)` (the sync-runs requests, `formatDuration` and the run status words are
added to this file by instrumentation Task 9, not here; converge r2), `clearBackoff(api, pid)`, `warmViews(api, pid)`,
`fetchAudit(api, filters, cursor)`, `fetchAuditCount(api, filters)`, `fetchAuditFacets(api)`,
`downloadAuditCsv(api, filters)` (via `api.blob` with an explicit `timeoutMs: 180000`, longer than the
server's 60 s at-budget export plus a 50 MB transfer; the default 30 s, `frontend/src/lib/api.js:66`, would
abort it; a `TimeoutError` is worded "The export took too long; narrow the dates or filters"; saves
`activity-log-<formatFileStamp()>.csv`),
`fetchMembers(api)`, `fetchSettings(api)`, `fetchServer(api)`, `fetchFirmResponses(api, {signal})`;
pure: `describeFirmResponse(row)` (§2.2a words: "9 awaiting NYA" + "+3 answered, waiting on others",
"14 business days", "81% · 34 of 42", "No answers with a due date in this period", "No responses in this
period", "Not available: <reason>", "Couldn't read", "Preparing", "as of 11:40 PT" + "Updating"), `auditQuery(filters)`,
`ptDayBounds(fromDate, toDate)` (Pacific calendar days -> UTC ISO; DST-safe), `HEALTH_STATES`
(state -> `{icon, label, tone, rank}`, the §2.2 table), `describeHealth(row)` (words per state, reusing
`describeSyncError`), `healthSummary(rows)` ("2 need attention · 5 up to date"),
`describeBackoff(failures, skipTicks, everySeconds)`, `describeWarm(result)` (incl. `nothing_to_warm`),
`sortProblemsFirst(rows)` (§2.2 order), `describeMemberStatus(status, signIn)`,
`readAdminLocation()` / `writeAdminLocation(tab, filters)`.

- [ ] **Step 1: Failing tests** in `admin.test.js`: `auditQuery omits empty filters`,
  `ptDayBounds spans a DST change`, `describeHealth words every state`, `every health state has icon
  label tone`, `describeHealth never returns raw ids`, `healthSummary counts attention states`,
  `describeBackoff estimates minutes`, `describeWarm words nothing_to_warm`,
  `sortProblemsFirst orders error > backoff > disconnected > stale > not_syncable > running > off_hours > ok then name`,
  `describeHealth words disconnected with the frozen-since PT time`, `healthSummary counts disconnected as attention`,
  `describeMemberStatus words active inactive former and sign-in separately`,
  `writeAdminLocation round-trips filters`, `downloadAuditCsv surfaces too_large with count`,
  `downloadAuditCsv words the byte limit with MB`,
  `downloadAuditCsv passes a timeout longer than the server budget` (the `api.blob` opts carry
  `timeoutMs >= 180000`), `downloadAuditCsv words a timeout as narrow the dates or filters`, `describeFirmResponse never shows 0% for a null on-time rate`,
  `describeFirmResponse words awaiting NYA with the answered-waiting sub-line`,
  `describeFirmResponse words not available, error, pending and updating`,
  `describeFirmResponse words received and PMs (No PM listed)`.
- [ ] **Step 2:** `cd frontend && npx vitest run src/lib/__tests__/admin.test.js` fails.
- [ ] **Step 3: Implement** (words in sentence case; no raw codes shown).
- [ ] **Step 4:** `npm run lint && npm test` green.
- [ ] **Step 5: Commit** `feat(admin): frontend data layer and words`.

**What can go wrong**
- *Timezone bugs in date filters.* Mitigation: DST test cases (2026-03-08, 2026-11-01); server treats
  `until` as exclusive.
- *Unknown health state from a newer backend.* Mitigation: `describeHealth` falls back to "Unknown state"
  (loud), covered by a test.

### Task 6: Admin page shell, routing and entry points

**Use the `impeccable` and `taste` skills** for layout and critique before writing JSX.

**Files:** create `frontend/src/pages/AdminPage.jsx`, `frontend/src/pages/__tests__/adminPage.render.test.jsx`;
modify `frontend/src/App.jsx` (`ADMIN_PAGE = "admin"` in `PAGES`; lazy import; render when
`me.isAdmin || me.isPrincipal`, with or without a selected project; the location effect at `:220-224`
keeps `page=admin` when `projectId` is null; a non-firm user landing on `?page=admin` goes back to the
project page; a stale `?page=ops` link lands on `?page=admin&tab=server` for Admins),
`frontend/src/components/ProjectSwitcher.jsx` (Admins: "Admin" with `ShieldCheck`; Principals:
"Projects overview" with `Activity`; text hidden below `lg` and kept as `sr-only`, as the existing
actions at `:73-78`; never a second "All projects", which already means "back to Choose a project"),
`frontend/src/pages/ProjectPickerPage.jsx` (same entry when no project is chosen). The page title matches
the button ("Admin" / "Projects overview"). No "Operations" entry and no `OpsPage.jsx` (instrumentation's
page is folded in here; its client-events `page` enum uses `admin`, not `ops`: coordinate in the
instrumentation plan's Task 7-9 when this lands, see §5).

Tabs (`components/ui/tabs.jsx`): Projects, Activity log, People, Settings, Server; Principals see only
Projects (no tab bar). Tab and filters in the URL (`tab=`). Back link returns to the last project. Below
`sm` the tab bar scrolls horizontally (`overflow-x-auto`), never wraps into two rows.

- [ ] **Step 1: Failing render tests:** `admin page shows tabs for admins`, `principal sees projects only`,
  `staff is sent back`, `page=admin survives no project selected`, `switcher shows Admin entry only to firm
  roles`, `principal entry is named Projects overview`, `no two switcher actions share an accessible name`
  (for Admin and Principal `me`: collect `getAllByRole("button")` accessible names; all unique),
  `page=ops redirects to the server tab for admins`.
- [ ] **Step 2:** `npx vitest run src/pages/__tests__/adminPage.render.test.jsx` fails.
- [ ] **Step 3: Implement.** Lazy chunk (`React.lazy`) so the RFI page bundle does not grow.
- [ ] **Step 4:** `npm run lint && npm test && npm run build` green; check the main chunk size did not grow
  (compare `dist/assets` sizes before/after in the commit message). **Look at it** at 375 px and 1280 px
  (screenshots in the PR).
- [ ] **Step 5: Commit** `feat(admin): admin page shell and entry points`.

**What can go wrong**
- *`?page=admin` fights the existing project/page effect and loops.* Mitigation: one source of truth
  (`page` state); the render test with no project; manual check of Back/Forward.
- *Principal sees Admin-only tabs via URL.* Mitigation: tab list derived from `me`; server enforces anyway
  (403 tested in Task 4).
- *Two buttons with one name.* Mitigation: the unique-accessible-name test.

### Task 7: Projects tab

**Use `impeccable` + `taste`.** **Files:** `frontend/src/components/admin/ProjectsHealth.jsx`,
`HealthBadge.jsx`, `ProjectStatusSheet.jsx`, tests
`frontend/src/components/admin/__tests__/projectsHealth.render.test.jsx`. File ownership (converge r2):
this task builds the table, badges and the side-sheet frame with an empty "Recent syncs" mount point and an
empty trend slot on the Projects tab; `RecentSyncs.jsx`, `SyncTrend.jsx`, their 5-min summary poll and
their tests are created by instrumentation Task 9 (which mounts them in `ProjectStatusSheet.jsx` /
`ProjectsHealth.jsx` after this task merges).

- [ ] **Step 1: Failing tests:** `rows sorted problems first` (§2.2 order), `summary line counts attention`,
  `every badge has a visible label and an aria-hidden icon`, `running icon spins only under motion-safe`,
  `admin sees account name principal does not`,
  `raw error only under technical detail for admins`, `coverage is a Show coverage button until loaded`,
  `coverage zero shows dash, failure shows Couldn't read, not syncable shows Not available`,
  `overview poll never requests coverage`, `full sync asks for confirmation`,
  `clear back-off shows result toast`, `clear back-off with no back-off says nothing to clear`,
  `warm views nothing_to_warm is worded`,
  `no ids rendered` (render with uuid ids; assert `container.textContent` has none),
  `auto refresh pauses when hidden`, `below md rows render as cards` (matchMedia mock),
  `principal lands on RFI numbers loaded once on tab open and never on the 60 s poll`,
  `principal rows lead with RFI columns and show one health badge with as of, no ops columns`,
  `admin toggle switches to RFI numbers, keeps view=numbers in the URL and fetches once`,
  `RFI numbers show Received (26 weeks) and PM names, No PM listed when none`,
  `RFI numbers sorted by overdue then awaiting NYA and link to the project dashboard`,
  `RFI numbers first column is Awaiting NYA with the answered-waiting sub-line`,
  `RFI numbers on time shows rate and counts, null shows a dash with the reason, never 0%`,
  `RFI numbers failed row shows Couldn't read with Retry, pending row shows Preparing, stale row shows as of + Updating`,
  `disconnected project badge reads ACC disconnected with the frozen-since time and counts as attention`.
  (`components/admin/FirmResponses.jsx`: the §2.2a columns; on narrow widths they move into the card /
  side sheet like coverage.)
- [ ] **Step 2:** run, fail. **Step 3:** implement (Sync now / Full sync call the existing project route
  via `api.forProject(id).post("/sync", {mode})`; Full sync confirm text reused from `SyncStatus`). Trend
  sparkline: inline SVG with `viewBox` and `width: 100%` (no fixed size). Sheet full width below `sm`.
- [ ] **Step 4:** lint/test/build green; **Look at it** at 375 px and 1280 px (screenshots in the PR).
  **Step 5: Commit** `feat(admin): projects health tab`.

**What can go wrong**
- *Admins double-start syncs.* Mitigation: button disabled while `running`; the server already returns
  `started: false` when a job runs (`backend/runtime.py:184-190`) and the UI words it ("Already syncing").
- *Dense table unreadable on a laptop or phone.* Mitigation: the `taste` critique step; coverage collapses
  into one "Coverage" cell with a breakdown popover below `lg`; stacked cards below `md`.

### Task 8: Activity log tab

**Use `impeccable` + `taste`.** **Files:** `frontend/src/components/admin/ActivityLog.jsx`, tests
`activityLog.render.test.jsx`. Project and Person filters use shadcn's `Command` in a `Popover` (the
WAI-ARIA combobox the people-directory plan also uses), not a long `<select>`.

- [ ] **Step 0: Add the components.** Today `frontend/src/components/ui/` has no `popover.jsx` or
  `command.jsx` and `package.json` has neither `@radix-ui/react-popover` nor `cmdk`; the people-directory
  plan uses `cmdk` directly (no Radix Popover, inside AG Grid). So: `npm install @radix-ui/react-popover`
  and `cmdk` (skip `cmdk` if people-directory already added it; check `package.json`), add
  `components/ui/popover.jsx` and `components/ui/command.jsx` (shadcn sources, adapted to the repo's
  existing `ui/*` style). Name both dependency additions in the commit message and compare the
  `dist/assets` sizes before/after as Task 6 does (both live in the lazy admin chunk; the main chunk must
  not grow).
- [ ] **Step 1: Failing tests:** `filters write the URL and refetch`, `person and project filters
  type-ahead`, `System listed first in person filter`, `action filter grouped by AUDIT_GROUPS`,
  `result line shows the count and debounces`, `over cap disables export with the reason`,
  `clear filters link resets and only shows when a filter is set`, `load more appends without dupes`,
  `end of the log shown after the last page`, `firm-wide option filters project-less rows`,
  `export over cap (409 race) shows the count and the limit`, `export success names the file`,
  `unknown action shows generic label`, `private view summary reads a private view`, `no ids rendered`,
  `below md rows render two lines`.
- [ ] **Step 2-4** as above; **Look at it** at 375 px and 1280 px. **Step 5: Commit**
  `feat(admin): activity log viewer and export`.

**What can go wrong**
- *Filter changes race (older response overwrites newer).* Mitigation: `AbortController` per fetch (the
  api wrapper's `signal`), ignore aborted results (list and count alike).
- *Large exports stall the browser.* Mitigation: server cap + blob download; button shows progress and the
  existing busy-download wording.

### Task 9: People, Settings and Server tabs

**Use `impeccable` + `taste`.** **Files:** `frontend/src/components/admin/PeopleAcrossProjects.jsx`,
`SettingsOverview.jsx`, `ServerStats.jsx` (the Server tab frame: "Since the server started at ..." header,
manual Refresh + "Updated 12:03 PT", and the sections ACC calls, View caches, Warm-up, Scheduler built
here; empty mount points for Requests, View builds, Browser and Process, whose components
(`ServerRequests.jsx`, `ServerViewBuilds.jsx`, `ServerBrowser.jsx`, `ServerProcess.jsx`) and tests are
created by instrumentation Task 9 and mounted into this file after it merges; one owner per file, converge
r2), tests `adminTabs.render.test.jsx`.

The People tab reads `GET /api/admin/members`, which is built on the people directory; consistency
pass 2026-12-05: `PeopleAcrossProjects.jsx`, `GET /api/admin/members` and their tests are built in stage 7
with people-directory (after Monday); stage 5 builds the Settings and Server tabs only and does not show a
People tab. There is no "plain members list" fallback.

- [ ] **Step 1: Failing tests:** `people grouped by email with project chips`, `firm admins without
  projects listed`, `inactive and former people shown with their status word, never hidden`
  (fixture: one inactive member, one person marked left the company), `sign-in state shown separately
  from status`, `status filter defaults to all`, `outside people counted with a setup link`,
  `settings shows key count not keys`, `APS client id copy button`, `server tab says since start time`,
  `server tab maps ACC rows to project names`,
  `server tab refresh is manual with updated time`, `wide server tables scroll with a sticky first column`.
- [ ] **Step 2-4;** **Look at it** at 375 px and 1280 px. **Step 5: Commit**
  `feat(admin): people, settings and server tabs`.

**What can go wrong**
- *Stats misread as firm-wide history.* Mitigation: "Since the server started at ..." heading on every
  in-memory card; numbers reset on deploy is stated in the help text.
- *Inactive people read as current members.* Mitigation: status word on every chip, test above.

### Task 10: Docs, TODO and release checks

**Files:** `CLAUDE.md` (Architecture: `app_admin.py` portal routes, `admin_portal.py`, frontend
`AdminPage.jsx`, `components/admin/`, `lib/admin.js`; Key Concepts: "Admin portal" paragraph incl. the
CLI-only list; the migration number), `docs/TODO.md` (board entry; close "UI polish: admin menu"), this
plan's status line.

- [ ] **Step 1:** update docs. **Step 2:** fast suite + frontend lint/test/build green. **Step 3:** full
  Postgres suite once in the background while the reviews run (rule 6). **Step 4:** one Codex + one Claude
  review on the complete branch; one fix round. **Step 5: Commit** `docs: admin portal` (end of stage 6, after the dashboard's
  Task 7); one PR `release/next2` -> `main` after Monday together with the instrumentation and
  response-dashboard plans (§5 item 0; merge = deploy, after the user's OK).

**What can go wrong**
- *Deploy order: new API routes before the new frontend.* Harmless: the API deploys first on `backend/**`,
  the frontend only links to routes that exist. A frontend deployed against an API without the routes
  shows "Couldn't read" per tab (404 handled), never a crash.
- *Live check needs the live DB.* Use only the deployed `main` and the browser (no backend code against
  live from a branch, rule 5).

---

## 5. Order and parallelism

**Master sequence across plans (consistency pass 2026-12-05; replaces the Round 3 topology; the same
order as every other plan's "Consistency pass" block and `docs/TODO.md`):**

0. **Branch and PR topology:** one integration branch `release/next2`. Build order small-batch ->
   retire-legacy A-D -> internal-columns -> instrumentation (stage 4: its Tasks 0-8) -> **this plan
   (stage 5)** -> response dashboard (stage 6) -> people-directory (stage 7, after Monday). Every task
   branches from the latest `release/next2` after the previous task merged into it and merges back.
   Instrumentation + this plan + the response dashboard go to `main` as one PR after Monday (no part
   merges alone: instrumentation's UI lives here, Task 4b reads `DashboardService`).
1. Hot-file / migration order (one at a time): small-batch (17) -> retire-legacy B2 / C2 / C3 / D1 (no
   migration) -> internal-columns (18) -> instrumentation **Task 4 -> Task 5** (`sync_runs`, 19) ->
   **this plan's Task 3** (audit index, 20) -> response-dashboard Task 3b (no migration) ->
   people-directory (21). Each migration task asserts its predecessor at Step 0 (no renumber).
2. `views.py` one task at a time: retire A2 -> B2 -> C2 -> D1 -> internal-columns Task 4 ->
   instrumentation Task 2 -> **this plan's Task 2** (-> Task 4b only if its Step 0 needs a keyword there;
   it then runs in stage 6 right after dashboard Task 4) -> response-dashboard Task 3 -> people-directory.
   Each re-verifies the `views.py` line numbers it cites against the latest `release/next2` as Step 0.
3. Instrumentation Task 6 (creates `app_admin.py`, moves `/api/admin/health` + `/metrics`, adds
   `/sync-runs`) before this plan's Task 4. Admin health: retire-legacy C2 / D1 have already removed
   `conditionsShadow` and the highlight shadow before Task 6 moves it; `conditionsMode` stays one
   release. This plan builds no "Increment rules" column and no `notAvailable: "legacy_mode"` branch.
4. Frontend: this plan's Task 6 adds `?page=admin` and the Admin / Projects overview entries to `App.jsx`
   / `ProjectSwitcher.jsx` (instrumentation Task 8's telemetry init is already there); the dashboard's
   Task 7 rebases onto them and adds `?page=dashboard` and its button (the unique-accessible-name test of
   Task 6 is extended by the dashboard's Task 7 for its button). Instrumentation Task 9 mounts its
   sections after this plan's Tasks 6, 7 and 9.

Within this plan:

1. Stage 5: Task 1 -> Task 2 (`views.py`, after instrumentation Tasks 1-2) -> Task 3 (hot, after
   instrumentation Tasks 4-5) -> Task 4 (after instrumentation Task 6) -> Task 5 -> Tasks 6, 7 (without
   the headline-number columns), 8, 9 (Settings + Server; no People tab), sequential (shared
   `AdminPage.jsx`) -> instrumentation Task 9.
2. Stage 6: after the dashboard's Task 4: Task 4b + the Projects tab's headline numbers; after the
   dashboard's Task 7: Task 10 (with instrumentation Task 10), then the one PR (item 0).
3. Stage 7 (after Monday, with people-directory): the People tab (`GET /api/admin/members`,
   `PeopleAcrossProjects.jsx`, its tests), and the switch of Task 4b's `pms` from `list_members` (role
   `pm`) to `list_directory` active PMs, with the inactive-PM test (converge r1).
4. Monday live re-check (converge r1, before the one PR to `main`): after the retire-legacy PRs deploy,
   re-run the stage 5 Settings and Projects tab checks against the deployed API (read-only, user present);
   nothing in stage 5 waits for a deploy.

The chain has no cycle: instr 1-2 -> admin 2 -> dash 3 ; instr 4-5 -> admin 3 -> dash 3b ; instr 6 +
admin 1-3 -> admin 4 ; dash 4 + admin 4 -> admin 4b ; admin 6 -> dash 7 -> admin 10 -> PR.

## 6. Open questions for the user (Monday)

| # | Question | Default used meanwhile |
|---|---|---|
| Q1 | Should Principals see the portal at all, and which parts? | Yes, Projects tab only, read-only, RFI numbers first (§2.2a) with sync health as one badge + "as of" (freshness, connected yes/no, worded error codes in its tooltip); no audit, people, settings, server. |
| Q2 | May Admins see the full audit detail of every project (decisions, downloads, exports by person)? | Yes (Admins already see every project); the screen shows summaries (private view names worded "a private view"), the CSV has the raw detail. |
| Q3 | Audit export cap and format: CSV with 20,000 rows, or an Excel workbook? | CSV (opens in Excel; BOM for UTF-8), 20,000 rows, over the cap refused with the count. |
| Q4 | People tab: wait for the people directory (consistency pass: built after Monday, stage 7), or ship the portal earlier with a plain members list? | Wait: the tab reads the directory only (a plain members list would show inactive people as current after the directory lands). |
| Q5 | Should the long backfills (`--backfill-history`, `--backfill-attachments`) ever run from the portal (server background job with resume and a job table)? | No: CLI-only; the portal shows their effect (coverage counts). |
| Q6 | The RFI response-rate dashboard: a tab here (firm-wide, Principals too) or per project on the main page? | Both, split: the full dashboard per project (`?page=dashboard`, response-dashboard plan); the portal's Projects overview shows each project's headline numbers (Awaiting NYA, Overdue, Oldest waiting, On time, Median response, Received, PM; the Principals' landing view, an Admin toggle; loaded once on tab open, Round 3) linking into the dashboards (§2.2a). Say if Principals should not see it, or if a full firm-wide tab is wanted instead. |
| Q7 | One firm page for everything (this portal, with the instrumentation Operations panels as its Server tab and side sheet), labelled "Admin" for Admins and "Projects overview" for Principals? | Yes (settled with the instrumentation plan's Q7): no `?page=ops`. |
| Q8 | Audit full-sync starts (new `sync_requested` rows)? | Yes, full only; incremental Sync now stays unaudited (volume). |
| Q9 | (Closed in Round 2.) "On time (26 weeks)" is shown from the dashboard's ungated `window.onTime`; no dashboard change needed. | n/a |
| Q11 | Should PMs who run CA on several projects get the cross-project RFI numbers (limited to the projects they can `view`, a "My projects" entry)? | Not in this release: Admins and Principals only (`/api/admin/responses`); a PM opens each project's dashboard. If yes, a sibling `GET /api/responses` reuses `FIRM_HEADLINES` filtered by `view` access (cheap; no builds beyond the projects they can open). |
| Q10 | Audit export size limit: 20,000 rows **and** 50 MB of detail (internal-column notes make rows large)? | Yes, both; over either limit the export is refused with the reason and the user narrows the filters. |
| Q13 | (converge r1) PM column source before people-directory: members with role PM (every member counts as current), or no PM column until the directory lands? | Members with role PM in stage 6; stage 7 switches to the directory's active PMs. |
| Q12 | (Superseded by the build order, consistency pass 2026-12-05; PR split = TODO "For Monday" item 1.) Ship the response dashboard first as its own PR (reaches principals sooner), or with instrumentation + the admin portal in one `release/next2` PR? (Same question as the dashboard's and instrumentation's Q10; one answer for all three.) | One combined PR (the default all three plans state). If the answer is "dashboard first": the dashboard branches from `main` after the retire A deploy with its Tasks 1-7 (3 and 3b no longer wait for admin Tasks 2 / 3), ships alone; `release/next2` is cut after its deploy, admin Task 2 / 3 follow the dashboard's `views.py` / store edits, Task 4b finds `DashboardService` on `main`; the orchestrator rewrites the same text into all three plans and `docs/TODO.md` before dispatch. |

## 7. Review focus (for the Codex + Claude reviews)

- No secret or raw ACC text reaches a non-Admin; settings allow-list complete.
- No ACC call on any portal route; no write under `/api/admin` moves view caches; the overview builds no
  runtime and registers no pre-warm work (`peek`).
- Counters added without new locks on the view path; build kinds counted once (instrumentation's obs);
  scheduler state mutated only on its thread; a back-off clear is not undone by a job finishing in the
  same tick.
- Audit keyset paging correct on ties (also project-filtered, no sort); count capped; CSV injection guard;
  export pinned to the counted rows, no connection held across a `yield`, audited after the stream (async generator, audit row shielded and off the event loop on disconnect); migration 20 sets `lock_timeout`.
- `HEALTH_CACHE` one entry per (store, project); coverage on demand only.
- Every `/api/admin/projects/{pid}` route 404s on an unknown project before writing.
- No ids rendered anywhere on the page; private view names never shown; inactive / former people shown
  with their status, never hidden.

## 8. Hardening log

Round 0 (2026-12-05), findings verified against the code (`release/next2`):

1. [blocker, all] admin-portal and instrumentation collide (app_admin.py, migration 20, health/metrics
   move, views.py counter, two admin pages) -> **applied**: instrumentation lands first and creates
   `app_admin.py` (moves the routes once), `sync_runs` = N, audit index = N+1; Task 2 build-kind Counter
   dropped (reads `obs.metrics()["views"]`); one page `?page=admin` (Architecture, §1, §3, §5, Q7).
2. [major] audit_log size assumption stale; whole-table facets / uncapped count / lower() filters /
   project keyset sort -> **applied**: two indexes `(at DESC, id DESC)` and `(project_id, at DESC, id
   DESC)`; capped count subquery; facets = `AUDIT_LABELS` + 5-min cached DISTINCT; `by` exact match on the
   stored value (verified: `upn` is stored as Entra sends it, `auth.py:84`, so no `lower()`); 100k-row
   timing test (Task 3).
3. [major] People tab treats `list_members` as current membership; conditional Step 0 -> **applied**:
   directory is the unconditional source (`list_directory` + `list_firm_people`), status per chip,
   sign-in separate, inactive + former test; Step 0 removed; Q4 reworded (§2.6, Tasks 4, 9).
4. [minor] coverage on every 60 s poll; HEALTH_CACHE 16 shared entries -> **applied**: coverage on demand
   (`/api/admin/coverage`, sheet), test that other projects' entries survive (§2.2, Task 2, Task 4).
5. [minor] `{kicked: bool}` but `kick_prewarm` returns None and `kick` may return False -> **applied**
   (verified `projects.py:95-102`, `views.py:850-859`): bool passed through; register entry point and
   retry; `nothing_to_warm` worded; tests for both branches (§2.3, Tasks 2, 4).
6. [minor] clear back-off consumed before `_harvest` -> **applied** (verified `scheduler.py:155-162`):
   consumed after `_harvest`, before the skip check; same-tick test (Task 2).
7. [major, all] duplicate admin backend / counters / two pollers / both "expected 20" -> **applied** with
   1 (one counter via obs; one 60 s poller on Projects; Server tab manual; order N / N+1).
8. [major] overview `registry.get` per project builds runtimes -> **applied** (verified `projects.py:52-90`):
   module-level `coverage_counts`, `peek`, syncable conditions-mode non-archived only,
   `test_overview_builds_no_runtime` (Tasks 2, 4).
9. [minor] "load_catalog already cached" is false -> **applied** (verified `catalog.py:318-327`): plan
   text fixed; LRU keyed by (store, project, context generation); names once per project per export
   (Task 4).
10. [minor] HEALTH_CACHE churn by generation -> **applied**: put drops older generations of the same
    (store, project); `max_items = max(16, 2 x projects)`; test (Task 2).
11. [minor] export streaming may pin a pool connection / per-page lookups -> **applied**: own short store
    call per page, no transaction across `yield`, names resolved once per project, pool-checkout test
    (Task 4).
12. [blocker, all] app_admin.py / page / counters / migration collision (third report) -> **applied**
    with 1; "Sync runs" panel replaces `?page=ops` (side sheet + trend).
13. [major, all] new routes fail `test_requires_bearer_except_oauth_routes` -> **applied** for this plan
    (verified `tests/test_app.py:255-271, :420-426`): PROTECTED rows, `_template` for
    `/api/admin/projects/{pid}`, `firm_viewer` in `_expect_forbidden`, Admin positive test. Rows for the
    dashboard / instrumentation routes belong to those plans (not edited here).
14. [major] backoff/clear does not validate the project; audit has no FK -> **applied** (verified
    `db.py:303-307`): 404 before any write on every `/api/admin/projects/{pid}` route; audit only when
    failures > 0; two tests.
15. [minor] audit summaries expose private view names -> **applied** (verified `views.py:1664`):
    `view_names` returns visibility; "a private view"; CSV keeps the raw id.
16. [minor] export can exceed the count; audit row before the stream -> **applied**: `until`/`max_id`
    pinned at count time; audit written after the generator with rows written; test.
17. [minor] clear undone when a running job errors later -> **applied**: job running at request time is
    ignored; test (Task 2).
18. [blocker, all] two firm-level admin surfaces -> **applied** (Ops panels in Server tab, Recent syncs in
    the side sheet, 14-day trend on Projects; no `OpsPage.jsx` / Operations entry / `ops` page enum; one
    refresh rule). **Rejected in part:** "let the admin-portal plan own `app_admin.py`" contradicts
    findings 1, 7 and 12 (instrumentation lands first); this plan extends the file instead.
19. [major] Principal label "All projects" clashes with the existing switcher button -> **applied**
    (verified `ProjectSwitcher.jsx:73-78`): "Projects overview" (`Activity`), Admins "Admin"
    (`ShieldCheck`), sr-only pattern, unique-accessible-name test (Task 6).
20. [major, all] no narrow-width behaviour -> **applied** for this plan: cards below `md`, two-line log
    rows, `overflow-x-auto` + sticky first column, `viewBox` sparkline, full-width sheet below `sm`,
    375 / 1280 px screenshots in every frontend Look-at-it step. Dashboard charts belong to that plan.
21. [minor] Health badge without a visual spec -> **applied**: icon / label / tone table, sort order incl.
    `not_syncable`, summary line (§2.2, Tasks 5, 7).
22. [minor] Activity log filters underspecified -> **applied**: comboboxes, `AUDIT_GROUPS`, result line
    with debounced capped count, "End of the log", export disabled over cap, Clear filters (§2.5,
    Tasks 1, 3, 4, 8).

Totals: applied 22 (one in part), rejected 0 whole findings (one sub-point of 18 rejected).

Round 1 (2026-12-05), verified against the code and the sibling plans:

23. [major] audit CSV export can saturate B1 (20k-row cap, 10 kB `internal_value_set` detail, full-row id
    pass, 1,000-row pages) -> **applied** (verified: internal-columns plan :475 "Notes up to 10 kB",
    `REQUEST_STATEMENT_TIMEOUT_MS = 5000` at `app.py:158`): narrow `audit_export_refs` name pass (ref keys
    only, `AUDIT_REF_KEYS`), 200-row stream pages, 50 MB byte budget via `audit_detail_bytes`
    (`sum(pg_column_size(detail))` [superseded by converge r4.1: `sum(octet_length(detail::text))`]) -> 409 with `bytes`/`byteCap`, export perf test with RSS + timing
    (§2.5, Tasks 1, 3, 4, 5; Q10).
24. [major] no cross-project response numbers for Principals -> **applied** (verified: dashboard payload
    has `now.withNyaNow/overdue/oldestAgeDays`, `responseTime.medianDays`, `window.answeredRate`;
    `DashboardService` on `ProjectRuntime`): §2.2a "Show RFI numbers" (on demand, Admin + Principal),
    `GET /api/admin/responses` (Task 4b: sequential `DashboardService.summary`, 20 s budget [superseded by #27: headline cache + background builder], per-row
    error/pending, equality test with the project dashboard), frontend in Tasks 5 and 7; Q6 reworded.
    **Rejected in part:** "On time %" (no project-level on-time field in the dashboard payload; only
    `byInitials.onTime`, `manage_members`-only) -> Q9. *Corrected in Round 2 (#28): that premise is out
    of date (dashboard Round 1 #5 added the ungated `window.onTime`); the column is now shown.*
25. [major, all] plan ordering conflicts with retire-legacy 1a; admin-health file collision -> **applied**
    (verified retire-legacy :131-147, :94 `app.py:1067-1075`): one master sequence in §5 (small-batch ->
    IC -> PD -> retire A -> instrumentation 4-5 -> admin 3 -> dashboard 3b -> retire B..D; `views.py`
    tasks in a stated order), migration numbers "next free at build time" (no 20/21), "whichever lands
    second" rule for `conditionsShadow`/`conditionsMode` and the Increment rules column. The other three
    plans are not edited here: the orchestrator must write the same sequence into them (retire 1a,
    instrumentation §5/D5, dashboard "before retire-legacy A").
26. [minor] Task 8 uses shadcn `Command` + `Popover` that do not exist -> **applied** (verified
    `components/ui/` has neither; `package.json` has no `@radix-ui/react-popover` / `cmdk`;
    people-directory uses cmdk without Popover): Task 8 Step 0 adds both deps + `ui/popover.jsx` /
    `ui/command.jsx`, named in the commit, bundle sizes compared.

Round 1 totals: applied 4 (one in part), rejected 0 whole findings (one sub-point of 24 rejected).

Round 2 (2026-12-05), verified against the code (`release/next2`) and the sibling plans:

27. [major] "Show RFI numbers" on the request thread evicts `ROW_SNAPSHOTS` (2 projects) and dashboard
    memos/facts (4); Retry never converges with 5+ projects; no single flight -> **applied** (verified
    `views.py:168,307,1752-1756`; dashboard plan `DASHBOARD_MEMO_MAX = 4`, facts LRU 4): Task 4b
    redesigned: `FIRM_HEADLINES` per-project headline cache filled by every project-scope 26-week
    dashboard build; the route serves the cache only (pending / "as of" + Updating); one background
    `FIRM_BUILDER` thread process-wide, single flight, yields to foreground builds, `snapshot=False`
    (no `ROW_SNAPSHOTS` / `DASHBOARD_MEMOS` / `DASHBOARD_FACTS` writes), pre-warm pool; tests
    `test_firm_click_keeps_open_projects_caches`, `test_firm_second_click_no_row_reads`,
    `test_firm_builder_single_flight`; §2.2a, §3, Task 1 helpers.
28. [minor] On time % omitted on a stale premise -> **applied** (verified dashboard plan :63, Round 1
    #5): "On time (26 weeks)" column from `window.onTime` (null -> en dash + reason, never 0%), in
    `firm_headline` / `firm_response_row`, the equality test and Tasks 1, 5, 7; Q9 closed; #24 corrected.
29. [major] first column `withNyaNow` overstates NYA's backlog -> **applied** (verified dashboard plan
    :66 `awaitingNya` / `answeredWaitingOnOthers`, overdue/aging awaiting-only): first column "Awaiting
    NYA" with "+N answered, waiting on others"; `withNyaNow` total in the tooltip; sort Overdue ->
    Awaiting NYA -> Oldest waiting -> name; keys in the equality test. "Answered so far" dropped from the
    firm table (stays on the dashboard).
30. [major] duplicate of 28 (On time; Q9 / #24 premise false) -> **applied** with 28 ("81% · 34 of 42",
    `noDueDate` in the tooltip).
31. [major] dead-token projects shown as "Not set up", not in "need attention" -> **applied** (verified
    `pg_store.py:441-447` system `disconnected` audit, `acc/client.py:360-361`): new `disconnected` health
    state (connection lost after at least one successful sync), red `PlugZap` "ACC disconnected: data
    frozen since <PT>", ranked after backoff, counted in "need attention"; `not_syncable` kept for
    never-synced projects; `test_classify_health_disconnected_after_sync_needs_attention` + frontend tests.
32. [minor] PMs on several projects get no cross-project numbers -> **applied as an open question**
    (Q11; default: Admins and Principals only this release; a cheap sibling route is described).
33. [major, all] *(order superseded by Round 3 #36/#42: combined `release/next4` PR)* two different orders vs retire A; no branch/PR named; dashboard 3b vs admin 3; App.jsx
    ownership -> **applied** for this plan (verified instrumentation :34-37, :232-237, :909; dashboard
    :106, :561, :607; retire 1a): §5 item 0: retire A merges and deploys first; the dashboard ships as its
    own PR from `main` (its 3b before admin Task 3); instrumentation + admin on `release/next4` (cut after
    the dashboard deploy), one PR; `views.py` order dashboard 3 -> instrumentation 1-2 -> admin 2; admin
    rebases onto the dashboard's `App.jsx` / `ProjectSwitcher.jsx` edits (sole-owner claim withdrawn);
    retire B-D after. The sibling plans are not edited here: the orchestrator writes the same topology
    into instrumentation ("before retire A" -> "after retire A") and the dashboard plan.
34. [major, all] no worktree Postgres command; silent skips -> **applied** (verified
    `tests/conftest.py:117-126`): §3 `ENV_FILE=<main checkout>/.env.local PG_TEST_DB=cadocmgr_test_admin
    ... -rs` (no `-n`, own DB created once) with the 0-skipped acceptance rule; Tasks 3 and 4 Postgres /
    timing steps use it.
35. [minor] On time duplicate + `rt.dashboard` may be None -> **applied** (verified dashboard plan :561):
    On time with 28; the builder uses `rt.dashboard or DashboardService(rt.views)`;
    `test_firm_builder_uses_dashboard_fallback_when_runtime_has_none`.

Round 2 totals: applied 9 (one as an open question, Q11), rejected 0.

Round 3 (2026-12-05), verified against the code (`release/next2`) and the sibling plans:

36. [major, all] circular build orders across the three plans -> **applied**: §5 rewritten to the
    combined `release/next4` topology the instrumentation (items 0-2) and dashboard (Global Constraints
    0-5) plans already state; "dashboard on `main`" removed from Depends on, §3, Task 2 / 3 / 4b start
    conditions, §5 items 0/1/2/3a/4 and Task 10; acyclic chain written out at the end of §5.
37. [minor] facets / counts grow with `audit_log` (verified `db.py:303-307`: only
    `(project_id, at DESC)`; no `by_user` / `action` index) -> **applied**: `audit_log_by_at` and
    `audit_log_action_at` in the same expand-only migration; facets as recursive skip scans (cost =
    distinct values); `by` facet adds the firm Admins/Principals; perf test at 1.5M rows incl. rare `by` /
    action counts and an `EXPLAIN` no-Seq-Scan check (Task 3, Task 4 facets row).
38. [minor] `FIRM_HEADLINES` filled from Admin summaries leaks admin-only warnings (verified
    `views.py:1718,1760`) -> **applied**: filled only from non-admin summaries / `FIRM_VIEWER`;
    `firm_headline` keeps only `FIRM_WARNINGS_ALLOWED`; tests `test_firm_headline_drops_admin_only_warnings`,
    `test_admin_dashboard_call_leaks_no_admin_warning_to_principal` (Tasks 1, 4b).
39. [major, all] ship the dashboard first for business value -> **rejected as a plan change**: one
    topology must hold in all three plans (#36/#42), the two sibling plans (not owned here) state the
    combined default, and switching here alone recreates the cycle; carried to the user as **Q12**
    (default combined; the dashboard-first variant is spelled out there for the orchestrator).
40. [major] Principal landing on ops columns, numbers behind a button -> **applied** (verified the route
    is cache reads + `FIRM_BUILDER.request`): Principals land on RFI numbers loaded once on tab open (never
    on the 60 s poll), health collapsed to one badge + "as of"; Admins get a "RFI numbers" / "Sync health"
    toggle; new "Received (26 weeks)" (`window.received`) and "PM" (active PMs from the directory, names
    only, 5-min cache) columns (§2.1, §2.2a, Tasks 1, 4b, 5, 7; Q1, Q6).
41. [minor] headlines never current at first look -> **applied** (verified `projects.py:86` `on_finished`
    after every sync run, `runtime.py:64-71` job result): `FIRM_BUILDER.daily(pid)` queues each project
    once per Pacific day after its first successful sync; test
    `test_firm_builder_daily_after_first_successful_sync` (Task 4b).
42. [blocker, all] same as #36 (deadlocking orders) -> **applied** with 36 (admin 4b after dashboard Task
    4 on `release/next4`; dashboard 3 after admin 2, 3b after admin 3; `release/next4` cut after the
    retire A deploy).
43. [minor] same as #38 -> **applied** with 38.
44. [minor] `createdb` without `PGPASSWORD` / `-p` hangs unattended -> **applied**: §3 uses the
    instrumentation / dashboard form with a `psql -lqt` existence check.

Round 3 totals: applied 8, rejected 1 (#39, carried as Q12).

Consistency pass (2026-12-05):
- consistency pass: build order small-batch -> retire-legacy A-D -> internal-columns -> instrumentation ->
  this plan (stage 5) -> response dashboard -> people-directory; one integration branch `release/next2`
  (no next3/next4); audit index = migration 20 (gate 19; `sync_runs` 19, people 21); §5 rewritten: Task
  4b + headline numbers move to stage 6 after dashboard Task 4, Task 10 to the end of stage 6, this plan's
  Task 6 adds `?page=admin` before the dashboard's Task 7; the People tab moves to stage 7 (people-directory
  after Monday; Q4 default kept); "Increment rules" column, `notAvailable: "legacy_mode"` and the legacy
  CLIs in the CLI-only list dropped (retire C2 / B2 land first); Q12 superseded.
- converge r1: PM column needs `list_directory` (stage 7) but is built in stage 6 -> applied (stage 6 reads `list_members` role `pm`; stage 7 switches to `list_directory` + inactive-PM test; Q13).
- converge r1: Settings tab reads `catalog.default_source()`, removed by retire-legacy B2 -> applied (dropped from §2.7, the `settings_overview` signature and `SETTINGS_ALLOWED`; only "FIELD_CATALOG_SOURCE set (ignored)" yes/no; added to the not-built list; new test).
- converge r1: PM column in Tasks 4b/5/7 (duplicate of the first finding) -> applied (same fix; Task 5/7 tests keep "No PM listed" with the stage 6 source).
- converge r1: catalog source in Task 1 / Task 4 (duplicate of the second finding) -> applied (same fix).
- converge r1: Task 2 waits for retire A "merged and deployed" -> applied (now "merged into `release/next2`"; post-deploy check moved to §5 item 4, Monday live re-check).
- converge r1: audit CSV download aborted by the 30 s client default (`api.js:66`) -> applied (`timeoutMs: 180000`, timeout wording, two Task 5 tests).
- converge r2: audit `by` facet mixes Entra-cased `by_user` with lowercased `FIRM_ADMINS`/`FIRM_PRINCIPALS`, exact filter on the lowercase copy shows 0 rows (verified `auth.py:84`, `settings.py:97-98`) -> applied (facets add a settings email only when no stored `by_user` matches it case-insensitively, else the stored spelling; exact index filter kept; test `test_audit_facets_by_folds_case_with_settings`; §Task 3 note, Task 4 facets row).
- converge r2: admin Tasks 5/7/9 and instrumentation Task 9 both claim `RecentSyncs.jsx`, trend, Server Requests/View builds/Browser/Process and the sync-runs requests in `lib/admin.js`; polling rules disagreed (verified instrumentation l.1085-1098) -> applied (admin builds shell, table, side-sheet and Server-tab frames with mount points plus ACC calls / View caches / Warm-up / Scheduler; instrumentation Task 9 owns those components, their tests and the sync-runs requests; dropped `fetchSyncRuns`/`fetchSyncSummary` and the recent-syncs / trend / view-builds tests here; §2.2a now allows the trend summary's 5-min visible-only poll, matching instrumentation D8).
- converge r2: export perf test needs `psutil` (not installed; `obs.rss_mb()` None on Windows) -> applied (Task 4 Step 4 measures peak growth with stdlib `tracemalloc`, < 60 MB, no new dependency).
- converge r3: migration 20's four `CREATE INDEX` on `audit_log` had no `lock_timeout` under `statement_timeout = 0` (verified `db.py:664`), and the risk entry assumed migrations run before traffic (false in the deploy overlap) -> applied (`SET LOCAL lock_timeout = '5s'` first, as migration 17; risk entry rewritten; tests `test_migration_20_sets_lock_timeout`, `test_migration_20_lock_timeout_fails_fast_and_retries`).
- converge r3: CSV export audited in the `finally` of a sync generator, which Starlette 1.10's `iterate_in_threadpool` never closes (verified in the installed starlette; uvicorn sends spec 2.3, so disconnect cancels the task group) -> applied (route-owned async generator, pages via `anyio.to_thread.run_sync`, audit row in a shielded `CancelScope` via `to_thread`; test `test_audit_export_disconnect_audits_once_off_loop` drives ASGI directly).
- converge r4.1: export byte budget measured with `sum(pg_column_size(detail))`, the TOAST-compressed size, so compressible 10 kB `internal_value_set` notes pass the 50 MB limit while decoding several times that; perf fixture would compress and not 409 -> applied (measure `sum(octet_length(detail::text))` in §2.5, Task 3 interface and contract test (fake `json.dumps` within 10%, Postgres repeat() row >= 10,000 bytes); perf bound 1 s with a `detail_bytes` column fallback; Task 4 perf fixture uses `md5(random()::text)` text and asserts compressed vs decoded sizes disagree on a `repeat()` control; #23 annotated).
- converge r4.2: firm numbers table (§2.2a / Task 4b) selected only syncable projects, so a project whose refresh token died (`pg_store.py:441-447`: credentials deleted, `connected = false`, `user_id` kept; `store.py:178-183` `is_syncable` needs `connected`) read "Not available" and dropped out of the Overdue sort while its dashboard still showed every number + `WARN_DISCONNECTED` -> applied (eligibility = non-archived + platform project + identity `user_id`, connected or not, in §2.2a, the route, the builder and the daily queue; `registry.get` does not need syncability, summary is DB only; `WARN_DISCONNECTED` in `FIRM_WARNINGS_ALLOWED`; row shows the §2.2 `disconnected` badge; "Not available" only for archived / no platform project / never connected; tests `test_responses_disconnected_project_keeps_numbers`, `test_responses_archived_or_never_connected_not_available` (replaces the legacy/unsyncable test), disconnected case in `test_responses_rows_match_project_dashboard`, `test_firm_headline_keeps_disconnected_warning`).
