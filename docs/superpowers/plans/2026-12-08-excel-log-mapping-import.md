Status: draft; the user's 2026-12-09 answers (docs/TODO.md) are folded in; awaits review. One prerequisite
question stays open ("Engineer assigned", below).

# Excel log mapping import (ask, map, preview, one informed backfill)

Date: 2026-12-08, answers 2026-12-09. Status: plan, not started. Source: user, 2026-12-08 / 2026-12-09.

## Goal

When someone attaches an Excel CA log (e.g. UCSF's INC 3 RFI & Submittal log), the app **asks what to
do with it**, never imports blindly:

1. read the sheet(s), detect the header row and columns;
2. the user picks **which Excel columns to import**; per picked column: map it to an existing app
   column (an NYA column is written; an ACC field is never written, only used to match rows or
   compare), or, when the app lacks it, **say what it is called in the app and its value type** (text,
   notes, date, choice with options taken from the data, yes/no, number, person) and a new NYA column
   is created; columns not picked are ignored;
3. match Excel rows to app items (RFI number; submittal number + revision); unmatched rows listed;
4. preview per column: values to write, conflicts with values already in the app (**app wins** unless
   the user flips it per column or per cell), values that can't be read for the type (e.g. initials not
   in the project's people for a Person column);
5. informed backfill: audited, undoable (previous values stored); **every cell with an issue is
   flagged for manual correction** (listed, left empty or unchanged, never guessed).

The Excel file is a snapshot: never a source of truth, never linked, never re-read later; nothing in
the app reads an Excel file at run time. A newer file is a new import with its own preview; the same
file twice writes nothing. An Excel log is a snapshot / backfill, never the source of truth. **Never
delete data to fix a bad import**: undo it (per-cell compare-and-set) or correct cells by hand.
Out of scope: writing to ACC, importing ACC field values.

**Re-import** (answer 1): a newer file of the same log replaces by default **only cells still exactly
as the last import left them** (same value and version as that import wrote). Cells changed in the app
since then keep the app's value and are listed as conflicts ("changed in the app since the last
import"); the user may still pick "Use Excel value" per cell.

## Who

PM and Admin only (`edit_settings`) for the whole flow, **also for imports that only fill existing
columns** (answer 3); Staff never run an import. Assigning inactive / former people in a Person column
also needs `manage_members` (today's `allowInactive` rule). Others never see the section.

## User flow (screens, words)

Entry: Project setup -> new section "Excel logs" -> **"Import from an Excel log..."**. A side-sheet
wizard; the draft is kept server-side, so a reload does not lose it.

1. **File**: upload -> "Which sheet?" (one sheet per import; RFIs and Submittals sheets are two
   imports) -> "Header row" (detected: the row with the most cells matching known headers / aliases,
   editable) -> "These rows are: RFIs | Submittals" (guessed from headers such as `Submittal No.`).
2. **Columns**: "Which columns do you want to import?" One line per Excel column: checkbox, header, 3
   sample values. For each ticked column: "Map to <column>" (an existing NYA column), or, when the app
   has no such column, "New column": "Called in the app" (name, defaults to the Excel header) and
   "Value type" (detected, editable). New columns are project NYA columns (every view); no "pick a
   view" step. Suggestions by folded name and `log_layouts.HEADER_ALIASES` (Engr -> "Engineer
   assigned": a suggestion only, see the open question). ACC columns (RFI #, Title, Status...) offer
   only "Use to match" / "Compare only". Choice: options listed from the data (distinct values,
   editable, max 100).
3. **Rows**: "Match by <column>". Counts: matched; not in the app (listed with `snapshot_cli
   reconcile-log` reasons: not in ACC, void / private, NYA not a party, revision not read); duplicates
   in the file (listed; first row wins unless the user picks).
4. **Preview** per column: "Fills N empty cells", "Same value: N", "Replaces N cells still as the
   last import left them" (re-import), "Conflicts: N (app value kept)" (table: item, app value, Excel
   value, "Use Excel value" toggle), "Needs a fix: N" ("LJ: no one with these initials on this
   project", "13/45/2024: not a date"), "Being edited: N" (locked cells, skipped). Person columns get
   "Add person..." (people dialog, then the preview refreshes). Column switch "Excel wins for this
   column" (confirms the count).
5. **Confirm**: "Write 412 values in 3 columns (2 new). 17 cells need a fix. You can undo this." ->
   toast with "Undo import". "Import history": who, when, file name, sheet, counts, "Undo" while
   undoable.
6. **Needs a fix**: every cell with an issue (can't read, conflict kept, locked, unmatched row) stays
   flagged after the import: "Import history" -> the import -> "Needs a fix" list (item, column, Excel
   value, reason, "Open" jumps to the cell). Fixing the cell by hand clears its flag; nothing is
   written for it automatically.

Words: "import", "fill", "keep the app's value"; never "sync" (Excel is not a source). Names, never ids.

## Data model (migration 29, expand only)

Migration 28 is taken (delete project, 2.2.0); 29 is the next free number on `main` (2026-12-09).
Recheck `backend/db.py` before building and take the next free one if it moved.


- `log_imports`: id, project_id, kind (`rfi|submittal`), status (`draft|applied|undone`), origin
  (`file|adopted`), file_name, file_sha256, sheet, header_row, mapping jsonb, counts jsonb, version,
  created/applied/undone by + at.
- `log_import_rows`: import_id, row_no, item_key (null = unmatched), cells jsonb. Preview and apply
  read the same parsed snapshot; rows are deleted on apply, discard or after 7 days (the file itself
  is never stored).
- `log_import_writes` (the undo record, also the "as the last import left it" record for
  re-imports): import_id, column_id, item_key, prev_value jsonb, prev_version, new_value jsonb,
  new_version.
- `log_import_issues` (the "needs a fix" flags): import_id, column_id, item_key (null = unmatched
  row), row_no, excel_value, reason (`unreadable|conflict_kept|locked|unmatched|duplicate`),
  resolved_at / by (set when the cell is later written by hand or the user dismisses it). Kept with
  the import, never deleted.
- `internal_values` unchanged. Writes take the cell-PUT path (version bump, lock check, `pg_notify`),
  are overlay only (new tables are not view inputs, not in `view_generation`), and kick no pre-warm.
- Audit: `log_import_applied` (counts, column ids, import id), `log_import_undone`,
  `internal_column_created` with origin `{import: id}`; no per-cell `internal_value_set` rows (the
  writes table is the per-cell record; capped lists in the summary like `person_convert`). Labels in
  `admin_portal.py`.

Undo: compare-and-set per cell, restoring `prev_value` only where the cell is still at `new_version`;
cells changed since are listed "changed after the import, kept". Columns the import created are
archived (never deleted) when every cell was undone and nobody else wrote one.

## API (`backend/app_log_import.py`, `edit_settings` = PM / Admin, `/api/projects/{pid}/log-imports`)

- `POST /` raw xlsx body (10 MB cap while streaming, like `/firm/people/import-csv`), `?sheet=` ->
  draft: sheets, header guess, columns with samples, types, suggestions.
- `PATCH /{id}` (version): header row, kind, mapping (per picked column: `{map: <column id>}` or
  `{new: {name, type, options?}}`; columns left out are ignored) -> rows step + preview summary.
  New-column names / types checked by `internal_columns` rules (409 `duplicate_name`).
- `GET /{id}/preview?column=&page=`: paged conflict / unreadable / unmatched lists.
- `POST /{id}/apply` `{version, previewHash, overrides}` (hash like `person_convert.values_hash`;
  changed data -> 409 `preview_changed`).
- `POST /{id}/undo`; `GET /` history; `DELETE /{id}` discard a draft.
- `GET /{id}/issues?page=` (the "needs a fix" list, names only); `POST /{id}/issues/{issueId}/dismiss`.
- Limits: 20,000 rows, 200 columns, text per `internal_columns` limits (too long = can't read).

## Tasks (files, tests)

1. `backend/log_import_read.py` (pure): openpyxl read-only workbook -> rows (reuse
   `import_acc_export.py` reading and size limits), header detection, type detection, item keys
   (RFI number matching from `rfi_rules`; submittal "No." + revision via `submittal_revisions`, "1
   (reopened)" folds to 1 as in `reconcile-log`). Tests `tests/test_log_import_read.py` (synthetic
   fixtures shaped like `backups/excel-samples`, no real data in git).
2. `backend/log_import_plan.py` (pure): mapping validation (`internal_columns` names / types), parse per
   type (Person via `people_directory.match_person_cell`; choice options; yes/no words; Excel serial and
   text dates; numbers), plan = fills / same / replace-as-last-import / conflicts / unreadable /
   locked, issues list, hash. Tests `tests/test_log_import_plan.py`: picked vs ignored columns, new
   column name / type validation, re-import default (cell untouched since the last import -> replaced;
   changed in the app -> conflict, app kept), every unreadable / conflict / locked / unmatched cell
   flagged, nothing guessed.
3. Migration 29 + store (`db.py`, `store.py`, `pg_store.py`, `tests/fakes.py`,
   `tests/test_store_contract.py`: add 29 to the migration-list asserts, today
   `[*range(1, 21), 22, ..., 28]`, in the same commit): drafts, rows, issues, apply in one transaction
   (lock order as `person_convert`: project row, then columns by id), undo CAS. Hot files: one agent,
   first.
4. `backend/app_log_import.py` + audit labels; `tests/test_app_log_import.py` (Staff 403 on every
   route, also a fill-only import; PM / Admin allowed; issues list and dismiss).
5. Frontend: `components/setup/ExcelLogsSection.jsx`, `components/logImport/ImportWizard.jsx` + step
   components (column picker with "Called in the app" / "Value type", preview, "Needs a fix" list),
   `lib/logImport.js` (words); vitest. Impeccable + taste skills.
6. `backend/log_import_cli.py`: `list`, `preview`, `apply`, `undo`, `issues` (dry run by
   default, `--confirm --by <upn>`).
7. Runbook `docs/runbooks/excel-log-import.md`, CLAUDE.md paragraph, `backend/VERSION` minor bump.
   Review tier: feature (one Codex + one Claude review).

## Prerequisite question (open, do not build past it): Engr vs "Engineer assigned"

User, 2026-12-09: "There is some resolution needed between Engr and Engineer assigned", and the
project Person column **"Engineer assigned" is empty right now** in the live app. The earlier idea
(adopt the 12-07 fill as an import, `log_import_cli adopt-earlier`) was not approved as asked.

Before the mapping suggestion Engr -> "Engineer assigned" is built:
1. Find out why "Engineer assigned" is empty: a **read-only** live check (audit + values), **only with
   the user's OK first**.
2. Decide with the user how Engr (Excel logs and the old same-name Text columns) and the
   "Engineer assigned" Person column are reconciled: through this import's mapping (map Engr onto the
   Person column, initials matched against the project's people, the rest flagged "needs a fix"),
   **never by deleting data** (old Text columns stay archived with their values).

Until then `adopt-earlier` stays out of task 6.

## Risks

- Wrong matching (numbers like "05323.2"): reuse the reconcile-log matcher; nothing writes before
  confirm; unmatched rows listed.
- Big writes while people edit: locked cells skipped and listed; one notify per column batch.
- Ambiguous initials (two "JS"): can't read, never guessed.
- Messy Excel types: per-type parsing with a can't-read list, never silent coercion.
- Undo after later edits: per-cell CAS, listed.
- A bad import: undo it or fix cells by hand; never delete data to fix it.
- Hot files: task 3 alone, before tasks 4-6 run in parallel.

## Answers (2026-12-09)

1. Re-import: by default replace only cells still exactly as the last import left them; app edits win
   (listed as conflicts).
2. A column the app lacks: the mapping step asks which columns to import, what each is called in the
   app and its value type, then imports the values; every cell with an issue is flagged for manual
   correction (no "pick a view").
3. Fill-only imports: PM and Admin only.

Open: the Engr / "Engineer assigned" prerequisite above.
