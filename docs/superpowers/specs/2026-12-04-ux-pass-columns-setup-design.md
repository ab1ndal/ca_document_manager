# UX pass: Table columns panel, setup checklist, Show/Hide, change scope (2026-12-04)

Source: impeccable critique 2026-12-04 (`.impeccable/critique/` in the w-tags worktree), score 21/40.
User decisions (2026-12-04): fix Table columns first; columns panel per view; checklist on the
setup page (no wizard); scope = P0 + all P1. Frontend only; no API or store change.

## 1. Table columns panel (P0)

Today "Table columns" (`MainPage.jsx` header) replaces the page with `ConfigTab` (legacy: Search term
card first, then columns, for an Increment picked in a select) or `ViewsConfig` (conditions: page titled
"Views", left nav starting on a default view, Columns 4th under Filter / Base filter).

New behaviour:
- "Table columns" opens a right-side Sheet over the table (the table stays visible behind it), for the
  view / increment **currently open** in the table. No view or increment picker inside it.
- Title: "Columns". Subtitle states what is edited and who sees it, e.g.
  "INC 3 · everyone on the project sees these columns" (legacy) or
  "My review · only you see these columns" / "INC 3 · everyone on the project" (conditions; from the
  view's visibility, same words as `visibilityOptions`).
- Body: one ordered list of the view's columns, each with a Show switch (on = shown), drag handle and
  up/down buttons that are always visible (not hover-only). Required columns show a lock + "Always shown"
  instead of a switch. "Add column" opens the existing available-fields picker (categories as today,
  sentence case). Remove = switch off; no separate Remove action.
- Columns hidden project-wide in Project setup → Fields are listed greyed at the end under
  "Hidden for this project" with "Hidden in Project setup → Fields" and a link (Admins/PMs who can open
  setup) to `?page=setup` scrolled to Fields. Never dropped silently. Their stored entries are kept on save
  (as today).
- Unnamed fields keep the "Name missing" badge.
- Footer save bar: primary "Save columns", secondary "Cancel"; the bar repeats the scope:
  "Saves for INC 3 · everyone on the project". Success toast uses the same words
  ("Columns saved for INC 3 · everyone on the project"). Dirty + close -> app ConfirmDialog, not
  `window.confirm`.
- Saving reuses the existing save paths (legacy: the increment config save with its search term
  unchanged; conditions: the view PUT with only `columns` changed, other draft fields as loaded). Same
  version/conflict handling and error copy as today.
- The full editors stay reachable, renamed by what they do: legacy "Increment settings" (search term
  and columns, today's ConfigTab page) and conditions "Edit view" (name, who sees it, filter, base
  filter, today's ViewsConfig page), via a quiet link in the panel footer ("More view settings").
  The ViewsConfig page title becomes "Edit views"; ConfigTab's "Table columns" title becomes
  "Increment settings". "Back to RFIs" and "Cancel" no longer both appear: keep "Back to RFIs" only
  when nothing is dirty, otherwise Cancel / Save.
- Same permission gate as today (`allowSettings`). Staff editing their own private view's columns is
  out of scope (later).

## 2. Show / Hide consistency (P1)

- Setup → Fields: the "Hide" checkbox (checked = hidden) becomes a "Show" switch (on = shown) for fields
  and options; aria-label "Show <name>". Description text says it applies to every table, the detail
  panel and exports for this project.
- Column panel: switch on = shown (section 1). Both places now mean the same thing.

## 3. Where a change applies (P1)

- Covered by the panel subtitle, save bar and toast (section 1). The Edit views page also puts the
  scope sentence in its save bar (`saveBarText`) instead of only in the far "Who sees it" select.

## 4. Setup checklist (P1)

On `ProjectSetupPage`, while the project status is `setup`, a "Set up this project" checklist card sits
at the top (above Details), for users who can manage the project. Steps, ticked from data the page
already loads (no new endpoint):
1. Connect ACC (connection connected + identified)
2. Choose the ACC project (platform project set)
3. Add a PM (at least one member with role PM)
4. First sync done (last successful sync time present)
5. Name the fields (no unnamed custom fields; optional, shown as "optional")
Each step: done tick or a link that scrolls to its section. When 1-4 are done: primary
"Make project active" (same status update the Details save uses, audited server-side as today); before
that the button is disabled with "Finish steps 1-4 first". An active project shows no checklist.
- The Status select moves from the top of Details to the bottom of the page beside Archive
  ("Project status"); Details keeps name/number.
- An Admin who is not a manager sees no checklist (Admins can always manage; Staff never see setup).

## Out of scope

P2/P3 items (ACC client id + merged connection panel, column count mismatch elsewhere, sentence case
outside the touched components, "Last error: None", Staff own-view columns, column edits from the grid
header). Legacy-mode retirement is item 6 of the TODO.

## Tests

Vitest for: panel opens on the current view/increment; scope sentence by visibility; switch toggles;
required columns not toggleable; setup-hidden columns listed greyed and kept on save; save sends only
columns; dirty close confirm; checklist ticks from props, "Make project active" disabled until 1-4;
Fields Show switch polarity. Existing tests updated, not deleted, where wording changes.
