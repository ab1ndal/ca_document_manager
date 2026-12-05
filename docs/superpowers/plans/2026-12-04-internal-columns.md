# NYA Internal Columns (phase 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

Refined 2026-12-05 (unattended): every file:line below was re-read against `plan/internal-columns`
(`37fc325`, same code as `main` `4d92ff4`). Changes against the 2026-12-04 draft are listed in
"Refinements" at the end; the spec got a matching "Refinements 2026-12-05" section.

**Line numbers are hints, not anchors (hardening round 1).** The build branches from the
integration branch (`release/next2`, which already changes `pg_store.py`,
`store.py`, `fakes.py`, `test_store_contract.py`, `app.py`, `conditions_cli.py` and moves the toast
code of `MainPage.jsx` into `frontend/src/hooks/useToast.js`), not from `main`. Every task's
first step re-greps its anchors (function names, not `:NNN`) on the branch it builds on; a
quoted line number that no longer matches is never a reason to stop, a missing function is.

**Shell (round 2).** Builds run in Git Bash on Windows: `rg` is not on PATH and `globstar` is
off (`**` acts like `*`). Use the Grep tool, or `grep -rn PATTERN DIR` with `--include=*.ext`
and `grep -E "a|b"` for alternation (never `\|` inside `rg`, never a `**` glob).

**Goal:** NYA-defined editable columns (Text, Notes, Date, Choice, Yes/No, Number) on saved views,
scoped to one shared view or the whole project, edited inline in the table and in the RFI detail
panel, exported with the view, audited, never silently overwritten or lost.

**Architecture:** Two new tables (`internal_columns`, `internal_values`, migration **18**), neither a
`view_generation` input. Values reach rows through a per-request overlay applied *after* the group
cache (`views.py` `_view_rows`, where `newState` is merged today), so a cell edit never rebuilds or
re-keys a cache. `nya:` keys are stripped from `fields` before the group cache key is formed, so
adding an internal column to a view never fragments `GROUP_CACHE` / `ROW_MEMOS`. One pure module
holds types, validation and name rules (`backend/internal_columns.py`); one store section the
persistence (compare-and-set per cell, audit in the same transaction); one route module the API
(`backend/app_internal.py`). The frontend merges the column list into its field source as category
"NYA columns"; the table edits through AG Grid's `readOnlyEdit` + `onCellEditRequest` (the grid
never mutates rows; the reducer owns them).

**Tech Stack:** FastAPI, psycopg 3 / Postgres, pytest (+ `tests/fakes.py` `InMemoryStore`, contract
tests on both stores), React 19, AG Grid Community 34.3 (`AllCommunityModule` registered,
`RFITable.jsx:15`), ExcelJS, vitest 5.

**Spec:** `docs/superpowers/specs/2026-12-04-internal-columns-design.md` (read it first, including
"Refinements 2026-12-05"; every **(call)** there is binding for this plan).

**Research notes (applied below):**
- AG Grid "Read Only Edit": with `readOnlyEdit` the grid fires `cellEditRequest` (`data`, `colDef`,
  `newValue`; no reliable `oldValue`) and never writes the row; the app updates its own state and
  hands back new row objects, matched by `getRowId` (already `String(p.data.id)`, `RFITable.jsx:159`)
  so only that row re-renders. This is the documented pattern for externally managed data.
- AG Grid Community editors: `agTextCellEditor` (`maxLength`), `agLargeTextCellEditor` (`maxLength`,
  `rows`, `cols`, with `cellEditorPopup: true`), `agSelectCellEditor` (`values`),
  `agNumberCellEditor` (`precision`), `agDateStringCellEditor` (ISO `yyyy-mm-dd` strings),
  `agCheckboxCellEditor`. `agRichSelectCellEditor` is Enterprise: not used.
- Optimistic concurrency: one integer `version` per row, `UPDATE ... WHERE version = $expected`
  (or `INSERT ... ON CONFLICT DO NOTHING` for "no row yet"), 0 rows = conflict -> 409 with the
  current state; idempotent retry: a retried write whose value already equals the stored one is a
  success, not a conflict (the first attempt committed but its response was lost).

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

**For this plan (stage 3):** branch from `release/next2` after retire-legacy D1 merged into it. The
Task 2 gate stays `db.MIGRATIONS[-1][0] == 17` (retire-legacy adds no migration); this plan adds 18;
the next number (19) is instrumentation's `sync_runs`, people-directory takes 21. Because legacy
mode, `conditions_legacy.py`, `conditions_cli migrate-legacy` / `mode`, `fieldList.json` and the
frontend legacy field source are already gone, **do not build** (and drop from the file lists and
test lists below): the `legacy_mode` 409 branch of every route and `test_legacy_and_shadow_mode_409`;
the `mirror_config` `nya:` filter and `test_mirror_config_drops_internal_keys`; the `migrate-legacy
--replace` refusal and `test_migrate_legacy_replace_refuses_owned_columns_before_writing`; the
`mode legacy` warning and `test_mode_legacy_warns_internal_columns`; the `legacy` arm of
`loadFieldSource` and the vitest `legacy_mode answer gives an empty list`; the `fieldList.json`
registration of "Back with NYA since" in Task 4 (catalog registration only). Open question 4
(rollback to legacy) is obsolete. Release cut (open question 3): the default is now **phase 1 may
ship before people-directory** (people-directory is built after Monday), so 8b's Text-"Engr" rule
is built as written and the "New NYA column" dialog's Text help adds "Need to assign people? A
Person type is coming; Text values can be converted to it." (people-directory Task 5b converts them).

## Global Constraints
- Column key `nya:<id>`; `<id>` matches `^[a-z0-9][a-z0-9-]{0,39}$`, unique per project, never
  reused (no hard delete exists, so every id ever issued stays in the table).
- Types `text|notes|date|choice|yesno|number|person`; `person` refused at creation with 400
  `type_not_available` (phase 2).
- Limits: Text ≤ 500 chars, `\r\n`/`\n`/`\t` folded to one space, trimmed; Notes ≤ 10,000 chars
  (newlines kept, trailing whitespace trimmed); Date `YYYY-MM-DD`, a real calendar date, years
  1900-2199; Number finite, `bool` refused, stored as JSON number, |x| ≤ 1e15; Yes/No `true|false`;
  Choice = a non-retired option id of that column; `null` (and `""` for text/notes) clears.
  Name 1-80 chars after trim, no control chars; ≤ 100 options per column; option label 1-80 chars,
  unique (folded) within the column; ≤ 200 non-archived columns per project.
- Scope `view|project`, fixed at creation; view scope only on a **shared** view. A value is keyed
  by `(project_id, column_id, item_id)` only: the column row alone says which view (if any) owns
  it, so values carry no view id (hardening round 1).
- **Item kinds:** `internal_columns.item_kind text NOT NULL DEFAULT 'rfi' CHECK (item_kind IN
  ('rfi'))`, like `views.item_kind` and the catalog tables (`db.py`); names are
  unique per kind; `internal_values.item_id` (not `rfi_id`): a column belongs to exactly one kind,
  so the values key needs no kind. Routes and the pure module default the kind to `"rfi"` and
  check it with `store.check_item_kind` (`store.py`). API keys stay `rfiId` (RFI views only in
  phase 1). Submittals (TODO Goal 3) then need only a wider CHECK, an expand-only change.
- Neither table is in `_GEN_ROWS` / `_GEN_CONTEXT` (`pg_store.py:276-289`); every internal store
  method (reads and writes) is in `tests/fakes.py` `_GENERATION_NEUTRAL` (`fakes.py:1927`).
  Exception: `create_internal_column(..., add_to_view=...)` writes the `views` row and so moves the
  context part (Postgres: new `views` row version; fake: `_moved()`).
- Every write audited in its own transaction: `internal_column_created`, `internal_column_updated`,
  `internal_column_archived`, `internal_column_restored`, `internal_value_set`. Audit rows are
  INSERT-only (compatible with the planned migration-17 UPDATE/DELETE trigger on `audit_log`).
- Conditions mode only, which after retire-legacy C2 is every project (`effective_mode` always
  answers `conditions` and logs ERROR for a leftover row); no `legacy_mode` branch is built
  (consistency pass 2026-12-05).
- No ids in UI or export (column ids, option ids, RFI ids); a stored value that no longer validates
  is still shown ("(retired)").
- CLAUDE.md working rules: migration **18** in build order (17 = small-batch's audit-log trigger,
  19 = instrumentation `sync_runs`, 20 = admin portal audit index, 21 = people directory; retire-legacy
  has none; the same list in all plans; still checked as "next free at build time" by the gate). **Task 2 is a hard
  block until small-batch (migration 17) is merged into the integration branch `release/next2`**
  and this branch is rebased on it (gate: `poetry run python -c "from backend import db;
  print(db.MIGRATIONS[-1][0])"` prints 17 on the rebased branch); `main` is not the gate (merging
  to `main` is a user-approved deploy, see Task 10); there is no "take 17" or "next free number"
  fallback: `migrate()` skips any version already in `schema_migrations` without comparing DDL
  (`db.py:672-675`), so a clashing or renumbered migration that a local DB already ran would be
  silently skipped. If a renumber ever happens after a local run: drop and recreate
  `cadocmgr_test` (and this worktree's test DB) and `cadocmgr_dev` (`scripts/local_db_setup.py`,
  then `scripts/local_db_refresh.py`). In the same commit, every full-list assert found by
  `grep -n 'list(range(1, ' tests/test_store_contract.py` (today four, `range(1, 17)`; the
  `[:9] == list(range(1, 10))` one stays) becomes `list(range(1, 19))`;
  hot files (`db.py`, `pg_store.py`, `store.py`, `fakes.py`, `test_store_contract.py`) only in
  Task 2; commit only on a green `poetry run pytest -n auto`; run Postgres variants of touched
  test files (local DB, no `-n`); frontend uses the impeccable + taste skills (user rule).
- **Own Postgres test database per worktree** (cross-plan rule): this plan uses
  `cadocmgr_test_internal`, created once **as the app role** (it has `CREATEDB`,
  `backend/local_db.py` `CREATE ROLE ... WITH LOGIN CREATEDB`; no superuser, no password prompt):
  `PGPASSWORD="$(grep '^PG_PASSWORD=' <main checkout>/.env.local | cut -d= -f2-)" createdb -h
  localhost -p <PG_PORT of .env.local> -U cadocmgr_app cadocmgr_test_internal`. Plan worktrees have
  no `.env.local` (gitignored) and the agent's shell keeps no variables between calls, so **every**
  Postgres command passes both, inline, never exported: `ENV_FILE=<main checkout>/.env.local
  PG_TEST_DB=cadocmgr_test_internal poetry run pytest tests/<file>.py` (no `-n`; `pg_guard`
  refuses an env `PG_TEST_DB` with `-n`, so the fast suite `poetry run pytest -n auto` is run
  without both). Never written into any `.env.*`. No two PG-using steps of any plan share a test
  DB; if a worktree can't have its own, its PG steps take the orchestrator's global PG lock.
- **Master order across plans** (consistency pass 2026-12-05; also in `docs/TODO.md`): release/next2
  (the unmerged integration work) -> small-batch -> retire-legacy A, B0/B1/B2, C1/C2, C3, D1 -> **this
  plan** -> instrumentation -> admin portal -> response dashboard -> people-directory (after Monday) ->
  Excel-log import (own plan, needs Person for "Engr"). **Stacked on one integration branch**
  `release/next2`: each plan's feature branch starts from its tip and merges back into it; PRs to
  `main` go in the same order after Monday, each a separate **(you)** step (merge = deploy), so
  migration numbers never change; `backend/views.py` is treated as a hot file throughout. Retire-legacy
  has already removed the legacy paths when this plan starts, so this plan adds no legacy artifacts
  (see "Consistency pass" for the list not to build); Task 4 **adds** `fields, _ =
  split_fields(fields)` as the first line of `_group_result` (C2 has already reduced the key tuple;
  C2 neither creates `split_fields` nor tests `nya:` keys: Task 4 owns the strip and
  `test_nya_keys_do_not_change_group_cache_key`).
- **Deploy skew for added routes**: the SWA (frontend) and the API deploy separately; the new UI
  must work against the old API: a 404 from `/internal-columns` means "feature not on this
  server" -> `[]`, no warning (tested, Task 6).
- **No ids, no emails in responses**: every "who" in an internal-columns response (cell
  `updatedBy`, 409 body, column `createdBy`/`updatedBy`/`archivedBy`) is the stored display name
  only, else the neutral "A teammate"; never the `oid|upn` string, never a upn fallback.
- **One working tree, one task at a time (round 3).** Every task's Step 1 leaves failing tests
  in the tree and every commit needs the whole fast suite / vitest green, so two tasks can never
  share a working tree. This plan runs its tasks **one after another** in the feature branch's
  worktree (the backend tasks are short). If the orchestrator ever parallelises two tasks, each
  gets its own worktree and branch cut from the feature-branch tip, merged back one at a time
  with `poetry run pytest -n auto` (and `npx vitest run` for frontend tasks) green after each
  merge. Every commit stages only its own files (`git add <file> ...`, never `git add -A` /
  `git add .`).
- **Postgres and timing commands (round 3).** Every command that runs `db`- or `timing`-marked
  tests is written in full: `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local
  PG_TEST_DB=cadocmgr_test_internal poetry run pytest -rs <files> [-m timing]` (no `-n`). The
  `pg_store` fixture skips quietly without `PG_TEST_DB`, so the step's check is the `-rs`
  summary: **any skipped `db` or `timing` test is a failed step**, never a pass.
- **Log layouts are per project (round 3).** The INC 3 log's headers, team columns and preset
  belong to one log format (UCSF's INC 3 RFI log, with "Schuff" in a header). They live in
  **one** backend module, `backend/log_layouts.py` (catalogue of known layouts; the header
  order moves there from `inc3_log.COLUMNS`, which re-exports it), and a project offers a
  layout only when its config key `log_layouts` (list of layout ids, `app_config`) lists it.
  Absent key = `["inc3-log"]` (today's behaviour on every existing project: the export is
  live there now and must not disappear); a project created through the setup page from this
  release on is written `[]` by the create route, so a new project sees neither the preset
  action nor the layout export until a PM turns it on (Task 9). The frontend holds no log
  header list of its own except the deploy-skew fallback (Task 8b).

## Review Focus
1. Two people edit the same cell: the second save gets 409 with the current value; nothing
   overwritten (Task 2 `test_internal_value_cas_conflict_returns_current`, Task 5
   `test_value_conflict_409_returns_current`, Task 8 reducer test). A lost-response retry of the
   same value is a success, not a conflict (Task 2 `test_internal_value_retry_same_value_is_ok`).
2. Edit while caches are warm: the next rows request is a `GROUP_CACHE` hit and carries the new
   value (Task 4 `test_edit_shows_on_next_request_with_cache_hit`); adding an internal column to a
   view keeps the group cache key (Task 4 `test_nya_keys_do_not_change_group_cache_key`).
3. A write through a view that doesn't list the column, for an RFI outside the view's All group or
   ignored (void/draft/private) -> refused, nothing written (Task 5).
4. Deleting or making private a view that owns non-archived columns -> 409
   `view_has_internal_columns`, checked inside the store transaction (no race) (Task 2 + Task 5).
5. A background reload (silent `load/success`) or a decision settle never wipes an unsaved or
   in-flight cell edit (Task 8 reducer tests).
6. Option renamed/retired after values exist: rows and export still show the label, "(retired)".
7. (round 1) Accept/Reject on a view listing an NYA column with a value answers 200 and the 409
   stale-decision body carries the values (no `orjson.Fragment` reaches `jsonable_encoder`;
   Task 5 `test_decide_on_view_with_nya_value_returns_value`).
8. (round 1) Header filter and sort of NYA columns work on what the cell shows (labels, Yes/No,
   option order, numbers), never on stored ids (Task 8).
9. (round 1) No path leaves a non-archived NYA column on no screen (`unregister_existing`
   refusal, orphaned listing; Tasks 2, 5, 9).
10. (round 3) Open tabs see a teammate's edit whatever order the transactions committed in
    (`internal_stamp` is a count + sum(xmin) fingerprint, compared for difference; Task 2
    `test_internal_stamp_independent_of_commit_order`).
11. (round 3) An RFI back with NYA after NYA answered it is marked in words (pill, "Earlier
    round" cells, filter, export note), never left behind a finished-looking status (Tasks 4,
    8, 8b).
12. (round 3) A project without a log format sees no INC 3 action or export; the layout lives
    in one backend module, the frontend has no second copy (Tasks 5, 7, 8b, 9).

---

### Task 1: Pure rules module

**Files:**
- Create: `backend/internal_columns.py`
- Test: `tests/test_internal_columns.py`

**Interfaces (all pure, no I/O):**
```python
TYPES = ("text", "notes", "date", "choice", "yesno", "number", "person")
AVAILABLE_TYPES = TYPES[:-1]
SCOPES = ("view", "project")
KEY_PREFIX = "nya:"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
MAX_NAME, MAX_TEXT, MAX_NOTES = 80, 500, 10_000
MAX_OPTIONS, MAX_OPTION_LABEL, MAX_COLUMNS = 100, 80, 200
AUDIT_ACTIONS = ("internal_column_created", "internal_column_updated",
                 "internal_column_archived", "internal_column_restored", "internal_value_set")

class InvalidValue(ValueError):        # .code: "bad_text" | "too_long" | "bad_date" | "bad_number"
    def __init__(self, code: str): ...  #  | "bad_yesno" | "unknown_option" | "retired_option"
class InvalidColumn(ValueError):       # .code: "invalid_name" | "invalid_type" | "type_not_available"
    def __init__(self, code: str): ...  #  | "invalid_scope" | "invalid_options" | "too_many_options"

def column_key(col_id: str) -> str                      # "nya:" + id (ID_RE checked)
def parse_key(key: object) -> str | None                # "nya:hot" -> "hot"; anything else None
def split_fields(fields) -> tuple[Any, list[str]]       # (fields without nya: keys, nya keys in order)
def fold_name(name: str) -> str                         # reuse backend.store.fold_name (same folding as views/catalog)
def check_name(name: object) -> str                     # trimmed, 1..80, no control chars; else InvalidColumn("invalid_name")
def new_column_id(name: str, taken: set[str]) -> str    # NFKD ascii slug, max 36 chars, "col" if empty; "-2", "-3"... on clash
def name_conflict(name: str, scope: str, view_id: str | None,
                  columns: list[dict], exclude_id: str | None = None) -> dict | None
def check_new_column(body: dict) -> dict                # name/type/scope/viewId/options -> normalized; InvalidColumn
def validate_options(options: object, previous: list[dict] | None) -> list[dict]
def validate_value(column: dict, value: object) -> object  # normalized value or None; InvalidValue
def display_value(column: dict, value: object) -> str | None  # parity with frontend displayInternal
def may_list(column: dict, view: dict) -> bool          # project scope, or view scope with viewId == view["id"]
                                                        #   and viewCreatedAt == view["created_at"]
def copy_plan(sources: list[dict], view_id: str, columns: list[dict]) -> tuple[list[dict], list[str]]
    # "copy NYA columns" (Task 5): for each source column (any scope's definition) a new
    # view-scope column dict for view_id with the same name, type and options (ids, labels and
    # retired flags kept as they are, so option order and ids match the source), no values;
    # a source whose name clashes (name_conflict against `columns` + the copies planned so far)
    # is skipped and its name returned; archived sources are skipped too.
def sort_key(column: dict, value: object) -> tuple      # parity with frontend internalComparator:
    # choice: (0, option position) active before retired (1, position), unknown (2, 0);
    # number numeric; date ISO; yesno Yes < No; text/notes casefolded; None always last
```
(`storage_view_id` of the earlier draft is gone: values carry no view id, round 1.)
`check_new_column` also takes `itemKind` (default `"rfi"`, `store.check_item_kind`).
Rules:
- `name_conflict` (spec "Names"): among **non-archived** columns other than `exclude_id`, a
  project-scope name clashes (folded) with any column; a view-scope name clashes with the same
  view's columns and with any project-scope column. Returns the clashing column (its name is shown
  in the error).
- `validate_options(options, previous)`: input `[{id?, label, retired?}]`; an entry without `id`
  gets `o<N>` with N = 1 + max numeric suffix ever issued (from `previous`, retired ones
  included), so ids are never reused; every previous id must still be present (an option can be
  retired, never removed: `InvalidColumn("invalid_options")` otherwise); labels unique (folded)
  among all options incl. retired; order = input order.
- `validate_value` for `choice`: unknown id -> `unknown_option`; retired id -> `retired_option`
  **unless** it equals the currently stored value (handled by the store's no-op rule; the module
  only refuses).
- `display_value`: choice -> label (+ " (retired)"), unknown id -> "Unknown option" (never the id);
  yesno -> "Yes"/"No"; number -> `repr` without trailing `.0`; date -> `MM/DD/YYYY` (same as
  the app's `formatCalendarDate`, `frontend/src/lib/cellFormat.js:23`; storage stays ISO);
  None -> None. The parity fixture covers the date format.

- [ ] **Step 1: Write failing tests** in `tests/test_internal_columns.py`:
  `test_text_folds_newlines_and_caps_500` (`"a\r\nb\tc"` -> `"a b c"`; 501 chars -> `too_long`),
  `test_notes_keep_newlines_cap_10000`, `test_empty_text_clears`,
  `test_date_requires_iso_calendar_date` (`"2026-02-30"`, `"2026-2-3"`, `"2026-02-03T00:00"` ->
  `bad_date`; `"2026-02-28"` ok), `test_choice_refuses_retired_and_unknown`,
  `test_number_refuses_nan_inf_bool_and_huge` (`True`, `float("nan")`, `1e16`, `"3"` refused; `3`
  -> `3`, `2.50` -> `2.5`), `test_yesno_bool_only` (`1`, `"yes"` refused),
  `test_null_clears_every_type`, `test_name_conflict_rules` (project "Notes" vs view "notes" in
  inc-2 clash; view "Notes" in inc-2 vs view "Notes" in inc-3 no clash; archived columns never
  clash; `exclude_id` excludes self), `test_check_name_trims_and_refuses_control_chars`,
  `test_options_ids_stable_and_never_reused` (retire o2, add one -> `o3`, not `o2`; dropping o1 ->
  `invalid_options`), `test_option_labels_unique_folded`,
  `test_new_column_id_slug_and_clash` (`"Drawing / Spec Impact"` -> `drawing-spec-impact`;
  `"Hot"` with `{"hot"}` taken -> `hot-2`; `"——"` -> `col`),
  `test_display_value_retired_and_unknown_option`, `test_copy_plan_skips_clashes_and_archived`
  (copies keep option ids/labels/retired flags; a name taken in the target view is skipped and
  named), `test_sort_key_choice_option_order_not_id` (`o10` placed before `o2` in the options
  list sorts first; retired after active; None last), `test_check_new_column_item_kind`
  (`"submittal"` refused, missing -> `"rfi"`), `test_parse_key_roundtrip_and_rejects_others`
  (`"nya:hot"` -> `"hot"`; UUID key, `"nya:"`, `"nya:Hot"`, `None` -> None),
  `test_split_fields` (`None` and `"*"` pass through with `[]`; `["title", "nya:a", "nya:b"]` ->
  `(["title"], ["nya:a", "nya:b"])`), `test_person_type_not_available`.
- [ ] **Step 2: Run** `poetry run pytest tests/test_internal_columns.py -q` -> FAIL (module missing).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** same command -> PASS; then `poetry run pytest -n auto` green.
- [ ] **Step 5: Commit** `feat(internal-columns): pure rules module`.

**What can go wrong**
- *Python and JS validation drift* (the frontend mirrors limits for instant feedback): the server
  is the authority; Task 6 copies the constants and a shared fixture list of cases
  (`tests/data/internal_values_cases.json`, read by both pytest and vitest) keeps them aligned.
- *Unicode names folding differently from views*: reuse `backend.store.fold_name` (one folding
  everywhere), never a new casefold.
- *Float noise* (`0.1 + 0.2`): numbers are stored as entered (JSON number); no arithmetic.
- *Slug from a non-Latin name* is empty: fallback `col`, then `col-2`... (tested).

### Task 2: Migration 18 + store (the only hot-file task)

**Files:**
- Modify: `backend/db.py` (`_MIGRATION_INTERNAL_COLUMNS`, `MIGRATIONS` += `(18, ...)` after the
  migration-17 entry, `DATA_TABLES` `:648` += `"internal_columns", "internal_values"`),
  `backend/store.py` (protocol methods, `PROJECT_DATA_TABLES` `:101` += both tables, errors;
  round 3: `VIEW_GENERATION_SKIP_CONFIG` += `"log_layouts"`, a setting no view build reads, so
  turning a layout on or off never empties the view caches; pinned by extending
  `test_view_generation_moves_on_view_input_writes_only` with a `set_config(.., "log_layouts", ..)`
  that leaves the generation unchanged),
  `backend/pg_store.py` (implementation; `create_view` `:1100`, `update_view` `:1108`,
  `update_views` `:1116`, `delete_view` `:1140` guards), `tests/fakes.py` (same in memory;
  `_GENERATION_NEUTRAL` `:1927`), `backend/acc/fields.py:123` (`custom_key_allowed` refuses the
  `nya:` prefix)
- Test: `tests/test_store_contract.py` (+ bump the four `list(range(1, 17))` asserts to
  `list(range(1, 19))`, or `(1, 18)` -> `(1, 19)` if 17 landed and bumped them already),
  `tests/test_acc_fields.py`

**Migration (expand-only; new tables only, so `tests/test_migrations_lint.py` passes):**
```sql
-- Migration 18: NYA internal columns (docs/superpowers/specs/2026-12-04-internal-columns-design.md).
-- No foreign keys (like view_decisions): values outlive a deleted view; unregister keeps them.
CREATE TABLE internal_columns (
    project_id  text NOT NULL,
    id          text NOT NULL CHECK (id ~ '^[a-z0-9][a-z0-9-]{0,39}$'),
    item_kind   text NOT NULL DEFAULT 'rfi' CHECK (item_kind IN ('rfi')),  -- as views.item_kind
    name        text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 80),
    type        text NOT NULL CHECK (type IN ('text','notes','date','choice','yesno','number','person')),
    scope       text NOT NULL CHECK (scope IN ('view','project')),
    view_id     text NULL,
    view_created_at timestamptz NULL,   -- the owning view's created_at (identity: view ids can be reused)
    options     jsonb NOT NULL DEFAULT '[]',
    archived_at timestamptz NULL,
    archived_by text NULL, archived_by_name text NULL,
    version     int NOT NULL DEFAULT 1,
    created_at  timestamptz NOT NULL, created_by text NOT NULL, created_by_name text NULL,
    updated_at  timestamptz NOT NULL, updated_by text NOT NULL, updated_by_name text NULL,
    PRIMARY KEY (project_id, id),
    CHECK ((scope = 'view') = (view_id IS NOT NULL))
);
CREATE INDEX internal_columns_view ON internal_columns (project_id, view_id) WHERE view_id IS NOT NULL;
CREATE TABLE internal_values (
    project_id      text NOT NULL,
    column_id       text NOT NULL,      -- the column row says the kind and the owning view
    item_id         text NOT NULL,      -- the RFI id for item_kind 'rfi'
    value           jsonb NULL,
    version         int NOT NULL CHECK (version >= 1),
    updated_at      timestamptz NOT NULL,
    updated_by      text NOT NULL,
    updated_by_name text NULL,
    PRIMARY KEY (project_id, column_id, item_id)
);
```
No `(project_id, view_id, column_id)` index (the draft had one) and no `view_id` in
`internal_values` (round 1: the column fixes it, and a future re-homing of an orphaned view
column is then a one-row update of `internal_columns`, never a primary-key rewrite of its
values): every value read is "these columns, optionally these items", which the primary key's
`(project_id, column_id, ...)` prefix serves. No other index (round 3: the earlier
`internal_values_changed (project_id, updated_at)` index served a `max(updated_at)` stamp that
misses out-of-order commits; it is dropped with that stamp, see `internal_stamp`);
`internal_columns` is small (<= a few hundred rows per project) and needs none. `view_created_at` is set at creation from `views.created_at` (view scope) and NULL
for project scope; a column binds to a view only while `(view_id, view_created_at)` both match,
since `create_view` accepts caller-given ids (`store.py:794-803`: starter `inc-N`,
`conditions_cli migrate-legacy --replace`) and a deleted view's id can come back.
`updated_by` = `"{oid}|{upn}"` (as `view_decisions.decided_by`); `updated_by_name` = the Entra
display name at write time (`User.name`), so "Changed by <name>" needs no lookup and no id.

**Store errors (`backend/store.py`, next to `StaleView`):** `InternalValueConflict(current: dict)`,
`StaleInternalColumn(current: dict)`, `ViewHasInternalColumns(view_id, names: list[str])`,
reuse `DuplicateName(name, "internal_column")` (`backend/errors.py`), `ValueError` codes
`"unknown_internal_column"`, `"foreign_internal_column"`, `"too_many_columns"`, `"view_missing"`,
`"view_not_shared"`.

**Interfaces (Store protocol; dict keys camelCase as the API returns them):**
```python
def list_internal_columns(self, project_id: str, *, include_archived: bool = False) -> list[dict]
    # [{id, key, name, type, scope, viewId, viewCreatedAt, options, archivedAt, archivedBy,
    #   version, createdAt, createdBy, updatedAt, updatedBy}], ordered by created_at, id.
    # The *By fields hold the raw "oid|upn" for the store's callers; the routes map them to
    # display names (Task 5) and never return them raw.
def internal_stamp(self, project_id: str) -> str
    # Round 3: an opaque, commit-order-independent fingerprint of the project's NYA data, the
    # `_GEN_PART` pattern of `view_generation` (pg_store.py: "commit order does not matter,
    # unlike max(row_updated_at)"): ONE statement
    #   SELECT concat_ws('|', <_GEN_PART over internal_values WHERE project_id = %(p)s>,
    #                         <_GEN_PART over internal_columns WHERE project_id = %(p)s>)
    # (reuse the `_GEN_PART` template, never a copy). Any committed insert/update moves it,
    # whatever its updated_at and whenever it commits; a no-op write (same-value retry) does
    # not. Cost: one heap pass over the project's internal rows (<= ~40k rows at 6 columns x
    # 6.5k RFIs, a few ms; measured in the Task 4 timing test). Fake: a per-project counter
    # bumped by every internal write that changes a row, returned as str.
    # Replaces `internal_changed_at` / max(updated_at) of round 2: a write stamped t1 that
    # waits on the column row lock and commits after a write stamped t2 > t1 never raised
    # the max, so open tabs missed it for good.
def get_view_decision(self, project_id: str, view_id: str, rfi_id: str) -> ViewDecision | None
    # one PK lookup (the write-membership check; never the whole view's decisions)
def get_internal_cell(self, project_id: str, column_ids: list[str],
                      rfi_id: str) -> dict[str, dict]
    # the detail panel's read (one RFI, PK lookups): {column_id: {value, version, updatedAt,
    #   updatedByName}}, tombstones included
def create_internal_column(self, project_id: str, column: dict, *, by: str,
                           add_to_view: tuple[str, int, list | None] | None = None) -> tuple[dict, dict | None]
    # one tx: _locked_views (project row lock); view scope -> view exists + shared
    # (else ValueError view_missing / view_not_shared); MAX_COLUMNS; name_conflict ->
    # DuplicateName; id = new_column_id(name, all ids incl. archived); insert; audit
    # internal_column_created; add_to_view=(view_id, expected_version, draft_columns):
    # StaleView if the version moved, else the view's columns become draft_columns (or the
    # stored columns when None) + {key, label: name, type: "nya-<type>", category: "nya",
    # enabled: True}, through the same column checks as update_view, via plan_view_update +
    # _UPSERT_VIEW (audited view_updated): ONE views write for create + list + the panel's
    # draft -> (column, updated view | None)
def update_internal_column(self, project_id: str, col_id: str, *, expected_version: int,
                           by: str, name: str | None = None,
                           options: list | None = None) -> dict
    # project lock; KeyError unknown; StaleInternalColumn(current) on version; name_conflict
    # (exclude self; skipped while archived, re-checked on restore); validate_options(options,
    # previous); version + 1; audit internal_column_updated {column, before, after}
def set_internal_column_archived(self, project_id: str, col_id: str, archived: bool, *,
                                 expected_version: int, by: str) -> dict
    # restore: view scope needs its view to exist, be shared AND have
    # views.created_at == column.view_created_at (else ValueError view_missing: a view
    # recreated under the same id is another view), name_conflict (DuplicateName),
    # MAX_COLUMNS; audit archived/restored
def get_internal_values(self, project_id: str, column_ids: list[str], view_id: str,
                        view_created_at: datetime,
                        rfi_ids: list[str] | None = None) -> dict[tuple[str, str], tuple[str, int, str]]
    # -> {(column_id, rfi_id): (value_json_text, version, type)} INCLUDING tombstones ("null"), only
    #   for columns listable on this view. ONE statement (the listable/archived check and the
    #   storage view id are folded in, so a rows request costs one round trip, cache hit or not):
    #   (people-directory round 3: the third element is the column type, so phase 2's overlay
    #   finds Person keys without a list_internal_columns read; phase 1 ignores it)
    #   SELECT v.column_id, v.item_id, v.value::text, v.version, c.type
    #     FROM internal_columns c
    #     JOIN internal_values v ON v.project_id = c.project_id AND v.column_id = c.id
    #    WHERE c.project_id = %s AND c.item_kind = 'rfi' AND c.id = ANY(%s)
    #      AND c.archived_at IS NULL
    #      AND (c.scope = 'project' OR (c.view_id = %s AND c.view_created_at = %s))
    #     [AND v.item_id = ANY(%s)]
    #   (PK range scan per column; EXPLAIN checked in the Task 4 timing test). The value stays
    #   JSON text (never parsed); the fake returns json.dumps of its stored value so both
    #   stores give the same shape.
def set_internal_value(self, project_id: str, *, column_id: str,
                       rfi_id: str, value, expected_version: int | None, by: str,
                       by_name: str | None, audit: dict) -> dict
    # one tx (below); -> {value, version, updatedAt, updatedBy}
def get_internal_value_times(self, project_id: str, column_ids: list[str],
                             rfi_ids: list[str]) -> dict[tuple[str, str], datetime]
    # round 3: updated_at of non-null values, PK lookups for the given RFIs only (the rows
    # "back with NYA"; Task 4 `_earlierRound`)
def count_internal_values(self, project_id: str) -> dict[str, int]   # non-null values per column
def internal_column_values(self, project_id: str, col_id: str) -> list[dict]
    # every non-null value of one column (archived export): [{rfiId, value, updatedAt, updatedBy}]
    # (the view comes from the column row)
def add_internal_columns(self, project_id: str, definitions: list[dict], *, view_id: str,
                         expected_version: int, draft_columns: list | None, by: str,
                         by_name: str | None) -> tuple[list[dict], list[str], dict]
    # Several view-scope columns into one view in ONE write (round 1 "Add NYA columns from
    # another view"; round 2 "Add the INC 3 log's team columns"). `definitions` =
    # [{name, type, options, origin}] where origin = {copiedFrom: {column, view}} (the copy
    # route builds them from the source columns it read) or {preset: "inc3-log"} (the preset
    # route, from backend/log_layouts.py `preset_columns`, round 3). One tx under
    # _locked_views: target view
    # exists + shared (view_missing / view_not_shared), StaleView on version, every
    # definition re-checked (check_name / options rules; a bad one -> ValueError, nothing
    # written), copy_plan against the project's non-archived columns (a folded-name clash is
    # skipped and named), MAX_COLUMNS for the whole batch (too_many_columns, nothing
    # written), new ids via new_column_id, one internal_column_created audit per column
    # (detail carries the origin), then ONE views write appending the new keys to
    # draft_columns (as create's add_to_view) -> (created, skipped names, updated view).
    # New columns hold no values.
```
`create_view(..., strip_foreign=True, copy_internal=False)`: with `copy_internal=True` (Save
as with "Copy this view's NYA columns (empty)", Tasks 5 and 7) the foreign view-scope keys are
not just dropped: inside the same transaction each becomes a new view-scope column of the new
view (`copy_plan`, same audit as above with `copiedFrom`), its key replaces the old one at the
same position, and clashes / the limit go to `row["_dropped_internal"]` as before.
Every column write method (`create_internal_column`, `update_internal_column`,
`set_internal_column_archived`) also takes `by_name: str | None` and stores it next to `by`.

`set_internal_value` transaction (Postgres; the fake mirrors it under its lock):
```sql
SELECT archived_at, scope, view_id, type, options, version FROM internal_columns
 WHERE project_id = %s AND id = %s FOR SHARE;           -- archived meanwhile -> ValueError("archived")
-- re-validate under the lock: validate_value(column_as_locked, value); a choice retired since the
--   route's check raises InvalidValue("retired_option") unless it equals the stored value
SELECT value, version, updated_at, updated_by, updated_by_name FROM internal_values
 WHERE project_id = %s AND column_id = %s AND item_id = %s FOR UPDATE;
-- stored value == new value (jsonb equality) -> return current, no write, no audit (idempotent
--   retry; also covers a stale expected_version when the value already matches)
-- expected_version != stored version (None = no row) -> InternalValueConflict(current)
-- no row:  INSERT ... VALUES (..., version 1) ON CONFLICT DO NOTHING; rowcount 0 -> re-read the
--          winner's row, then the SAME order: equal value -> return current (no audit), else Conflict
-- row:     UPDATE ... SET value, version = version + 1, updated_at, updated_by, updated_by_name
--          WHERE ... AND version = %(expected)s; rowcount 0 -> Conflict
INSERT INTO audit_log ... 'internal_value_set', {column, columnName, view, viewName, rfi,
  rfiNumber, before, after, version}
  -- view / viewName are the route's `audit` dict: null for a private view (Task 5)
```
`FOR SHARE` on the column row makes archive (which takes `FOR UPDATE` via the project lock path:
`set_internal_column_archived` also selects the column `FOR UPDATE`) and value writes serialize:
no value lands on a column archived in the same instant. The RFI row is **not** locked (unlike
`_decide`, `pg_store.py:1949`): membership is checked by the route just before (Task 5) and a value
written for an RFI that leaves the view in the same millisecond is harmless (kept, shown again if
it returns). Not locking `rfis` keeps value writes from waiting on sync upserts.

View guards (inside the existing locked transactions, so no time-of-check race). "The view owns
a column" always means `column.view_id == view.id AND column.view_created_at == view.created_at`:
- `delete_view`: after `_locked_views`, if the view owns non-archived view-scope columns ->
  `ViewHasInternalColumns(view_id, names)`. New read-only helper
  `views_owning_internal_columns(project_id, view_ids) -> dict[view_id, list[name]]` (no lock) so
  callers that delete several views (`conditions_cli migrate-legacy --replace`, Task 5) can refuse
  before writing anything.
- `update_view` / `update_views` / `create_view`: if the resulting `visibility` is private and the
  view owns non-archived columns -> `ViewHasInternalColumns`. For the resulting `columns`: every
  `nya:` key must name an existing column (archived allowed) -> else
  `ValueError("unknown_internal_column")`; a view-scope column of another view ->
  `ValueError("foreign_internal_column")`. `create_view` with `strip_foreign=True` (the route's
  "Save as" path, Task 5) drops foreign view-scope keys instead and returns their names in
  `row["_dropped_internal"]` (popped by the route; never stored).
- `set_platform_project` (`pg_store.py:733`): unchanged; it deletes only when no RFI data exists,
  and values need RFIs (as `view_decisions`, which it keeps too).
- `unregister_existing` (`pg_store.py`; its loop `for table in (*_CAT_TABLES, "views",
  "highlight_rules")` deletes every view of the project directly, bypassing the `delete_view`
  guard): **refuses** with `ValueError("project has NYA columns")` while the project has any
  non-archived internal column (one `EXISTS`, next to the members refusal; `projects_cli
  unregister-existing` already maps the ValueError to exit 2). Archived columns and all values
  stay under the id (as `view_decisions`); add the two names to the comment there. Backstop for
  any other path that removes a view (a direct DB edit, a future route):
  `list_internal_columns(include_archived=True)` returns non-archived view-scope columns whose
  `(view_id, view_created_at)` matches no view with `orphaned: True`, and `GET
  /internal-columns?all=1` lists them under "View deleted" (archivable by `edit_settings`, then
  exportable like any archived column), so no column holding values is ever on no screen.

- [ ] **Step 1: Write failing contract tests** (both stores via the `store` fixture,
  `test_store_contract.py:31`):
  `test_internal_column_create_list_archive_restore`,
  `test_internal_column_create_adds_to_view_in_one_tx` (stale view version -> `StaleView`, no
  column row created),
  `test_internal_column_view_scope_needs_shared_existing_view`,
  `test_internal_column_name_conflict` (and `DuplicateName` on restore after a same-name column
  was created meanwhile),
  `test_internal_column_ids_never_reused_after_archive`,
  `test_internal_column_update_stale_version`,
  `test_internal_column_limit_200`,
  `test_internal_value_cas_conflict_returns_current` (two writers, same expected version -> the
  second raises with the first's value, version 1),
  `test_internal_value_retry_same_value_is_ok` (expected stale but value equal -> returns
  current, no new audit row, version unchanged; **also the first-write case**: two writers both
  with `expected_version=None` and the same value -> both succeed, one audit row, version 1),
  `test_internal_value_revalidated_under_lock` (retire option o2, then `set_internal_value` with
  `o2` as if validated against a stale column snapshot -> `InvalidValue("retired_option")`,
  nothing written; with `o2` already stored -> no-op success),
  `test_restore_refused_when_view_id_recreated` (view-scope column on `inc-3`, archive, delete
  the view, create a new `inc-3` -> restore raises `ValueError("view_missing")`; the new
  `inc-3` does not own the old column for the delete/private guards either),
  `test_views_owning_internal_columns`,
  `test_get_view_decision_single_row`, `test_internal_stamp_moves_on_value_and_column_writes`
  (round 3: create, rename, archive, set value, clear -> each moves the stamp; a same-value
  retry and a refused write do not; a rows read does not),
  `test_internal_stamp_independent_of_commit_order` (round 3, Postgres only, two connections:
  A begins `set_internal_value` with an earlier `updated_at` and is held before commit (it
  waits on the column row, `FOR SHARE` vs an open `FOR UPDATE` from a third connection, or a
  test hook between the write and the commit); B writes another cell and commits; read stamp
  S1 (B's value visible); release A; read S2 -> `S2 != S1`. The same sequence with the old
  `max(updated_at)` query is asserted to give equal stamps in the test's docstring example,
  so the reason is pinned),
  `test_get_internal_cell_includes_tombstones`, `test_get_internal_value_times` (round 3:
  non-null values only, only the given RFIs),
  `test_migration_18_objects_exist` (Postgres only: `to_regclass('internal_columns')`,
  `to_regclass('internal_values')` not null, and `to_regclass('internal_values_changed')` IS
  null (round 3: the index is gone); catches
  a migration skipped because its number was already recorded),
  `test_internal_value_clear_keeps_tombstone_version` (clear -> value None, version 2; read back
  includes the tombstone; next write needs expected 2),
  `test_internal_value_refused_on_archived_column`,
  `test_internal_value_audited_same_transaction` (audit row present with before/after and names;
  a failing write leaves no audit row),
  `test_internal_values_project_scope_shared_view_scope_separate` (project column: one value
  across views; view column: inc-2 and inc-3 values independent),
  `test_internal_writes_do_not_move_view_generation` (pattern of
  `test_view_generation_moves_on_view_input_writes_only`, `:1355`: create without `add_to_view`,
  update, archive, restore, set value -> `view_generation` unchanged; `add_to_view` moves the
  context part only),
  `test_count_internal_values`, `test_internal_column_values`,
  `test_delete_view_refused_while_owning_columns` (archived-only -> allowed),
  `test_view_made_private_refused_while_owning_columns`,
  `test_view_columns_refuse_unknown_and_foreign_internal_keys` (create, update, update_views),
  `test_create_view_strip_foreign_reports_dropped`,
  `test_data_tables_list_internal_tables` (`DATA_TABLES`, `PROJECT_DATA_TABLES`),
  `test_unregister_existing_keeps_internal_rows` (archived only -> unregister runs, rows kept),
  `test_unregister_existing_refused_with_live_internal_columns` (a non-archived column ->
  ValueError, nothing deleted: views, catalog and project row intact),
  `test_list_internal_columns_marks_orphaned_view_columns` (the `views` row deleted directly:
  the non-archived column is listed with `orphaned: True`),
  `test_migration_18_item_kind_default` (Postgres: `item_kind` defaults to `'rfi'`, `'submittal'`
  refused by the CHECK),
  `test_add_internal_columns_one_tx` (copies get new ids, same name/type/options, no values,
  one audit each with its origin (`copiedFrom` / `preset`); stale view -> StaleView, nothing
  created; a clash skipped and named; over the limit -> too_many_columns, nothing created; an
  invalid definition -> ValueError, nothing created),
  `test_create_view_copy_internal_replaces_foreign_keys` (Save as with copy: the new view lists
  new keys at the same positions; the source view's columns untouched);
  in `tests/test_acc_fields.py`: `test_custom_key_allowed_refuses_nya_prefix`.
- [ ] **Step 2: Run** `poetry run pytest tests/test_store_contract.py -k "internal or owning or
  foreign" -q -n auto` -> FAIL.
- [ ] **Step 0: Gate.** On this branch, rebased onto the tip of `release/next2`: `poetry run
  python -c "from backend import db; print(db.MIGRATIONS[-1][0])"` prints `17` (small-batch
  and retire-legacy A-D merged into the integration branch; retire adds no migration; `main` is not required: merging to `main` is a
  user-approved deploy). If not, stop and report to the orchestrator; do not pick another
  number. Re-grep this task's anchors (`def unregister_existing`, `def create_view`,
  `def delete_view`, `_GENERATION_NEUTRAL`, `DATA_TABLES`, `PROJECT_DATA_TABLES`).
- [ ] **Step 3: Implement** migration, protocol, Postgres store, fake (`_GENERATION_NEUTRAL` +=
  `list_internal_columns, get_internal_values, count_internal_values, internal_column_values,
  update_internal_column, set_internal_column_archived, set_internal_value,
  internal_stamp, get_internal_value_times, get_view_decision, get_internal_cell,
  views_owning_internal_columns`;
  `create_internal_column` and `add_internal_columns` call `self._moved()` themselves only when
  they wrote the view, and go in `_GENERATION_SELF`; find both sets with `grep -n
  "_GENERATION_NEUTRAL\|_GENERATION_SELF" tests/fakes.py`, release/next2 changed their contents), `custom_key_allowed` (`and not key.startswith("nya:")`).
- [ ] **Step 4: Run** fast suite `poetry run pytest -n auto` green; Postgres (local DB, no `-n`):
  `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local PG_TEST_DB=cadocmgr_test_internal poetry run pytest -rs
  tests/test_store_contract.py tests/test_migrations_lint.py tests/test_db.py` green (no `-n`;
  any skipped `db` test, e.g. `test_internal_stamp_independent_of_commit_order`, = failed
  step).
- [ ] **Step 5: Commit** `feat(internal-columns): migration 18 and store`.

**What can go wrong**
- *Migration number clash*: numbers are fixed (17/18/19/20) and Task 2 waits for 17 on the
  integration branch (Step 0). `migrate()` skips recorded versions without comparing DDL, so the migration-list
  asserts alone would not catch a skipped migration: `test_migration_18_objects_exist` checks
  the tables and index really exist. Recovery after a wrong local run: recreate the local DBs
  (Global Constraints).
- *View id reused after delete* (starter `inc-N`, `migrate-legacy --replace`): ownership and
  restore compare `view_created_at` as well as the id (tested), so an old archived column never
  binds to a new, unrelated view.
- *Value validated against a stale column*: re-validated under `FOR SHARE` in the transaction
  (tested).
- *Deploy overlap* (old app version on the migrated schema): only new tables; old code never
  touches them. Rollback to the old app keeps the data; nothing reads it.
- *Lost update between two editors*: the CAS (`version = expected`) plus `FOR UPDATE` on the value
  row; `INSERT ... ON CONFLICT DO NOTHING` for the first write (two first writers: one wins, the
  other gets 409 with the winner's value).
- *Lost response, client retries*: the "stored == new -> success" rule (tested) avoids a false
  conflict toast.
- *Tombstone version missing from reads* -> client sends `expectedVersion: null` against a row
  that exists -> endless conflicts: reads include tombstones (tested).
- *Archive racing a value write*: `FOR SHARE` / `FOR UPDATE` on the column row (tested sequence in
  the fake; Postgres covered by the contract run).
- *View delete racing column creation*: both take the project row lock (`_lock_project`,
  `pg_store.py:680`), so one sees the other's result.
- *Lock contention*: value writes never take the project lock or the RFI row; only column
  definition changes (rare) do.
- *`audit_log` growth* (Notes up to 10 kB before + after): ~1-2 k edits/day at most; accepted
  (loud history > small table). Noted in the spec.
- *`truncate_all` / `local_db` refresh*: `truncate_all` empties every table in the schema
  (`db.py:692-706`); the local refresh dumps the whole schema; both pick up the new tables with no
  change.

### Task 3: Permission `edit_internal`

**Files:** Modify `backend/access.py`; Test `tests/test_access.py`.

`ACTIONS` (`access.py:6-9`) gains `"edit_internal"` **at the end** (so `_FULL = ACTIONS[:6]`,
`:11`, keeps the same six). Policy (`:12-19`): `("principal", True)` and `("pm", True)` become
`_FULL | {"edit_internal"}`; `("staff", True)` += `"edit_internal"`; `("principal", False)` stays
`{"view", "export"}`; admins get every action by `allowed` (`:45`). `permissions()` (`:52`) then
lists it for `/api/me` and the project list automatically; the frontend reads it with
`can(project, "edit_internal")` (pattern `MainPage.jsx:185`).

- [ ] **Step 1: Failing test** `test_edit_internal_roles`: allowed for admin (assigned or not), pm,
  assigned principal, staff; refused for unassigned principal and a non-member
  (`Access(None, False)`); `test_full_slice_unchanged` (`_FULL == {view, export, decide,
  edit_rules, manage_members, edit_settings}`).
- [ ] **Step 2: Run** `poetry run pytest tests/test_access.py -q` -> FAIL.
- [ ] **Step 3: Implement.** `grep -rn "ACTIONS\[" backend` must show only `access.py:11`.
- [ ] **Step 4: Run** fast suite green (frontend permission fixtures that list exact actions:
  `grep -rn "create_project" frontend/src --include=*.test.js --include=*.test.jsx` (no `**` glob: Git Bash has no globstar, so `**` would skip `components/setup/__tests__`; or use the Grep tool) and update any exact-list assertion).
- [ ] **Step 5: Commit** `feat(access): edit_internal action`.

**What can go wrong**
- *Inserting the action mid-tuple* would shift `ACTIONS[:6]` and silently grant/remove rights:
  appended at the end, and `test_full_slice_unchanged` pins the slice.
- *Frontend tests asserting the exact permission list* break: run the full vitest in Step 4.

### Task 4: Row overlay (views.py)

**Files:**
- Create: `backend/internal_overlay.py`
- Modify: `backend/views.py` (`_group_result` `:1956`, `_view_rows` `:2087-2145`,
  `_current_view` `:2443-2462`, `prewarm_group` `:2062`, `entry_groups` `:2045`, `_row`
  (round 3, `_backWithNya` / `BACK_FIELD`)), new
  `ViewService.listed_in_view(view, rfi_id) -> bool`; `backend/inc3_log.py` (round 3,
  `back_with_nya_since`); the field list entry for "Back with NYA since" wherever
  `RECEIVED_FIELD` / `RESPONDED_FIELD` are registered for the catalog and `userInput/fieldList.json`
  (re-grep `receivedByNyaAt` across `backend/` and `frontend/src`, `grep -rn`, and add the new
  key at each place the responded field appears)
- Test: `tests/test_internal_overlay.py` (behaviour, both stores where it reads the DB), timing
  test in the same file marked `timing` + `db`; `tests/test_inc3_log.py` (round 3)

**Interfaces:**
```python
# backend/internal_overlay.py
def listed_columns(view: dict, columns: list[dict], keys: list[str]) -> list[dict]
    # non-archived columns whose key is in `keys` and `may_list(column, view)`, in `keys` order
def overlay(store, project_id: str, view: dict, buckets: dict[str, list[dict]],
            keys: list[str], *, raw: bool = True) -> None
    # rows are the per-request copies made in _view_rows (never cached objects): sets every
    # requested nya key to the stored value or None, and row["_internal"] = {key: version}
    # (version only; tombstones too) for keys with a stored row. Who/when is NOT in the rows
    # (size: ~3.5 MB of meta on the All group); it comes back in the PUT answer, the 409 body
    # and the per-RFI detail read.
    # Keys not listable for this view: the row gets key = None and no _internal entry.
    # raw=True (the rows route only, which answers through json_response / orjson): values
    # are set as orjson.Fragment(value_json_text) (orjson 3.13 is locked; Fragment since
    # 3.10), so the DB text is embedded without parse + re-dump. raw=False: values are
    # json.loads'ed plain Python (one row, negligible cost). Round 1: the decision route
    # (`POST /views/{view}/decisions`, app.py `decide`) returns
    # `jsonable_encoder(views.decide_view(...))`, and its 409 `Conflict(row, bucket)` body goes
    # through the exception handler's `jsonable_encoder(...)` too; jsonable_encoder cannot
    # encode an orjson.Fragment (no __dict__, not iterable -> ValueError -> 500). So
    # `_current_view` (decide answer and Conflict row) always overlays with raw=False, and no
    # Fragment ever leaves the rows route. Python code never compares Fragment values.
    # One store call: get_internal_values (no list_internal_columns read), plus one
    # get_internal_value_times only when a loaded row has _backWithNya (round 3); rfi_ids
    # passed when the rows number <= 500, else None (whole columns).
```
Rows requests carry only the **enabled** `nya:` keys of the view (as any other column): the
detail panel reads its NYA fields itself (`GET /views/{view}/internal-values?rfiId=`, Task 5),
so disabled keys never inflate the All group.
Changes in `views.py`:
- `_group_result` (`:1956`): first line `fields, _ = split_fields(fields)`, so the cache key
  (`:1971-1975`), `_row_memo` and `_build_group` never see `nya:` keys. All callers (requests,
  `prewarm_group` `:2075-2078`, `entry_groups` -> prewarm) therefore share one key whatever
  internal columns a view lists.
- `_view_rows` (`:2087`): `fields = self._parse_fields(fields)`; `acc_fields, nya_keys =
  split_fields(fields)`; pass `acc_fields` to `_group_result` and to `self.prewarm.note`
  (`:2103-2106`); after the loop that builds `out` (`:2112-2118`, rows are already new dicts
  `{**p.row, "newState": state}`), `if nya_keys:` first `stamp =
  self.store.internal_stamp(self.project_id)` (read **before** the values, so an edit
  committed between the two reads leaves the payload's stamp different from the next
  refresh's and the tab reloads once), then `overlay(self.store, self.project_id, view, out,
  nya_keys)`, and the response gains `internalStamp` (the opaque string; round 3, replaces
  round 2's `internalChangedAt`). Without `nya:` keys the field is absent and neither read
  runs. The timing log line gains `, %d internal, %d ms overlay` only when keys are
  non-zero.
- **"Back with NYA" (round 3).** A returned RFI keeps its NYA values from the earlier round
  (spec "One row per RFI"), so the row must say it is a new round, loudly, without per-round
  rows. Pure helper `inc3_log.back_with_nya_since(data, became, first_seen, user_id) ->
  datetime | None` (next to `first_response_at`; reuses `_responses`): returns `became`
  (`rfi.became_candidate_at`, stamped on every entry into group 1, `rfi_rules.enters_with_nya`)
  when **all** hold: the RFI is in group 1 ("With NYA now", `rfi.view_group`), `became` is
  not None and later than `first_seen` (a re-entry, not the first import: the same rule
  `_new_state_at` uses for "joined"), NYA (the connected account, `ctx["user_id"]`) has at
  least one response, and NYA's **latest** response was created before `became`; else None.
  `_row` (`views.py`, where `RESPONDED_FIELD` is built) sets `row["_backWithNya"] =
  since.isoformat()` only when not None (key absent otherwise: no size cost on the All
  group). Every input (`data`, `became_candidate_at`, `first_seen_at`, `view_group`) is in
  the `rfis` row, so the result is keyed by the row version in `ROW_MEMOS` like any built
  field; `user_id` is part of the context key already. It is computed whatever `fields` says
  (a marker, not an optional column), and also offered as a selectable derived field "Back
  with NYA since" (`BACK_FIELD = "backWithNyaSince"`, type `datetime`, registered next to
  `RECEIVED_FIELD` / `RESPONDED_FIELD`), so it can be shown, filtered, sorted and exported.
  Known limit (stated in the release note): an RFI already back with NYA when the project was
  first synced is not flagged (`became == first_seen`).
  Overlay: for rows with `_backWithNya` and `nya_keys`, `overlay` adds `row["_earlierRound"]
  = [keys whose stored value is non-null and whose updated_at is before the row's
  `_backWithNya`]`. The times come from **one** extra statement, run only when at least one
  loaded row is flagged: `store.get_internal_value_times(project_id, column_ids, rfi_ids) ->
  {(column_id, rfi_id): updated_at}` (PK lookups for the flagged RFIs only; a hot-file
  method, so it is added in Task 2 with a contract test `test_get_internal_value_times`, and
  listed in `_GENERATION_NEUTRAL`). The "one store call" rule below becomes "one call, plus
  one when a loaded row is back with NYA".
- `_current_view` (`:2443`): after building the row (`:2462`), overlay with the view's
  **enabled** `nya:` keys (`[k for k in column_keys(view["columns"]) if parse_key(k)]`), the same
  set a rows request carries, **with `raw=False`** (plain values: both its callers, the decide
  answer and the `Conflict` 409 body, are encoded by `jsonable_encoder`), so a decision
  response never blanks the row's visible internal values.
- `listed_in_view(view, rfi_id)`: the write rule's membership test, the same checks as
  `_current_view` (`:2447-2459`: live, NYA-marked, in scope, view filter, `_place` bucket not
  None) **plus** `not rfi.ignored` (`store.py:310`) and `rfi.view_group is not None`, but cheap
  on a warm project: `gen = self._generation()` (the ~1 s `GENERATIONS` cache, `views.py:1597`;
  never `self.store.view_generation` directly: that is 13 count+sum(xmin) subqueries);
  `(ctx, cctx)` via `self._cached_ctx(gen, ("conditions", True), ...)`; the compiled
  `_plan(view, cctx, [])` cached in a small per-service LRU keyed by `(view id, view version,
  self._ctx_key(gen, "plan"))`; the decision via the new single-row
  `store.get_view_decision(project, view, rfi)` passed to `_place` as `{rfi_id: d}` (never
  `get_view_decisions`, which reads every decision of the view, `pg_store.py:1909`). A write on a
  warm project costs: the RFI row + one decision PK lookup.
- `rfi_detail` (`:2255`): **unchanged** (refinement: the detail panel reads internal values from
  the live table row; see Refinements).

- [ ] **Step 1: Failing tests** (`tests/test_internal_overlay.py`):
  `test_overlay_sets_values_and_meta`,
  `test_overlay_includes_tombstone_version`,
  `test_overlay_ignores_foreign_view_scope_key` (INC 2 column key requested on INC 3 -> `None`,
  no `_internal` entry),
  `test_overlay_ignores_archived_column`,
  `test_overlay_never_mutates_cached_rows` (two requests; mutate a returned row; the third
  request's row is clean; `GROUP_CACHE` entry rows lack `nya:` keys),
  `test_nya_keys_do_not_change_group_cache_key` (rows with `fields=title` then
  `fields=title,nya:hot` -> second is a cache hit: timing log says `hit`),
  `test_edit_shows_on_next_request_with_cache_hit` (build group, `set_internal_value`, request
  again: log `hit`, row carries the new value and version),
  `test_no_internal_keys_no_internal_reads` (spy store: `get_internal_values` /
  `list_internal_columns` never called for a view without `nya:` keys),
  `test_overlay_one_store_call` (spy: exactly one `get_internal_values`, no
  `list_internal_columns`, on a `GROUP_CACHE` hit with no row back with NYA),
  `test_overlay_meta_is_version_only` (`_internal` = `{key: int}`; no `updatedBy`/`updatedAt`
  in rows),
  `test_listed_in_view_warm_costs_no_generation_or_decisions_scan` (spy store, warm project:
  0 `view_generation` calls within the TTL, 0 `get_view_decisions`, 1 `get_view_decision`;
  plan compiled once for two writes),
  `test_current_view_carries_listed_internal_values` (decide -> response row has the value, a
  plain Python value, never an `orjson.Fragment`),
  `test_listed_in_view_rules` (not marked / out of scope / filtered out / void / draft /
  history-inaccessible / deleted -> False; rejected bucket -> True),
  `test_prewarm_and_request_share_key_with_nya_columns` (view columns list a `nya:` key;
  `prewarm_group` then a request -> hit),
  `test_view_rows_reads_stamp_before_values` (spy store: with `nya:` keys the call order is
  `internal_stamp` then `get_internal_values`, the result carries `internalStamp`; without
  keys neither is called and the key is absent),
  `test_back_with_nya_since_rules` (round 3, pure, in `tests/test_inc3_log.py`: group 1 +
  re-entry after NYA's latest response -> `became`; `became == first_seen` -> None; no NYA
  response -> None; latest NYA response after `became` -> None; another user's response
  ignored; group 2/3 -> None),
  `test_row_back_with_nya_marker_and_field` (round 3: the flagged row carries `_backWithNya`
  without asking for any field; unflagged rows lack the key; `fields=backWithNyaSince` gives
  the date or null; memo reuse: a second build with no row change is a `hit` and keeps the
  marker),
  `test_overlay_earlier_round_keys` (round 3: flagged row, one NYA value written before the
  re-entry and one after -> `_earlierRound == [the older key]`; a cleared (null) value is not
  listed; spy: exactly one `get_internal_value_times` call, and none when no loaded row is
  flagged).
- [ ] **Step 2: Run** `poetry run pytest tests/test_internal_overlay.py -q` -> FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Speed tests** (`@pytest.mark.timing`, `@pytest.mark.db`; Postgres store; 6,500
  stored RFIs built with `tests/fixtures.make_rfi` as `tests/test_views_groups_perf.py:27` does;
  6 columns: 2 text, 1 notes, 1 choice, 1 date, 1 yesno, every cell filled; **median of 40**
  calls, one automatic rerun on failure; budgets identical in the spec):
  - `test_overlay_all_no_notes_median` (notes empty): `overlay` on the All rows ≤ 25 ms;
  - `test_overlay_all_2kb_notes_median` (2,000-char notes): ≤ 80 ms;
  - `test_overlay_with_nya_now_150_rows_median` (`rfi_ids` path): ≤ 5 ms;
  - `test_rows_route_all_end_to_end` (TestClient, `GET /views/{v}/rows?show=all&fields=...` with
    the 6 columns enabled, 2 kB notes, gzip accepted, warm `GROUP_CACHE`): median total ≤ the
    same route without `nya:` keys + 150 ms, and the gzipped body ≤ 1.5x the body without
    internal columns + the notes' compressed size (asserted, numbers printed);
  - `test_overlay_query_uses_pk` (converge r1): EXPLAIN of the **`rfi_ids` path only** (the
    150-row With-NYA-now call): the plan reads `internal_values` through `internal_values_pkey`
    (Index / Index Only / Bitmap Index scan), no Seq Scan. The whole-column path (`rfi_ids=None`,
    All group > 500 rows) reads every row of this single-project fully filled fixture, so a Seq
    Scan is the planner's right choice there: it is checked by the median budgets only, never by
    EXPLAIN (never "fix" it with `enable_seqscan=off` or an extra index);
  - `test_internal_stamp_median` (round 3): `internal_stamp` on the 6 x 6,500 filled cells
    ≤ 10 ms median (it is read on every rows request with `nya:` keys and every
    `views/refresh`); over budget twice -> finding, remedy: cache it per project for ~1 s
    like `GENERATIONS`, forgotten on our own internal writes.
  Timing tests run only with `-m timing`: `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local PG_TEST_DB=cadocmgr_test_internal poetry run pytest -rs
  tests/test_internal_overlay.py -m timing` (no `-n`); they are **not** a Task 4 commit gate
  (rule 8: they flake on a busy box); the measured medians go into the PR description. A
  budget that fails twice is a finding for the review, with the remedy below. A **skipped**
  timing or `db` test in the `-rs` summary is a failed step (missing `PG_TEST_DB`), not a
  pass. Then the fast suite `poetry run pytest -n auto` green; Postgres variant
  `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local PG_TEST_DB=cadocmgr_test_internal poetry run pytest -rs tests/test_internal_overlay.py tests/test_inc3_log.py` (no `-n`;
  no skipped `db` test).
- [ ] **Step 5: Commit** `feat(internal-columns): per-request row overlay`.

**What can go wrong**
- *Cache fragmentation*: without `split_fields` in `_group_result`, every view that lists an
  internal column would get its own cache key / memo (and prewarm would warm a key requests never
  use). Pinned by two tests.
- *Mutating cached rows*: the overlay writes only into the per-request dicts built at
  `views.py:2118`; nested values are never mutated (only top-level keys set). Pinned.
- *Latency regression* for views without internal columns: zero extra reads (spy test).
- *Big "All" group with long notes*: the All group is ~7 MB of JSON already (`api_deps.py:66`);
  2 kB notes on 6.5k rows add ~13 MB before gzip, and gzip runs on the event loop
  (`runtime.py:399-413`, ~24 ms per 3 MB). Kept down by: only enabled keys in rows, version-only
  `_internal`, `orjson.Fragment` (no parse/re-dump), one statement. Measured end to end (Step 4).
  If the end-to-end budget still fails: (a) send notes cells truncated to 300 chars in rows plus
  `_internalTrunc: [key]`, the full text read by the detail panel / editor via the per-RFI GET
  (the export then reads full notes through `GET /internal-columns/{id}/values`); (b) move
  `CompressResponses` gzip of bodies > 1 MB to a worker thread (`anyio.to_thread`). Both are
  named here so a failing budget has a planned remedy.
- *Decision response blanks internal cells*: `_current_view` overlays (tested); the frontend
  additionally keeps its own pending edits (Task 8).
- *Write-membership check slower than expected*: warm = RFI row + one decision lookup (spy
  test); cold context (catalog + scope compile) = same cost as Accept/Reject today, once per
  generation.
- *Export with truncated notes* (only if remedy (a) is ever applied): the export must read full
  text; named in remedy (a), tested then.

### Task 5: API routes + view guards

**Files:**
- Create: `backend/app_internal.py` (`add_internal_routes(app: FastAPI) -> None`, same shape as
  `add_condition_routes`, `app_conditions.py:587`)
- Modify: `backend/app.py` (register next to `add_condition_routes(app)` `:1021`),
  `backend/app_conditions.py` (`create_view` `:605-647`: Save-as strip + error mapping;
  `update_view` `:662-711` and `delete_view` `:713-728`: map `ViewHasInternalColumns` and the two
  `ValueError` codes), `backend/conditions_legacy.py` (`mirror_config` `:204`: drop `nya:` keys
  before mirroring to the legacy config), `backend/runtime.py:356` (`_NO_PREWARM`: append
  alternatives to the then-current regex, never restate it), `backend/conditions_cli.py`
  (`migrate_legacy` `:177-185`: refuse before any write; `mode legacy` warning),
  `backend/runtime.py` `RefreshCoordinator` / the `views/refresh` route (`internalStamp`),
  `backend/app.py` `decide` (no change needed once `_current_view` overlays with `raw=False`;
  the route test below pins it), `backend/app.py` `create_project` (round 3: right after
  `store.create_project(...)`, `store.set_config(pid, "log_layouts", [])`, so a new project
  offers no log layout until a PM turns one on); Create `backend/log_layouts.py` (round 3:
  the one log-layout definition; replaces round 2's `backend/internal_presets.py`, which is
  not created), Modify `backend/inc3_log.py` (`COLUMNS` = `log_layouts.LAYOUTS["inc3-log"]
  .headers`, re-exported so existing imports keep working; no header literal left in
  `inc3_log.py`)
- Test: `tests/test_log_layouts.py` (round 3), `tests/test_app_internal.py` (fixtures `env` / `cenv` as `tests/test_app_conditions.py:47-55`,
  auth headers from `tests/test_app.py:52-56`), additions in `tests/test_app_conditions.py`,
  `tests/test_conditions_legacy.py`, `tests/test_views_prewarm.py`

**Routes** (all `Depends(project_access("view"))` first; then `_mode(...) != "conditions"` -> 409
`{"error": "legacy_mode"}`; JSON via `json_response`):
| Method, path | Body | Auth beyond `view` | Success | Errors |
|---|---|---|---|---|
| `GET /internal-columns[?all=1]` | - | `all=1`: `edit_settings` | `{columns: [...]}`; `all=1` adds archived + `valueCount` + `viewName` (null when the view is gone) | 403 |
| `POST /internal-columns` | `{name, type, scope, viewId?, options?, addTo?: {viewId, version, columns}}` (`columns` = the panel's full draft column list, the new key appended by the server) | view scope: `_can_edit(view)` (`app_conditions.py:153`) on a shared view; project scope: `edit_settings`; `addTo`: `_can_edit(addTo view)` | 201 `{column, view?}` (`view` = `_view_json` of the updated view) | 400 `invalid_name|invalid_type|type_not_available|invalid_scope|invalid_options|too_many_options|view_not_shared`; 404 view; 409 `duplicate_name {name}`, `stale_view {view}`, `too_many_columns` |
| `PATCH /internal-columns/{id}` | `{version, name?, options?}` | as create (by the column's scope); view scope whose owning view is gone (missing or recreated): `edit_settings` | 200 column | 409 `stale_internal_column {column}`, `duplicate_name` |
| `POST /internal-columns/{id}/archive` / `/restore` | `{version}` | as PATCH | 200 column | 409 `stale_internal_column`, `view_missing`, `duplicate_name`, `too_many_columns` |
| `GET /internal-columns/{id}/values` | - | `edit_settings` | `{column, values: [{rfiNumber, title, viewName, value, display, updatedAt, updatedBy}]}`; audited `internal_values_read {column, columnName, count}` (INSERT only) | 404 |
| `GET /views/{view}/internal-values?rfiId=` | - | `view` (view visible) | `{fields: [{key, name, type, options, value, version, updatedAt, updatedBy}]}` for every `nya:` column the view lists (enabled or not, listable, non-archived); one `get_internal_cell` read | 404 view |
| `PUT /views/{view}/internal-values` | `{rfiId, columnId, value, expectedVersion}` | `edit_internal` | 200 `{value, version, updatedAt, updatedBy}` | 400 `{error: InvalidValue.code}`; 403; 404 view/RFI; 409 `{error: "conflict", value, version, updatedAt, updatedBy}`, `column_archived`, `not_in_view`; 422 body |

`updatedBy` / `createdBy` / `archivedBy` in every response = the stored display name (the
`*_by_name` columns, written from `User.name` at write time), else the fixed text "A teammate";
never the stored `oid|upn`, never a upn (one helper `who(name)` in `app_internal.py`). Request bodies are pydantic models:
`columnId: constr(pattern=ID_RE)`, `rfiId: str = Field(max_length=64)`, `expectedVersion:
StrictInt | None = Field(None, ge=1)` (a JSON `true` is 422, not version 1), `value: Any`
(size-checked by `validate_value`; the route refuses a raw body over 64 kB with 413 before
parsing); PATCH / archive / restore `version: StrictInt = Field(ge=1)`, `name: str |
None = Field(None, max_length=200)` (trimmed/limited by `check_name`), `options: list |
None = Field(None, max_length=200)`.

Value-write rule, in order (each a test): view visible (`stored_view`, `app_conditions.py:135`,
others' private -> 404); column exists, not archived (409 `column_archived`); `may_list(column,
view_id)` and the view's saved `columns` list `nya:<id>` (enabled or not) -> else 403
`column_not_in_view`; `validate_value` (400); `views.listed_in_view(view, rfiId)` -> else 409
`not_in_view`; `store.set_internal_value(..., column_id=column["id"],
by=f"{user.oid}|{user.upn}", by_name=user.name, audit={column, columnName, view, viewName, rfi,
rfiNumber})`, where `view` / `viewName` are `None` when the view is private (a project-scope
column written through a private view: `/audit` is readable by every `manage_members` user,
`app.py:948`, and the store never audits private views, `store.py:857-859`). A retired choice is
accepted only when it equals the stored value (re-checked in the store transaction).

Column-definition rights (PATCH / archive / restore): view scope with its owning view present
(same id and `created_at`) -> `_can_edit(view)`; owning view gone or recreated -> `edit_settings`
(restore then answers 409 `view_missing`); project scope -> `edit_settings`. Never a 500 for a
missing view.

`views/refresh` answers gain `internalStamp` (`store.internal_stamp`, the opaque string of
Task 2; round 3, replaces `internalChangedAt`); read-only, one statement, also on a refresh
that runs no sync.

`conditions_cli migrate-legacy --replace`: before any write (right after the dry plan), call
`store.views_owning_internal_columns(pid, legacy_ids)`; any -> print "Archive the NYA columns of
<view>: <names> first" and exit 2, nothing written. The store guard inside `delete_view` stays
as the backstop.

View routes:
- `create_view`: when the body has `fromViewId` (Save as, `lib/views.js`) call
  `store.create_view(..., strip_foreign=True, copy_internal=body.copyInternalColumns)` and
  return `droppedInternalColumns: [names]` (and `copiedInternalColumns: [names]` when copying)
  in the 201 body; `copyInternalColumns` needs `edit_internal` and the new view shared (a
  private copy cannot own view-scope columns: the flag is then refused 400 `view_not_shared`,
  the dialog disables it with that reason); without `fromViewId`, foreign keys -> 400
  `foreign_internal_column`. Unknown `nya:` keys -> 400 `unknown_internal_column` both ways.
- New route `POST /views/{view}/internal-columns/copy` `{sourceIds, version, columns}`
  (round 1, "Add NYA columns from another view"): `_can_edit(view)` on a shared view; each
  source column must be readable by the caller (listed by `GET /internal-columns` for them);
  the route turns the sources into definitions (`{name, type, options, origin: {copiedFrom}}`)
  and calls `store.add_internal_columns` -> 201 `{created: [column], skipped: [names], view}`;
  errors as create (`stale_view`, `too_many_columns`, `view_not_shared`). Not in
  `_NO_PREWARM` (it writes the view, like create).
- **Log layouts (round 3; replaces round 2's presets module and routes).**
  `backend/log_layouts.py` (pure, no I/O) is the single source of a log format:
  ```python
  @dataclass(frozen=True)
  class LogLayout:
      id: str                      # "inc3-log"
      name: str                    # "INC 3 log" (button: "Export for INC 3 log")
      description: str             # "UCSF's INC 3 RFI log format" (setup and the preset dialog)
      headers: tuple[str, ...]     # the workbook headers in order (moved from inc3_log.COLUMNS)
      team: dict[str, dict]        # header -> {type, options?}: columns only the team fills
      overridable: dict[str, dict] # header -> {type, options?}: team value wins over the server's
      extra: tuple[dict, ...]      # preset-only columns not in the layout ({name, type, options})
  LAYOUTS: dict[str, LogLayout]    # today only "inc3-log"
  def project_layouts(config_value) -> list[LogLayout]  # None (key absent) -> [inc3-log]; unknown ids ignored, logged
  def preset_columns(layout) -> list[dict]               # team + overridable + extra, header order, {name, type, options}
  def match_log_columns(layout, columns) -> dict
      # {"mapping": {header: {"key": "nya:<id>"} | {"ambiguous": [names]}},
      #  "notInLayout": [names of the view's columns matching no header]}
      # folded-name match (backend.store.fold_name); a header ending "(Y/N)" also matches the
      # name without it; only team + overridable headers are mapped
  def merge_team_value(header, layout, team_display, server_value) -> dict
      # the override rule, once: {"value", "suggested": bool, "note": str | None};
      # team headers: team value or blank; overridable: a non-blank team value wins and drops
      # the suggested mark, blank keeps the server value and mark; "Engr": differing initials
      # sets (trimmed, upper-cased, split on commas / spaces) -> note "Engr: team says CB, the
      # response tag says YH"
  ```
  The team / overridable lists, their types and the preset's options (INFO/NMA/ACD/RFI: INFO,
  NMA, ACD, RFI; NYA status: "Ready for PM review", "DPOR Reviewed. Needs follow up.", "DPOR
  Reviewed. Ready to be uploaded.", "Reviewed with draft response, pending SN", "Response
  Submitted"; Hot RFIs, Detail Ref, version, Drawing / Spec Impact, Status of NMA/ ACD = Text;
  Critical enough... = Yes/No; Addl Notes = Notes) are as round 2 decided, now **data of the
  layout**, never a second list. `merge_team_value` is the Python reference the Excel-log
  import plan and people-directory Task 9 reuse; the frontend applies the same rule checked by
  a shared fixture (`tests/data/log_layout_cases.json`, read by pytest and vitest), so the two
  cannot drift.
  Routes:
  - `GET /views/{view}/log-layouts` (`view`, view visible): `{layouts: [{id, name,
    description, headers, team: [header], overridable: [header], mapping, notInLayout,
    presetColumns: [{name, type, options, onView: bool}]}]}` for the project's enabled
    layouts only (`project_layouts(get_config(pid, "log_layouts"))`), mapping computed over
    the view's listable non-archived columns. `[]` when none is enabled.
  - `POST /views/{view}/internal-columns/preset` `{layout, version, columns}`
    (`_can_edit(view)` on a shared view, as copy): layout unknown **or not enabled for this
    project** -> 400 `layout_not_enabled`; else `store.add_internal_columns(preset_columns(...)
    definitions, origin {preset: layout id})` -> 201 `{created, skipped, view}`; same errors as
    copy. Not in `_NO_PREWARM` (it writes the view).
  - `GET /log-layouts` (`view`) / `PUT /log-layouts` `{layouts: [ids]}` (`edit_settings`):
    the project's setting (every known layout with `enabled`, `name`, `description`); unknown
    ids -> 400 `unknown_layout`; `set_config` + audit `log_layouts_set {before, after}`
    (INSERT only). The PUT path goes into `_NO_PREWARM` (append `|log-layouts`; the key is in
    `VIEW_GENERATION_SKIP_CONFIG`).
  Tests `tests/test_log_layouts.py`: `test_inc3_headers_single_source` (`inc3_log.COLUMNS is
  LAYOUTS["inc3-log"].headers`; no other `backend/*.py` file holds the literal "Schuff"),
  `test_preset_columns_validate` (every column passes `check_name` / options rules / the type
  list, Person never used), `test_preset_names_match_layout_headers` (every team / overridable
  name is a header; extras are not), `test_project_layouts_default_and_unknown` (None ->
  [inc3-log]; `[]` -> []; an unknown id ignored), `test_match_log_columns` (exact folded match;
  "(Y/N)" suffix rule; two candidates -> ambiguous with both names; non-layout columns in
  `notInLayout`), `test_merge_team_value_cases` (reads `tests/data/log_layout_cases.json`: team
  wins and drops suggested; blank keeps server and mark; Engr disagreement note; agreement ->
  no note). Route tests in `tests/test_app_internal.py`: `test_log_layouts_route_only_enabled`
  (absent key -> inc3-log listed; `[]` -> none; mapping holds `nya:` keys and names, never
  option ids), `test_preset_refused_when_layout_not_enabled` (400 `layout_not_enabled`,
  nothing created), `test_put_log_layouts_needs_edit_settings_and_audits` (Staff 403; PM 200,
  audit row; `view_generation` unchanged), `test_new_project_starts_without_layouts` (POST
  `/api/projects` -> `get_config(pid, "log_layouts") == []`).
- `unregister-existing` (`backend/projects_cli.py`): no code change; it already prints
  `refused: <ValueError text>` and exits 2, so the store's message reads "project has NYA
  columns; archive them first".
- `update_view`: `ViewHasInternalColumns` -> 409 `{error: "view_has_internal_columns", columns:
  [names]}`; ValueErrors -> 400 with the code.
- `delete_view`: same 409.
- `mirror_config`: `cols = [c for c in legacy_columns(view.get("columns"), catalog) if not
  c["key"].startswith("nya:")]` (rollback config never carries internal keys).
- `_NO_PREWARM` (`runtime.py:356`): **append** two alternatives to whatever the regex holds when
  this task runs (small-batch will have changed `views/[^/]+/seen` to `views/[^/]+/seen(/undo)?`;
  keep it): `|views/[^/]+/internal-values|internal-columns/[^/]+(/archive|/restore)?|log-layouts`
  (the last one round 3). Never
  restate the whole literal from this plan. `POST internal-columns` (create) stays **out** of it:
  with `addTo` it writes a view (context input), so the pre-warm kick and `forget_generation`
  must run.
- `test_no_prewarm_routes` (parametrized, `tests/test_views_prewarm.py`): every no-prewarm write
  path of every plan merged so far (`views/x/seen`, `views/x/seen/undo` if present,
  `views/x/internal-values`, `internal-columns/x`, `internal-columns/x/archive`,
  `internal-columns/x/restore`, `log-layouts` (round 3)) matches `_NO_PREWARM`; `internal-columns` (create), `views/x/internal-columns/copy`,
  `views/x/internal-columns/preset` (round 2; both write the view), `views/x`,
  `views/x/decision` do not. People-directory adds its paths to the same list.

- [ ] **Step 1: Failing tests** (`tests/test_app_internal.py`):
  `test_list_columns_view_role_and_all_needs_edit_settings`,
  `test_create_view_scope_requires_shared_view_edit` (staff on own shared view ok, on a PM's
  shared view 403, private view 400 `view_not_shared`),
  `test_create_project_scope_requires_edit_settings`,
  `test_create_person_type_refused`,
  `test_create_add_to_view_appends_column_and_returns_view`,
  `test_create_add_to_stale_view_409_nothing_created`,
  `test_create_duplicate_name_409_names_clash`,
  `test_patch_options_retire_and_rename_keep_values`,
  `test_staff_can_set_value_unassigned_principal_cannot`,
  `test_value_refused_when_view_does_not_list_column`,
  `test_value_refused_for_rfi_outside_all_group_and_ignored` (void, draft, private, unmarked,
  deleted -> 409 `not_in_view`; rejected bucket -> 200),
  `test_value_refused_on_archived_column`,
  `test_value_invalid_400_codes`,
  `test_value_conflict_409_returns_current`,
  `test_value_retry_same_value_200`,
  `test_value_write_does_not_kick_prewarm_or_forget_generation` (pattern in
  `tests/test_views_prewarm.py`),
  `test_create_with_add_to_kicks_prewarm`,
  `test_view_delete_and_make_private_blocked_while_owning_columns` (archived only -> allowed),
  `test_view_save_refuses_foreign_and_unknown_internal_keys`,
  `test_save_as_drops_foreign_internal_columns_and_reports_names`,
  `test_archived_list_value_counts_and_missing_view`,
  `test_restore_view_scope_column_of_deleted_view_409`,
  `test_column_values_export_has_numbers_not_ids` (no UUID in the body: `UUID_RE`,
  `test_app_conditions.py:23`),
  `test_legacy_and_shadow_mode_409`,
  `test_rows_with_internal_keys_roundtrip` (set via PUT, then `GET /views/{v}/rows?fields=...,nya:x`),
  `test_value_via_private_view_audit_has_no_view_name` (project column listed on a private view:
  audit detail `view` and `viewName` null),
  `test_internal_responses_carry_no_email_or_id` (Staff and unassigned-Principal callers: list,
  rows, PUT, 409 body, per-RFI GET: no `@`, no `UUID_RE` match, no `|` in any `*By`; a value
  written by a user without a display name shows "A teammate"),
  `test_patch_archive_column_of_deleted_view_needs_edit_settings` (Staff 403, PM 200 for PATCH
  and archive, 409 `view_missing` for restore; also after the id was recreated),
  `test_value_body_rejects_bool_version_and_oversize_ids` (`expectedVersion: true` -> 422,
  `rfiId` of 65 chars -> 422, bad `columnId` -> 422, 70 kB body -> 413),
  `test_column_values_read_is_audited` (`internal_values_read` row with column name and count),
  `test_detail_internal_values_lists_disabled_columns` (per-RFI GET returns enabled and disabled
  listed columns with values and names; another view's column absent),
  `test_refresh_reports_internal_stamp` (round 3: differs after a value write and a column
  rename; equal after a rows read and after a same-value retry),
  `test_decide_on_view_with_nya_value_returns_value` (round 1, through the HTTP route: set a
  Text and a Choice value, POST a decision -> 200 with both values in the row; then a stale
  decision -> 409 `conflict` whose `row` carries the values; neither answers 500),
  `test_unregister_existing_cli_refuses_with_nya_columns` (in `tests/test_projects_cli.py`:
  exit 2, message names "NYA columns"),
  `test_all_lists_orphaned_view_columns_as_view_deleted` (`?all=1` returns the orphaned
  non-archived column with `viewName: null`, `orphaned: true`; archive works with
  `edit_settings`),
  `test_copy_columns_route` (`POST /views/{v}/internal-columns/copy` `{sourceIds, version,
  columns}`: needs `_can_edit(target)`; source columns must be visible to the caller (another
  user's private view -> 404); answers `{created, skipped, view}`; 409 `stale_view`; 409
  `too_many_columns`),
  `test_preset_route_creates_log_columns_in_one_write` (one views write, names already on the
  view skipped and named, 400 `layout_not_enabled`, Staff on a PM's shared view 403, 409
  `stale_view` creates nothing),
  `test_rows_response_carries_internal_stamp` (a rows request with `nya:` keys answers
  `internalStamp`, equal to `views/refresh`'s with no write in between; without `nya:` keys
  the field is absent; spy store: `internal_stamp` is called **before** `get_internal_values`
  in the same request, so a write committed between the two reads leaves the payload's stamp
  different from the next refresh's),
  `test_save_as_copy_internal_columns` (`fromViewId` + `copyInternalColumns: true` -> new view
  lists fresh copies, `copiedInternalColumns: [names]`; without the flag -> dropped as before);
  in `tests/test_conditions_legacy.py`: `test_mirror_config_drops_internal_keys`;
  in `tests/test_conditions_cli.py`: `test_migrate_legacy_replace_refuses_owned_columns_before_writing`
  (a legacy view owning a non-archived column: exit 2, no view, tag set, scope or decision
  changed), `test_mode_legacy_warns_internal_columns`.
- [ ] **Step 2: Run** `poetry run pytest tests/test_app_internal.py -q` -> FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** fast suite green; Postgres variants: `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local PG_TEST_DB=cadocmgr_test_internal poetry run pytest -rs
  tests/test_app_internal.py tests/test_app_conditions.py tests/test_log_layouts.py
  tests/test_conditions_cli.py tests/test_projects_cli.py` (no `-n`; any skipped `db` test =
  failed step).
- [ ] **Step 5: Commit** `feat(internal-columns): API and view guards`.

**What can go wrong**
- *Route shadowing*: `PUT /views/{view}/internal-values` vs `PUT /views/{view}` (`:662`): FastAPI
  path params don't match `/`, so no clash; still covered by the roundtrip test.
- *Save as from INC 3 failing* because the copy lists INC 3's own columns: stripped with a named
  notice (not refused, not silent).
- *A view made private while owning columns* would strand values: refused in the store
  transaction (Task 2), mapped to a 409 the dialog words (Task 7).
- *Pre-warm thrash on every keystroke-save*: value route in `_NO_PREWARM` (tested both ways).
- *(Obsolete, consistency pass 2026-12-05: retire-legacy C2 removed `conditions_cli mode`; not built.)*
  *Rollback to legacy mode* (`conditions_cli mode legacy`): the API answers `legacy_mode`, the UI
  shows no internal columns; values stay. `conditions_cli mode` prints `N internal columns, M
  values are hidden in legacy mode` before `--confirm` (small change in `backend/conditions_cli.py`,
  test `test_mode_legacy_warns_internal_columns` in `tests/test_conditions_cli.py`).
- *Error text leaking ids*: error bodies carry names (column, view) only; RFI ids only in the
  request the client already sent.

### Task 6: Frontend data layer

**Files:**
- Create: `frontend/src/lib/internalColumns.js`
- Modify: `frontend/src/lib/api.js` (calls), `frontend/src/lib/fieldCatalog.js`
  (`readCachedFieldSource` `:242`, `loadFieldSource` `:255`, `resolveColumns` `:141`,
  `sourceColumns` `:213`, `sourcePickerFields` `:203`), `frontend/src/lib/columnsPanel.js`
  (`CATEGORY_LABELS` `:19` += `nya: "NYA columns"`; `columnRows` `:72` gains an `archived` list;
  `availableByCategory` `:96`), `frontend/src/lib/exportSheets.js` (`buildSheets` `:31` passes
  `internal`), `frontend/src/components/ExportButton.jsx` (`:37` formats internal columns with
  `displayInternal`, except NYA dates: a real Excel date with `numFmt: "mm/dd/yyyy"`, so they
  sort and filter as dates)
- Test: `frontend/src/lib/__tests__/internalColumns.test.js`, additions to
  `frontend/src/lib/__tests__/fieldCatalog.test.js`, `columnsPanel.test.js`, `exportSheets.test.js`,
  `api.test.js`

**Interfaces:**
```js
// lib/api.js (project-scoped wrapper methods, same style as existing calls)
listInternalColumns({ all } = {})            // GET /internal-columns[?all=1] -> columns[]; 409 legacy_mode -> [];
                                             // 404 (older API without the route: deploy skew) -> [] and no warning
internalValuesFor(viewId, rfiId)             // GET /views/{v}/internal-values?rfiId= (detail panel)
createInternalColumn(body)                   // POST -> {column, view?, }
updateInternalColumn(id, body)               // PATCH
archiveInternalColumn(id, version) / restoreInternalColumn(id, version)
internalColumnValues(id)                     // GET /internal-columns/{id}/values
copyInternalColumns(viewId, { sourceIds, version, columns }) // POST /views/{v}/internal-columns/copy
viewLogLayouts(viewId)                       // round 3: GET /views/{v}/log-layouts -> layouts[]; 404 (older API) -> null
                                             //   (null = "server predates layouts": ExportButton keeps today's INC 3 button,
                                             //   no team mapping, no preset action)
projectLogLayouts() / setProjectLogLayouts(ids) // GET / PUT /log-layouts (Task 9 setup section)
addPresetColumns(viewId, { layout, version, columns }) // POST /views/{v}/internal-columns/preset
setInternalValue(viewId, { rfiId, columnId, value, expectedVersion })
  // 409 {error:"conflict"} -> ConflictError (api.js:22, already carries the body):
  //   err.body = {error:"conflict", value, version, updatedAt, updatedBy}  (updatedBy = a display name)
  // converge r1: api.js toError maps EVERY 409 except acc_disconnected to ConflictError, so
  //   409 column_archived / not_in_view are ConflictErrors too: callers dispatch on
  //   err.body?.error ("conflict" | "column_archived" | "not_in_view"), never on the class.

// lib/internalColumns.js
export const NYA_PREFIX = "nya:";
export const LIMITS = { text: 500, notes: 10000, name: 80, option: 80, options: 100 };
export const parseKey = (key) => /* "nya:hot" -> "hot" | null */;
export function columnsForView(all, viewId)   // non-archived project scope + view scope of viewId
export function internalField(column)         // {key, label: name, type: `nya-${type}`, category: "nya", internal: column}
export function displayInternal(column, value)// mirrors backend display_value; null -> "-" in cells
export function validateInternal(column, raw) // {ok, value} | {ok:false, code, message}
export function sameInternalValue(a, b)       // value equality used by the reducer and retry
export function internalFilterText(column, value) // what the header filter matches: displayInternal
                                              //   text ("In review", "Yes", "03/14/2026"), "" for blank
export function internalComparator(column)    // AG Grid comparator, parity with backend sort_key:
                                              //   choice by option position (active, then retired, then
                                              //   unknown), number numeric, date ISO, yes/no Yes < No,
                                              //   text/notes locale compare; blanks last both ways
export function mergeTeamValue(header, layout, teamDisplay, serverValue)
                                              // round 3: applies the server-defined override rule
                                              //   (log_layouts.merge_team_value) row by row; parity via
                                              //   tests/data/log_layout_cases.json. No header list and no
                                              //   name matching in the frontend: the mapping comes from
                                              //   GET /views/{v}/log-layouts (Task 5)
```
Field source: `loadFieldSource` returns `{catalog | legacy, internal}`: it fetches `/fields` and
`/internal-columns` with `Promise.allSettled`; the internal list is cached under
`projectKey(projectId, "internal-columns")`; a failed internal fetch keeps the cached list
(`internalStale: true`) and never fails the catalog load. `readCachedFieldSource` returns the cached
`internal` too. `sourceColumns(saved, source, { viewId })` keeps an `nya:` key when
`columnsForView(source.internal, viewId)` has it (label = current name, `internal` attached);
an `nya:` key whose column is archived, of another view, or unknown is **not** a table column but
is returned by `columnRows(...).archived` (`{key, label: saved label or "NYA column", reason:
"archived" | "not_loaded"}`) and kept on save, never dropped. `columnRows`' existing
hidden/gone loop (`columnsPanel.js:84-91`) **skips every key with `parseKey(key) !== null`**: the
ACC catalog never knows `nya:` keys, so without the skip every live NYA column would also show
under "No longer in ACC's field list" and archived ones twice. `nya:` keys are sorted only into
`listed` (known, listable), `archived` (archived, or owned by another view) or `notLoaded` (no
internal list). `columnKeys` for the rows request sends only enabled keys (`nya:` included). With `source.internal` missing
(nothing cached, fetch failed): saved `nya:` columns still show with their saved label and read-only
cells; choice cells show "Not loaded" (never an option id).

- [ ] **Step 1: Failing vitest**: `columnsForView keeps project scope + own view scope only`,
  `resolve keeps known nya keys with current names`, `archived and foreign nya keys go to the
  archived list and are kept on save`, `internal fetch failure keeps the catalog and the cached
  internal list`, `displayInternal retired and unknown option never shows an id`,
  `validateInternal mirrors server limits` (reads `tests/data/internal_values_cases.json` via a
  relative import, same cases as Task 1), `export formats choice label, yes/no, date, number,
  notes`, `setInternalValue maps 409 to ConflictError with current value`, `setInternalValue keeps
  body.error on 409 column_archived and not_in_view` (converge r1),
  `legacy_mode answer gives an empty list`, `older server without internal columns (404) gives
  an empty list and no warning`, `nya keys never appear in gone` (live, archived and not-loaded
  keys: none in `gone`, each in exactly one of listed / archived / notLoaded),
  `displayInternal date shows MM/DD/YYYY`, `export writes NYA dates as Excel dates`
  (ExcelJS cell value a `Date`, `numFmt` `mm/dd/yyyy`), `internalFilterText gives the shown
  label` ("In review" for a choice id, "Yes"/"No", `MM/DD/YYYY`; never an option id),
  `internalComparator sorts choice in option order not by id` (options `o1, o10, o2` listed as
  Drafting, In review, Uploaded -> that order; retired after active; blanks last), `numbers sort
  numerically` (2 < 10), `sort parity with backend` (the shared fixture
  `tests/data/internal_values_cases.json` gains `sort` cases read by both vitest and
  `test_sort_key_*`).
- [ ] **Step 2: Run** `cd frontend && npx vitest run src/lib/__tests__` -> FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `npx vitest run && npm run lint` green.
- [ ] **Step 5: Commit** `feat(internal-columns): frontend data layer`.

**What can go wrong**
- *Old browser bundle during the deploy* (cached JS): it treats `nya:` keys as "gone" columns
  (`columnRows`, `columnsPanel.js:84-91`) and **keeps them on save**, so an old client cannot drop
  them; it simply doesn't show them until reload.
- *Stale internal list in localStorage* (another user created/renamed a column): MainPage reloads
  the field source on open and after any internal-column write; a value write for a column archived
  meanwhile returns 409 `column_archived`, which triggers a field-source reload (Task 8).
- *Ids in UI*: every display path goes through `displayInternal` / `internalField`; a vitest asserts
  no `o\d+` or column id appears in rendered text.
- *localStorage quota*: the column list is small (≤ 200 entries); values are not cached there
  (view payloads go to IndexedDB, `viewCache.js`, as today).

### Task 7: Table columns panel — create and manage NYA columns

**Files:** Modify `frontend/src/components/ColumnsPanel.jsx`,
`frontend/src/components/columns/ColumnList.jsx`; Create
`frontend/src/components/columns/InternalColumnDialog.jsx`,
`frontend/src/components/columns/OptionsEditor.jsx`; Modify
`frontend/src/components/ViewsConfig.jsx` (only the delete / make-private 409
`view_has_internal_columns` wording), `frontend/src/components/SaveViewDialog.jsx` (the Save-as
dialog, lazy-loaded at `MainPage.jsx:61`, opened from FiltersPanel / FiltersSheet "Save as view":
the "Copy this view's NYA columns (empty)" checkbox), `frontend/src/lib/views.js` (`saveAsBody`
`:295` gains `copyInternalColumns`; words for `droppedInternalColumns` / copied columns), and the
MainPage `onSave` handler of `SaveViewDialog` (`MainPage.jsx:1121`; copied / dropped toasts); Test
`frontend/src/components/__tests__/internalColumnDialog.render.test.jsx`,
`columnsPanel.render.test.jsx` (extend), `viewsConfig.render.test.jsx` (extend: delete /
make-private refusal only), `saveViewDialog.render.test.jsx` (new: checkbox on by default when the
source owns NYA columns, the user has `edit_internal` and the copy is shared; disabled with "Only
shared views can have their own NYA columns" when private; `saveAsBody` carries
`copyInternalColumns`; copied / "stay with INC 3" toast) (converge r1).

**Behaviour** (impeccable + taste skills for layout and copy; sentence case; no ids):
- Panel section "NYA columns" under the listed columns: the view's internal columns with the
  same Show switch and order handle as ACC columns, an "NYA" badge, and a row menu: Rename,
  Edit options (choice), Archive.
- "New NYA column" shows only in conditions mode and only when **at least one scope is allowed
  for this view**: "This view" needs a shared view and `_can_edit(view)` (mirrored client-side:
  `edit_settings`, or `edit_rules` and the caller owns the view); "Whole project" needs
  `edit_settings`; and listing it needs saving the view's columns (`_can_edit(view)`, or the
  private view's owner). Otherwise the section shows the quiet line "A PM can add NYA columns to
  this view." (no dead-end dialog with both radios disabled). The dialog: name, type (Text,
  Notes, Date, Choice, Yes/No, Number; Person not offered), scope radio with help text:
  "This view — values belong to INC 3 only; INC 2 keeps its own." (default; disabled with the
  reason "Only shared views can have their own NYA columns" on a private view) / "Whole project —
  one value per RFI, shared by every view that shows it (e.g. Engr)." (disabled with the reason
  "Needs project settings rights" without `edit_settings`); under Type and Scope: "Type and scope
  can't be changed later."; options editor for Choice (add, rename, reorder, retire; retired
  shown struck with "Retired"; the empty choice is shown as "— None —"). Submit sends `addTo:
  {viewId, version, columns: <the panel's full draft>}`, so create, list and the pending draft
  are **one** view write; on success the panel adopts the returned view as its saved state and
  its draft (nothing left unsaved). Cost note: every NYA column create/show/hide that writes the
  `views` row moves the generation's context part (`views` is in `_GEN_CONTEXT`,
  `pg_store.py:276-289`), so the project's `ROW_MEMOS` re-evaluate on the next build of each
  view; the pre-warm kick absorbs it (same as any column save today). Duplicate
  name: inline error naming the clash ("INC 3 already has a column named Notes"). Name equal to an
  ACC field label: inline warning, not an error. 409 `stale_view`: "This view changed since you
  opened the panel. Reload it to add the column." with a Reload action; nothing was created.
- Archive: confirm dialog "Archive <name>? It disappears from every view. Its values are kept, and
  a PM or Admin can restore it from Project setup." Project-scope columns list the views that show
  it.
- "Archived NYA columns" rows (from `columnRows(...).archived` / `.notLoaded`) show "Archived" /
  "Not loaded" and stay in the saved columns. An "Archived" row has the action "Take off this
  view" (removes the key from the draft; values kept; the column stays restorable in Project
  setup). "Not loaded" rows have no action (state unknown; never removed on a guess).
- View delete / make private refused: the dialog says "Archive this view's NYA columns first:
  <names>" (409 `view_has_internal_columns`). Save as with dropped columns: toast "NYA columns of
  INC 3 stay with INC 3: Hot, Notes".
- **Reuse (round 1).** Next to "New NYA column": "Add from another view" (same permission rule
  as "This view" scope). It opens a dialog: pick a source view (shared views, plus the caller's
  own; only views that own non-archived NYA columns), tick its columns (each shows name, type in
  words and, for Choice, its options; a name already used on this view is shown disabled with
  "Already on this view"), help line "Copies the column and its options, not the values." Submit
  sends `copyInternalColumns(viewId, {sourceIds, version, columns: <full draft>})`; the panel
  adopts the returned view (one write, as create). Skipped names -> inline note "Not copied:
  Notes (this view already has one)". 409 `stale_view` -> the same Reload message as create.
  Save as dialog (`SaveViewDialog.jsx` + `lib/views.js` `saveAsBody` + MainPage `onSave`): a checkbox "Copy this view's NYA columns
  (empty)", **on** by default when the source owns any and the user has `edit_internal` and the
  new view is shared (disabled with "Only shared views can have their own NYA columns" when the
  copy is private); toast after save: "Copied NYA columns (empty): Hot, Notes" or, unticked, the
  existing "stay with INC 3" toast. Project-scope columns are listed by the copy as today (no
  copy needed: they are already shared).
- **Log layout columns (round 2, per project since round 3).** One action per layout the
  project has turned on (`viewLogLayouts(viewId)`, Task 6; **no action at all** when the list
  is empty, null (older server) or the user lacks the "This view" scope rights), worded with
  the layout's name: "Add the INC 3 log's columns". It opens a confirm dialog whose title line
  names the format from the layout's `description` ("UCSF's INC 3 RFI log format") and lists
  each `presetColumns` entry with its type in words and, for Choice, its options; entries with
  `onView: true` show "Already on this view, skipped". Help line: "Creates the columns this log
  uses, with its exact names, so Export for INC 3 log fills them. You can rename or change
  options later." Submit sends `addPresetColumns(viewId, {layout, version, columns: <full
  draft>})` (one view write, the panel adopts the returned view, as create); the result line
  names created and skipped columns. 409 `stale_view` -> the same Reload message as create;
  400 `layout_not_enabled` (a PM turned the layout off meanwhile) -> "This project no longer
  uses the INC 3 log format." and the action disappears after a re-read. A project that never
  used that log (no layout turned on) never sees a button for another job's spreadsheet.

- [ ] **Step 1: Failing tests**: dialog posts `{name, type, scope, viewId, options, addTo}`; Person
  not offered; scope radios disabled per permission and view visibility with the reason text;
  Staff on INC 3 (PM-owned shared view) sees "A PM can add NYA columns to this view." and no
  button; scope help texts and "Type and scope can't be changed later." rendered; "Take off this
  view" shown for an archived row only, and it removes the key from the draft;
  create sends the full draft in `addTo.columns` and adopts the returned view (no second PUT);
  duplicate-name 409 shown inline; stale view 409 offers Reload and keeps the dialog values;
  created column appended to the draft without losing a pending draft change; archive confirm;
  delete-view 409 message lists names; no id text rendered; `add from another view lists source
  columns, disables names already on this view and sends one copy request with the full draft`;
  `save as copy checkbox on by default, disabled for a private copy with the reason`; `copied
  and skipped names shown`; `layout dialog names the format, lists the server's columns with
  types and options, marks names already on the view as skipped, sends one preset request with
  the full
  draft and adopts the returned view`; `layout action hidden without rights, with an empty
  layout list (project without a layout) and with a null list (older server)`; `layout_not_enabled
  answer shows the sentence and removes the action`.
- [ ] **Step 2: Run** `npx vitest run src/components/__tests__` -> FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `npx vitest run && npm run lint && npm run build` green.
- [ ] **Step 5: Commit** `feat(internal-columns): create and manage in Table columns`.

**What can go wrong**
- *Draft vs server version* after an `addTo` create: adopting the returned version while keeping
  the draft avoids a guaranteed `stale_view` on the next Save (tested).
- *Double submit* creates two columns: the submit button disables while in flight; the server's
  name rule refuses the second anyway (`duplicate_name`).
- *Retiring vs removing an option*: the editor has no Delete for options with ids (retire only);
  the server refuses dropping an id.
- *Accessibility*: dialog focus trap and return focus (`hooks/useReturnFocus.js`), labelled
  radios, errors linked with `aria-describedby`.

### Task 8: Inline editing in the table and the detail panel

**Toasts:** use `hooks/useToast.js` (added on release/next2; MainPage no longer has its own
toast stack): error toasts get `ERROR_TOAST_MS`, toasts with an action (Retry, Review)
`ACTION_TOAST_MS` via `toastMsByKind`; a `warning` toast gets `TOAST_MS`.

**Files:** Modify `frontend/src/components/RFITable.jsx` (`fieldColumn` `:203`, grid props
`:360-378`, `handleRowClicked` / `handleCellKeyDown` `:330-341`), `frontend/src/lib/viewState.js`
(reducer `:77`), `frontend/src/hooks/useView.js` (new `setInternal`), `frontend/src/pages/MainPage.jsx`
(pass `canEditInternal`, `onEditInternal`, `viewId`), `frontend/src/components/RFIDetailPanel.jsx`
(section "NYA fields"); Create `frontend/src/components/internal/InternalCell.jsx`,
`frontend/src/components/internal/InternalField.jsx` (detail-panel editors). Tests
`frontend/src/lib/__tests__/viewState.test.js` (extend),
`frontend/src/components/__tests__/internalEditing.render.test.jsx`,
`rfiDetailPanel.internal.render.test.jsx`.

**State:** pending edits live beside the rows, not in them, so reloads and decision settles never
lose them: `state.edits = { "<rfiId>|<key>": {value, status: "saving"|"failed"|"conflict",
base: {value, version}, theirs?: {value, version, updatedAt, updatedBy}, reason?} }`. Reducer
actions:
- `internal/optimistic {rfiId, key, value, base, viewGen}` -> edit `saving`.
- `internal/settled {rfiId, key, result, viewGen}` -> row `key` = result.value,
  `_internal[key]` = result.version, edit removed; `lastChange[rfiId|key]` = `{updatedAt,
  updatedBy}` (for the tooltip, outside the rows).
- `internal/conflict {rfiId, key, current, viewGen}` -> row updated to the server's
  value/version, but the edit is **kept**: `{value: mine, status: "conflict", theirs: current}`
  (Notes up to 10,000 chars are never thrown away). Cell and panel show their value plus a
  "Your change wasn't saved" mark; resolution in the detail panel: "Keep theirs" (drops my edit),
  "Use mine" (re-sends my value with `expectedVersion = theirs.version`), "Copy my text".
- `internal/failed {rfiId, key, reason, viewGen}` -> edit `failed` (value kept).
- `load/success` and `decide/settled` keep `edits` (only `load/start` with a view/group change
  clears them, after the UI has warned: switching view with failed or conflict edits shows
  "N changes not saved" with Retry / Discard).
- A `load/success` row whose stored value now equals a `failed` edit drops that edit (it was saved
  after all).

**Rows with edits applied (render cost):** `colDefs` stay independent of `edits` (no new
dependency in `RFITable.jsx:280-314`, so AG Grid never re-applies column defs or re-measures
autoHeight on every cell per edit). `MainPage` derives the table rows with a memo over `(data,
edits)` that replaces **only** the edited row objects (`{...row, [key]: edit.value,
_editState: {[key]: status}}`); every other row keeps its identity, so `getRowId`
(`RFITable.jsx:159`) re-renders one row. Internal cells read the row's own fields (no
`valueGetter` closing over `edits`).

**Cached copy write-through:** `useView` shows the IndexedDB copy first (`useView.js:103-107`)
and saves only on load success (`:135`). On `internal/settled` and `internal/conflict` the hook
writes the patched payload back with `saveView(projectId, view, q, patchedData, group)`
(debounced 500 ms, last write wins), so reopening a view never flashes the old value or sends
an old version. NYA cells are read-only while `state.fromCache` is true or before the current
`reqId`'s `load/success` (an edit can't start from a cached version).

**Teammates' edits:** `refresh()` (`useView.js:166-200`) also reloads silently when the answer's
`internalStamp` **differs** from the loaded payload's `internalStamp` (round 3: an opaque
fingerprint, compared with `!==`, never parsed or ordered; the rows route sets it when the
request has `nya:` keys, Task 4, read before the values), so an open tab picks up others'
edits on the next refresh instead of only through a 409, whatever order their transactions
committed in. A view without `nya:` columns never compares (no reload). A payload whose stamp
is missing or null while the view lists `nya:` columns (older server, cached copy from before
this release) counts as **unknown**: the hook reloads at most once for it (a per-view
`stampReloaded` flag, reset on view/group switch), and after that reload compares only when
both sides are non-null; it never reloads on every refresh. The tab's own settled edits move
the stamp too: on `internal/settled` the hook marks the payload's stamp unknown-but-own
(`ownWrite: true`), so the next refresh reloads at most once quietly (the same one-reload rule;
pending edits are kept outside the rows, so the reload never disturbs them).

**Back with NYA (round 3).** Rows carrying `_backWithNya` (Task 4) are a new round of an RFI
NYA answered before; their NYA values are from the earlier round. Shown in words, never by
colour alone: the RFI number cell gets a small text pill "Back with NYA" (tooltip "Returned to
NYA on 03/14/2026 after NYA's response; NYA columns may still describe the earlier round"),
and each NYA cell listed in the row's `_earlierRound` gets a muted suffix line "Earlier round"
(tooltip "Set before this RFI came back to NYA on 03/14/2026"); editing the cell (any settled
write) drops it for that cell (the reducer removes the key from `_earlierRound` on
`internal/settled`). A toolbar toggle above the grid, "Back with NYA (N)", shown only when N >
0 in the loaded group, filters the table to those rows (an external filter,
`isExternalFilterPresent` / `doesExternalFilterPass`, so header filters keep working with it);
the "Back with NYA since" column (Task 4 `BACK_FIELD`) can also be shown, sorted, filtered and
exported like "Received by NYA". The detail panel's "NYA fields" header repeats the sentence
"Back with NYA since 03/14/2026: values marked Earlier round were set before." Words through
`lib/` copy constants; impeccable + taste skills for the pill and suffix styling.

**Table:** grid gets `readOnlyEdit={true}`, `onCellEditRequest={handleEditRequest}` and
`stopEditingWhenCellsLoseFocus={true}` (an open editor commits when focus leaves the grid).
Before a view/group switch, an export, opening Table columns or the detail panel, MainPage calls
`gridApi.stopEditing()` (commits, so the value lands in `state.edits` before the switch guard
counts it); `beforeunload` also counts `gridApi.getEditingCells().length`. Internal column defs
(`fieldColumn` branch on `field.internal`): `editable: canEditInternal && !archived &&
!fromCache`, `valueFormatter: displayInternal`, **and (round 1) `filterValueGetter: (p) =>
internalFilterText(column, p.data?.[key])` and `comparator: internalComparator(column)`**,
replacing the base colDef's `display(...)` / `makeFieldComparator(field, lookups)`: those go
through `formatCell` / `sortKey`, which for an `nya-*` type fall through to `String(value)`, so
the header filter would match option ids (`o2`) and `true`/`false`, and a Choice column would
sort `o1 < o10 < o2` and numbers as text. The header filter is phase 1's only filter on NYA
values, so a PM typing "In review" or "Yes" must get the rows the cells show. Editors: text `agTextCellEditor {maxLength: 500}`
with `cellRenderer: TextCell, cellRendererParams: {clamp: 2}`; notes `agLargeTextCellEditor` +
`cellEditorPopup: true {maxLength: 10000, rows: 10, cols: 60}` with `cellRenderer: TextCell,
cellRendererParams: {clamp: 3}, flex: 2, minWidth: 260` and the full text in a `title` tooltip
(a 10,000-char note never makes a screens-tall row; the full text is in the popup editor and the
detail panel); date `agDateStringCellEditor`, shown `MM/DD/YYYY`; number `agNumberCellEditor`;
**yesno** `agSelectCellEditor {values: ["", true, false]}` shown as text "—" / "Yes" / "No"
(not `agCheckboxCellRenderer`: on an editable cell it toggles on a single click, and a checkbox
can't show or set blank); choice `agSelectCellEditor {values: ["", ...active option ids]}` with
`formatValue` -> labels ("— None —" for empty; a retired stored value is listed while it is the
current value). Header: the label plus an "NYA" badge
(`headerComponentParams.innerHeaderComponent`, as `UnnamedHeader`) and `headerTooltip` "Your
team's column. Double-click a cell to edit." (read-only users: "Your team's column (view
only)"). Editable NYA cells get a light tint, `cursor: text` and a pencil icon on hover/focus;
read-only NYA cells look like ACC cells. Cell states: saving (subtle spinner), failed (amber
outline, "Not saved", Retry button for mouse users, tooltip with the reason), conflict (amber
mark "Your change wasn't saved"). Help line (`RFITable.jsx:350`) when editable NYA columns are
shown: "Click a row to read the full RFI. Double-click or press Enter on an NYA cell to edit
it." Click handling: `handleRowClicked` ignores clicks whose `params.event.target` is inside an
**editable** internal cell (`closest('[col-id^="nya:"]')` and the column editable); without
`edit_internal` a click on an NYA cell opens the RFI as before. `handleCellKeyDown` returns early
for editable internal columns and while `params.api.getEditingCells().length > 0`, so Enter
starts or commits editing there and keeps opening the RFI everywhere else; Enter or F2 on a
**failed** cell retries. Double-click, Enter or F2 start editing; Escape cancels.

**Loud failures:** on `internal/failed` an error toast "Couldn't save Hot for RFI 05221." with a
Retry action (toasts are live regions, `Toaster.jsx:28-34`), and a persistent toolbar chip above
the grid "2 changes not saved" (Retry all / Show: Show jumps to the page of the first failed
row and focuses the cell). A conflict toast reads "Eleanor Siow changed Addl Notes at 2:14 PM.
Your text is kept: Review." (Review opens the detail panel's resolution). WCAG 2.1.1 / 4.1.3:
every failure is announced and reachable by keyboard (chip buttons, Enter/F2 on the cell).

`setInternal(row, key, value, {baseVersion})` in `useView` (converge r1: explicit base version):
`validateInternal` (instant message, no request); dispatch optimistic; `api.setInternalValue(viewId,
{rfiId, columnId, value, expectedVersion: base})` with an 8 s timeout (`DECISION_TIMEOUT_MS`), where
`base` = the live row's `_internal[key].version` when the row carries the key (the row wins), else
the passed `baseVersion`, else null. The table passes nothing (its rows carry every enabled key);
the detail panel passes the `version` from its `internalValuesFor` answer, so editing a **hidden**
column that already holds a value never sends null against a stored row (that would 409 on every
first edit: the round-0 "tombstone version" case through the panel). Success -> settled (the panel
also stores the new version in its fetched state). Errors dispatch on `err.body?.error`, never on
the error class (api.js `toError` turns every 409 but `acc_disconnected` into `ConflictError`):
`"conflict"` -> conflict (edit kept) + toast above; `"column_archived"` -> the row's value and
version untouched,
edit kept as "conflict" with the reason + field-source reload + toast "This column was
archived"; `"not_in_view"` (row untouched) -> toast "This RFI is no longer in this view" + silent reload (edit
kept as failed until Discard); 400 -> failed with the message; network / 5xx / timeout -> failed
(Retry re-sends with the same `base` version: if the first attempt committed, the server's
same-value rule returns 200).

**Detail panel:** `RFIDetailPanel` gets the live row (`MainPage.jsx:1106`) and, on open, reads
`api.internalValuesFor(viewId, rfiId)` (one PK read per open, Task 5): the section "NYA fields"
lists every internal column the view lists (enabled or not) with value, last change ("Changed by
Eleanor Siow, 2:14 PM"), the same validation and the same `setInternal` (with `baseVersion` = the
fetched `version`; after a settled write the panel keeps the returned version); values of the live row's
pending edits win over the fetched ones, so table and panel never disagree. While the read is in
flight the section shows a skeleton; a failed read says "NYA fields couldn't be loaded" with
Retry (never an empty section). Opened from "Find RFI" for an RFI not in the view: the section
says "Open this RFI from a view to see its NYA fields".

- [ ] **Step 1: Failing tests**: reducer optimistic/settled/conflict/failed; conflict keeps my
  value with `theirs` and "Use mine" re-sends with their version; `load/success` and
  `decide/settled` keep a failed edit; a reload showing the same value drops the failed edit;
  `colDefs identity unchanged across internal/optimistic and internal/settled` (vitest on
  RFITable: same `columnDefs` reference); the derived rows replace only the edited row object;
  `cached copy written through on settle: reopen shows the saved value and sends the current
  version`; NYA cells read-only while showing a cached copy; `refresh reloads when
  internalStamp differs (an "older-looking" stamp string too: no ordering)`; `refresh with an
  equal stamp does not reload`; `refresh with a null or missing payload stamp reloads once, then
  not again`; `a view without nya columns never reloads for internalStamp`; `back with NYA:
  marker text on the RFI cell, "Earlier round" on the listed NYA cells, toolbar filter shows
  only flagged rows, and nothing for unflagged rows`; Enter on an internal cell edits, Enter on an ACC cell opens the
  detail; single click on an editable internal cell does not open the detail, on a read-only one
  it does; `single click on a Yes/No cell writes nothing`; Yes/No offers blank / Yes / No; a
  10,000-char note renders a clamped cell (3 lines) with the full text in the tooltip;
  `type in a text cell, click another view -> the value saves or the "1 change not saved"
  prompt appears`; failed save shows the toast with Retry and the "N changes not saved" chip;
  Enter on a failed cell retries; help line and header tooltips per permission; read-only
  without `edit_internal` (no editor, plain values); detail panel fetches on open, shows
  disabled listed columns, a failed fetch says so with Retry; detail-panel edit updates the
  table row; choice editor lists labels, never ids; (converge r1) `detail panel edit of a disabled
  column with an existing value sends the fetched version and settles with no conflict` (and a
  second edit sends the settled version); `409 column_archived keeps the row's value and version,
  keeps the edit with its reason and reloads the field source`; `409 not_in_view keeps the edit as
  failed, shows the toast and reloads silently` (row value and `_internal` unchanged, no
  "undefined changed" toast); `header filter "In review" matches a Choice
  cell and "Yes" a Yes/No cell` (grid-level render test with the text filter); `sorting a
  Choice column follows the option order`.
- [ ] **Step 2: Run** `npx vitest run src/lib/__tests__/viewState.test.js src/components/__tests__`
  -> FAIL.
- [ ] **Step 3: Implement** (impeccable + taste skills).
- [ ] **Step 4: Run** `npx vitest run && npm run lint && npm run build` green; manual check with
  `npm run dev` against the local backend: two browser profiles editing the same cell; keyboard
  only: edit, fail (stop the API), retry from the chip.
- [ ] **Step 5: Commit** `feat(internal-columns): inline editing`.

**What can go wrong**
- *Silent loss of an edit* on a background reload ("show, then refresh" fires `views/refresh`
  after every load): edits are kept outside the rows (tested); conflicts keep my text (tested).
- *Grid mutating data behind React* (default AG Grid editing writes into the row object, which is
  also in the IndexedDB view cache payload): `readOnlyEdit` prevents it.
- *Per-edit full re-render*: colDefs never depend on edits; only the edited row object changes
  (tested by identity).
- *Enter both editing and opening the panel*: guarded in `handleCellKeyDown` (tested).
- *Open editor lost on navigation*: `stopEditingWhenCellsLoseFocus` + `stopEditing()` before
  switch/export/panel (tested).
- *Pagination / sort jump after an edit*: `getRowId` keeps the row; sorting by an internal column
  re-sorts on settle (acceptable, same as any value change).
- *Edits from cached (IndexedDB) rows*: cells are read-only until the fresh load lands, and the
  cache is written through on settle (tested).
- *Off-page failures*: toast + persistent chip (tested).
- *Unsaved edits on tab close*: `beforeunload` prompt while any edit is `saving`, `failed` or
  `conflict`, or an editor is open.

### Task 8b: INC 3 log export carries the team's NYA columns (round 1, extended round 2)

Without this, phase 1 adds double entry: the team types Hot / Notes into the app and still
copies them into the Excel master sheet, because "Export for INC 3 log" leaves every team
column blank (`backend/inc3_log.py`: `log_row` fills only ACC-derived columns). Mostly
frontend (the INC 3 log export already makes a fresh rows request); round 2 adds one small,
pure backend change (the rounds flag) in `backend/inc3_log.py`, which is not a hot file.

**Files:** Modify `frontend/src/lib/inc3LogExport.js` (`fetchInc3LogRows`, `exportInc3Log`,
`buildInc3LogRows`, the header-note code), `frontend/src/components/ExportButton.jsx` (pass the
view's internal columns; round 3: one "Export for <layout name>" item per layout of
`viewLogLayouts(viewId)`, none when the list is empty; when the answer is null (older server,
404) keep today's "Export for INC 3 log" item with no team mapping), `backend/inc3_log.py`
(`nya_rounds`, `log_row` gains `_rounds` and `_roundsNote`); Test `frontend/src/lib/__tests__/inc3LogExport.test.js`,
`frontend/src/components/__tests__/exportButton.inc3.test.jsx`, `tests/test_inc3_log.py`
(extend).

**Rounds (round 2, spec "One row per RFI, not per round").** The Excel log has one row per
round (93 RFI numbers of the INC 3 log appear 2-4 times: RFI 1392.1 has rows for Rec'd
2025-09-30 and 2025-11-25); the app and this export have one row per RFI, with "RFI Rec'd" =
the first receipt (`history.received_at`, earliest), "Returned" = NYA's first response
at/after it, and "Response" / "Engr" from NYA's **latest** response. Phase 1 keeps one row per
RFI (decided in the spec; NYA values belong to the RFI across every round) and makes the
mismatch loud instead of silent:
- `inc3_log.nya_rounds(data, received, user_id) -> int`: the number of NYA responses (the
  connected account, `_responses`) created at/after `received` (all of them when `received` is
  None). Pure, reads only the row's `responses` (already in the rows payload): no extra store
  read, no activity-log read on the export path.
- `log_row` adds `out["_rounds"] = n` and, when `n > 1`, `out["_roundsNote"] = "NYA answered
  this RFI N times: RFI Rec'd and Returned are from the first round, Response and Engr from the
  latest."`.
- The export: every row with `_rounds > 1` gets that text as the note of its "RFI Number" cell
  and a bold "RFI Number" cell (the italic `suggested` style is not reused); the header note
  of "RFI Number" says "One row per RFI. RFIs NYA answered more than once: <numbers>" (all of
  them, sorted, never truncated: the note is a cell comment); the success toast adds "N RFIs
  were answered more than once; see the RFI Number note". No row with `_rounds > 1` -> no
  note, no toast text, workbook identical to today's.
- Open rounds (round 3, closes round 2's known gap): a row with `_backWithNya` (Task 4: back
  in "With NYA now" after NYA's latest response) gets the "RFI Number" note "Back with NYA
  since 03/14/2026; a new round is open. Team columns may still describe the earlier round."
  (and the bold cell), and the header note lists those RFIs under "Back with NYA (round open)";
  the toast adds "N RFIs are back with NYA for a new round". Its limit (an RFI already back
  when the project was first synced is not flagged) is stated in the header note and the
  release note. One export row per round stays the logged follow-up (spec "Later").

Rules (team columns). Round 3: **the server owns the layout and the mapping**
(`backend/log_layouts.py`, Task 5); the export reads `viewLogLayouts(viewId)` once per run and
uses the layout's `headers` (workbook header order), `team`, `overridable`, `mapping` and
`notInLayout`. `inc3LogExport.js` keeps `INC3_LOG_COLUMNS` only as the deploy-skew fallback
for a null answer (older server), marked `// fallback until the API with log layouts is
deployed everywhere; remove next release` and logged in `docs/TODO.md`; there is no
`TEAM_COLUMNS` / `OVERRIDABLE_COLUMNS` and no `matchLogColumns` in the frontend.
- Team columns = the layout's `team` headers: "Hot RFIs", "Detail Ref", "Critical enough to
  merit R&R request or Review in Schuff Record shops? (Y/N)", "version", "Addl Notes",
  "Drawing / Spec Impact".
- Team-or-server columns (round 2; the layout's `overridable`): "INFO/NMA/ACD/RFI" and "Engr". The
  server fills them today (a suggestion from the response text, marked "Suggested ... please
  check"; the response-tag initials). When the view has a matching NYA column (same match rule
  as below) and the RFI has a non-blank value there, the export writes the team's value and the
  cell carries **no** suggested mark (the row's `suggested` set drops that column); a blank
  team value keeps the server's value and its mark exactly as today. "Engr" from a Text NYA
  column (the phase-1 stop-gap the spec recommends) is written as typed; when the server's
  response-tag initials are non-blank and differ from it (compared as sets of trimmed,
  upper-cased initials split on commas / spaces), the team's value wins and the row's "Engr"
  cell note plus the export warning name the disagreement ("Engr: team says CB, the response
  tag says YH"), never silently. The Person column mapping of "Engr" (initials from the
  directory, inactive people still exported) is people-directory Task 9's, on top of this rule.
- `fetchInc3LogRows` asks `fieldKeys: [INC3_LOG_FIELD, ...listed nya keys]`: every `nya:` key of
  the view's NYA columns (`columnsForView`, enabled or not; the log is a fixed layout, not the
  table's column choice).
- The layout's `mapping` (server: `log_layouts.match_log_columns`): a header gets the NYA
  column whose name folds equal (`fold_name`); a header with a trailing "(Y/N)" also matches a
  column named without it. Exactly one match (`{key}`) -> the cell holds
  `mergeTeamValue(header, layout, displayInternal(column, value), serverValue)`; Yes/No into a
  "(Y/N)" header writes `Y` / `N`; NYA dates as Excel dates (`mm/dd/yyyy`); notes as text.
- More than one match (`{ambiguous: [names]}`; names visible on one view never fold equal, `name_conflict`, so this
  happens only through the "(Y/N)" rule: one column named with the suffix and one without):
  cell left blank (for an overridable column: the server's value, marked as today), the header
  named in the existing blank warning ("Left blank: Critical enough... (two NYA columns match:
  ...)") and header note, as `_blank` does today. No match: cell as today, header note only
  ("No NYA column named Hot RFIs in this view"; none for the two overridable columns, whose
  server value is the documented default), no toast (most views won't have every team column).
- Not in the log layout (round 2; round 3: the layout answer's `notInLayout`): NYA columns
  of the view that match no log header (e.g. the layout's extras "Status of NMA/ ACD" and "NYA
  status", Task 7) are named in the "Hot RFIs" header
  note ("Not in this log: NYA status") and stay in the app and in the normal view export, so
  nothing is dropped silently; where they go in the log is open question 11.
- Old server (deploy skew): `viewLogLayouts` answers null (404) -> the fallback header list,
  today's button, all team cells blank and the overridable cells as today, no error; the rows
  answer lacks the `nya:` keys -> the same; a missing `_rounds` -> no rounds note.

- [ ] **Step 1: Failing tests.** vitest with the INC 3 log's real header names: `Hot RFIs
  filled from a Text NYA column named "Hot RFIs" ("Glen" exported as Glen)`, `Critical...
  (Y/N) from a Yes/No column named without "(Y/N)" (Yes -> Y)`, `Addl Notes filled from a
  Notes column, full text`, `two candidates -> blank and named in the warning`, `no NYA
  columns -> workbook identical to today's` (snapshot of cell values and notes), `choice
  exported as its label, never the option id`, `the rows request lists every nya key of the
  view`, `INFO/NMA/ACD/RFI: a team value replaces the suggestion and the cell has no
  suggested note`, `INFO/NMA/ACD/RFI: an empty team value keeps the suggestion and its mark`,
  `Engr: a Text team value wins; differing response-tag initials are named in the cell note
  and the warning; agreeing ones give no note`, `rounds: a row with _rounds 2 gets the RFI
  Number note and is listed in the header note and the toast; _rounds 1 or missing -> no
  note`, `NYA columns outside the log are named in the header note`, (round 3)
  `mergeTeamValue matches every case of tests/data/log_layout_cases.json`, `export menu: one
  "Export for <name>" item per enabled layout, none for an empty list, today's INC 3 item for a
  null (older server) answer`, `workbook headers come from the layout answer, in its order`,
  `a back-with-NYA row gets the open-round note and is counted in the header note and toast`.
  pytest
  (`tests/test_inc3_log.py`): `test_nya_rounds_counts_responses_at_or_after_received` (two
  NYA responses after received -> 2; one before received is not counted; another user's
  response not counted; received None -> all NYA responses), `test_log_row_rounds_note`
  (`_rounds` always present; `_roundsNote` only when > 1, naming first-round dates and
  latest-round response).
- [ ] **Step 2: Run** `npx vitest run src/lib/__tests__/inc3LogExport.test.js` and `poetry run
  pytest tests/test_inc3_log.py -q` -> FAIL.
- [ ] **Step 3: Implement.** **Step 4:** `npx vitest run && npm run lint && npm run build`
  green; fast suite `poetry run pytest -n auto` green (`test_inc3_log.py` has no Postgres
  variant).
- [ ] **Step 5: Commit** `feat(internal-columns): INC 3 log export fills team columns`.

**What can go wrong**
- *Wrong column filled by a loose match*: exact folded names only, ambiguity left blank and
  named (loud), tested.
- *A team that names a column differently* ("Notes" instead of "Addl Notes"): blank with a
  header note naming the expected name; the PM renames the NYA column (names are editable), or
  uses "Add the INC 3 log's team columns" (Task 7), which creates the exact names.
- *Values in the log differing from the table*: both go through `displayInternal`.
- *A team classification silently replaced by the server's guess* (or the reverse): the team
  value always wins when non-blank and loses its "suggested" mark; tested both ways.
- *A PM comparing the export with the Excel log sees rounds missing*: one row per RFI is
  stated in the header note, every multi-round RFI is listed and noted; tested.
- *Round count high for an RFI NYA answered twice in one round* (a revised response): counted
  as 2 and noted; the note says "answered N times", which stays true. Accepted.

### Task 9: Archived NYA columns in Project setup

**Files:** Create `frontend/src/components/setup/ArchivedColumnsSection.jsx`,
`frontend/src/components/setup/LogLayoutsSection.jsx` (round 3); Modify
`frontend/src/pages/ProjectSetupPage.jsx` (render both for `edit_settings`, next to
`FieldsSection`); Test `frontend/src/components/setup/__tests__/archivedColumnsSection.render.test.jsx`,
`frontend/src/components/setup/__tests__/logLayoutsSection.render.test.jsx`.

Lists archived columns (name, type in words, "This view: INC 3" / "View deleted" / "Whole
project", value count, archived by (name only) / at), plus **non-archived columns whose view is
gone** (`orphaned: true`, round 1) under "View deleted, not archived" with an Archive action
(then they behave like any archived column); Restore (disabled with the reason "Its view
was deleted" when the view is gone or was recreated under the same name; 409 `duplicate_name` -> "Rename it first: another column is called Notes"
with an inline Rename); "Export values" -> one-sheet xlsx (RFI number, title, view, value as shown,
changed by, changed at; NYA dates as Excel dates) with ExcelJS, file name `NYA column -
<name>.xlsx` (sanitized); the server audits the read (`internal_values_read`). Archive, PATCH
and restore on a column whose view is gone need `edit_settings` (the section is shown only to
`edit_settings` users anyway).

- [ ] **Step 1: Failing tests**: list render; orphaned non-archived column listed with Archive;
  restore disabled for a deleted or recreated view; duplicate-name
  restore shows Rename; export rows use labels not ids; empty state "No archived NYA columns".
**Log formats (round 3).** A second section on the same page, `LogLayoutsSection.jsx`
(Create; `edit_settings`): "Log formats" with one checkbox per known layout from
`projectLogLayouts()`, labelled with its name and description ("INC 3 log — UCSF's INC 3 RFI
log format"), and the help line "Turns on Export for <name> and the action that adds its
columns to a view. Existing NYA columns and values are never changed." Saving calls
`setProjectLogLayouts(ids)`; failures toast with Retry. Turning a layout off with views that
hold its columns shows, before saving: "Views keep their NYA columns; only the export and the
add action go away." Read-only users do not see the section.

- [ ] **Step 1 (round 3, add):** `log formats section lists layouts with name and description,
  saves the ticked ids, warns before turning one off, hidden without edit_settings`.
- [ ] **Step 2: Run** -> FAIL. **Step 3: Implement.** **Step 4: Run** vitest + lint + build green.
- [ ] **Step 5: Commit** `feat(internal-columns): archived columns and log formats in setup`
  (stage only this task's files).

**What can go wrong**
- *Large exports* (6.5k values): built client-side like the view export; the values route
  returns one column only.
- *Orphaned columns of a deleted view* can't be restored in phase 1: the export keeps their data
  reachable (loud, not lost).

### Task 10: Docs + release checks

**Files:** `CLAUDE.md` (Architecture: `internal_columns.py`, `internal_overlay.py`,
`app_internal.py`; Key Concepts "Internal columns"; migration 18; `_NO_PREWARM` note),
`docs/TODO.md`, the spec status line.

- [ ] **Step 1:** Update docs.
- [ ] **Step 2:** Full Postgres suite in the background (`ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local PG_TEST_DB=cadocmgr_test_internal poetry run pytest -rs`,
  inline, no `-n`; never while another plan's PG step uses the same DB; skipped `db` tests in
  the summary = failed run) while one Codex + one
  Claude whole-branch review run in parallel (rule 11: feature tier); one fix round (a second only
  for blocker/major findings).
- [ ] **Step 3:** Timing tests on their own: `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local PG_TEST_DB=cadocmgr_test_internal poetry run pytest -rs -m timing
  tests/test_internal_overlay.py tests/test_views_groups_perf.py tests/test_views_cache.py`
  (no `-n`; no regression on the existing ones; a skipped timing test = failed step).
  Report the medians (overlay All with/without notes, 150-row group, end-to-end rows route
  bytes and ms) in the PR description. Also time, once, a column show/hide save on a project
  with 6.5k RFIs followed by the next All request (the project-wide `ROW_MEMOS` re-evaluation
  a `views` write causes; expected the same as any column save today) and note it in the PR.
- [ ] **Step 4:** Commit `docs(internal-columns): CLAUDE.md, TODO`; merge the feature branch into
  the integration branch `release/next2` (instrumentation, stage 4, branches from there; its
  migration-19 gate checks `release/next2`, not `main`). Phase 1 release notes in `docs/TODO.md`:
  "Use NYA columns for new RFIs; existing Excel log values stay in Excel until the Excel-log
  import lands (own plan, after people-directory); then each log is imported and marked
  read-only. NYA column values belong to the RFI across every round: when an RFI comes back
  to NYA, its Hot / Notes / Engr values carry over (edit them for the new round). Export for
  INC 3 log has one row per RFI and lists the RFIs NYA answered more than once. An RFI that
  comes back to NYA after NYA answered it is marked "Back with NYA" (table pill, filter, the
  "Back with NYA since" column, the export note) and NYA values set before its return say
  "Earlier round"; an RFI that was already back when the project was first synced is not
  marked. Log formats (Export for INC 3 log, Add the INC 3 log's columns) are per project:
  existing projects keep the INC 3 log; new projects start with none (Project setup -> Log
  formats)." (rounds 2-3)
- [ ] **Step 5 (you, after Monday):** the PR `release/next2` -> `main` for this plan's commits, in
  master order after small-batch's and retire-legacy's PRs; merging deploys, so it is the user's step. After deploy: browser
  check (user) of create, edit, conflict, export (view and INC 3 log), copy from another view,
  archive/restore on calog.

**What can go wrong**
- *Merging a partial feature* ("no dormant pushes"): Tasks 1-9 land on one feature branch; the PR
  opens only after Task 9; nothing is visible until someone creates a column (opt-in per view).
- *Migration ordering with the small-batch release*: small-batch (17) merges into
  `release/next2` first; this branch rebases on it (Task 2 Step 0); PRs to `main` follow the
  same order, so 17 always reaches every database before 18.

---

## Task order and parallelism
Across plans (master order, also in `docs/TODO.md`; consistency pass 2026-12-05): small-batch
(migration 17) -> retire-legacy A-D (no migration) -> this plan (18) -> instrumentation (19) -> admin
portal (20) -> response dashboard -> people-directory (21). Within this plan:
1 -> 2 (hot files, alone; waits for 17 on `release/next2`, Step 0) -> 3 -> 4 -> 5 -> 6 -> 7 ->
8 -> 8b -> 9 -> 10, **one after another in one worktree** (round 3: each task's failing tests
would turn a parallel task's commit gate red; see Global Constraints "One working tree"). Each
commit stages only its task's files. If the orchestrator parallelises anyway (e.g. 3 with 4,
or 7 with 8), each runs in its own worktree on its own branch cut from the feature-branch tip
and is merged back one at a time with the fast suite (and vitest) green after each merge.
No other branch may touch `views.py` `_view_rows` / `_group_result` while Task 4 runs.

## Refinements against the 2026-12-04 draft
1. **Migration 18**, not 17 (17 = audit-log trigger, small batch); four `range(1, N)` asserts named.
2. **`nya:` keys are stripped before the group cache key** (`_group_result`); the draft would have
   fragmented `GROUP_CACHE` / `ROW_MEMOS` and made the pre-warm warm keys no request uses.
3. **No `?view=` on `GET /rfis/{rfi_id}`**: the detail panel already gets the live table row
   (`MainPage.jsx:1106`). **Superseded by hardening round 0:** the panel reads its NYA fields with
   `GET /views/{view}/internal-values?rfiId=` on open (one PK read; pending edits from the live row
   win); rows requests carry only enabled `nya:` keys (response size).
4. **Create + add to view in one transaction** (`addTo`), instead of a create followed by a view
   PUT that could fail and leave the column unlisted.
5. **Store-level guards** for view delete / made private / foreign keys (inside the locked
   transaction), not only route checks.
6. **Save as strips** the source view's own columns with a named notice instead of failing.
7. **Idempotent retry** rule and **tombstone versions in reads** (both were missing).
8. **No secondary values index**: the primary key serves every read.
9. **`updated_by_name`** stored with each value ("Changed by <name>" without an id or lookup).
10. **AG Grid `readOnlyEdit` + `onCellEditRequest`**; pending edits kept outside rows; single click
    on an editable internal cell no longer opens the detail panel (see open question 1).
11. **`mirror_config` drops `nya:` keys** (legacy rollback config); `conditions_cli mode legacy`
    warns about hidden internal columns.
12. Test file paths follow the repo layout (`frontend/src/**/__tests__/*.test.js(x)`).

## Open questions for the user
1. Single click on an editable NYA cell selects it (double-click / Enter edits) instead of opening
   the RFI panel; every other cell still opens it. The spec's **(call)** said single click keeps
   opening the panel everywhere; that would open the panel on the first click of every
   double-click. OK to change? (Recommended default: yes. Hardening added a visible cue: tinted
   editable cells, pencil on hover, header tooltip and a help line saying "Double-click or press
   Enter on an NYA cell to edit it"; users without edit rights keep click-to-open.)
2. "Save as" from a view drops that view's own NYA columns (with a notice naming them); project-wide
   columns are copied. OK, or should Save as refuse instead?
3. Release cut: phase 1 ships without Person ("Engr"), opt-in per view. Ship it alone, or hold it
   for phase 2? (Consistency pass default: phase 1 may ship before people-directory, which is built
   after Monday; 8b's Text-"Engr" rule and the "A Person type is coming" help line are built; same
   question as people-directory Q12.)
4. *(Obsolete, consistency pass 2026-12-05: legacy mode is retired before this plan is built.)*
   Rolling a project back to legacy mode hides its NYA columns (values kept, the CLI warns). OK?
5. Every cell edit is audited with full before/after text (Notes up to 10,000 chars each). OK, or
   cap the audited text?
6. On a conflict the user's typed text is kept and they choose "Keep theirs" / "Use mine"
   (Use mine overwrites the teammate's value knowingly, audited). OK, or should "Use mine" be
   left out (copy only)? (Recommended default: keep both; it is an explicit, audited choice.)
7. (round 1) Save as: "Copy this view's NYA columns (empty)" is **on** by default; the copies
   are new, empty columns (values stay with the source view). OK, or off by default?
   (Recommended default: on; it keeps option lists such as NYA status identical across INC
   views.)
8. (round 1, revised round 2) INC 3 log export: team columns are filled from NYA columns with
   the **same name** (folded); "INFO/NMA/ACD/RFI" and "Engr" take the team's value when one is
   set and the server's (suggestion / response initials) otherwise; "Add the INC 3 log's team
   columns" creates the exact names in one click. OK, or do you want an explicit per-view
   mapping screen instead? (Recommended default: name match + the preset; renaming an NYA
   column is the mapping, no extra screen.)
9. (round 1) Existing Excel values (INC 2 / INC 3 logs) come in only with the Excel-log import,
   planned after people-directory (it needs Person to map "Engr" initials). Until then phase 1
   is used for new RFIs. OK, or should the import move ahead of people-directory without Engr?
   (Recommended default: after people-directory, one import per log, then that log read-only.)
10. (round 2) Rounds: the Excel log has one row per round (93 RFIs of INC 3 appear 2-4 times);
    phase 1 keeps **one row per RFI**, its NYA values shared across rounds, and the INC 3 log
    export lists and notes the RFIs NYA answered more than once (first-round dates, latest
    response). OK for phase 1, with "one export row per round" (and a "Rounds" detail in the
    panel) as the logged follow-up? Or should per-round values (Engr, notes per round) be
    designed now? (Recommended default: one row per RFI now; per-round rows as the follow-up,
    designed together with the Excel-log import, which must take the latest round per field
    and list the other rounds in its dry-run report, never picking a row silently.)
11. (round 2) "Status of NMA/ ACD" and the colour-coded review status ("NYA status": "Ready
    for PM review", "DPOR Reviewed. Needs follow up.", ...) are created by the log preset but
    are not columns of today's INC 3 log export layout. Should the export add "Status of NMA/
    ACD" as a column (where?) and colour each row by "NYA status" (which colours?)?
    (Recommended default: not in phase 1's export; the header note names them as "Not in
    this log"; the user supplies the column position and the legend colours, then a small
    follow-up adds them.)
12. (round 3) Log formats per project: existing projects (today only UCSF plus any test
    projects) keep "Export for INC 3 log" and gain "Add the INC 3 log's columns"; projects
    created from this release on start with no log format, and a PM turns one on in Project
    setup -> Log formats. The layouts themselves (headers, team columns, preset) are a
    catalogue in code (`backend/log_layouts.py`), chosen per project. OK, or should a PM be
    able to define or edit a layout's headers in the app (fully data-driven layouts; a
    larger follow-up)? (Recommended default: catalogue in code + per-project choice now;
    editable layouts when a second log format exists.)
13. (round 3) "Back with NYA": an RFI that returns to "With NYA now" after NYA answered it is
    marked (pill on the RFI number, toolbar filter, "Back with NYA since" column, export note),
    and its NYA values set before the return say "Earlier round"; the values themselves are
    not cleared or copied. OK, or should a return also reset some columns (e.g. "NYA status"
    back to blank)? (Recommended default: mark only, never change values automatically:
    values stay where the team put them, and the marker makes the stale label loud.)

## Hardening log (round 0, 2026-12-05)
1. Restore binds to a recreated view id + migrate-legacy partial write -> **applied**:
   `internal_columns.view_created_at`; ownership/restore/`may_list` compare it; `migrate-legacy
   --replace` refuses (exit 2) before any write via `views_owning_internal_columns` (Tasks 1, 2, 5).
2. New write routes missing from / clobbering `_NO_PREWARM` -> **applied** (this plan's part):
   append alternatives, never restate; parametrized `test_no_prewarm_routes`. Small-batch's
   `seen(/undo)?` change belongs to that plan (noted).
3. `set_internal_value` not re-validating under the lock -> **applied**: column `type, options,
   version` read `FOR SHARE` and `validate_value` re-run in the tx; contract test.
4. First-writer race gives a false 409 -> **applied**: after `ON CONFLICT DO NOTHING` re-read,
   equal value = success; test extended to the first write.
5. Response size not measured/capped -> **applied**: `_internal` version-only, only enabled
   `nya:` keys in rows, detail panel uses a per-RFI GET, end-to-end rows-route timing/bytes test,
   named remedies (notes truncation, gzip off the event loop).
6. Overlay budget not credible / 2 round trips -> **applied**: one SQL statement with the
   listable/archived check folded in, `orjson.Fragment` values, separate budgets (25 / 80 / 5 ms
   medians) identical in spec and plan, EXPLAIN test.
7. `listed_in_view` uncached generation + full decisions read -> **applied**: `_generation()`,
   cached ctx and plan, new single-row `get_view_decision`; spy test.
8. Grid colDefs rebuilt per edit -> **applied**: colDefs independent of edits; MainPage memo
   replaces only edited row objects; identity vitest.
9. Notes cells unbounded (two findings) -> **applied**: `TextCell` clamp 3 (notes) / 2 (text),
   tooltip, flex 2 / minWidth 260; test.
10. Cached (IndexedDB) copy stale -> **applied**: write-through `saveView` on settle/conflict;
    NYA cells read-only while showing the cache; vitest.
11. Open tabs never see teammates' edits -> **applied**: `internalChangedAt` in `views/refresh`
    and rows; `(project_id, updated_at)` index in migration 18; tests both sides.
12. Create + addTo then draft save = two `views` writes -> **applied**: `addTo.columns` carries
    the full draft (one write); memo re-evaluation cost documented and timed in Task 10.
13. Cache-key work collides with retire-legacy -> **applied** (this plan's part): master order
    and C2 inventory items stated in Global Constraints; retire-legacy plan/TODO edits are the
    orchestrator's.
14. Audit leaks private view names -> **applied**: `view`/`viewName` null for private views; test.
15. Emails/oids leak in cell meta and column lists -> **applied**: `*_by_name` columns, names
    only else "A teammate"; no-`@`/no-UUID response test for Staff and unassigned Principal.
16. Rights on a column whose view is deleted undefined -> **applied**: `edit_settings`; restore
    409 `view_missing`; test.
17. PUT body unspecified -> **applied**: pydantic `StrictInt`, `ge=1`, `max_length`, ID pattern,
    64 kB cap; test.
18. Bulk column values read not audited -> **applied**: `internal_values_read` INSERT-only audit;
    test.
19. Shared `cadocmgr_test` across parallel plans -> **applied**: per-worktree
    `PG_TEST_DB=cadocmgr_test_internal`, else the orchestrator's global PG lock.
20. Unsafe migration-number fallbacks -> **applied**: fixed 17/18/19, Task 2 Step 0 hard block,
    fallbacks deleted, recovery = recreate local DBs, `test_migration_18_objects_exist`.
21. No master order with retire-legacy -> **applied** (Global Constraints + Task order).
22. Deploy skew (new UI, old API 404) -> **applied**: 404 -> `[]`, no warning; test. The
    retire-legacy A3 `/views/starter` part belongs to that plan.
23. Absolute timing budgets flake -> **applied**: medians of 40, one rerun, `-m timing` only, not
    a commit gate, numbers in the PR.
24. `columnRows` gone-loop lists every `nya:` key -> **applied**: loop skips `nya:` keys;
    listed / archived / notLoaded only; vitest.
25. Staff dead-end dialog -> **applied**: button only when a scope is allowed, else "A PM can add
    NYA columns to this view."; test.
26. Yes/No checkbox toggles on single click, can't show blank -> **applied**: three-value select
    shown as text; test.
27. Conflict discards typed text -> **applied**: edit kept as `conflict` with `theirs`; Keep
    theirs / Use mine / Copy my text; toast "Your text is kept: Review" (open question 6).
28. Off-page failures not loud / not keyboard reachable -> **applied**: error toast with Retry,
    persistent "N changes not saved" chip, Enter/F2 retries.
29. Open editors lost on navigation -> **applied**: `stopEditingWhenCellsLoseFocus`,
    `stopEditing()` before switch/export/panels, `beforeunload` counts open editors; test.
30. No edit cue, help line false -> **applied**: tint, pencil, `cursor: text`, header tooltips,
    new help line; read-only users keep click-to-open.
31. NYA dates shown ISO, exported as text -> **applied**: `MM/DD/YYYY` display (both sides),
    Excel dates with `mm/dd/yyyy`.
32. Dialog doesn't say type/scope are permanent -> **applied**: help texts, "Type and scope can't
    be changed later.", "— None —".
33. Archived keys pile up on views -> **applied**: "Take off this view" for Archived rows only.

## Hardening log (round 1, 2026-12-05; findings verified against `release/next2`)
1. `unregister_existing` deletes views directly, orphaning non-archived view columns (minor) ->
   **applied**: store refuses while non-archived NYA columns exist (`projects_cli` already exits
   2 on ValueError); orphaned non-archived columns listed with `orphaned: true` under "View
   deleted, not archived" with Archive (Tasks 2, 5, 9); contract + route tests.
2. Header filter / sort on raw stored values (major) -> **applied**: `internalFilterText` +
   `internalComparator` on internal colDefs, backend `sort_key` parity via the shared fixture
   (Tasks 1, 6, 8); vitest for "In review", "Yes", option order, numeric sort.
3. INC 3 log export leaves team columns blank -> double entry (major) -> **applied**: new
   Task 8b (frontend only), folded-name match, ambiguity blank + named, Y/N, Excel dates; Engr
   stays server-derived until Person (open question 8).
4. No plan imports the existing Excel values (major, all plans) -> **applied (this plan's
   part)**: master order gains "Excel-log import" after people-directory; phase 1 release note
   "new RFIs only until the import"; open question 9. Writing the import plan is the
   orchestrator's (it spans people-directory).
5. No reuse of NYA column definitions across views (major) -> **applied**: `copy_plan`,
   `store.copy_internal_columns` (one tx, audited `copiedFrom`), `POST
   /views/{v}/internal-columns/copy`, "Add from another view" in Table columns, Save as
   "Copy this view's NYA columns (empty)" (`create_view(copy_internal=True)`); open question 7.
6. Migration 18 lacks `item_kind`; `rfi_id` naming (major) -> **applied**: `internal_columns.item_kind`
   (default/CHECK `'rfi'`), `internal_values.item_id`, `check_item_kind`; API keeps `rfiId`;
   Postgres test of default and CHECK.
7. Redundant `internal_values.view_id` (minor) -> **applied**: PK `(project_id, column_id,
   item_id)`, `storage_view_id` removed, overlay statement is a plain join.
8. Same as 1 (unregister bypasses `delete_view` guard) -> **applied** with 1.
9. Migration-number rule differs between plans (minor, all) -> **applied (this plan's part)**:
   fixed 17/18/19/20 stated here, gate on the integration branch; people-directory and
   retire-legacy wording and their `test_migration_N_objects_exist` checks belong to those
   plans' owners.
10. Fragments reach `jsonable_encoder` in the decide route and the `Conflict` 409 handler
    (major) -> **applied**: `overlay(raw=...)`; `_current_view` uses parsed values; HTTP-level
    `test_decide_on_view_with_nya_value_returns_value` covering 200 and 409.
11. Plans cite `main` line numbers; `release/next2` unmerged (major, all) -> **applied**: build
    from `release/next3` (cut from `release/next2`), line numbers are hints, anchors re-grepped
    per task; `range(1, N)` asserts found by grep (today four at `range(1, 17)`); toasts through
    `useToast` / `toastMsByKind`.
12. Cross-plan gates need user deploys (major, all) -> **applied**: stacked integration branch
    `release/next3`; Task 2 gate = `db.MIGRATIONS[-1][0] == 17` on the rebased branch; Task 10
    merges into `release/next3`; PR to `main` is an explicit **(you)** step.
13. Per-plan PG test DBs not creatable unattended (major, all) -> **applied**: `createdb` as
    `cadocmgr_app` (has CREATEDB) with `PGPASSWORD` read from the main checkout's `.env.local`;
    every PG command passes `ENV_FILE=<main checkout>/.env.local PG_TEST_DB=cadocmgr_test_internal`
    inline, never exported; fast suite without them. Retire A1 Step 5 wording belongs to that
    plan's owner.

## Hardening log (round 2, 2026-12-05; findings verified against `plan/internal-columns`)
1. One row per round in the Excel log vs one row per RFI (major, all) -> **applied (this plan's
   part)**: spec decision "One row per RFI, not per round" (values belong to the RFI across
   rounds); `inc3_log.nya_rounds` + `_rounds` / `_roundsNote` (pure, row data only), RFI Number
   note, header-note list and toast in the INC 3 log export (Task 8b); release note (Task 10);
   open question 10; follow-up (per-round rows) and the import rule (latest round per field,
   other rounds in the dry-run report) recorded in the spec for the import plan's author.
   Verified: `history.received_at` = earliest; `inc3_log.returned_at` = first response,
   `response_text` = latest.
2. "INFO/NMA/ACD/RFI" not mappable (major) -> **applied**: `OVERRIDABLE_COLUMNS` in Task 8b; a
   non-blank team value replaces the suggestion and drops its mark, blank keeps it; two tests.
3. Log columns need hand typing; Hot RFIs is not Yes/No (major) -> **applied**:
   `backend/internal_presets.py` (one data module, same for every project) + `GET
   /internal-columns/presets` + `POST /views/{v}/internal-columns/preset` through the generalised
   `store.add_internal_columns` (Tasks 2, 5); "Add the INC 3 log's team columns" in Table
   columns (Task 7); Hot RFIs / Drawing / Spec Impact are Text; 8b test now uses a Text Hot
   RFIs ("Glen"). "Status of NMA/ ACD" and "NYA status" created but not exported (open
   question 11).
4. "Engr" has no owner (major, all) -> **applied (this plan's part)**: a Text "Engr" NYA
   column now maps in 8b with the fixed precedence (team value wins, disagreement named in
   the cell note and the warning); spec Phase 4 names people-directory Task 9 as the owner of
   the Person mapping. The people-directory plan's Task 9 change (extend `matchLogColumns` to a
   Person column, initials via `internalPeople`, the five tests, drop "not in this log yet")
   belongs to that plan's owner; this plan's `matchLogColumns` / `OVERRIDABLE_COLUMNS` is the
   hook it extends.
5. Spec Phase 2 describes `project_people` (minor) -> **applied**: replaced by a pointer to the
   people-directory plan's tables (`directory_people`, `directory_initials`, `firm_people`),
   statuses and value shape (spec only).
6. `internalChangedAt` on the rows response produced by no task (major) -> **applied**: Task 4
   `_view_rows` reads `internal_changed_at` before `get_internal_values` and sets
   `internalChangedAt`; `test_view_rows_reads_changed_at_before_values` (Task 4),
   `test_rows_response_carries_internal_changed_at` (Task 5); Task 8 treats a null/missing
   stamp as unknown and reloads at most once, with two vitest cases.
7. `rg` / `**` in shell steps (minor, all) -> **applied (this plan's part)**: Task 3 Step 4 uses
   `grep -rn ... --include=*.test.js --include=*.test.jsx`; a "Shell" note under the header
   rules out `rg` and `**` globs. The retire-legacy A1 commands belong to that plan's owner.
   **Superseded in part by round 3:** the presets module/routes became per-project log
   layouts (`backend/log_layouts.py`), the mapping and override rule moved to the server.

## Hardening log (round 3, 2026-12-05; findings verified against `plan/internal-columns` `37fc325`)
1. `internalChangedAt` = max(updated_at) misses out-of-order commits (major) -> **applied**:
   verified (`pg_store.py` `_GEN_PART` comment says exactly this; value writes wait on the
   column row `FOR SHARE` while archive holds `FOR UPDATE`). Replaced by
   `store.internal_stamp` (count + sum(xmin) over `internal_values` and `internal_columns`,
   the `_GEN_PART` template), `internalStamp` on rows and `views/refresh`, frontend reloads on
   **difference**; index `internal_values_changed` dropped from migration 18; tests
   `test_internal_stamp_moves_on_value_and_column_writes`,
   `test_internal_stamp_independent_of_commit_order` (Postgres, two connections),
   `test_internal_stamp_median` (≤ 10 ms), vitest for difference / equal / unknown stamps
   (Tasks 2, 4, 5, 8).
2. A returned RFI shows last round's values under a finished-looking status (major) ->
   **applied**: verified (`became_candidate_at` is stamped on every entry into group 1,
   `rfi_rules.enters_with_nya`; rows carry NYA's responses). `inc3_log.back_with_nya_since`
   (group 1, re-entry after first sync, after NYA's latest response), row marker
   `_backWithNya` (memoised with the row), derived field "Back with NYA since", overlay
   `_earlierRound` keys from one extra PK read only when a loaded row is flagged, table pill +
   "Earlier round" text + toolbar filter, detail-panel sentence, export note; it also closes
   round 2's "open round not counted" gap in the INC 3 log export (Tasks 2, 4, 8, 8b, 10);
   open question 13.
3. Log preset writes UCSF's wording into every project (major) -> **applied**: verified
   (`inc3_log.py` header names Schuff; `ExportButton.jsx` offers the INC 3 export on every
   project). Per-project `log_layouts` setting (`app_config`, in
   `VIEW_GENERATION_SKIP_CONFIG`); absent = today's behaviour (INC 3 log) so the live export
   never disappears; new projects written `[]` at creation; preset action and "Export for
   <name>" only for enabled layouts; Project setup -> Log formats (Task 9); "no project
   names" claim removed; open question 12.
4. INC 3 layout knowledge spread over hand-synced copies (major) -> **applied**: one backend
   module `backend/log_layouts.py` (headers moved from `inc3_log.COLUMNS`, team / overridable
   columns with types, preset extras, `match_log_columns`, `merge_team_value`);
   `GET /views/{v}/log-layouts` gives the frontend headers, lists and the mapping; frontend
   `TEAM_COLUMNS` / `OVERRIDABLE_COLUMNS` / `matchLogColumns` dropped, `mergeTeamValue`
   checked against `tests/data/log_layout_cases.json`; `INC3_LOG_COLUMNS` kept only as the
   deploy-skew fallback, removal logged; `internal_presets.py` not created (Tasks 5, 6, 7, 8b).
5. Parallel tasks cannot commit in one working tree (major) -> **applied**: tasks run one
   after another; parallel work only in separate worktrees/branches merged back one at a time
   with the suites green; explicit `git add <files>` (Global Constraints, Task order).
6. PG / timing commands without the inline env prefix skip quietly (minor, this plan's part)
   -> **applied**: Task 2 Step 4, Task 4 Step 4, Task 5 Step 4, Task 10 Steps 2-3 carry the
   full `ENV_FILE=... PG_TEST_DB=cadocmgr_test_internal` prefix and `-rs`; a skipped `db` or
   `timing` test is a failed step (Global Constraints). The people-directory commands belong
   to that plan's owner.

## Hardening log (consistency pass, 2026-12-05)
- consistency pass: build order small-batch -> retire-legacy A-D -> this plan -> instrumentation ->
  admin portal -> response dashboard -> people-directory; one integration branch `release/next2`;
  migration 18 (gate `MIGRATIONS[-1][0] == 17`, retire adds none; 19 = instrumentation, 20 = admin
  portal, 21 = people); legacy artifacts not built (`legacy_mode` 409, `mirror_config` filter,
  `migrate-legacy` refusal, `mode legacy` warning, `loadFieldSource` legacy arm, `fieldList.json`
  registration) since retire C2/B2 land first; open question 4 obsolete; open question 3 default now
  "phase 1 may ship before people-directory" (Text-"Engr" rule + Person help line built).

## Hardening log (converge r1, 2026-12-05; verified against `release/next2`)
- converge r1: panel edit of a hidden column sent `expectedVersion: null` against a stored value (409 on every first edit) -> applied (Task 8 `setInternal` takes an explicit base version: the row's `_internal[key]` wins, else the panel's fetched `version`; the panel keeps the settled version; vitest added).
- converge r1: `split_fields` ownership vs build order (retire C2 runs before Task 4; `views.py:1971` key still holds `tuple(fields)`) -> applied here (Global Constraints: Task 4 adds the strip and owns `test_nya_keys_do_not_change_group_cache_key`); the retire plan's side (drop the `nya:` assertion from C2 `test_view_cache_key_without_mode_override`, RL line ~978; reword RL hardening line ~1178 to "internal-columns adds `split_fields` after C2") is left to that plan's owner (not this file).
- converge r1: every 409 but `acc_disconnected` is a `ConflictError` (`api.js:74-82`), so `column_archived` / `not_in_view` would hit the conflict branch and blank the cell -> applied (Task 6/8 dispatch on `err.body?.error`; vitest for both answers).
- converge r1: Save-as checkbox placed in `ViewsConfig.jsx`; the dialog is `SaveViewDialog.jsx` (`MainPage.jsx:61`, `saveAsBody` `lib/views.js:295`) -> applied (Task 7 files/behaviour/tests; new `saveViewDialog.render.test.jsx`; `ViewsConfig.jsx` keeps only the 409 `view_has_internal_columns` wording).
- converge r1: `test_overlay_query_uses_pk` asserted no Seq Scan on the whole-column path of a single-project fully filled fixture (Seq Scan is correct there) -> applied (EXPLAIN only on the `rfi_ids` path, PK scan required; whole-column path checked by the medians only).
