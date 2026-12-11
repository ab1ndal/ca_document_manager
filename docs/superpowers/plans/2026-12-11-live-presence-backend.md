# Live presence (backend) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Relay each tab's focused cell of a view to the other tabs on the same view, through
`pg_notify('cadocmgr_live')` and the existing SSE stream, held in memory only.

**Architecture:** A new NOTIFY kind `presence` (`cell_locks.py`). The route
`POST .../views/{view}/presence` checks access, rate-limits per session and publishes the payload
through the hub's `publish` callable (Postgres: `SELECT pg_notify` on a request-pool connection;
in memory: straight into `hub.on_notify`). Every `LiveHub` keeps a full presence map from every
presence notify (also for projects it has no stream on), ages entries out after 30 s, batches
fan-out per view (100 ms, latest per session), queues a snapshot into each new subscriber and
publishes a delayed `leave` when a stream closes.

**Tech Stack:** FastAPI, psycopg pool, asyncio queues, pytest (in-memory store).

**Spec:** `docs/superpowers/specs/2026-12-11-live-presence-design.md` (approach A, approved
2026-12-11).

## Global Constraints

- Never written to any table; never moves `view_generation` / `internal_stamp`; the route is in
  `runtime._NO_PREWARM`.
- NOTIFY payload < `PAYLOAD_MAX_BYTES = 1000`; carries the session hash, never the raw session;
  clients never see the holder hash (`h`).
- Age-out 30 s; fan-out batched per 100 ms per view; per-session token bucket 8/s (over: dropped,
  still 204).
- `LIVE_UPDATES=0`: the route answers 503 `live_off`.
- People named by stored display name only (`who`), else "A teammate".
- Do not touch `pg_store.py`, `store.py`, `db.py`, `sync.py`, `tests/fakes.py`,
  `tests/test_store_contract.py`, `internal_columns.py`, `app_internal.py`, any frontend file. No
  migration. No VERSION bump.

## Review Focus

- A stream that reconnects (bye max_age, 8-12 min) must not flash its person away: the close
  `leave` is delayed by the sweep grace (10 s) and carries the close time; a hub drops it when the
  entry was updated after that (test in Task 2).
- A presence-only stream (view without NYA columns, no `since`) is accepted and gets presence
  (test in Task 3).
- A worst-case payload (120-char 4-byte name, 40-char 4-byte label, 96-char item / column) stays
  under 1000 bytes (name cut to 60 for presence; test in Task 1).
- Presence for a project with no local stream is still kept, so a later subscriber gets it in its
  snapshot (test in Task 2).
- Someone else's private view: the route answers 404 (no name leaks to the owner's stream; test in
  Task 3).

---

### Task 1: `presence` payload (`backend/cell_locks.py`)

**Files:** Modify `backend/cell_locks.py`; Test `tests/test_cell_locks.py`.

**Interfaces (produces):**
- Keys: `w` view, `s` **session hash** (presence only), `h` holder hash, `n` name (cut to
  `PRESENCE_NAME_MAX = 60`), `i` item, `e` label, `c` column, `x` where (`table|panel`), `g` = 1
  leave, `a` time (epoch ms). Required: `w s h a`; `x` required unless `g`.
- `PRESENCE_TTL_SECONDS = 30`, `PRESENCE_BATCH_SECONDS = 0.1`, `PRESENCE_RATE_PER_SECOND = 8`,
  `PRESENCE_LABEL_MAX = 40`, `PRESENCE_KEY_MAX = 96`, `PRESENCE_WHERE = ("table", "panel")`.
- `session_hash(session) -> str` (16 hex), `person_key(holder_hash) -> str` (8 hex,
  domain-separated), `valid_presence_key(text) -> bool` (`^[A-Za-z0-9_:.~-]{1,96}$`),
  `valid_label(text) -> bool` (1-40 printable).
- `presence_notify(*, project_id, view_id, session_hash, holder_hash, name, item, label, column,
  where, leave, at_ms) -> str`.
- `presence_json(payload, viewer_hash) -> dict`: `{key, person, name, item, label, column, where,
  otherTab}`; leave -> `{key, leave: True}`.

- [ ] Tests: round trip encode/decode; leave without `x`; bad `x`; missing `a`; worst-case size
  < 1000; `presence_json` never carries `h` / `s` raw; `otherTab` true only for the same holder.
- [ ] Implement; run `poetry run pytest tests/test_cell_locks.py`; commit.

### Task 2: hub presence map (`backend/live.py`)

**Files:** Modify `backend/live.py`; Test `tests/test_live_hub.py`.

**Interfaces:**
- `LiveHub(..., publish: Callable[[str], None] | None = None, presence_batch_s=0.1,
  mono=time.monotonic)`; `publish` None -> `self.on_notify` (one process).
- `Subscriber.session_hash` (computed in `__post_init__`).
- `hub.allow_presence(session_hash) -> bool` (token bucket, counts drops).
- `hub.publish(text)`; `hub.presence_sweep()` (age-out, prunes buckets).
- `HubStats` adds `presence_entries`, `presence_in_1h`, `presence_out_1h`, `presence_dropped_1h`.
- SSE `presence` frame: `{"entries": [...]}`; snapshot `{"entries": [...], "snapshot": true}`,
  queued at `subscribe` only when non-empty (a client clears its presence on every `hello`).

- [ ] Tests: update reaches same-view subscribers but not the sender's session nor other views;
  batched latest-per-session; kept with no local subscriber and snapshotted on subscribe;
  age-out sends leave; leave older than entry ignored; stream close publishes a delayed leave
  (skipped when the session re-subscribed on that view); listener down clears; rate limit drops.
- [ ] Implement; run `poetry run pytest tests/test_live_hub.py`; commit.

### Task 3: route, wiring, admin health, docs

**Files:** Modify `backend/app_live.py`, `backend/app.py` (`_start_live` publisher),
`backend/runtime.py` (`_NO_PREWARM`), `backend/app_admin.py` (`live_health`),
`docs/runbooks/live-updates.md`, `CLAUDE.md`; Test `tests/test_app_live.py`.

- Body `PresenceBody{session, item?, label?, column?, where: table|panel, leave?: bool}`.
- Order: 401, 503 `live_off`, 400 `bad_session`, 404 / 403 project, 404 view not visible, 422
  shape, rate limit (204), publish, 204.
- Postgres publisher: `with request_pool.connection(timeout=REQUEST_CHECKOUT_TIMEOUT) as conn:
  conn.execute("SELECT pg_notify(%s, %s)", (CHANNEL, text))`.

- [ ] Tests: 204 + `presence` frame on another session's stream; sender's own stream gets none;
  503 live_off; 404 private / unknown view; 403 no access; 400 bad session; 4xx bad item / label
  / where; rate limit; never prewarm, generation unchanged; presence-only stream (zero columns,
  no `since`) gets hello and presence; admin health counters.
- [ ] Implement; full fast suite `poetry run pytest -n auto`; commit; docs commit.
