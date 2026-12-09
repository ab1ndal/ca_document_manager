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

It prints the database host first, then progress per batch of 200 on stderr, then the JSON
report with `written`, `locked` (cells someone was editing: skipped) and `conflictsAtWrite`
(cells filled by someone between the plan and the write). Each cell goes through the normal NYA
cell write (compare-and-set, live update to open tables, `internal_value_set` audit), and one
`engr_backfill` audit row records the run.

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
