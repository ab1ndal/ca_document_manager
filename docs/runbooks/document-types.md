# Runbook: turning a document type off / on

Plan: `docs/superpowers/plans/2026-12-08-setup-flow.md` (Tasks 1, 3, 4, 7, 8). No migration.

A project's document types (`projects.item_kinds`: `rfi`, `submittal`) are equal. Any of them
can be off; at least one stays on. New projects start with both on; projects from before 2.3.0
keep Submittals off until an Admin turns them on.

## How

Admins only (`manage_project`): Project setup -> Document types, the type's switch. Turning a
type off asks for confirmation naming the type; the last type on can't be switched off.
API: `PUT /api/projects/{pid}/item-kinds` with `{"kinds": ["rfi"]}` (the kinds to keep on;
empty -> 400 `no_kind_on`, unknown -> 400 `invalid_kind`). Audited `item_kinds_set`
("Document types changed" in Admin -> Activity log).

## What "off" does

- Every route of that type answers 404 `kind_not_enabled` (for RFIs also the routes called
  without `?kind=`): views, rows, decisions, seen marks, attachments, dashboard, exports,
  NYA values, field import of that type. Old links to it open the project's landing type
  (the first type still on) with a note that the type is off.
- No sync of that type is scheduled, started from the UI or the on-open refresh, or run by the
  CLI (`python -m backend.sync` / backfills exit 2: "RFIs are turned off for this project").
  A sync takes the check when it takes the lock: it then skips with `kind_not_enabled`,
  nothing written.
- `/api/health`, Admin health / overview / project status ignore that type's sync state (an
  off type is never "stale"); the pre-warm builds none of its groups and drops its recents;
  the firm "RFI numbers" row says `rfis_off` when RFIs are off.
- **Data is kept**: stored RFIs / submittals, views, decisions, NYA columns and values, sync
  state and runs stay exactly as they were.

## What "on" does

- In a syncable project the server first runs the type's ACC read check (RFI: account + one
  search page; submittal: account + first list page). A refusal answers 409 with its code
  (`rfis_forbidden`, `submittals_forbidden`, `..._unavailable`) and turns nothing on; the setup
  page says why in words. Fix the ACC side (the account's access to that module) and try again.
- Then the type is stored, the "All submittals" view is created if missing, and a full sync of
  the type is queued (`sync_requested`, trigger manual): after a long off period it is the
  catch-up. Everything stored before is served again at once.
- A project that can't sync yet (no ACC connection / platform project) stores the type
  unchecked (`checkPending`); the check and the first sync run once it can sync
  (Document types -> Check ACC access, or the platform project save).
- The read check can be re-run any time: Document types -> Check again
  (`POST /api/projects/{pid}/item-kinds/check?kind=`); its answer is kept in app_config
  `item_kind_check:<kind>` with the platform project and ACC account it was given for (not a
  view input; an answer for another pick or account reads as "not checked yet"), written and
  audited `item_kind_checked` only when it is new or changed (a repeat writes nothing).
- Two Admins switching at once: the second save answers 409 `kinds_changed` (the switches
  changed since the page read them); reload and decide again.

## Known limit: the ACC account must still read RFIs

Connecting a project proves the ACC account with an RFI read (`identify`: the account plus one
RFI search page of the platform project). An account that can read Submittals but not RFIs
can't be identified, so the project can't sync at all, **even with RFIs turned off** (turning
RFIs off doesn't remove that need). Connecting / identifying the account then fails, and the
RFI read check keeps its refusal words (`rfis_forbidden` / `rfis_unavailable`). Fix: give the
ACC account (at least read) access to the RFIs module of the platform project, then connect /
check again.

## Health while a type is new or refused

`/api/health` takes the worst of every type that is on, but leaves out a non-RFI type whose
stored read check (for the current platform project and account) is a refusal, and a non-RFI
type that has never had a successful sync (no incremental and no full success yet): a new
project whose account can't read Submittals, or whose first Submittals read is still running,
never turns health `ok: false`. Once that type has synced successfully it counts like RFIs.
RFIs always count, as before.

## Checks after a change

1. Project setup -> Document types shows the intended switches; the ACC section's sync status
   line lists one line per type that is on.
2. Turned on: within the full sync's time (a big project's first submittal crawl ~25 min) the
   status line reads "Up to date"; the type's views open; Admin -> Server / Recent syncs shows
   the run `ok`.
3. Turned off: the type is gone from the kind switch; an old link answers with the "type is off"
   note; `/api/health` stays `ok` (the type's state no longer counts); no new `sync_runs` rows
   of that type appear.
4. Read-only spot check (live, only with the user's OK; `SET default_transaction_read_only = on`):
   `SELECT id, item_kinds FROM projects;`

## Rollback

Switch the type back (Project setup -> Document types, or `PUT /item-kinds`). Nothing was
deleted by turning it off, so turning it on restores it; the queued full sync catches up what
changed in ACC meanwhile. A code rollback (`docs/runbooks/rollback.md`) to a release before
2.3.0 serves and syncs RFIs again even when they were off (older releases always force RFIs
on); Submittals on / off behaves there as it did before. No data migration is involved.
