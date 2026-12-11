# Live presence (frontend) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Each tab reports where it is in a view (focused table cell or open detail panel) and
shows where the others are: a colored outline + name tag on their cell and a "Here now" bar.

**Architecture:** Pure rules in `lib/presence.js` (state reducer, colours, CSS text, bar
entries, words). `useLiveView` opens the stream in every view (presence-only without NYA
columns), keeps the presence map from `presence` events (cleared at every `hello`) and counts
hellos. `usePresence` sends this tab's position (throttle 250 ms trailing, heartbeat 10 s while
visible and live, `leave` on view change and `pagehide`). `RFITable` draws outlines through one
generated `<style>` element (attribute selectors on AG Grid's `row-id` / `col-id`), so a
presence event never re-renders a row, and renders the bar in its top strip.

**Tech Stack:** React 19, AG Grid 36, Vitest + Testing Library (jsdom).

**Spec:** `docs/superpowers/specs/2026-12-11-live-presence-design.md`; backend contract in
`docs/superpowers/plans/2026-12-11-live-presence-backend.md` and `backend/app_live.py`.

## Global Constraints

- Sends: at most one per 250 ms per tab (trailing send keeps the latest); heartbeat every 10 s
  while visible and the stream is `live`; none while hidden; `pagehide` -> `{leave: true}` via
  `postNoContent(..., {keepalive, fireAndForget, cachedToken})`.
- Body `{session, item, label, column, where: "table"|"panel"}`; item / column 1-96 of
  `[A-Za-z0-9_:.~-]` else null; label 1-40 printable (cut to 40) else null.
- Clear the presence map at every `hello`; re-send own position after every `hello`.
- No ids on screen: names ("A teammate" without one), row labels (`numberLabel`), column headers.
- Own other tabs: bar only ("You (other tab)"), no outline. Lock chip wins: no name tag on a cell
  someone else holds a lock on (the outline stays).
- Live off / no stream: no presence UI, no sends.
- Do not edit `PersonTally.jsx`, `SyncStatus.jsx`, the header; `MainPage.jsx` only the wiring.

## Review Focus

- A view switch must not leave a ghost: `leave` for the old view, map cleared (stream reopens).
- A person on a row not in the current list (other group, filtered out, tally filter): bar only,
  "not in this list"; clicking does nothing harmful.
- Names with quotes / backslashes / newlines must not break or inject into the generated CSS
  (every character outside `[A-Za-z0-9 _+-]` hex-escaped).
- A view with no NYA columns (`internalReadAt` absent) still opens the stream (no `since`).
- Pagination (20 a page): click on a chip goes to the row's page before scrolling.

---

### Task 1: pure rules (`frontend/src/lib/presence.js`)

**Files:** Create `frontend/src/lib/presence.js`, test `frontend/src/lib/__tests__/presence.test.js`.

**Produces:**
- `PRESENCE_THROTTLE_MS = 250`, `PRESENCE_HEARTBEAT_MS = 10000`, `PRESENCE_PALETTE` (8 entries
  `{outline, bg, text}`), `personColor(person) -> entry` (8-hex -> int mod 8; bad -> palette[0]).
- `initialPresence = {}`; `presenceReducer(state, action)`: `clear`; `event {data}` (entries,
  `leave` removes, a snapshot replaces); latest update last in key order.
- `presenceBody({session, item, label, column, where}) -> body` (shape-cleaned per constraints).
- `cellPresence(state, numberKey) -> Map<"item|column", entry[]>` (panel -> number column, no
  otherTab).
- `presenceCss(state, {numberKey, locks, colors}) -> string`.
- `barPeople(state) -> [{person, name, entry, you}]` one per person, latest entry; own other
  tabs one entry with `you: true`.
- `presenceInitials(name)`, `presenceTip({name, you, label, noun, columnName, where, inList})`.

- [ ] Tests: reducer (snapshot replaces, entries add/update, leave removes, clear); colour
  stable + in palette; body cleaning (bad key -> null, label cut); css escaping of a name with
  `"` `\` newline, otherTab excluded, panel -> number column, "+N", lock hides the tag; bar
  grouping; tip words (`"Ana Ruiz · RFI 06090 · Engr"`, `"on RFI 06090"`, `"not in this list"`).
- [ ] Implement; `npx vitest run src/lib/__tests__/presence.test.js`; commit.

### Task 2: stream (`useLiveView`)

**Files:** Modify `frontend/src/hooks/useLiveView.js`, test `hooks/__tests__/useLiveView.test.js`.

- New prop `rowsLoaded` (server rows of this view are loaded): the stream opens on `readAt` or
  `rowsLoaded` (`since` null). `presence` events -> reducer; `hello` -> `clear` + `helloSeq + 1`.
  Returns `presence`, `helloSeq`; cleanup clears both.
- [ ] Tests: opens without readAt when rowsLoaded; presence entries / leave / snapshot; hello
  clears and bumps helloSeq. Implement; run; commit.

### Task 3: sender (`hooks/usePresence.js`)

**Files:** Create `frontend/src/hooks/usePresence.js`, test `hooks/__tests__/usePresence.test.js`;
add `sendPresence(api, viewId, body, opts)` to `lib/api.js`.

- `usePresence({api, viewId, session, status, helloSeq, doc?, win?}) -> {setTable(pos|null),
  setPanel(pos|null)}`; pos `{item, label, column}`. Panel wins while set.
- [ ] Tests (fake timers): no send until live; 5 moves in 100 ms -> 1 now + 1 trailing with the
  latest; heartbeat at 10 s; hidden -> none; resend on helloSeq; panel body; pagehide keepalive
  leave; view change -> leave for the old view. Implement; run; commit.

### Task 4: table + wiring

**Files:** Modify `components/RFITable.jsx` (props `presence`, `onPresence`), create
`components/PresenceBar.jsx`, modify `pages/MainPage.jsx` (wiring only), test
`components/__tests__/rfiTable.presence.render.test.jsx`.

- `onCellFocused` -> `onPresence({item, label, column})`; `<style>` from `presenceCss`; bar
  chips (button, initials, colour, `title` tip) click -> page, scroll, `flashCells`.
- [ ] Tests: bar shows chips + tips, not-in-list, You (other tab), style text, focus sends.
  Implement; full checks; commit.

### Task 5: docs + browser check

- Runbook `docs/runbooks/live-updates.md` presence section (what the UI shows), CLAUDE.md live
  paragraph. Two Playwright contexts (dev sign-in) on one view if the local stack runs.
