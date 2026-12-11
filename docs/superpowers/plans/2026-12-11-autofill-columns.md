# Auto-filled NYA columns Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** NYA columns that fill themselves from ACC data ("Reference detail" from the RFI text,
SSK# Files from the attachments), keep untouched auto-filled cells current, and offer "+N"
suggestions on cells people own.

**Architecture:** a rule on the column row (`internal_columns.autofill`, migration 32); a pure scan
(`detail_refs.py`) and a pure planner (`autofill.py`) run DB-only at the end of each sync run (after
the rounds pass, same lock) and once after a rule save; writes go through the existing bulk fill
(empty cells) and a new compare-and-set path (cells Auto-fill wrote last). Suggestions are computed
per rows request from the view's row snapshot; nothing here is a view input.

**Tech Stack:** FastAPI, psycopg 3, Postgres; React + AG Grid; pytest, vitest.

**Spec:** `docs/superpowers/specs/2026-12-11-autofill-columns-design.md` (its "Decisions after the
builder check" override earlier sections).

## Global Constraints

- Migration **32** (31 stays reserved for the AI-filled columns plan, 29 for the Excel import plan);
  expand only; migration-list tests updated in the same commit.
- Nothing here moves `view_generation`: no write to a view-input table; the pass state lives in
  config key `autofill_pass`, added to `VIEW_GENERATION_SKIP_CONFIG`.
- Auto-fill identity: `by = "autofill"`, `by_name = "Auto-fill"` (`autofill.AUTOFILL_BY` /
  `AUTOFILL_NAME`).
- Rules: RFI columns of **project scope** only (decision 2); `detail_refs` on Text, `attachments`
  (`contains` 1-40 chars) on Files. Files type: RFI columns only.
- Text value cap 500 (whole references only, WARNING when cut).
- Never refill a cell a person cleared; never overwrite a cell a person wrote; skip locked cells.
- Hot files owned here: pg_store.py, store.py, db.py, sync.py, tests/fakes.py,
  tests/test_store_contract.py. Not touched: RFITable.jsx, useLiveView.js, MainPage.jsx, live.py,
  cell_locks.py, app_live.py.

## Review Focus

- A person clears an auto-filled cell, next sync: stays empty (bulk `refill_cleared_by`).
- A person edits a cell Auto-fill wrote: later scans never overwrite it (CAS on `updated_by`).
- A round row (`<id>~2`): only that round's responses; official response only on the current row.
- The rule removed / column archived between passes: the pass writes nothing for it.
- Dates, N/A, and/or, INC2/INC3, fractions, URLs never match (golden negatives).

---

### Task 1: Detail reference scan

**Files:** Create `backend/detail_refs.py`; Test `tests/test_detail_refs.py`.

**Produces:** `find_refs(text: str) -> list[str]` (cleaned, in order, duplicates kept);
`scan(data: dict, *, start=None, end=None, official: bool = True) -> list[str]` (deduped, first
appearance; title, question, `responses` with `state == "submitted"` created in `[start, end)`,
`officialResponse` when `official`; HTML stripped via `inc3_log.plain_text`; never
`draftResponses`); `value(refs: list[str], limit=500) -> str | None` ("; " joined, whole refs up to
the limit, WARNING when cut).

- [ ] Golden test: positives `6/S7.236, 17B/S7.221, 2B2/S7.213, D/S7.207, 3/A8.52.01, 7/A0.0.0B,
  17F/S.206, 8/S9159, 19/S9`, `"17/ S7.303" -> "17/S7.303"`, `"8/S7.200." -> "8/S7.200"`,
  `"(6/S7.236)" -> "6/S7.236"`; negatives `04/28/26, 4/28/2026, N/A, and/or, INC2/INC3, w/ S7.2,
  3/4", https://x.com/a/S7.2, 1/2, A/B, s/b`; dedupe order; drafts ignored; round window; official
  only when asked; 500 cap.
- [ ] Implement; regex: detail `(?:\d[0-9A-Z]{0,3}|[A-Z])`, `\s*/\s*`, sheet
  `[A-Z]{1,2}[.-]?\d[0-9A-Z.]*`, left boundary `(?<![\w/.:])`, right boundary `(?![\w/])`, trailing
  `.`/`,`/`;`/`:`/`)` dropped. Case-sensitive dedupe (the golden set has no case duplicates).
- [ ] Commit `feat(autofill): detail reference scan`.

### Task 2: Migration 32, rule model, Files type, stores

**Files:** `backend/db.py`, `backend/internal_columns.py`, `backend/store.py`, `backend/pg_store.py`,
`tests/fakes.py`, `tests/test_store_contract.py`, `tests/test_internal_columns.py`,
`backend/app_internal.py` (PATCH `autofill`, column JSON).

**Produces:**
- Migration 32: `ALTER TABLE internal_columns ADD COLUMN autofill jsonb`; type check widened with
  `'files'` (DROP/ADD CONSTRAINT NOT VALID + VALIDATE); `CREATE TABLE internal_autofill_dismissed
  (project_id, column_id, item_id, value text, dismissed_at, dismissed_by, PK all four)`; in
  `DATA_TABLES`.
- `ic.TYPES` + `"files"`; `validate_value` files: list ≤ 50 of `{src:"acc", ref:str 1-1000,
  name:str 1-255}`, deduped by ref, `[] -> None`; `display_value` files: names "; ".
- `ic.check_autofill(column: dict, rule) -> dict | None` (codes `autofill_bad_rule`,
  `autofill_wrong_type`, `autofill_project_scope`, `autofill_rfi_only`); `plan_column_update(...,
  autofill=UNSET)`; audit before / after `autofill` when it changed; `COLUMN_FIELDS` + `autofill`.
- Store: `update_internal_column(..., autofill=UNSET)`; `set_internal_values_bulk(...,
  refill_cleared_by: str | None = None)` (None: today; else a null row is refilled only when its
  `updated_by` equals it); `update_autofilled_values(pid, *, column_id, items: [(item, value,
  expected_version)], by, by_name, audit_run) -> {"written", "skipped", "locked"}` (CAS: version
  equal AND `updated_by == by`; value None clears; per-cell `cell` notify, one
  `internal_values_autofill_updated` audit); `internal_cells_meta(pid, column_id) -> {item: {value,
  version, updatedBy, updatedAt}}` (tombstones included); `dismiss_autofill(pid, *, column_id,
  item_id, values, by)`; `autofill_dismissed(pid, column_ids, item_ids) -> {(col, item): set}`;
  `rfi_ids_changed_since(pid, since) -> list[str]` (rfis / rfi_derived row_updated_at,
  rfi_rounds.updated_at).
- [ ] Contract tests for each method (both stores), migration list `..., 28, 30, 32]`, files
  validation unit tests, PATCH route tests; then implement; fast suite + Postgres variants; commit.

### Task 3: Fill pass

**Files:** Create `backend/autofill.py`; modify `backend/sync.py` (after `plan_rounds`),
`backend/app_internal.py` (PATCH with a rule change starts `autofill.start_background`),
`backend/store.py` (`VIEW_GENERATION_SKIP_CONFIG`). Test `tests/test_autofill.py`.

**Produces:** `rule_hash(rule) -> str`; `item_rows(store, pid, ids) -> list[(item key, StoredRfi,
RoundView|None, derived)]`; `compute(rule, row, view, derived) -> value | None`;
`run_pass(store, pid, *, full_columns=(), run=None, now) -> dict counts` (columns with a rule; full
for a column whose rule hash changed or in `full_columns`, else ids from
`rfi_ids_changed_since(state.since)`; empty / auto-cleared cells -> bulk fill with
`refill_cleared_by=AUTOFILL_BY`; cells last written by Auto-fill whose value differs ->
`update_autofilled_values`; state written to `autofill_pass`); `start_background(store, pid,
column_id)` (daemon thread, waits for the sync lock up to 5 min, runs the column full).
- [ ] Tests: fills empty only; skips locked; person-cleared stays empty; auto-cleared refilled;
  auto value updated when output changes, person value never; round rows; attachments rule per
  round (files without response -> round 1); incremental vs full on rule change; audit row;
  `view_generation` unchanged across a pass; sync run calls it (counts `autofilled`).
- [ ] Implement; commit.

### Task 4: Suggestions

**Files:** `backend/autofill.py` (`suggestions`), `backend/views.py` (`_view_rows` after the overlay),
`backend/app_internal.py` (`POST /views/{view}/internal-values/dismiss`, `edit_internal`), detail
values route (`suggest` per field). Test `tests/test_autofill_suggest.py`.

**Produces:** row key `_suggest = {nya key: [values]}` only for rule columns whose cell a person
wrote; loose compare `fold_ref` (case, whitespace, separators); Files compared by ref; cache keyed
(pid, column, item, row version, rule hash), LRU 20k.
- [ ] Tests (diff, loose compare, dismissed gone, auto-written cells get none, accept = normal PUT);
  implement; commit.

### Task 5: INC 3 log: Reference detail and SSK# Files

**Files:** `backend/log_layouts.py`, `backend/app_internal.py` (`listed` with type),
`frontend/src/lib/inc3LogExport.js`, `frontend/src/lib/internalColumns.js` (display files),
tests both sides.

**Produces:** `HEADER_ALIASES["Detail Ref"] = ("Reference detail",)`; `PRESET_NAMES = {"Detail
Ref": "Reference detail"}`; `LogLayout.column_wins = {"SSK#": {"type": "files"}}` (matched only to
a Files column, never preset; when mapped its value always wins, also blank: names without
extension joined "; "); layouts JSON `columnWins`.
- [ ] Tests; implement; commit.

### Task 6: Excel import of "Detail Ref"

**Decision:** a new CLI `backend/log_text_import_cli.py` reusing `engr_backfill_cli`'s workbook
reader (generalized: `read_log(path, sheet, value_headers=ENGR_HEADERS)`), `round_infos`,
`_plan_round_rows` and the run/report/audit shape; the Person planning, aliases and merge rules of
`engr_backfill_cli` don't apply to text, so a text mode inside it would branch most functions.

`python -m backend.log_text_import_cli --project <id> --xlsx <file> [--sheet RFIs] [--header
"Detail Ref"] [--column "Reference detail"] [--confirm --by <upn>]`: empty cells only (bulk, person
identity = `--by`), several log rows of one RFI listed as one row: distinct texts joined "; ";
review rounds as the Engr backfill; stored value different = conflict (listed); exit 0 / 1 / 2 as
the Engr backfill; audit `log_text_import`.
- [ ] Tests (dry run, confirm, conflict, rounds, exit codes); implement; commit.

### Task 7: Frontend

**Files:** `frontend/src/lib/internalColumns.js` (files type, `fold`), `src/lib/autofill.js` (rule
words, suggestion helpers), `src/components/internal/FilesPicker.jsx` (cell editor + cell),
`internalColumnDef.js` (files column, `_suggest` hint via InternalCell), `InternalCell.jsx` ("+N"
hint, "Filled automatically" tooltip), `src/components/columns/NyaColumnsSection.jsx` (rule
section in the column edit dialog), `src/lib/api.js` (dismiss).
- [ ] vitest for helpers + dialog + cell hint + picker; lint; build; commit.

### Task 8: Docs

CLAUDE.md (Internal columns, CLIs, migration 32), runbook `docs/runbooks/autofill-columns.md`
(rollout: Excel import first, then the rule). Commit.
