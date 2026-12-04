# Calls efficiency: fewer ACC calls, DB round trips and requests (2026-12-03)

Source: three read-only audits (ACC calls, Postgres, frontend->backend) on `v2` @ `061ecb0`.
Split agreed with the session owning `perf/view-efficiency` (plan `2026-12-03-view-efficiency.md`):
it takes `view_generation` cost, `view_health` cache and CORS `max_age`. Everything below starts
from `v2` **after** `perf/view-efficiency` and `perf/view-efficiency-fe` are merged (hot files).

## Done (branch `perf/acc-token-prerefresh`, `acc/client.py` only)
- [x] Refresh the ACC token within 120 s of `expires_at` (was: wait for a 401 on every in-flight
  call, up to 8 per hour); 60 s cooldown after a failed early refresh (OAuth outage must not stall
  calls whose token still works). Pre-existing, unchanged: a refresh ACC accepted but whose reply
  timed out leaves the old refresh token stored (same in the 401 path).
- [x] Downloads reuse the storage urn from the folder listing's `included` versions (bounded memo),
  falling back to `GET versions/{id}`. Saves 1 call per file per zip. Unverified live that ACC's
  folder listing carries `relationships.storage` on included versions; the fallback keeps it safe.

## User decision (2026-12-03): sync hours
- Scheduled incremental syncs every 10 min only 06:00-20:00 Pacific.
- Outside: no scheduled incrementals; Sync now and the on-open `views/refresh` still run.
- Daily full sync unchanged (01-05 Pacific).
Where: `Scheduler` in `backend/app.py` (~529-593). Tests: scheduler hour gate (fake clock), DST.

## After the merge, in order (one branch, one file owner at a time)
1. **On-open refresh rate** (`app.py:119` `REFRESH_DEBOUNCE_SECONDS` 20 -> 90; frontend
   `hooks/useView.js:170/187`: skip the post-load refresh when one ran < 120 s ago). Today a group
   switch every 30+ s starts an ACC sync + pre-warm.
2. **Open-detail slice** (`sync.py:90` `OPEN_DETAIL_SLICE` 40 = ~5,760 detail calls/day). Only
   `draftResponses` needs the detail call. Cut to 15 (cycle ~4 h; full sync still reads all daily).
3. **Inaccessible re-reads back off**: at most once a day per RFI (`history_attempts` age), not 6
   per run (`sync.py:147`, `:979`, `:1135`).
4. **Silent change does not re-crawl attachments** unless `responses`/`attachmentsCount` differ
   (`pg_store.py:1496` `mark_history_stale`).
5. **RFI types** read on full syncs / daily, not hourly (`sync.py:114`).
6. **Fewer transactions per request**: `statement_timeout` in the request pool's conninfo instead
   of `SET LOCAL` per tx (`pg_store.py:317`); pass the project row from `project_access` into
   `registry.get(pid, project=...)` (`app.py:1032`, `projects.py:52`) and the view call; reset
   (`pg_advisory_unlock_all`) only connections that took the sync lock (`db.py:44`).
7. **RFI detail**: one request-scoped memo store (as `snapshot_cli.MemoStore`); locations read
   once (`views.py:1539/1556`).
8. **Sync payload traffic**: `open_candidates` narrow read via `detail_states` (`sync.py:808`,
   `pg_store.py:2283`); batch `snapshot_pre` per page (`sync.py:439`, N+1); `_upsert` sends only
   the search row for search rows (`pg_store.py:2020/2059`; data `||` already merges).
9. **Small**: thread pool 40 -> 12; drop `companies` from `/lookups` (unused by the UI);
   `conditionsMode` in the project JSON (cold load fetches INC 1 first); reconcile search reuses
   open-refresh rows (verify ACC `assignedTo` filter semantics live first).

## Gates
Fast suite green per commit; Postgres variants of touched test files; `snapshot_cli take` before/
after + `compare` (views byte-identical); one Codex + one Claude review for the release.
