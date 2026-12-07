# NYA internal columns per view — design

Date: 2026-12-04 (refined 2026-12-05, see "Refinements 2026-12-05"). Status: draft for the user's review; builder check done (5 open points settled as calls below). Phase 1 built; phase 2 (Person columns, people directory, Text -> Person convert) built 2026-12-06 on `feat/people-directory` (plan `docs/superpowers/plans/2026-12-05-people-directory.md`, migration 25), not merged yet. Written unattended (user: "plan how to add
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
- The internal assignee ("Engr") is one owner per RFI (a team since people-directory round 2, first = lead) (TODO: "one owner per RFI even when it sits in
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
  a new column. Name and options are editable any time. One exception, phase 2: "Convert to Person
  column" for a Text column (preview, then in one transaction the Text column is archived with its
  values kept, a same-name Person column is created and every value that matches a directory person
  by initials or full name is written; the rest stay readable in the archived Text column and are
  listed). So a day-one Text "Engr" is never stranded.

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
  The client sends the version it last read for that cell (the table row's, else the detail panel's
  own read, so a hidden column edits cleanly) and tells the 409 answers apart by `error`
  (`conflict` / `column_archived` / `not_in_view`), never by the error class.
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
- Round 3 (people-directory Q12, internal-columns open question 3): **recommended default = ship
  phase 1 and phase 2 together** as one PR of the stacked `release/next3` to `main`. Under it the
  phase-1-alone stop-gaps are not built: the Text -> Person conversion (people-directory Task 5b),
  the INC 3 log's Text-"Engr" override and disagreement rules (internal-columns 8b) and the "A
  Person type is coming" help line. Shipping phase 1 alone keeps all three (their price). The user
  decides before people-directory Task 5 starts.

### Phase 2 — Person column and people directory
The data model is the people-directory plan's (`docs/superpowers/plans/2026-12-05-people-directory.md`,
binding; the `project_people` table of earlier drafts does not exist). Hardening round 2:
- Tables: `directory_people` (one row per person in a project's directory, kinds `member |
  outside_person | company`; members linked by `member_user_key`, their name/initials stay in
  `project_members`), `directory_initials` (initials reserved forever, PK `(project_id,
  initials)`), `firm_people` (firm-level "left the company", keyed by email; not in git).
- Status: `active | inactive | former`, derived from `directory_people.inactive_at` and
  `firm_people.left_at` (`former` wins). People are never deleted.
- A Person value is an ordered list of `directory_people.id`s (12-hex; first = lead; people-directory
  round 2, Q9 there: the logs name two or more people in about half of all Engr cells, e.g.
  "AG, AZ", "AM, HDR"), never initials text; Person columns are project scope only. Picker lists active people; PM/Admin get "Show inactive / former"
  (audited when used); readable with `view`.
- This is the "Engr" column: a project-scope Person column holding the RFI's team (one team per RFI,
  shared by every view).

### Phase 3 — Import from the Excel logs (outline)
- Upload a log, pick sheet + header row, map each log column to an internal column (or new), preview:
  matched / unmatched RFI numbers / conflicting values. RFI numbers keep leading zeros (read cells as
  text; known bug in the assignment prototype). Never overwrite a value already edited in the app.
  Unknown initials write **no** Person value (a Person value is always a directory id): the dry-run
  report lists them with "Add as outside person" / "Map to <person>" actions, and the source text
  stays in the report and the import audit. Dry run first; every skipped row listed. Own plan, right
  after the people directory, with a per-log cutover (import, then that Excel log goes read-only).

### Phase 4 — INC 3 log export mapping (moved into phase 1 by hardening round 1; Engr owned by people-directory Task 9)
- Per view: map its internal columns onto the INC 3 log's team columns ("Hot RFIs", "Detail Ref",
  "Critical enough…", "version", "Addl Notes", "Drawing / Spec Impact", "Engr"), which are blank today.
- "Engr" rule (fixed now): the mapped Person column first (exported as initials), else the
  response-tag initials ("[JB w/ ...]"); when both exist and differ, the assigned person wins and the
  row's note plus the export warning name the disagreement, never silently. Hardening round 2: phase 1
  (internal-columns Task 8b) already applies this rule to a **Text** "Engr" NYA column (the stop-gap);
  the people-directory plan's Task 9 extends the same mapping to a Person column (initials from the
  directory, inactive / former people still exported).

## Constraints
- Migration expand-only (lint after 16); number **18**, fixed (17 = small-batch's audit-log
  trigger, 19 = people directory; the store task waits until 17 is on `main`); update the
  migration-list tests in the same commit (rule 1).
- Hot files (`db.py`, `pg_store.py`, `store.py`, `fakes.py`, `test_store_contract.py`) touched by one
  task at a time (rule 2). Fake store: list the new write methods in `_GENERATION_NEUTRAL`.
- No latency regression (speed tests with real-size data, rule 8; medians of 40, `-m timing`
  only): overlay on the All group (6.5k RFIs, 6 columns) ≤ 25 ms without notes, ≤ 80 ms with
  2 kB notes on every row; the 150-row "With NYA now" group ≤ 5 ms; plus an end-to-end rows-route
  check of total time and response bytes. Views without internal columns: zero extra reads.
- Deploy only switched-on, complete work (no dormant pushes); since it is opt-in per view (no column
  exists until someone creates one), phase 1 can ship whole.

## Refinements 2026-12-05 (plan hardening; code re-read)
These replace the matching text above where they differ; detail in the plan's "Refinements".
- Migration **18** (17 = audit-log trigger). No `(project_id, view_id, column_id)` index: the
  primary key serves every read. `internal_values` gains `updated_by_name` (display name at write
  time) so "Changed by <name>" needs no lookup.
- `nya:` keys are removed from `fields` before the view group cache key, so listing internal
  columns never changes or splits `GROUP_CACHE` / `ROW_MEMOS` / the pre-warm keys.
- The RFI detail route gets **no** `view` parameter. (Hardening round 0:) the detail panel reads
  the open view's NYA fields with `GET /views/{view}/internal-values?rfiId=` on open (one PK
  read; pending table edits win); rows requests carry only enabled `nya:` keys and a
  version-only `_internal` map (`{key: version}`), so the All group's size stays bounded. An RFI
  opened from Find RFI outside the view shows no NYA fields (with a sentence saying why).
- Creating a column may add it to a view in the same transaction (`addTo {viewId, version}`).
- View delete / made private / foreign `nya:` keys are refused inside the store transaction.
  "Save as" (`fromViewId`) drops the source view's own columns and names them in the answer
  (toast); a plain save listing another view's column is refused (400 `foreign_internal_column`).
- A value write whose value already equals the stored one succeeds without a new version (lost
  response retry); reads include cleared values' versions (tombstones).
- Value writes need the RFI in the view's All group and not ignored (void, draft, private);
  checked just before the write without locking the RFI row (a value written as the RFI leaves
  the view is kept, harmless).
- Table editing uses AG Grid `readOnlyEdit` + `cellEditRequest`; pending/failed edits are kept
  outside the rows so reloads never drop them. **(call, open question)** a single click on an
  editable NYA cell selects it instead of opening the RFI panel (double-click / Enter / F2 edit).
- The legacy-config mirror never carries `nya:` keys; `conditions_cli mode legacy` warns that NYA
  columns will be hidden (values kept).
- Every cell edit is audited with full before/after (Notes included); accepted size cost.

## Hardening round 0 (2026-12-05)
Replaces the matching text above where they differ; detail and tests in the plan's "Hardening log".
- View identity: a view-scope column records its view's `created_at` (`view_created_at`); a view
  recreated under the same id (starter `inc-N`, `migrate-legacy --replace`) does not own the old
  column, and restore answers `view_missing`. `migrate-legacy --replace` refuses before writing
  when a legacy view owns non-archived columns.
- Who: every response names people by display name only (stored at write time), else "A
  teammate"; never an email, oid or `oid|upn`. Audit of a value written through a private view
  carries no view name.
- Rights on a column whose view is gone (deleted or recreated): `edit_settings`.
- Reading a whole column's values (archived export) is audited (`internal_values_read`).
- `views/refresh` reports `internalChangedAt` (round 3: `internalStamp`); open tabs reload silently when teammates edited.
- Values are re-validated inside the write transaction; a same-value retry succeeds also on the
  first write.
- Table: Yes/No is a three-value select (blank / Yes / No) shown as text, not a checkbox (a
  checkbox toggles on one click and can't show blank); Notes and Text cells are clamped (3 / 2
  lines); NYA dates show `MM/DD/YYYY` and export as Excel dates; editable NYA cells are tinted
  with a pencil and a help line ("Double-click or press Enter on an NYA cell to edit it").
- Conflicts keep the user's typed value ("Your change wasn't saved": Keep theirs / Use mine /
  Copy my text); failed saves raise a toast with Retry and a persistent "N changes not saved"
  chip; open editors commit when focus leaves the grid.
- "New NYA column" only shows when the user may create at least one scope on this view
  ("A PM can add NYA columns to this view." otherwise); archived keys can be taken off a view.

## Hardening round 1 (2026-12-05)
Replaces the matching text above where they differ; detail and tests in the plan's "Hardening
log (round 1)".
- Data: `internal_columns.item_kind` (default and only allowed value `'rfi'`, like `views`);
  `internal_values` is keyed `(project_id, column_id, item_id)`: no `view_id` (the column row
  says which view owns it; the `''` storage view id above is dropped).
- `unregister_existing` refuses while the project has non-archived NYA columns; a non-archived
  column whose view is gone by any other path is listed for PM/Admin as "View deleted, not
  archived" (archivable, then exportable). `set_platform_project` unchanged.
- Decision answers and the stale-decision 409 carry NYA values as plain JSON values.
- Header filter and sort of NYA columns use the shown text / option order, never stored ids.
- Reuse: "Add from another view" copies column definitions (name, type, options; no values)
  into a view; Save as offers "Copy this view's NYA columns (empty)", on by default.
- "Export for INC 3 log" fills the team columns ("Hot RFIs", "Detail Ref", "Critical
  enough... (Y/N)", "version", "Addl Notes", "Drawing / Spec Impact") from the view's NYA
  columns with the same (folded) name; ambiguous -> blank and named. This replaces the
  "Phase 4" outline for those columns; "Engr" follows with the Person column.
- Phase 3 (Excel-log import) is its own plan after people-directory; until then NYA columns
  are used for new RFIs and the Excel logs keep their history.
- Delivery: built on the integration branch `release/next3`; PRs to `main` in master order are
  user steps.

## Hardening round 2 (2026-12-05)
Replaces the matching text above where they differ; detail and tests in the plan's "Hardening
log (round 2)".
- **One row per RFI, not per round (decision).** The Excel logs have one row per round (an RFI
  that comes back to NYA gets another row with its own Rec'd / Returned and Engr; 93 RFI
  numbers of the INC 3 log appear 2-4 times). Phase 1 keeps one row per RFI: NYA column values
  belong to the RFI across every round (a returned RFI keeps its values; the team edits them
  for the new round), stated in the release note. "Received by NYA" stays the first receipt;
  the INC 3 log export has "RFI Rec'd" / "Returned" from the first round and "Response" /
  "Engr" from NYA's latest response, so it counts NYA's responses per RFI (`nya_rounds`) and
  lists / notes every RFI answered more than once (header note, row note, toast); a round still
  open without a second NYA answer is not counted yet (said in the note).
  Later: one export row per round and a "Rounds" detail in the panel, from the stored activity
  log. The Excel-log import plan must handle duplicate RFI numbers: take the latest round per
  field and list the other rounds in its dry-run report; it never picks a row silently.
- **Team-or-server columns.** "INFO/NMA/ACD/RFI" and "Engr" in the INC 3 log export take the
  view's same-named NYA column value when non-blank (no "suggested" mark); blank keeps the
  server's value and mark. Engr disagreements are named.
- **Log preset.** "Add the INC 3 log's team columns" (Table columns, same rights as a
  view-scope column) creates in one view write the log's columns with exact names and types:
  Hot RFIs, Detail Ref, version, Drawing / Spec Impact, Status of NMA/ ACD = Text (their log
  values are free text: "Glen", "Y", "L1S"; "Drawing", "written NMA"); Critical enough... =
  Yes/No (exported Y/N); Addl Notes = Notes; INFO/NMA/ACD/RFI = Choice (INFO, NMA, ACD, RFI);
  NYA status = Choice (the log legend's review states). The preset is data in one backend
  module, identical for every project (superseded by round 3: per-project log layouts). Hot
  RFIs is **Text**, not Yes/No (the earlier example).
- `internalChangedAt` is also on a rows response that carries `nya:` keys (read before the
  values); the frontend reloads at most once when a stamp is missing.

## Hardening round 2 (people-directory, 2026-12-05)
- Person values are ordered lists (first = lead); the INC 3 log export writes the log's own form
  ("AG, AZ"); team cells are split on import / conversion and matched only when every part
  resolves (`people_directory.match_person_cell`), else the whole cell is listed unmatched.
- Text -> Person conversion takes **every** same-name Text column (one per INC view) together into
  one project-scope Person column (people-directory Task 5b; RFIs whose views hold different teams
  are listed, never auto-picked).
- INC 3 log "Engr": phase 1's same-named-column rule (Text "Engr", 8b) extends to the Person column
  in people-directory Task 9 (initials of the team in order; a Person and a Text "Engr" cannot both
  be live, `name_conflict`).
- A per-person "Engr" tally (Total / Overdue, Unassigned) ships with the Person column
  (people-directory Task 9b), replacing the log's header tally.
- Rounds: as in "Hardening round 2" above (values belong to the RFI across rounds); the Engr team
  follows the same rule.

## Hardening round 3 (2026-12-05)
Replaces the matching text above where they differ; detail and tests in the plan's "Hardening
log (round 3)".
- **Teammates' edits, commit-order safe.** `internalChangedAt` (max of `updated_at`) is
  replaced by `internalStamp`, an opaque fingerprint (row count + sum of `xmin` over the
  project's `internal_values` and `internal_columns`, the same technique as `view_generation`).
  A write that commits late with an older timestamp still changes it; tabs reload when the
  stamp **differs**. Migration 18 has no `(project_id, updated_at)` index.
- **Back with NYA.** One row per RFI stays, but a returned RFI is never hidden behind last
  round's values: an RFI in "With NYA now" whose latest entry into it (`became_candidate_at`,
  after the first sync) is after NYA's latest response is marked "Back with NYA" (pill on the
  RFI number, toolbar filter, a "Back with NYA since" column, a note in the INC 3 log export),
  and each NYA value set before that return says "Earlier round" until it is edited. Values
  are never changed automatically. Limit: an RFI already back when the project was first
  synced is not marked.
- **Log layouts per project.** The INC 3 log format (UCSF's; its headers name the steel
  fabricator) is one entry of a layout catalogue in one backend module (`log_layouts.py`:
  headers, team and team-or-server columns with types, preset extras, the name match and the
  override rule). A project offers "Export for <layout>" and "Add the <layout>'s columns" only
  for layouts it has turned on (config `log_layouts`; Project setup -> Log formats). Existing
  projects keep the INC 3 log (absent setting = INC 3 log, so the live export does not
  disappear); new projects start with none. The frontend gets headers, team lists and the
  per-view mapping from the server; it keeps no copy except a deploy-skew fallback for one
  release. This replaces round 2's "identical for every project" preset.

## Left to the builder
Exact UI layout of the panel section and editors (within the design skills), component split, slug
generation, AG Grid editor wiring, query shapes, test names, task order within the constraints above.
