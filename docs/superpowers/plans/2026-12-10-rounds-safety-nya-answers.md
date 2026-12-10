# Reopened RFIs: unconfirmed rounds stay with NYA + "answers by any NYA person" switch

User decisions (2026-12-10):
- An earlier round's detail panel blanks the current Assigned to / Co-reviewers (as the table row does).
- A reopened RFI whose current round only the sync saw (`rfi_rounds.start_source = 'sync'`, not yet
  confirmed by the activity log) counts as **not answered** in that round until the log confirms it:
  it stays in "With NYA now", awaiting / overdue, its current round's "Responded by NYA" is blank.
  Risk addressed: people skipping an RFI they think was already answered. The sync reads those logs
  first. The count is shown to **everyone** on the view, not only managers.
- "Answers by any NYA person" (`answersByPeople`, D5) gets a switch in Project setup -> What counts
  as NYA (already on for UCSF since 2026-12-10, set by CLI).

## Why the sync-only round is risky
`reopen_stamp` starts round 2 at the row's previous write, earlier than ACC's real reopen. A
co-reviewer NYA response created between that write and the reopen counts as "answered this round"
(#53 `answered_as_reviewer`) and drops the RFI out of group 1; the per-round Responded / dashboard
use the round's received (= that early start) too. `rounds_pass` later moves the round to the log's
reopen time (`start_source = 'log'`) but never touches `rfi_derived` (`open_round_at`, `view_group`),
so nothing regroups after confirmation.

## Backend
B1 `rfi_rounds.current_unconfirmed(rounds) -> bool`: the latest stored round has `start_source == 'sync'`.
B2 Group rule: `_upsert` (pg + fakes) and `refresh_involvement` (pg + fakes) pass `since=None` to
   `answered_as_reviewer` (= not answered) when the RFI's current round is unconfirmed: a reopen seen
   in this very upsert (`rfi_rounds.is_reopen`) or a stored latest round with `'sync'` (one
   `_stored_rounds` read per batch, before `grp`).
B3 `Store.regroup_after_rounds(project_id, ids) -> int` (pg + fakes + contract): under the rfis row
   lock, for each RFI whose latest round is `'log'` and > 1, set `open_round_at` to that round's
   `started_at`; recompute `view_group` with B2's rule; writes guarded (`IS DISTINCT FROM`). Called
   by `rounds_pass` after it writes rounds (sync's `plan_rounds` and `rounds_cli backfill`) for the
   RFIs it wrote.
B4 Views: `RoundView.confirmed` (False for a `'sync'` round); the current unconfirmed round's
   "Responded by NYA" (table cell, detail `respondedByNyaAt` / per-round), and the dashboard's round
   inputs carry no NYA response (not answered). Awaiting / tally follow the group.
B5 Crawl order (`sync.crawl_activities`): due RFIs whose current round is unconfirmed go first
   (before stale / with-NYA-now), incremental and full. `Store.unconfirmed_round_ids(pid)`.
B6 Count for everyone: `rfi_rounds_health` counts RFIs whose **current** round is `'sync'` (live,
   marked, not ignored); the group payload carries `roundsUnconfirmed` (int, only when > 0, RFI
   views, `rfi_rounds.enabled()`) for every viewer; the managers-only `notices.roundsUnsplit` is
   retired (same count, now for everyone).
RFI_ROUNDS=0: B2/B3/B5 still apply (they guard the stored group); B4/B6 follow the switch.

## Frontend
F1 `RFIDetailPanel`: an earlier round blanks Assigned to / Co-reviewers (and the other current-only
   people rows) with "—" + the reason "Earlier round: ACC keeps this only for the current round".
F2 Notice for everyone from `roundsUnconfirmed`: "N reopened RFIs are kept in With NYA now until
   their new round is confirmed from the ACC activity log." (replaces `roundsUnsplit`).
F3 Project setup -> What counts as NYA: switch "Count answers by any NYA person as NYA's answer"
   (edits `doc.answersByPeople`, saved through the existing preview / apply), a preview line when it
   changes.

## Release
Minor: 2.13.0. Codex + Claude review on the complete branch. Docs: CLAUDE.md (Review rounds, What
counts as NYA), runbooks `rfi-review-rounds.md`, `nya-parties.md`; TODO board refresh.
