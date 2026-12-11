# Grid editing, removable ACC columns, Text → Notes (small release)

Date: 2026-12-11. Status: approved in conversation (clicks, remove columns, Text → Notes); this doc writes it down.

## Why

Editing NYA cells in the table is slow and surprising: a Choice cell takes three clicks (double-click to
edit, then a select that opens closed, then the pick), and a double-click on an NYA cell was seen to open
the detail panel. Views collect ACC columns nobody wants (they can only be switched off, never taken off
the list). A column created as Text ("NYA Draft Response") needs to hold long text, and a column's type
can't change.

## What ships

### 1. Click model in the table (`RFITable.jsx`, `components/internal/*`)

| Gesture | NYA cell (editable) | NYA cell (not editable / locked by someone) | ACC cell |
|---|---|---|---|
| One click | edit in place: Text / Number / Date get a caret, Choice / Yes-No open their option list at once, Person opens the picker | select; a locked cell says "<name> is editing" (as today) | select only (**changed**: no longer opens the detail panel) |
| Double-click | cancel any editor just opened by the first click (nothing saved, no lock left), open the detail panel | open the detail panel | open the detail panel |
| Tab / Shift+Tab | save the open edit, move focus to the next / previous cell (any column); the next cell is **selected, not opened** | move focus | move focus |
| Enter | as today (start / commit editing) | as today (Enter on a locked cell says who) | open the detail panel (as today) |

- A cut Notes cell (over 200 characters) keeps today's path: one click loads the full text, then edits.
- **Edit lock is taken at the first input** (keystroke, paste, person add), not when the editor
  opens. Clicking or tabbing through cells takes no lock and shows nothing to others. If the lock is
  refused (someone else got it), the editor closes, the input is discarded, and the cell says who is editing.
  A save never overtakes that lock: Tab / Enter (or any other close) right after the first input wait
  for its answer, then save with it (refused: nothing saved).
  A Choice / Yes-No pick saves at once (the pick ends the editor), so it takes no lock first: the save is
  the input, and a cell someone else holds refuses it as any unlocked save (423, kept as a held edit).
- An editor opened by a click and left without any input closes unsaved after 30 s (the idle time).
- Keyboard users keep everything they have today (Enter, typing to start an edit, Esc cancels).
- The hint line above the table (`editHelp`) is reworded to the new gestures.

**Bug to trace first:** a double-click on an NYA cell opened the detail panel today, although
`handleRowClicked` skips NYA cells (`RFITable.jsx:854`). Name the mechanism (likely: the click that
lands after the editor/popup opens has a target outside `[col-id^="nya:"]`) before changing behavior, so
the new double-click handler is not built on top of an accident. Add a test that reproduces it.

### 2. Remove ACC columns from a view (`columns/ColumnList.jsx`, `lib/viewsConfig.js`, `lib/columnsPanel.js`)

- A ✕ ("Remove from this view") on each listed ACC column row and on each "No longer in ACC's field list"
  row. It drops the column from the draft; the field reappears under "Add column". Applied on Save like
  every other column change; the save bar names who it reaches.
- Not offered on locked (required) columns or NYA columns (they keep Show / Archive).
- Frontend only: the view PUT already accepts any column list.
- Known: `conditions_cli add-due-columns` re-adds "NYA due (calculated)" if it is rerun after a removal.
  Accepted (one-off CLI).

### 3. Text → Notes (`internal_columns.py`, `app_internal.py`, both stores, `InternalColumnDialog.jsx`)

- `PATCH /internal-columns/{id}` accepts `type: "notes"` only when the current type is `text`; any other
  type change answers 400 `type_change_not_allowed`. Versioned like other column edits (409
  `stale_internal_column`), audited in `internal_column_updated` (before / after type), `columns` live
  notify so open tables reload. No stored value is rewritten (every Text value is a valid Notes value).
- Edit dialog: "Change to Notes" (Text columns only) with one line: "Allows longer, multi-line text. The
  table shows the first 200 characters; the detail panel and export show all of it."
- Who: the same rights as renaming that column.

### 4. No mid-word breaks in headers (`index.css`, `lib/gridDefaults.js`, `RFITable.jsx`)

Today a header word wider than its column splits mid-word (`index.css:50`, `overflow-wrap: anywhere`).
Instead: each column's `minWidth` is at least its header's longest word (measured with the header font,
canvas `measureText`) + header padding + sort / filter icon room; the header still wraps **between** words
(max 3 lines, ellipsis after). `overflow-wrap: anywhere` is removed. Users can't resize below that width.
Cells already never break inside a word (`wordBreak: 'normal'`). Test: a header with one long word gets a
`minWidth` ≥ its measured width; the CSS no longer contains `overflow-wrap: anywhere` for headers.

## Out of scope

Presence (separate design, `2026-12-11-live-presence-design.md`), SSK# file links, AI columns, other type
changes, removing NYA columns from one view.

## Approaches considered

- Clicks: keep double-click-to-edit and only open Choice lists at once (rejected: the user asked for
  one-click edit and double-click = detail). Lock on click (rejected: locks every cell people pass
  through; presence covers "who is where").
- Remove columns: a separate "Manage columns" screen (rejected: too heavy for a list edit).
- Type change: archive + recreate (rejected by the user: values don't carry over).

## Tests

- Click model: render tests for each row of the table above, incl. double-click cancels the first-click
  editor and releases nothing it never took; Tab moves without opening; lock taken on first input only;
  refused lock closes the editor. The traced bug gets its own failing-first test.
- Remove: `removeColumn` helper refuses locked and `nya:` keys; ✕ rendered only on removable rows.
- Text → Notes: store contract (both stores) for allowed / refused type changes, version bump, audit;
  route test for 400 / 409; values unchanged.

## Release

New behavior (features) → minor bump of `backend/VERSION`.
