# Replace exceljs (write-excel-file trial -> excelts)

Status (2026-12-08): built on branch `chore/replace-exceljs`, **with excelts, not write-excel-file**.
Frontend only, no migrations. Waiting on step 3 (user opens the files in Excel), then PR.

Outcome:
- write-excel-file 4.1.9 has no cell notes/comments (no comments part, no legacyDrawing), and our
  INC 3 log, Submittals log and view export carry meaning in notes -> stopped, took the fallback.
- `@cj-tech-master/excelts` 10.2.0 (MIT, zero dependencies, exceljs-compatible API): drop-in.
  `lib/excel.js` re-exports `Workbook`; `lib/loadExcel.js` loads it on demand.
- Step 1: `lib/__tests__/excelOutput.test.js` + snapshot recorded from exceljs (7 workbooks: view
  export x2, archived values x2, dashboard, INC 3 log, Submittals log). Step 2: excelts output
  matches it with no difference (also read back once with exceljs's reader: identical). The only
  snapshot edit: a write-time `created` stamp (archived values never set one) normalised.
- `EXCEL_SAMPLES_DIR=../backups/excel-samples npx vitest run src/lib/__tests__/excelOutput.test.js`
  (from `frontend/`) writes the sample files for step 3.
- Step 4: exceljs removed; `npm audit` 0 vulnerabilities; vitest 1668 green, lint, build green;
  Excel chunk 880 kB / 235 kB gzip (was ~928 / 256). Step 5: VERSION 2.1.2.

## Why
- `exceljs` 4.4.0 (Oct 2023) is unmaintained: last commit Jan 2024, ~840 open issues. Its
  dependencies carry the remaining `npm audit` findings (unzipper Zip Slip, archiver, glob,
  uuid 8, rimraf 2) and can never be fixed upstream. Real risk today is low (we only write
  .xlsx in the browser), but it is a dead end.
- User decision (2026-12-08): try `write-excel-file` (4.x, updated 2026-12, ~3.7 M weekly
  downloads, MIT, deps `fflate` + `archiver-node`). Fallback if it can't match the formats:
  `@cj-tech-master/excelts` (zero-dependency TS, possibly exceljs-compatible; unverified).

## Scope: every exceljs use
Find them all first: `grep -rn "exceljs" frontend/src`. Known call sites:
- `components/ExportButton.jsx`: "Export Excel" (sheets Included, Needs review, About) and the
  per-layout log exports ("Export for INC 3 log", Submittals log).
- `lib/inc3*` / INC 3 log rows, `lib/submittalLogExport.js` (Submittals log: OVERDUE marks,
  blank reasons, "Due (+N business days)" header, oldest revision first).
- Dashboard Excel export (`components/dashboard/`, `lib/dashboard.js`).
- Vite chunking may name `exceljs` (`vite.config.*` manualChunks): update it.

## Acceptance (before any merge)
1. Capture today's outputs first: for each export, a test that builds the workbook from fixed
   rows and records sheet names, headers, column widths, cell values/types (dates as dates),
   number formats, fills/fonts that carry meaning (OVERDUE, highlights), frozen header rows,
   header notes/comments. Read the files back with a reader in tests only (dev dependency).
2. Switch to write-excel-file; the same tests pass, or each difference is listed and accepted
   by the user. Anything write-excel-file cannot do (e.g. cell notes/comments) = stop and
   report, then consider excelts.
3. User opens each file in Excel; the INC 3 log and Submittals log paste into NYA's master
   sheets unchanged.
4. `exceljs` removed from package.json; `npm audit` shows the exceljs chain gone; vitest, lint,
   build green; bundle size noted (exceljs chunk was ~928 kB / 256 kB gzip).
5. Bump `backend/VERSION` (patch: 2.1.2) in the PR; tag after merge (CLAUDE.md "Versions").

## Notes
- Follow CLAUDE.md working rules (branch from latest main, one Codex review for a small fix,
  Codex + Claude for a feature-size change).
- Use Context7 for write-excel-file's API (styles, column widths, sticky rows, multiple sheets,
  dates, formulas).
