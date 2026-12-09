Status: draft; update for the user's 2026-12-09 answers in docs/TODO.md (mapping step, re-import default, PM/Admin only) and renumber its migration past 28.

# Excel log mapping import (ask, map, preview, one informed backfill)

Date: 2026-12-08. Status: plan, not started. Source: user, 2026-12-08.

## Goal

When someone attaches an Excel CA log (e.g. UCSF's INC 3 RFI & Submittal log), the app **asks what to
do with it**, never imports blindly:

1. read the sheet(s), detect the header row and columns;
2. per Excel column the user decides: map to an existing app column (an NYA column is written; an ACC
   field is never written, only used to match rows or compare), create a new NYA column (name + type:
   text, notes, date, choice with options taken from the data, yes/no, number, person), or ignore;
3. match Excel rows to app items (RFI number; submittal number + revision); unmatched rows listed;
4. preview per column: values to write, conflicts with values already in the app (**app wins** unless
   the user flips it per column or per cell), values that can't be read for the type (e.g. initials not
   in the project's people for a Person column);
5. one-time informed backfill: audited, undoable (previous values stored).

The Excel file is a snapshot: never a source of truth, never linked, never re-read later; nothing in
the app reads an Excel file at run time. A newer file is a new import with its own preview; the same
file twice writes nothing. Out of scope: writing to ACC, importing ACC field values.

## Who

`edit_settings` (Admin, PM) for the whole flow (it can create project NYA columns and writes many
cells). Assigning inactive / former people in a Person column also needs `manage_members` (today's
`allowInactive` rule). Others never see the section.

## User flow (screens, words)

Entry: Project setup -> new section "Excel logs" -> **"Import from an Excel log..."**. A side-sheet
wizard; the draft is kept server-side, so a reload does not lose it.

1. **File**: upload -> "Which sheet?" (one sheet per import; RFIs and Submittals sheets are two
   imports) -> "Header row" (detected: the row with the most cells matching known headers / aliases,
   editable) -> "These rows are: RFIs | Submittals" (guessed from headers such as `Submittal No.`).
2. **Columns**: one line per Excel column: header, 3 sample values, detected type, and "Map to
   <column>" / "New NYA column" (name, type, scope: this view | every view) / "Ignore". Suggestions by
   folded name and `log_layouts.HEADER_ALIASES` (Engr -> "Engineer assigned"). ACC columns (RFI #,
   Title, Status...) offer only "Use to match" / "Compare only". Choice: options listed from the data
   (distinct values, editable, max 100).
3. **Rows**: "Match by <column>". Counts: matched; not in the app (listed with `snapshot_cli
   reconcile-log` reasons: not in ACC, void / private, NYA not a party, revision not read); duplicates
   in the file (listed; first row wins unless the user picks).
4. **Preview** per column: "Fills N empty cells", "Same value: N", "Conflicts: N (app value kept)"
   (table: item, app value, Excel value, "Use Excel value" toggle), "Can't read: N" ("LJ: no one with
   these initials on this project", "13/45/2024: not a date"), "Being edited: N" (locked cells,
   skipped). Person columns get "Add person..." (people dialog, then the preview refreshes). Column
   switch "Excel wins for this column" (confirms the count).
5. **Confirm**: "Write 412 values in 3 columns (2 new). You can undo this." -> toast with "Undo
   import". "Import history": who, when, file name, sheet, counts, "Undo" while undoable.

Words: "import", "fill", "keep the app's value"; never "sync" (Excel is not a source). Names, never ids.

## Data model (migration 28, expand only)

- `log_imports`: id, project_id, kind (`rfi|submittal`), status (`draft|applied|undone`), origin
  (`file|adopted`), file_name, file_sha256, sheet, header_row, mapping jsonb, counts jsonb, version,
  created/applied/undone by + at.
- `log_import_rows`: import_id, row_no, item_key (null = unmatched), cells jsonb. Preview and apply
  read the same parsed snapshot; rows are deleted on apply, discard or after 7 days (the file itself
  is never stored).
- `log_import_writes` (the undo record): import_id, column_id, item_key, prev_value jsonb,
  prev_version, new_version.
- `internal_values` unchanged. Writes take the cell-PUT path (version bump, lock check, `pg_notify`),
  are overlay only (new tables are not view inputs, not in `view_generation`), and kick no pre-warm.
- Audit: `log_import_applied` (counts, column ids, import id), `log_import_undone`,
  `internal_column_created` with origin `{import: id}`; no per-cell `internal_value_set` rows (the
  writes table is the per-cell record; capped lists in the summary like `person_convert`). Labels in
  `admin_portal.py`.

Undo: compare-and-set per cell, restoring `prev_value` only where the cell is still at `new_version`;
cells changed since are listed "changed after the import, kept". Columns the import created are
archived (never deleted) when every cell was undone and nobody else wrote one.

## API (`backend/app_log_import.py`, `edit_settings`, `/api/projects/{pid}/log-imports`)

- `POST /` raw xlsx body (10 MB cap while streaming, like `/firm/people/import-csv`), `?sheet=` ->
  draft: sheets, header guess, columns with samples, types, suggestions.
- `PATCH /{id}` (version): header row, kind, mapping -> rows step + preview summary.
- `GET /{id}/preview?column=&page=`: paged conflict / unreadable / unmatched lists.
- `POST /{id}/apply` `{version, previewHash, overrides}` (hash like `person_convert.values_hash`;
  changed data -> 409 `preview_changed`).
- `POST /{id}/undo`; `GET /` history; `DELETE /{id}` discard a draft.
- Limits: 20,000 rows, 200 columns, text per `internal_columns` limits (too long = can't read).

## Tasks (files, tests)

1. `backend/log_import_read.py` (pure): openpyxl read-only workbook -> rows (reuse
   `import_acc_export.py` reading and size limits), header detection, type detection, item keys
   (RFI number matching from `rfi_rules`; submittal "No." + revision via `submittal_revisions`, "1
   (reopened)" folds to 1 as in `reconcile-log`). Tests `tests/test_log_import_read.py` (synthetic
   fixtures shaped like `backups/excel-samples`, no real data in git).
2. `backend/log_import_plan.py` (pure): mapping validation (`internal_columns` names / types), parse per
   type (Person via `people_directory.match_person_cell`; choice options; yes/no words; Excel serial and
   text dates; numbers), plan = fills / same / conflicts / unreadable / locked, hash. Tests
   `tests/test_log_import_plan.py`.
3. Migration 28 + store (`db.py`, `store.py`, `pg_store.py`, `tests/fakes.py`,
   `tests/test_store_contract.py` with `range(1, 29)`): drafts, rows, apply in one transaction (lock
   order as `person_convert`: project row, then columns by id), undo CAS. Hot files: one agent, first.
4. `backend/app_log_import.py` + audit labels; `tests/test_app_log_import.py`.
5. Frontend: `components/setup/ExcelLogsSection.jsx`, `components/logImport/ImportWizard.jsx` + step
   components, `lib/logImport.js` (words); vitest. Impeccable + taste skills.
6. `backend/log_import_cli.py`: `list`, `preview`, `apply`, `undo`, `adopt-earlier` (dry run by
   default, `--confirm --by <upn>`).
7. Runbook `docs/runbooks/excel-log-import.md`, CLAUDE.md paragraph, `backend/VERSION` minor bump.
   Review tier: feature (one Codex + one Claude review).

## UCSF's 12-07 "Engineer assigned" values (review, never delete)

How they got there (to confirm on the live audit, read-only): the project Person column "Engineer
assigned" came from "Convert to Person column" on the same-name Text "Engr" columns
(`internal_column_converted`, per-value `internal_value_set` from `person_convert.value_audits`) and
direct cell writes by the operator on 2026-12-07 (`internal_value_set`, seen 14:00-16:00 PT on the
local copy), filled from the user's EXAMPLE INC 3 log, which is a sample, not the live list. No import
code exists in the repo; `people_cli import` only added the people.

Review through the same flow, no file needed:
1. `log_import_cli adopt-earlier --project <ucsf> --column "Engineer assigned" --since 2026-12-07
   --until 2026-12-08` builds an `adopted` import (status `applied`) whose `log_import_writes` come from
   the audit trail (previous value from the audit, else empty). Values are only read. The dry run
   prints the cells it accounts for and those changed since by someone else.
2. In Import history it shows like any import: per cell "as filled on 12-07" / "changed since by
   <name>". The user keeps it, undoes it (only cells untouched since; the column stays), or imports the
   real live log onto "Engineer assigned" with the preview option "replace only cells still as the
   12-07 fill left them" (app edits made since still win).
Nothing is deleted; every change keeps its audit.

## Risks

- Wrong matching (numbers like "05323.2"): reuse the reconcile-log matcher; nothing writes before
  confirm; unmatched rows listed.
- Big writes while people edit: locked cells skipped and listed; one notify per column batch.
- Ambiguous initials (two "JS"): can't read, never guessed.
- Messy Excel types: per-type parsing with a can't-read list, never silent coercion.
- Undo after later edits: per-cell CAS, listed.
- Audit trail for the adopted 12-07 fill may be incomplete (converted values carry the Text source's
  history only): cells it can't account for are listed, not touched.
- Hot files: task 3 alone, before tasks 4-6 run in parallel.

## Open questions

1. Re-runs: the 12-07 note wanted "newer Excel value wins on cells untouched in the app since the last
   import". This plan defaults to **app wins** plus "replace only cells still as the last import left
   them" per column. Should that option be on by default for a second import of the same log?
2. New columns' default scope: every view (project) or only the view the log belongs to (e.g. INC 3)?
3. May Staff run an import that only fills existing columns, or PM / Admin only?
