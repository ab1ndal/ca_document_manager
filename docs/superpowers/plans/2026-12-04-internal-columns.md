# NYA Internal Columns (phase 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** NYA-defined editable columns (Text, Notes, Date, Choice, Yes/No, Number) on shared views, scoped
to one view or the whole project, edited inline and in the detail panel, exported with the view, audited.

**Architecture:** Two new tables (`internal_columns`, `internal_values`), not view inputs. Values reach
rows through a per-request overlay applied after the view caches (like `newState`), so edits never
rebuild caches. One pure module holds types/validation/name rules; one route module holds the API; the
frontend merges the columns into the field source as category "NYA columns".

**Tech Stack:** FastAPI, psycopg/Postgres, pytest (+ `tests/fakes.py` InMemoryStore, contract tests),
React 19 + AG Grid + ExcelJS, vitest.

**Spec:** `docs/superpowers/specs/2026-12-04-internal-columns-design.md` (read it first; every
**(call)** there is binding for this plan).

## Global Constraints
- Column key format `nya:<id>`; `<id>` = slug `^[a-z0-9][a-z0-9-]{0,39}$`, unique per project, never reused.
- Types: `text|notes|date|choice|yesno|number|person`; the API refuses `person` with 400 `type_not_available`.
- Limits: Text ≤ 500 chars, newlines folded to spaces; Notes ≤ 10,000; Date `YYYY-MM-DD`; Number finite;
  Choice = non-retired option id of that column; `null` clears. Name 1-80 chars; ≤ 100 options per column;
  option label 1-80 chars; ≤ 200 non-archived columns per project.
- Scope `view|project`, fixed at creation; view scope only on shared views; `view_id = ''` for project scope.
- Values tables are NOT `view_generation` inputs; value/column write routes are in `_NO_PREWARM`.
- Every write audited in the same transaction: `internal_column_created|internal_column_updated|
  internal_column_archived|internal_column_restored|internal_value_set`.
- Conditions mode only; legacy-mode project -> 409 `legacy_mode`.
- No ids in UI/export; a stored value that no longer validates is still shown ("(retired)").
- CLAUDE.md working rules: migration = next free number at build time (17 unless the audit-log trigger
  landed first) + bump every `list(range(1, N))` in `tests/test_store_contract.py` in the same commit;
  hot files (`db.py`, `pg_store.py`, `store.py`, `fakes.py`, `test_store_contract.py`) only in Task 2;
  commit only on a green `poetry run pytest -n auto`; run Postgres variants of touched test files
  (local DB, no `-n`); frontend work uses the impeccable + taste skills.

## Review Focus
1. Two people edit the same cell -> second save gets 409 with the current value, nothing overwritten (Task 2 contract test, Task 5 route test, Task 8 vitest).
2. Option renamed/retired after values exist -> rows still show the label, marked "(retired)" when retired (Task 1, Task 6).
3. Edit while the view cache is warm -> next rows request shows the new value without any rebuild (Task 4 test asserts `GROUP_CACHE` hit + new value).
4. Value write through a view that doesn't list the column, or for an RFI outside the view's All group / ignored -> 403/404, nothing written (Task 5).
5. Deleting or making private a view that owns columns -> 409 `view_has_internal_columns` (Task 5).

---

### Task 1: Pure rules module

**Files:**
- Create: `backend/internal_columns.py`
- Test: `tests/test_internal_columns.py`

**Interfaces:**
- Produces:
  - `TYPES: tuple[str, ...]`, `AVAILABLE_TYPES` (all but `person`), `KEY_PREFIX = "nya:"`
  - `column_key(col_id: str) -> str`; `parse_key(key: str) -> str | None`
  - `new_column_id(name: str, taken: set[str]) -> str` (slug of name, `-2`, `-3`… on clash)
  - `fold_name(name: str) -> str` (casefold, collapse whitespace)
  - `name_conflict(name, scope, view_id, columns: list[dict], exclude_id=None) -> str | None` (returns the clashing column's name; rules from the spec "Names")
  - `validate_options(options: list[dict], previous: list[dict] | None) -> list[dict]` (ids stable, new ids `o1`,`o2`… never reused, labels unique folded, retired kept)
  - `validate_value(column: dict, value) -> Any` (normalized; raises `InvalidValue(code)`)
  - `display_value(column: dict, value) -> str | None` (Choice label + " (retired)", Yes/No, etc.; used by tests/export parity)
  - `class InvalidValue(ValueError)` with `.code`

- [ ] **Step 1: Write failing tests** in `tests/test_internal_columns.py`: `test_text_folds_newlines_and_caps_500`, `test_notes_cap_10000`, `test_date_requires_iso_calendar_date` (`"2026-02-30"` -> `InvalidValue("bad_date")`), `test_choice_refuses_retired_and_unknown`, `test_number_refuses_nan_inf_and_bool`, `test_yesno_bool_only`, `test_null_clears_every_type`, `test_name_conflict_rules` (project "Notes" vs view "notes" clash; view "Notes" in inc-2 vs inc-3 no clash), `test_options_ids_stable_and_never_reused`, `test_display_value_retired_option`, `test_parse_key_roundtrip_and_rejects_others` (`"nya:hot"` -> `"hot"`, UUID key -> None).
- [ ] **Step 2: Run** `poetry run pytest tests/test_internal_columns.py -q` -> FAIL (module missing).
- [ ] **Step 3: Implement** the interfaces above (pure, no I/O).
- [ ] **Step 4: Run** same command -> PASS; then `poetry run pytest -n auto` green.
- [ ] **Step 5: Commit** `feat(internal-columns): pure rules module`.

### Task 2: Migration + store (the only hot-file task)

**Files:**
- Modify: `backend/db.py` (new migration `_MIGRATION_INTERNAL_COLUMNS`, `DATA_TABLES`), `backend/store.py` (protocol, `PROJECT_DATA_TABLES`, dataclasses, `InternalValueConflict`, `StaleInternalColumn`), `backend/pg_store.py`, `tests/fakes.py` (`_GENERATION_NEUTRAL` += new write methods), `backend/acc/fields.py:123` (`custom_key_allowed` refuses `nya:`)
- Test: `tests/test_store_contract.py`

**Interfaces:**
- Consumes: Task 1 `validate_options`, `name_conflict`.
- Produces (Store protocol):
  - `list_internal_columns(pid, *, include_archived=False) -> list[dict]` (dict keys: `id, name, type, scope, viewId, options, archivedAt, archivedBy, version, createdAt, createdBy, updatedAt, updatedBy`)
  - `create_internal_column(pid, column: dict, *, by: str) -> dict` (under project lock; re-checks `name_conflict`, raises `DuplicateName`)
  - `update_internal_column(pid, col_id, *, expected_version: int, name=None, options=None, by) -> dict` (raises `StaleInternalColumn(current)`)
  - `set_internal_column_archived(pid, col_id, archived: bool, *, expected_version, by) -> dict`
  - `get_internal_values(pid, pairs: list[tuple[str, str]], rfi_ids: list[str] | None = None) -> dict[tuple[str, str], dict]`: `pairs` = `(column_id, storage_view_id)` (`''` for project scope); result keyed `(column_id, rfi_id)`; value dict `{value, version, updatedAt, updatedBy}`
  - `set_internal_value(pid, *, column_id, storage_view_id, rfi_id, value, expected_version: int | None, by, audit_view: str) -> dict` (compare-and-set: `expected_version` must equal the stored version, `None` = no row yet; else `InternalValueConflict(current)`; audit `internal_value_set` `{column, view: audit_view, rfi, before, after}`)
  - `count_internal_values(pid) -> dict[str, int]` (non-null values per column)
  - `view_owns_internal_columns(pid, view_id) -> bool` (non-archived view-scope columns)
- Migration (expand-only): `internal_columns(project_id text, id text, name text, type text CHECK in TYPES, scope text CHECK in ('view','project'), view_id text, options jsonb NOT NULL DEFAULT '[]', archived_at timestamptz, archived_by text, version int NOT NULL DEFAULT 1, created_at/by, updated_at/by, PRIMARY KEY(project_id,id), CHECK ((scope='view') = (view_id IS NOT NULL)))`; `internal_values(project_id, column_id, view_id text NOT NULL DEFAULT '', rfi_id, value jsonb, version int NOT NULL DEFAULT 1, updated_at, updated_by, PRIMARY KEY(project_id,column_id,view_id,rfi_id))` + index `(project_id, view_id, column_id)`. Neither table in `_VIEW_GENERATION_SQL`. `set_platform_project` / `unregister_existing` treat both like `view_decisions`.

- [ ] **Step 1: Write failing contract tests** (run on both stores): `test_internal_column_create_list_archive_restore`, `test_internal_column_name_conflict_under_lock`, `test_internal_column_update_stale_version`, `test_internal_value_cas_and_conflict_returns_current` (two writers, same expected version -> second raises with first's value), `test_internal_value_clear_keeps_tombstone_version`, `test_internal_value_audited_same_transaction`, `test_internal_writes_do_not_move_view_generation` (pattern: `test_view_generation_moves_on_view_input_writes_only`, `:1355`), `test_count_internal_values`, `test_view_owns_internal_columns`, `test_custom_key_allowed_refuses_nya_prefix`; bump every `list(range(1, 17))` to the new count.
- [ ] **Step 2: Run** `poetry run pytest tests/test_store_contract.py -k internal -q -n auto` -> FAIL.
- [ ] **Step 3: Implement** migration, protocol, Postgres store, fake (list write methods in `_GENERATION_NEUTRAL`), `custom_key_allowed` guard.
- [ ] **Step 4: Run** fast suite `poetry run pytest -n auto` green; Postgres: `poetry run pytest tests/test_store_contract.py tests/test_migrations_lint.py` (local DB, no `-n`) green.
- [ ] **Step 5: Commit** `feat(internal-columns): migration and store`.

### Task 3: Permission `edit_internal`

**Files:** Modify `backend/access.py`; Test `tests/test_access.py`.
**Interfaces:** Produces action `"edit_internal"` (appended to `ACTIONS`; added explicitly to the PM, assigned-Principal and Staff sets; unassigned Principal lacks it).

- [ ] **Step 1: Failing test** `test_edit_internal_roles`: allowed for admin, pm, principal(assigned), staff; refused for principal(unassigned) and non-members.
- [ ] **Step 2: Run** `poetry run pytest tests/test_access.py -q` -> FAIL.
- [ ] **Step 3: Implement.** Check every `ACTIONS[...]` slice and `/api/me` action list still behaves (grep `ACTIONS`).
- [ ] **Step 4: Run** fast suite green.
- [ ] **Step 5: Commit** `feat(access): edit_internal action`.

### Task 4: Row overlay (views.py)

**Files:**
- Create: `backend/internal_overlay.py`
- Modify: `backend/views.py` (`_view_rows` ~`:2107-2118`, `_current_view` ~`:2443`, `rfi_detail` `:2255` gains `view: dict | None = None`)
- Test: `tests/test_internal_overlay.py`, `tests/test_views_speed.py` (or the existing timing file; mark `timing`)

**Interfaces:**
- Consumes: Task 2 `list_internal_columns`, `get_internal_values`; Task 1 `parse_key`.
- Produces:
  - `internal_columns_for(view: dict, columns: list[dict], keys: list[str]) -> list[dict]` (non-archived columns whose key is in `keys` and that the view may list: project scope, or view scope with `viewId == view["id"]`)
  - `overlay(store, pid, view: dict, rows: list[dict], keys: list[str]) -> list[dict]` (returns NEW row dicts: each `nya:` key set to the stored value or `None`, plus `_internal: {key: {version, updatedAt, updatedBy}}`; one `get_internal_values` call with `rfi_ids=None` when rows > 500 else the row ids)
- `_view_rows`: after the `newState` merge, call `overlay` with the requested `nya:` keys (no-op when none). Cached rows are never mutated.
- `_current_view`: keys = `nya:` keys in the view's saved `columns`.
- `rfi_detail(..., view=)`: adds `internal: [{key, name, type, options, value, version, updatedAt, updatedBy}]` for the view's listed internal columns.

- [ ] **Step 1: Failing tests**: `test_overlay_sets_values_and_meta`, `test_overlay_ignores_foreign_view_scope_key` (INC 2 column key requested on INC 3 -> stays `None`, no `_internal` entry), `test_overlay_never_mutates_cached_rows`, `test_edit_shows_on_next_request_with_cache_hit` (build group, set value via store, request again: timing log/`GROUP_CACHE` reports hit and row carries new value), `test_current_view_carries_listed_internal_values`, `test_rfi_detail_internal_with_view_param`.
- [ ] **Step 2: Run** `poetry run pytest tests/test_internal_overlay.py -q` -> FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Speed test** `test_overlay_6500_rows_6_columns_under_20ms` (real-size stored payloads per rule 8; `@pytest.mark.timing`), run `poetry run pytest -m timing tests/test_views_speed.py -k overlay`. Then fast suite green; Postgres variant of `tests/test_internal_overlay.py`.
- [ ] **Step 5: Commit** `feat(internal-columns): per-request row overlay`.

### Task 5: API routes + view guards

**Files:**
- Create: `backend/app_internal.py` (`add_internal_routes(app, ...)`, same shape as `add_condition_routes`)
- Modify: `backend/app.py` (register; `GET /rfis/{rfi_id}` passes optional `view` query to `rfi_detail` after `stored_view` access check), `backend/app_conditions.py` (create/PUT: refuse a view-scope `nya:` key of another view -> 400 `foreign_internal_column`; refuse unknown `nya:` keys -> 400 `unknown_internal_column`; PUT to private / DELETE while `view_owns_internal_columns` -> 409 `view_has_internal_columns`), `backend/runtime.py:356` (`_NO_PREWARM` += `internal-columns(/.*)?|views/[^/]+/internal-values`)
- Test: `tests/test_app_internal.py`, additions in `tests/test_app_conditions.py`

**Interfaces:**
- Consumes: Tasks 1-4.
- Routes (all `project_access("view")` then per-route checks; legacy mode -> 409 `legacy_mode`):
  - `GET /internal-columns[?all=1]` -> `{columns: [...]}` (view scope limited to views the caller can see; `all=1` needs `edit_settings`, adds archived + `valueCount` + `viewName|null` when the view is gone)
  - `POST /internal-columns` `{name, type, scope, viewId?, options?}` -> 201 column; auth: view scope = `_can_edit(view)` on a shared view; project scope = `edit_settings`
  - `PATCH /internal-columns/{id}` `{version, name?, options?}`; 409 `stale_internal_column` + current
  - `POST /internal-columns/{id}/archive|restore` `{version}`; restore of a view-scope column whose view is gone -> 409 `view_missing`
  - `GET /internal-columns/{id}/values` (`edit_settings`) -> `[{rfiNumber, title, value, updatedAt, updatedBy}]` for the archived-column export
  - `PUT /views/{view}/internal-values` `{rfiId, columnId, value, expectedVersion}` (`edit_internal`); write rule from the spec (view lists the column; not archived; RFI in the view's All group and not ignored) -> `{value, version, updatedAt, updatedBy}`; 409 `{error:"conflict", value, version, updatedAt, updatedBy}`; 400 `{error: <InvalidValue.code>}`

- [ ] **Step 1: Failing tests**: `test_create_view_scope_requires_shared_view_edit`, `test_create_person_type_refused`, `test_staff_can_set_value_unassigned_principal_cannot`, `test_value_refused_when_view_does_not_list_column`, `test_value_refused_for_rfi_outside_all_group_and_ignored`, `test_value_conflict_409_returns_current`, `test_value_write_does_not_kick_prewarm_or_forget_generation`, `test_view_delete_and_make_private_blocked_while_owning_columns`, `test_view_save_refuses_foreign_and_unknown_internal_keys`, `test_archived_list_value_counts_and_missing_view`, `test_legacy_mode_409`, `test_rfi_detail_view_param_access_checked` (someone else's private view -> 404).
- [ ] **Step 2: Run** `poetry run pytest tests/test_app_internal.py -q` -> FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** fast suite green; Postgres variants of `tests/test_app_internal.py`.
- [ ] **Step 5: Commit** `feat(internal-columns): API and view guards`.

### Task 6: Frontend data layer

**Files:**
- Modify: `frontend/src/lib/api.js` (calls below), `frontend/src/lib/fieldCatalog.js` (`loadFieldSource` loads internal columns per project; `resolveColumns`/`sourceColumns` keep known `nya:` keys; archived/missing `nya:` -> `{gone: "archived"}` entry), `frontend/src/lib/columnsPanel.js` (`availableByCategory` adds "NYA columns" for the open view), `frontend/src/lib/cellFormat.js` (`formatCell` / `formatCellForExport` for `notes|date|choice|yesno|number` via the column's `internal` meta)
- Create: `frontend/src/lib/internalColumns.js` (`columnsForView(all, viewId)`, `displayInternal(column, value)` mirroring Task 1 `display_value`, `validateInternal(column, raw)` mirroring Task 1 limits for instant feedback)
- Test: `frontend/src/lib/internalColumns.test.js`, additions to `fieldCatalog.test.js`, `cellFormat.test.js`

**Interfaces:**
- api: `listInternalColumns({all})`, `createInternalColumn(body)`, `updateInternalColumn(id, body)`, `archiveInternalColumn(id, version)`, `restoreInternalColumn(id, version)`, `internalColumnValues(id)`, `setInternalValue(viewId, {rfiId, columnId, value, expectedVersion})` (409 -> `ConflictError` with `value, version, updatedAt, updatedBy`), `rfiDetail(id, {view})`.
- Field entries for internal columns: `{key: "nya:<id>", label: name, type: "nya", category: "nya", internal: column}`.

- [ ] **Step 1: Failing vitest**: `columnsForView keeps project scope + own view scope only`, `resolveColumns keeps nya keys and marks archived ones gone`, `displayInternal retired option`, `export formatter: choice label, yes/no, date, number`, `validateInternal mirrors server limits` (500/10000, bad date).
- [ ] **Step 2: Run** `cd frontend && npx vitest run src/lib` -> FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `npx vitest run && npm run lint` green.
- [ ] **Step 5: Commit** `feat(internal-columns): frontend data layer`.

### Task 7: Table columns panel — create and manage NYA columns

**Files:** Modify `frontend/src/components/ColumnsPanel.jsx`, `frontend/src/components/columns/ColumnList.jsx`; Create `frontend/src/components/columns/InternalColumnDialog.jsx`; Test `InternalColumnDialog.test.jsx`, `ColumnsPanel.test.jsx`.
**Interfaces:** Consumes Task 6 api + `columnsForView`. "New NYA column" (name, type select without Person, scope radio "This view" default / "Whole project" (disabled without `edit_settings`, and "This view" disabled on private views), options editor for Choice: add, rename, reorder, retire); creating adds the column to the view's columns (enabled) through the existing view PUT path. Duplicate-name error shown inline with the clashing name; ACC-label clash shows a warning, not an error. Archive from the column row (confirm dialog: "Values are kept; PM/Admin can restore").

- [ ] **Step 1: Failing tests**: dialog create flow posts the right body; Person not offered; scope options per permission; duplicate-name 409 shown inline; archive confirm.
- [ ] **Step 2: Run** `npx vitest run src/components/columns` -> FAIL.
- [ ] **Step 3: Implement** (invoke impeccable + taste skills for layout and copy; sentence case; no ids).
- [ ] **Step 4: Run** `npx vitest run && npm run lint && npm run build` green.
- [ ] **Step 5: Commit** `feat(internal-columns): create and manage in Table columns`.

### Task 8: Inline editing in the table and the detail panel

**Files:** Modify `frontend/src/components/RFITable.jsx` (internal column defs: `editable` when the user has `edit_internal`, per-type editors, "NYA" header badge; single click keeps opening the detail; edit on double-click / Enter on a focused internal cell), `frontend/src/hooks/useView.js` + `frontend/src/lib/viewState.js` (action `internal/optimistic|settled|failed` updating one row's `nya:` key and `_internal`), `frontend/src/components/ReviewPanel.jsx` (or the detail panel host) "NYA fields" section; Create `frontend/src/components/internal/InternalEditors.jsx`; Tests `viewState.test.js`, `InternalEditors.test.jsx`, `RFITable.test.jsx`.
**Interfaces:** Consumes Task 6 `setInternalValue`, `validateInternal`, `displayInternal`. Behaviour: optimistic set -> settle with server version; 409 -> row shows server value + toast "Changed by {name} at {time}"; network/5xx -> cell keeps typed value, marked "Not saved" with Retry (never dropped); read-only users see plain values.

- [ ] **Step 1: Failing tests**: reducer optimistic/settled/conflict/failed; editors per type commit normalized values; Enter on internal cell edits, Enter on ACC cell opens detail; read-only without `edit_internal`; detail panel edit updates the table row.
- [ ] **Step 2: Run** `npx vitest run src/lib/viewState.test.js src/components` -> FAIL.
- [ ] **Step 3: Implement** (impeccable + taste skills).
- [ ] **Step 4: Run** `npx vitest run && npm run lint && npm run build` green.
- [ ] **Step 5: Commit** `feat(internal-columns): inline editing`.

### Task 9: Archived NYA columns in Project setup

**Files:** Create `frontend/src/components/setup/ArchivedColumnsSection.jsx`; Modify `frontend/src/pages/ProjectSetupPage.jsx`; Test `ArchivedColumnsSection.test.jsx`.
**Interfaces:** Consumes `listInternalColumns({all: true})`, `restoreInternalColumn`, `internalColumnValues`. Lists archived columns (name, scope/view name or "View deleted", value count, archived by/at); Restore (disabled with reason when the view is gone); "Export values" -> one-sheet xlsx (RFI number, title, value, changed by/at) with ExcelJS.

- [ ] **Step 1: Failing tests**: list render, restore disabled for deleted view, export rows.
- [ ] **Step 2: Run** -> FAIL. **Step 3: Implement.** **Step 4: Run** vitest + lint + build green.
- [ ] **Step 5: Commit** `feat(internal-columns): archived columns in setup`.

### Task 10: Docs + release checks

**Files:** `CLAUDE.md` (architecture: `internal_columns.py`, `internal_overlay.py`, `app_internal.py`; Key Concepts "Internal columns"; migration number), `docs/TODO.md`, the spec status line.

- [ ] **Step 1:** Update docs.
- [ ] **Step 2:** Full Postgres suite in the background (local DB, no `-n`) while one Codex + one Claude whole-branch review run in parallel (rule 11: feature tier); one fix round.
- [ ] **Step 3:** Commit `docs(internal-columns): CLAUDE.md, TODO`; open PR to `main`; stop and report (merge = deploy needs the user's OK).
