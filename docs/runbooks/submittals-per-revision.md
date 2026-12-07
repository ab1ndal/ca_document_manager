# Submittals: one row per revision (operator runbook)

Plan: `docs/superpowers/plans/2026-12-06-submittals-per-revision.md`. Migration 26 (`submittal_revisions`,
expand-only). Submittals are switched off everywhere until the parent plan's live probe and switch-on, so
none of this is live yet.

## What changed

- The Submittals table lists **one row per revision** NYA took part in, like NYA's Excel log. NYA took part in
  revision r when it held a NYA role in that revision: ball in court (current revision only, the source
  reports only who holds it now), the revision's manager, or a started review task of that revision.
- Each row has its own sticky NYA mark, group, Received / Responded by NYA, Accept/Reject decision, NYA values,
  cell locks and live events. The table row id is the **row key** `<submittal id>~<revision>` (built and read
  only by `backend/submittal_revisions.py`; never shown: the UI says "03 30 00-12 rev 2").
- Earlier revisions are **Superseded** rows: group 3 "Closed", never "With NYA now", their decisions and NYA
  values kept. ACC keeps the open round's fields (Source status, Responded at, ACC due dates, Response
  comment, Sent to review) only for the current revision, so an earlier row leaves them blank and says why
  (table tooltip, both exports).
- A void or private submittal hides all its rows; a draft submittal hides only its current row (a new revision
  ACC starts in Draft keeps the earlier reviewed rows in "Closed").
- "NYA review due (business days)" = Received by NYA + the project's **NYA review time** (Project setup ->
  Document types -> NYA review time; default 21 business days, Mon-Fri, holidays not skipped). It replaces
  the Submittals log's old "Review days" (21 calendar days). Saving it rewrites nothing: the next view load
  computes the new dates; the RFI views are untouched.
- The detail panel shows the whole submittal history, opened on the row's revision ("This row", "current",
  "Open rev N"). "Copy empty NYA fields from rev N" copies the previous listed revision row's NYA values into
  this row's empty cells (never over a value, never into a cell someone is editing), with Undo.

## Operations

- **Missing revision rows.** Items with no revision row are counted in `item_health` as
  `revision_rows_missing` (coverage notice: "N submittals not listed yet: the next sync adds their revision
  rows"). The sync's NYA-parties step re-derives whenever the count is above 0, so a "Sync now" (or the next
  scheduled sync) repairs them. No CLI is needed.
- **Earlier revisions before the detail read.** Until the capped detail crawl reads a submittal, only its
  current revision is known; the coverage notice says "N submittals not read in full yet: their earlier
  revisions are not listed".
- **Sync warnings.** `revision_missing` (the source sent no revision: treated as 0), `revision_ahead` (a stored
  revision above the list's revision became current), `revision_vanished:<n>` (a stored revision the source
  withdrew: kept, never current, group 3), `bad_source_id` (a source id containing `~`: the item is skipped).
- **Reconcile with NYA's log:**
  `poetry run python -m backend.snapshot_cli reconcile-log --project <id> --kind submittal --xlsx "backups/nya-logs/INC 3 - RFI & Submittal Log.xlsx"`
  (sheet `Submittals` by default). Exit 0: every (number, version) pair is a listed revision row or explained;
  exit 1: unexplained or unreadable pairs, listed by label; exit 2: missing file / sheet / header or unknown
  project.

## Known limits

- **First sync, ball-only past revisions.** On a project's first sync, a past revision where NYA held only the
  ball in court (no review task, not manager) can't be seen in the stored data, so it gets no row. The
  reconcile lists such log rows as "NYA not a party in that revision (ball history unknown)".
- **Decisions on superseding.** A new revision is a new row with no decision; the old row keeps its own. A
  decision whose view rule reads state, response, ball in court, returned, reviewers or the Received /
  Responded dates goes stale when its row is superseded (those values change). The seeded `sub-inc-N` views
  read title, description and spec title only, so their decisions stay fresh.
- **Item fields on past rows.** Title, spec, priority, package and the other submittal-level fields show the
  current value on every row (ACC keeps no per-revision history of them).
- **Orphaned keys on local / test databases.** Decisions, NYA values and cell locks written before migration
  26 under a bare submittal id match no row any more and are never read again. They are not deleted
  (expand-only). Submittals were never live, so no production data is affected.
- **Holidays** are not skipped by the business-day due date (phase 1).
- **Searching the view for "rev N"** is not supported yet: the view search matches the number; Find and the
  `?submittal=<number>&rev=<r>` link do open a given revision.

## Rollback

The migration only adds a table. Rolling the code back to a build without it leaves the table unused; the
per-submittal shape (`submittal_derived`) is still written with its old meaning, so the older code keeps
working on the same database. Decisions, NYA values and cell locks written under row keys are then orphaned in
turn (the older code reads bare submittal ids).
