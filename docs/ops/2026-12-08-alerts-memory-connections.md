# Alerts: plan memory > 90 % and Postgres connections (2026-12-08)

Read-only investigation (Azure Monitor metrics 2026-12-01..08, activity log, App Service
container logs, one read-only `pg_stat_activity` count, code on `main` f425ba4). Times PT
unless marked Z.

## Alert rules as configured

| Rule | Metric | Condition |
|---|---|---|
| `cadocmgr-memory-high` | plan `MemoryPercentage` | Average > 90 over 15 min, every 5 min |
| `codesearch-db-connections-high` | server `active_connections` | **Maximum > 30** over 15 min, every 5 min |

Server: B1ms, `max_connections` 50, `superuser_reserved_connections` 10, `reserved_connections` 5
-> 35 user connections. Note the alert counts `active_connections`, which **includes Azure's
own `azuresu` sessions** (9 right now), so "> 30" fires at about 21+ user connections.

## 1. Memory

### Evidence

- App Service: B1 Linux, 1 instance, `python -m backend.main` = **one uvicorn worker** (no
  `workers=`), 21-23 threads (`metrics snapshot`).
- Plan `MemoryPercentage` (5-min avg): **idle floor 76-78 %** every night (app RSS then
  55-120 MB). Daytime 80-84 % until 12-07; since 12-07 13:00 (deploys 13:08-15:38 PT)
  **86-90 % all day**, max 99-100 % at deploy/restart moments (12-03 11, 12-04 11-12, 12-05 08,
  12-06 08, 12-07 08, 12-08 08-09).
- App `MemoryWorkingSet` (5-min avg): night 90-120 MB; **rises at 06:00 PT** when the
  incremental syncs start, **falls after 20:00 PT** when they stop, **jumps at 01:00 PT** (full
  sync, 400-700 MB). Before 12-07 daytime 230-400 MB; since 12-07 afternoon **540-610 MB flat**
  (max 734 MB on 12-08 16:00). Requests per hour are tiny (24-450), so this is sync/cache
  memory, not user load.
- `metrics snapshot` RSS (UTC): 12-08 09:18Z (01:18 PT, full sync) 584 MB -> 213 -> 115 -> 81
  -> 58 MB by 05:18 PT (no activity: pages reclaimed/swapped, not freed by Python);
  14:18Z (06:18 PT) 479 MB, 532, 540, then 482-565 MB all afternoon.
- Plan % vs app working set: +460 MB of app -> about +11 points (77 -> 88 %). The other ~75 %
  (about 1.3 GB of 1.75 GB) is the platform (host OS, Kudu/SCM container, MSI container,
  docker) and is not ours.
- Restarts: 12-08 16:45Z the site moved workers (lw1... -> lw0...); old container killed
  (exit 137) at 16:52Z after 7 min overlap. 22:51Z exit 139 at a deploy stop. Both show as the
  99-100 % spikes.

### Root causes (ranked)

1. **Alert threshold vs floor**: the platform alone holds ~76-78 %. 90 % average leaves
   ~12 points = **~220 MB headroom** for the app above its idle size; the app's normal
   daytime set (~550 MB) already uses it. The alert fires on normal operation.
2. **Process-wide caches sized for "a couple of big projects", kept warm all day by the 10-min
   sync + pre-warm**: `LIVE_ROWS` (2 projects, every RFI's full data), `ROW_SNAPSHOTS` and
   `PARTY_FACTS` (2 x kinds = 4), `ROW_MEMOS` (6 x kinds = 12), `GROUP_CACHE` (12 x kinds = 24
   groups), `DASHBOARD_MEMOS`/`FACTS` (4 + 4), `HEALTH_CACHE` / `UNLISTED_*`, plus
   `lru_cache`s of 16k-64k entries (`tags`, `business_days`, `submittal_rows`,
   `dashboard_metrics`) and `sync._SAME_SHAPE` (20,000). JSON turned into Python dicts is
   ~5-10x its text size: ~12 MB of derived submittal JSON (2,971 submittals, now one row per
   revision) is ~80-120 MB as dicts, and the UCSF RFI payloads several hundred MB in the
   snapshot + memos + group results. The step up on 12-07 matches the submittals-per-revision
   / submittal sync rollout (second kind cached and synced every 10 min).
3. **Sync transients + allocator retention**: each run loads full payloads (full sync: every
   RFI/submittal), glibc keeps freed memory in per-thread arenas (default up to 8 x cores,
   23 threads, no `MALLOC_ARENA_MAX`, no `malloc_trim`), so the peak of the day's runs becomes
   the resident floor until the kernel reclaims it overnight.
4. Deploy / worker-move overlap: two containers for a few minutes -> 99-100 % spikes (short,
   rarely trips a 15-min average alone).

### Fixes

| # | Fix | Kind | Expected effect |
|---|---|---|---|
| M1 | Set `MALLOC_ARENA_MAX=2` App Setting | Azure (restart) | typically -20..40 % RSS for threaded CPython; quick, reversible |
| M2 | `ctypes.CDLL("libc.so.6").malloc_trim(0)` after each sync run and pre-warm pass (Linux only) | code | returns freed arenas; floor after a run closer to the cache size |
| M3 | Cap caches by size, not count: `LIVE_ROWS_MAX_PROJECTS` 2 -> 1 while one large project dominates; `GROUP_CACHE_MAX` 12 -> 6 per kind; `ROW_MEMO_MAX` 6 -> 3 per kind; `_SAME_SHAPE` 20k -> 5k; drop the 64k `lru_cache`s to 4-8k. Add per-cache entry/approx-bytes to `metrics snapshot` first to confirm which ones matter | code | -100..250 MB (estimate; measure with the new counters before tuning) |
| M4 | Raise the alert to **Average > 95 % over 30 min**, or alert on the app's `MemoryWorkingSet` > 900 MB instead of the plan % (the plan % is mostly platform) | Azure | stops noise; still catches real growth / leaks |
| M5 | Scale up if headroom is wanted: **B2** (3.5 GB, about 2x B1 price) or **P0v3** (4 GB, faster CPU, similar to B2; see `2026-12-04-azure-costs.md`) | Azure (cost) | floor drops from ~77 % to ~40 %; the 90 % alert never fires on normal load |

Recommended order: M4 now (noise), M1 now (cheap), M2 + M3 in one small code PR with the cache
counters; M5 only if M1-M3 leave the daytime average above ~85 %.

## 2. Postgres connections

### Pools per process (code, `backend/app.py` lifespan; one process, one worker)

| Pool | min | max | Notes |
|---|---|---|---|
| request | 3 | 5 | `make_pool` default max 5; 16 request threads share it |
| sync | 1 | 3 -> **7** | `2*N+1`; grown to `SYNC_POOL_SIZE_ALL_KINDS` (RFI + submittal + first-crawl = 3 slots) once a project reads submittals |
| prewarm | 1 | 2 | |
| live | 1 | 2 | only with `LIVE_UPDATES` on |
| `PgListener` | 1 | 1 | dedicated LISTEN connection (`ca-document-manager-live`) |
| **total** | **7** | **17** | CLIs (`pg_store` line 6195 / `sync` CLI) add 2 each when run |

`max_lifetime` 2700 s, default `max_idle` 600 s: with a sync every 10 min the pools rarely
shrink back to `min` during the day.

### Evidence

- `pg_stat_activity` (read-only, 12-08 ~16:50 PT): `nya-cadocmgr-api` **16 pooled + 1 live
  listener = 17** (every pool at max), `azuresu` 9 (azure_sys 3, postgres 3,
  azure_maintenance 2, 1), nya-codesearch 1, 8 background rows; projectfinder / reviewhub held
  0 at that moment (no `pg_read_all_stats`, so states were not visible).
- `active_connections` (hourly avg / max): nights 14-17; days before 12-07 17-19 (max 20-26);
  **since 12-07 13:00 22-28 average, maxima 30-44**. Peaks: 12-04 09-14 (max 32-44), 12-06
  15 (42), 12-07 13-17 (30-44), 12-08 07-08 (31-39, worker move overlap 16:45-16:52Z), 12-08
  16 (40, deploys 15:57 / 16:45 PT).
- `connections_failed` bursts: 12-02 08 (583), 12-04 21-22 (805): refused logins / the server
  at its cap or token failures; none since 12-05 beyond singles.

### Root causes (ranked)

1. **Daytime steady state is already at the alert line**: app 17 (all pools at max since the
   sync pool grew to 7 for submittals on 12-07) + azuresu 9 + codesearch ~1 = **27**; any
   other app's 3-4 connections or a CLI run crosses 30.
2. **Overlap during deploys / restarts / worker moves**: old and new container both hold their
   pools (up to 17 + 7..17) for 1-7 min -> 34-44 (above the 35 user cap: new logins fail,
   startup migrations / requests can see 503s).
3. Alert counts Azure's reserved sessions against a threshold meant for user connections.

### Fixes

| # | Fix | Kind | Expected effect |
|---|---|---|---|
| C1 | Sync pool back to **5** (one RFI + one submittal slot, first-crawl shares the submittal slot or runs only off-hours) and `max_idle=120` on sync/prewarm/live pools | code | app max 17 -> 15, daytime idle ~10-12 |
| C2 | Request pool min 3 -> 2 (keep max 5); prewarm and live `min_size=0` | code | idle floor 7 -> 4-5; less held during the overlap |
| C3 | On shutdown close pools first (before the 10 s graceful wait) so the old container frees its connections at once | code | overlap peak -10..17 |
| C4 | Alert: `active_connections` **Maximum > 40 over 15 min** (= ~31 user + 9 azure), or Average > 33; keep a separate `connections_failed > 0` alert (that is the real harm) | Azure | stops noise, catches real exhaustion |
| C5 | Longer term: PgBouncer on the Flexible Server (built in, port 6432, `PGBOUNCER_PORT` already in `db.py`) for all apps on this server, or a bigger tier (B2s: max_connections ~429) | Azure (+cost for B2s) | removes the shared-server cap |

Budget after C1-C3: app 5 + 5 + 2 + 2 + 1 = 15 max, ~5 idle; with azure 9 + codesearch
~2 + projectfinder / reviewhub ~4 = ~30 daytime worst case without a deploy, ~35 during a
deploy without C3, ~30 with it.

## Done in code (branch `fix/memory-connections`, 2.1.5)

- C1-C2 (connections): `a589fc4` (sync pool max 5, idle close).
- M3 caps: `LIVE_ROWS_MAX_PROJECTS` 2 -> 1 (so `ROW_SNAPSHOTS` / `PARTY_FACTS` 4 -> 2),
  `GROUP_CACHE_MAX` 12 -> 6 per kind (24 -> 12), `ROW_MEMO_MAX` 6 -> 3 per kind (12 -> 6),
  `sync.SAME_SHAPE_MAX` 20,000 -> 5,000; `lru_cache`s to 8,192: `tags._find_cached` (50,000),
  `tags._normalize_text` (16,384), `business_days.business_days` / `add_business_days`
  (65,536), `dashboard_metrics._pt_day_of` (65,536), `submittal_rows.nya_review_due` (16,384).
- M2: `backend/memtrim.py` `trim()` = `gc.collect()` + glibc `malloc_trim(0)` (Linux only,
  never raises), at most once per 60 s process-wide; called after every sync run (after its
  waiters are released) and after every pre-warm pass that had groups to build.
- Counters: the hourly `metrics snapshot` line carries `caches` = entries per cache
  (`views.GROUP_CACHE`, `views.ROW_MEMOS`, `views.LIVE_ROWS`, `sync._SAME_SHAPE`, the
  `lru_cache`s, ...; `len()` only, no bytes). Use them to tune further before M5.
- Still Azure-side: M1 (`MALLOC_ARENA_MAX=2`), M4 / C4 (alert thresholds).

## Not verified

- Per-cache byte sizes (estimates above): add counters before tuning M3.
- Whether exit 137 at 16:52Z was an OOM kill or the platform's forced stop after the worker
  move (logs show the move; no OOM line).
- Other apps' connection counts over time (no `pg_read_all_stats`; only a point sample).
