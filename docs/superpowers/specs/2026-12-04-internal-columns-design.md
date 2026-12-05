# NYA internal columns per view — design

Date: 2026-12-04. Status: draft for the user's review; builder check done (5 open points settled as calls below). Written unattended (user: "plan how to add
internal columns to each view. Work on this unattended"): every call not traced to a user statement is
marked **(call)** with its reason.

## Intent

NYA's RFI work today: the app pulls RFIs from ACC, someone copies them into Excel logs, the team adds its
own columns there (responsible engineer, hot/critical flags, notes, drawing impact, INFO/NMA/ACD...),
then drafts, reviews and uploads responses. The goal is that **the app becomes the log**: the team's own
columns live in the app, next to the ACC data, so nothing is copied and there is one place to look.

What the user said that shapes it:
- "Internal custom fields: your own columns (not from ACC) in the log, tracked per major filter/view,
  e.g. UCSF's INC 2 and INC 3 carry different extra columns and values for the same RFI." (2026-12-01)
- "Add internal columns to each view." (2026-12-04)
- The internal assignee ("Engr") is one person per RFI (TODO: "one owner per RFI even when it sits in
  INC 2 and INC 3" was a design note; the people decisions say assignments reference a person).
- People are never deleted; active/inactive per project; assignments keep showing by name/initials.
- Silent failures are worse than loud ones; never hide a field that holds data; no ids in the UI.
- Everything per project, nothing hard-coded (many CA-log projects coming).

Success: a PM adds "Hot", "Engr", "Addl Notes", "Drawing / Spec Impact" to the INC 3 view; the team
fills them in the table; the Excel export carries them; INC 2 has its own different columns; nobody
opens the Excel log to add NYA data.

## Goals
1. Per shared view, NYA-defined columns of these types: **Text** (one line), **Notes** (long text),
   **Date**, **Choice** (one of a managed list), **Yes/No**, **Number**, **Person** (phase 2).
2. Values edited inline in the table and in the RFI detail panel; saved immediately, per cell.
3. Two scopes, fixed when the column is created:
   - **This view** (default): the column belongs to one view; its values are per view and RFI, so INC 2
     and INC 3 hold different values for the same RFI (user's words).
   - **Whole project**: one value per RFI, shared by every view that lists the column (for "Engr" and
     anything else that is one fact per RFI). Any view, private ones included, may list it.
4. Shown, hidden and ordered like any other column (Table columns panel), exported to Excel with the
   view, audited (who changed what, before/after).
5. Concurrent edits never silently overwrite: per-cell version check; a conflict shows the current value.

## Non-goals (this design)
- Filtering/scoping views by internal values in the condition builder (later; values are not view
  inputs, see Approach 2).
- The `q` search box matching internal values (later, same reason). **(call)**: the search box matches
  ACC data only in phase 1; the column header filter (AG Grid client filter) still works on the
  loaded rows.
- Workflow automation (status transitions, notifications). An "NYA status" is just a Choice column.
- Writing anything back to ACC. Internal values never leave the app except in exports.
- Legacy-mode projects (no saved views; legacy mode is being retired). Internal columns need
  conditions mode; the UI does not offer them in legacy mode.

## Anti-goals (failure even if it works)
- An edit that rebuilds the view caches (the views would get slow again: cold builds were 9-25 s).
- A value lost or overwritten without anyone seeing it (two people edit the same cell; a column is
  removed; an option renamed; a person leaves).
- Internal data visible to someone without access to the project, or written to ACC.
- An RFI id, column id or option id shown in the UI or export.

## Approaches considered

**Where definitions and values live**
- A. Per view only: columns and values always belong to one view. Matches "INC 2 and INC 3 carry
  different values", but "Engr" would have to be re-entered in every view an RFI sits in, and diverge.
- B. Per project only: one value per RFI; views choose which columns to show. Cleanest data, but
  contradicts the user's stated need for different values per view.
- **C. Chosen: per-column scope** (this view | whole project), fixed at creation. Covers both stated
  needs; the cost is one extra choice when creating a column (default "This view") and a key that
  carries the view for view-scoped values.

**How values reach the rows**
- 1. Inside the cached rows: values table becomes a view input (`view_generation` rows part, memo key).
  Every edit would move the generation and rebuild the edited RFI and re-key every group cache;
  enables search/filter on values later, but costs latency on every keystroke-save.
- **2. Chosen: per-request overlay** after the cache, exactly like `newState` (`views.py` `_view_rows`).
  One indexed read per request (values of the listed internal columns for this view), merged into
  copies of the cached rows. Values table is **not** a view input (like `history_attempts`), so edits
  never touch caches. Cost: no condition filters / `q` search on values in phase 1 (non-goal above).
- 3. Separate fetch from the frontend (rows then values, merged in the browser). Two round trips,
  and the export / detail / decide responses would each need the merge; rejected.

**How the frontend learns about internal columns**
- Chosen: a separate list `GET /internal-columns` merged into the field source on the client
  (category "NYA columns"), instead of adding rows to `catalog_fields` (its `origin` CHECK would need a
  non-additive change and the catalog is about ACC fields).

## Design

### Data (one new migration, expand-only)
`internal_columns`
- `project_id`, `id` (short slug, unique per project, never reused), `name` (shown; unique per
  (project, scope view) folded like catalog names), `type` (`text|notes|date|choice|yesno|number|person`),
  `scope` (`view|project`), `view_id` (set iff scope = view; no FK, like `view_decisions`),
  `options` jsonb (Choice: `[{id, label, retired}]`, ids stable, labels editable), `archived_at`,
  `archived_by`, `version`, `created_at/by`, `updated_at/by`.
- Column key used everywhere (views.columns, rows, export): `nya:<id>`. Cannot clash with built-in
  keys or ACC UUID custom keys. New guard: `custom_key_allowed` (`acc/fields.py:123`) must also refuse
  the `nya:` prefix (today it refuses only empty, built-in and reserved keys).

`internal_values`
- `project_id`, `column_id`, `view_id` (`''` for project scope; **(call)**: empty string, not NULL, so
  the primary key works), `rfi_id`, `value` jsonb, `version` int, `updated_at`, `updated_by`.
- PK `(project_id, column_id, view_id, rfi_id)`; index `(project_id, view_id, column_id)`.
- Clearing a cell keeps the row with `value = null` (tombstone; version keeps counting, as
  `view_decisions` does).

Neither table is a `view_generation` input. Both are added to `DATA_TABLES` / `PROJECT_DATA_TABLES`;
`set_platform_project` / `unregister_existing` treat them like `view_decisions` (kept / removed the same
way). **(call)**: mirror whatever those functions do for `view_decisions`.

### Values and validation (server side, one pure module `backend/internal_columns.py`)
- Text ≤ 500 chars, single line (newlines folded to spaces); Notes ≤ 10,000 chars; Date `YYYY-MM-DD`
  (calendar date, no time zone); Choice = an option id of that column that is not retired; Yes/No
  bool; Number finite, stored as JSON number; Person = a people-directory id (phase 2). `null` clears.
- A stored value that no longer validates (option retired, person inactive) is **still shown**
  (retired option label with a "(retired)" marker; inactive person with "(inactive)"), never blanked.
- Type is fixed after creation **(call)**: changing it would reinterpret stored values; to change, create
  a new column. Name and options are editable any time.

### API (all under `/api/projects/{pid}`, conditions mode only; legacy -> 409 `legacy_mode`)
- `GET /internal-columns`: every non-archived project-scope column + the view-scope columns of every
  view the caller can see (one call per project; the client filters per view). `all=1` (PM/Admin)
  adds archived ones, incl. those whose view was deleted. Readable with `view`.
- `POST /internal-columns` `{name, type, scope, viewId?, options?}`; `PATCH /internal-columns/{id}`
  `{version, name?, options?}`; `POST /internal-columns/{id}/archive` / `/restore`. Archive is the
  only removal **(call)**: values are kept forever (never lose data); an archived column disappears from
  pickers and tables, its values stay in the database and in an "Archived NYA columns" list for
  PM/Admin to restore. No hard delete in phase 1.
- `PUT /views/{view}/internal-values` `{rfiId, columnId, value, expectedVersion}` -> `{value, version,
  updatedAt, updatedBy}`; conflict -> 409 `{error: "conflict", value, version, updatedBy, updatedAt}`.
  Write rule (all must hold): the caller can see the view; the view's saved `columns` list the column
  (shown or hidden); the column is not archived; **and** the RFI is in the view's "All" group (scope +
  NYA mark; any bucket, rejected included; ignored RFIs refused). Storage `view_id` comes from the
  column's scope (`''` for project scope). Audit `internal_value_set` `{column, view, rfi, before,
  after}` in the same transaction.
- Rows: `GET .../rows?fields=...,nya:abc` returns `nya:abc` values from the overlay, plus a per-row
  `_internal` map `{key: {version, updatedBy, updatedAt}}` for the editors (only for requested keys).
  `_current_view` (decide response, built with `fields="*"`) overlays the internal columns the view's
  saved `columns` list. The RFI detail route `GET /rfis/{rfi_id}` takes no view today
  (`app.py:1110`): it gains an optional `view` parameter; with it, the detail carries that view's
  listed internal columns (definitions + values + `_internal`); without it, none.
- Write routes go into `_NO_PREWARM` (not view inputs; no `forget_generation`).

### Permissions (`access.py`)
- New action `edit_internal` appended at the end of `ACTIONS` (keep `_FULL` slicing intact): Admin, PM,
  assigned Principal, Staff. **(call)**: same people who may Accept/Reject (`decide`); internal columns
  are team working data. Unassigned Principals: read only.
- `_FULL` is `ACTIONS[:6]` (`access.py:11`), so the new action is added explicitly to the PM,
  assigned Principal and Staff policy sets (Admin gets every action).
- Column definitions: view scope -> same rule as editing that shared view (`_can_edit`); project scope
  -> `edit_settings` (Admin, PM, assigned Principal). Private views cannot own view-scope columns **(call)**: values are
  shared team data; a private view may list project-scope columns.

### Frontend
- Field source: `loadFieldSource` (per project, cached in localStorage, `fieldCatalog.js:242`) also
  loads `GET /internal-columns` once per project; per view the client keeps project-scope columns +
  that view's own, as category "NYA columns" (catalog untouched). `resolveColumns`
  (`fieldCatalog.js:141`) today drops every key the catalog doesn't know, `nya:` included: it must
  learn the internal source first. `resolveColumns` keeps `nya:` keys it knows; an `nya:` key whose column is
  archived or missing shows in Table columns as "Archived NYA column" (restorable by PM/Admin), never
  silently dropped.
- Table columns panel: section "NYA columns" with "New NYA column" (name, type, scope, options for
  Choice); manage options (add, rename, reorder, retire). Uses impeccable + taste skills (user rule).
- Table cells (`RFITable.jsx`): editable when the user has `edit_internal`; per type editors: text
  input, notes (popup editor, multi-line), date picker, choice select, Yes/No checkbox, number input,
  person picker (phase 2). Editing starts on double-click or Enter on a focused cell **(call)**; single
  click keeps opening the detail panel (today's behaviour). Save on commit; optimistic, then settle with
  the server's version; 409 -> show the current value + toast "Changed by <name> at <time>"; network
  error -> cell keeps the typed value marked unsaved with Retry (never dropped silently).
- Detail panel: "NYA fields" section listing the view's internal columns (editable, same editors).
- Export: `formatCellForExport` handles the new types (Choice label, Yes/No, date, person name +
  initials). Values come from the loaded rows, so the export carries them as is.

### Names, view lifecycle and cross-view listing (settled after the builder check)
- **Names (call):** checked in code under the project lock, not by a DB unique constraint (the rule
  spans scopes, and migrations are append-only): a project-scope name must differ (folded) from every
  non-archived column name in the project; a view-scope name must differ from the other columns of that
  view and from every project-scope name. So INC 2 and INC 3 may each have "Notes", but no view ever
  shows two headers with the same name. A name equal to an ACC field label is allowed but warned in
  the create dialog **(call)**; the table marks internal headers with a small "NYA" badge.
- **Cross-view listing (call):** saving a view whose `columns` contain a view-scope `nya:` key that
  belongs to another view is refused (400 `foreign_internal_column`; the view check in `store.py`
  learns this, a hot-file task). Project-scope keys may be listed by any view.
- **View delete / made private (call):** refused with 409 `view_has_internal_columns` while the view
  owns non-archived columns (loud, nothing stranded): the dialog says to archive them first. Archived
  columns of a view deleted later stay in the database and in Project setup -> "Archived NYA columns"
  (PM/Admin), listed with their value counts and exportable as a sheet; they can be restored only while
  their view exists **(call)** (no re-homing in phase 1).

### Release cut (call)
- Phase 1 = every type except Person. The database type list already includes `person`; the API
  refuses creating Person columns (400 `type_not_available`) until phase 2 lands. Phase 1 is complete
  and usable on its own (Hot, Notes, Detail Ref, Drawing / Spec Impact, NYA status as Choice), opt-in
  per view, so it may merge to `main` alone under "no dormant pushes". Phase 2 ("Engr") follows as its
  own release. If the user wants both together, the cut moves; nothing in phase 1 changes.

### Phase 2 — Person column and people directory
- `project_people` directory: kind `member | outside_person | company`, name, initials (unique per
  project, reserved forever), company, optional email, `member_user_key` (members), `active`.
- Members appear automatically; "Remove member" becomes "Mark inactive" (reversible; sign-in to the
  project stops; history and values keep showing them). Firm-level "left the company" flag on the
  person (no sign-in, not assignable anywhere).
- Picker lists active people; PM/Admin get "Show inactive / former" (audited when used). Readable with
  `view` (today `/members` needs `manage_members`, so a new read route).
- This is the "Engr" column: a project-scope Person column.

### Phase 3 — Import from the Excel logs (outline)
- Upload a log, pick sheet + header row, map each log column to an internal column (or new), preview:
  matched / unmatched RFI numbers / conflicting values. RFI numbers keep leading zeros (read cells as
  text; known bug in the assignment prototype). Never overwrite a value already edited in the app.
  Unknown initials stay as written and get flagged for mapping. Dry run first; every skipped row listed.

### Phase 4 — INC 3 log export mapping (outline)
- Per view: map its internal columns onto the INC 3 log's team columns ("Hot RFIs", "Detail Ref",
  "Critical enough…", "version", "Addl Notes", "Drawing / Spec Impact", "Engr"), which are blank today.

## Constraints
- Migration expand-only (lint after 16); next free number at build time (the audit-log trigger,
  TODO item 3, may take 17 first); update the migration-list tests in the same commit (rule 1).
- Hot files (`db.py`, `pg_store.py`, `store.py`, `fakes.py`, `test_store_contract.py`) touched by one
  task at a time (rule 2). Fake store: list the new write methods in `_GENERATION_NEUTRAL`.
- No latency regression: overlay read ≤ ~20 ms for a 6.5k-RFI view with 6 internal columns (speed test
  with real-size data, rule 8).
- Deploy only switched-on, complete work (no dormant pushes); since it is opt-in per view (no column
  exists until someone creates one), phase 1 can ship whole.

## Left to the builder
Exact UI layout of the panel section and editors (within the design skills), component split, slug
generation, AG Grid editor wiring, query shapes, test names, task order within the constraints above.
