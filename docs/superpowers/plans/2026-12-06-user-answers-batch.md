# User answers batch (2026-12-06)

Branch `feat/user-answers` (from `release/next2` at ef7bca9). One commit (or a few) per item, each
on a green fast suite; Postgres variants only for touched test files that have them.

## 1. Sentence case for field names (display only)

- Files: new `frontend/src/lib/fieldNames.js` (`sentenceCase`, `displayFieldName`);
  `lib/fieldCatalog.js` (`fieldLabel`, `resolveColumns` built-in labels), the condition editor's
  field list (`lib/conditions.js` / `components/conditions/*`), exports go through
  `columnHeader` of resolved columns, so they follow.
- Rule: first word keeps its capital, later words lower-cased unless the token is all caps /
  has a digit / is a known initialism (RFI, NYA, ACC, ID, CCD, NMA, ACD, INC, MEP, URN, PM...).
  A "NN - " prefix is kept and the rest is cased as its own phrase. Manual catalog names
  (`nameSource: "manual"`) and NYA internal column names stay as typed. Never stored.
- Tests: `lib/__tests__/fieldNames.test.js`; update snapshots of labels in existing tests.
- Can go wrong: mixed-case brand words ("iPad") or names the user typed in ACC on purpose;
  initialism list misses one (all-caps tokens are kept anyway); tests pinning "Created At".

## 2. Condition editor: "Not listed in views" under Draft / Void

- Files: the status value picker in `components/conditions/*` (+ words in `lib/conditions.js`).
- Tests: render test that Draft and Void carry the hint, Open does not.
- Can go wrong: the status options come from the server schema; hint must key on the status
  code, not the label.

## 3. Rejected RFIs are not overdue

- Files: `backend/conditions/engine.py` (`overdue` op: `rfi_rules.is_terminal` instead of
  closed/void), `backend/nya_ball.py` (`is_overdue` gets an optional status guard; dashboard
  already only counts group 1), frontend `rfiDetail.dueState` (already pending-only, test added).
- Tests: engine test for rejected + past due; dashboard metric test for a rejected RFI.
- Proof: `snapshot_cli take` on `cadocmgr_dev` from release/next2 HEAD and from this branch,
  `compare`; expected only rejected + past-due rows lose the overdue highlight.
- Can go wrong: decision signatures include rule evaluation -> highlight only, not view rules;
  a view rule using `overdue` would move rejected RFIs out (intended).

## 4. Excel export follows the highlight filter

- Files: `components/ExportButton.jsx`, `lib/exportWorkbook.js` / `lib/exportSheets.js`
  (file name suffix + About note), `pages/MainPage.jsx` (pass the selected highlight keys).
- Tests: workbook/export-sheet unit tests: filtered rows only, file name and note say so.
- Can go wrong: the review pile is not filtered in the table; the export filters both sheets by
  the same highlight keys (said in the note).

## 5. Setup: one "ACC" section

- Files: `pages/ProjectSetupPage.jsx`, `components/setup/ConnectionSection.jsx`,
  `PlatformProjectSection.jsx` (rendered as blocks inside one section frame).
- Tests: setup page render tests (headings).
- Can go wrong: checklist anchors / scroll targets that point at the old section ids.

## 6. New projects get "All RFIs"; "Add increment views" any time

- Backend: `app.py` create project -> `create_views_atomic` with the All RFIs view (failure
  logged loudly, project still created, notice in the response); `app_conditions._starter`:
  increments preset allowed when views exist (`require_no_shared=False`, positions appended,
  duplicate names refused), no default word, per-phase names optional, no fixed cap of 6:
  the limit comes from the 50-condition rule size with a clear message.
- Frontend: `lib/starterViews.js`, `components/setup/ViewsSection.jsx`.
- Tests: `tests/test_app_conditions.py` (starter on a project with views, too many phases
  message), `tests/test_app.py` (create project makes All RFIs); vitest for the form.
- Can go wrong: UCSF views untouched (append only); the engine limit with an Increment field
  is still 6 values (9 + 6 per value <= 50) -> message, not a silent cap.

## 7. Coverage notice: RFIs in no view

- Backend: `views.py` computes, per view generation, the marked, not-ignored, in-scope RFIs no
  shared view lists (cached like `HEALTH_CACHE`); exposed in the view notices for PM/Admin and
  a route listing their numbers.
- Frontend: notice line + list (RFI numbers).
- Tests: `tests/test_views_conditions.py` / `test_app_conditions.py`; vitest notice.
- Can go wrong: cost (one pass over every shared view's rules) -> cached per generation.

## 8. PMs see their project's sync history

- Backend: `GET /api/projects/{pid}/sync-runs` guarded by a PM action (`edit_settings`),
  error text through `public_error` (raw only for Admins).
- Frontend: setup page block "Sync history".
- Tests: `tests/test_app_admin.py` or `test_app.py` (PM 200, Staff 403, raw error hidden).
- Can go wrong: leaking ACC error text to PMs.

## 9. RFI table zones by column

- Files: `components/RFITable.jsx`, `components/internal/internalColumnDef.js`, CSS.
- Source cells: click opens the detail panel. NYA columns: tint + pencil in header; click only
  selects; typing / Enter / double-click edits. Keyboard: Enter on a source cell opens the
  panel. Screen readers: header aria-label "editable".
- Tests: RFITable render tests.
- Can go wrong: AG Grid single-click edit settings; existing tests expecting click-to-edit.
