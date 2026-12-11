# Grid editing, removable ACC columns, Text → Notes — plan

Spec: `docs/superpowers/specs/2026-12-11-grid-editing-and-columns-design.md` (approved 2026-12-11).
Branch `feat/grid-editing-columns`. No migration. Release: minor bump of `backend/VERSION`.

## Research findings (before any change)

- **The double-click bug (traced).** AG Grid 36 dispatches every public grid event to the
  `onXxx` grid options on a zero-delay timer (`ag-grid-community` `ASYNC_PUBLIC_EVENTS`,
  `ag-stack` `LocalEventService.queueListener` -> `setTimeout(flush, 0)`), `rowClicked`
  included. A real double-click is click (detail 1), click (detail 2), dblclick in one task;
  AG Grid starts the editor on the dblclick synchronously (default: two clicks edit), which
  unmounts the cell renderer's content. The second click's `rowClicked` then runs with a
  **detached** `event.target`, so `RFITable.jsx` `onNyaCell` (`target.closest('[col-id^="nya:"]')`)
  finds nothing and `handleRowClicked` opens the RFI. Failing-first test:
  `rfiTable.grid.render.test.jsx` "a click on an NYA cell whose editor opens in the same turn
  never opens the RFI (traced bug)" (fails on `main`: `onOpenRfi` called once, target detached).
- Consequence for the design: nothing may decide by a click's DOM target after the grid's
  async event; the new model drops the row-click opener and decides by `params.colDef`.
- `agSelectCellEditor` opens its list at once only when started with `eventKey === "Enter"`
  (`SelectCellEditor.afterGuiAttached`), so a click start passes `key: "Enter"` for Choice / Yes-No.
- Grid option `suppressClickEdit` stops AG Grid's own click / double-click editor start
  (`deriveClickCount` -> 0); keys (Enter, F2, typing) still start editing.
- Popup editors (Notes, Person) live in the grid's popup layer inside the grid root, so a
  native `dblclick` listener on the table root sees double-clicks there too.

## Steps

### 1. Click model (frontend)
- [x] `RFITable.jsx`: `suppressClickEdit`; drop `onRowClicked` / `handleRowClicked` /
      `onNyaCell` / `handleCellDoubleClicked`; `onCellClicked`: a first click (`event.detail < 2`)
      on an editable NYA cell starts its editor (`key: "Enter"` for choice / yesno), a cut note
      loads its whole text (`editCut`), controls / text selections / locked cells only select.
- [x] Native `dblclick` on the table root: open the detail panel for the row under the pointer
      (or the editor's row); an editor opened by that double-click's own first click is
      cancelled first; a double-click inside an older editor (selecting text) or on a control
      does nothing.
- [x] Tab / Shift+Tab while editing (not the Person picker, which keeps Tab inside it): save,
      then `tabToNextCell` / `tabToPreviousCell` without opening (`internalColumnDef.js`).
- [x] Lock at first input: `useCellLock.begin({..., lockOn: "input"})` waits; `input(handle)`
      reserves; a refused first-input reservation cancels the editor without a held edit and
      says who is editing. RFITable: editors opened by a click / Enter / F2 / programmatic start
      lock on input; editors started by typing or a take-over lock at once. Input = `input` /
      `paste` / `compositionstart` inside the editor, or a Person team change
      (`context.onEditorInput`).
- [x] Words: `editHelp`, `HEADER_TIP_EDIT`, `CUT_MARK_EDIT`, the non-edit help line.
- [x] Tests: traced bug; one click edits (text caret, choice list open); one click on an ACC
      cell only selects; double-click on NYA / ACC / locked cell opens the panel, cancels the
      first-click editor, no lock call; Tab saves and moves without opening; lock on first
      input only; refused lock closes the editor. Hook tests for `lockOn: "input"`.

### 2. Remove ACC columns (frontend)
- [x] `viewsConfig.js` `removeColumn(cols, key, locked?)` refuses `nya:` and locked keys
      (the archived NYA row's "Take off this view" uses `takeOffColumn`, the old unchecked drop).
- [x] `ColumnList.jsx`: ✕ "Remove from this view" on listed non-locked, non-NYA rows and on
      "No longer in ACC's field list" rows. Words in `columnsPanel.js`.
- [x] Tests: helper refuses locked / `nya:`; ✕ only on removable rows; removal reappears under Add.

### 3. Text → Notes (backend + dialog)
- [x] `internal_columns.plan_column_update(type=)`: `notes` only from `text` (same type = no
      change), else `InvalidColumn("type_change_not_allowed")`.
- [x] Both stores' `update_internal_column(type=)`; audit before/after carry `type` when it
      changes; `Store` protocol; route `PatchColumnBody.type`.
- [x] Contract test (both stores): allowed, refused, version bump, audit, values unchanged;
      route test 400 / 409.
- [x] Dialog: "Change to Notes" (Text columns only) + its sentence; sends `{type: "notes"}`.

### 4. Headers never break mid-word
- [x] Remove `overflow-wrap: anywhere` (`index.css`).
- [x] `gridDefaults.js` `headerMinWidth(header, measure)`: longest word width + padding + icons;
      `RFITable` raises each column's `minWidth` to it (canvas `measureText`, header font).
- [x] Tests: long word -> `minWidth` ≥ measured width; CSS no longer has `overflow-wrap: anywhere`.

### 5. Release
- [x] CLAUDE.md / docs words for the clicks, the PATCH body; `backend/VERSION` minor bump.
- [x] Fast suite, Postgres contract file, vitest, lint, build all green.

## Done (2026-12-11): notes and deviations

- A Choice / Yes-No pick saves at once (AG Grid stops the select editor on a pick), so it takes
  no reservation first: the save itself is the input; a cell someone holds answers 423 as before.
- The Person picker keeps Tab inside it (its own keyboard model, unchanged); Tab saves and moves
  in every other editor.
- The detail panel still reserves a field on focus (the spec covers the table only).
- A double-click cancels an editor its own first click opened (provenance: first clicks are
  counted natively, `clickSeq`; also a shortened note whose load that click began); a double-click
  inside an editor open before the click pair is left to the editor (selecting text).
- Review round: Tab / Enter / any save right after the first input wait for its lock (commit
  barrier, `useCellLock` `lockPending` / `whenLocked`); a click-opened editor without input closes
  unsaved after 30 s.
- A cut note's one-click full-text load no longer opens its editor when a double-click opened the
  item meanwhile (`MainPage` `handleEditCut` checks `openSeqRef`).
- Added: the admin Activity log says "Changed NYA column "X" from Text to Notes".
- Header width uses canvas `measureText` in the font a drawn header really has (read after `document.fonts.ready`; until then the app's Manrope); without a canvas (jsdom tests) an
  estimate of 0.6 em per character.
