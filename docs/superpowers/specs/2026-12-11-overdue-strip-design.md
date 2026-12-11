# Overdue reporting in the "Engineer assigned" strip

Date: 2026-12-11. Status: approved by the user in conversation (strip proposal), design doc
awaiting sign-off.

## Why

On UCSF INC 3 the strip above the table shows 11 red "N overdue" tags that add up to ~24, and
nobody can tell why. The data is right (local copy of 2026-12-10: 17 RFIs awaiting NYA past their
due date, all `openRev2`, assigned to the NYA Team account, no NYA response, no drafts). The
reporting is what misleads:

1. No total: overdue is shown per person only, and a team RFI counts for every member, so the
   tags add up to more than the real number.
2. The date it is measured against ("Due (ACC)" or "NYA due (calculated)") is only in the (i)
   tooltip. UCSF has no "Overdue by" setting, so ACC's due date is used, and ACC's date is
   sometimes before NYA received the RFI (04703.1: received 12-10, ACC due 12-02).
3. No "how late": 2 days and 5 weeks look the same.

## Goals

- One headline with the real overdue count (each RFI once), the date it is measured against and
  the oldest lateness: `With NYA now: 94 · 74 awaiting · 17 overdue (past Due (ACC), oldest 36
  days)  [Show overdue]`.
- "Show overdue" filters the table to exactly those RFIs (same filter mechanism as the chips;
  pill "Filtered: overdue (17)").
- Person chips carry lateness inside the chip: `AM 26 (7 late)`; no separate red tag per person.
  Clicking "(7 late)" still filters to that person's overdue RFIs (today's behaviour).
- While the table is filtered to overdue RFIs (headline or a person's late part), each row shows
  how many days late it is, worst first.
- PMs / Admins (`edit_settings`) get a "change" link next to the date name, to Project setup ->
  Document types -> "Overdue by".

## Non-goals

- No change to what counts as overdue (`nya_ball.is_overdue`, `overdue_day`) or to "Overdue by".
  UCSF switching to NYA review time is a setting the user makes, not code.
- The known gap that the awaiting state ignores "answers by any NYA person"
  (`nya_parties.answerers`) is a separate fix, not this change.
- No change to the dashboard (it already names the date and has its own totals).

## Anti-goals

- A headline count that disagrees with the chips' filters, or one that double counts teams.
- Any person id or due date of an RFI the viewer cannot see; the payload stays RFI ids + numbers.

## Design

**Backend** (`backend/people_tally.py` `counts`, `backend/app_internal.py` `column_tally`):
the Person part gains `overdue: {count, rfiIds, daysLate: {rowId: n}, oldestDays}`, each RFI
(row id; review rounds: row key) once, ordered most late first. `daysLate` = calendar days from
the overdue day (`nya_ball.overdue_day`, the project's "Overdue by") to today (PT), >= 1 (due
today is not overdue). `oldestDays` null when none. Awaiting total = `groupTotal` minus
answered-waiting, already derivable; the headline uses the server's numbers, never sums chips.
Unit tests in `tests/test_people_tally.py` (team RFI counted once; unassigned included; days
late on both "Overdue by" settings; review-round rows keyed by row key) and the route test for
the new field.

**Frontend** (`components/internal/PersonTally.jsx`, words in `lib/personTally.js`):
- headline line above the chips, built from `overdue` + `groupTotal` + `answeredWaiting`, the
  date named with `dashboard.js` `dueColumnName(overdueBy)`; hidden overdue part when 0.
- `chipCount` -> `26 (7 late)`; the late part stays its own button (accessible name unchanged in
  meaning: "AM: 26 awaiting, 7 overdue").
- filter key `overdue` (all) alongside the person keys; `filterIds` resolves it from
  `overdue.rfiIds`.
- days late on rows: the table receives `daysLate` for the active overdue filter and shows it as
  a "N days late" tag in the number cell, sorted worst first while the filter is on. (Builder's
  call: a tag in the number cell vs a temporary column; pick whichever fits `RFITable.jsx`'s
  column model with less code; the user-visible result is the same.)
- "change" link only for `edit_settings`, to `?page=setup` Document types.
- Tests: `lib/__tests__` for the words / filter resolution, `personTally.render.test.jsx` for the
  headline, chip text, overdue filter, link visibility.

## Approaches considered

- **Headline + late inside chips + days late on filtered rows (picked)**: fixes all three causes
  with one small payload addition.
- Frontend only (union of chips' `overdueIds`): gives the count but not "oldest" or days late;
  rejected because "how late" was one of the three causes.
- Drop per-person overdue entirely: loses who holds the late RFIs; rejected.

## Left to the builder

The exact tag vs column for days late (above); chip styling within the existing chip classes.

Version: patch bump (`backend/VERSION`), UI fix.
