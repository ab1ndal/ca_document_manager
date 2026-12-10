# Runbook: backfill "Engineer assigned" from the Excel log

One-time fill of a project's NYA Person column (default "Engineer assigned", project scope, RFIs)
from the "Engr" column of NYA's Excel RFI log ("INC 3 - RFI & Submittal Log ....xlsx", sheet
"RFIs"). Code: `backend/engr_backfill_cli.py`.

## What it does

- Header row: the first of the first 15 rows holding both an RFI number header ("RFI Number",
  "RFI #", "RFI No") and an Engr header ("Engr", "Engineer").
- RFI numbers are matched as `snapshot_cli reconcile-log` does (first token of the cell, leading
  zeros and case ignored: "05323.2" = stored "05323.2"). Void / draft / private / deleted RFIs are
  not written.
- Engr cells are split on `,` `;` `/` (and spaces when nothing else splits them: "SJ YH") and each
  part matched to the project's people by initials (current or reserved), then by full name.
  Case is folded ("cb" -> CB), but "AMa" is "AMA": if no project person has AMA it is unmatched,
  never folded into AM. Order is kept, the first is the lead, at most 8.
- A cell is all-or-nothing: one unmatched or ambiguous part and nothing is written for that RFI.
- Only **empty** cells are written. A different stored value is a conflict; log rows of one RFI
  that resolve to different teams are a conflict. Both are listed, never overwritten.
- Inactive / former people are allowed and listed (`inactivePeopleUsed`), audited
  `inactive_person_assigned` per cell.

## Run it

From the repo root. The dry run first (writes nothing):

```bash
poetry run python -m backend.engr_backfill_cli --project <id> --xlsx "<log>.xlsx"
```

Read the JSON: `counts`, `unmatchedTokens` (initials no project person has, with example RFI
numbers), `conflictsStored`, `conflictsDuplicateRows`, `ambiguous`, `notFound`,
`inactivePeopleUsed`. Fix what should be fixed in the app (add the missing people / initials on
Project setup -> People), then run the dry run again.

Write (the live database only on purpose and with the user's OK; see CLAUDE.md working rule 5):

```bash
ENV_FILE=.env.production PG_ALLOW_REMOTE=1 poetry run python -m backend.engr_backfill_cli \
  --project <id> --xlsx "<log>.xlsx" --confirm --by <your upn>
```

It prints the database host first, then progress on stderr, then the JSON report with `mode`,
`written`, `locked` (cells someone was editing: skipped) and `conflictsAtWrite` (cells filled by
someone between the plan and the write; never overwritten).

Two write modes:

- `--bulk` (the default): 500 cells per `Store.set_internal_values_bulk` call, each call one
  transaction that fills **empty** cells only (a cleared cell counts as empty), skips cells under
  a live cell lock, validates every value as a single save does (a refused batch is retried cell
  by cell so only the refused cells are listed as `failed`), writes one
  `internal_values_bulk_set` audit row (column, count, skipped, locked, inactive people used,
  the run's file / sheet / batch) and sends one live `columns` event so open tables reload once.
  No per-cell `internal_value_set` audit rows or live `cell` events.
- `--per-cell`: the old path, each cell through the normal NYA cell write (compare-and-set, live
  update per cell, `internal_value_set` / `inactive_person_assigned` audits), progress per 200.
  Slow against Azure (about 100 cells a minute); use it only when per-cell audit rows matter.

Either way one `engr_backfill` audit row records the run (with its `mode`), and the JSON report
is printed, also when the run hits an error: in `--bulk` a batch lost to an error (a deadlock, a
dropped connection) lists its RFIs under `failed` with the reason and the next batch runs; the
column archived or gone lists every remaining RFI and stops; in `--per-cell` an unexpected error
stops the run and is named under `stopped`. Earlier batches stay written; re-run to fill the
rest (exit 1). Conflicts found at write time (`conflictsAtWrite`) also exit 1.

Re-running is safe: written cells count as `alreadySame`; only cells still empty are filled.

## Exit codes

- 0: everything planned was written (or nothing to do).
- 1: something is listed: conflicts, unmatched / ambiguous / too many people, an RFI number
  matching several RFIs, locked or failed writes. Not-found RFI numbers alone do not fail.
- 2: missing file, no such sheet, no header row, unknown project or column, `--confirm`
  without `--by`.

## Undo

There is no bulk undo. Each written cell has an `internal_value_set` audit row
(`source: engr_backfill`); clear a wrong cell in the app.

Never commit the workbook or values from it (tests use synthetic data only).
