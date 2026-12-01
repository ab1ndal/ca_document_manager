# RFI detail panel — design (2026-12-01)

Roadmap: remaining-tasks items 3 (truncated question in the cell), 8 (click-to-open detail panel)
and part of 9 (attachment file list, computed days open / overdue).

## Problem
Table cells clamp the question (4 lines) and responses (3 lines); there is no way to read a whole
RFI in the app. View rows only carry the columns the increment config asks for, so the table row is
not a reliable source for the full RFI either.

## Decisions
1. **One read-only, DB-only route**: `GET /api/projects/{pid}/rfis/{rfi_id}` with
   `project_access("view")`. It reads the stored RFI (`Store.get_rfi`) and its derived data
   (`Store.get_rfi_derived`); it never calls ACC (sync-only-when-active rule: no new request-path
   ACC calls, no new polling). Unknown id, an RFI of another project, or an RFI deleted in ACC ->
   404 `{"error": "not_found"}` via the existing `NotFound` handler. Access follows
   `project_access`: a non-member of an active project gets 403 `forbidden`, an archived project
   is 404 for non-admins. No store/SQL changes.
2. **Access boundary = the project**, not the table scope: any stored, non-deleted RFI of the
   project is readable by anyone with `view` on it. The table scope (open RFIs assigned to the
   connected account) is a filter that will become configurable; a panel left open on an RFI that
   just closed keeps working.
3. **Payload** (`ViewService.rfi_detail`):
   `{rfi, typeName, customFields: [{label, value}], receivedByNyaAt, attachmentNames, hasDetail}`.
   - `rfi`: the stored RFI with custom attributes removed and locations resolved to names
     (`flatten_custom_attributes`). People stay as ACC user ids; the frontend resolves them with
     the same `/lookups` names the table uses (one naming path; unknown -> "Unknown user").
   - `typeName`: from the synced `rfi_types` config; `null` when unknown (never the id).
   - `customFields`: only attributes with a known name (field list + learned export labels) and a
     value; option ids -> labels; unknown option ids read "Unlabelled option". Unnamed attributes
     are hidden (no-IDs rule). Order: field-list order, then learned names alphabetically.
   - `receivedByNyaAt`: same rule as the view column (activity time, else openedAt/createdAt).
   - `attachmentNames`: stored file names, or `null` when the folder has not been read yet.
4. **Panel UI**: a right-side sheet (Radix Dialog, modal) opened by clicking a table row or
   pressing Enter on a focused cell (AG Grid `onCellKeyDown`), and from the Needs review /
   Accepted / Rejected lists, where each row's title is a link-style button (the list's
   Accept/Reject/Undo buttons are unchanged). Modal because the brief asks for a
   focus trap + Esc; to keep review flow fast, Previous / Next buttons (plain buttons, no hidden
   shortcuts) step through the list the RFI was opened from. Focus returns
   to the element that opened it (`useReturnFocus`).
   Sections, in reading order: header (RFI #, status, New/Updated, title), key facts (due + overdue,
   days open, created, received by NYA), question (full text, pre-wrap, ~72ch), responses (full
   text, newest first, author name, date, status), official response / suggested answer when
   present, people, details (type, priority, discipline, category, impacts, reference, locations,
   custom fields), attachments (names + Download, `export` permission, via the existing
   project-scoped `download-zip` allow-list), history (dates we store: created, received by NYA,
   answered, closed, last updated).
   The panel shows the row it was opened from at once and replaces it with the fetched detail
   (show, then refresh); fetch errors show inline with Retry and keep the row data visible.
4a. **Decide from the panel** (user requirement 2026-12-01: "For any review RFI, we should be able
   to click and open detailed view of RFI so that we can make a better decision"). Every RFI in
   the review pile (Needs review, Accepted, Rejected lists) opens the panel. In an increment view
   a bottom bar shows where the RFI sits (Needs review / Accepted into / Rejected from this
   increment / Included automatically), why (classifier reason and matched-by, worded by
   `reasonLabel` / `matchedByLabel`, no raw codes), "Signals changed" for stale decisions, and the
   same choices as the list: Accept + Reject for review, Undo for accepted/rejected, none for
   automatic inclusion. It calls the same `useView.decide` (optimistic, conflict handling,
   per-row pending). Buttons need `decide`; cached/offline data pauses them with a note;
   without `decide` the bar is view-only. The panel follows the RFI's live row, so after a
   decision the bar updates in place (the RFI stays open; Previous/Next moves on).
5. **Computed values** (frontend, pure `lib/rfiDetail.js`): days open = whole days from
   `openedAt || createdAt` to `closedAt` (closed/void) or now; due state from the calendar due date
   vs today in PT: `overdue N days` only while the RFI is pending (status open*/submitted; a
   draft has no real due date yet, so it is never overdue), otherwise `due today` /
   `due in N days` / none.
   Priority and cost/schedule impact enums are worded (`TBD`, `N/A`, else humanized, e.g.
   `notApplicable` -> "Not applicable"); raw codes are never shown.
5a. **Messages and focus while the sheet is open**: the modal hides everything outside it from
   screen readers and closes on outside clicks, so the page's toasts (decision and download
   errors included) render inside the sheet while it is open (live region) and the page copy is
   hidden. Each open/step fetches fresh detail (no earlier result or error is reused). On close
   focus returns to the opener, or, when it is gone (review row moved after a decision, grid
   cell re-rendered), to the grid's focused cell, the Needs review heading or the results heading.
6. **Deep link**: not in this cut (optional in the brief). The panel is keyed by RFI id, so a
   `?rfi=` param can be added later without API change.

## Gaps (recorded in remaining-tasks item 9)
- **Comments** are not synced (only `commentsCount`). The panel says "N comments in ACC — not shown
  here yet". Needs a sync-time crawl like the activity log (no request-path ACC call).
- **Activity history**: the activity crawl stores only its signature and the received-by-NYA time,
  not the entries. The panel shows a history built from stored dates; a full log needs the crawl to
  persist entries (store + PG SQL change).
- **Ball-in-court**: not computed; ACC exposes no ball-in-court field in what we store. "Assigned
  to" is shown under People.
- **Download**: `download-zip` zips only the first file of the folder (existing behaviour); with
  more than one attachment the panel says so next to the button.
- Draft responses are stored but not shown (they are unpublished text).
