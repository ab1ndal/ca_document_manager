# RFI detail panel — plan (2026-12-01)

Spec: `docs/superpowers/specs/2026-12-01-rfi-detail-panel-design.md`. TDD each step (RED -> GREEN).

1. **Backend service** — `tests/test_views.py`: `ViewService.rfi_detail` returns flattened RFI,
   `typeName`, labelled `customFields` (unnamed hidden, option labels, no ids), derived
   `receivedByNyaAt` / `attachmentNames`; `NotFound` for unknown / other-project / deleted ids;
   never calls ACC. Implement in `backend/views.py`.
2. **Backend route** — `tests/test_app.py`: `GET /api/projects/{pid}/rfis/{rfi_id}` requires bearer
   (PROTECTED list), `view` access (non-member 403, 404 for another project's RFI), 200 for
   staff, `/rfis/attributes` unaffected. Implement in `backend/app.py`.
3. **Frontend pure helpers** — `src/lib/__tests__/rfiDetail.test.js`: `daysOpen`, `dueState`,
   `peopleRows` (names only, unknown -> neutral, empty hidden), `detailRows`, `historyRows`,
   `sortResponses`, `rfiDetailPath`. Implement `src/lib/rfiDetail.js`.
4. **Panel component** — `src/components/RFIDetailPanel.jsx` (Radix Dialog sheet, sections per
   spec, inline error + Retry, Prev/Next, download via `download-zip`). Run `impeccable` before and
   `taste` after.
5. **Wiring** — `RFITable` `onOpenRfi` (row click, Enter on a cell; not when clicking a button or
   selecting text), `ReviewPanel` row titles as link-style buttons, `MainPage` holds
   `{id, list, seq}` state and the decision props for the panel's review bar.
6. **Verify** — `env -u PG_TEST_DB poetry run pytest -q -p no:cacheprovider`;
   `npx vitest run && npm run lint && npm run build`. Update remaining-tasks items 3/8/9.
