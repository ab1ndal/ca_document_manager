# Compact layout above the item table Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** About 5 rows above the RFI / submittal table instead of 11, without hiding status people need.

**Architecture:** Frontend only. Markup moves into small components (new `UserMenu`, `TableInfo`;
existing `SyncStatus`, `NoticeLine`, `PersonTally`) so `MainPage.jsx` and `RFITable.jsx` change by a
few lines each (another branch edits both). The table's top strip (help, legend, "Here now") leaves
`RFITable`: it renders `TableInfo` + `PresenceBar` through a portal into a slot `MainPage` puts at the
end of the Show row (no slot prop = rendered inline, as today, for standalone use).

**Tech Stack:** React 19, Vite, Tailwind, shadcn/ui (Radix popover / dropdown-menu), vitest + testing-library (jsdom).

**Spec:** `docs/superpowers/specs/2026-12-11-compact-layout-design.md`

## Global Constraints

- Plain words; never ids or codes on screen.
- Help text describes the current click model: one click edits an NYA cell, double-click opens the RFI / submittal, Tab moves.
- Tally open / closed remembered per user: `lib/uiPrefs.js` (`cadm-ui:<oid>:<name>`), name `tally-open`, default closed.
- Notice dismiss lasts the browser session (`sessionStorage`), per project + the notices shown (a new notice shows again).
- "Here now" keeps `role="group"` `aria-label="Here now"`.
- Narrow screens (< lg) may wrap, never to more rows than today. Submittals and the Dashboard keep working.
- Surgical diffs in `MainPage.jsx` / `RFITable.jsx`; no reformatting.

## Review Focus

- Tally filter active while collapsed: the filter pill (and its clear button) stays visible, so a filtered table is always explained.
- Full sync moved into the ⋯ menu: its confirm dialog still opens and runs; users without `canFullSync` get no ⋯ at all.
- Notices change after a dismiss (a new attention notice): the line shows again.
- Presence bar with the slot not yet mounted (first render): nothing rendered twice, no inline strip flash.
- Submittal pages: no tally, ⓘ legend shows the submittal states.

---

### Task 1: Avatar user menu in the header

**Files:** Create `frontend/src/components/UserMenu.jsx`; Modify `frontend/src/pages/MainPage.jsx` (header: name + Sign out -> `<UserMenu>`); Test `frontend/src/components/__tests__/userMenu.render.test.jsx`.

**Interfaces:** Produces `UserMenu({ name, onLogout })`: a round initials button (`aria-label` "Account: <name>"), dropdown with the name and "Sign out".

- [ ] Test: renders initials of "Ana Ruiz" ("AR"); opening shows "Ana Ruiz" and a "Sign out" item; selecting it calls `onLogout`.
- [ ] Implement (initials via `presenceInitials` from `lib/presence`), wire into the MainPage header.
- [ ] Run vitest, lint; commit.

### Task 2: Sync status in the title row, Full sync behind ⋯

**Files:** Modify `frontend/src/components/SyncStatus.jsx`, `frontend/src/pages/MainPage.jsx` (move `LiveStatus` + `SyncStatus` into the title row's right group); Test `frontend/src/components/__tests__/syncStatus.render.test.jsx`.

- [ ] Test: "Sync now" is a button; with `canFullSync` a "More sync actions" button opens a menu with "Full sync…", which opens the "Run a full sync?" dialog; without `canFullSync` no such button.
- [ ] Implement; `liveRegions` test keeps passing (status text only in the live region).
- [ ] MainPage render test: sync status ("Sync now") sits inside the title row (`data-testid="results-title-row"`).
- [ ] Commit.

### Task 3: Only-new (and Back with NYA) toggles in the Show row

**Files:** Modify `frontend/src/pages/MainPage.jsx` (move the "Table filters" group into the Show row); Test extend `frontend/src/pages/__tests__/mainPage.onlyNew.render.test.jsx`.

- [ ] Test: the "Only new and updated" button is inside the Show row (`data-testid="results-show-row"`).
- [ ] Move the markup; commit.

### Task 4: ⓘ popover with help + legend; presence bar in the Show row

**Files:** Create `frontend/src/components/TableInfo.jsx`; Modify `frontend/src/components/RFITable.jsx` (strip -> `TableInfo` + `PresenceBar`, portal into `toolsSlot`), `frontend/src/lib/internalEditing.js` (help text), `frontend/src/pages/MainPage.jsx` (slot div + `toolsSlot` prop); Tests `frontend/src/components/__tests__/tableInfo.render.test.jsx`, update `internalEditing.render.test.jsx`.

**Interfaces:** `TableInfo({ help, legend })`, trigger `aria-label` "How this table works"; RFITable prop `toolsSlot` (Element | null | undefined).

- [ ] Tests: popover holds the help text and every legend label; `editHelp("rfi")` says one click edits, double-click opens the RFI, Tab moves; submittal wording says "submittal".
- [ ] Implement; presence tests (`rfiTable.presence.render.test.jsx`) keep passing.
- [ ] Commit.

### Task 5: Tally collapsed by default, remembered

**Files:** Modify `frontend/src/components/internal/PersonTally.jsx` (`userId` prop, "Engineers" toggle), `frontend/src/lib/personTally.js` (words), `frontend/src/pages/MainPage.jsx` (`userId={me?.oid}`); Test `frontend/src/components/__tests__/personTally.collapse.render.test.jsx`.

- [ ] Tests: chips hidden by default with the headline shown and a toggle `aria-expanded=false`; clicking shows chips and writes `cadm-ui:u1:tally-open` = "1"; a fresh render reads it back open; with an active filter while closed the pill is shown.
- [ ] Implement; existing `personTally.render.test.jsx` updated to open first where it reads chips.
- [ ] Commit.

### Task 6: Notice line dismissible for the session

**Files:** Modify `frontend/src/components/NoticeLine.jsx` (`dismissKey` prop -> ✕ "Hide notices for this session"), `frontend/src/pages/MainPage.jsx` (`dismissKey={projectId}`); Test `frontend/src/components/__tests__/noticeLine.dismiss.test.jsx`.

- [ ] Tests: ✕ hides the line and stores in sessionStorage; re-render with same notices stays hidden; different notices show again; no `dismissKey` = no ✕.
- [ ] Commit.

### Task 7: Blank column header

- [ ] Reproduce in the browser (local DB) with the INC 3 log preset columns; name the mechanism; fix it where it lives with a test that fails without the fix. Report if not reproducible.

### Task 8: Browser check, docs, version

- [ ] Screenshots before / after at 1440x900 and 1280x800 (`/tmp/compact-layout-shots/`), rows above the table counted; header on one line at 1280.
- [ ] CLAUDE.md frontend lines (MainPage, SyncStatus, PersonTally, NoticeLine, UserMenu, TableInfo); `backend/VERSION` 2.17.0; vitest, lint, build green; commit.
