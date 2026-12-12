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
  `internal_values_autofill_updated` for updates; the sync's audit `run` carries its
  `runId`). Nothing moves the view caches.
- Cells a pass could not write (someone editing: `locked`) are kept per column in config
  `autofill_pass.retry` (at most 5,000) and tried again by the next passes, even when their
  RFI did not change. ACC files a Files cell can't hold (a control character in the name) are
  left out (one WARNING per column with the count). A column whose write was refused as a whole
  logs a WARNING, adds the sync warning "auto-filled NYA columns: N column(s) refused a value"
  and is read whole again by the next pass.
- A person's Files write may add only files of the row's RFI that the app has stored (the
  picker's listing stores them); anything else answers 400 `unknown_file`. Files already in
  the cell stay when ACC no longer lists them.

## Rollout (UCSF, project `b473ef72-b524-429c-bb7e-a657af7433ea`)

Run every CLI from a worktree of the deployed `main` (never a branch whose migrations live
lacks), against live only on purpose: `ENV_FILE=.env.production PG_ALLOW_REMOTE=1`. The log
copy is git-ignored (`backups/INC3-log-2026-12-11.xlsx`).

1. **Deploy 2.16.0** (migration 32 runs at startup; expand only). Check `/api/health`.
2. **SSK# becomes a Files column.** Project setup -> NYA columns: archive the empty Text column
   "SSK#" (values kept; it holds none), then create a project Files column "SSK#" with
   "Fill automatically: ACC attachments whose name contains SSK". The whole-column pass runs in
   the background under the sync lock (waits up to 5 min); the audit log shows the bulk fill.
3. **Dry run of the log import** (writes nothing), one run for every mapped column
   (`docs/mappings/inc3-log-backfill-19361.json`; the INC 3 columns are found in the view
   named "INC 3", the rest at project scope):

   ```bash
   ENV_FILE=.env.production PG_ALLOW_REMOTE=1 python -m backend.log_text_import_cli \
     --project <id> --xlsx backups/INC3-log-2026-12-11.xlsx \
     --mapping docs/mappings/inc3-log-backfill-19361.json --create-column > backups/import-dry.json
   ```

   Per column: `wouldWrite`, `alreadySame`, `alreadyDifferent` (never written), `unparseable`
   (cleaning refused: listed, never written), `skipped` (Detail Ref 1509.2, 4739),
   `notesAsWritten` (Drawing / Spec Impact notes written as typed), `notFound` /
   `voidDraftPrivateOrDeleted`, round lists. "Critical enough to merit R&R" says
   `would create`. Exit 1 = something listed: review it, it is not an error by itself.
4. **The user OKs the dry run** (send the counts and lists, RFI numbers only).
5. **Confirm** (creates the R&R yes/no column, audited, then fills empty cells only as the
   operator; one `log_text_import` audit):

   ```bash
   ENV_FILE=.env.production PG_ALLOW_REMOTE=1 python -m backend.log_text_import_cli \
     --project <id> --xlsx backups/INC3-log-2026-12-11.xlsx \
     --mapping docs/mappings/inc3-log-backfill-19361.json --create-column \
     --confirm --by <upn> > backups/import-confirm.json
   ```

   Re-running is safe (empty cells only); `locked` cells (someone editing) are listed: run
   again later.
6. **Turn on the "Reference detail" rule** (Edit column -> Fill automatically: Detail
   references). It fills cells the log left empty; imported cells are person-written, so new
   finds show as "+N" suggestions (Add / dismiss in the cell or the detail panel).
7. **SSK# check report** (read only):

   ```bash
   ENV_FILE=.env.production PG_ALLOW_REMOTE=1 python -m backend.log_text_import_cli \
     --project <id> --xlsx backups/INC3-log-2026-12-11.xlsx --ssk-check > backups/ssk-check.json
   ```

   Per RFI number: `match`, `differ` (only in log / only in ACC), `onlyInLog`, `onlyInAcc`.
   Hand the lists to the team; nothing is written.

INC 3 log export: "Detail Ref" reads the "Reference detail" column; "SSK#" comes from the
view's Files column when it has one (even blank), else from the attachment names as before.

## Rollback

- Turn the rule off (dialog, or PATCH `autofill: null`): no more fills or hints; values stay.
- Values written by Auto-fill are ordinary cell values; clear them by hand if unwanted.
- The migration needs no rollback (additive); an older build ignores the new column / table.
- **Before deploying an older build (2.15.0 or earlier), archive every Files column** (Project
  setup -> NYA columns; values kept) and restore them after 2.16.0 is back. Checked against
  v2.15.0: its `internal_columns.TYPES` lacks `files`, but nothing refuses to list one: the
  overlay passes the stored list through, so the table, the detail panel and the Excel export
  show "[object Object]" (the frontend's `displayInternal` falls back to `String(value)`), the
  setup page calls the type "Unknown", and every edit of such a cell is refused (400: its
  `validate_value` ends in `bad_person`). Nothing crashes, but the cells read as garbage.
- On an older build, don't change a column with a rule to Notes (that build doesn't know
  rules and allows it; 2.16.0 then holds a Notes column with a Text rule): turn the rule off
  first.
