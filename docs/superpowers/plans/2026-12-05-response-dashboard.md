# RFI Response Dashboard Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A per-project (and per saved view / increment) dashboard of NYA's RFI response performance: received vs answered per week, response time (median / p90 business days), on-time rate vs the ACC due date, what is with NYA now and for how long (split into "awaiting NYA" and "answered by NYA, still open in ACC"), overdue / due soon, who holds each open RFI in ACC, with an Excel export. Backlog item "Per-engineer summary" (Round 3; converge r2: stage 6 ships response initials and the `no_person_column` answer only, the per-engineer open RFIs come with people-directory Task 9b): open RFIs per NYA engineer (awaiting / overdue / oldest per person of the project's project-scope Person column, e.g. "Engr", from the people directory, migration 19, on `main` before this plan starts) plus response initials (past answers). The ACC holder table is not per engineer (NYA answers through one connected account). Open RFIs per engineer **across projects** is a follow-up for the admin portal's Projects overview (not built here).

**Architecture:** One read-only route `GET /api/projects/{pid}/dashboard` computed from Postgres only (no ACC call, no new table, no migration): the same rows a view lists (scope + NYA mark + not ignored, `_group_rows(..., "all")`, `views.py:1731`), the view's placement when a view is chosen (`_plan` / `_place`, `views.py:1687` / `:1798`), the same "Received by NYA" / "Responded by NYA" derivations the table columns use (`ViewService._received`, `views.py:1441`; `inc3_log.first_response_at`, `inc3_log.py:97`). Each RFI becomes one pure `RfiFact`, memoised per RFI by its row version (`DASHBOARD_MEMOS`, own LRU, modelled on `ROW_MEMOS` but separate so it never evicts a table memo). The per-generation **facts list** is cached (`DASHBOARD_FACTS`, LRU 4, single flight); the payload itself is never cached: a pure `summarize(facts, weeks, today, ...)` runs per request (O(n), a few ms). Frontend: a lazily loaded `?page=dashboard` page with hand-rolled SVG charts (no chart dependency) and an ExcelJS export.

**Tech Stack:** FastAPI, Python 3 (pure functions + the existing `ViewService`), React 19 + Vite, inline SVG, ExcelJS (already a dependency), vitest, pytest.

**Spec:** this document, sections "Spec" below (no separate design doc; the user asked for spec + plan in one file).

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

**For this plan (stage 6):** branch from `release/next2` after the admin portal's stage-5 tasks merged
into it. Order: Tasks 1, 2, 3 (`views.py`, after admin Task 2), 3b (hot, after admin Task 3; no
migration: gate `db.MIGRATIONS[-1][0] == 20`, unchanged after), 4 (incl. the optional
`ProjectRuntime.dashboard` field, converge r1) -> **admin portal Task 4b** (+
its headline numbers; it reads `rt.dashboard` and also edits `backend/projects.py`, so it rebases on
Task 4) -> Tasks 5, 6, 7 (rebases onto admin Task 6's `App.jsx` /
`ProjectSwitcher.jsx` edits and adds `?page=dashboard` and the "Dashboard" button) -> admin Task 10
and instrumentation Task 10. This plan **creates `backend/nya_ball.py`** (`STAMP_TOLERANCE`,
`observed_entry`, `with_nya_since`, `ball_state`, `is_overdue`, `due_day`; Task 1 puts its pure
helpers there) and `Store.conditions_since` (Task 3b); people-directory imports them later. Because
legacy mode is retired first, do not build `LegacyMode`, the 409 `legacy_mode` answer, the page's
legacy message, `test_dashboard_members_legacy_mode_refused` or `test_dashboard_legacy_mode_409`;
`test_catalog_source_change_rebuilds_facts` becomes `test_catalog_change_rebuilds_facts` (a catalog
rename, not a source switch: retire B2 removed `catalog_source`); the Round 3 `conditions_since` test
seeds the mode-change audit row directly (`set_conditions_mode` refuses `legacy` after C2).
Per-engineer: until people-directory there is no Person column (phase 1 refuses `person`), so
`byEngineer` answers `{"column": null, "reason": "no_person_column"}`; `summarize` keeps its
`engineers` / `engineer_labels` parameters (pure, tested with fixtures); Task 4's Step 0 check of the
people-directory names and the `people_map` / `directory_labels` / `people_tally.counts` wiring move to
people-directory (stage 7). Q10 is superseded by the build order.
**Stage-6 engineer scope (converge r2, binding; supersedes any conflicting Spec / Task text below):**
stage 6 builds only the constant `byEngineer = {"column": null, "reason": "no_person_column"}` (in
the payload only when `can_see_people`), `summarize`'s pure `engineers` / `engineer_labels` /
`engineer_column` parameters with the fixture test `test_by_engineer_open_workload` (Task 2), and the
page's neutral line "Open RFIs per engineer will appear once the people directory is set up." (no
"Add a Person column" prompt, no link: a `person` column cannot be created before people-directory).
**Moved to people-directory Task 9b** (its owner wires them with the Person type; this plan builds
none of them): `Store.internal_values_stamp` (or internal-columns' own stamp read), the Person-column
lookup in `summary`, `extra_key` in the `DASHBOARD_FACTS` key, `summary(..., person_column=)`, the
route's `person=` parameter and 400 `invalid_person_column`, the engineers map read
(`internal_column_values`), per-request `directory_labels`, the `personColumns` picker, the "Open
RFIs per engineer" table rendering and Excel sheet, the "Add a project-wide Person column" prompt,
and the tests `test_engineer_breakdown_and_stamp_key`, the view-scope-Person-column part of
`test_engineer_breakdown_without_person_column`, `test_dashboard_invalid_person_column_400`,
`test_internal_values_stamp_moves_on_set_and_clear` and the engineer picker / sheet / table page
and export tests. Spec text below that describes them is the target people-directory builds to.

## Spec

### Who sees it
- Route and page need `view` (`backend/access.py:10-19`: Admin, Principal assigned or not, PM, Staff). Everything on it is already visible to the same people in the table (dates, statuses, ACC assignees), so no new permission.
- **Except the per-engineer numbers** ("By response initials" and "Open RFIs per engineer", Round 3): the server leaves `byInitials` and `byEngineer` out of the payload, and the detail rows' `initials` / `engineers` out, unless `can_see_people(ctx.access)` = `allowed(ctx.access, "manage_members") or ctx.access.role in ("admin", "principal")` (one helper in `app_dashboard.py`): PM, Admin, and every firm Principal, assigned or not (`access.py` `("principal", False)` has only `view` / `export`, so `manage_members` alone would hide them from the people running the firm). Staff see project / view totals and ACC assignees only (Open question 3). The payload is computed per request from cached facts, so the flag needs no cache key part.
- The Excel export button needs `export` (today every role with `view` also has `export`; gate it anyway so a later policy change works). The export is audited through the existing `POST /audit/export` (`backend/app.py:953-960`), with a new `kind: "dashboard"` (`ExportAuditBody.kind`, `backend/app.py:220`).
- A private view of another user: 404 (same `_own_view` rule as the table, `views.py:1657`), resolved **before** any cache lookup.
- Admin-only warnings (`WARN_SCOPE_BROKEN`, `views.py:1718`; `WARN_GROUPS_BROKEN`, `views.py:1761`) reach admins only: the facts cache key holds `bool(user.is_admin)` (as `GROUP_CACHE`, `views.py:1970-1973`).
- Legacy-mode project: **not applicable** (consistency pass 2026-12-05): retire-legacy C2 lands before this plan, so every project is in conditions mode (`effective_mode` answers `conditions` and logs ERROR for a leftover row); no `LegacyMode`, no 409 `legacy_mode`, no legacy page message.

### Population (which RFIs count)
- **Project scope** (no view chosen, "All RFIs NYA took part in"): exactly the rows of the "All" group: live, in the editable scope, NYA-marked (`nya_first_seen_at` set), not ignored (`StoredRfi.ignored`, `store.py:309-312`: void, draft, or private = `history_inaccessible_at`). Ignored RFIs are in no metric and no count, as in the views (user rule 2026-12-03).
- **View scope** (`view=<id>`, e.g. `inc-3`): the project-scope rows the view lists in **included or needs review** (its filter, base filter decision-first, saved query: exactly what its "All" group shows in those two buckets). Rejected RFIs are not part of that increment and are excluded. The user's `q` search box never applies.
- Same scope fallbacks as the table: when the stored scope / received rule is being re-derived, `_group_rows` returns the in-process list and a warning; the dashboard passes the warning through (`warnings`, shown as a notice line).

### Per-RFI facts (all times stored UTC, all dates Pacific)
| Fact | Definition |
|---|---|
| `received_at` | "Received by NYA" exactly as the column shows it, through one shared helper `ViewService.received_source(data, derived, spec) -> (datetime \| None, reason \| None)` that `_received` then calls (pure move, `views.py:1441-1449`). None -> the RFI is counted only under "No received date" (data quality) and in "With NYA now" if it is. |
| `received_reason` | Derived from `_received`'s real branches (`views.py:1441-1449`; `conditions/history.py:151-162` `received_value` returns the definition's own `fallback` fields before None; DEFAULT_RECEIVED and LEGACY_RECEIVED both carry `["openedAt", "createdAt"]`, `history.py:32,39`): **None** = hash current (`receivedDefHash == spec[1]`) and `receivedAtV2` set (exact). **`rule_not_in_history`** = hash current, no v2, and a definition fallback field readable ("the rule's fallback date: history shows no receipt under the current rule"); also hash current, no v2, no definition fallback, no v1 date, and `activity.received_fallback` (`activity.py:124`) gives openedAt / createdAt. **`legacy_rule`** = hash current, no v2, the definition has no readable fallback, and the stored v1 `receivedAt` is used (only reachable with a definition whose `fallback` is empty / unreadable; never with the shipped definitions). **`history_unread`** = hash differs (or no hash): `received_fallback(data, receivedAt)`. Result None -> `received_at` None (counted under "No received date"). Each counted and worded separately; still used in the numbers (hiding them would drop RFIs). |
| `responded_at` | "Responded by NYA" exactly as the column: NYA's first response (`responses[].createdBy == identity.user_id`) created at/after `received_at` (`inc3_log.first_response_at`). |
| `early_response` | NYA has a response but every one is before `received_at` (usually an estimated received date that is too late). Not counted as answered; counted and listed as data quality. |
| `received_day`, `responded_day` | Pacific calendar date (`conditions.fields.PT`) of the two times. |
| `business_days` | Mon-Fri days in (`received_day`, `responded_day`] (same day = 0; received Fri, answered Mon = 1). No holidays in phase 1 (Open question 1). |
| `calendar_days` | `responded_day - received_day` in days (export only). |
| `with_nya_now` | stored `view_group == 1` ("With NYA now": open status and the received rule holds now; `rfi_rules.py:14,52-57`). Under DEFAULT_RECEIVED that includes NYA as a **co-reviewer**: after a co-reviewer answer ACC keeps the status `open` (waiting on the assignee), so the RFI stays in group 1. |
| `entry_at` | (Round 3) the **observed** re-entry into group 1: `StoredRfi.became_candidate_at` only when it is evidence of an entry seen after the row was first stored, else None. One pure helper `observed_entry(stamp, first_seen_at, conditions_since) -> datetime \| None`: None when `stamp` is None, when `stamp <= first_seen_at + STAMP_TOLERANCE` (`timedelta(seconds=1)`; **insert stamp**: the sync upsert sets `first_seen_at = %(now)s` and `became_candidate_at = CASE WHEN u.bn THEN %(now)s END` in the same INSERT, `pg_store.py:2052-2059`, and `enters_with_nya(..., is_new=True)` is True for every new group-1 row, `rfi_rules.py:60-64`; so on a project's first sync every RFI already open with NYA carries the onboarding time; verified on the local UCSF copy: 34 of 68 group-1 rows have `became_candidate_at = first_seen_at` = 2026-11-25, 11 of them received > 10 days earlier), or when `conditions_since` is set and `stamp < conditions_since` (**legacy-era stamp**: before conditions mode the stamp meant "entered the legacy scope", `pg_store.py:2048-2049`, and migration 12 kept it, `db.py:524-532`). `conditions_since` = `Store.conditions_since(pid)` (Task 3b): the `at` of the latest `audit_log` row `action = 'conditions_mode_set'` with `detail->>'after' = 'conditions'` and `detail->>'before' <> 'conditions'` (`pg_store.py:984-995` writes it), None when there is none (mode set before audits: only the insert rule applies). A deleted -> live flip also stamps (`prev_deleted`, `pg_store.py:2113-2115`; `deleted_at` is set only on an ACC 404 detail read, `sync.py:783`): it counts as a re-entry (rare; named in the caveat). |
| `with_nya_since` | **the later of** `entry_at` and `received_at` (None-safe: the one that is set; None when both are None). So an insert-stamped or legacy-stamped row uses `received_at` (Round 3). One helper `with_nya_since(entry_at, received_at)` used by `ball_with_nya` **and** `waiting_since` (Round 2: no second definition). `became_candidate_at` (`store.py:296`) is stamped by the sync upsert on every entry into group 1 (`rfi_rules.enters_with_nya`, used only at `pg_store.py:2113`); it is **not** stamped by migration 12's SQL regroup (`db.py:524-532`), nor by `refresh_involvement` (received-rule save / `conditions_cli rules switch`, `pg_store.py:2314-2343`; store contract "never touches `became_candidate_at`", `store.py:1521`), nor by `rescope` (`pg_store.py:2305`). Taking the later of the two drops an observed stamp that predates the received date. `first_seen_at` / `became_candidate_at` are part of the row version (`rfis.xmin`, `pg_store.py:304`); `conditions_since` is in the memo context (a mode switch re-evaluates every fact). Reading the activity log for the last status change into an open status (a finer estimate) is not done: the log is not on `StoredRfi` and reading it per fact build is a heavy jsonb read on the request path. |
| `waiting_since_estimated` | (Round 3; converge r2) `with_nya_now`, `entry_at` is None while `became_candidate_at` is set, **and** the received date could not stand in for the real arrival: a **legacy-era stamp** (`conditions_since` set and stamp `< conditions_since`), or an **insert stamp** (`stamp <= first_seen_at + STAMP_TOLERANCE`) with `received_at is None or received_at < first_seen_at - INSERT_SETTLE_GAP` (`INSERT_SETTLE_GAP = timedelta(hours=14)`, covering the 20:00-06:00 PT no-sync window). A new RFI that reaches NYA and is stored by the next sync (received within 14 h before `first_seen_at`, the common case) is **not** estimated: its received date is exact. One pure helper `nya_ball.waiting_since_estimated(stamp, first_seen_at, conditions_since, received_at) -> bool`. Counted under data quality `waitingSinceEstimated` ("Waiting since estimated from the received date (the RFI was already with NYA when it was first synced, or before conditions mode): N"), never hidden. |
| `nya_role` | NYA's current role from the stored row: `"assignee"` (connected `user_id` in `assignedTo` ids), `"co_reviewer"` (in `coReviewers` ids), `"both"`, else None. Ids read the way `snapshot_cli._people` reads them (`snapshot_cli.py:263,290`; move it to `rfi_columns` as a shared helper in Task 1, keep the old name as an alias). None also when `user_id` is None. |
| `ball_with_nya` | "Awaiting NYA": `with_nya_now` and **no NYA response created at/after `with_nya_since`**. The rest of `with_nya_now` = "Answered by NYA, still open in ACC" (counted and listed, never hidden). An RFI sent back to NYA after an answer re-enters group 1 (open -> answered -> openRev1 moves group 1 -> 2 -> 1, a new `became_candidate_at`) and is awaiting again. An early response (before `received_at`) is before `with_nya_since` too, so it never makes a fact "answered, waiting" while `state` says awaiting (one definition). Known limits (stated under the charts, Q8): a re-assignment back to NYA that never leaves group 1 is not visible (no new stamp), and neither is an RFI moved into group 1 by a received-rule change (`refresh_involvement` keeps the old stamp) that NYA answered in an earlier cycle after its received date. Round 3: the stamp is the time of the first sync that saw the entry, not the ACC change (no syncs 20:00-06:00 PT, then every 10 min): a co-reviewer answer between the real re-entry and that sync (e.g. sent back at 21:00, answered at 22:00, stamped 06:00) is before `with_nya_since`, so the RFI shows as awaiting until NYA answers again; and a deleted-then-restored RFI counts as a re-entry. No `user_id`: every `with_nya_now` fact counts as awaiting (no response can be attributed; the warning says so). |
| `waiting_since` | for `ball_with_nya` rows: `with_nya_since` (same helper as `ball_with_nya`). None when it is None ("Waiting since unknown", counted). For "answered, still open" rows: NYA's latest response (shown in their list only, never in aging). |
| `age_business_days` | business days in (`waiting_since` Pacific date, today Pacific]; computed in `summarize` (today is never part of a fact). |
| `due_day` | `inc3_log.calendar_date(data["dueDate"])` (`inc3_log.py:55`; date-only ACC value, UTC day, as the UI shows it). ACC's **current** due date (no history replay). |
| `overdue` | `ball_with_nya` and `due_day < today` (Pacific). Due today is not overdue. An RFI NYA answered that is still open waiting on others is never overdue. |
| `due_soon` | `ball_with_nya` and `today < due_day <= today + 5 business days` (`DUE_SOON_BUSINESS_DAYS = 5`; computed in `summarize`). |
| `on_time` | answered and `due_day` set: `responded_day <= due_day`; else None. |
| `state` | `responded` / `awaiting` (no response, `with_nya_now`) / `moved_on` (no response, group 2 or 3: closed, answered by others, re-assigned away, or NYA only a co-reviewer). Cohort metrics only; the "Now" metrics use `ball_with_nya`. |
| `assignees` | current ACC `assignedTo` as labels: stored person name, `entry.name`, "Role" / "Company" names, else "Unknown user" (never an id; mirrors `frontend/src/lib/labels.js:80-99`). The connected account's own entry is labelled **"NYA (assignee)"** (all NYA engineers answer through that one account, `inc3_log.py:89-94`). |
| `responder_initials` | `inc3_log.engineer_initials` of NYA's first response text ("[JB w/ DPOR SN, ...]" -> "JB"), "" when none. |

Reopened RFIs: `received_at` is the earliest time the received rule held (`conditions/history.py:4`), `responded_at` NYA's first answer after it; later answer cycles are not separate data points in phase 1 (aging handles them via `waiting_since`).

One more per-RFI fact, **`earlier_account_response`** (bool): NYA's identity was held by another ACC account before (ACC reconnected with a different account: allowed, starts a full sync, `app.py:15`) and this RFI has a response `createdBy` one of those earlier accounts. Earlier accounts = the project's distinct `rfi_derived.nya_seen_account` values (the account each NYA mark was made under, kept from the first sighting: `pg_store.py:1626,2021`; backfilled by migration 12, `db.py:520-522`) minus the current `user_id`, read once per facts build (`Store.nya_seen_accounts`, Task 3b) and added to the memo context (a change re-evaluates every fact).

### Earlier ACC account (Round 2, loud, never silent)
Responses match the **current** `identity.user_id` only, exactly as the "Responded by NYA" column (`inc3_log.first_response_at`); the dashboard never counts differently from the column. When any fact has `earlier_account_response` (some answers were made by an account that is no longer connected): `dataQuality.earlierAccount {count, numbers, more}` is shown, the warning `WARN_EARLIER_ACCOUNT` = "ACC was reconnected with another account; answers made through the earlier account are not counted, so response numbers are not shown." is added, and the response numbers are `null` exactly as in the no-identity case (`answered`, `answeredRate`, `medianDays`, `p90Days`, `onTime`, `byInitials`, the weekly answered / median / on-time values; `attributable = user_id is not None and not any(f.earlier_account_response)`). Received counts, "Right now" counts (with the warning: awaiting may include RFIs the earlier account answered), aging, overdue and holders stay. Counting the earlier accounts' answers as NYA's (column and dashboard together) is Q9.

### Disconnected ACC (two cases, never mixed)
- **Identity kept, tokens gone** (`get_acc_identity` still returns `user_id`, `connected` False: `pg_store.py:443-444` deletes the credentials and keeps the identity; `_base_warnings` adds `WARN_DISCONNECTED`, `views.py:1540-1545`): the stored responses still match NYA's account, so every number stays; the warning is passed through ("ACC is disconnected; numbers are as of the last sync.").
- **No identity / no `user_id`** (`ctx["user_id"] is None`, `views.py:1300`): no response can be attributed. `responded`, `answeredRate`, `medianDays`, `p90Days`, `byInitials` and the weekly answered / median values are `null` (never 0 / 0%), with the warning; received counts, aging, overdue and assignees stay.

### Metrics (response payload)
- **Window:** `weeks` = 13 | 26 (default) | 52 | 104; weeks are Monday-Sunday Pacific; the current week is partial ("This week (so far)"). Any other value -> 400 `invalid_weeks`.
- **Window (cohort of RFIs received in the window):** `received`, a 3-way split `answered` / `awaiting` (with NYA now) / `movedOn` (closed or moved on without a NYA response), all counts shown. `tooRecent` = received in the last `SETTLE_BUSINESS_DAYS = 5` business days (still in progress). **`answeredRate` = answered / (answered + awaiting) over the settled cohort** (received in the window and not too recent); `movedOn` is shown beside the rate, not in it (a co-reviewer mark counts as received under `DEFAULT_RECEIVED`, so RFIs others closed would bias it low). `null` when the settled cohort is empty. Open question 4 holds the alternatives.
- **On time (window, project / view level, no `manage_members` gate):** `window.onTime = {onTime, late, noDueDate, rate}` over NYA responses with `responded_day` in the window: `onTime` = `responded_day <= due_day`, `late` = after, `noDueDate` = no `due_day` (counted, not in the rate); `rate = onTime / (onTime + late)`, `null` (never 0%) when both are 0. The same `onTime` / `late` per series point. `attributable=False` nulls it like the other response numbers.
- **Response time (window):** `respondedInWindow` (responses with `responded_day` in window), `medianDays` / `p90Days` = nearest-rank percentiles (value at rank ceil(p*n), integer business days) over those, with `responses` (the count). n = 0 -> `null` ("No responses in this period").
- **Series:** `series = {"unit": "week" | "month", "points": [...]}`; weekly for 13-52 weeks, **monthly above 52** (medians cannot be merged from weekly ones, so the server groups). Per point `{start, received, answered, medianDays, responses, onTime, late, partial}`; empty points are 0 / `null`, never dropped; the last point is `partial: true`.
- **Now (no window):** `withNyaNow` (the with-NYA-now facts of the scope; **in project scope** equal to the "With NYA now" group count; in view scope only that view's included + needs-review RFIs, so it is smaller than the table's tab, whose group counts are project-wide before classification, `views.py` `_group_rows` / `_group_payload`), `projectWithNyaNow` (Round 3: the project-wide group-1 count from the same `_group_rows` call, `counts[1]`, carried in the facts entry; present in both scopes), split into `awaitingNya` (`ball_with_nya`) and `answeredWaitingOnOthers` (`{count, numbers (capped 50), more}`: NYA answered, still open in ACC); `byRole` = `{assignee, coReviewer, both, unknown}` counts over `awaitingNya` (which items NYA owns vs reviews). Over `awaitingNya` only: `overdue`, `dueToday`, `dueSoon` (next `DUE_SOON_BUSINESS_DAYS = 5` business days, after today), `noDueDate`, `oldestAgeDays`, aging buckets in business days `0-2`, `3-5`, `6-10`, `11-20`, `21+`, `unknown` (Open question 2).
- **`open` (drill-down rows):** every with-NYA-now RFI, uncapped (bounded by the With NYA now count), awaiting first (oldest first), then answered-waiting: `{number, title, awaiting, nyaRole, waitingSince, ageDays, bucket, due, overdue, dueToday, dueSoon, assignees}` (`ageDays` / `bucket` null for answered-waiting rows). The page's side sheets filter these (aging bar, Overdue / Due soon, the answered-waiting line, holder row).
- **Who holds it in ACC (now):** one row per ACC assignee label over `with_nya_now` facts (the connected account's row reads "NYA (assignee)"; the others are other firms where NYA is a co-reviewer): `awaitingNya`, `answeredWaitingOnOthers`, `overdue` and `oldestAgeDays` (awaiting only), `rfis` = `{count, numbers (oldest first, capped at LIST_CAP = 50), more}` (the full list is in `open` and in the export). An RFI with two assignees counts under both; the table footer says so and the total row counts each RFI once. This is **not** a per-engineer table (one connected account answers for every NYA engineer).
- **By response initials (window; `can_see_people` only):** per initials over responses in the window: `responded`, `medianDays`, `onTime`, `late`; "" -> "No initials in the response".
- **Open RFIs per engineer (now; `can_see_people` only; Round 3; converge r2: stage 6 ships only the `no_person_column` answer, everything else in this bullet is built by people-directory Task 9b):** `byEngineer = {column: {id, name}, rows: [...], unassigned: {...}}` or `{"column": null, "reason": "no_person_column"}`. Column = the project's non-archived **project-scope Person** internal column (people-directory plan; never found by a hard-coded name); several -> the `person=<column id>` query parameter picks one, default the first by column position, and the payload lists `personColumns: [{id, name}]` for the picker. Per person (values read once per facts build: `Store.internal_column_values(pid, column_id)`, internal-columns plan, parsed as the people-directory ordered id list; labels per request through the people-directory `people_map` / `directory_labels`, one query): `{label, initials, status, lead, member, awaitingNya, overdue, dueSoon, oldestAgeDays, rfis: list_of(...)}` over **awaiting NYA** facts; each team member of a cell counts the RFI (as the people-directory tally strip, `people_tally.counts`; reused when its shape fits, else a local equivalent with a parity test), `lead` = how many of those the person leads (first in the cell). Inactive / former people keep their name + "(inactive)" while they hold RFIs; an id the directory does not know -> "Unknown person" (never the id). `unassigned` = awaiting facts without a value ("No engineer assigned", its own row). A total row counts each RFI once. Answered-waiting facts are not workload; they are not in these rows.
- **Data quality:** `historyUnread`, `legacyRule`, `ruleNotInHistory`, `noReceivedDate`, `earlyResponse`, `waitingSinceUnknown`, `waitingSinceEstimated` (Round 3), `earlierAccount` (Round 2), each `{count, numbers (capped 50), more}`. Shown whenever > 0 (loud failures); "Show all N" on the page fetches `detail=1`.
- **`detail=1`:** adds `rfis`: one row per fact (number, title, status words, group words, received + reason words, answered, business / calendar days, due, overdue / on time, assignees, initials and engineers (labels, lead first) when allowed) for the export and "Show all". Never cached.
- **Meta:** `generatedAt`, `dataAsOf` (Round 2: `sync_health.lastIncrementalSuccessAt`, null when never), `scope` (`{"view": null}` or `{"view": id, "name": name}`), `weeks`, `warnings`, `today` (Pacific date), `durationMs`.
- **Sync freshness (Round 2, loud):** per request, **outside** the cached facts (the facts key has no clock part), the service reads `store.sync_health(pid)` (two small row reads, `pg_store.py:2501`) and appends `WARN_STALE` ("Sync is stale — data may be out of date", `views.py:78`) under **the table's exact rule** through a helper extracted from `_sync_warnings` (`views.py:1549-1558`): `ViewService.stale_warning(sync: dict) -> str | None` (pure move; `_sync_warnings` calls it, behaviour unchanged). The table's other sync warnings (details pending, highlight warnings) are table-only. So a failed / backed-off sync shows the same warning on both pages; `meta.dataAsOf` is shown on the page and in the export.

### Speed and cache
- Reads: `Store.view_generation` (cached ~1 s), the "All" rows and their versions from the row snapshot (`ROW_SNAPSHOTS`, incremental; `_group_rows` already returns `snap.versions`), people / identity / catalog through the cached request context (`_cached_ctx`, `views.py:1924`), view decisions for a view with a base filter, and **only for memo misses** a narrow `Store.rfi_received(project_id, ids)` (Task 3b; not `get_rfi_derived`, which also pulls the attachment jsonb, `pg_store.py:1590-1605`); per facts build one `Store.nya_seen_accounts(project_id)` and one `Store.conditions_since(project_id)` (Round 3); per request (also on a facts hit) one `Store.sync_health(project_id)` (Round 2, freshness). (converge r2: the Person-column list read, `Store.internal_column_values`, `Store.internal_values_stamp` and `directory_labels` are added by people-directory Task 9b, not built here.) No ACC calls, no writes.
- **Memo and facts keys mirror the table's** (Round 1): the table's `GROUP_CACHE` key holds `_ctx_key(gen, "group")` = (gen, kind, catalog source, Pacific date) (`views.py:1917-1921,1970-1973`) and `_row_memo`'s context holds (context part, catalog source, `cctx.now_pt` PT date, `ctx["catalog"]`, `cctx.catalog`) (`views.py:1937-1953`; `cctx.catalog` holds the Discipline / Category values read from every RFI, so a rows-only change can change filter compilation). Views can use relative-date operators (`overdue`, `within_last_days`, `more_than_days_ago`, `conditions/model.py:47,59`), and quiet syncs / nights (no sync 20:00-06:00 PT) leave `gen` unchanged, so the dashboard keys must carry the same date and catalog parts.
- `DASHBOARD_MEMOS` (`RowMemoCache`-shaped, LRU `DASHBOARD_MEMO_MAX = 4`, its own instance): key `(id(cache store), project, view id or None)`; context = `views.memo_context(gen, ctx, cctx, dated=view is not None)` (new shared helper, Task 3: the exact tuple `_row_memo` builds today, which `_row_memo` then calls; pure move) `+ (received spec hash, ctx["user_id"], sorted earlier accounts, conditions_since)` (Round 2: a reconnect re-evaluates every fact; Round 3: a mode switch too); per RFI the row key `(snap.versions[rid], decision in the view or None)` -> `RfiFact | None` (None = not listed / rejected). The row version includes `rfi_derived.xmin` (`pg_store.py:304`), so a re-derived received date re-evaluates the RFI. A sync that changes 5 RFIs rebuilds 5 facts. Today's date is never in a fact's numbers (aging, overdue, due soon are in `summarize`); the memo context's PT date only decides **view membership** (date conditions), so after Pacific midnight a view scope re-evaluates (as the table's memo does) and project scope only re-reads its facts from the memo (every row a hit: project scope has no placement and its membership is the stored `in_scope` / `view_group`, so its memo context replaces the PT date with None: `views.memo_context(gen, ctx, cctx, dated=view is not None)`). **No versions** (scope / received rule being re-derived: `_group_rows` returns `versions=None`, `views.py:1745-1775`; the table turns its memo off, `views.py:1868`): the dashboard does the same: no memo get/put, every row evaluated, `rfi_received` read for every id, `WARN_SCOPE_UPDATING` / `WARN_GROUPS_UPDATING` passed through; the facts list is still cached under its key (the gen moves when the re-derivation writes).
- `DASHBOARD_FACTS` (LRU 4, single flight like `GroupResultCache.claim` / `take_fallback` / `release`, waiting up to `GROUP_BUILD_WAIT_SECONDS`): key `(id(cache store), project, view id or None, self.views._ctx_key(gen, "dashboard"), bool(user.is_admin))` -> `(facts tuple, warnings, scope meta, project group-1 count)` (converge r2: people-directory Task 9b adds `*extra_key` and the engineers map) (the `_ctx_key` tuple holds gen, catalog source and the PT date, as `GROUP_CACHE`). `extra_key` = `(person column id, internal_values_stamp)` or `()` without a Person column (Round 3: `internal_values` is not a `view_generation` input, internal-columns design "per-request overlay", so its stamp keys the engineer values; a Person value edit rebuilds only the facts list, every memo row a hit). Directory labels / active status are resolved per request, never cached. A build runs inside `with FOREGROUND_BUILDS:` (`views.py:661`) so the pre-warmer yields to it. The payload (any `weeks`, `detail`) is never cached.
- Budget (timing tests, 6.5k real-size rows): cold <= 1.5 s, warm (facts hit) <= 50 ms, 10 changed rows on a warm memo <= 100 ms.
- Instrumentation: one log line per request `dashboard <project> view <v|->: N facts, X ms (hit|incremental|full: E evaluated, R reused)` and a `Server-Timing: dashboard;dur=X` header (as the rows route, `app_conditions.py:745-746`; if the instrumentation plan's `obs` Server-Timing helper has landed, use it). No new telemetry stream, no new counter (Log Analytics cost; the dashboard is not a view build, so no `obs.record_view_build`).
- Not pre-warmed in phase 1 (rarely opened; the memo makes a post-sync build incremental).

### Page (frontend)
- **Entry:** a "Dashboard" ghost button (BarChart3 icon) in the `ProjectSwitcher` action row next to "Project setup", shown to every role with `view`: label visible at `lg` and up, `sr-only` below, `title` attribute (same pattern as "Project setup", `ProjectSwitcher.jsx:82-85`). New prop `onOpenDashboard`; `MainPage` passes `() => onOpenDashboard(openViewId)` so the view open in the table is preselected; `App.jsx` wires it like `onOpenSetup` (`App.jsx:396-404`).
- **URL:** `?page=dashboard&scope=<viewId>&weeks=<n>` (defaults left out: all RFIs, 26 weeks) through `readDashboardParams` / `writeDashboardParams` in `lib/dashboard.js` (`replaceState`, as `writeLocation` and `?show=` do; reload and shared links keep the choice); leaving the page drops both params. Unknown or private scope (404) -> project scope with a notice "That view is not available; showing all RFIs NYA took part in", never a blank page.
- **Header:** outline "Back to RFIs" button (ArrowLeft, as `ProjectSetupPage.jsx:207-209`, `HighlightsPage.jsx:403-405`), h1 "Response dashboard", subtitle "<project> · <scope name> · last 26 weeks · Data as of 12:03 PT" (`meta.dataAsOf`, Pacific; "Data as of: never synced" when null). `WARN_STALE` (and every other warning) shows as a warning `NoticeLine` above the tiles. Filter row: scope picker (first option "All RFIs NYA took part in", then the project's views from `/views`), weeks picker, Export.
- **Tiles, two labelled groups:** "Right now": With NYA now (project scope: the group count, label "With NYA now"; **view scope (Round 3): label "With NYA now in INC 3"** (the scope name) with an extra sub-line "of 43 across the project" (`projectWithNyaNow`), so it never sits unexplained next to the table's project-wide "With NYA now (43)" tab; sub-line "31 awaiting NYA · 12 answered, waiting on others", the second part a button opening the answered-waiting sheet; third line "NYA assignee 20 · co-reviewer 11"), Overdue (awaiting NYA only; sub-line "Due today 2 · next 5 business days 7", "next 5 business days" a button opening the due-soon sheet), Oldest waiting ("N business days", awaiting NYA only). "Last 26 weeks" (follows the weeks picker): Received, Answered, Median response ("4 business days", sub-line "90% within 11 · from 38 responses"), On time ("81%", sub-line "34 of 42 answered by the ACC due date; 5 had no due date"; "—" with "No answers with a due date in this period" when null), Answered so far ("72%", sub-line "of 53 received; 9 received in the last 5 business days still in progress; 6 moved on without a NYA answer"). Every tile states its unit; 4-up at `lg`+ (the second group wraps to a second row of the grid, never squeezed), 2x2 below `sm`; values never wrap.
- **Charts:** received vs answered = two 2px lines with a crosshair tooltip per point (received, answered, median business days, responses), direct end labels plus a legend; months above 52 weeks; the partial last point is a dashed segment ending in a hollow marker, labelled "This week (so far)" / "This month (so far)". Aging = horizontal bars, single series; the `21+` bar carries a visible label "21+ business days" plus an AlertTriangle icon (status "serious", never colour alone); `unknown` sits after a gap, neutral grey, labelled "Waiting since unknown". "Who holds it in ACC" = a table (caption: "Whose court each open RFI is in. NYA answers through one ACC account, so NYA's own items are one row."). Each chart is a `<figure>` with a `<figcaption>` (title + one-line text summary, e.g. "Received 53, answered 47 in the last 26 weeks"); the SVG has `role="img"` and `aria-labelledby`; tooltips are `aria-hidden`; "Show as table" is a `<button aria-pressed>` and the table holds every tooltip value (median per point); bar hit areas >= 44 px tall. Palette validated with the dataviz `validate_palette.js` (light mode; adjacent-pair CVD dE >= 8). Business-days caveat under the charts: "Business days: Monday to Friday; holidays not excluded. Due dates are ACC's current due date. Waiting time starts when the RFI last came to NYA, as first seen by a sync (no syncs 8 pm to 6 am Pacific), or at the received date when no such change was seen since the RFI was first synced; a re-assignment back to NYA without a status change, or an RFI that came to NYA through a change of the received rule, is not seen as a new start." (Round 3 wording.)
- **Open RFIs per engineer (Round 3; `can_see_people` only):** (converge r2) **stage 6:** for `reason: "no_person_column"` one neutral muted line under "Right now": "Open RFIs per engineer will appear once the people directory is set up." (no prompt to add a column, no link). **People-directory Task 9b** builds the rest of this bullet and switches the prompt on together with the Person type: a table under "Right now", titled with the column's own name ("Open RFIs per Engr"; never a hard-coded word): person (label + initials; "(inactive)" marker), Awaiting NYA, Leads, Overdue (icon + text, never colour alone), Due soon, Oldest waiting; "No engineer assigned" its own row, then a total row (each RFI once; footer "An RFI with a team counts under each member"). Counts are buttons opening the side sheet of those RFIs. Several Person columns -> a small picker above the table (`person=` in the URL via `writeDashboardParams`). No Person column -> one line "Add a project-wide Person column (for example \"Engr\") to see open RFIs per engineer." with a link to the RFIs page for PMs / Admins (who can add columns), plain text for Principals. Top 15 rows + "Show all N".
- **Drill-down:** every RFI number is a link to `?project=<id>&rfi=<number>&show=all` (the detail deep link, `lib/findRfi.js:7`; `show=all` so the RFI's group never hides it). Aging bars, the Overdue tile and assignee rows are buttons opening a side sheet (`components/ui/sheet.jsx`; full width below `sm`) listing those RFIs from `open`: number, title, waiting since, due, assignee, oldest first, no cap. Data-quality lines show the first 50 then "Show all N" (sheet from `detail=1`).
- **States:** skeleton at once (tile blocks + chart frames at final heights, no layout shift), "Preparing the dashboard…" in an `aria-live="polite"` region after 2 s. Empty: "No RFIs with NYA yet in <scope>. Numbers appear once a sync finds RFIs NYA took part in." + link back to the RFIs. Disconnected without identity: top `NoticeLine` (warning) "ACC is disconnected, so responses can't be counted. Ask an admin to reconnect." and the rate / median tiles show "—" with that reason, never 0%. Fetch error: keep the last data, inline error with Retry (`unavailableText`, `api.js:47`).
- **Narrow widths:** charts use `viewBox` with width 100%; below `sm` the series chart shows the last 13 points with "(wider screen for more)" and a link to the table view; the assignee table sits in `overflow-x-auto` with a sticky first column.
- **Words:** "With NYA now" everywhere (tile, export sheet, `GROUP_WORDS`); "from 12 responses" (never "n = 12"); "67%" (no space); median value "4 business days"; axis ticks "Nov 30", tooltips and table rows "Week of 11/30/2026" (MM/DD/YYYY as `dates.js`); empty values an en dash with `aria-label="none"`.

### Per internal engineer (built in this release; Round 3)
- `backend/dashboard_metrics.py` groups by `Dimension(key, label, values: Callable[[RfiFact], tuple[str, ...]])`. Registered: `acc_assignee`, `responder_initials`. The engineer breakdown is **not** a fact dimension (Person values are not part of the RFI row version): `summarize(..., engineers: dict[str, tuple[str, ...]] | None, engineer_labels: dict[str, dict] | None)` builds `byEngineer` from the facts list plus the per-build engineer map (Spec "Open RFIs per engineer").
- `internal_values` is not a `view_generation` input (internal-columns design "Chosen: per-request overlay"), so `Store.internal_values_stamp(project_id, column_id) -> str` (people-directory Task 9b, converge r2; was Task 3b: `count(*)`, `sum(version)`, `max(updated_at)` of the column's `internal_values` rows, tombstones included, so every set / clear moves it) goes into the `DASHBOARD_FACTS` key through `DashboardService.summary(..., extra_key)`.
- (converge r2) Stage 6 builds no `internal_values_stamp`, no Person-column lookup and no `extra_key`: they move to people-directory Task 9b with the rest of the wiring (the two bullets above are its target). The people-directory plan (migration 21, `people_map` / `directory_labels`, Person values = ordered directory id lists) is built **after** this plan (after Monday): until then no Person column exists (phase 1 refuses `person`), `byEngineer` answers `{"column": null, "reason": "no_person_column"}`, and the directory wiring is a people-directory task (consistency pass 2026-12-05).
- Follow-up (not built here): open RFIs per engineer across projects (join by member email) in the admin portal's Projects overview; the admin-portal plan's Task 4b reads `DashboardService` and can add it later.

---

## Global Constraints

- Postgres only on the request path; never an ACC call; no writes from the dashboard route (the export audit is its own route).
- No migration, no new table. One hot-file task (Task 3b: read-only store methods in `store.py`, `pg_store.py`, `tests/fakes.py`, `tests/test_store_contract.py`, incl. `Store.conditions_since`) runs only when no other branch holds those files: on `release/next2` after admin-portal Task 3 (migration 20) merged (master sequence item 1). Step 0 asserts `db.MIGRATIONS[-1][0] == 20`. If a builder finds a migration is needed after all, it stops and reports (21 is people-directory's).
- `backend/views.py` is hot across plans (retire-legacy 1a, small-batch "Cross-plan order"; the instrumentation plan adds two `obs.record_view_build` calls there): Task 3 runs on `release/next2` after instrumentation Task 2 and admin-portal Task 2 merged (master sequence item 2), and Step 0 re-verifies every `views.py` line number cited here.
- **Branch topology and master sequence (consistency pass 2026-12-05; replaces the Round 3 "dashboard first" topology; the same order as every plan's "Consistency pass" block and `docs/TODO.md`):**
  0. **Topology.** One integration branch `release/next2`. Build order small-batch -> retire-legacy A-D -> internal-columns -> instrumentation (stage 4) -> admin portal (stage 5) -> **this plan (stage 6)** -> people-directory (stage 7, after Monday). Each task branches from the latest `release/next2` after the previous task merged into it. Inside stage 6: Tasks 1, 2, 3, 3b, 3c, 4 (Task 4 adds `ProjectRuntime.dashboard`, so everything admin Task 4b consumes exists when it starts) -> admin-portal Task 4b (+ the Projects tab's headline numbers) -> Tasks 5, 6, 7 -> admin Task 10 and instrumentation Task 10.
  1. Hot-file / migration order: small-batch (17) -> retire-legacy B2 / C2 / C3 / D1 -> internal-columns (18) -> instrumentation Task 4 -> 5 (`sync_runs`, 19) -> admin-portal Task 3 (audit index, 20) -> **this plan's Task 3b** (no migration) -> people-directory (21).
  2. `views.py` order: retire A2 -> B2 -> C2 -> D1 -> internal-columns Task 4 -> instrumentation Task 2 -> admin-portal Task 2 -> **this plan's Task 3** -> people-directory. Each re-verifies its cited lines against the latest `release/next2` at Step 0.
  3. **Shipping:** with instrumentation + the admin portal as one PR `release/next2` -> `main` after Monday (switched on, no flag; admin Task 4b reads `DashboardService`, so neither ships alone). PR split: `docs/TODO.md` "For Monday" item 1.
  4. **Frontend page files:** the admin portal's Task 6 adds `?page=admin` and its entries to `App.jsx` / `ProjectSwitcher.jsx` first; this plan's Task 7 rebases onto them and adds `?page=dashboard` and the "Dashboard" button (extending the admin Task 6 unique-accessible-name test with its button).
  5. No legacy branch is built (retire-legacy C2 / D1 are done first): no `LegacyMode`, no `test_dashboard_members_legacy_mode_refused`, no `test_dashboard_legacy_mode_409`, no page legacy message. The admin-health `conditionsShadow` / `conditionsMode` fields are not this plan's file.
  6. **Shared helpers:** this plan creates `backend/nya_ball.py` (`STAMP_TOLERANCE`, `observed_entry`, `with_nya_since`, `ball_state`, `is_overdue`, `due_day`; Task 1 imports them from there, its `ball_with_nya` = `ball_state(...) == "awaiting"`, `overdue` = `is_overdue`) and `Store.conditions_since` (Task 3b); people-directory Task 9b imports them later.
- Void, draft and private RFIs are in no metric (`StoredRfi.ignored`).
- No ids in the UI or the export: person labels, "Unknown user", status words (`views.status_words`, `views.py:65`), RFI numbers.
- Loud data quality: every estimated / missing / inconsistent date is counted and shown, never silently dropped; never a 0 or 0% that is really "unknown".
- Dates: Pacific (`backend.conditions.fields.PT`) for every day / week; ACC due dates as UTC calendar days (`inc3_log.calendar_date`).
- Frontend work uses the impeccable and taste skills (user rule) and the dataviz skill for charts.
- Tests: fast suite `poetry run pytest -n auto` green before each commit (neither `ENV_FILE` nor `PG_TEST_DB` set); timing tests on their own (`-m timing`, no `-n`); Postgres variants only of touched test files (`tests/test_store_contract.py` in Task 3b; the full Postgres suite once per release).
- **Postgres runs from a worktree (Round 2, as small-batch / retire 1b):** worktrees under `.claude/worktrees/` have no `.env.local` (gitignored) and agent Bash calls keep no exported variables, so without both variables the `pg_store` fixtures skip (`tests/conftest.py:117-126`: "PG_TEST_DB not set" / "Postgres store unavailable") and a run reports green with no Postgres test executed. This plan's own test database, created once as the app role (it has `CREATEDB`): `PGPASSWORD=<PG_PASSWORD of the main checkout's .env.local> createdb -h localhost -p <PG_PORT of that file> -U cadocmgr_app cadocmgr_test_dashboard` (skip if `psql -l` lists it; the name matches small-batch's `db.TEST_DB_PATTERN`). Every Postgres command ("PG run") is exactly: `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local PG_TEST_DB=cadocmgr_test_dashboard poetry run pytest tests/<file>.py -rs` (no `-n`; only one PG run at a time in this worktree). **Acceptance:** the `-rs` summary lists **0 skipped** Postgres-store tests (no "PG_TEST_DB not set" / "Postgres store unavailable" lines); otherwise the step fails, it is not green.
- Ship switched on (no flag, no dormant code): inside the one `release/next2` PR with instrumentation + the admin portal (topology item 3).
- Does not touch `backend/app_admin.py` or the admin portal page (owned by the admin-portal / instrumentation plans; the dashboard is a per-project page on the RFI side, answering admin-portal Q6's default).

## Review Focus

1. A view with a broken filter / base filter (skipped with a warning in the table): the dashboard must show the same rows and the same warning, not 500. -> Task 3 `test_dashboard_members_broken_filter_warns_like_table`.
2. Disconnected, both cases: identity kept (numbers shown + warning) vs no `user_id` (response numbers `null` + warning, never 0%). -> Task 4 `test_summary_disconnected_identity_kept_keeps_numbers`, `test_summary_no_identity_nulls_response_numbers`.
3. Midnight Pacific between two requests with an unchanged generation: aging / overdue must move (today is computed per request, never cached), and a view with a relative-date filter must change membership like the table (facts key holds `_ctx_key`, memo context holds the PT date and catalogs). -> Task 4 `test_aging_moves_at_pacific_midnight`, `test_view_scope_matches_table_after_midnight`.
8. A co-reviewer RFI NYA already answered, still open in ACC, past its due date: in "With NYA now" (the group count) but not overdue, not in aging; counted in "answered, waiting on others". Sent back to NYA (re-enters group 1): overdue again. -> Task 2 `test_answered_co_reviewer_not_overdue`, Task 1 `test_ball_with_nya_again_after_reentry`.
10. (Round 3) A project's first sync: every RFI already with NYA carries the insert stamp; a co-reviewer RFI NYA answered before it must be "answered, waiting on others" (not awaiting, not overdue) and aging counts from the received date. -> Task 1 `test_insert_stamp_is_not_an_entry`, Task 4 `test_first_sync_insert_stamp_not_awaiting`, Task 3b `test_insert_stamp_equals_first_seen_at`.
9. Scope / received rule being re-derived (`versions=None`): 200, same rows and warning as the table's All group, no memo. -> Task 4 `test_dashboard_scope_updating_fallback_no_memo`.
4. An RFI assigned to a role or company, or to a person not in the people table: label "Role name" / "Unknown user", never the id. -> Task 1 `test_assignee_labels_never_ids`.
5. A response edited after the fact (`updatedAt` later) or a deleted-then-restored RFI: only `createdAt` counts; a deleted RFI is out (live rows only). -> Task 1 `test_response_uses_created_at_not_updated_at`, Task 3 `test_dashboard_members_excludes_ignored_and_deleted`.
6. Cache leaks between users: another user's private view id is 404 even when its facts are cached; admin-only warnings never reach Staff. -> Task 4 `test_private_view_cache_hit_still_404_for_other_user`, `test_admin_warnings_not_served_to_staff_from_cache`.
7. Memory on B1 (94-99% daily peak): no payload is cached; facts are compact (`slots=True` dataclass). -> Task 4 `test_detail_request_leaves_cache_size_unchanged`.

---

## File Structure

- Create `backend/dashboard_metrics.py` — pure: `RfiFact`, `build_fact`, `business_days`, `week_start`, `nearest_rank`, `aging_bucket`, `summarize`. No I/O.
- Create `backend/dashboard.py` — `DashboardService` (reads through a `ViewService`), `Dimension`, `DASHBOARD_MEMOS`, `DASHBOARD_FACTS`, timing log.
- Modify `backend/views.py` — extract the per-RFI selection of `_build_group` (`views.py:1880-1891`) into `_select`; `received_source` (pure move of `_received`'s body); add `dashboard_members`.
- Modify (Task 3b, hot) `backend/store.py`, `backend/pg_store.py`, `tests/fakes.py`, `tests/test_store_contract.py` — `rfi_received`.
- Create `backend/app_dashboard.py` — the route; registered from `app._add_routes` (`app.py:700`) like `add_field_routes`.
- Create `backend/nya_ball.py` (Task 1) — pure, the shared ball / overdue helpers (`STAMP_TOLERANCE`, `observed_entry`, `with_nya_since`, `ball_state`, `is_overdue`, `due_day`; topology item 6; people-directory imports them). Test `tests/test_nya_ball.py`.
- (No `backend/errors.py` change: `LegacyMode` is not built, consistency pass.) Modify `backend/projects.py` (Task 4) — runtime `dashboard` (optional field, default None, so `tests/test_app.py:2229,2332-2333` positional constructions keep working).
- Modify `backend/rfi_columns.py` — shared `people_ids(value)` (from `snapshot_cli._people`; alias kept).
- Modify `backend/app.py:220` — `ExportAuditBody.kind` gains `"dashboard"`.
- Modify `tests/test_app.py` — `PROTECTED` row for the route (`tests/test_app.py:265-271` requires every declared `/api` route covered).
- Create `frontend/src/lib/dashboard.js` — words, formatting, URL params, `buildDashboardSheets`.
- Create `frontend/src/pages/DashboardPage.jsx`, `frontend/src/components/dashboard/{KpiTiles,SeriesLines,AgingBars,AssigneeTable,DataQuality,RfiListSheet}.jsx`.
- Modify `frontend/src/App.jsx:33-34` (`PAGES`), `frontend/src/components/ProjectSwitcher.jsx` (Dashboard button), `frontend/src/pages/MainPage.jsx` (pass `onOpenDashboard` with the open view id).
- Tests: `tests/test_nya_ball.py`, `tests/test_dashboard_metrics.py`, `tests/test_dashboard.py`, `tests/test_app_dashboard.py`, `frontend/src/lib/__tests__/dashboard.test.js`, `frontend/src/pages/__tests__/DashboardPage.test.jsx`.

---

### Task 1: Per-RFI facts (pure)

**Files:**
- Create: `backend/nya_ball.py` (pure; imports only `inc3_log` and `datetime`; the only definition of the ball / overdue / due-day rules, converge r1)
- Create: `backend/dashboard_metrics.py` (imports the `nya_ball` helpers, never redefines them)
- Test: `tests/test_nya_ball.py`, `tests/test_dashboard_metrics.py`

**Interfaces:**
- Consumes: `inc3_log.first_response_at`, `inc3_log.calendar_date`, `inc3_log.engineer_initials`, `inc3_log.plain_text`, `rfi_columns.parse_ts`, `conditions.fields.PT`. `dashboard_metrics` must not import `views`: status words come in via a `status_label` argument.
- Produces:
  - `@dataclass(frozen=True, slots=True) class RfiFact: rfi_id: str; number: str; title: str; status: str; group: int; received_at: datetime | None; received_reason: str | None; responded_at: datetime | None; early_response: bool; ball_with_nya: bool; nya_role: str | None; waiting_since: datetime | None; waiting_since_estimated: bool; last_nya_response_at: datetime | None; due_day: date | None; assignees: tuple[str, ...]; responder_initials: str; earlier_account_response: bool` plus properties `received_day`, `responded_day` (PT dates), `business_days`, `calendar_days`, `with_nya_now`, `state`.
  - `RECEIVED_REASONS = ("history_unread", "legacy_rule", "rule_not_in_history")`
  - `build_fact(data: dict, *, received_at: datetime | None, received_reason: str | None, view_group: int, became_candidate_at: datetime | None, first_seen_at: datetime, conditions_since: datetime | None = None, user_id: str | None, people: dict[str, str], earlier_accounts: frozenset[str] = frozenset()) -> RfiFact` (`earlier_accounts` = the project's NYA accounts other than `user_id`; sets `earlier_account_response`; `first_seen_at` / `conditions_since` feed `observed_entry`, Round 3)
  - In `backend/nya_ball.py` (converge r1; `dashboard_metrics` imports them):
    - `STAMP_TOLERANCE = timedelta(seconds=1)`; `observed_entry(stamp: datetime | None, first_seen_at: datetime, conditions_since: datetime | None) -> datetime | None` (Round 3, Spec `entry_at`: None for no stamp, an insert stamp `<= first_seen_at + STAMP_TOLERANCE`, or a stamp before `conditions_since`)
    - (converge r2) `INSERT_SETTLE_GAP = timedelta(hours=14)`; `waiting_since_estimated(stamp, first_seen_at, conditions_since, received_at) -> bool` (Spec row: True only for a legacy-era stamp, or an insert stamp whose `received_at` is None or earlier than `first_seen_at - INSERT_SETTLE_GAP`; False for no stamp or an observed entry). `RfiFact.waiting_since_estimated = with_nya_now and waiting_since_estimated(...)`.
    - `with_nya_since(entry_at: datetime | None, received_at: datetime | None) -> datetime | None` (the later of the two, None-safe; the only definition, used by `ball_with_nya` and `waiting_since`; called with `observed_entry(...)`, never the raw stamp)
    - `ball_state(data: dict, *, received_at: datetime | None, became_candidate_at: datetime | None, first_seen_at: datetime, conditions_since: datetime | None, user_id: str | None) -> Literal["awaiting", "answered_waiting"]` for a group-1 RFI: `"awaiting"` when `user_id` is None or there is no NYA response (`inc3_log.first_response_at(data, since, user_id)`) at/after `since = with_nya_since(observed_entry(became_candidate_at, first_seen_at, conditions_since), received_at)`; else `"answered_waiting"`. `RfiFact.ball_with_nya = view_group == 1 and ball_state(...) == "awaiting"`.
    - `is_overdue(state: str, due_day: date | None, today: date) -> bool` = `state == "awaiting" and due_day is not None and due_day < today` (due today is not overdue). The Spec's `overdue` calls it.
    - (converge r3) `back_with_nya_since(data: dict, *, view_group: int, became: datetime | None, first_seen: datetime, conditions_since: datetime | None, user_id: str | None) -> datetime | None` — the table's "Back with NYA" rule (internal-columns Task 4 built it as `inc3_log.back_with_nya_since` with `became > first_seen`), moved here so it shares `observed_entry`: `e = observed_entry(became, first_seen, conditions_since)`; returns `e` when `view_group == 1`, `e` is not None, `user_id` is set, NYA has at least one response and NYA's **latest** response was created before `e`; else None. So a legacy-era stamp (`< conditions_since`) or an insert stamp is never "back", exactly as the dashboard never treats it as an entry. Flagged implies `ball_state(...) == "awaiting"` (latest < e <= `with_nya_since`). (converge r4.2) Task 1 only **adds** `nya_ball.back_with_nya_since` and its new test `test_back_with_nya_since_shares_observed_entry` in `tests/test_nya_ball.py`; it leaves `inc3_log.back_with_nya_since`, its caller `views._row` and its test `test_back_with_nya_since_rules` (`tests/test_inc3_log.py`) untouched, so the Task 1, 2, 3 and 3b commits keep the table's "Back with NYA" marker working and the fast suite green (the switched call needs `ctx["conditions_since"]`, which exists only after Task 3b + 3c). Task 3c removes `inc3_log.back_with_nya_since` (nya_ball imports inc3_log, so no wrapper the other way), switches `views._row`, and deletes `test_back_with_nya_since_rules` (its cases are already in the nya_ball test below).
    - `due_day(data: dict) -> date | None` = `inc3_log.calendar_date(data.get("dueDate"))`: the **UTC calendar day** of ACC's date-only value (as the UI shows), never a Pacific conversion (`2026-12-10T00:00:00Z` is Dec 10, not Dec 9). `RfiFact.due_day` comes from it.
  - `rfi_columns.people_ids(value) -> set[str]` (moved from `snapshot_cli._people`; `snapshot_cli._people = people_ids`).
  - `business_days(start: date, end: date) -> int`
  - `assignee_labels(assigned, people: dict[str, str], *, user_id: str | None) -> tuple[str, ...]` (the connected account -> "NYA (assignee)")

- [ ] **Step 1a (converge r1): Write the failing tests** (`tests/test_nya_ball.py`):

```python
def test_due_day_is_utc_calendar_day_not_pacific():
    assert due_day({"dueDate": "2026-12-10T00:00:00.000Z"}) == date(2026, 12, 10)  # PT would be Dec 9
    assert due_day({"dueDate": "2026-12-10"}) == date(2026, 12, 10)
    assert due_day({}) is None and due_day({"dueDate": "garbage"}) is None

def test_is_overdue_only_awaiting_and_strictly_before_today():
    t = date(2026, 12, 10)
    assert is_overdue("awaiting", date(2026, 12, 9), t)
    assert not is_overdue("awaiting", t, t)                     # due today
    assert not is_overdue("answered_waiting", date(2026, 12, 1), t)
    assert not is_overdue("awaiting", None, t)

def test_back_with_nya_since_shares_observed_entry():
    # converge r3. internal-columns' cases kept (group 1 re-entry after NYA's latest response -> e;
    # became == first_seen -> None; no NYA response -> None; latest NYA response after e -> None;
    # another user's response ignored; group 2/3 -> None) plus: legacy-era stamp
    # first_seen < S < conditions_since, received R < answered T < S -> None (dashboard: answered,
    # waiting); insert stamp within STAMP_TOLERANCE -> None; S >= conditions_since -> S;
    # conditions_since None -> S (only the insert rule applies)

def test_observed_entry_rules():
    # None stamp -> None; stamp <= first_seen + 1 s -> None; stamp before conditions_since -> None;
    # stamp > first_seen + 1 s and >= conditions_since -> stamp

def test_with_nya_since_later_of_two_none_safe(): ...

def test_ball_state_awaiting_vs_answered_waiting():
    # NYA response after the entry -> "answered_waiting"; only before it (or none) -> "awaiting";
    # user_id None -> "awaiting"; insert stamp (== first_seen_at) ignored, received_at used
```

- [ ] **Step 1: Write the failing tests** (`tests/test_dashboard_metrics.py`), using `tests.fixtures.make_rfi`, `NYA_USER_ID`, `OTHER_USER_ID`:

```python
def test_business_days_counts_weekdays_after_start():
    assert business_days(date(2026, 12, 4), date(2026, 12, 4)) == 0   # same day
    assert business_days(date(2026, 12, 4), date(2026, 12, 7)) == 1   # Fri -> Mon
    assert business_days(date(2026, 12, 5), date(2026, 12, 7)) == 1   # Sat -> Mon
    assert business_days(date(2026, 12, 1), date(2026, 12, 15)) == 10

def test_fact_responded_first_nya_response_at_or_after_received():
    # responses: OTHER at day 2, NYA at day 1 (before received), NYA at day 3, NYA at day 5,
    # plus one NYA response with createdAt "garbage" (dropped, no raise)
    f = build_fact(rfi, received_at=day(2), received_reason=None, view_group=2,
                   user_id=NYA_USER_ID, people={})
    assert f.responded_at == day(3) and f.state == "responded" and not f.early_response

def test_fact_early_response_only_before_received():
    f = build_fact(rfi_nya_response_day1, received_at=day(2), ...)
    assert f.responded_at is None and f.early_response and f.state == "awaiting"  # view_group 1

def test_fact_state_moved_on_for_groups_2_and_3(): ...  # view_group 2 and 3, no NYA response

def test_fact_no_user_id_never_responded(): ...  # user_id None -> responded_at None, early_response False

def test_answered_in_group_1_is_not_ball_with_nya():
    # co-reviewer NYA, received day 1, became_candidate_at day 1, NYA answered day 3, status open (group 1)
    assert f.with_nya_now and not f.ball_with_nya and f.nya_role == "co_reviewer"
    assert f.waiting_since is None and f.last_nya_response_at == day(3)

def test_ball_with_nya_again_after_reentry():
    # NYA answered day 3; RFI re-entered group 1 on day 6 (became_candidate_at day 6), no answer since
    assert f.ball_with_nya and f.waiting_since == day(6) and f.responded_at == day(3)

def test_ball_with_nya_falls_back_to_received_at():
    # became_candidate_at None, received day 2, no NYA response -> ball_with_nya, waiting_since day 2

def test_ball_with_nya_uses_later_of_stamp_and_received():
    # Round 2 (first_seen_at day 0, so the stamps below are observed entries). Legacy stamp day 1, received day 4, NYA answered day 2
    # (before received: early), group 1 -> with_nya_since day 4, ball_with_nya True,
    # waiting_since day 4, state "awaiting" (both say awaiting; never awaiting + answered-waiting)
    # stamp day 6, received day 4, NYA answered day 5 -> ball True, waiting_since day 6
    # stamp None -> received; received None -> stamp; both None -> waiting_since None

def test_insert_stamp_is_not_an_entry():
    # Round 3 (a). First sync inserts a group-1 co-reviewer RFI: first_seen_at == became_candidate_at
    # == day 30 (onboarding); received day 2, NYA answered day 5, still open, due day 10:
    assert observed_entry(day(30), day(30), None) is None
    f = build_fact(rfi, received_at=day(2), view_group=1, became_candidate_at=day(30),
                   first_seen_at=day(30), user_id=NYA_USER_ID, ...)
    assert not f.ball_with_nya and f.with_nya_now          # answered, waiting on others
    assert f.waiting_since is None and f.waiting_since_estimated
    # same RFI without a NYA answer: awaiting, waiting_since == day(2) (aging from received)
    # stamp 0.5 s after first_seen_at (fake clock jitter) -> still an insert stamp

def test_new_rfi_inserted_with_nya_not_estimated():
    # converge r2. A new RFI after onboarding: received_at = R, first_seen_at == stamp == R + 10 min,
    # group 1, no NYA answer -> entry_at None, waiting_since == R, waiting_since_estimated False.
    # Same with first_seen_at = R + 13 h (overnight) -> False; R + 15 h -> True; received_at None -> True.
    # nya_ball.waiting_since_estimated pinned directly too (legacy stamp < conditions_since -> True;
    # observed entry -> False; no stamp -> False)

def test_legacy_stamp_before_conditions_mode_is_not_an_entry():
    # Round 3 (b). Legacy scope-entry stamp day 20 (> first_seen day 1, after receipt day 2 and
    # NYA's answer day 5), conditions_since day 25 -> entry_at None, answered-waiting, estimated
    # conditions_since None -> the stamp counts (only the insert rule applies; documented)

def test_reentry_after_first_storage_still_counts():
    # Round 3. first_seen day 1, received day 2, answered day 3, re-entry stamp day 6 >= conditions_since
    # -> ball_with_nya True, waiting_since day 6, not estimated (test_ball_with_nya_again_after_reentry kept)

def test_early_response_state_and_ball_agree():
    # only an early response (before received), group 1 -> state "awaiting" and ball_with_nya True

def test_earlier_account_response_flag():
    # response createdBy OLD_ACCOUNT, earlier_accounts={OLD_ACCOUNT} -> earlier_account_response True,
    # responded_at None (the column's rule: current account only); earlier_accounts empty -> False

def test_no_user_id_every_with_nya_now_fact_is_awaiting():
    # user_id None, group 1 -> ball_with_nya True, nya_role None

def test_nya_role_from_assignee_and_co_reviewer_ids():
    # NYA in assignedTo -> "assignee"; in coReviewers -> "co_reviewer"; both -> "both"; neither -> None
    # the connected account's assignee label is "NYA (assignee)"

def test_days_use_pacific_dates():
    # received 2026-12-05T07:30Z = Dec 4 23:30 PT; responded 2026-12-07T17:00Z = Dec 7 PT
    assert f.received_day == date(2026, 12, 4) and f.business_days == 1 and f.calendar_days == 3

def test_due_day_is_utc_calendar_day():
    assert build_fact(make_rfi(dueDate="2026-12-10T00:00:00.000Z"), ...).due_day == date(2026, 12, 10)

def test_assignee_labels_never_ids():
    assigned = [{"id": NYA_USER_ID, "type": "user"}, {"id": "R1", "type": "role", "name": "Architect"},
                {"id": "C1", "type": "company"}, {"id": "NOPE", "type": "user"}]
    assert assignee_labels(assigned, {NYA_USER_ID: "NYA Engineer"}, user_id=NYA_USER_ID) == (
        "NYA (assignee)", "Architect", "Company", "Unknown user")

def test_response_uses_created_at_not_updated_at(): ...  # createdAt day 1 (< received), updatedAt day 4 -> not responded

def test_responder_initials_from_first_response_tag():
    # NYA response text "<p>[JB w/ DPOR SN, 10/09/2025] Use detail 4</p>" -> "JB"; no tag -> ""

def test_fact_is_slotted():  # memory: no __dict__ per fact
    assert not hasattr(build_fact(make_rfi(), ...), "__dict__")
```

- [ ] **Step 2: Run** `poetry run pytest tests/test_nya_ball.py tests/test_dashboard_metrics.py -v` — Expected: FAIL (`ModuleNotFoundError: backend.nya_ball` / `backend.dashboard_metrics`).

- [ ] **Step 3: Implement** the interfaces above. `responded_at` and `waiting_since` reuse `inc3_log._responses` order (sorted by `createdAt`); expose it as `inc3_log.nya_responses(data, user_id)` (add a public alias, keep `_responses`). `number` = `customIdentifier` as stored (never `rfi_number`'s stripped form: the app shows "05887"); missing -> "No number" (never the id).

- [ ] **Step 4: Run** the same command — Expected: PASS.

- [ ] **Step 5: Commit** (converge r4.2: `backend/inc3_log.py` is staged only for the `nya_responses` public alias; `back_with_nya_since` stays there until Task 3c; before committing, `grep -n "def back_with_nya_since" backend/inc3_log.py` still finds it and `poetry run pytest -n auto` is green) `git add backend/nya_ball.py tests/test_nya_ball.py backend/dashboard_metrics.py backend/inc3_log.py backend/rfi_columns.py backend/snapshot_cli.py tests/test_dashboard_metrics.py && git commit -m "feat(dashboard): per-RFI response facts"`

**What can go wrong:**
- Mixing UTC and PT days (an evening response lands on the next UTC day): every day goes through one `_pt_day(dt)` helper; `test_days_use_pacific_dates` pins it.
- Diverging from the table's "Responded by NYA" column: `build_fact` calls `inc3_log.first_response_at` itself, never a copy.

---

### Task 2: Aggregation (pure)

**Files:**
- Modify: `backend/dashboard_metrics.py`
- Test: `tests/test_dashboard_metrics.py`

**Interfaces:**
- Consumes: `RfiFact` (Task 1).
- Produces:
  - `WEEK_CHOICES = (13, 26, 52, 104)`; `AGING_BUCKETS = (("0-2", 0, 2), ("3-5", 3, 5), ("6-10", 6, 10), ("11-20", 11, 20), ("21+", 21, None))`; `LIST_CAP = 50`; `SETTLE_BUSINESS_DAYS = 5`; `DUE_SOON_BUSINESS_DAYS = 5`
  - `add_business_days(d: date, n: int) -> date` (for the due-soon horizon)
  - `week_start(d: date) -> date` (the Monday)
  - `nearest_rank(values: list[int], p: float) -> int | None`
  - `aging_bucket(days: int | None) -> str` (`"unknown"` for None)
  - `summarize(facts: Sequence[RfiFact], *, today: date, weeks: int, dimensions: list["Dimension"], detail: bool, can_see_people: bool, attributable: bool, status_label: Callable[[str], str], project_with_nya_now: int, engineers: dict[str, tuple[str, ...]] | None = None, engineer_column: dict | None = None, engineer_labels: dict[str, dict] | None = None) -> dict` — the payload body of the Spec's "Metrics" section (keys: `window`, `responseTime`, `series`, `now` (incl. `projectWithNyaNow`, Round 3), `open`, `byAssignee`, `byInitials` and `byEngineer` (only when `can_see_people`; `byEngineer` `{column: null, reason: "no_person_column"}` when `engineer_column` is None), `dataQuality` (incl. `waitingSinceEstimated`), `rfis` when `detail`). `attributable=False` (no `user_id`, or any fact with `earlier_account_response`: the caller computes it, Spec "Earlier ACC account") nulls the response numbers; `dataQuality.earlierAccount` always lists the `earlier_account_response` facts.
  - `@dataclass(frozen=True) class Dimension: key: str; label: str; values: Callable[[RfiFact], tuple[str, ...]]`; `ACC_ASSIGNEE = Dimension("acc_assignee", "Who holds it in ACC", lambda f: f.assignees or ("Unassigned",))` (payload key stays `byAssignee`); `RESPONDER_INITIALS = Dimension("responder_initials", "Response initials", lambda f: (f.responder_initials or "No initials in the response",))`.
  - `list_of(numbers: list[str]) -> {"count", "numbers", "more"}` (cap `LIST_CAP`).

- [ ] **Step 1: Write the failing tests:**

```python
def test_nearest_rank():
    assert nearest_rank([], 0.5) is None
    assert nearest_rank([4], 0.9) == 4
    assert nearest_rank([1, 2, 3, 4], 0.5) == 2 and nearest_rank(list(range(1, 11)), 0.9) == 9

def test_week_start_monday():
    assert week_start(date(2026, 12, 6)) == date(2026, 11, 30)   # Sunday -> Monday before

def test_series_weekly_keeps_empty_points():
    out = summarize([], today=date(2026, 12, 5), weeks=13, ...)["series"]
    assert out["unit"] == "week" and len(out["points"]) == 13
    assert all(p["received"] == 0 and p["medianDays"] is None for p in out["points"])
    assert out["points"][0]["start"] == "2026-09-07" and out["points"][-1]["start"] == "2026-11-30"
    assert out["points"][-1]["partial"] and not out["points"][0]["partial"]

def test_series_monthly_above_52_weeks():
    out = summarize(facts, today=date(2026, 12, 5), weeks=104, ...)["series"]
    assert out["unit"] == "month" and out["points"][-1]["start"] == "2026-12-01"
    # a month's median is computed from its responses, not from weekly medians

def test_cohort_split_and_answered_rate():
    # in window: 2 answered, 1 awaiting (settled), 1 moved on, 1 received 2 business days ago (too recent)
    w = summarize(facts, ...)["window"]
    assert (w["received"], w["answered"], w["awaiting"], w["movedOn"], w["tooRecent"]) == (5, 2, 2, 1, 1)
    assert w["answeredRate"] == pytest.approx(2 / 3)   # answered / (answered + settled awaiting)

def test_answered_rate_none_when_settled_cohort_empty(): ...

def test_not_attributable_nulls_response_numbers():
    out = summarize(facts, ..., attributable=False)
    assert out["window"]["answeredRate"] is None and out["window"]["answered"] is None
    assert out["responseTime"]["medianDays"] is None and out["window"]["received"] == len(facts)
    assert all(p["answered"] is None for p in out["series"]["points"])

def test_aging_buckets_and_overdue_for_awaiting_nya_only():
    # ages 0, 2, 3, 21, unknown (all ball_with_nya); one due yesterday, one due today, one no due;
    # a group-2 fact overdue -> not counted
    now = summarize(...)["now"]
    assert now["aging"] == {"0-2": 2, "3-5": 1, "6-10": 0, "11-20": 0, "21+": 1, "unknown": 1}
    assert (now["overdue"], now["dueToday"], now["noDueDate"]) == (1, 1, 3)

def test_answered_co_reviewer_not_overdue():
    # group 1, nya_role co_reviewer, answered (ball_with_nya False), due 10 days ago
    now = summarize([fact], today=..., ...)["now"]
    assert now["withNyaNow"] == 1 and now["awaitingNya"] == 0 and now["overdue"] == 0
    assert now["answeredWaitingOnOthers"]["count"] == 1 and sum(now["aging"].values()) == 0
    assert now["oldestAgeDays"] is None

def test_due_soon_next_five_business_days():
    # today Fri 2026-12-04: due Mon 12-07 .. Fri 12-11 -> due soon; due 12-04 -> dueToday only;
    # due 12-14 -> neither; an answered-waiting fact due 12-07 -> not counted
    assert summarize(...)["now"]["dueSoon"] == 5

def test_by_role_over_awaiting():
    assert summarize(...)["now"]["byRole"] == {"assignee": 2, "coReviewer": 1, "both": 0, "unknown": 0}

def test_window_on_time_rate():
    # in window: 3 answered on/before due, 1 after, 1 without due date
    ot = summarize(facts, ...)["window"]["onTime"]
    assert ot == {"onTime": 3, "late": 1, "noDueDate": 1, "rate": pytest.approx(0.75)}
    assert summarize([], ...)["window"]["onTime"]["rate"] is None      # never 0%
    assert summarize(facts, ..., attributable=False)["window"]["onTime"] is None

def test_open_rows_uncapped_oldest_first():
    # 500 with-NYA-now facts -> 500 open rows, waitingSince ascending, unknown last

def test_by_assignee_counts_rfi_under_each_assignee_total_once():
    rows = summarize(..., dimensions=[ACC_ASSIGNEE])["byAssignee"]
    assert rows["rows"][0] == {"label": "Ann Lee", "awaitingNya": 1, "answeredWaitingOnOthers": 1,
                               "overdue": 1, "oldestAgeDays": 21,
                               "rfis": {"count": 2, "numbers": ["05001", "05002"], "more": 0}}
    assert rows["total"]["awaitingNya"] == 1  # an RFI assigned to Ann and Bob counted once

def test_by_assignee_rfi_list_capped_with_500_open():
    r = summarize(five_hundred_open_to_ann, ...)["byAssignee"]["rows"][0]["rfis"]
    assert r["count"] == 500 and len(r["numbers"]) == 50 and r["more"] == 450

def test_by_initials_only_when_allowed():
    assert "byInitials" not in summarize(facts, ..., can_see_people=False)
    assert "byEngineer" not in summarize(facts, ..., can_see_people=False)
    assert all("initials" not in r and "engineers" not in r
               for r in summarize(facts, ..., detail=True, can_see_people=False)["rfis"])

def test_by_engineer_open_workload():
    # Round 3. awaiting facts: A (cell [AG, AZ], overdue), B ([AG]), C (no value); an answered-waiting
    # fact with [AZ] (not workload); labels {AG: active, AZ: inactive}, an unknown id in one cell
    e = summarize(facts, ..., can_see_people=True, engineer_column={"id": "c1", "name": "Engr"},
                  engineers={...}, engineer_labels={...})["byEngineer"]
    ag = next(r for r in e["rows"] if r["initials"] == "AG")
    assert (ag["awaitingNya"], ag["lead"], ag["overdue"]) == (2, 2, 1)
    az = next(r for r in e["rows"] if r["initials"] == "AZ")
    assert az["awaitingNya"] == 1 and az["lead"] == 0 and az["label"].endswith("(inactive)")
    assert e["unassigned"]["awaitingNya"] == 1 and e["total"]["awaitingNya"] == 3   # each RFI once
    assert any(r["label"] == "Unknown person" for r in e["rows"])                    # never the id
    assert summarize(facts, ..., can_see_people=True, engineer_column=None)["byEngineer"] ==         {"column": None, "reason": "no_person_column"}

def test_project_with_nya_now_passed_through():
    # Round 3. view-scope facts (3 with NYA now) and project_with_nya_now=43 ->
    # now["withNyaNow"] == 3 and now["projectWithNyaNow"] == 43

def test_waiting_since_estimated_counted():
    # Round 3. 2 with-NYA-now facts with waiting_since_estimated -> dataQuality.waitingSinceEstimated count 2

def test_earlier_account_listed_in_data_quality():
    # 2 facts with earlier_account_response -> dataQuality.earlierAccount count 2 (numbers listed);
    # with attributable=False answeredRate / medianDays / onTime None, received counted

def test_data_quality_reasons_counted_separately_and_capped():
    # 60 history_unread, 2 legacy_rule, 1 rule_not_in_history
    dq = summarize(facts, ...)["dataQuality"]
    assert dq["historyUnread"] == {"count": 60, "numbers": [...50], "more": 10}
    assert dq["legacyRule"]["count"] == 2 and dq["ruleNotInHistory"]["count"] == 1

def test_detail_rows_have_words_not_codes():
    r = summarize(..., detail=True, status_label=status_words)["rfis"][0]
    assert r["status"] == "Open" and r["group"] == "With NYA now" and "rfiId" not in r
```

- [ ] **Step 2: Run** `poetry run pytest tests/test_dashboard_metrics.py -v` — Expected: new tests FAIL (`summarize` not defined).
- [ ] **Step 3: Implement.** Group words from one map `GROUP_WORDS = {1: "With NYA now", 2: "Open, with others", 3: "Closed"}` (same words as `frontend/src/lib/viewGroups.js`; comment pointing there). Reason words: `history_unread` "Received date estimated: NYA's history for it not read yet", `legacy_rule` "Received date from the earlier received rule (history shows no receipt under the current rule)", `rule_not_in_history` "Received date is the rule's fallback date, usually the RFI's opened or created date (history shows no receipt under the current rule)"; answered-waiting line "Answered by NYA, still open in ACC (waiting on others)"; `earlierAccount` "Answered through an ACC account that is no longer connected (not counted)". Sort holder rows by `awaitingNya` desc, then `answeredWaitingOnOthers` desc, then label; lists oldest `waiting_since` first. Every ratio through `_ratio(a, b) -> float | None` (no `ZeroDivisionError`).
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "feat(dashboard): cohort, series, aging, assignee and data-quality aggregation"` (both files).

**What can go wrong:**
- Off-by-one window: the first week start = `week_start(today) - 7*(weeks-1)` days; `test_series_weekly_keeps_empty_points` pins both ends.
- `tooRecent` vs the window edge: "settled" = `business_days(received_day, today) >= SETTLE_BUSINESS_DAYS`; pinned by `test_cohort_split_and_answered_rate`.

---

### Task 3: View membership from the store (ViewService seam + selection refactor)

**Files:**
- Modify: `backend/views.py:1843-1915` (`_build_group`), `views.py:1441-1449` (`received_source`), `views.py:1926-1953` (`_row_memo`'s context -> `memo_context`), add `dashboard_members` after `get_view_rows` (`views.py:1824`); `backend/errors.py` (add `LegacyMode`).
- Test: `tests/test_dashboard.py` (memory store; reuse helpers `seed`, `migrate`, `svc` from `tests/test_views_conditions.py:66-110`).

**Interfaces:**
- Produces:
  - `ViewService._select(self, rfi: StoredRfi, plan: _ViewPlan, decisions: dict, saved: list[str], terms: list[str]) -> tuple[str, dict] | None` — the body of today's `for i in todo:` loop (filter -> `_place` -> saved query -> terms); `_build_group` calls it (behaviour unchanged).
  - `ViewService.received_source(data, extra, spec) -> tuple[datetime | None, str | None]` (staticmethod; `_received` = `received_source(...)[0]`, `shown_received` unchanged). Branches exactly `_received`'s (Spec `received_reason` row): hash current -> `received_value(data, v2, defn)`: v2 set -> (v2, None); else a definition fallback readable -> (it, `rule_not_in_history`); else `received_fallback(data, receivedAt)`: a v1 date -> (it, `legacy_rule`), else opened / created -> (it, `rule_not_in_history`), else (None, None); hash differs or `spec` None -> (`received_fallback(...)`, `history_unread`) (None, None when it gives nothing). To tell "definition fallback" from "v2" without a second parse, `received_source` checks `v2 is not None` first, then calls `received_value(data, None, defn)`.
  - `ViewService.stale_warning(self, sync: dict) -> str | None` (Round 2) — `WARN_STALE` when `sync["lastIncrementalSuccessAt"]` is None or older than `STALE_INCREMENTAL_SECONDS` (the exact test of `_sync_warnings`, `views.py:1554-1556`, moved out; `_sync_warnings` calls it, behaviour unchanged).
  - `ViewService.memo_context(self, gen, ctx, cctx, *, dated: bool = True) -> tuple` — the exact context tuple `_row_memo` builds today (`split_generation(gen)[1]`, catalog source, `cctx.now_pt` PT date, `ctx["catalog"]`, `cctx.catalog`); `dated=False` puts None in the date slot (dashboard project scope only); `_row_memo` calls it with the default (pure move, behaviour unchanged).
  - `@dataclass class DashboardInput: rows: list[StoredRfi]; versions: dict[str, str] | None; decisions: dict; plan: _ViewPlan | None; saved: list[str]; ctx: dict; cctx: ConditionContext; warnings: list[str]; view: dict | None; gen: str; group_counts: dict[int, int]` (Round 3: the project-wide counts `_group_rows` already returns, for `projectWithNyaNow`)
  - `ViewService.dashboard_view(self, view_id: str | None, user) -> dict | None` — `_own_view` only (NotFound for unknown / another user's private view); cheap, called before any cache lookup.
  - `ViewService.dashboard_members(self, view: dict | None, user, gen: str) -> DashboardInput` — (converge r3) never reads the generation itself: uses the `gen` the caller read **before** `dashboard_view` (as `get_view_rows` reads `gen` before `_own_view`, `views.py:1836-1838`), for `_cached_ctx`, `_group_rows` and `DashboardInput.gen`; reads the project row (consistency pass 2026-12-05: no `LegacyMode` / mode check; every project is in conditions mode after retire C2), uses `_cached_ctx(gen, ("conditions", True), ...)`, `_group_rows(cctx, user, "all", project, gen)` (rows + versions); with a view: `_plan`, decisions, saved query. It does **not** select: the per-RFI `_select` runs in the dashboard memo loop (Task 4) only for memo misses. Warnings = `_base_warnings(ctx)` + plan + scope warnings.

- [ ] **Step 0:** re-verify every `views.py` line cited in this plan against the latest `release/next2` (topology item 2: retire-legacy A2-D1, internal-columns Task 4, instrumentation Task 2 and admin-portal Task 2 have edited `views.py` before this task). Run `poetry run pytest tests/test_views_groups_perf.py -m timing` and keep the numbers (before the `_select` move).
- [ ] **Step 1: Write the failing tests:**

```python
def test_dashboard_members_project_equals_all_group(store):
    v = svc(store); out = v.dashboard_members(None, ALICE, v._generation())
    rows = svc(store).get_view_rows("inc-3", ALICE, group="all")
    assert len(out.rows) == rows["groupCounts"]["all"]

def test_dashboard_members_group_counts_project_wide(store):
    # Round 3. view inc-3 lists fewer group-1 RFIs than the project: out.group_counts[1] ==
    # get_view_rows("inc-3", ALICE)["groupCounts"]["with_nya"] (the table tab), in both scopes

def test_dashboard_members_excludes_ignored_and_deleted(store): ...  # void, draft, history-inaccessible, deleted

def test_dashboard_members_broken_filter_warns_like_table(store):
    # store a view filter that does not compile -> WARN_FILTER_SKIPPED in both, same rows

def test_dashboard_view_other_private_view_not_found(store): ...  # NotFound from dashboard_view

# (consistency pass: test_dashboard_members_legacy_mode_refused not built; no legacy mode)

def test_received_source_reasons(store):
    # DEFAULT_RECEIVED spec (fallback openedAt, createdAt):
    #   hash current + v2 -> (v2, None)
    #   hash current, no v2, openedAt set, v1 receivedAt set -> (openedAt, "rule_not_in_history")  # v1 NOT used
    #   hash current, no v2, no openedAt, createdAt set -> (createdAt, "rule_not_in_history")
    #   hash differs, v1 set -> (v1, "history_unread"); hash differs, no v1 -> (openedAt, "history_unread")
    # definition with "fallback": [] (custom rule):
    #   hash current, no v2, v1 set -> (v1, "legacy_rule"); no v1 -> (openedAt, "rule_not_in_history")
    # nothing readable anywhere -> (None, None)
    # and _received returns exactly received_source(...)[0] in each case

def test_stale_warning_is_sync_warnings_rule(store, clock):
    # last incremental success 31 min ago -> stale_warning == WARN_STALE and get_view_rows' warnings
    # hold it; 5 min ago -> None and no WARN_STALE in the table; never synced -> WARN_STALE

def test_memo_context_is_row_memo_context(store):
    # _row_memo's ROW_MEMOS context == svc.memo_context(gen, ctx, cctx) (pure move)

def test_build_group_unchanged_after_select_refactor(store):
    # run the existing suites: tests/test_views_conditions.py tests/test_views_incremental.py
```

- [ ] **Step 2: Run** `poetry run pytest tests/test_dashboard.py -v` — Expected: FAIL (`dashboard_members` missing).
- [ ] **Step 3: Implement** `_select`, `received_source` and `stale_warning` (moves, don't rewrite), `dashboard_view`, `dashboard_members`.
- [ ] **Step 4: Run** `poetry run pytest tests/test_dashboard.py tests/test_views_conditions.py tests/test_views_incremental.py tests/test_views_cache.py tests/test_view_groups.py -n auto` — Expected: PASS (memory store only; no Postgres variant). Then `poetry run pytest tests/test_views_groups_perf.py -m timing` alone: within the Step 0 numbers (no regression from the move).
- [ ] **Step 5: Commit** `git commit -m "refactor(views): share per-RFI selection and received source; dashboard membership read"`

**What can go wrong:**
- The refactor changes table results: `_select` / `received_source` are pure moves; the existing view suites and the perf timing are the proof (before and after).
- `dashboard_members` evicting table caches: it never calls `_group_result` / `GROUP_CACHE` / `ROW_MEMOS`; Task 4 asserts `GROUP_CACHE` and `ROW_MEMOS` sizes unchanged.
- A mutated shared row: snapshot rows are shared and never mutated (`_Snapshot` docstring, `views.py:176`); `build_fact` only reads `data`.

---

### Task 3b: Narrow received-dates read **[HOT: store.py, pg_store.py, fakes.py, test_store_contract.py]**

Runs on `release/next2` after admin-portal Task 3 (migration 20) merged, before people-directory (topology item 1). Includes `Store.conditions_since` (consistency pass: this plan owns it; people-directory Task 9b consumes it).

**Files:** `backend/store.py` (protocol), `backend/pg_store.py`, `tests/fakes.py` (methods + `_GENERATION_NEUTRAL`), `tests/test_store_contract.py`.

**Interfaces:** `Store.rfi_received(project_id, ids) -> dict[str, dict]` with keys `receivedAt`, `receivedAtV2`, `receivedDefHash` only (`SELECT rfi_id, received_at, received_at_v2, received_def_hash FROM rfi_derived WHERE project_id = %s AND rfi_id = ANY(%s)`); `{}` for no ids. `Store.nya_seen_accounts(project_id) -> frozenset[str]` (Round 2): `SELECT DISTINCT nya_seen_account FROM rfi_derived WHERE project_id = %s AND nya_seen_account IS NOT NULL` (one small read per facts build, never per request on a facts hit). `Store.conditions_since(project_id) -> datetime | None` (Round 3): `SELECT max(at) FROM audit_log WHERE project_id = %s AND action = 'conditions_mode_set' AND detail->>'after' = 'conditions' AND detail->>'before' IS DISTINCT FROM 'conditions'` (served by `audit_log_project_at`; the fake reads its audit list). (converge r2: `Store.internal_values_stamp` moved to people-directory Task 9b, which may reuse internal-columns' own stamp read instead.) Read-only, no migration.

- [ ] **Step 1:** contract tests `test_rfi_received_matches_get_rfi_derived` (same three values as `get_rfi_derived` for the same ids), `test_rfi_received_empty_ids`, `test_rfi_received_other_project_not_returned`, `test_nya_seen_accounts_after_reconnect` (mark RFIs under identity A, change the identity's `user_id` to B, mark another -> `{A, B}`; other project's accounts not returned; no marks -> empty), `test_conditions_since_latest_switch_to_conditions` (none -> None; legacy -> shadow -> conditions -> legacy -> conditions: the second switch time; conditions -> conditions re-set not counted; other project's rows ignored), `test_insert_stamp_equals_first_seen_at` (Round 3: a conditions-mode upsert inserting a group-1 row sets `became_candidate_at == first_seen_at`; an update moving an existing row 2 -> 1 later sets a stamp `> first_seen_at + 1 s`; pins the rule `observed_entry` relies on, in both stores; if the fake differs, fix the fake, never the rule), `test_dashboard_reads_leave_view_generation` (converge r1: calling `rfi_received`, `nya_seen_accounts` and `conditions_since` leaves `view_generation(pid)` unchanged, rows and context parts, in both stores).
- [ ] **Step 2:** FAIL; **Step 3:** implement in both stores, and add `"rfi_received", "nya_seen_accounts", "conditions_since"` to `_GENERATION_NEUTRAL` in `tests/fakes.py` (`fakes.py:1913-1928`; without it `_bumps_generation` wraps them, every facts build moves the fake's generation and the Task 4 cache tests fail on the memory store only); **Step 4:** `poetry run pytest -n auto` PASS and the PG run of `tests/test_store_contract.py` (Global Constraints: `ENV_FILE=... PG_TEST_DB=cadocmgr_test_dashboard ... -rs`, no `-n`) PASS with 0 skipped Postgres-store tests.
- [ ] **Step 5: Commit** `git commit -m "feat(store): narrow reads for the dashboard (received dates, NYA accounts, conditions start)"`

---

### Task 3c: Table "Back with NYA" uses the shared entry rule (converge r3)

Runs after Task 3b (needs `Store.conditions_since`), before Task 4. Not a hot file (`views.py`, `inc3_log.py`, `snapshot_cli.py`).

**Files:**
- Modify: `backend/views.py` (`_base_context` adds `"conditions_since": self.store.conditions_since(self.project_id)`, one read per context build; `_row` calls `nya_ball.back_with_nya_since(data, view_group=rfi.view_group, became=rfi.became_candidate_at, first_seen=rfi.first_seen_at, conditions_since=ctx["conditions_since"], user_id=ctx["user_id"])` where internal-columns Task 4 called `inc3_log.back_with_nya_since`; the derived field `BACK_FIELD`, the `_earlierRound` overlay and the INC 3 export note read `_backWithNya` unchanged), `backend/inc3_log.py` (remove `back_with_nya_since`; converge r4.2: this is the only task that removes it, in the same commit as the `_row` switch), `tests/test_inc3_log.py` (converge r4.2: delete `test_back_with_nya_since_rules`; its cases live in `tests/test_nya_ball.py::test_back_with_nya_since_shares_observed_entry` since Task 1), `backend/snapshot_cli.py` (converge r4.1: add `"conditions_since"` to `READ_PREFIXES`, `snapshot_cli.py:858-860`; `MemoStore.__getattr__` refuses any callable not starting with a `READ_PREFIXES` entry, `:921-928`, and `take` / `gate` / `moves` / `reconcile-log` build `ViewService(memo, ...)`, `:1131-1133`, so without it every view-building snapshot command raises `RuntimeError("read-only snapshot store")` in `_base_context`. The name `Store.conditions_since` stays: people-directory Task 9b consumes it. Every other `_base_context` read (`get_acc_identity`, `get_config`, `get_locations`, `get_rfi_derived`) already starts with `get_`).
- Test: `tests/test_dashboard.py`, `tests/test_snapshot_cli.py`, plus the file holding internal-columns' `test_row_back_with_nya_marker_and_field`.

**Why the memo stays correct:** `conditions_since` changes only through `set_conditions_mode`, which updates the `projects` row in the same transaction (`pg_store.py:984-995`); `projects` is in the generation's context part (`pg_store.py:279-288`), so `_cached_ctx`, `ROW_MEMOS` (context part in its key) and `GROUP_CACHE` all rebuild. No extra key.

- [ ] **Step 0:** grep `release/next2` for `back_with_nya_since` / `_backWithNya` and re-verify the call site and test names internal-columns Task 4 shipped.
- [ ] **Step 1: Write the failing tests:** `test_back_with_nya_matches_dashboard_ball` (fixtures: insert-stamped group-1 RFI answered before the onboarding sync; legacy-era stamp `first_seen < S < conditions_since` with received `R < T < S`, answered at `T`; real re-entry `S >= conditions_since` after NYA's answer; real re-entry answered again after `S`): for each, `"_backWithNya" in row` (from `get_view_rows(..., group="with_nya")`) is True exactly when the dashboard fact has `state == "awaiting"`, `nya_ball.observed_entry(S, first_seen, conditions_since)` is set and NYA's latest response is before it; every flagged row's fact is awaiting; the legacy-stamp RFI is neither flagged nor awaiting (answered, waiting). Extend `test_row_back_with_nya_marker_and_field` with the legacy-stamp case (not flagged). `test_mode_switch_reflags_rows`: a later conditions-mode audit row plus a `set_conditions_mode` re-set moves the marker on the next `get_view_rows` (no stale memo). (converge r4.1) In `tests/test_snapshot_cli.py`: `test_take_reads_each_store_method_once` (both modes) gains `assert any(c[0] == "conditions_since" for c in log.calls)` (the new read goes through `MemoStore`, once, and passes the existing `startswith(snapshot_cli.READ_PREFIXES)` check); new `test_base_context_reads_are_snapshot_reads`: build a `ViewService` over `snapshot_cli.MemoStore(memory_store)` (conditions mode, a set `conditions_since`) and call `get_view_rows(..., group="with_nya")`: no `RuntimeError`, and every store name the call reads starts with `READ_PREFIXES`; new `test_snapshot_take_builds_after_conditions_since` runs `take` end to end on a conditions-mode fixture with a `conditions_mode_set` audit row and asserts the snapshot file is written (exit 0).
- [ ] **Step 2:** FAIL (the `MemoStore` tests fail with `read-only snapshot store` until `READ_PREFIXES` gains `"conditions_since"`); **Step 3:** implement (views.py, inc3_log.py, snapshot_cli.py `READ_PREFIXES`); **Step 4:** `poetry run pytest tests/test_dashboard.py tests/test_nya_ball.py tests/test_inc3_log.py tests/test_snapshot_cli.py -n auto` PASS, then the fast suite; (converge r4.2) `grep -rn "inc3_log.back_with_nya_since\|test_back_with_nya_since_rules" backend tests` finds nothing.
- [ ] **Step 5: Commit** `git add backend/views.py backend/inc3_log.py backend/snapshot_cli.py tests/test_dashboard.py tests/test_snapshot_cli.py tests/test_inc3_log.py <internal-columns test file> && git commit -m "fix(views): Back with NYA uses the dashboard's observed-entry rule"`

**What can go wrong:** internal-columns' release note says "an RFI already back with NYA when the project was first synced is not flagged"; add "nor one whose last entry was stamped before conditions mode" (same reason: the stamp is no evidence of a re-entry).

### Task 4: DashboardService, memo, facts cache and timing

**Files:**
- Create: `backend/dashboard.py`
- Modify (converge r1, moved from Task 5 so admin Task 4b finds it): `backend/projects.py:24-29` — `ProjectRuntime` gains a **last, optional** field `dashboard: DashboardService | None = None`, set at `projects.py:93` (`ProjectRuntime(project, client, views, sync, DashboardService(views))`), built in the same place as `views` so a registry rebuild rebuilds it. The default keeps `tests/test_app.py:2229` and `:2332-2333` (`ProjectRuntime({"id": pid}, None, None, FakeSync())`) working unchanged; consumers treat `rt.dashboard is None` as `DashboardService(rt.views)` (never None in production).
- Test: `tests/test_dashboard.py` (incl. `test_project_runtime_positional_without_dashboard`: 4 positional args still construct with `dashboard is None`; a registry-built runtime holds a `DashboardService` over its `views`)

**Interfaces:**
- Consumes: `ViewService.dashboard_view`, `dashboard_members`, `_select`, `received_source`, `received_spec`, `stale_warning`, `Store.rfi_received`, `Store.nya_seen_accounts`, `Store.conditions_since`, `Store.sync_health`, `build_fact`, `summarize`, `ACC_ASSIGNEE`, `RESPONDER_INITIALS`, `views.status_words`, `views.FOREGROUND_BUILDS`, `views.GROUP_BUILD_WAIT_SECONDS`, `views.RowMemoCache`, `store.split_generation`.
- Produces:
  - `DASHBOARD_MEMO_MAX = 4`; `DASHBOARD_MEMOS = RowMemoCache(DASHBOARD_MEMO_MAX)` (own instance; key / context / row key as in Spec "Speed and cache").
  - `DASHBOARD_FACTS` (LRU 4 with `claim` / `take_fallback` / `release`: a `GroupResultCache(4)` instance if its `get` / `put` fit, else a small copy); key `(id(views._cache_store), project_id, view_id, views._ctx_key(gen, "dashboard"), bool(user.is_admin))` (gen + catalog source + PT date, as `GROUP_CACHE`; converge r2: people-directory Task 9b appends `*extra_key`).
  - `class DashboardService: def __init__(self, views: ViewService, now: Callable[[], datetime] | None = None)`; `def summary(self, view_id: str | None, user, *, weeks: int = 26, detail: bool = False, can_see_people: bool = False) -> dict` (converge r2: no `person_column` parameter; people-directory Task 9b adds it with `invalid_person_column`) returning `{"generatedAt", "today", "weeks", "scope", "warnings", **summarize(...), "durationMs"}`; `ValueError("invalid_weeks")` for weeks not in `WEEK_CHOICES` (checked first).
  - `DIMENSIONS = (ACC_ASSIGNEE, RESPONDER_INITIALS)`; stage 6 calls `summarize(..., engineers=None, engineer_column=None, engineer_labels=None)`, so `byEngineer` (when `can_see_people`) is always `{"column": None, "reason": "no_person_column"}` (converge r2).
- Order inside `summary` (converge r3: one generation read, before the view read): validate weeks -> read `gen` (once; the only read in the request) -> `dashboard_view(view_id, user)` (404 before any cache) -> facts cache `get` (key built from that `gen`) -> on miss `claim` (others wait up to `GROUP_BUILD_WAIT_SECONDS`, then one fallback) -> build under `with FOREGROUND_BUILDS:`: `dashboard_members(view, user, gen)` (same `gen`; no second read); **if `inp.versions is None`** (scope / received rule re-derived) no memo at all: every row goes the miss path and `rfi_received` reads every id (as the table, `views.py:1868`); else memo context = `views.memo_context(gen, ctx, cctx, dated=view is not None) + (spec hash, ctx["user_id"], tuple(sorted(earlier_accounts)))` and per row: memo hit -> reuse; miss -> `_select` (view scope; rejected / not listed -> None) and collect for one `rfi_received` read of the misses, then `build_fact` (with `rfi.became_candidate_at`, `rfi.first_seen_at` and `conditions_since`, Round 3) -> `put_many` with prune (skipped when `versions is None`) -> facts tuple + `inp.group_counts[1]` cached -> per request, outside the cache: `store.sync_health(pid)` -> `meta.dataAsOf` + `views.stale_warning(sync)` appended to the warnings (Round 2), `attributable = ctx["user_id"] is not None and not any(f.earlier_account_response for f in facts)` plus `WARN_EARLIER_ACCOUNT` when the second part fails -> `summarize(...)` with today = `now()` in PT, never cached. The facts build reads `Store.nya_seen_accounts(pid)` once (minus `user_id` -> `earlier_accounts`) and `Store.conditions_since(pid)` once, and adds both to the memo context. (converge r2: no Person-column lookup, engineers map or `directory_labels` read in stage 6; people-directory Task 9b inserts them here.)

- [ ] **Step 1: Write the failing tests:**

```python
def test_summary_facts_cached_per_generation(store):
    d = DashboardService(svc(store)); a = d.summary(None, ALICE); b = d.summary(None, ALICE)
    assert a is not b and a["window"] == b["window"] and calls(store, "rfi_received") == 1

def test_summary_rebuilt_after_a_write_reads_only_changed(store):
    # upsert one row with a new NYA response -> answered +1; rfi_received called with that one id

def test_view_scope_equals_items_plus_review(store):
    res = svc(store).get_view_rows("inc-3", ALICE, group="all", fields="id")
    want = {r["id"] for b in ("items", "review") for r in res[b]}
    got = DashboardService(svc(store)).summary("inc-3", ALICE, detail=True)["rfis"]
    assert {r["number"] for r in got} == numbers_of(want)

def test_decision_change_moves_rfi_out_of_view_scope(store): ...  # reject one -> not counted, memo row key had the decision

def test_dashboard_open_with_nya_equals_with_nya_now_group_count(store):
    s = DashboardService(svc(store)).summary(None, ALICE)
    assert s["now"]["withNyaNow"] == svc(store).get_view_rows("inc-1", ALICE)["groupCounts"]["with_nya"]  # keys: with_nya / open_other / closed / all (`_group_payload`, VIEW_GROUPS)

def test_aging_moves_at_pacific_midnight(store, clock):
    # project scope: clock 2026-12-05T07:59Z (Dec 4 PT) -> today "2026-12-04"; +2 min -> "2026-12-05",
    # aging +1 day, overdue moves; the facts key changed (new PT date) but every memo row is a hit
    # (no _select, rfi_received calls unchanged): the summary-only parts move without re-evaluation

def test_view_scope_matches_table_after_midnight(store, clock):
    # view "inc-3" with a `within_last_days 1` filter on openedAt; an RFI opened Dec 3 PT, gen unchanged:
    # before midnight (Dec 4 PT) it is in both the table's items+review and the dashboard's facts;
    # after midnight (Dec 5 PT) it is in neither (the dashboard's set == the table's set at both times)

def test_catalog_change_rebuilds_facts(store):
    # consistency pass: retire B2 removed catalog_source; same gen otherwise, a catalog rename -> different DASHBOARD_FACTS entries

def test_dashboard_scope_updating_fallback_no_memo(store):
    # scope hash stale -> _group_rows versions None: 200, WARN_SCOPE_UPDATING passed through,
    # the facts' RFI set == the table's All group rows, DASHBOARD_MEMOS unchanged (no get/put),
    # rfi_received called with every id

def test_dashboard_stale_sync_warns_like_table(store, clock):
    # Round 2. last incremental success 2 h ago: the dashboard's warnings hold WARN_STALE exactly when
    # get_view_rows' do; meta.dataAsOf == sync_health lastIncrementalSuccessAt; a facts-cache hit
    # still re-reads sync_health (clock moved past the limit -> WARN_STALE appears without a new gen)

def test_earlier_account_warns_and_nulls_response_numbers(store):
    # Round 2. Mark + NYA response under identity A; set the identity's user_id to B (reconnect to another
    # account): WARN_EARLIER_ACCOUNT, dataQuality.earlierAccount count 1, answeredRate / medianDays /
    # onTime None (never 0%), received unchanged; with no account change: no warning, numbers shown

def test_regrouped_by_rule_change_counts_as_awaiting(store):
    # Round 2, store level. An RFI with a legacy became_candidate_at day 1, NYA response day 2,
    # received_at_v2 day 4, in group 2; save a received rule that puts it in group 1
    # (refresh_involvement): the stamp is unchanged (store contract) and the dashboard counts it in
    # awaitingNya with waitingSince day 4 (the later of stamp and received)

def test_first_sync_insert_stamp_not_awaiting(store):
    # Round 3, store level (memory store; Task 3b's contract test
    # `test_insert_stamp_equals_first_seen_at` pins the insert stamp for both stores). First upsert of a group-1 co-reviewer RFI whose NYA response
    # (day 5) predates the sync (day 30); received_at_v2 day 2; due day 10: in withNyaNow,
    # answeredWaitingOnOthers 1, awaitingNya 0, overdue 0, dataQuality.waitingSinceEstimated 1.
    # The same RFI with no NYA response: awaiting, oldestAgeDays from day 2 (not day 30).
    # converge r2: a later upsert inserting a new group-1 RFI received 10 min before that sync:
    # awaiting, waitingSince == its received date, waitingSinceEstimated still 1 (not 2).

def test_mode_switch_reevaluates_facts(store):
    # Round 3; converge r1. Warm summary; then seed a mode-change audit row directly (legacy -> conditions,
    # later time; set_conditions_mode refuses legacy after retire C2) AND call
    # store.set_conditions_mode(pid, "conditions", by) (a conditions -> conditions re-set: not counted by
    # conditions_since, but it updates the project row, so the generation's context part moves; add_audit
    # alone is generation-neutral and audit_log is no view input, so without it the facts hit is served).
    # Next summary: conditions_since re-read and moved, every memo row re-evaluated once (memo context changed)

def test_view_edit_between_reads_not_cached_under_new_gen(store):
    # converge r3. Wrap store.get_view_def (or ViewService._own_view) so the first call returns the
    # view and then edits its filter through the store (moves the generation's context part).
    # The first summary is cached under the gen read before the view (the older one); the next
    # summary reads the new gen, misses, and its membership reflects the edit. Spy:
    # view_generation read exactly once per summary call, before _own_view.

def test_view_scope_reports_project_with_nya_now(store):
    # Round 3. summary("inc-3") now.withNyaNow < now.projectWithNyaNow ==
    # get_view_rows("inc-3", ALICE)["groupCounts"]["with_nya"]; project scope: both equal the tab

# converge r2: test_engineer_breakdown_and_stamp_key and the view-scope-Person-column part of
# test_engineer_breakdown_without_person_column move to people-directory Task 9b (next to
# test_engineer_counts_match_people_tally): a Person column cannot be created before it.

def test_engineer_breakdown_without_person_column(store):
    # converge r2 (stage-6 part only): summary(None, PM, can_see_people=True)["byEngineer"] ==
    # {"column": None, "reason": "no_person_column"}; absent for can_see_people=False

def test_unassigned_principal_sees_people_numbers(store):
    # Round 3. summary(None, PRINCIPAL_UNASSIGNED, can_see_people=True) has byInitials and byEngineer
    # (the route computes can_see_people; Task 5 pins the role mapping)

def test_summary_received_reasons_counted(store): ...  # one RFI per reason -> dataQuality counts 1 each

def test_summary_disconnected_identity_kept_keeps_numbers(store):
    # delete credentials only (identity user_id kept) -> WARN_DISCONNECTED, answered / answeredRate unchanged

def test_summary_no_identity_nulls_response_numbers(store):
    # no identity -> WARN_DISCONNECTED, answeredRate / medianDays None, received counted

def test_private_view_cache_hit_still_404_for_other_user(store):
    DashboardService(svc(store)).summary("priv-alice", ALICE)            # fills the facts cache
    with pytest.raises(NotFound): DashboardService(svc(store)).summary("priv-alice", BOB)

def test_admin_warnings_not_served_to_staff_from_cache(store):
    # broken scope: admin call first -> WARN_SCOPE_BROKEN; then staff -> no WARN_SCOPE_BROKEN

def test_staff_has_no_by_initials(store):
    out = DashboardService(svc(store)).summary(None, STAFF)
    assert "byInitials" not in out and "byEngineer" not in out

def test_detail_request_leaves_cache_size_unchanged(store):
    d = DashboardService(svc(store)); d.summary(None, ALICE); n = len(DASHBOARD_FACTS._items)
    d.summary(None, ALICE, detail=True); d.summary(None, ALICE, weeks=104)
    assert len(DASHBOARD_FACTS._items) == n

def test_dashboard_never_touches_table_caches(store):
    # GROUP_CACHE and ROW_MEMOS sizes unchanged after a cold dashboard build (after a reset)

def test_two_concurrent_cold_summaries_build_once(store):
    # two threads, a slow rfi_received (Event) -> rfi_received called once, both get the same facts

def test_build_counts_as_foreground(store):
    # during the build FOREGROUND_BUILDS.active == 1 (the pre-warmer yields)

def test_summary_invalid_weeks(store):
    with pytest.raises(ValueError, match="invalid_weeks"): DashboardService(svc(store)).summary(None, ALICE, weeks=7)

def test_summary_logs_timing(store, caplog):
    assert re.search(r"dashboard proj-1 view -: \d+ facts, [\d.]+ ms \((hit|incremental|full)", caplog.text)

@pytest.mark.timing
def test_dashboard_6500_real_rows_within_budget():
    # tests.fixtures.REAL_RFIS cloned to 6.5k (as test_views_groups_perf._rows, rule 8)
    # cold <= 1.5 s, warm <= 0.05 s, 10 changed rows on a warm memo <= 0.1 s
```

- [ ] **Step 0 (Round 3; consistency pass 2026-12-05; converge r2):** this task calls no internal-columns or people-directory name: build only the constant `byEngineer` `no_person_column` answer (through `summarize` with `engineers=None`) and keep `summarize`'s `engineers` / `engineer_labels` parameters (tested with fixtures in Task 2). People-directory Task 9b adds the Person-column lookup, `extra_key`, `person_column`, the stamp read, `directory_labels`, and the tests `test_engineer_breakdown_and_stamp_key`, `test_engineer_counts_match_people_tally`.
- [ ] **Step 2: Run** `poetry run pytest tests/test_dashboard.py -v` — Expected: new tests FAIL.
- [ ] **Step 3: Implement** as "Order inside `summary`" (`attributable` as written there; `WARN_EARLIER_ACCOUNT` a constant in `dashboard.py`). Log via `logging.getLogger("backend.dashboard")`.
- [ ] **Step 4: Run** `poetry run pytest tests/test_dashboard.py -n auto` (PASS) and `poetry run pytest tests/test_dashboard.py -m timing` (PASS, alone).
- [ ] **Step 5: Commit** `git commit -m "feat(dashboard): service with per-RFI memo, facts cache, timing log; runtime dashboard"`

**What can go wrong:**
- Caching facts read before a write under the newer generation: read `gen` first, never after; the view definition (`dashboard_view`) is read after it and `dashboard_members` gets that same `gen` (converge r3; `test_view_edit_between_reads_not_cached_under_new_gen`).
- A memo result reused across a received-rule change: the spec hash and the context part are in the memo context; a rule switch moves the context part -> everything re-evaluated.
- `views.py` circular import: `dashboard.py` imports `views`; `views` never imports `dashboard`.
- Memory: facts are slotted; at most 4 facts lists + 4 memos (~6.5k small objects each, shared between them).

---

### Task 5: Route and export audit kind

**Files:**
- Create: `backend/app_dashboard.py` with `add_dashboard_routes(app: FastAPI) -> None` (like `add_field_routes`, `app_fields.py:138`)
- Modify: `backend/app.py:220` (`kind: Literal["excel", "inc3_log", "dashboard"]`); `backend/app.py:1021-1022` (call `add_dashboard_routes(app)` next to `add_condition_routes`).
- (`ProjectRuntime.dashboard` and `test_project_runtime_positional_without_dashboard` are built in Task 4, converge r1.) The route reads `rt.dashboard or DashboardService(rt.views)`.
- Modify: `tests/test_app.py` — `PROTECTED` gains `("GET", f"{BASE}/dashboard", None, "view")` (the coverage test `tests/test_app.py:265-271` fails without it; `_template` already maps `BASE`).
- Test: `tests/test_app_dashboard.py` (pattern of `tests/test_app_conditions.py:40-75`: `env`, `cenv`, `AUTH`).

**Interfaces:**
- `GET /api/projects/{pid}/dashboard?view=<id>&weeks=26&detail=0` (converge r2: `person=` is added by people-directory Task 9b) with `project_access("view")` -> 200 JSON (`json_response`) + `Server-Timing: dashboard;dur=X`; passes `can_see_people=can_see_people(ctx.access)` (`allowed(access, "manage_members") or access.role in ("admin", "principal")`, Round 3); 400 `invalid_weeks`; 404 unknown project / unknown or others' private view; 403 not a member (no 409 `legacy_mode`: consistency pass; no `invalid_person_column`: converge r2, people-directory Task 9b).

- [ ] **Step 1: Write the failing tests:** `test_dashboard_staff_can_read`, `test_dashboard_admin_and_principal_can_read` (positive 200 per role, not only 403 for others), `test_dashboard_non_member_403`, `test_dashboard_unknown_view_404`, `test_dashboard_others_private_view_404`, `test_dashboard_invalid_weeks_400`, `test_dashboard_detail_rows_only_on_request` (no `rfis` key without `detail=1`), `test_dashboard_staff_has_no_by_initials` / `test_dashboard_pm_has_by_initials` / `test_dashboard_unassigned_principal_has_people_numbers` (Round 3: an unassigned firm Principal gets `byInitials` and `byEngineer`; Staff gets neither), `test_dashboard_server_timing_header`, `test_dashboard_never_calls_acc` (the env's `FakeAcc` call counter unchanged), `test_audit_export_accepts_dashboard_kind` (audit row `rfis_exported` with `kind: "dashboard"`).
- [ ] **Step 2: Run** `poetry run pytest tests/test_app_dashboard.py -v` — Expected: FAIL (404 on the route).
- [ ] **Step 3: Implement.** `ValueError("invalid_weeks")` -> 400; `NotFound` passes through.
- [ ] **Step 4: Run** `poetry run pytest -n auto` — Expected: whole fast suite PASS (incl. `test_requires_bearer_except_oauth_routes`).
- [ ] **Step 5: Commit** `git commit -m "feat(dashboard): GET /dashboard route; dashboard export audit kind"`

**What can go wrong:**
- Route order: `/dashboard` sits under `/api/projects/{pid}/`, no clash with `/views/{view}`; still add it before any catch-all.
- Raw error text leaking: the route returns only codes; warnings are the views' fixed words.
- Registry rebuild on a project row change (`projects.py`) dropping the service: Task 4 builds `dashboard` in the same place as `views` so it is rebuilt with it.

---

### Task 6: Frontend words, formatting, URL and Excel sheets

**Files:**
- Create: `frontend/src/lib/dashboard.js`
- Modify: `frontend/src/lib/api.js` (`dashboardUrl(view, weeks, detail)`)
- Test: `frontend/src/lib/__tests__/dashboard.test.js`

**Interfaces:**
- Produces (converge r2: no `person` param and no engineer sheet in stage 6; people-directory Task 9b adds both): `dashboardUrl(viewId, weeks, detail) -> string`; `readDashboardParams(search) -> {scope, weeks}` / `writeDashboardParams({scope, weeks})` (defaults removed, `replaceState`); `formatDays(n) -> "3 business days" | "1 business day" | "—"`; `formatRate(r) -> "67%" | "—"`; `pointLabel(start, unit, partial) -> "Nov 30" | "This week (so far)" | "Dec 2026" | "This month (so far)"`; `pointLongLabel(start, unit) -> "Week of 11/30/2026" | "December 2026"`; `rfiLink(projectId, number) -> "?project=<id>&rfi=<number>&show=all"`; `buildDashboardSheets(data, meta) -> [{name, columns, rows}]` with sheets "Summary", "Weekly" (or "Monthly"), "With NYA now" (column "Awaiting NYA" yes/no, "NYA role" words "Assignee" / "Co-reviewer" / "Both"), "Who holds it in ACC", "By response initials" (only when present), "RFIs" (from `data.rfis`), "Data quality"; `dashboardFileName(project, scopeName, stamp)` reusing `exportFileName` (`lib/exportSheets.js:15`) with prefix `"Dashboard"`.

- [ ] **Step 1: Write the failing tests:** `formatDays` singular / plural / null; `formatRate(0.6667) === "67%"`, `formatRate(null) === "—"`; `pointLabel` partial week and month; `pointLongLabel` MM/DD/YYYY; URL params round trip with defaults dropped and an unknown `weeks` ignored; `rfiLink`; `buildDashboardSheets` sheet names in that order (no "By response initials" sheet without `byInitials`), Summary lists scope name, weeks, generated time (`formatDateTime`), "Data as of" (`meta.dataAsOf` via `formatDateTime`, "never synced" when null) and every warning of `meta.warnings` as its own line (so a stale-sync or earlier-account export says so), the cohort split (answered / awaiting / moved on / too recent), the on-time line ("On time 81%: 34 of 42 answered by the ACC due date; 5 had no due date", blank rate with "No answers with a due date in this period" when null), the now split (awaiting NYA / answered, waiting on others / due soon), every non-zero data-quality line with its own words, and the caveat ("Business days: Monday to Friday; holidays not excluded. Due dates are ACC's current due date."); "RFIs" sheet headers are words (`"Received by NYA"`, `"Received date source"`, `"Responded by NYA"`, `"Business days"`, `"Calendar days"`, `"Due (per ACC)"`), no column holds an id; a `null` response number is a blank cell with the reason in Summary, never 0.
- [ ] **Step 2: Run** `cd frontend && npx vitest run src/lib/__tests__/dashboard.test.js` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "feat(dashboard): frontend words, URL params and Excel sheets"`

**What can go wrong:**
- Excel date cells shifting by a time zone: write Pacific dates as `YYYY-MM-DD` date cells the way `exportSheets.js` writes `date` type columns (reuse its type handling, no new formatter).
- Number columns exported as text: `business_days` typed `"int"` so ExcelJS writes numbers.

---

### Task 7: Dashboard page, charts, navigation, export

**Files:**
- Create: `frontend/src/pages/DashboardPage.jsx`, `frontend/src/components/dashboard/KpiTiles.jsx`, `SeriesLines.jsx`, `AgingBars.jsx`, `AssigneeTable.jsx`, `DataQuality.jsx`, `RfiListSheet.jsx`
- Modify: `frontend/src/App.jsx:33-34,221,396-404` (`DASHBOARD_PAGE = "dashboard"`, lazy import like `HighlightsPage` at `App.jsx:7`, `openDashboard(viewId)`; leaving the page clears the dashboard params), `frontend/src/components/ProjectSwitcher.jsx` (`onOpenDashboard` prop, "Dashboard" button next to "Project setup"), `frontend/src/pages/MainPage.jsx` (passes `onOpenDashboard` with its open view id to `ProjectSwitcher`, `MainPage.jsx:733-738`), `CLAUDE.md` (frontend + backend architecture lines, the route), `docs/TODO.md` (converge r2: backlog "Per-engineer summary (open/overdue per engineer)" stays **open**, reworded "response initials shipped (dashboard); per-engineer open RFIs with people-directory (Task 9b)"; a new open item "Open RFIs per engineer across projects (admin portal Projects overview)").
- Test: `frontend/src/pages/__tests__/DashboardPage.test.jsx`, `frontend/src/components/__tests__/ProjectSwitcher.test.jsx` (extend if present).

- [ ] **Step 0: Design.** Invoke the impeccable and taste skills (user rule) and the dataviz skill; validate the two-series palette: `node <dataviz>/scripts/validate_palette.js "<received hex>,<answered hex>" --mode light` (if `node` is not on PATH, use `C:\Users\abindal\NodeJS\node.exe`). Status "serious" for the `21+` / overdue markers, always with icon + label.
- [ ] **Step 1: Write the failing tests:** ProjectSwitcher shows "Dashboard" for a Staff project and calls `onOpenDashboard`; the subtitle shows "Data as of" with the Pacific time of `meta.dataAsOf`; a payload with `WARN_STALE` shows it as a warning NoticeLine above the tiles (Round 2); a payload with the earlier-account warning shows it and "—" in the response tiles, plus the `earlierAccount` data-quality line; opening from MainPage with INC 3 open preselects scope `inc-3` and writes `scope=inc-3` to the URL; in view scope the first tile reads "With NYA now in INC 3" with "of 43 across the project", in project scope plain "With NYA now" without that line (Round 3); (converge r2) a PM / Principal payload with `byEngineer: {column: null, reason: "no_person_column"}` shows the neutral line "Open RFIs per engineer will appear once the people directory is set up." with no "Add a Person column" prompt and no link, and a Staff payload shows nothing (the engineer table, picker and their tests are people-directory Task 9b's); a `waitingSinceEstimated` data-quality line shows when > 0; tiles render in two labelled groups ("Right now", "Last 26 weeks") with "With NYA now", "Overdue", "Due today", "4 business days", "from 12 responses", "72%" (no "n =", no "Open with NYA"); the With NYA now sub-line shows "31 awaiting NYA · 12 answered, waiting on others" and the second part opens a sheet listing those 12; the Overdue sub-line shows "next 5 business days 7" and opens the due-soon sheet; the On time tile shows "81%" with "34 of 42 answered by the ACC due date; 5 had no due date", and "—" (never "0%") with `onTime.rate: null`; the holder table is titled "Who holds it in ACC" and the connected account's row reads "NYA (assignee)"; scope picker lists "All RFIs NYA took part in" first then the project's views; changing weeks refetches with `weeks=52` and writes it to the URL; a 404 for the URL's scope falls back to project scope with the "That view is not available" notice no-identity payload (`answeredRate: null` + `WARN_DISCONNECTED`) shows "—" tiles with the reconnect notice, never "0%"; identity-kept disconnected payload shows the numbers and the warning; empty payload shows the empty-state text with the link back; data-quality lines appear when counts > 0 (one line per reason) and are absent at 0; "Show as table" (`aria-pressed`) renders every point including the median; every chart has a `figure` with a `figcaption` summary; clicking the Overdue tile opens the sheet listing the overdue RFIs with links `?project=…&rfi=…&show=all`; "Back to RFIs" returns to the main page and drops `scope` / `weeks` from the URL; Export is hidden without `export` permission and calls `auditExport(api, {kind: "dashboard", view, rows})`; a fetch error keeps the last data and shows Retry.
- [ ] **Step 2: Run** `cd frontend && npx vitest run src/pages/__tests__/DashboardPage.test.jsx` — Expected: FAIL.
- [ ] **Step 3: Implement** per Spec "Page (frontend)". Fetch timeout 30 s (the normal `DEFAULT_TIMEOUT_MS`). Export fetches `detail=1` on click, then builds the workbook (ExcelJS, lazy import as `ExportButton.jsx` does).
- [ ] **Step 4: Run** `cd frontend && npm run lint && npx vitest run && npm run build` — Expected: PASS, build succeeds; then the backend fast suite `poetry run pytest -n auto` PASS.
- [ ] **Step 5: Look at it.** `poetry run python -m backend.main` + `cd frontend && npm run dev` against the local database (`cadocmgr_dev`, refreshed copy); open `?project=<id>&page=dashboard`; check label collisions, the partial point, 104-week (monthly) density, an empty project, a side sheet; screenshots at 375 px and 1280 px for the PR.
- [ ] **Step 6: Commit** `git commit -m "feat(dashboard): response dashboard page, charts and Excel export"`

**What can go wrong:**
- Assignee table huge on a big project: show the top 15 rows + "Show all N" (no data hidden).
- `writeLocation` (`lib/projects.js:47`) only knows `project` / `page`: the dashboard params go through `writeDashboardParams`, and App's page effect must not strip them.

---

## Release

- Built on `release/next2` in stage 6 (topology item 0; small-batch, retire-legacy A-D, internal-columns, instrumentation Tasks 0-8 and the admin portal's stage-5 tasks are in), Tasks 1-7 in order with admin Task 4b after Task 4 (Task 3 = `views.py`, Task 3b = hot store files). Review tier: feature -> one Codex + one Claude review on the complete branch (with instrumentation + admin portal); the full Postgres suite once in the background (`views.py` and the store changed).
- Before merge: `poetry run pytest tests/test_views_groups_perf.py -m timing` and `tests/test_dashboard.py -m timing` alone, against the Task 3 Step 0 numbers; the PG run (Global Constraints) of `tests/test_store_contract.py` with 0 skipped.
- PR `release/next2` -> `main` after Monday, with instrumentation + admin portal (topology item 3; merge = deploy, API + frontend; user step). After deploy: open the dashboard on UCSF, compare "With NYA now" with the "With NYA now" group count of the first view (must be equal in project scope; in view scope the tile's "of N across the project" line equals it; automated by `test_dashboard_open_with_nya_equals_with_nya_now_group_count` / `test_view_scope_reports_project_with_nya_now`); check that `waitingSinceEstimated` counts only the insert-stamped group-1 RFIs received more than 14 h before the first v2 sync (2026-11-25; local UCSF copy: at least the 11 received > 10 days earlier, at most the 34 insert-stamped), that RFIs first stored after onboarding are not in it (the count does not grow with new RFIs), and that 05369 / 04902 / 05276 age from their received dates, not from 11-25 and three RFIs' business days by hand; check the `dashboard ... ms` log line.
- Rollback: revert the PR (no migration, no stored data; the store methods are read-only).

## Open questions for the user (Monday)

1. **Holidays in business days?** Default meanwhile: Monday-Friday only, no holidays (stated on the page and in the export). If wanted: a per-project holiday list in project settings (config doc, no migration).
2. **Aging buckets** `0-2 / 3-5 / 6-10 / 11-20 / 21+` business days, matching a typical 5- and 10-day RFI turnaround? Default meanwhile: those. Better if the contract turnaround per project is known (then "past turnaround" could replace the ACC due date).
3. **(Consistency pass: decide together with people-directory Q11, whose Engr tally default is "everyone with `view`"; `byEngineer` stays empty until people-directory, so nothing conflicts before Monday.)** **Who sees per-engineer numbers?** Covers "By response initials" and "Open RFIs per engineer". Default (Round 3): PM, Admin and every firm Principal (assigned or not); Staff see project and view totals and ACC assignees only. Alternative: Staff too (the Engr column itself is visible to Staff in the table), or PM / Admin only.
4. **"Answered so far" rate meaning.** Default: answered / (answered + still with NYA) over RFIs received in the period at least 5 business days ago; RFIs that moved on without a NYA answer (closed by others, or NYA only a co-reviewer) are shown beside the rate, not in it. Alternatives: (a) include moved-on RFIs only where NYA was the assignee at receipt (needs history replay); (b) plain cohort over everything received (biased low); (c) answered in period / received in period (can exceed 100%). Also: is 5 business days the right "too recent" cut-off?
5. **Count RFIs with an estimated received date in the timing stats?** Default: yes, with each reason counted and shown; the alternative drops them (hides data).
6. **"Due soon" horizon.** Default: the next 5 business days after today (Due today counted on its own). Alternative: a per-project number in project settings.
7. **Co-reviewer RFIs NYA answered that stay open in ACC.** Default: still in "With NYA now" (equals the view group), but not overdue / not aging; shown as "N answered, waiting on others" with its own list. Alternative: drop them from "With NYA now" on the dashboard (then the tile no longer equals the RFIs page's group count).

8. **Stamp RFIs a received-rule change moves into "With NYA now"?** (Round 2) Today `refresh_involvement` (saving the received rule, `conditions_cli rules switch`) never sets `became_candidate_at` (store contract, like a scope edit: a rule change is never "new"). Default: keep it; the dashboard takes the later of the stamp and the received date and the page names the limit (an RFI NYA answered in an earlier cycle and moved back to NYA only by a rule change shows as "answered, waiting on others"). Alternative: stamp on a regroup into group 1 (`grp == 1 and old_group != 1`, a hot-file change); side effect: every such RFI shows the "new" badge for 24 h after a rule switch.
9. **Count answers made through an earlier ACC account as NYA's?** (Round 2) Default: no (the "Responded by NYA" column counts only the connected account); when such answers exist the dashboard says so, lists them and shows no response numbers (never wrong ones). Alternative (recommended if NYA ever reconnects with another account): treat every account that held the project's NYA identity (`nya_seen_account` values) as NYA in both the column and the dashboard, so the numbers come back.
10. **(Superseded by the build order, consistency pass 2026-12-05: stage 6, one PR with instrumentation + admin portal; PR split = `docs/TODO.md` "For Monday" item 1.)** **Ship the dashboard on its own first?** (Round 3, same default in all three plans) Default: yes, the dashboard first as its own PR from `main` after retire A deploys (it needs no admin or instrumentation code; it is the deliverable principals use), then instrumentation + admin portal as one `release/next2` PR. Alternative: one combined `release/next2` PR for all three (dashboard Task 3 after admin Task 2, 3b after admin Task 3); the dashboard then waits for the ops work.
11. **Waiting-since for RFIs NYA already had at the first sync** (Round 3). Default: count from the received date (the first-sync / legacy stamp is not a real arrival) and show how many are estimated. Alternative: read each such RFI's stored activity log for its last change into an open status (finer, but a heavy read on the request path; would need a stored derived column and a migration).

12. **(converge r1) Which day is an RFI due?** Default: ACC's date-only `dueDate` read as its UTC calendar day (`nya_ball.due_day` = `inc3_log.calendar_date`, as the table shows it), so `...-12-10T00:00:00Z` is due Dec 10 and overdue from Dec 11 Pacific. The people-directory plan's "Pacific day" wording for `due_day` is to read "UTC calendar day (`inc3_log.calendar_date`)" (one definition, `nya_ball.py`); a Pacific reading would move overdue / due soon one day earlier.

13. **(converge r2) When is "waiting since" an estimate?** Default meanwhile: only for an RFI stamped before conditions mode, or one whose received date is more than `INSERT_SETTLE_GAP = 14 h` before the sync that first stored it (onboarding rows); a new RFI stored by the next sync (overnight included) ages from its exact received date and is not listed. Alternative: a different gap (e.g. 24 h to cover a missed morning sync). `docs/TODO.md` "For Monday" 56b.
14. **(converge r2) Per-engineer area before people-directory.** Default meanwhile: the page shows only "Open RFIs per engineer will appear once the people directory is set up." (no "Add a Person column" prompt, which this build refuses), and the TODO backlog item "Per-engineer summary" stays open ("response initials shipped; per-engineer open RFIs with people-directory"). Alternative: hide the area entirely until then. `docs/TODO.md` "For Monday" 56c.

## Hardening log

Round 0 (28 findings; each verified against `release/next2` code; 28 applied, 0 rejected; one optional sub-suggestion declined, noted at 8):
1. all/blocker admin-portal vs instrumentation collision -> applied (dashboard side): this plan never touches `app_admin.py` or the admin page; `views.py` cross-plan ordering stated (Global Constraints, Release). The collision itself is fixed in those two plans.
2. Cache key lacks the user (admin-only warnings, private views) -> applied: `dashboard_view` (`_own_view`) before any lookup; `bool(user.is_admin)` in the facts key; tests `test_private_view_cache_hit_still_404_for_other_user`, `test_admin_warnings_not_served_to_staff_from_cache`. Verified `views.py:1718,1761,1970-1973`.
3. Disconnected nulls valid data -> applied: two cases (identity kept: numbers + warning; no `user_id`: response numbers `null`); verified `pg_store.py:443-444` keeps the identity on disconnect, `:501-514`, `views.py:1540-1545`.
4. Cohort rate biased low (co-reviewer marks, right-censoring) -> applied: 3-way split, `answeredRate` over the settled cohort without moved-on, `tooRecent`; alternatives in Q4.
5. `received_estimated` conflates 3 cases -> applied: `received_reason` enum via shared `received_source` (verified `views.py:1441-1449`, `activity.py:124`), worded and counted separately.
6. Full rebuild per generation (minor) -> applied: `DASHBOARD_MEMOS` per RFI keyed by row version (incl. `rfi_derived.xmin`, `pg_store.py:304`) + decision; own LRU, never evicts `ROW_MEMOS`.
7. Detail payloads cached, memory on B1 -> applied: no payload cached; facts list cached (LRU 4), `summarize` per request; `test_detail_request_leaves_cache_size_unchanged`.
8. Cold rebuild after every sync, GIL contention -> applied: per-RFI memo; timing test 10 changed rows <= 100 ms. Its optional `ROW_MEMOS` peek declined (different key shape; would couple the two caches).
9. No single flight, invisible to the pre-warm -> applied: claim / fallback as `GroupResultCache`; build under `FOREGROUND_BUILDS` (`views.py:581-601,661`); concurrency test.
10. `get_rfi_derived` pulls the attachment jsonb -> applied: Task 3b `Store.rfi_received` (hot, sequenced after 17-19), read only for memo misses. Verified `pg_store.py:1590-1605`.
11. all/major duplicate admin backend / counters -> applied (dashboard side): no `obs.record_view_build`, no new counter; Server-Timing through the `obs` helper if it has landed.
12. byAssignee `rfis` uncapped -> applied: `{count, numbers <= 50, more}`; full lists in `open` and the export; 500-RFI test.
13. all/blocker parallel build conflict -> applied (dashboard side): as 1; nothing of this plan is in those files.
14. Cache key without viewer (blocker, same as 2) -> applied with 2 (owner check before lookup, is_admin in key).
15. Route-coverage test -> applied: `PROTECTED` row in `tests/test_app.py`; positive 200 tests for Admin / Principal. Verified `tests/test_app.py:255-271`.
16. byInitials shown to Staff -> applied: `manage_members` only, server-side; payload is not cached so no key part is needed; tests in Tasks 2, 4, 5; Q3 widened.
17. Detail memory (same as 7) -> applied with 7.
18. Weak production check / no rollback -> applied: perf timing before/after the `_select` move, `test_dashboard_open_with_nya_equals_with_nya_now_group_count`, rollback = revert the PR.
19. all/blocker two admin surfaces -> applied (dashboard side): the dashboard is a per-project RFI-side page, not an admin tab (admin-portal Q6 default).
20. Wrong entry point -> applied: `ProjectSwitcher` "Dashboard" button (verified `ProjectSwitcher.jsx:82-85`, `MainPage.jsx:984,1023-1031`), passed through `MainPage` (it renders `ProjectSwitcher`, `MainPage.jsx:733`) so the open view is preselected; "Back to RFIs".
21. Scope / weeks not in the URL -> applied: `scope` / `weeks` params, preselect, 404 fallback notice, subtitle names the scope. `writeLocation` uses `replaceState` (`lib/projects.js:47-54`): reload and shared links keep the choice; no Back/Forward history (as elsewhere in the app).
22. KPI tiles mix time frames -> applied: "Right now" and "Last 26 weeks" groups with units and sub-lines.
23. Grouped bars too dense -> applied: two lines, crosshair tooltip, monthly above 52 weeks (server-side medians), dashed partial point, palette validation.
24. No drill-down -> applied: RFI links `?rfi=…&show=all` (verified `findRfi.js:7`), side sheets from the uncapped `open` rows (`components/ui/sheet.jsx` exists), "Show all N".
25. all/major narrow widths -> applied (dashboard side): viewBox charts, last 13 points below `sm`, scrollable table with sticky column, full-width sheet, 375 / 1280 px screenshots.
26. Copy inconsistent -> applied: "With NYA now", "from N responses", "67%", "4 business days", "Week of MM/DD/YYYY", en dash with aria-label, caveat on the page.
27. Loading / empty / error states -> applied: skeleton, aria-live, empty copy, disconnected tiles "—" (no-identity case only), keep data + Retry.
28. Chart accessibility -> applied: figure / figcaption / role=img / aria-hidden tooltips / aria-pressed toggle / median in the table / visible 21+ label + icon / unknown bucket apart / 44 px targets.

Round 1 (11 findings; each verified against `release/next2` code; 11 applied, 0 rejected):
1. major: facts / memo keys weaker than the table's -> applied: verified `_ctx_key` (`views.py:1917-1921`, gen + catalog source + PT date) and `_row_memo` context (`:1937-1953`, incl. `ctx["catalog"]`, `cctx.catalog`), relative-date operators (`conditions/model.py:47,59`). `DASHBOARD_FACTS` keyed on `_ctx_key(gen, "dashboard")`; memo context from the new shared `ViewService.memo_context` (pure move out of `_row_memo`; project scope `dated=False`) + spec hash + user_id; midnight test rewritten (summary parts move, project-scope memo all hits) + `test_view_scope_matches_table_after_midnight`, `test_catalog_source_change_rebuilds_facts`, `test_memo_context_is_row_memo_context`.
2. major: "Right now" counts co-reviewer RFIs NYA already answered -> applied (merged with 4): verified group 1 = open status + rule holds (`rfi_rules.py:14,52-57`, DEFAULT_RECEIVED assignee OR co-reviewer `history.py:26-31`). New fact `ball_with_nya`; overdue / due today / due soon / aging / oldest over it only; "answered, waiting on others" counted + listed; With NYA now tile stays the group count with the split as sub-line; tests `test_answered_co_reviewer_not_overdue`, `test_answered_in_group_1_is_not_ball_with_nya`.
3. minor: memo loop assumes versions -> applied: verified `_group_rows` returns None (`views.py:1745-1775`) and the table drops its memo (`:1868`). No memo get/put, every id read, warnings passed through; `test_dashboard_scope_updating_fallback_no_memo`.
4. major: backlog counts answered RFIs (ball_with_nya, role split) -> applied: `with_nya_since` = `became_candidate_at` (`store.py:296`, stamped on every entry into group 1, `rfi_rules.py:60-64`; in the row version via `rfis.xmin`, `pg_store.py:304`) else received_at; `nya_role` + `byRole` counts; holder rows split awaiting / answered-waiting; tests `test_ball_with_nya_again_after_reentry`, `test_by_role_over_awaiting`. Limit (re-assignment back to NYA inside group 1 not seen) stated on the page; Q7.
5. major: no project / view on-time rate -> applied: `window.onTime {onTime, late, noDueDate, rate}` + per series point, ungated tile "On time", Summary sheet line, `test_window_on_time_rate` (null never 0%).
6. minor: "By ACC assignee" is not per engineer -> applied: verified one connected account (`inc3_log.py:89-94`). Relabelled "Who holds it in ACC", connected account row "NYA (assignee)", Goal reworded, TODO item stays open as "phase 1: response initials only".
7. minor: nothing about upcoming due dates -> applied: `dueSoon` (next 5 business days, awaiting only, `add_business_days`), Overdue sub-line + sheet, `test_due_soon_next_five_business_days`; horizon Q6.
8. major: `received_reason` mapping vs `_received` -> applied: verified `received_value` returns the definition fallback (`history.py:151-162`; both shipped definitions carry `["openedAt", "createdAt"]`), so `legacy_rule` is reachable only with an empty / unreadable definition fallback. Spec row, `received_source` branches and `test_received_source_reasons` rewritten from the real branches (assert `_received == received_source(...)[0]` kept); word for `rule_not_in_history` generalised.
9. major (all): ordering vs retire-legacy master order -> applied (dashboard side): verified retire §2 1a (`retire-legacy-mode.md:141-147`, expected 20) and instrumentation / admin "expected 20/21". "Before retire A" claim withdrawn; proposed extended master sequence written into Global Constraints and Release for the orchestrator to put in TODO.md and the other plans (not edited here); retire D's inventory gains this plan's legacy-mode 409; admin-health collision noted as not this plan's file.
10. minor: `ProjectRuntime` required field breaks positional tests -> applied: verified `tests/test_app.py:2229,2332-2333`, `projects.py:24-29,93`. Optional last field `dashboard: DashboardService | None = None`, route falls back to `DashboardService(rt.views)`; test added.
11. minor: `DASHBOARD_FACTS` key lacks PT date / catalog source (duplicate of 1a) -> applied with 1.

Round 2 (6 findings; each verified against `release/next2` code and the sibling plans; 6 applied, 0 rejected; one sub-option declined, noted at 1):
1. major: `with_nya_since` / `became_candidate_at` gaps and two definitions -> applied: verified migration 12 sets only `view_group` (`db.py:524-532`), `refresh_involvement` writes `_DERIVED_UPSERT` without a stamp (`pg_store.py:2314-2343`, contract `store.py:1521`), `rescope` keeps it (`:2305`), `enters_with_nya` only in the sync upsert (`:2113`). One helper `with_nya_since` = later of stamp and received for both `ball_with_nya` and `waiting_since`; tests `test_ball_with_nya_uses_later_of_stamp_and_received`, `test_early_response_state_and_ball_agree`, store-level `test_regrouped_by_rule_change_counts_as_awaiting` (Task 4, memory store through `refresh_involvement`). Stamping in `refresh_involvement` declined as default (it would show the "new" badge on every regrouped RFI for 24 h, against the "a rule change is never new" contract); the limit is named on the page and is Q8.
2. major: reconnect to another account silently drops earlier answers -> applied (loud option): verified `app.py:15` and `nya_seen_account` kept from the first sighting (`pg_store.py:1626,2021`, `db.py:520-522`). New `Store.nya_seen_accounts` (Task 3b), fact `earlier_account_response`, `dataQuality.earlierAccount`, `WARN_EARLIER_ACCOUNT`, response numbers `null` as in the no-identity case; memo context holds the accounts; tests `test_earlier_account_response_flag`, `test_earlier_account_listed_in_data_quality`, `test_earlier_account_warns_and_nulls_response_numbers`, `test_nya_seen_accounts_after_reconnect`. Counting the earlier accounts as NYA (column + dashboard) is Q9.
3. major: no data-as-of / stale-sync warning -> applied: verified `_base_warnings` (`views.py:1540-1547`) vs `_sync_warnings` (`:1549-1558`). `ViewService.stale_warning` (pure move), per-request `sync_health` outside the facts cache, `meta.dataAsOf`, subtitle "Data as of", NoticeLine, export Summary line; tests `test_stale_warning_is_sync_warnings_rule`, `test_dashboard_stale_sync_warns_like_table`, page test.
4. major (all): branch / PR topology -> applied (dashboard side): verified the instrumentation plan's updated item 0-2 (`release/next4`, one combined PR, Q10) and admin §5 (dashboard Task 4 before admin 4b; admin "one owner" of App.jsx). Global Constraints now carry the same topology: retire A deploys first, `release/next4` from `main`, views.py order instrumentation 2 -> admin 2 -> dashboard 3, hot order instrumentation 4-5 -> admin 3 -> dashboard 3b, one combined release PR (dashboard-first is Q10), dashboard adds its page / switcher button first and the admin portal rebases. Task 3 Step 0, Task 3b and Release re-pointed to `release/next4`. The admin-portal plan's text is the orchestrator's to align.
5. major (all): Postgres runs from a worktree skip silently -> applied: verified `tests/conftest.py:117-126`. Global Constraints "PG run" = `ENV_FILE=<main checkout>/.env.local PG_TEST_DB=cadocmgr_test_dashboard poetry run pytest tests/<file>.py -rs`, `createdb` once as `cadocmgr_app`; acceptance = 0 skipped Postgres-store tests; Task 3b and Release use it.
6. minor: `groupCounts["now"]` -> applied: verified `_group_payload` keys from `VIEW_GROUPS` (`with_nya`, `open_other`, `closed`, `all`; `views.py:1778`, `rfi_rules.py:28`). Task 4 test uses `["with_nya"]`; the Release check names that test.

Round 3 (8 findings; each verified against `release/next2` code, the local UCSF figures quoted by the finding and the sibling plans; 7 applied, 1 rejected):
1. major: `with_nya_since` takes the first-insert / legacy stamp as an arrival -> applied (merged with 4): verified `pg_store.py:2052-2059` (INSERT sets `first_seen_at = %(now)s` and `became_candidate_at = CASE WHEN u.bn THEN %(now)s END`), `rfi_rules.enters_with_nya` True for `is_new` (`:60-64`), legacy `became` SQL (`pg_store.py:2048-2051`). New `observed_entry` (stamp only when `> first_seen_at + 1 s` and not before `Store.conditions_since`, the latest `conditions_mode_set` audit to conditions, `pg_store.py:984-995`), `waiting_since_estimated` + `dataQuality.waitingSinceEstimated`; tests `test_insert_stamp_is_not_an_entry` (a), `test_legacy_stamp_before_conditions_mode_is_not_an_entry` (b), `test_reentry_after_first_storage_still_counts`, `test_first_sync_insert_stamp_not_awaiting`, `test_mode_switch_reevaluates_facts`, contract `test_insert_stamp_equals_first_seen_at`, `test_conditions_since_latest_switch_to_conditions`. Overnight lag and the deleted -> live restamp (`prev_deleted`, `pg_store.py:2113-2115`; `deleted_at` only on an ACC 404, `sync.py:783`) named in the caveat and the `ball_with_nya` limits.
2. major (all): circular build orders -> applied: dashboard-first, the topology both sibling plans now state (instrumentation "Master sequence" 0-2, admin-portal §5 0-3a): Global Constraints items 0-5, Task 3 Step 0, Task 3b slot, Release and Q10 rewritten; no "after admin Task 2 / 3" precondition left.
3. minor: view-scope "With NYA now" tile vs the table tab -> applied: verified `_group_rows` counts project-wide (`snap.group_counts()`, before classification). `DashboardInput.group_counts`, `now.projectWithNyaNow`, tile label "With NYA now in <scope>" + "of N across the project"; equality claim limited to project scope; tests `test_dashboard_members_group_counts_project_wide`, `test_view_scope_reports_project_with_nya_now`, `test_project_with_nya_now_passed_through`, page test.
4. blocker: insert stamp counted as an entry (UCSF: 34 of 68 group-1 rows) -> applied with 1. Its "last status change into an open status from the activity log" refinement declined as default (log not on `StoredRfi`, heavy jsonb read on the request path); Q11.
5. major: dashboard held back by the ops release -> applied with 2 (dashboard its own PR first; Q10 default matches the sibling plans).
6. major: per-engineer numbers hidden from unassigned Principals -> applied: verified `access.py` `("principal", False) = {view, export}`. `can_see_people = manage_members or role in (admin, principal)`; Q3 default and tests (`test_dashboard_unassigned_principal_has_people_numbers`, `test_unassigned_principal_sees_people_numbers`, Staff tests extended).
7. major: open RFIs per engineer deferred -> applied: built in this release (`byEngineer` over awaiting facts per project-scope Person column: lead + team members, "No engineer assigned", "(inactive)", "Unknown person"; values via `internal_column_values` per facts build, `Store.internal_values_stamp` in the facts key (Task 3b), labels per request); page table, picker for several Person columns, "Add a project-wide Person column" line; export sheet; tests `test_by_engineer_open_workload`, `test_engineer_breakdown_and_stamp_key`, `test_engineer_breakdown_without_person_column`, `test_internal_values_stamp_moves_on_set_and_clear`; TODO item closed for the per-project view, cross-project per engineer a new follow-up for the admin portal.
8. minor: `received_spec` is private -> rejected: `ViewService.received_spec(cctx)` already exists as a public method (`views.py:1637-1638`, returning `self._received_spec(cctx)`); Task 4 consumes that name unchanged.

Consistency pass (2026-12-05):
- consistency pass: build order small-batch -> retire-legacy A-D -> internal-columns -> instrumentation ->
  admin portal -> this plan (stage 6) -> people-directory; one integration branch `release/next2`; topology
  rewritten (no "dashboard first" PR, no `release/next3`/`next4`; one PR with instrumentation + admin portal
  after Monday); Task 3 after admin Task 2, Task 3b after admin Task 3 (gate 20, no migration), admin Task 4b
  right after Task 4, Task 7 after admin Task 6's `App.jsx` edits; this plan now owns `backend/nya_ball.py`
  and `Store.conditions_since` (people-directory consumes them); `byEngineer` ships with only
  `no_person_column` until people-directory wires the directory; `LegacyMode` / 409 / legacy tests not built,
  `test_catalog_source_change_rebuilds_facts` -> `test_catalog_change_rebuilds_facts`; Q10 superseded, Q3
  tied to people-directory Q11.

Converge r1 (3 findings; each verified against `release/next2`; 3 applied):
- converge r1: build-order gap, admin Task 4b reads `ProjectRuntime.dashboard` before Task 5 adds it (verified `projects.py:24-29,93`, 4-field dataclass) -> applied: field, registry wiring and `test_project_runtime_positional_without_dashboard` moved into Task 4; order lines (consistency pass, topology item 0) updated; Task 5 only reads `rt.dashboard`; the admin plan's §5 already expects the field before 4b.
- converge r1: `backend/nya_ball.py` promised but not built, `due_day` UTC vs Pacific (verified `inc3_log.py:50` `pt_date`, `:55` `calendar_date`) -> applied: Task 1 creates `nya_ball.py` with exact signatures (`observed_entry`, `with_nya_since`, `ball_state`, `is_overdue`, `due_day` = UTC calendar day), `tests/test_nya_ball.py` (incl. `T00:00:00Z` -> same date), Step 2 / Step 5 updated; people-directory wording fix recorded as Monday Q12 and `docs/TODO.md` "For Monday" 56a.
- converge r1: new read-only store methods move the fake's generation; mode-switch test cannot re-evaluate (verified `fakes.py:1913-1928,1960-1963`, `add_audit` neutral, `pg_store.py:984-996` a re-set still updates the project row) -> applied: Task 3b adds the four reads to `_GENERATION_NEUTRAL` + contract `test_dashboard_reads_leave_view_generation`; `test_mode_switch_reevaluates_facts` seeds the audit row and calls `set_conditions_mode(pid, "conditions", by)` to move the context part.

Converge r2 (4 findings; each verified against `release/next2` (`pg_store.py:2046-2077` insert sets `first_seen_at` and `became_candidate_at` from the same `%(now)s`; `rfi_rules.py:60-64` `enters_with_nya` True for every new group-1 row) and the internal-columns plan (`person` refused, 400 `type_not_available`); 4 applied):
- converge r2: `waiting_since_estimated` flagged every new RFI inserted with NYA (insert stamp == `first_seen_at` on every first sync, not only onboarding) -> applied: estimated only for a legacy-era stamp or an insert stamp with `received_at` None or `< first_seen_at - INSERT_SETTLE_GAP` (14 h, the no-sync night); `nya_ball.waiting_since_estimated` + `INSERT_SETTLE_GAP`; new `test_new_rfi_inserted_with_nya_not_estimated` (onboarding test kept), Task 4 `test_first_sync_insert_stamp_not_awaiting` extended with a post-onboarding insert; data-quality wording and Release check updated; gap is Q13 / TODO 56b.
- converge r2: plan contradicted itself on the per-engineer path (Task 3b `internal_values_stamp`, Task 4 Person lookup / `extra_key` / value parsing, Task 5 `person=` / `invalid_person_column`, Tasks 6-7 picker / sheet / table) -> applied: binding "Stage-6 engineer scope" block after the consistency pass; stage 6 builds only the constant `no_person_column` answer and `summarize`'s pure engineer parameters (`test_by_engineer_open_workload` kept); the stamp read, Person lookup, `extra_key`, `person_column` / `person=` / 400, engineers map, `directory_labels`, picker, engineer sheet and table and their tests are listed as people-directory Task 9b's (that plan's owner wires them; not edited here); Spec, Task 3b, 4, 5, 6, 7 text updated.
- converge r2: Task 4 Step 1 held Person-column tests that cannot run before people-directory -> applied (with the previous): `test_engineer_breakdown_and_stamp_key` and the view-scope part of `test_engineer_breakdown_without_person_column` moved to people-directory Task 9b; stage 6 keeps the `no_person_column` assertion; `test_internal_values_stamp_moves_on_set_and_clear` moved with the stamp read (Task 3b now adds three neutral reads); Task 5 drops `test_dashboard_invalid_person_column_400`.
- converge r2: the stage 1-6 release would tell PMs to add a Person column they cannot create and mark "Per-engineer summary" done -> applied: page shows the neutral line "Open RFIs per engineer will appear once the people directory is set up." for `no_person_column` (no prompt, no link; Task 7 page test asserts it); Task 7 leaves the TODO backlog item open ("response initials shipped; per-engineer open RFIs with people-directory"); people-directory Task 9b switches the prompt on with the Person type. Default recorded as Q14 / TODO 56c. Also dropped the stale Task 7 "409 `legacy_mode` shows the legacy message" test (consistency pass).
- converge r3: two rules for "came back to NYA" (internal-columns `inc3_log.back_with_nya_since` used `became > first_seen` without `conditions_since`, so a legacy-era stamp read "Back with NYA" in the table but "answered, waiting" on the dashboard; verified `pg_store.py:2046-2049` legacy `became` SQL on release/next2, internal-columns plan :824-840) -> applied: Task 1 moves the rule into `nya_ball.back_with_nya_since` on `observed_entry` (inc3_log copy removed, test moved + legacy/insert cases); new Task 3c puts `conditions_since` in `_base_context` (one read; a mode set moves the `projects` row = context part, `pg_store.py:279-288,984-995`) and switches `_row`; parity test `test_back_with_nya_matches_dashboard_ball`; topology lists 3c; release-note limit extended.
- converge r3: `summary` read the view before the generation and `dashboard_members` read it a second time (verified `views.py:1836-1838`: table reads gen before `_own_view`) -> applied: gen read once, first (after weeks), then `dashboard_view`; `dashboard_members(view, user, gen)` takes it, no own read; test `test_view_edit_between_reads_not_cached_under_new_gen`.
- converge r4.1: Task 3c's `_base_context` read `self.store.conditions_since` is refused by `snapshot_cli.MemoStore` (`"conditions_"` not in `READ_PREFIXES`, verified release/next2 `snapshot_cli.py:858-860,921-928,1131-1133`; `views.py:1289` `_base_context` reads only `get_*` today), so `take` / `gate` / `moves` / `reconcile-log` (retire-legacy gates, Monday live re-check) would raise `read-only snapshot store` -> applied: Task 3c adds `"conditions_since"` to `READ_PREFIXES` in the same commit (name kept: people-directory Task 9b consumes `Store.conditions_since`), `backend/snapshot_cli.py` and `tests/test_snapshot_cli.py` in its Files / commit; tests: `test_take_reads_each_store_method_once` asserts the read, new `test_base_context_reads_are_snapshot_reads`, `test_snapshot_take_builds_after_conditions_since`; other `_base_context` reads checked (all `get_`).
- converge r4.2: Task 1 removed `inc3_log.back_with_nya_since` while `views._row` (internal-columns Task 4) kept calling it until Task 3c, so the Task 1 / 2 / 3 / 3b commits would raise AttributeError on the "Back with NYA" marker and fail the fast suite (working rule 6); the switch cannot move into Task 1 (needs `ctx["conditions_since"]`, Task 3b + 3c) -> applied: Task 1 only adds `nya_ball.back_with_nya_since` + `test_back_with_nya_since_shares_observed_entry` and stages `inc3_log.py` only for the `nya_responses` alias (grep + fast-suite check before commit); Task 3c removes the inc3_log helper, deletes `test_back_with_nya_since_rules` from `tests/test_inc3_log.py` (Files, Step 4 grep, Step 5 stages it) and switches `_row` in one commit.
