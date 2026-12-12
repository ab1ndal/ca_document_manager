# Compact layout above the item table

Date: 2026-12-11. Status: approved by the user in conversation (screenshot review of INC 3, RFIs).

## Why

On a laptop screen the RFI table starts ~60% down the page: 11 rows of header, notices, status lines,
tally chips, help text and legend sit above it. The table is the work surface; it should get most of the
screen.

## What ships (target: ~5 rows above the table instead of 11)

| Today | After |
|---|---|
| App header wraps to 2 lines (Find, Table columns, user name, Sign out) | One line; user name + Sign out move into an avatar menu (initials button) |
| Coverage notice ("1 RFI NYA took part in isn't in any view") | One slim line, Details ›, dismissible for the session |
| Title row; Show tabs + Highlighted row | Kept (2 rows) |
| Live / Synced / Sync now / Full sync on their own row | Moved into the title row, right side, compact ("● Live · Synced 12:55 PM · Sync now · ⋯" with Full sync in the ⋯ menu) |
| "Only new and updated (11)" on its own row | A toggle in the Show row |
| Awaiting line + 2 rows of engineer chips | One line, collapsed by default: "With NYA now: 71 awaiting · 14 overdue (oldest 29 d) · Engineers ▸"; expands to today's chips; open/closed remembered per user (localStorage) |
| Help text (2 lines) + Row colour legend | Behind an ⓘ popover at the end of the Show row; help text rewritten for the new click model (one click edits an NYA cell, double-click opens the RFI, Tab moves) |

Sketch:
```
[logo] CA Document Manager [19361 - UCSF HDH ▾] All projects Dashboard Setup + New  [RFIs|Submittals] [Find RFI #] [Table columns] (AB▾)
ⓘ 1 RFI NYA took part in isn't in any view  Details ›                                                       ✕
INC 3  71 included  10 new  1 updated                     ● Live · Synced 12:55 PM  Sync now  ⋯  [Mark all seen] [Refresh] [Export ▾]
Show [With NYA now 92 | Open, with others 27 | Closed 6,234 | All 6,353] [☐ Only new & updated 11]  Highlighted: (…6) (…0)  ⓘ
With NYA now: 71 awaiting · 14 overdue (oldest 29 d) · Engineers ▸
┌ table ─────────────────────────────────────────────────────────────
```

Also:
- The live presence "Here now" bar (separate feature) sits in the table's own top area; this layout leaves
  room for it on the Show row's right or the summary line, whichever the presence build used.
- Find the column with a blank header (between "RFI Number" and "Drawing / Spec Impacted" in INC 3) and
  name it or show its "Unnamed field" label like elsewhere.
- Submittals and the Dashboard keep working (same components); narrow screens (< lg) may wrap, but never
  to more rows than today.

## Out of scope

Changing what the tally counts, the filters sidebar, the table itself.

## Approaches

- Compact always, chips collapsed by default (picked). Alternative "focus mode" toggle hiding everything:
  rejected, hides status people need.

## Tests

Render tests: header one line at 1280 px (no wrap of the action group), tally collapsed by default and
remembered, ⓘ popover holds help + legend, Only-new toggle in the Show row, sync status in the title row.
Browser screenshot before/after at 1440x900 in the PR.
