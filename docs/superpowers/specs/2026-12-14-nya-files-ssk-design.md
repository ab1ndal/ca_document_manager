# SSK# = NYA's files, opened in a tab (design, 2026-12-14)

Asked by the user 2026-12-12/14 for the live project's SSK# Files column: "populate SSK list from the NYA
responses", "any attachment added by NYA, SSK in the name or not", "click opens it in a browser tab
without download, plus a download button". Column name stays "SSK#".

## Live data (read-only, the live project, 2026-12-12)

Files named SSK today: 2,817. On a response written by NYA 1,986; on ACC's official response 694;
no ACC record (old folder files, uploader unknown) 90; on another party's response 47. Not NYA's
(name lacks "NYA" and not NYA-added) about 21. 279 RFIs list the same SSK twice. NYA's own
non-SSK files (letters, markups, "NYA SK1" sketches): 58 more.

The rule below: 2,282 RFIs with files, 2,452 distinct files, at most 7 per RFI, and no RFI loses
an NYA-named SSK it shows today.

## Behaviour

### Rule (backend)

A new Files auto-fill rule `{"rule": "attachments", "v": 1, "from": "nya"}` (no `contains`). The
old `{"rule": "attachments", "contains": ...}` stays valid unchanged (other columns, rollback).

A file of the RFI is **NYA's** when any of these holds:

1. it is attached to a response written by NYA (response `createdBy` is NYA);
2. its uploader (`createdBy` of the attachment record) is NYA;
3. its shown name says NYA (the token `NYA` between non-letters, case folded) and its uploader
   is unknown (no ACC record) or not NYA (someone re-uploaded NYA's file, e.g. on the official
   response).

"NYA" = the connected ACC account + every person "What counts as NYA" counts (`NyaSet` users;
a taken-out person still counts for files dated before their removal day). Without a saved
"What counts as NYA" document: the connected account only.

Round rows as today: a response's file goes to the round its response falls in; a file of no
response (question files, old folder files) goes to round 1.

One file per folded name in a cell (letters and digits only, case folded); the copy kept is the
first by: 1, then 2, then 3, then ACC order. Cell order: as ACC lists the files. Max 50 files
(unchanged; live max is 7).

### Applying it (live project)

The rule change goes through the column PATCH (`edit_settings`, audited
`internal_column_updated`). Its background whole-column pass works as for any rule save: fills
empty cells, updates only cells last written by Auto-fill (compare-and-set, live events), never
changes a person-written cell (new finds show as `+N` suggestions), skips locked cells (retried).
Cells a person cleared stay empty.

### Opening a file (frontend)

In a Files cell (table) and the detail panel each file shows as:

- **its name**: click = opens the file in a new browser tab (the app fetches it with the user's
  token, then shows it from a blob URL typed by its extension). The tab opens at the click (no
  popup block) and shows "Opening <name>..." until the file arrives; an error closes it and
  shows the usual download error toast.
- **a download icon** next to it (`aria-label "Download <name>"`): saves the file, as the name
  does today.

Only types a browser shows safely open in a tab: PDF, PNG, JPEG, GIF, WebP, plain text. Any
other type (Office files, .msg, zip, HTML, SVG, unknown) is downloaded instead, both on the name
and the icon. SVG and HTML are never opened from our origin (script risk).

Each open or download is one call of the existing file route (audited as a download today;
unchanged).

## Out of scope

- No new route, migration or server-side content type.
- INC 3 log export: SSK# keeps writing the cell's file names (it now includes NYA's non-SSK files).
- Submittal files, the Azure File Share source, renaming the column.
- Excel review sheets of the SSK check (the earlier log vs ACC comparison) are not rerun.

## Tests

- `autofill.compute` with `from: nya`: NYA response file; NYA-uploaded question file; NYA-named
  file with no record; NYA-named file uploaded by the GC; GC file not named NYA (left out); same
  name twice (NYA copy kept); round split; no saved NYA doc = connection only; old `contains`
  rule unchanged.
- `check_autofill`: `from: "nya"` accepted, `from` other values / both `from` and `contains`
  refused.
- Frontend: name click opens a tab for a PDF and downloads a .docx / .svg; icon downloads;
  error closes the tab and toasts; keyboard (Tab to name and icon, Enter).

## Rollback

PATCH the column back to `{"rule": "attachments", "contains": "SSK"}`: the next pass rewrites
Auto-fill's own cells to the old rule.
