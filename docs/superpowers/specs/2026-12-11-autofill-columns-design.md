# Auto-filled NYA columns: Detail Ref (text scan) and Files (SSK#)

Date: 2026-12-11. Status: draft for approval. Approach A picked by the user.

## Why

NYA's team fills two log columns by hand:

- **Reference detail** (the app's project-wide NYA Text column; "Detail Ref" is only its header in NYA's
  Excel log, and that name is retired in the app): every drawing detail an RFI mentions ("6/S7.236; 12/S7.001"). The team uses
  it to pull the RFIs that touch their scope. Typed by hand, it gets mistyped or missed, and a missed value
  hides an RFI from the person whose scope it touches.
- **SSK#**: the sketches (SSK files) that go with an RFI. Today the INC 3 log export derives it from ACC
  attachment names, as text, with no link, and nobody can correct it.

Later the user wants natural-language search over RFIs / submittals; clean, complete Detail Ref values feed
it. This design is the groundwork, not that search.

## Goals

1. An NYA column can carry an **auto-fill rule**. A server pass computes each item's values from ACC data
   and fills **empty cells only**. People can edit any cell; filled cells are never overwritten.
2. When the rule later finds values a filled cell lacks, the cell offers them as a **suggestion** ("2 new
   found" → Add); never added silently.
3. Rule "detail references" on a **Text** column: every `<detail>/<sheet>` reference in the RFI's title,
   question and responses, **as written** (no typo fixing: `17F/S.206` stays), de-duplicated, joined `"; "`
   in order of first appearance.
4. New NYA column type **Files**: a cell holds a list of file links; click a file to download it. Rule
   "ACC attachments whose name contains X" (SSK# = contains "SSK"). Picker: the item's ACC attachments.
5. INC 3 log export: **SSK#** comes from the view's SSK# Files column (file names, extension dropped, `"; "`);
   a view without one keeps today's attachment-name rule. **Detail Ref** exports the stored text as today.

## Non-goals

- Natural-language search, embeddings, any LLM call. (This design needs none: the scan is deterministic,
  nothing leaves Azure.)
- Reading details out of PDFs / drawings / sketches (text fields only).
- Azure File Share as a Files source: next phase (below), designed separately.
- Submittals: rules are RFI-only in this release (the model is kind-agnostic; submittals follow once the
  RFI version proves out).
- Normalizing / validating sheet numbers against a drawing index.

## Anti-goals

- Overwriting anything a person typed or cleared on purpose (see "cleared cells" below).
- A rule pass that rebuilds view groups or moves `view_generation` (NYA values are not a view input; keep
  it so).
- Noise that trains people to ignore the column: dates, "N/A", "and/or", "INC2/INC3" must never match.

## Constraints (from the code)

- NYA values: `internal_columns` / `internal_values` (migration 18), compare-and-set per cell, overlay per
  request after the group cache (`internal_overlay.overlay`), cell locks + live events (migration 24).
- Bulk fill exists: `Store.set_internal_values_bulk(pid, column_id=, items=[(item id, value)], by=,
  by_name=, audit_run=)` — empty cells only (no row → version 1; a cleared tombstone → version + 1), skips
  locked cells, one audit row, one `columns` live notify, ≤ 5,000 items per call.
- Sync runs a DB-only pass at the end of each run under the sync lock (`rounds_pass`,
  `backend/sync.py:508`).
- Attachments: `rfi_derived.attachment_names` (folder names = download identity) and `attachment_files`
  (per file: `file`, real `name`, `responseId`, ...); shown names via `attachments.shown_names`; one file
  downloads through `POST .../rfis/{id}/attachments/file` with an opaque `ref` resolved against a fresh
  folder listing (`backend/app.py:1776`).
- Responses: `data.responses[]` with `text`, `state` ("submitted"), `createdAt`; `officialResponse`;
  `draftResponses` (not final).
- Row keys: round rows `<id>~<n>` (`rfi_rounds.row_key`); NYA values are keyed by row key.
- Column types are a closed set (DB check `internal_columns_type_check`; `internal_columns.py`).

## Design

### Rule model

`internal_columns.autofill` (new nullable jsonb, migration N, expand-only):

- `{"rule": "detail_refs", "v": 1}` — Text columns only.
- `{"rule": "attachments", "v": 1, "contains": "SSK"}` — Files columns only; `contains` 1-40 chars,
  case-insensitive substring of the shown name.

Set / cleared in the column edit dialog ("Fill automatically" section) by whoever may edit that column's
definition; versioned like other column edits; audited (`internal_column_updated`, before / after rule).
Saving a rule queues a fill pass for the project at once (background, not waiting for the next sync).

### Detail reference scan (`backend/detail_refs.py`, pure)

- Sources, per row: title, question, every response with `state == "submitted"` (round rows: only the
  responses created inside that round's window; title + question on every round row), `officialResponse`.
  Never `draftResponses`.
- Pattern: `<detail>/<sheet>`, optional spaces around `/`. Detail: starts with a digit (`6`, `17B`, `2B2`)
  or is a single letter (`D`), ≤ 4 chars. Sheet: 1-2 letters, then optional `-`/`.`, then a digit, then
  digits / dots / letters (`S7.236`, `A8.52.01`, `A0.0.0B`, `S9159`, `S.206` allowed via the "optional `.`"
  — builder confirms it still matches; `S9`). Word boundaries on both ends.
- Must not match: dates (`04/28/26`), `N/A`, `and/or`, `INC2/INC3`, `w/ S7.2`, URLs, fractions (`3/4"`).
  These go in a golden test of real (anonymized) RFI sentences, positives and negatives.
- Output text as written, except: whitespace around `/` removed; one trailing `.`/`,`/`;`/`:`/`)` removed.
- De-duplicate on that cleaned form (case-sensitive: `S7.2` vs `s7.2` are different as written; builder
  may fold case if the golden set shows lowercase duplicates — note the call).
- Value: references joined `"; "`, first appearance order; empty → no value. If longer than the Text limit
  (500), keep whole references up to the limit and log a WARNING (rare; 03471 has ~10).

### Files column type

- New type `files` (DB type check widened; `internal_columns` validation, both stores, frontend mirrors).
- Value: ordered list (max 50) of `{"src": "acc", "ref": <folder file name>, "name": <shown name>}`;
  `src` leaves room for `"share"` later. Validation: shape and lengths only (the file can disappear from ACC
  later; the cell keeps it and shows "no longer in ACC" when the item's current names lack the ref).
- Cell: file names (extension kept in the cell, dropped in the log export), each a link that downloads
  through the existing attachment file route (`export` access, as today). Over 3 files: "+N".
- Editor (popup): checklist of the item's ACC attachments (shown names, response files grouped under
  their response, as the detail panel does) + the cell's current files; Save / Cancel. Same lock /
  compare-and-set / live path as every NYA cell.
- Attachments rule: files whose shown name contains `contains`; round rows get files whose `responseId`
  is a response in that round; files with no response go to round 1.
- Export (generic Excel): names joined `"; "`. INC 3 log SSK#: as Goal 5.

### The fill pass (`backend/autofill.py`)

- Runs: at the end of each sync run (after `rounds_pass`, same lock, DB only), and once after a rule is
  saved. For each non-archived column with a rule, for each listed item row in scope (RFIs NYA took part
  in): compute the value; fill empty cells through `set_internal_values_bulk` (batches ≤ 5,000;
  `by` = a fixed system identity, shown as "Auto-fill"; `audit_run` = the sync run id).
- **Cleared cells:** a cell someone cleared (a tombstone written by a person) is never refilled — the bulk
  fill's tombstone rule would refill it, so the pass skips items whose tombstone was written by a person.
  Builder: confirm the bulk API can express this, else add a parameter.
- Incremental: only items whose source changed since the last pass (RFI row version / attachment
  signature), plus all items once when a rule is saved. Full re-scan on a rule version bump (`v`).

### Suggestions

- On read, for rows whose cell is filled: suggested = rule output minus what the cell holds (per
  reference / per file). Computed in the overlay step, cached per (column, row version) — never stored,
  never a view input.
- Cell shows a small "+2" hint (editable users only); opening the cell lists them with "Add" / "Add all" /
  "Dismiss". Dismiss is per value and stored (so it doesn't come back): small table
  `internal_autofill_dismissed (project, column, item, value)`, not a view input.
- Accepting a suggestion is a normal cell save (lock, version check, audit).

### UI words

- Column dialog: "Fill automatically: Detail references from the title, question and responses" /
  "ACC attachments whose name contains [SSK]". Help: "Fills empty cells after each sync. Cells people
  edited are never changed; new finds show as suggestions."
- Cell tooltip on an auto-filled value: "Filled automatically from ACC on <date>" (from the audit `by`).

## Decisions after the builder check (2026-12-11)

User decisions:
1. **Untouched auto-filled cells keep updating.** A cell whose current value was written by Auto-fill (and
   no person since) is updated when the rule's output changes (compare-and-set on the cell version, only
   while `updated_by` is still the Auto-fill identity; same lock skip, audit, `cell` live events as a save).
   Once a person writes the cell it is theirs: new finds become suggestions. This needs a second write
   path beside `set_internal_values_bulk` (which fills empty cells only). Supersedes Goal 2's "filled cells
   only get suggestions" for auto-filled cells.
2. **Reference detail is one project-wide column.** The rule is set once; the pass fills every RFI NYA took
   part in (DB only, inside the sync lock, no view builds).
3. **Name:** the app column is "Reference detail"; "Detail Ref" is retired in the app. The INC 3 log
   preset creates / matches "Reference detail"; the log export writes it under the Excel header
   "Detail Ref" (the log file stays the same).
4. **Rollout order:** first a one-time import of "Detail Ref" from NYA's Excel log into "Reference detail"
   (a Text-column mode of the `engr_backfill_cli` approach: match RFI numbers as `reconcile-log`, fill empty
   cells only, dry run by default, written by the operator's identity = person-written), then turn the rule
   on: it fills cells the log left empty, and shows "+N" suggestions where the scan finds references a
   filled cell lacks; people can type more.

Calls (mine, the user may overrule):
- **Suggestions compare loosely**: a found reference counts as present when the cell has it ignoring case,
  whitespace and separators (`6 / s7.236` = `6/S7.236`); the value added is the scan's text as written.
- **INC 3 SSK# export**: when the view has an SSK# Files column it always wins, also for empty cells (empty =
  a person's choice or a round without SSK; a new column fills at once when its rule is saved). No fallback
  to attachment names then. SSK# becomes a layout team / overridable column so the export can map it.
- **File identity**: store the same opaque pair the download route uses (`attachments.file_refs` /
  `find_file`: name + which copy of that name), not the bare folder name.
- **Files on submittals**: RFI views only in this release.
- **Official response**: scanned on the current round row only, never on earlier round rows.

## Approaches (decided)

- **A. Auto-fill rule + server pass + suggestions — picked.** One stored value for table, export, filters,
  future search; people keep control.
- B. Computed read-only column (like "Received by NYA"): never stale, but not editable. Rejected (user:
  people must be able to edit).
- C. Fill in the browser when a cell opens: exports / filters / search miss unopened cells. Rejected.

## Next phase (not this release): Azure File Share as a Files source

User: the firm has an Azure File Share the app can connect to. Per project, Project setup gets "RFIs saved
in" / "Submittals saved in" folders (picked by browsing the share). The Files picker gets a "File share"
tab opening at that folder, navigating within the share. Server-side listing and streaming with the App
Service managed identity (needs IT: "Storage File Data Privileged Reader" on the share, and the share
name). Values `{"src": "share", "path": ...}`.

## Open for the builder

- Exact regex, proven by the golden set; case folding call.
- Suggestion cache placement in the overlay.
- Files editor layout (follow `PersonPicker` / `ComboList` patterns).

## Verification beyond tests

With the user's OK at the time (live, read-only): compare the scan's output with the Detail Ref values the
team already typed, report recall (typed refs the scan finds) and extras (scan refs not typed), RFI numbers
only. Tune the pattern before the first live fill.

## Tests

- `detail_refs`: golden positives / negatives (above), cleaning, de-dup order, round windows, drafts
  ignored, 500-char cap.
- Files type: validation, both stores (contract), export formatting, INC 3 SSK# from column + fallback.
- Fill pass: fills empty only, skips locked, skips person-cleared tombstones, incremental vs rule-save
  full pass, audit row, no `view_generation` change.
- Suggestions: computed diff, dismiss persists, accept = normal save.
- Frontend: rule section in the dialog, "+N" hint, suggestion list, Files cell + editor.
