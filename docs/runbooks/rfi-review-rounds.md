# RFIs: one row per review round (operator runbook)

Plan: `docs/superpowers/plans/2026-12-09-rfi-review-rounds.md`. Migration 30 (`rfi_rounds`, expand-only;
29 is reserved for the Excel log import). Switched on in the same release (`RFI_ROUNDS`, default on).

## What changed

- An RFI that NYA answered, that ACC then **reopened** (a status move from answered / closed / rejected back
  into an open status), and that came back to NYA is listed as **one row per review round**, like NYA's
  Excel log: "4487.1" (round 1), "4487.1 (reopened)" (round 2), "4487.1 (reopened 2)" (round 3). RFIs
  never reopened are exactly as before (byte-identical responses, pinned by `tests/golden/rfi_routes.json`).
  RFIs numbered ".1" / ".2" in ACC are separate RFIs and unaffected.
- Row keys (never shown): round 1 keeps the **bare RFI id** (so every decision, NYA value, lock and link
  written before the release keeps its meaning); later rounds are `<rfi id>~<n>` (`backend/rfi_rounds.py`
  `row_key` / `parse_row_key`, the only code that builds or reads them).
- Each round row has its own Received / Responded by NYA (responses created in the round's window), "NYA
  due (calculated)", NYA values (Engr team, notes...), cell locks and live events, and its own INC 3 log row.
- **Accept / Reject stays per RFI**: deciding on any round row decides the RFI; every round row moves with
  it.
- Earlier rounds are "Earlier round" rows: group 3 "Closed", never "With NYA now", never awaiting / overdue
  (dashboard, Engr tally). ACC keeps due date, answered time, official response, assignees, co-reviewers and
  ball in court only for the current round, so an earlier row leaves them blank and says why (`_blank`).
- A round NYA took no part in (NYA not assignee / co-reviewer then, and no NYA reply in it) gets **no row**.
- A new round's NYA values start empty; the detail panel's "Copy empty NYA fields from round N" copies the
  previous listed round's values into empty cells (`POST .../internal-values/carry-forward`, Undo via
  `.../carry-forward/undo`). Values typed on the single row during a later round (before the release) stay
  on round 1: `rounds_cli backfill` lists them for a PM to move.
- The dashboard counts round rows (a reopened RFI's quick second answer is its own response-time sample:
  response numbers of reopened RFIs change, by design); "Right now" counts current rounds only.

## How rounds are found

- **The sync** sees a reopen as a status move on a stored row and stores rounds 1 + 2 at once, round 2
  starting at the row's previous write (`start_source = sync`: a lower bound, the exact time is unknown).
- **The activity log** (history crawl, `--backfill-history`) gives the exact reopen times: at the end of
  every sync run the rounds pass (`backend/rounds_pass.py`) moves a sync round to its log time
  (`start_source = log`) and adds rounds the sync never saw. Rounds never renumber and never vanish: a
  reopen found later between two listed rounds folds into the round it falls in (warning
  `round_inserted_late`); a round the log no longer shows is kept (`round_vanished:<n>`).
- Rounds are stored only for RFIs with two or more rounds; single-round RFIs have no `rfi_rounds` rows.
- Unconfirmed current round (2.13.0): while the current round came from the sync only (`sync`, start =
  the row's previous write) **and** the RFI's activity log was not stored since the sync saw the reopen,
  NYA counts as not answered in it: the RFI stays in "With NYA now" (awaiting / overdue) and the round's
  "Responded by NYA" (rows, detail, dashboard, INC 3 log) is blank, also on the RFI's plain row before
  the rounds pass marked any round. Once the log is read after the reopen the round is never unconfirmed:
  the pass moves it to the log's reopen (the nearest unused reopen of the round's window, also one just
  before our stamp, e.g. log 10:02 / sync 10:05: no phantom round), else the sync's start stays the best
  known. The pass writes the rounds and regroups their RFIs in one transaction
  (`Store.write_rounds_and_regroup`: a failure writes nothing and the next pass retries); the regroup
  uses the project's received rule (the fallback "assigned to the connected account" when it does not
  compile). Incremental crawls read unconfirmed RFIs first (within the reserved half); full crawls and
  `--backfill-history` keep oldest-attempt order. Everyone on an RFI view sees the count of such RFIs in
  "With NYA now" (`roundsUnconfirmed`: "N reopened RFIs are kept in With NYA now until their new round is
  confirmed from the ACC activity log."); it replaced the managers' `roundsUnsplit`.
- `RFI_ROUNDS=0`: the stored group still follows the rule (an unconfirmed RFI is in "With NYA now"), but
  awaiting and "Responded by NYA" follow `nya_ball` / today's single row (no unconfirmed blanking) and
  `roundsUnconfirmed` is not sent.

- Round 1 stays listed whenever its row (the bare id, today's single row) holds an NYA value or a
  decision, even when NYA joined only after the reopen: nothing typed before the split is hidden.
- While every later round of an RFI is still only the sync's (`sync`) and holds no NYA value, the
  rounds are renumbered from the log when it is read, so a reopen the sync saw before the backfill
  never folds an earlier one. RFIs with a round still from the sync or without its NYA mark are
  re-planned by every sync run until their log settles them.

## Rollout (right after the deploy)

Run the backfill **right after the deploy**, before scheduled syncs pile up: until it runs, a
reopen the sync sees creates rounds from today's row only (renumbered from the log later, as long
as nobody typed NYA values into the new round's row meanwhile).

1. Merge the PR (deploys; `RFI_ROUNDS` on by default). Sync runs as usual.
2. Per project, number existing RFIs' rounds from their stored logs (DB only):
   `python -m backend.rounds_cli backfill --project <id>` (dry run: counts), then
   `... --confirm --by <upn>` (batches of 200 under the sync lock, 90 s yield between; audited
   `rfi_rounds_backfilled`). Exit 1 = run again: either the sync lock never came free, or RFIs the sync saw
   reopen have no read log yet (`pending`; run `python -m backend.sync --project <id> --backfill-history`
   first). The report's `lateValues` lists RFIs whose round-1 NYA cells were written after round 2 began
   (number + column name) for the PM.
3. Check `/api/admin/overview` and a reopened RFI in the table ("4487.1 (reopened)" row, dates per round).
4. `python -m backend.snapshot_cli reconcile-log --project <id> --xlsx <log>`: the RFI pass is unchanged
   (exit codes too); a "review rounds" section pairs a number's repeated log rows with its rounds (round
   listed / not split yet / NYA not a party in that round / no reopen in ACC / round not in the log).
5. Engr backfill for the round conflicts (see "Engr backfill" below): re-run it; RFIs listed before as
   `conflictsDuplicateRows` now write one team per round row.

`snapshot_cli moves` notes a reopened RFI's new round row (`note: ... new review round row`) instead of
failing; round 1 keeps the bare id, so before/after snapshots across the switch compare. `gate` counts a
reopened RFI's current round row as the RFI.

## Kill switch and rollback

- `RFI_ROUNDS=0` (App Setting + restart, no deploy): one row per RFI exactly as before (views, exports,
  dashboard, tally, detail); the sync keeps writing `rfi_rounds`, nothing is lost; round-2+ decisions don't
  exist (decisions are per RFI) and round-2+ NYA values stay stored, unseen until switched on again.
- Code rollback: migration 30 is expand-only; an older build ignores `rfi_rounds`; round-2+ NYA values are
  orphaned until rolled forward.

## Engr backfill

`backend/engr_backfill_cli.py` is round-aware (2.11.0; `engr-backfill.md` "Review rounds"): a number's log
rows, ordered by "RFI Rec'd", map to the RFI's listed rounds and each team is written to its round's row
key; more log rows than rounds or a Rec'd date more than 3 days off are listed, never guessed;
`--late-values` lists round-1 cells that look like a later round's.
