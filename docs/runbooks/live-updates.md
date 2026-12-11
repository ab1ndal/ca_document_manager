# Live updates and NYA cell locks

Operator notes for the live stream and the NYA cell edit locks (plan
`docs/superpowers/plans/2026-12-06-cell-lock-live-updates.md`). Code: `backend/cell_locks.py`
(pure rules), `backend/live.py` (hub + Postgres listener), `backend/app_live.py` (routes),
table `cell_locks` (migration 24). Frontend: `lib/liveStream.js`, `lib/cellLocks.js`,
`hooks/useLiveView.js`, `hooks/useCellLock.js`.

Git Bash: prefix `az` calls that take resource ids with `MSYS_NO_PATHCONV=1`.

## 1. What it does

- **Cell locks.** When an engineer opens an NYA cell (a NYA column of a view), the browser takes a
  20 s lease on it and renews it every 7 s. Everyone else sees "<name> is editing" and can't type
  there. The lock ends when the value is saved (the save deletes it in the same transaction), when
  the editor leaves the cell, after 30 s without typing (the value is saved; a countdown shows
  from 10 s idle), when the tab closes (`pagehide` release, else the stream-close sweep 10 s
  later, else the lease runs out after 20 s), or after 15 min without a save (max hold). Admins
  and PMs (`edit_settings`) can take over a lock; anyone can continue their own edit from another
  tab ("Edit here"). The per-cell version check (409 review) stays the guarantee for writers
  without a lock.
- **Live values.** Every NYA value write, lock change and NYA column / view change sends
  `pg_notify('cadocmgr_live', ...)` in its own transaction. Each API process has one `LiveHub`:
  one `LISTEN` connection on a daemon thread, a 2-connection `live` pool for its reads, and the
  Server-Sent Events streams of its browser tabs (`GET /api/projects/<pid>/views/<view>/live`).
  A saved value reaches every other open table and detail panel of that project within about a
  second. Values are an overlay on the view rows: a lock or a live value never moves
  `view_generation` or empties a view cache.
- **Catch-up.** A tab that reconnects sends its cursor (`since`); the server replays the NYA values
  changed since then (30 s lookback) and a full lock snapshot. A gap over 15 min or 2000 cells
  or an overflowing tab queue (500 events) sends `resync`: the tab quietly reloads its rows.
  While the server's `LISTEN` connection is down, its streams end (`bye{listener_down}`) and new
  ones are refused (503 `live_busy`); when it is back, tabs reconnect with their cursor and catch
  up as above.
- **Presence** (spec `docs/superpowers/specs/2026-12-11-live-presence-design.md`). Each tab
  reports its focused cell (or the RFI open in the detail panel) with
  `POST /api/projects/<pid>/views/<view>/presence` (`view` access; body `{session, item, label,
  column, where: table|panel, leave?}`; 204): at most one send per 250 ms, a heartbeat every
  10 s while visible, a `leave` on `pagehide`. The route checks access and shape only (never a
  row read; the view's visibility is re-read at most every 30 s per person and view), drops a
  position over 8 a second per session or 16 a second per person (all their sessions; per
  instance; still 204, counted) before any view read, never rate-limits a `leave` (one for a
  session with no entry sends nothing), leaves out a label it would not show (the position
  stays), and sends one `pg_notify` of kind `presence` on a **request** connection (never the
  `live` pool; a closed stream's leave waits at most 0.5 s for a connection, else the entry
  ages out). Each instance keeps at most 8 entries of one person in one view (a new one drops
  their oldest). Only a `leave` is compared by time (instance clocks may differ). Every
  instance's `LiveHub` keeps the presence of every project and view it hears, in memory only
  (nothing stored, no audit, never a view input, never a pre-warm), drops an entry after 30 s
  without a heartbeat, and sends the view's streams a `presence` event batched per 100 ms
  (never to the sender's own tab). A new stream gets a snapshot after its catch-up (only when
  someone is there; the tab clears its presence at every `hello`). A closed stream's session
  gets a `leave` 10 s later unless it came back (a reconnect after `bye` keeps the person shown).
  While the listener is down the map is cleared; heartbeats refill it within 10 s.
  The stream now opens in **every** view, NYA columns or not: a view without them runs
  presence-only (`hello.columns` empty, no `since`, no cells).
  **What people see** (`lib/presence.js`, `hooks/usePresence.js`, `components/PresenceBar.jsx`,
  `RFITable.jsx`): each other person in the view gets a 2 px outline in their colour (8 colours
  from the server's `person`, same person = same colour everywhere) with their first name on
  the cell they are on ("Ana +2" when several share it; no name when someone else holds that
  cell's lock: the lock chip names the editor); someone with the detail panel open is shown on
  that row's number cell. The outlines are one generated `<style>` on AG Grid's `row-id` /
  `col-id` attributes, so a presence event never re-renders a row. "Here now" in the table's
  top strip: one initials chip per person, tooltip "Ana Ruiz · RFI 06090 · Engr" / "on RFI
  06090"; click = go to their page, scroll and flash their cell; a row this list doesn't show:
  "not in this list", the chip does nothing. Your own other tabs: one "You" chip ("You (other
  tab)"), never an outline. The tab sends only while its stream is `live`, re-sends after every
  `hello`, and leaves the old view at once on a view switch. Live off (503 / no stream): no
  presence UI and no sends.

## 2. Kill switch

App Service setting `LIVE_UPDATES=0` (also `false` / `off` / `no`), then restart (about 1 min):

```bash
MSYS_NO_PATHCONV=1 az webapp config appsettings set -g projectfinder -n nya-cadocmgr-api \
  --settings LIVE_UPDATES=0
```

With it off no `live` pool or listener is opened, the stream and lock routes answer 503
`{"error":"live_off"}`, and value saves ignore lock rows (the version check still applies).
Browsers fall back silently: no lock chips, edits save as before, the table refreshes through
the existing path, and the stream is retried every 10 min. Unset it (or `1`) and restart to turn
it back on. The `cell_locks` table stays (expand-only); old rows run out by themselves.

## 3. Check a stream by hand (`curl -N`)

A bearer token for the API: `az account get-access-token --resource <ENTRA_API_AUDIENCE>
--query accessToken -o tsv` (works when the API's app registration accepts the Azure CLI as a
client), or copy one from the browser (DevTools, Network, any `/api/` request, the
`Authorization` header without `Bearer `). The `session` is any 16-64 characters of
`[A-Za-z0-9_-]`.

```bash
TOKEN=...   # never paste it into a ticket or a log
curl -N -H "Authorization: Bearer $TOKEN" \
  "https://<api host>/api/projects/<pid>/views/<view id>/live?session=opsCheck0000000001"
```

Expected: `event: hello` at once (with `locks`, `columns`, `now`), then a `: ping` line every
15 s while nothing happens, a `tick` every 60 s, and `event: bye` with `retry:` after 8-12 min
(`max_age`; the browser reconnects). A refusal comes as a status with a JSON body before any
stream byte: 401 (token), 503 `live_off`, 400 `bad_session`, 404 (project or view not visible),
403 (no access), 503 `live_busy` (300 streams on this instance), 429 `too_many_streams`
(8 sessions of one user on this instance).

Stream counts with presence: still one stream per tab (a tab shows one view at a time; a view
switch replaces the stream), but now every open tab has one, not only tabs on a view with NYA
columns. The caps stay: 300 streams per instance is far above NYA's team (a few dozen people,
a few tabs each); a person with more than 8 tabs open on one instance gets 429 in the 9th (that
tab is not live and shows no presence; it retries). Watch `subscribers` after the release.

Presence by hand: `curl -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type:
application/json" -d '{"session":"opsCheck0000000002","item":null,"where":"table"}'
"https://<api host>/api/projects/<pid>/views/<view id>/presence"` -> 204, and the `curl -N`
stream above (another session) gets `event: presence` with
`{"entries":[{"key","person","name","item","label","column","where","otherTab"}]}` (a leave:
`{"key","leave":true}`; a snapshot adds `"snapshot":true`).

## 4. Admin health

`GET /api/admin/health` (Admins) has a `live` part for the instance that answered:

| key | meaning |
| --- | --- |
| `enabled` | `LIVE_UPDATES` on and the hub running |
| `listener` | `listening` / `reconnecting` (Postgres connection lost, backing off 1-30 s) / `stopped` |
| `lastNotifyAgoS` | seconds since this instance last received a notify (null: none since start) |
| `subscribers`, `perProject` | open streams on this instance, in total and per project id |
| `events1h`, `resyncs1h`, `overflow1h`, `enrichFailures1h` | last hour on this instance: notifies handled, `resync` events sent, tab queues that overflowed, failed value reads (each becomes a `resync{gap}`) |
| `presenceEntries` | presence entries held in this instance's memory (every project; each instance holds them all) |
| `presenceIn1h`, `presenceOut1h`, `presenceDropped1h` | last hour on this instance: presence notifies heard, presence events sent to its streams, sends dropped by the per-session / per-person rate limits |
| `locksActive` | live lock rows in the database (every project, every instance) |
| `notifyQueueUsage` | `pg_notification_queue_usage()` (0..1; anything above ~0.01 means a listener is stuck) |

A part that can't be read is null (logged), never a failed answer. Logs: grep `live:` (listener
lost / reconnected, enrich or catch-up failures, closed streams' released locks).

## 5. Symptoms and causes

| symptom | likely cause | look at |
| --- | --- | --- |
| no `hello` | auth (401/403) or CORS (browser only: the origin is not in `FRONTEND_URL`) | the status and body from `curl -N`; the browser's Network tab |
| `hello` but no `: ping` every 15 s | a buffering proxy between browser and API | the stream sends `Cache-Control: no-cache, no-transform` and `X-Accel-Buffering: no`; check what sits in front of the app (front door, a VPN proxy) |
| tabs often not live / `listener` `reconnecting` | the listener keeps reconnecting: Postgres connectivity (network, firewall, server restarts, Entra token) | `listener`, the `live: listener connection lost` log lines, the server's `pg_stat_activity` |
| `overflow1h` > 0 | a tab can't read fast enough (slow network or a stalled tab) | usually harmless: the tab reloads once |
| locks never clear | the stream-close sweep, the stream or the `pagehide` release | `locksActive`; `live: released ... cell lock(s) of a closed stream` lines; a lease runs out after 20 s in any case, so a lock that stays longer is being renewed by an open tab |
| "X is editing" shows for minutes | an engineer is really editing (max hold 15 min) or a tab is left open on an editor | an Admin / PM can take over |
| nobody's presence shows | the stream is down for that tab, or the sends fail (Network tab: `presence` not 204) | `subscribers`, `presenceIn1h` |
| `presenceDropped1h` high | a tab sends faster than 8 a second, or one person's tabs together faster than 16 (a client bug; the throttle is 250 ms) | the frontend throttle |
| values reach other tabs only after a reload | the stream is down for those tabs (`subscribers`), or `LIVE_UPDATES=0` | `enabled`, `listener`, the browser status line ("Live updates are off for now") |

## 6. Scale-out

The live feature needs no configuration for more than one instance: all fan-out goes through
Postgres `LISTEN/NOTIFY`, so ARR affinity is not needed. Each instance holds a 2-connection
`live` pool and 1 listener connection (count them against the server's connection limit), and
the stream caps (300 streams, 8 sessions per user) are per instance. Scale-out itself is still
blocked by the in-process scheduler / pre-warm (`docs/deploy/azure.md`, "Notes and follow-ups").

## 7. Restarts and `bye{shutdown}`

On SIGTERM the server first ends every open stream with `event: bye` `{"reason":"shutdown"}` and
a random `retry:` of 1-8 s (so tabs don't all reconnect at once), then stops the listener and the
hub, then the pools. uvicorn's `timeout_graceful_shutdown` is **10 s**
(`backend/main.py:GRACEFUL_SHUTDOWN_SECONDS`): requests still running after that are cut (a cut
view load is retried by the browser). Browsers treat an abrupt end of the stream exactly like a
`bye`, so a hard kill only costs the reconnect backoff (1-30 s).

Whether App Service delivers SIGTERM to the Python process, and how long it waits before the
kill, is not documented. **Not yet measured** (release check, Task 9: `az webapp restart` with a
`curl -N` stream attached; record whether `event: bye` arrives or the connection resets, and the
time to the kill). Raise `GRACEFUL_SHUTDOWN_SECONDS` (up to 20) only if the measured grace is
longer than 10 s. Record the result here.

## 8. Two-browser test

Two people (or two browsers with two Entra accounts: an engineer and an Admin / PM), same project,
same view with a NYA column (e.g. INC 3 with an NYA text column):

1. Both open the view. The status line says "Live".
2. A clicks an NYA cell: B sees nothing yet (the table reserves a cell at the first input, not
   when its editor opens). A types. Within 1 s B sees "<A> is editing" on that cell; typing or
   Enter there gives the toast "<A> is editing this cell right now. Try again when they finish."
3. A saves (Enter). Within 1 s B sees the new value with a short amber ring and the cell is free.
4. A opens the cell again, types and stops. From 10 s idle a countdown shows; at 30 s the value
   is saved, "Saved. Others can edit this cell now." is announced, and B can edit.
5. A opens the cell and types; B (Admin / PM) presses Enter on it: "Take over from <A>?" -> Take over. B
   edits; A gets "<B> took over this cell. Your text is kept: Review."
6. A types in a cell, then closes the tab. B sees the cell free within ~10 s (at most 20 s).
7. A types in a cell in tab 1, then in the same cell in tab 2: "Editing in your other tab" -> Edit here.
8. Open the detail panel of the same RFI in B while A saves: the field updates; with B's own
   unsaved text in it, B sees "Changed by <A>. Your text is kept".
9. Screen reader (NVDA / VoiceOver): a locked cell reads as read-only with "<A> is editing"; the
   countdown is announced at 20, 10 and 5 s only.
10. Set `LIVE_UPDATES=0` locally, restart the API: no lock chips, edits still save, nothing
    shown as an error.
