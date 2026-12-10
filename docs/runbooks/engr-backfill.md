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

## Review rounds (RFIs, `RFI_ROUNDS` on)

A reopened RFI is listed as one row per review round ("4487.1", "4487.1 (reopened)", ...; runbook
`rfi-review-rounds.md`). For an RFI the app lists as several round rows, the backfill writes one
cell per round row instead of one per RFI (round 1 = the bare RFI id, later rounds `<id>~<n>`,
never printed):

- The RFI's log rows are ordered by the log's "RFI Rec'd" date (header "RFI Rec'd", also with a
  curly apostrophe, "Rec'd", "Received"; blank dates last, ties keep sheet order) and log row i
  goes to the RFI's listed round i (rounds NYA took no part in have no row and are skipped).
- Listed, not written (exit 1): more log rows than listed rounds (`moreLogRowsThanRounds`), and a
  log row whose Rec'd date is more than 3 days from its round's Received by NYA (Pacific day;
  `recdFarFromRound`; nothing of that RFI is written). A blank date on either side is not checked.
- Fewer log rows than rounds is fine: the rounds with a row are written, the rest are reported
  (`roundsWithoutLogRow`, not failing).
- One log row for an RFI with several listed rounds: written to the **current** round only while
  round 1 holds no value; otherwise reported under `singleRowMultiRound` (not failing). Earlier
  runs put single-row teams on round 1; they stay there.
- `--late-values`: also lists (`lateValues`, not failing) the round-1 cells whose single log row
  was received at or after round 2's Received: probably a later round's team, for a PM to move by
  hand. The CLI never moves a value.
- RFIs listed as one row (never reopened) work as before: several log rows with different teams
  are `conflictsDuplicateRows` unless `--merge-rounds`.
- `RFI_ROUNDS=0`: exactly the old behaviour (one cell per RFI, `--merge-rounds` included).

```bash
poetry run python -m backend.engr_backfill_cli --project <id> --xlsx "<log>.xlsx" --late-values
```

## Submittals (`--kind submittal`)

The same backfill for the log's "Submittals" sheet, one cell per **submittal revision row**
(the table lists one row per revision; see CLAUDE.md "Submittals: one row per revision").

- Default sheet `Submittals`. Header row: the first of the first 15 rows holding a submittal
  number header ("Submittal No.", "Submittal #", "Submittal Number") and an Engr header; the
  same row must have a version column ("version", "rev", "revision").
- Each (Submittal No., version) pair is matched to a revision row exactly as
  `snapshot_cli reconcile-log --kind submittal` does (same code,
  `log_reconcile.classify_submittal_pairs`): number folded for case and spacing, "1 (reopened)"
  is version 1. Only pairs that are a revision row of the All group are written.
- Pairs that are not are reported under `notListed`, by reconcile-log's reason ("not in ACC",
  "unofficial number", "revision not read yet", "NYA not a party in that revision",
  "void, draft or private"); they do not fail the run. Two classes do fail (exit 1, as in
  reconcile-log, so an Engr value is never dropped quietly), each in its own list:
  `pairsUnexplained` (a revision row NYA took part in that is not in All) and
  `versionUnreadable`. Rows with no number are counted (`counts.noNumber`), not failing.
- Several log rows of one pair (a reopened row too) are its rounds: different teams are listed
  under `conflictsDuplicateRows` unless `--merge-rounds`, as for RFIs. A pair matching
  several submittals (`pairMatchesSeveralRows`) fails.
- Initials matching, `--alias`, empty cells only, `--bulk` / `--per-cell` work as for RFIs; the
  per-cell audit names the row by `itemKind` + `itemNumber`.
- Every label is "03 30 00-12 rev 2"; no id or row key is printed.

The column must be a project-scope Person column of the **submittal** kind. The RFI "Engineer
assigned" is a different column (columns have an item kind; same-name columns of two kinds are
allowed) and is never used for submittals. `--create-column` creates the submittal column when
missing (Person, project scope, submittal kind, same name; audited `internal_column_created`)
and adds it, shown, to every saved submittal view not listing it yet, shared and private (one
`update_views`, versioned; shared views audited `view_updated`). An existing listing is left
alone: one hidden on purpose stays hidden (reported `"listed (hidden)"`). The dry run says
`"column": "would create"` and lists the views that would change (by name and visibility);
with `--confirm` the column and the views are written before any cell. Views not updated (a
view changed or gone meanwhile, a view column refused): `viewsError`, no cell written, the
report and the run's audit row still written, exit 1 (run it again). Idempotent: a second run
says `"exists"`, writes no view, and reports each view `"current"` / `"listed (hidden)"`.

```bash
poetry run python -m backend.engr_backfill_cli --project <id> --kind submittal \
  --xlsx "<log>.xlsx" --create-column            # dry run
ENV_FILE=.env.production PG_ALLOW_REMOTE=1 poetry run python -m backend.engr_backfill_cli \
  --project <id> --kind submittal --xlsx "<log>.xlsx" --create-column --confirm --by <your upn>
```

## Exit codes

- 0: everything planned was written (or nothing to do).
- 1: something is listed: conflicts, unmatched / ambiguous / too many people, an RFI number
  matching several RFIs (a submittal pair matching several submittals), locked or failed
  writes, unexplained or version-unreadable submittal pairs, views not updated by
  `--create-column`. Not-found RFI numbers and the other not-listed submittal pairs alone do
  not fail.
- 2: missing file, no such sheet, no header row, unknown project or column, `--confirm`
  without `--by`, `--create-column` without `--kind submittal`, submittals turned off for the
  project.

## Undo

There is no bulk undo. Each written cell has an `internal_value_set` audit row
(`source: engr_backfill`); clear a wrong cell in the app.

Never commit the workbook or values from it (tests use synthetic data only).
