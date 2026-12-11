# Live presence: see where everyone is in a view

Date: 2026-12-11. Status: draft for approval. Approach A picked by the user.

## Why

Several NYA people work the same log (an RFI or submittal view) at once. The user wants to (1) avoid
overwriting someone else's edit and (2) clearly know where everyone is on the log. (1) is already
guaranteed: every NYA cell save is a compare-and-set on the row version, and cell locks stop two people
typing in one cell (`docs/runbooks/live-updates.md`). What is missing is (2): seeing colleagues' positions
*before* anything collides, the way Google Sheets shows other people's cursors.

## Goals

- In a view's table, every other person with the same view open shows as a colored outline on the cell
  they are on, with their name tag; an "Here now" avatar bar above the table lists them, click one to
  scroll to and flash their cell.
- Someone with the detail panel open counts as "on RFI 06090" (avatar bar tooltip; outline on that row's
  RFI# cell).
- Updates reach others within about a second; a closed tab disappears within 30 s (normally at once).
- Works across API instances, like live updates.

## Non-goals

- Presence across views (INC 3 user not shown in INC 4, even on the same RFI). Possible later.
- Presence outside the table / detail panel (setup, dashboard, admin).
- History of who was where (nothing is stored; nothing audited).
- Following / spectating someone, chat, comments.

## Anti-goals (a failure even if it works)

- Presence that writes to the database per move or shows up in `view_generation` (would rebuild views).
- Presence that blocks anyone (it never locks; locks stay for actual edits, taken at first input per the
  grid-editing design).
- Leaking anything to people who can't open the project / view (the stream's own access check gates it).
- Noticeable load: a team scrolling with the keyboard must not flood `pg_notify` or the browsers.

## Constraints (from the code)

- Live fan-out exists: `LiveHub` (`backend/live.py`) per process, one `LISTEN cadocmgr_live` connection,
  SSE streams per tab session + view (`GET .../views/{view}/live`, `frontend/src/hooks/useLiveView.js`).
  Every process hears every NOTIFY, so each process can hold a complete in-memory presence map.
- NOTIFY payloads are compact keyed JSON, capped at `PAYLOAD_MAX_BYTES = 1000`, validated by kind in
  `cell_locks._REQUIRED` / `encode` / `decode`. Names capped at `NAME_MAX = 120`.
- Streams: one per tab session + view, `: ping` every 15 s, `bye` after 8-12 min then reconnect with a
  cursor; `LIVE_UPDATES=0` turns everything off.
- Row keys are the only item ids in the UI (RFI round keys `<id>~<n>`, submittal revision keys
  `<sid>~<r>`); presence uses row keys, never builds them.
- People are named by stored display name only (as lock chips do), else "A teammate".

## Design

### Browser → server

`POST /api/projects/{pid}/views/{view}/presence` (`view` access), body
`{session, item: <row key> | null, label: <row label> | null, column: <column key> | null, where: "table" | "panel"}`;
`label` = the sender's own `numberLabel(row)` ("06090", "4487.1 (reopened)", "03 30 00-12 rev 2"), max 40
characters, printable text only, display-only (receivers can't turn a row key into a number for rows they
haven't loaded; the server never reads the row to check it; a teammate with view access could send a
wrong label, accepted as low risk). *Builder-check call, 2026-12-11.*
`item: null` = "in the view, no cell". Answers 204. Refused like the stream (503 `live_off`).

- The tab sends when its focused cell (or open panel RFI) changes, **throttled to at most one send per
  250 ms** (trailing send keeps the latest), plus a **heartbeat every 10 s** while the tab is visible and
  the stream is open. Hidden tab (`visibilitychange`): no heartbeat (it ages out). `pagehide`: one
  `{leave: true}` send via `fetch(..., {keepalive: true})`.
- Server: validates (session format, item / column lengths and shape, not that the row exists: cheap and
  never a DB read), rate-limits per session (token bucket, e.g. 8/s; over the limit dropped, still 204),
  then `pg_notify('cadocmgr_live', encode("presence", ...))`. Nothing written to any table.

### Server → browsers

- New NOTIFY kind `presence` (`cell_locks`): project, view, session hash (never the raw session), holder
  hash (for "you in another tab"), display name, item, column, where, leave flag, time. Must stay under
  1000 bytes (long keys are already bounded).
- Each `LiveHub` keeps `presence[pid][view][session_hash] = entry` from every presence NOTIFY it hears
  (also those for views it has no subscriber on, so a new subscriber gets a full snapshot), dropping
  entries 30 s after their last update and on `leave`.
- Fan-out: to subscribers of that project + view, except the sender's own session, as SSE `presence`
  events, **batched per 100 ms** per view (only the latest entry per session).
- A new stream gets a `presence` snapshot right after its catch-up. A stream that closes sends `leave`
  for its session (the close sweep already exists for locks).
- Listener down / reconnect: presence map is cleared and re-learned from heartbeats (no catch-up for
  presence; within 10 s everyone reappears).

### Every view, NYA columns or not (user decision, 2026-12-11)

Today the browser opens the stream only when the rows carry `internalReadAt`, i.e. the view has NYA
columns (`useLiveView.js:69`, `views.py:3460`). Presence must work in every view ("All RFIs", "All
submittals", custom views without NYA columns): the stream opens in every view; without NYA columns it
runs **presence-only** (no cell / lock catch-up cursor needed: `since` absent, no `cells` replay; the
backend already accepts a stream covering zero columns, `app_live.py:170-194`). Re-check stream counts
against `LIVE_MAX_STREAMS = 300` / `LIVE_MAX_SESSIONS_PER_USER = 8` (one stream per tab + view, as today)
and update `docs/runbooks/live-updates.md`.

### UI

- Color per person: from the holder hash into a fixed palette of ~8 accessible outline colors (same
  person = same color on every screen; collisions acceptable).
- Outline: a 2 px colored border on the cell + a small name tag on its top edge (first name, or
  initials when the column is narrow). Several people on one cell: stacked tags, "+2".
- Own other tabs are shown as "You (other tab)" in the avatar bar only, no outline.
- Avatar bar above the table: initials chips in person colors, tooltip "<name> · RFI 06090 · Engr"
  (labels via `numberLabel`, column header name, never ids). Click = scroll + flash the cell.
- A person on a row filtered out / not in the current group: avatar bar only, tooltip says
  "not in this list".
- When the cell someone is on is also locked by them, the lock chip wins (outline stays).

### Ops

- Admin health `live`: presence entries held, presence events in / out per hour, dropped by rate limit.
- `LIVE_UPDATES=0`: route 503, no UI.
- No new env var unless load testing shows a need (then `PRESENCE=0` kill switch).

## Approaches (decided)

- **A. Cell-level presence on the live stream — picked.** Only option that shows exactly where each
  person is; reuses the existing plumbing; no storage.
- B. Row-level only: same plumbing, coarser display; a subset of A, too coarse for a log where people
  split columns of the same RFI.
- C. Lock on focus: writes on every click, blocks people from cells others only look at, conflicts with
  one-click edit. Rejected.

## Open for the builder

- Exact palette and tag styling (follow existing chip styles, `LockChip.jsx`).
- Throttle / heartbeat numbers may be tuned after a load test (keep: ≤ 4 sends/s per tab, age-out 30 s).
- Whether the outline layer is an AG Grid `cellClassRules` + CSS variable or an overlay; must not
  re-render whole rows on every presence event.

## Depends on

The grid-editing release (`2026-12-11-grid-editing-and-columns-design.md`) ships first: one-click edit and
lock-at-first-input change what "where someone is" means.

## Tests

- `cell_locks`: encode / decode `presence`, size cap, field validation.
- `LiveHub`: map update, age-out, leave, snapshot on subscribe, own session excluded, batching, listener
  down clears; per-session rate limit.
- Route: access (403 / 404 as the stream), 503 when off, 204 + notify on valid body, 400 on bad shape.
- Frontend: throttle + heartbeat + pagehide; outline and avatar bar rendering from events; color
  stability; filtered-out person shown in bar only.
