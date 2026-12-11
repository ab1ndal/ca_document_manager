# Auto-filled NYA columns (Reference detail, Files)

Spec `docs/superpowers/specs/2026-12-11-autofill-columns-design.md`, plan
`docs/superpowers/plans/2026-12-11-autofill-columns.md`. Migration 32 (additive:
`internal_columns.autofill`, the `files` type, table `internal_autofill_dismissed`).

## What it does

- A project-scope RFI NYA column can carry a rule (Project setup or Edit column ->
  "Fill automatically"):
  - Text column + "Detail references": "3/S-501"-style references from the title, question,
    submitted responses and the official response of the row's review round.
  - Files column + "ACC attachments whose name contains ...": the RFI's ACC files whose name
    contains the text (case folded), per review round by response.
- The fill pass runs after every RFI sync (changed RFIs only) and once over the whole column
  after a rule is saved. It fills empty cells, updates cells it wrote itself, never refills a
  cell someone cleared and never changes a cell a person wrote: those get a "+N" hint in the
  cell instead (dismissable through `POST .../views/{v}/internal-values/dismiss`).
- Writes are written by "Auto-fill" (audit `internal_values_bulk_set` for fills,
  `internal_values_autofill_updated` for updates). Nothing moves the view caches.

## Rollout (per project)

1. Deploy (migration 32 runs at startup; expand only).
2. **Excel import first**, so the log's hand-typed values are person values the rule never
   overwrites:

   ```bash
   python -m backend.log_text_import_cli --project <id> --xlsx <log.xlsx>            # dry run
   python -m backend.log_text_import_cli --project <id> --xlsx <log.xlsx> --confirm --by <upn>
   ```

   Defaults: sheet `RFIs`, header "Detail Ref", column "Reference detail" (a project-scope
   Text column; create it first if missing). Review the dry run: `conflictsStored` (a
   different value already stored), `tooLong`, `numberMatchesSeveralRfis` and the round lists
   are never written; exit 1 = something listed. Re-running is safe (empty cells only).
   With the import's `--by` the cells count as written by that person.
3. **Then turn the rule on** for "Reference detail" (Detail references) and, if wanted, a Files
   column (e.g. "SSK#", contains "SSK"). The whole-column pass runs in the background under
   the project's sync lock (waits up to 5 min); check the audit log for the bulk fill.
4. INC 3 log export: "Detail Ref" reads the "Reference detail" column. "SSK#" comes from the
   view's Files column when it has one (even blank), else from the attachment names as before.

## Rollback

- Turn the rule off (dialog, or PATCH `autofill: null`): no more fills or hints; values stay.
- Values written by Auto-fill are ordinary cell values; clear them by hand if unwanted.
- The migration needs no rollback (additive); an older build ignores the new column / table.
  An older build shows a `files` column's values as unknown; don't create Files columns
  before the deploy is final.
