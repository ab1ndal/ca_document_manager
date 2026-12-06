# Small Batch (status groups, audit-log guard, small UX items) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Land TODO items #2 (one status-group list), #3 (audit log append-only, migration 17) and the
clearly specified small UX items (Last error wording, ACC client id with Copy, busy-download message,
"Mark all seen" Undo, label on the collapsed filter bar) as one release to `main`. Items that are not
specified well enough to build are listed under "Needs the user" with a proposed answer; they are NOT
built until the user picks.

**Architecture:** (a) `backend/rfi_rules.py` becomes the only place that defines the editor's status
groups; `conditions/fields.py` re-exports it and `app_conditions.py` imports it (its own copy is
deleted). (b) Migration 17 adds one trigger function and two triggers on `audit_log`: a row-level
`BEFORE UPDATE OR DELETE` that always refuses and a statement-level `BEFORE TRUNCATE` that refuses unless
the transaction set `cadocmgr.allow_audit_truncate = 'on'` (only `db.truncate_all`, tests only, sets it).
(c) UX items are small, self-contained changes; the only one with a backend contract change is the
"Mark all seen" Undo (store method `undo_last_seen`, compare-and-set).

**Tech stack:** FastAPI, psycopg 3 / Postgres (local `cadocmgr_test` for PG variants), pytest
(`tests/fakes.py` InMemoryStore + `tests/test_store_contract.py`), React 19 + vitest.

**Branch:** `feat/small-batch` from the integration branch `release/next2` itself (rule 3: the latest
integration branch, not `main`; `release/next2` holds unmerged commits that change `pg_store.py`,
`store.py`, `fakes.py`, `test_store_contract.py`, `app.py`, `conditions_cli.py`, `MainPage.jsx` and add
`frontend/src/hooks/useToast.js`). Migration 17 is this plan's; then internal-columns 18,
instrumentation 19, admin portal 20, people-directory 21 (retire-legacy has none; see "Consistency
pass").

**Step 0 of every task (anchors):** line numbers in this plan were taken from `release/next2` 6b018d8 where
re-checked (2026-12-05), else from `main` 4d92ff4; they are hints only. Before editing, re-find every anchor
with `grep -n` (function / constant name) on the branch and use what grep shows. A named anchor that no
longer exists stops the task (report it), never a guess.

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

**For this plan (stage 1):** branch `feat/small-batch` from `release/next2` (no `release/next3`); the
Task 2 gate is `db.MIGRATIONS[-1][0] == 16` and the plan adds 17; merge back into `release/next2`,
after which retire-legacy A starts. The scratch-database lock-test helper is reused later by
internal-columns (18), instrumentation (19), the admin portal (20) and people-directory
(`make_scratch_db(20, "m21")`); retire-legacy has no migration and no scratch test.

## Cross-plan order and test-database isolation (binding; mirrored in TODO.md by the orchestrator)
- **Integration branch, stacked (consistency pass 2026-12-05):** `release/next2` (already built) ->
  `feat/small-batch` merges into `release/next2` -> retire-legacy A -> B0/B1/B2 -> C1/C2 -> C3 -> D1 ->
  internal-columns -> instrumentation -> admin portal -> response dashboard -> people-directory (after
  Monday) -> import of the Excel logs (own plan, see below); each branches from `release/next2` after
  the previous merged into it. The unattended build only merges into `release/next2`; it never waits
  on a deploy.
- **Migration numbers in build order:** 17 small-batch, 18 internal-columns, 19 instrumentation
  `sync_runs`, 20 admin portal audit index, 21 people-directory (retire-legacy and the dashboard have
  none). Each is still "next free at build time" in the sense that its gate below must hold; a
  mismatch stops the builder, never a renumber (`migrate()` skips any recorded version without
  comparing DDL, so a renumbered migration would silently not run where the other number was applied). A plan's migration
  task starts only when the branch it rebases onto ends at its predecessor:
  `poetry run python -c "from backend import db; assert db.MIGRATIONS[-1][0] == N-1"` on the rebased
  branch (for this plan N = 17: `== 16`). Each plan adds a Postgres `test_migration_N_objects_exist`
  (this plan: Task 2).
- **PRs to `main` are user steps (you):** merging to `main` deploys, so it needs the user's OK. The PRs
  go to `main` after Monday in the same order as the merges into `release/next2` (release/next2 content
  first, then small-batch, then retire-legacy, internal-columns, ...); since the order is the same the
  migration numbers stay valid.
  Each plan's Release section lists its PR as a (you) step.
- **Excel-log import (not this plan):** a separate plan, placed after people-directory (it maps Engr
  initials to people). The orchestrator owns writing it; see the open question in "Needs the user".
  `backend/views.py` and `backend/runtime.py` are
  treated as hot across plans (one branch editing them at a time). Each later branch rebases onto the
  previous merge before its own PG runs.
- **Task 0 first (prep commit):** the `truncate_all` change of Task 2 (the `SET LOCAL` of the GUC and the
  test-database-name refusal) lands as its own commit on the integration branch **before** any branch
  applies migration 17 to any database. Before migration 17 it is a no-op (an unknown dotted GUC is just
  set). Every open branch and worktree (`plan/internal-columns`, people, retire, Codex worktrees under
  `.claude/worktrees/`) rebases onto that commit before its next PG run. See Q8 on whether it also goes to
  `main` as a separate PR.
- **One test database per plan worktree:** a full PG suite wipes its database for each test, so two plans
  must never share one. Each plan worktree runs its PG tests against its own database
  (`cadocmgr_test_smallbatch`, `cadocmgr_test_retire`, `cadocmgr_test_internal`, `cadocmgr_test_instr`
  (instrumentation; its plan names it), `cadocmgr_test_admin`, `cadocmgr_test_dashboard`,
  `cadocmgr_test_people`),
  created once **as the app role** (it has `CREATEDB`, `backend/local_db.py:167`; no superuser and no
  password prompt): `PGPASSWORD=<PG_PASSWORD of the main checkout's .env.local> createdb -h localhost
  -p <PG_PORT of that file> -U cadocmgr_app cadocmgr_test_smallbatch` (skip if `psql -l` already lists it).
  Plan worktrees under `.claude/worktrees/` have no `.env.local` of their own (gitignored; without it
  `PG_HOST` falls back to the Azure default and `pg_guard` refuses), and agent Bash calls keep no
  exported variables, so **every** PG command passes both variables inline, never exported:
  `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local
  PG_TEST_DB=cadocmgr_test_smallbatch poetry run pytest tests/<file>.py` (no `-n`). The fast suite runs
  with neither variable (`poetry run pytest -n auto`; conftest refuses `PG_TEST_DB` in the environment
  with `-n`). Below, "PG run" means exactly that prefix. The names match `db.TEST_DB_PATTERN` (Task 2),
  so `truncate_all` and the trigger accept them. Within one plan, still only one PG run at a time.
- **`_NO_PREWARM` edits:** each plan appends its alternative to the regex as it is at rebase time (never
  restates the whole literal), and adds its new route paths to the parametrized
  `test_no_prewarm_routes` (Task 3) so a lost entry fails a test.

## Global constraints
- CLAUDE.md working rules: migrations append-only, expand-only (`tests/test_migrations_lint.py`);
  migration-list tests (`list(range(1, 17))` in `tests/test_store_contract.py`, found with
  `grep -n 'list(range(1, 17))' tests/test_store_contract.py`: 4 places on release/next2, never a
  hard-coded line list; the `[:9] == list(range(1, 10))` line stays) bumped to `list(range(1, 18))` in the
  same commit as the migration; afterwards the same grep for `17))` returns nothing.
- Hot files (`backend/db.py`, `backend/pg_store.py`, `backend/store.py`, `tests/fakes.py`,
  `tests/test_store_contract.py`): touched only by Task 2 and Task 3, which run one after the other.
  `backend/app.py` and `tests/test_app.py` are not on the hot list but Tasks 3, 4 and 5 all edit them:
  run those three sequentially too (or let one agent do 3-5).
- Commit only on a green fast suite: `poetry run pytest -n auto` (`PG_TEST_DB` not in the environment).
  Per task also the Postgres variants of touched test files as a PG run (`ENV_FILE=<main checkout>/.env.local
  PG_TEST_DB=cadocmgr_test_smallbatch poetry run pytest tests/<file>.py`, no `-n`). Every
  `poetry run pytest tests/...` below without `-n` means that PG-run form, but every PG command in a step is
  written out with the full prefix and `-rs`; a skipped `db` or `timing` test in a PG run fails the step
  (worktrees have no `.env.local`, so a lost prefix makes `pg_store` skip and the step look green). Frontend: `cd frontend && npm test -- <file>` and `npm run lint`.
- Loud failures: nothing silently dropped. No ids in UI except the APS client id (Task 5), which is a
  value the ACC account admin must paste into ACC; it is labelled for that purpose and nothing else.
- Frontend tasks (5, 6, 7) use the impeccable + taste skills (invoke both before writing JSX).
- No dormant pushes: everything below is switched on when merged; gated items stay out of the branch.
- Review tier: release (one Codex + one Claude review in parallel, once, on the complete branch); full
  Postgres suite once, in the background, while the review runs.

## Review focus
1. Migration 17 never blocks a legitimate write: enumerate the audit-row paths again from the diff
   (`grep -rn "audit_log" backend scripts tests`); only `INSERT` and `SELECT` may remain.
2. `truncate_all` still empties a test DB that has migration 17 (every PG test depends on it).
3. Undo of "Mark all seen" can never move another tab's/newer mark (compare-and-set on the exact stored
   cutoff) and never moves a cutoff forward.
4. `truncate_all` and the trigger bypass work only on `*_test` / `*_test_<suffix>` databases; migration 17
   carries `SET LOCAL lock_timeout`.
5. The seen route's `cutoff` is the stored value and `undoable` is false when nothing moved; `seen/undo`
   is in `_NO_PREWARM`.
6. Status groups: the schema response for a project whose catalog has an unknown status code still
   lists it (under "Other"), never drops it.

---

## Audit-row path inventory (done while planning; re-verify in Task 2 Step 1)

Every statement that can change or remove `audit_log` rows, on 2026-12-05 (`plan/internal-columns`,
same code as `main` 4d92ff4):

| Path | What it does to `audit_log` | Decision |
|---|---|---|
| `pg_store.py:667-671` `_audit` | `INSERT` only | allowed |
| `db.py:499-503` migration 12 `_PIN_LEGACY_RECEIVED` | `INSERT` only (already applied everywhere) | allowed |
| `pg_store.py:954` `list_audit` | `SELECT` | allowed |
| `pg_store.py:636-664` `unregister_existing` | deletes from `_CAT_TABLES`, `views`, `highlight_rules`, `projects`, `oauth_states`; **not** `audit_log` (no FK from `audit_log.project_id`, `db.py:303-306`), then inserts `project_unregistered` | unaffected |
| `pg_store.py:732-765` `set_platform_project` | deletes `people`, `attachment_crawl`, `rfi_derived`, `history_attempts`, `attribute_labels`, `_CAT_TABLES`, `app_config` prefixes; **not** `audit_log` | unaffected |
| other `DELETE FROM` in `pg_store.py` (396, 403-404, 443, 555, 566, 657, 899, 1143, 1249, 1275, 1997) | oauth_states, acc_credentials, project_members, views, highlight_rules, view_decisions | unaffected |
| `db.py:694-707` `truncate_all` (tests only, `tests/conftest.py:143`) | `TRUNCATE` of every table in the schema, `audit_log` included | **bypass**: sets `SET LOCAL cadocmgr.allow_audit_truncate = 'on'` in the same transaction; refuses outright unless `current_database()` matches `TEST_DB_PATTERN`, and the trigger checks the same pattern (a mis-pointed call on `cadocmgr` / `cadocmgr_dev` is refused twice) |
| `local_db.py:516-536` refresh scrub | `DELETE` only from `SCRUB_TABLES = ("acc_credentials", "oauth_states")` (`local_db.py:56`); `audit_log` is only counted (`COUNT_TABLES`) | unaffected |
| `local_db.py:485-486, 506` refresh | `DROP DATABASE ... WITH (FORCE)` + recreate, then `pg_restore` | unaffected (DROP DATABASE fires no triggers; `pg_restore` loads data with COPY = INSERT, and triggers are created in the post-data section after the data) |
| `docs/runbooks/restore.md` (PITR, `pg_restore`) | new server / database, COPY | unaffected |
| no project delete route exists (`DELETE FROM projects` only in `unregister_existing`) | | n/a |
| no `UPDATE audit_log` anywhere; no FK `ON DELETE CASCADE` into `audit_log` | | n/a |

**Roles.** Locally the app connects as `cadocmgr_app`, the owner of every table. On Azure the managed
identity `cadocmgr-api` runs with `SET role = 'cadocmgr_owner'` (`docs/deploy/azure.md:214-220`), the
owner. An owner can `DISABLE TRIGGER` / `DROP TRIGGER`; superusers can also use
`session_replication_role = replica`. So the trigger is a guard against code bugs and ad-hoc mistakes,
not against a malicious owner. The privilege layer (separate migrate/owner role and a runtime role with
only `INSERT, SELECT` on `audit_log`, finding P5 in `2026-12-04-quality-findings.md`) needs Azure role
changes: **(you)**, out of this plan.

Research basis (web, 2026-12-05): row-level triggers never fire on `TRUNCATE`, so the TRUNCATE guard
must be a separate `FOR EACH STATEMENT` trigger; a DELETE/UPDATE test must run against a table that has
rows (a row trigger does not fire when nothing matches); TRUNCATE is transactional, so tests can run it
in a transaction and roll back. Sources: faizahmed.in "Append-Only Audit Logs in Postgres: Your Trigger
Misses TRUNCATE"; dev.to "Stop Trusting the App: Enforcing Append-Only at the Database Layer";
PostgreSQL wiki "Audit trigger".

---

## Task 1: One status-group list

**Files**
- Modify: `backend/rfi_rules.py` (add `STATUS_GROUPS` after `IGNORED_STATUSES`, line ~24)
- Modify: `backend/conditions/fields.py:38-46` (replace the literal with an import; keep the name in
  `__all__`, line 29)
- Modify: `backend/app_conditions.py:78-84` (delete the local `STATUS_GROUPS`), import from
  `backend.rfi_rules`; the use at `:492-493` stays as written
- Test: `tests/test_conditions_fields.py:161` (keep), `tests/test_app_conditions.py:622` (extend), new
  `tests/test_rfi_rules_status_groups.py`, new `tests/test_frontend_status_labels.py`

**Interfaces**
```python
# backend/rfi_rules.py
# Condition-editor status groups (piece 4 wording), in display order. Every ACC status code the app
# knows (acc.fields.STATUS_OPTIONS) is in exactly one group; a code outside them is shown under
# "Other" by the schema route, never dropped.
STATUS_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Open", OPEN_STATUSES),
    ("Answered", ("answered", "answeredManager", "answeredRev1", "answeredRev2")),
    ("Closed", ("closed",)),
    ("Void", ("void",)),
    ("Draft", ("draft",)),
    ("Submitted", ("submitted",)),
    ("Rejected", ("rejected",)),
)
```
`backend/store.py` is NOT changed (hot file; nothing needs `backend.store.STATUS_GROUPS`).
`app_conditions.py` imports `from backend.rfi_rules import STATUS_GROUPS` (rfi_rules imports only
`rfi_columns`, so there is no cycle).

Frontend check (done while planning): there is no frontend copy of the groups. The editor reads
`schema.statusGroups` (`frontend/src/lib/conditions.js:235`, `:416`). The only frontend status copy is
the label map `frontend/src/lib/labels.js:6-19` (names, not groups), pinned by a drift test below.

**Behaviour change (intended):** today the editor shows Draft, Submitted and Rejected under "Other"
(app_conditions has only 4 groups); afterwards each has its own group, in the TODO's order. Stored
conditions are unchanged (values are status codes, not group names); no view result changes.

- [ ] **Step 1: Failing tests**
  - `tests/test_rfi_rules_status_groups.py`:
    - `test_status_groups_cover_every_known_status_once`: union of ids == `{i for i, _ in STATUS_OPTIONS}`,
      no duplicates, names == `["Open", "Answered", "Closed", "Void", "Draft", "Submitted", "Rejected"]`.
    - `test_open_group_is_open_statuses`: `dict(STATUS_GROUPS)["Open"] == OPEN_STATUSES`.
    - `test_terminal_and_non_terminal_are_grouped`: every id in `TERMINAL_STATUSES + NON_TERMINAL_STATUSES`
      is in some group (drift guard if a status is added to one list only).
    - `test_one_definition`: `backend.conditions.fields.STATUS_GROUPS is backend.rfi_rules.STATUS_GROUPS`
      and `backend.app_conditions.STATUS_GROUPS is backend.rfi_rules.STATUS_GROUPS`.
  - `tests/test_app_conditions.py`:
    - extend `test_schema_names_and_ids` (`:622`): `[g["name"] for g in s["statusGroups"]] ==
      ["Open", "Answered", "Closed", "Void", "Draft", "Submitted", "Rejected"]` and no "Other".
    - `test_schema_unknown_status_code_listed_under_other`: `monkeypatch.setattr(app_conditions,
      "STATUS_OPTIONS", STATUS_OPTIONS + (("inReview", "In review"),))`; the schema has a last group
      "Other" with `[{"id": "inReview", "name": "In review"}]`.
  - `tests/test_frontend_status_labels.py::test_labels_js_matches_status_options`: read
    `frontend/src/lib/labels.js`, extract the `const STATUS = {...}` block with a regex
    (`(\w+): "([^"]+)"`), assert it equals `{i.lower(): n for i, n in STATUS_OPTIONS}`. Pure file read,
    no node needed.
- [ ] **Step 2: Run, see them fail:** `poetry run pytest tests/test_rfi_rules_status_groups.py
  tests/test_app_conditions.py -k "status or schema" tests/test_frontend_status_labels.py -n 0`
  (`test_one_definition` and the 7-name assertion fail).
- [ ] **Step 3: Implement** the three edits above.
- [ ] **Step 4: Run** `poetry run pytest -n auto` (green); no Postgres variant needed (no store code).
- [ ] **Step 5: Commit** `refactor(conditions): one status-group list in rfi_rules`.

**What can go wrong**
- *Import cycle* (`conditions.fields` -> `rfi_rules` -> `rfi_columns`): checked, `rfi_columns` imports
  neither; `test_one_definition` imports all three modules and fails loudly on a cycle.
- *A status code only the catalog knows* (ACC adds a status): it is not in `STATUS_OPTIONS`, so the
  catalog-names merge at `app_conditions.py:489-491` adds it to `names` and the "Other" group keeps it
  visible (test above). Loud, not dropped.
- *Users may pick "Draft" or "Void" in a view condition and see nothing*: views ignore void/draft RFIs
  (`rfi_rules.is_ignored`). This is already true today (they were under "Other"); see "Needs the user"
  Q4 for an optional hint. Not changed here.
- *`conditions/fields.py:47` `CLOSED_STATUSES = ("closed", "void")`* (used by "overdue" and days open)
  differs from `TERMINAL_STATUSES` (adds "rejected"). Not a status-group list, so not merged here;
  logged as Q5.

---

## Task 2: Migration 17 — audit log append-only (hot files: `db.py`, `test_store_contract.py`)

**Files**
- Modify: `backend/db.py` (new `_MIGRATION_AUDIT_APPEND_ONLY` after `_MIGRATION_HISTORY_ATTEMPTS`
  (~line 625), `(17, _MIGRATION_AUDIT_APPEND_ONLY)` in `MIGRATIONS` (line 645), `truncate_all`
  (lines 694-707), a module constant `AUDIT_TRUNCATE_GUC = "cadocmgr.allow_audit_truncate"`)
- Modify: `tests/test_store_contract.py` (4x `list(range(1, 17))` -> `list(range(1, 18))`; new
  `test_migration_17_audit_append_only_shape`)
- Modify: `tests/test_db.py:45-60` (the fake connection now sees the `SET LOCAL` statement)
- Create: `tests/test_audit_log_guard.py` (Postgres only, `pytest.mark.db`, uses the `pg_store` fixture
  from `tests/conftest.py:115`; its two scratch-DB tests use `tests/scratch_db.py`)
- Create: `tests/scratch_db.py` (shared `scratch_db_name` + `make_scratch_db`, reused by the people and
  retire lock tests) and `tests/test_scratch_db.py` (fast-suite shape tests)
- `tests/test_migrations_lint.py`: unchanged (`GRANDFATHERED_THROUGH = 16`; 17 must pass the lint)
- Modify (Task 0): `tests/pg_guard.py`, `tests/test_pg_guard.py`, `tests/conftest.py:142-143`
  (`import re` in `db.py` if missing)
- Modify: `CLAUDE.md` (Architecture `db.py` bullet: "audit_log is append-only (migration 17 trigger;
  only `truncate_all` may TRUNCATE it, via `SET LOCAL cadocmgr.allow_audit_truncate`, and only in a
  database named `*_test` / `*_test_<suffix>`; `PG_TEST_DB` must match that name)")

**Interfaces**
```python
# backend/db.py
AUDIT_TRUNCATE_GUC = "cadocmgr.allow_audit_truncate"
# Test database names: "<anything>_test" or "<anything>_test_<suffix>" (per-plan test DBs). Used by
# truncate_all (Python, re.fullmatch on current_database()) and, as the same literal, by the trigger.
TEST_DB_PATTERN = "^[a-z0-9_]*_test(_[a-z0-9_]+)?$"

def is_test_db_name(name: str) -> bool:
    return re.fullmatch(TEST_DB_PATTERN, name) is not None

# Migration 17: audit_log is append-only. UPDATE and DELETE are refused per row; TRUNCATE (which fires
# no row triggers) per statement, unless the transaction set cadocmgr.allow_audit_truncate = 'on' AND
# the database is a test database (db.truncate_all). A guard against code mistakes: the table owner
# can still disable it. Additive: no column, no data change. lock_timeout: CREATE TRIGGER takes SHARE
# ROW EXCLUSIVE on audit_log; behind an open transaction of the old instance it would queue every
# audited INSERT behind it with no limit (migrate runs with statement_timeout = 0). With 5 s the
# attempt fails cleanly (transaction rolled back, advisory lock released in migrate's finally) and
# DbState retries (runtime.py:431-441).
_MIGRATION_AUDIT_APPEND_ONLY = """
SET LOCAL lock_timeout = '5s';

CREATE FUNCTION audit_log_append_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'TRUNCATE'
       AND current_setting('cadocmgr.allow_audit_truncate', true) = 'on'
       AND current_database() ~ '^[a-z0-9_]*_test(_[a-z0-9_]+)?$' THEN
        RETURN NULL;
    END IF;
    RAISE EXCEPTION 'audit_log is append-only: % refused', TG_OP
        USING ERRCODE = 'P0001',
              HINT = 'Audit rows are never changed or removed.';
END;
$$;

CREATE TRIGGER audit_log_no_update_delete BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_log_append_only();
CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION audit_log_append_only();
"""

def truncate_all(pool) -> None:
    with pool.connection() as conn:
        name = conn.execute("SELECT current_database()").fetchone()[0]
        if not is_test_db_name(name):
            raise RuntimeError(f"truncate_all refused: {name!r} is not a test database "
                               "(name must end in _test or _test_<suffix>)")
        tables = [...]  # unchanged
        if tables:
            # audit_log refuses TRUNCATE unless this transaction allows it (migration 17)
            conn.execute(f"SET LOCAL {AUDIT_TRUNCATE_GUC} = 'on'")
            conn.execute(sql.SQL("TRUNCATE {}")...)  # unchanged
```
Notes: `current_setting(name, true)` returns NULL when the GUC was never set and `''` after a
transaction that set it ended, so the test is `= 'on'`, never `IS NOT NULL`. `SET LOCAL` needs a
transaction: `pool.connection()` is not autocommit (`db.py:114`, psycopg default), the block commits at
exit, so the setting lives exactly as long as the TRUNCATE's transaction. Custom dotted GUCs can be set
by any role (no superuser needed), locally and on Azure flexible server. Even a session-level `SET`
(which would stay on a pooled connection: the pool's `_reset`, `db.py:61`, only releases advisory
locks) cannot open the bypass on `cadocmgr` / `cadocmgr_dev`, because the trigger also checks the
database name. `SET LOCAL lock_timeout` works inside the migration because `migrate` runs each
migration in `conn.transaction()` (`db.py:676`) and the DDL string has no parameters (psycopg sends a
multi-statement string as one simple query, like migrations 1-16).

**Task 0 (prep commit, before everything else; see "Cross-plan order"):** only the `truncate_all`
change (`is_test_db_name`, `TEST_DB_PATTERN`, `AUDIT_TRUNCATE_GUC`, the `SET LOCAL`, the name
refusal), its `tests/test_db.py` updates, `test_truncate_all_refused_on_non_test_db`, the `pg_guard`
name check and the conftest message below. No migration. Commit `test(db): truncate_all only on test
databases; allow audit truncate`. Every open branch rebases onto it before migration 17 exists anywhere.
- `tests/pg_guard.py::pg_test_db` and `check_resolved`: refuse a `PG_TEST_DB` that does not match
  `db.TEST_DB_PATTERN` with a clear message (before connecting; today any plain name passes).
  Tests in `tests/test_pg_guard.py`: `cadocmgr_test`, `cadocmgr_test_smallbatch` accepted; `cadocmgr_dev`,
  `cadocmgr`, `mytests` refused.
- `tests/conftest.py:142-143`: wrap `db.truncate_all(pool)`; on `psycopg.errors.RaiseException` whose
  text contains `append-only: TRUNCATE refused`, `pytest.fail("audit_log refused TRUNCATE: this test
  database has migration 17 but this checkout's truncate_all predates it. Rebase onto the integration
  branch, or use your own PG_TEST_DB (see docs/runbooks/local-db.md).")`. (It can only help branches that
  already have Task 0; that is why Task 0 lands first and the order above is binding.)

- [ ] **Step 1: Re-verify the inventory** from the branch: `grep -rn "audit_log" backend scripts tests`
  and `grep -rn --include=*.py -E "DELETE FROM|TRUNCATE|UPDATE " backend scripts | grep -v "^[^:]*:[0-9]*:\s*#"`
  (recursive `--include`, never a `**` glob: Git Bash has no `globstar`; `rg` is not on PATH there,
  agents may use the Grep tool instead); any new path that writes to `audit_log` other than INSERT stops the task (report it).
- [ ] **Step 2: Failing tests**
  - `tests/test_store_contract.py::test_migration_17_audit_append_only_shape`: `db.MIGRATIONS[16] ==
    (17, db._MIGRATION_AUDIT_APPEND_ONLY)`; `[v for v, _ in db.MIGRATIONS] == list(range(1, 18))`;
    `test_migrations_lint.problems(db._MIGRATION_AUDIT_APPEND_ONLY) == []`; the SQL contains
    `BEFORE UPDATE OR DELETE ON audit_log`, `FOR EACH ROW`, `BEFORE TRUNCATE ON audit_log`,
    `FOR EACH STATEMENT`, `db.AUDIT_TRUNCATE_GUC` and `db.TEST_DB_PATTERN` (so the constants and the SQL
    cannot drift), and starts with `SET LOCAL lock_timeout` (`test_migration_17_sets_lock_timeout`).
    Bump the existing `list(range(1, 17))` found by grep (4 on release/next2).
  - Step 2 starts only after the predecessor check from "Cross-plan order" passes
    (`db.MIGRATIONS[-1][0] == 16` on the branch).
  - `tests/test_db.py` fake first (Task 0): `_Rows` gains `fetchone()` (first row or None); `_Conn`
    takes `dbname="cadocmgr_test"` and answers by query text, not by call position: a query containing
    `current_database()` returns `_Rows([(self.dbname,)])`, one containing `pg_tables` returns the table
    rows, anything else `_Rows([])`. Then `tests/test_db.py::test_is_test_db_name` (accepts
    `cadocmgr_test`, `cadocmgr_test_smallbatch`; refuses `cadocmgr`, `cadocmgr_dev`, `cadocmgr_testing`,
    `test`), and `test_truncate_all_refused_on_non_test_db` (`_Conn([...], dbname="cadocmgr_dev")`:
    `RuntimeError`, exactly 1 statement executed (the `current_database()` lookup), no SET, no TRUNCATE).
  - **Shared scratch-database helper `tests/scratch_db.py`** (new file, not a fixture module; imported by
    small-batch's lock tests and later by people-directory's migration-19 and retire-legacy's migration-20
    lock tests, which never copy it). It holds no state between tests: each call builds, migrates and drops
    its own database, so no outcome depends on test order or on which tests share a module.
    - `scratch_db_name(test_db: str, suffix: str = "") -> str`: strip the `_test` part,
      `re.sub(r"_test(?=(_|$))", "_guard", test_db, count=1)`, then append `_<suffix>` when given
      (`[a-z0-9]{1,12}`, else `ValueError`): `cadocmgr_test` -> `cadocmgr_guard`,
      `cadocmgr_test_smallbatch` + `m17` -> `cadocmgr_guard_smallbatch_m17`, `cadocmgr_test_people` + `m21`
      -> `cadocmgr_guard_people_m21`. The name derives from the worktree's own `PG_TEST_DB`, so two
      worktrees running PG suites at once never drop each other's scratch database (R2-1), and the suffix
      keeps two callers in one worktree apart. A name without `_test` raises `ValueError`.
    - `@contextlib.contextmanager make_scratch_db(upto: int | None, suffix: str) -> Iterator[ConnectionPool]`,
      called only from **function**-scoped code (a test body or a function-scoped fixture), never from a
      module/session fixture:
      1. Skip (`pytest.skip`) unless `PG_TEST_DB` is set (`os.environ`, set by `pytest_configure`). Env
         inside `pytest.MonkeyPatch.context()`: `setenv("TOKEN_ENC_KEYS", fx.TEST_TOKEN_KEY)`,
         `resolved = Settings.from_env(require_entra=False)`, `pg_guard.check_resolved(test_db, resolved)`
         (same local-host checks as conftest). It does not use `pg_store` or `monkeypatch`.
      2. `name = scratch_db_name(test_db, suffix)`; assert `not db.is_test_db_name(name)` and
         `name != resolved.pg_db` before any DDL (the bypass test needs a non-test name; live/dev names are
         never touched).
      3. Admin connection: `psycopg.connect(conninfo, autocommit=True, **kwargs)` from
         `db._conninfo_and_auth(dataclasses.replace(resolved, pg_db="postgres"), "-c TimeZone=UTC")` (the
         helper `db.make_pool` uses, `backend/db.py:80`; `CREATE/DROP DATABASE` cannot run in a
         transaction); as `cadocmgr_app` (CREATEDB): `DROP DATABASE IF EXISTS <name> WITH (FORCE)` (only its
         own derived name, `psycopg.sql.Identifier`), `CREATE DATABASE <name>` (skip with a reason naming
         CREATEDB if the role lacks it). Pool: `db.make_pool(dataclasses.replace(resolved, pg_db=name),
         max_size=2)`.
      4. Migrate: with `upto` an int, `with pytest.MonkeyPatch.context() as mp: mp.setattr(db,
         "MIGRATIONS", db.MIGRATIONS[:upto]); db.migrate(pool)` (`migrate(pool)` has no version parameter);
         the patch is **undone when that `with` ends, before the helper yields**, so no other code (later
         `pg_store` tests, the next migrate) ever sees the cut list. `upto=None` = the full list. After
         migrating, assert `SELECT max(version) FROM schema_migrations` equals `db.MIGRATIONS[upto-1][0]`
         (or `db.MIGRATIONS[-1][0]` for `None`).
      5. `yield pool`; in `finally`: `pool.close()`, then `DROP DATABASE <name> WITH (FORCE)`.
    - Shape tests (fast suite, no DB) in `tests/test_scratch_db.py`: `test_scratch_db_name` (the mappings
      above; each result fails `db.is_test_db_name`; no `_test` and a bad suffix raise `ValueError`), and
      `test_make_scratch_db_restores_migrations` (monkeypatch `psycopg.connect`, `db.make_pool`,
      `db.migrate` with fakes and set `PG_TEST_DB`: inside `migrate` the list is cut; once the context
      manager has yielded, `db.MIGRATIONS is` the original list object again).
    Scratch tests in `tests/test_audit_log_guard.py` (any order; each builds its own database):
    - `test_migration_17_waits_at_most_lock_timeout`: `with make_scratch_db(16, "m17") as pool:` connection
      A opens a transaction holding `LOCK audit_log IN ROW EXCLUSIVE MODE`; on B, `with
      conn.transaction(): conn.execute(db._MIGRATION_AUDIT_APPEND_ONLY)` raises
      `psycopg.errors.LockNotAvailable` within ~6 s; afterwards `pg_trigger` has no trigger on `audit_log`
      and `pg_proc` no `audit_log_append_only`. Mark `timing` if it proves flaky.
    - `test_bypass_refused_on_a_non_test_database`: `with make_scratch_db(None, "bypass") as pool:` (its own
      fully migrated scratch DB, 17 included), insert one audit row, then a session-level `SET
      cadocmgr.allow_audit_truncate = 'on'` followed by `TRUNCATE audit_log` raises; the row is still there.
    - `test_scratch_tests_do_not_leak_migrations` (`pg_store`): `db.MIGRATIONS[-1][0] == 17` and the test
      database's `schema_migrations` contains 17; passes in any position (catches a cut list left patched).
    - Cross-plan: internal-columns (`make_scratch_db(17, "m18")`, if it adds a lock test),
      instrumentation (`make_scratch_db(18, "m19")`), admin portal (`make_scratch_db(19, "m20")`) and
      people Task 2 (`make_scratch_db(20, "m21")`) import this helper (retire-legacy has no migration); the people plan's fixed name `cadocmgr_peoplelockcheck` and any copied fixture are
      replaced by it (those plans' owners edit their text; recorded as R3-1).
  - `tests/test_db.py`: rename/extend `test_truncate_all_empties_every_table_in_the_schema_but_migrations`
    to expect **four** statements in this order: `current_database()`, the pg_tables lookup,
    `SET LOCAL cadocmgr.allow_audit_truncate = 'on'`, TRUNCATE; `test_truncate_all_with_no_data_tables_runs_nothing`
    now expects **2** statements (`current_database()`, lookup; no SET, no TRUNCATE).
  - `tests/test_audit_log_guard.py` (all `@pytest.mark.db`, fixture `pg_store`; the store's pool is
    `pg_store._pool`):
    - `test_migration_17_objects_exist`: on the migrated test database, `pg_trigger` lists
      `audit_log_no_update_delete` and `audit_log_no_truncate` on `audit_log` (not internal, enabled
      `tgenabled = 'O'`) and `pg_proc` has `audit_log_append_only`; `schema_migrations` contains 17.
    - `test_audit_insert_and_read_still_work`: `pg_store.create_project(...)` (any audited write) then
      `list_audit` returns the row.
    - `test_audit_update_refused`: insert one row (an audited write), then in a fresh connection
      `UPDATE audit_log SET action = 'x'` raises `psycopg.errors.RaiseException` with
      "append-only: UPDATE refused"; the row is unchanged afterwards.
    - `test_audit_delete_refused`: same with `DELETE FROM audit_log` (table must have a row: a row
      trigger does not fire on zero rows).
    - `test_audit_truncate_refused_without_the_setting`: `TRUNCATE audit_log` raises; rows still there.
    - `test_audit_truncate_refused_when_setting_is_not_on`: `SET LOCAL cadocmgr.allow_audit_truncate =
      'off'` then TRUNCATE raises.
    - `test_truncate_all_still_empties_audit_log`: after an audited write, `db.truncate_all(pool)`;
      `SELECT count(*) FROM audit_log` = 0.
    - `test_setting_does_not_leak_past_the_transaction`: in one connection, a transaction with the
      `SET LOCAL` + TRUNCATE commits; the next transaction on the same connection: TRUNCATE raises
      (pooled connections never carry the bypass).
    - `test_unregister_existing_keeps_audit_rows`: run the existing unregister flow (copy the setup of
      the `unregister_existing` contract test) and assert it succeeds and the earlier audit rows remain
      (proves the delete loops never reach `audit_log`).
    - `test_set_platform_project_change_keeps_audit_rows`: a platform-project change on a project without
      data succeeds (its DELETE loop runs) and audit rows remain.
- [ ] **Step 3: Run, see them fail** (PG run, prefix written out, no `-n`, `-rs` lists skip reasons):
  `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local
  PG_TEST_DB=cadocmgr_test_smallbatch poetry run pytest -rs tests/test_audit_log_guard.py
  tests/test_scratch_db.py tests/test_db.py tests/test_store_contract.py -k "migration or audit or truncate
  or scratch"`. They must **fail**, not skip: a skipped `db` test here means the prefix was lost.
- [ ] **Step 4: Implement** migration, `MIGRATIONS` entry, constant, `truncate_all`, CLAUDE.md line.
- [ ] **Step 5: Run** `poetry run pytest -n auto` (green), then the Postgres variants, prefix written out
  (no `-n`; ~4 min):
  `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local
  PG_TEST_DB=cadocmgr_test_smallbatch poetry run pytest -rs tests/test_audit_log_guard.py
  tests/test_scratch_db.py tests/test_db.py tests/test_migrations_lint.py tests/test_store_contract.py`.
  Any skipped `db` or `timing` test in this run (shown by `-rs`) fails the step; a skip naming CREATEDB is
  reported to the orchestrator as a blocker, never counted as a pass.
- [ ] **Step 6: Commit** `feat(db): migration 17 makes audit_log append-only`.

**What can go wrong**
- *Every Postgres test breaks* if `truncate_all` and the migration land in different commits: they are
  one commit; `test_truncate_all_still_empties_audit_log` catches it.
- *A mis-pointed `truncate_all`* (CLI, REPL, wrong `ENV_FILE`): refused by name before any statement,
  and the trigger refuses `audit_log` anyway on a non-test database. Tested both ways.
- *Deploy blocked by a long transaction:* `lock_timeout = '5s'` in the migration; the failed attempt
  rolls back and `DbState` retries; `/api/health` reports `db:false` meanwhile (loud, not stuck).
- *Shared local test DB across branches:* once `cadocmgr_test` has migration 17, a branch WITHOUT the
  new `truncate_all` (e.g. an older worktree, the internal-columns branch before it rebases) fails every
  PG test at the TRUNCATE with "append-only: TRUNCATE refused". Primary prevention: Task 0 lands first
  and every open branch rebases onto it; each plan uses its own `PG_TEST_DB` (see "Cross-plan order").
  Fallback only, in `docs/runbooks/local-db.md` (Task 8): "TRUNCATE refused on
  audit_log = your branch predates migration 17: rebase onto `release/next2`; or, to run the old branch
  anyway, as `cadocmgr_app` (the database owner; no superuser needed) run `DROP DATABASE cadocmgr_test WITH (FORCE)`, then
  `poetry run python scripts/local_db_setup.py` (it only creates a missing database,
  `local_db.py:302-309`; the old branch then migrates it to its own last version; a newer branch later just migrates it
  to 17 again)".
- *Deploy window:* the old app keeps running while the new one migrates; the old code only INSERTs into
  `audit_log` (inventory), so it keeps working. `CREATE TRIGGER` takes a SHARE ROW EXCLUSIVE lock on
  `audit_log` for milliseconds when no transaction holds a conflicting lock; behind a long open
  transaction it gives up after 5 s (`lock_timeout`) instead of queuing every audited INSERT behind it.
- *Rollback to pre-17 code:* the triggers stay (migrations have no down step); old code never updates or
  deletes audit rows, so nothing breaks.
- *Migration re-run / name clash:* `schema_migrations` guarantees one run; a pre-existing function named
  `audit_log_append_only` does not exist (checked: `grep -rn audit_log_append_only` empty). Plain
  `CREATE` (not `CREATE OR REPLACE`) so a clash fails loudly instead of replacing someone's function.
- *Restores:* `pg_restore` creates triggers after loading data (post-data section); PITR copies the
  server. Neither UPDATEs/DELETEs audit rows. A restore into a fresh DB that is then migrated by the app
  skips 17 (already recorded). OK.
- *A future feature needs to purge audit rows* (privacy request, retention): the trigger refuses; that
  feature must come with its own migration (e.g. a SECURITY DEFINER purge function checked in the
  trigger) and the user's OK. Noted in CLAUDE.md so nobody "fixes" it by dropping the trigger.
- *Error surfacing:* if a code bug ever UPDATEs `audit_log`, the request fails with 500 and the log shows
  "audit_log is append-only: UPDATE refused" — loud by design.

---

## Task 3: "Mark all seen" Undo — backend (hot files: `store.py`, `pg_store.py`, `fakes.py`, `test_store_contract.py`; after Task 2)

Today `set_last_seen` only moves forward (`GREATEST`, `pg_store.py:2534-2541` on release/next2; fake `tests/fakes.py:1487-1492`),
so Undo needs a server-side restore. The client must not be trusted to move a mark forward or to undo
a newer mark (another tab, a second click).

**Files**
- Modify: `backend/store.py:1605-1607` (protocol: `set_last_seen` returns the previous value; new
  `undo_last_seen`)
- Modify: `backend/pg_store.py:2557-2564`, `tests/fakes.py:1487-1492`
- Modify: `backend/views.py:2462-2481` (`mark_seen`, `mark_seen_view`, `_set_seen` return
  `{"previous": iso|None, "cutoff": iso}`; new `undo_seen(view, user, cutoff, previous, *, project=None,
  saved=None) -> bool` resolving the same key as `mark_seen`/`mark_seen_view`)
- Modify: `backend/app.py:206-207` (`SeenUndoBody`), `:1006-1018` (seen route returns
  `{"ok": True, "previous": ..., "cutoff": <stored>, "undoable": bool}`), new route
  `POST /api/projects/{pid}/views/{view}/seen/undo`
- Modify: `backend/runtime.py:356` (`_NO_PREWARM` alternative `views/[^/]+/seen(/undo)?`),
  `tests/fakes.py:1938` (`undo_last_seen` in `_GENERATION_NEUTRAL`), `tests/test_views_prewarm.py`
- Test: `tests/test_store_contract.py` (new tests), `tests/test_views.py`, `tests/test_views_conditions.py`,
  `tests/test_app.py` (route + permission table at `:215`)

**Interfaces**
```python
# Store protocol
def set_last_seen(self, project_id: str, user_oid: str, view: str,
                  cutoff: datetime) -> tuple[datetime | None, datetime]:
    """Moves the user's mark forward to `cutoff` (never back). Returns (previous, stored):
    the mark before this call (None = none) and the mark actually stored after it
    (= max(previous, cutoff)). Race-free: concurrent calls never both see previous=None."""
def undo_last_seen(self, project_id: str, user_oid: str, view: str, *,
                   cutoff: datetime, previous: datetime | None) -> bool:
    """Puts the mark back to `previous` only if it is still exactly `cutoff` (nothing moved it since)
    and `previous` is earlier than `cutoff`; `previous=None` removes the mark. True = restored."""
```
Postgres:
```sql
-- set_last_seen: one transaction (self._tx()), READ COMMITTED. Not a single CTE statement: a
-- `WITH old AS (SELECT ... FOR UPDATE)` locks nothing when the row does not exist, so two concurrent
-- first marks would both report previous=None and the loser's Undo would DELETE the winner's mark.
-- 1. lock the existing row, if any
SELECT last_seen_at FROM user_visits
 WHERE project_id = %(p)s AND user_oid = %(u)s AND view = %(v)s FOR UPDATE
-- 2a. no row: try to create it
INSERT INTO user_visits (project_id, user_oid, view, last_seen_at) VALUES (%(p)s, %(u)s, %(v)s, %(c)s)
ON CONFLICT (project_id, user_oid, view) DO NOTHING
RETURNING last_seen_at            -- 1 row: previous = None, stored = c. Done.
-- 2b. 0 rows (a concurrent call inserted it first; ON CONFLICT waited for its commit): re-run the
--     locked SELECT of step 1 (now finds the winner's row = previous), then step 3.
-- 3. row exists (from 1 or 2b), previous = its value:
UPDATE user_visits SET last_seen_at = GREATEST(last_seen_at, %(c)s)
 WHERE project_id = %(p)s AND user_oid = %(u)s AND view = %(v)s
RETURNING last_seen_at            -- stored
-- undo (previous not null)
UPDATE user_visits SET last_seen_at = %(prev)s
 WHERE project_id = %(p)s AND user_oid = %(u)s AND view = %(v)s
   AND last_seen_at = %(c)s AND %(prev)s < %(c)s
-- undo (previous null)
DELETE FROM user_visits WHERE project_id = %(p)s AND user_oid = %(u)s AND view = %(v)s
   AND last_seen_at = %(c)s
```
Route: `POST .../views/{view}/seen/undo` body `{"cutoff": str, "previous": str | null}`, access `view`.
200 `{"ok": true}` when restored; 409 `{"error": "seen_moved"}` when the mark changed since (nothing
written); 400 on unparsable times or `previous >= cutoff`. The seen route returns `cutoff` = the
value the store **actually stored** (`stored` from `set_last_seen`, i.e. `GREATEST(old, min(cutoff,
now))`), never the requested or clamped value, so the client echoes exactly what is in the row
(microsecond-exact equality in the CAS). It also returns `undoable` = `stored > previous` or
(`previous is None`): only a call that really moved the mark offers Undo. A stale tab whose cutoff is
earlier than the stored mark gets `previous == cutoff`, `undoable: false` (no Undo, no 400 later).

Pre-warm and generation (verified 2026-12-05): `_NO_PREWARM` (`runtime.py:355-356`) is anchored with
`$`, so `views/x/seen/undo` would NOT match `views/[^/]+/seen` and every Undo would call
`forget_generation` and kick a pre-warm. Change that alternative in place to `views/[^/]+/seen(/undo)?`
(edit the alternative only, never restate the whole regex). The fake store lists `set_last_seen` in
`_GENERATION_NEUTRAL` (`tests/fakes.py:1938`); add `undo_last_seen` next to it, else the fake bumps the
generation on undo while Postgres (`user_visits` is not a view-generation table) does not.

- [ ] **Step 1: Failing contract tests** (both stores):
  `test_set_last_seen_returns_previous_and_stored` ((None, c1) first, then (c1, c2); a backwards
  cutoff c0 < c2 returns (c2, c2) and changes nothing), `test_undo_last_seen_restores_previous`,
  `test_backwards_mark_is_not_undoable` (service level: `mark_seen` with an older cutoff returns
  `undoable: False` and `cutoff` = the stored mark; an undo call with those values returns False and
  changes nothing),
  `test_concurrent_first_marks_never_both_report_none` (Postgres only, `pytest.mark.db`: two threads,
  each its own pooled connection, a `threading.Barrier` before `set_last_seen` on the same key; at most
  one result has previous=None; the other's previous equals the first's stored value; then undo with the
  loser's values restores the winner's mark and never deletes the row),
  `test_undo_last_seen_without_previous_removes_mark`, `test_undo_last_seen_refused_when_mark_moved`
  (set A, set B > A, undo with cutoff=A -> False, mark still B),
  `test_undo_last_seen_never_moves_forward` (previous >= cutoff -> False, unchanged),
  `test_undo_last_seen_other_user_untouched`.
- [ ] **Step 2: Failing service/route tests**: `tests/test_views.py::test_mark_seen_returns_previous_and_undo`,
  `tests/test_views_conditions.py::test_seen_undo_by_saved_view_id_and_by_name_alias` (same key
  resolution as `test_by_name_decide_and_seen_alias_in_conditions_mode`, `:360`),
  `tests/test_app.py::test_seen_undo_route` (200, 409 `seen_moved`, 400 bad times, another user's
  private view 404) and add `("POST", f"{BASE}/views/inc-1/seen/undo", {...}, "view")` to the
  permission table at `:215`.
  `tests/test_views_prewarm.py::test_no_prewarm_routes` (parametrized over `views/inc-1/seen`,
  `views/inc-1/seen/undo`, `views/refresh`, `sync`, `conditions/try`, `conditions/tags/parse`,
  `audit/export`: `_NO_PREWARM.match(path)` is truthy) and `test_seen_undo_does_not_kick_prewarm`
  (the existing middleware pattern in that file: a 200 POST to `.../views/inc-1/seen/undo` calls neither
  `kick` nor `forget_generation`). Later plans add their own paths to the parametrize list.
  `tests/test_fakes_generation.py` (or the existing generation-neutral test): `undo_last_seen` on the
  fake leaves `view_generation` unchanged.
- [ ] **Step 3: Implement.** In `views.py` factor the key resolution of `mark_seen` / `mark_seen_view`
  into `_seen_key(view, user, *, project, saved) -> str` and use it in both and in `undo_seen`, so mark
  and undo can never resolve different keys.
- [ ] **Step 4: Run** fast suite; Postgres variants (prefix written out, no `-n`):
  `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local
  PG_TEST_DB=cadocmgr_test_smallbatch poetry run pytest -rs tests/test_store_contract.py -k
  "last_seen or visit"` then the full file once the same way (a skipped `db` test fails the step), `tests/test_views.py tests/test_views_conditions.py
  tests/test_app.py` are memory-only (check: if any has a `pg_store` param, run it without `-n`).
- [ ] **Step 5: Commit** `feat(views): undo for mark all seen (compare-and-set)`.

**What can go wrong**
- *Two tabs / double click:* the second mark moves the cutoff; the first tab's Undo finds a different
  value and gets 409 `seen_moved` (nothing changes). Tested.
- *Visits are a view input?* `user_visits` is not in `_VIEW_GENERATION_SQL` (`pg_store.py:297`, built
  from `_GEN_ROWS`/`_GEN_CONTEXT`; verify in Step 1 with a grep); `newState` is applied per request after
  the group cache, so Undo needs no cache rebuild. If it turns out to be an input, Undo moves the
  generation exactly like Mark all seen already does: acceptable, note it.
- *Time precision:* Postgres `timestamptz` keeps microseconds, Python `datetime` too; the client echoes
  the server's ISO string, never its own clock. `parse_ts` must round-trip `isoformat()` exactly
  (assert in the contract test with a microsecond value).
- *Return-type change of `set_last_seen`:* callers today ignore the result (`views.py:2481`,
  `copy_visits` does not call it); `grep -rn "set_last_seen" backend tests` before and after. The fake
  (`tests/fakes.py:1487-1492`) returns the same `(previous, stored)` tuple.
- *Stale tab / backwards cutoff:* the mark does not move; the response says `undoable: false` with the
  stored value, so no Undo is offered (tested).
- *Two concurrent first marks:* the step-2b re-select gives the loser the winner's value as `previous`,
  so its Undo restores the winner's mark instead of deleting the row (PG concurrency test).
- *Older frontend during deploy* ignores the new response fields; the new frontend against an old API
  (frontend deploys separately) gets no `previous` -> it shows no Undo (Task 6 handles a missing field).

---

## Task 4: Busy-download message (503 busy) (`app.py` after Task 3)

Today `Busy` -> 503 `{"error": "busy"}` + `Retry-After` (`app.py:466-467`), but the frontend shows the
generic "Couldn't download ..." (`frontend/src/lib/attachments.js:107-123`). The `Retry-After` header
is not readable cross-origin unless CORS exposes it, so the seconds go into the body too.

**Files**
- Modify: `backend/app.py:466-467` -> body `{"error": "busy", "retryAfter": e.retry_after}` (header kept)
- Modify: `tests/test_app.py:3401, 3411` (bodies now include `retryAfter`)
- Modify: `frontend/src/lib/attachments.js` (`busy(e)` helper; both `downloadErrorText` and
  `fileErrorText` check it before the generic fallback; new export `isBusyError`)
- Modify: `frontend/src/components/RFITable.jsx:61` (toast kind), `frontend/src/components/RFIDetailPanel.jsx`
  (`DownloadMessage` warning tone, `run` error tone)
- Test: `frontend/src/lib/__tests__/attachments.test.js`

Wording (sentence case, no codes; a temporary busy state is a warning, not an error):
- zip: `Downloads are busy right now. Try RFI ${customIdentifier} again in about ${n} seconds.`; with no
  number: `Downloads are busy right now. Try this RFI's attachments again in about ${n} seconds.`
- file: `Downloads are busy right now. Try ${name} again in about ${n} seconds.`
- `n` = `Math.max(1, Math.round(body.retryAfter))` when finite, else `... again in a minute.`;
  over 90 s -> `... again in a few minutes.`
- Kind: export `isBusyError(e)` from `lib/attachments.js`. `RFITable.jsx:61` sends
  `onToast(text, isBusyError(e) ? "warning" : "error")` (Toaster `warning` = amber, `role="status"`,
  not the rose `role="alert"` error). The detail panel's `DownloadMessage`
  (`RFIDetailPanel.jsx:197-199`) gains a `warning` tone (amber-800 text, `role="status"`); its `run`
  error handler sets `tone: isBusyError(e) ? "warning" : "error"`.
  Toast duration: MainPage uses `useToast({durationMs: toastMsByKind})` (`frontend/src/hooks/useToast.js`,
  from release/next2), so a `warning` toast stays `TOAST_MS` (6 s) and an `error` `ERROR_TOAST_MS`; the
  Toaster already styles `warning` (amber). No change to `useToast`.

- [ ] **Step 1: Failing tests**: `test_downloads_busy_when_slots_full_or_acc_paused` asserts
  `r.json() == {"error": "busy", "retryAfter": attachments.BUSY_RETRY_SECONDS}` and for the ACC pause
  `28 <= r.json()["retryAfter"] <= 30`. Vitest: `downloadErrorText` / `fileErrorText` for
  `new ApiError(503, {error: "busy", retryAfter: 20})` -> the busy text with "20 seconds"; with no
  `retryAfter` -> "in a minute"; with 120 -> "in a few minutes"; a 503 without `error: "busy"` keeps
  today's generic text (a database outage is not "busy"); `isBusyError` true only for 503 + `busy`;
  zip text with no number says "this RFI's attachments". Render tests: `RFITable` busy toast uses kind
  `warning`; the detail panel busy message has `role="status"`, not `alert`.
- [ ] **Step 2: Run** `poetry run pytest tests/test_app.py -k busy -n 0` and
  `cd frontend && npm test -- attachments` (fail).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** fast suite, `npm test`, `npm run lint`.
- [ ] **Step 5: Commit** `fix(downloads): say when downloads are busy and when to retry`.

**What can go wrong**
- *`api.blob` errors without a JSON body* (a proxy 503 page): `body` is null -> not "busy" -> generic
  text (correct: it is not our busy signal). Tested by the "503 without busy" case.
- *Detail panel* uses the same helpers (`RFIDetailPanel.jsx:393`), so both places change together; its
  `loadErrorText` (`:51-56`) is for the RFI load, not downloads — leave it.

---

## Task 5: ACC connection panel — client id with Copy, "Last error: None" (`app.py` after Task 4; frontend)

**Files**
- Modify: `backend/app.py:766-777` (`connection_detail` adds `"apsClientId": settings.aps_client_id`;
  `settings = request.app.state.settings`, as at `:795`)
- Modify: `tests/test_app.py:845-847` (exact dict gains `apsClientId`)
- Modify: `frontend/src/components/setup/ConnectionSection.jsx:144-168` (Facts rows) and the
  `INTEGRATION_REMINDER` note (`:165`)
- Create: `frontend/src/components/setup/CopyValue.jsx` (small: value in a read-only, selectable
  monospace field + "Copy" button), or add it to `components/setup/parts.jsx` if the taste pass prefers
- Create: `frontend/src/components/setup/__tests__/connectionSection.render.test.jsx`

**Changes**
1. *Client id:* a Facts row **"App to allow in ACC"** with `CopyValue value={conn.apsClientId}` and the
   help line "Your ACC account admin adds this under Account Admin → Custom Integrations." Shown to
   everyone who sees the section (PMs and Admins; the value is public: it is in every ACC sign-in URL),
   only when `apsClientId` is a non-empty string (older API: row hidden, reminder text stays).
   The not-connected note (`INTEGRATION_REMINDER`) gets the same `CopyValue` below its text.
   Copy: `navigator.clipboard.writeText`; success -> button reads "Copied" for 2 s + `onToast("Client id
   copied.", "success")`; failure or no clipboard API (non-secure context) -> select the field's text
   and `onToast("Couldn't copy — the id is selected, press Ctrl+C.", "error")`. (ProjectSetupPage's
   `useToast()` uses `fixedToastMs`, 6 s for every kind; acceptable, the id stays selected on screen.)
2. *"Last error: None":* the row label becomes **"Sync problems"**; values: an error -> amber text
   (unchanged `describeSyncError`); no error and a successful sync exists -> emerald `StatusDot`
   "No problems in the latest syncs"; no error and never synced -> slate "Waiting for the first sync".
   (`lastError` is the newest failing sync row's error, cleared by a successful run of that kind,
   `pg_store.py:2536-2543`, so "latest syncs" is accurate.)

- [ ] **Step 0:** invoke the impeccable and taste skills; keep the existing Facts layout and tokens
  (slate-500/600 text, no new colours).
- [ ] **Step 1: Failing tests**: `test_connection_detail_hidden_from_staff` expects `apsClientId` equal to
  the test settings' `aps_client_id`. Vitest (`connectionSection.render.test.jsx`, mock `api.get`):
  `shows the client id with a Copy button`; `Copy writes the id to the clipboard and says so`
  (stub `navigator.clipboard.writeText`); `Copy failure selects the text and says how to copy`;
  `no client id from an older server hides the row`; `Sync problems reads "No problems in the latest
  syncs" after a sync`; `... "Waiting for the first sync" before any`; `an error shows the described
  error, never the word None`.
- [ ] **Step 2: Run** `poetry run pytest tests/test_app.py -k connection_detail -n 0`;
  `cd frontend && npm test -- connectionSection` (fail).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** fast suite, `npm test`, `npm run lint`, `npm run build`.
- [ ] **Step 5: Commit** `feat(setup): copyable ACC client id; clearer sync problems row`.

**What can go wrong**
- *"No ids in UI" rule:* the client id is the one id the user must hand to ACC; it is labelled for that
  purpose, never shown elsewhere, and never in exports. If the user disagrees, see Q2.
- *Empty `APS_CLIENT_ID` in some env:* settings require it, but the UI still hides the row for an empty
  string (no blank Copy button).
- *Clipboard blocked* (http origin, iframe, permissions): fallback selects the text; tested.
- *PM sees the id but cannot connect:* intended (a PM may be the one emailing the owner's admin).

---

## Task 6: "Mark all seen" Undo — frontend (after Task 3)

**Files**
- Modify: `frontend/src/hooks/useView.js:333-345` (`markSeen`), add `undoSeen`
- Test: `frontend/src/hooks/__tests__/useView.test.jsx`

**Behaviour**
- After a successful POST whose response has `undoable === true` (and `previous`, string or null, and
  `cutoff`, the stored value): `toast("Marked all as seen.", "success", {action: {label: "Undo", ariaLabel:
  "Undo mark all seen", onClick: () => undoSeen(view, {cutoff, previous})}})` (Toaster action support
  exists, `components/Toaster.jsx:17-48`). The toast stack is `useToast` (release/next2) with
  `toastMsByKind`: a toast with an action stays `ACTION_TOAST_MS` (10 s), long enough to use Undo; no
  change to the hook.
- No `undoable` field (older API) or `undoable === false` (nothing moved, e.g. a stale tab): no toast
  change from today (silent success). Vitest case `backwards mark (undoable false) shows no Undo`.
- `undoSeen`: if the user switched views -> `toast("Go back to that view to undo.", "info")` (same rule
  as `undoDecision`, `useView.js:241-258`). Else POST `.../seen/undo`; 200 -> silent reload of the view
  (`fetchView(argsRef.current, {silent: true})`) so New/Updated flags come back from the server (no local
  guessing of which rows were new) + `toast("New and updated flags are back.", "info")`; 409
  `seen_moved` -> `toast("Already marked seen again since — nothing undone.", "info")`; other errors ->
  `toast("Couldn't undo — please try again.", "error")`.
- While the undo request runs, a second Undo click is ignored (ref guard).

- [ ] **Step 0:** impeccable + taste skills (toast copy, sentence case).
- [ ] **Step 1: Failing vitest**: `mark all seen offers Undo when the server returns previous`;
  `undo posts the stored cutoff and previous, then reloads silently`; `undo after switching views asks to
  go back`; `undo 409 says nothing was undone`; `older server without previous shows no Undo`.
- [ ] **Step 2-4:** run `npm test -- useView` (fail), implement, `npm test`, `npm run lint`.
- [ ] **Step 5: Commit** `feat(views): undo mark all seen from the toast`.

**What can go wrong**
- *Toast expires before Undo:* the mark stays (expected; same as decisions).
- *Reload shows fewer New flags than before the click* (some RFIs changed again meanwhile): the server
  is the truth; acceptable.

---

## Task 7: Label on the collapsed filter bar (U13) (`MainPage.jsx` only)

Today the collapsed sidebar is a blank strip (`frontend/src/pages/MainPage.jsx:889-891`) next to the
round chevron toggle (`:840-851`).

**Change**
- Replace the blank `<div>` with a `<button type="button" tabIndex={-1} aria-hidden="true"
  onClick={() => setShowSidebar(true)}>` filling the strip, showing "Filters" in vertical text
  (`[writing-mode:vertical-rl] rotate-180`, text-xs font-semibold text-slate-600) and, when
  `activeCount > 0`, a small sky badge with the number under it.
- `activeCount = filters.searchText.trim() ? 1 : 0` (only the search box text is an active filter;
  an unsaved view edit is not). `unsaved = !!conditions && summary.dirty` is shown separately: a small
  amber dot under the label (no number). Both computed with `useMemo` next to `summary` (`:510`).
- The chevron button stays the keyboard/screen-reader control; its `aria-label`/`title` when collapsed
  becomes `Show filters` + `(1 active)` when `activeCount`, + `(unsaved view changes)` when `unsaved`
  (both: `Show filters (1 active, unsaved view changes)`).
- `prefers-reduced-motion`: no new animation.

- [ ] **Step 0:** impeccable + taste skills.
- [ ] **Step 1: Failing vitest** (`frontend/src/pages/__tests__/mainPage.columns.render.test.jsx` pattern,
  new file `mainPage.filtersCollapsed.render.test.jsx`): `collapsed bar shows the Filters label`;
  `clicking the strip opens the filters`; `search text shows 1 active on the strip and in the toggle's
  label`; `no badge with no active filter`; `unsaved view edits show the dot, not a count, and the
  toggle says unsaved view changes`.
- [ ] **Step 2-4:** run, implement, `npm test`, `npm run lint`, `npm run build`.
- [ ] **Step 5: Commit** `feat(filters): label and active count on the collapsed filter bar`.

**What can go wrong**
- *Two controls for one action confuse screen readers:* the strip is `aria-hidden` and not focusable;
  only the chevron is announced.
- *Vertical text clipped at `w-12`:* "Filters" at text-xs fits (≈48 px tall); check at 1280 px in the
  browser pass.

---

## Task 8: Docs

**Files:** `docs/TODO.md` (mark #2, #3 and the built UX items done; leave gated items with their Q
number), `docs/runbooks/local-db.md` (the "TRUNCATE refused on audit_log" note from Task 2),
`CLAUDE.md` (Task 2 line, the
undo route under `views.py`).

- [ ] Commit `docs: small batch (status groups, audit guard, UX items)`.

---

## Release
1. Branch complete (Tasks 1-8) -> fast suite green -> start the full Postgres suite in the background
   (`ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local
   PG_TEST_DB=cadocmgr_test_smallbatch poetry run pytest -rs`, no `-n`; the summary must show zero skipped
   `db`-marked tests, else the run is redone, not counted;
   this plan's own test database, see "Cross-plan order") while one Codex + one Claude review
   run on the diff `release/next2...feat/small-batch` (focus list above). One fix round; a second only
   for blocker/major.
2. Merge `feat/small-batch` into `release/next2` (no deploy). The retire-legacy build (stage 2) starts
   from here; it does not wait for step 3.
3. **(you, after Monday)** PR to `main`, in order: first the `release/next2` content (if not merged yet),
   then `release/next2` up to and including small-batch. Merging deploys API (backend changed) and frontend;
   needs the user's OK. The orchestrator prepares the PR and stops there.
4. After deploy: `GET /api/health` OK; App Service log shows migration 17 applied once; on calog: Mark all
   seen -> Undo; setup page Copy; a busy download is hard to force — covered by tests.
5. ff-only the local `main` checkout.

## Needs the user (not built; proposed answer in brackets)
- **Q1 Merged connection panel (critique P2):** merge "ACC connection" and "ACC project" into one
  panel? [Proposal: one Section "ACC connection" with two blocks, "Account" (today's rows + client id)
  and "ACC project" (today's picker), anchors `#connection` and `#platform` kept for the checklist.]
- **Q2 Client id visibility:** OK to show the APS client id (labelled "App to allow in ACC") to PMs and
  Admins on the setup page? [Proposal: yes; it is public and needed by the owner's ACC admin.] Task 5 is
  built as proposed unless the user says otherwise before it starts.
- **Q3 Sentence case "elsewhere":** the app chrome is already sentence case (search 2026-12-05 found
  only the tooltip "Clear New/Updated flags...", where New/Updated are badge names). What is left is
  Title Case field names from ACC / `fieldList.json` ("Created At", "Assigned To") and the INC 3 log
  headers ("Days Held"), which double as Excel column headers. [Proposal: leave field names as ACC
  names them; no change.]
- **Q4 Draft / Void in the condition editor:** views never list them. Add a hint under those two groups
  ("Not listed in views")? [Proposal: yes, small follow-up.]
- **Q5 "Closed" for overdue / days open** (`conditions/fields.py:47`) excludes closed+void but not
  rejected. Should a rejected RFI stop being overdue? [Proposal: yes, use `TERMINAL_STATUSES`; it changes
  view results, so it needs a `snapshot_cli prove`-style check first.]
- **Q6 Excel export vs highlight filter (U8b):** with a highlight chip on, the table shows only those
  rows but Export writes the whole group (`ExportButton data={data}`, `MainPage.jsx:967-975`, vs
  `tableRows`, `:717`). [Proposal: export what the table shows; when a highlight filter is on, the export
  menu item says "Export 12 highlighted rows" and the sheet header notes the filter; "Show all" restores
  full export.]
- **Q7 Audit privilege layer (P5):** separate the Azure runtime role (INSERT/SELECT on `audit_log`) from
  the owner/migration role? Needs Azure role changes and a deploy-time migration identity.
- **Q8 Task 0 to `main` on its own?** The prep commit (`truncate_all` test-database refusal + GUC) touches
  `backend/db.py`, so a separate PR to `main` would redeploy the API for a test-only change. [Proposal:
  no separate PR: land it first on the integration branch and rebase every open branch onto it; it
  reaches `main` with the small-batch release.]
- **Q9 (resolved, no user step):** the per-plan test databases are created by the app role
  `cadocmgr_app` (it has CREATEDB), so no superuser password is needed; they are local scratch databases
  matching `TEST_DB_PATTERN`. Listed only so the user knows four extra local databases appear.
- **Q10 Excel-log import (cross-plan):** the INC 2 / INC 3 Excel logs hold Engr, Hot, notes and
  drawing-impact values for hundreds of RFIs; no plan imports them yet. [Proposal: the orchestrator writes
  an import plan now, placed after people-directory (maps Engr initials to people): upload, pick sheet and
  header row, map columns to NYA columns, RFI numbers read as text (leading zeros), dry-run report
  (matched / unmatched / conflicting / unknown initials), never overwrites a value edited in the app; then
  a per-log cutover in `docs/TODO.md` (import, mark the Excel log read-only). Until then PMs use NYA
  columns for new RFIs only. Not part of small-batch.] The Excel log has **one row per round** (93 RFI
  numbers appear 2-4 times in the INC 3 log, e.g. RFI 1392.1 Rec'd 2025-09-30 and 2025-11-25 with
  different Engr), so the import plan must handle duplicate numbers: latest round per field, the other
  rounds listed in the dry-run report, never a silent pick. The phase-1 "NYA values belong to the RFI
  across rounds" spec decision, the INC 3 export's received-more-than-once flag and the Engr owner
  (people-directory Task 9) belong to the spec / internal-columns / people-directory owners.

## Hardening log (round 0)
- R0-1 major, Undo offered for a value that differs from the stored one / concurrent first marks -> applied:
  `set_last_seen` returns (previous, stored) via lock-then-insert-or-update (no CTE), route returns the
  stored cutoff + `undoable`, contract + PG concurrency tests (Task 3, Task 6).
- R0-2 minor, `seen/undo` missing from `_NO_PREWARM`; plans restating the regex -> applied: alternative
  `views/[^/]+/seen(/undo)?`, parametrized `test_no_prewarm_routes`, cross-plan "append, never restate"
  rule.
- R0-3 minor, shared test DB breaks older checkouts -> applied: Task 0 lands first + rebase rule,
  conftest failure message naming the fix, runbook note kept as fallback.
- R0-4 minor, `seen/undo` kicks pre-warm -> applied (same as R0-2) with `test_seen_undo_does_not_kick_prewarm`.
- R0-5 minor, cache-key collision between retire-legacy and internal-columns -> applied here as the merge
  order (internal-columns before retire-legacy); the `split_fields` / `mirror_config` details belong to
  those plans' owners (not edited here).
- R0-6 major, `truncate_all` bypass not bound to test databases -> applied: `TEST_DB_PATTERN` checked by
  `truncate_all` and by the trigger (`current_database()`), `pg_guard` refuses other names, tests for a
  refused non-test db and a session-level SET on a non-test db.
- R0-7 major, migration 17 breaks other worktrees' PG tests -> applied: Task 0 prep commit first, every
  open branch rebases onto it (Q8 on whether it also goes to `main` alone).
- R0-8 major, parallel plans share one wiped test DB -> applied: one `PG_TEST_DB` per plan worktree
  (names fit `TEST_DB_PATTERN`), else a global PG-run lock; Q9.
- R0-9 major, no master order across plans -> applied: order recorded in "Cross-plan order"; the retire C2
  inventory additions (internal-columns legacy_mode branches/tests, `loadFieldSource` legacy arm) are for
  the retire-legacy plan owner.
- R0-10 minor, `seen/undo` pre-warm + fake `_GENERATION_NEUTRAL` divergence -> applied: `undo_last_seen`
  added to `_GENERATION_NEUTRAL` with a test; regex edited in place.
- R0-11 minor, migration 17 lock queue during deploy -> applied: `SET LOCAL lock_timeout = '5s'` first in
  the migration, shape test + lock-timeout PG test; migration 19's equivalent is for the people plan.
- R0-12 minor, busy download shown as an error and copy without "RFI" -> applied: `warning` kind / tone,
  "Downloads are busy right now. Try RFI 05221 again in about 20 seconds." etc.
- R0-13 minor, unsaved edits counted as active filters -> applied: count = search text only, separate
  amber dot + "(unsaved view changes)" label; the retire-legacy card copy is for that plan's owner.

## Hardening log (round 1)
- R1-1 major, no plan imports the existing Excel log values -> applied as cross-plan order + Q10 (import
  plan placed after people-directory, owned by the orchestrator; per-log cutover in TODO). Rejected as a
  small-batch task: small-batch adds no NYA columns, so nothing here can hold imported values.
- R1-2 minor, migration-number rule differs across plans -> applied: fixed 17/18/19/20, predecessor check
  `db.MIGRATIONS[-1][0] == N-1` on the rebased branch, `test_migration_17_objects_exist` (Task 2). The
  people / retire plan texts belong to their owners.
- R1-3 major, plans ignore unmerged release/next2 -> applied (verified: 11 commits, `git diff --stat
  main...release/next2` touches pg_store/store/fakes/test_store_contract/app/MainPage, adds useToast.js):
  branch from `release/next3` cut from release/next2; Step 0 re-greps anchors; migration-list lines found
  by grep (now 3728/3756/3769/3790, not 3750...); `set_last_seen` anchor updated; Tasks 4-6 use
  `useToast` / `toastMsByKind` (warning = TOAST_MS, action = ACTION_TOAST_MS).
- R1-4 major, cross-plan gates need user-approved deploys -> applied: stacked integration branch
  `release/next3`; gates check the branch's last migration, not `main`; PRs to `main` are explicit (you)
  steps in Release, in merge order.
- R1-5 major, per-plan test databases not creatable unattended -> applied (verified: `CREATE ROLE ... WITH
  LOGIN CREATEDB` at local_db.py:167; only release-next2 worktree has `.env.local`; pg_guard refuses env
  PG_TEST_DB with -n): `createdb -U cadocmgr_app`, every PG command prefixed inline with
  `ENV_FILE=<main checkout>/.env.local PG_TEST_DB=cadocmgr_test_smallbatch`; Q9 no longer a user step. The
  retire A1 Step 5 fix belongs to that plan's owner.
- R1-6 minor, Task 0/2 test steps wrong (fake `_Conn` positional, statement counts, `migrate` has no
  version arg) -> applied (verified tests/test_db.py:20-29, :57-60; `def migrate(pool)`): fake answers
  by query text with `fetchone`, 4 and 2 statements, refused case 1 statement, scratch db migrated with
  `monkeypatch.setattr(db, "MIGRATIONS", db.MIGRATIONS[:16])`, then the 17 SQL run directly in a
  transaction.

## Hardening log (round 2)
- R2-1 minor, fixed scratch name `cadocmgr_guardcheck` lets parallel worktrees force-drop each other's
  scratch DB -> applied: name derived from `PG_TEST_DB` (`scratch_db_name`: `_test` -> `_guard`, e.g.
  `cadocmgr_guard_smallbatch`), drops only its own name, asserts it fails `is_test_db_name` and is not
  `PG_DB`; fast-suite `test_scratch_db_name`; helper exported for retire A1.
- R2-2 major, Excel log has one row per round; plans assume one row per RFI -> applied here only to Q10
  (import plan: latest round per field, other rounds in the dry-run report). Verified (`inc3_log.py:108`
  first response vs `:113` latest text; `history.py:23` first_true_in_history). The spec decision and the
  export flag are rejected as small-batch tasks (small-batch adds no NYA columns and does not touch
  `inc3_log.py`); they belong to the spec / internal-columns owners.
- R2-3 major, INC 3 log "Engr" has no owner -> rejected for small-batch (no Person/NYA column or INC 3
  export change here); belongs to people-directory Task 9 / internal-columns 8b / the spec's Phase 4 line.
- R2-4 major, scratch fixture fixed name + module fixture on function-scoped `pg_store` -> applied
  (verified `tests/conftest.py:116` function scope): `scratch_db` uses no `pg_store` / `monkeypatch`;
  builds its admin connection (`db._conninfo_and_auth`, autocommit, db `postgres`) and pool from
  `Settings.from_env` + `dataclasses.replace(pg_db=...)` + `pg_guard.check_resolved`, inside
  `pytest.MonkeyPatch.context()`; name per worktree as R2-1.
- R2-5 minor, Git Bash commands (`rg`, `\|` in rg, `**` without globstar) -> applied to this plan's
  Task 2 Step 1 grep (`grep -rn --include=*.py -E ...`, note that `rg` is absent and the Grep tool is
  fine). The retire / internal-columns commands belong to their owners.

## Hardening log (round 3)
- R3-1 major, module-scoped scratch fixture keeps `MIGRATIONS[:16]` patched for the whole module and its
  state depends on test order (bypass test leaves the DB fully migrated; retire's MIGRATIONS[:19] test
  would see 20; people copied it under a fixed name) -> applied: shared `tests/scratch_db.py` with
  `make_scratch_db(upto, suffix)` (function-scoped use, patch undone before yield, version asserted, drop
  in finally) and `scratch_db_name(test_db, suffix)`; bypass test builds its own full DB; fast tests
  `test_scratch_db_name` / `test_make_scratch_db_restores_migrations`, PG
  `test_scratch_tests_do_not_leak_migrations`. The people (`make_scratch_db(18, "m19")`) and retire
  (`make_scratch_db(19, "m20")`) text changes belong to those plans' owners.
- R3-2 minor, PG commands without the inline prefix skip quietly in worktrees without `.env.local` ->
  applied to this plan: Task 2 Steps 3/5, Task 3 Step 4 and the Release full suite write out `ENV_FILE=...
  PG_TEST_DB=cadocmgr_test_smallbatch` and `-rs`; a skipped `db`/`timing` test fails the step (global
  constraint). The internal-columns / people commands named in the evidence belong to their owners.

## Hardening log (consistency pass, 2026-12-05)
- consistency pass: one integration branch `release/next2` (no `release/next3`); build order small-batch
  -> retire-legacy A-D -> internal-columns -> instrumentation -> admin portal -> response dashboard ->
  people-directory; migration numbers 17 (this plan), 18 internal-columns, 19 instrumentation, 20 admin
  portal, 21 people-directory, each gated as next free at build time; per-plan test databases list and
  scratch-db cross-plan calls updated (retire has no migration; people `make_scratch_db(20, "m21")`);
  PRs to `main` after Monday; Q10 (Excel-log import) unchanged, collected in `docs/TODO.md` "For Monday".
