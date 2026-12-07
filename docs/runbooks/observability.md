# Observability: logs, sync history, health alerts

Operator notes for the live API (`nya-cadocmgr-api`, RG `projectfinder`). Everything here is
read-only. Code: `backend/logfmt.py`, `backend/obs.py`, `backend/app_admin.py`,
`backend/client_events.py`; table `sync_runs` (migration 19). The firm page (`?page=admin`,
Admins; Principals see the Projects overview only) shows most of this without a shell.

Git Bash: prefix `az` calls that take resource ids with `MSYS_NO_PATHCONV=1`.

## 1. JSON logs

`LOG_FORMAT=json` (default): one compact JSON object per line on stdout.

| key | meaning |
| --- | --- |
| `ts` | UTC, ms (`2026-12-05T09:14:03.120Z`) |
| `level`, `logger`, `msg` | `msg` is a fixed phrase (`request`, `sync done`, `metrics snapshot`, `client error`, ...) |
| `rid` | request id (also the `X-Request-Id` response header) |
| `run` | `sync_runs.id` of the sync run the thread works for |
| `exc` | traceback (max 8 KB); `truncated: true` when a line was cut to 16 KB |
| other keys | the line's data, merged at the top level |

Never in a line: query strings, headers, bodies, user names / emails / oids, tokens, ACC bodies.

Main lines:

- `request` — `method`, `route` (the route *template*, e.g. `/api/projects/{pid}/views/{view_id}`),
  `project` (the `{pid}`), `status`, `ms`. WARNING when >= 8 s (attachment downloads excepted)
  or 5xx. `/api/health` and `/api/client-events` are logged only when slow or 5xx.
- `sync done` — `project`, `mode` (`incremental|full`), `status`, `changed`, `durations_ms`,
  `acc_calls`, `acc` (calls by path template), `run_id`. No error text (see `sync_runs.error`).
- `metrics snapshot` (logger `backend.metrics`, hourly) — `uptime_s`, `rss_mb`, `threads`, top 30
  routes (`m`, `r`, `n`, `e` errors, `slow`, `p50`, `p95`), view builds by `hit|incremental|full`,
  browser counts. Counters reset at each restart; the snapshot is how they survive.
- `client error` (logger `backend.client`, WARNING, max 60/min) — a scrubbed browser error.
- `firm_refresh status=...` (logger `backend.firm_refresh`, INFO, one per NYA-list refresh) — counts
  and codes only (section 3).

Rollback: App Setting `LOG_FORMAT=text` + restart (no deploy) gives the old text line with the
data appended as JSON, so the greps below still match.

### Download and grep

```bash
az webapp log download -g projectfinder -n nya-cadocmgr-api --log-file logs.zip
mkdir logs && cd logs && unzip -q ../logs.zip
# container stdout is in LogFiles/*default_docker.log; a platform prefix may precede the JSON
grep -h '"msg":"sync done"' LogFiles/*docker*.log | grep '"mode":"full"'
grep -h '"level":"ERROR"' LogFiles/*docker*.log
grep -h '"msg":"request"' LogFiles/*docker*.log | grep '"level":"WARNING"'   # slow / 5xx
grep -h '"rid":"<id>"' LogFiles/*docker*.log      # everything one request logged
grep -h '"run":<id>' LogFiles/*docker*.log        # everything one sync run logged
```

With `jq`, strip any prefix first: `grep -ho '{.*}' ... | jq -c '{ts, project, changed, status}'`.

Full sync check: each nightly (01-05 PT) `sync done` with `"mode":"full"` should show a small
`changed` (expected about 0-20 on a quiet night; a value in the thousands means the full sync is
rewriting unchanged rows again) and `"status":"ok"` or `"warning"`.

## 2. Sync history (`sync_runs`)

One row per sync run that passed the platform-project check: `kind`, `trigger`
(`scheduled|on_open|manual|reconnect|after_rules|cli`), `status`
(`running|ok|warning|error|interrupted`), `started_at`, `finished_at`, `changed`, `counts`,
`warnings`, `error`, `durations_ms`, `acc_calls`, `acc`, `app_version`. Not a view input. A
successful full run prunes the project's rows (incremental older than 90 days, full older than 400).

Prefer the admin API (`/api/admin/sync-runs`, `/summary?days=14`, `/{id}`; Admins). For SQL use the
read-only session from `docs/runbooks/restore.md` (shell setup) and start with:

```sql
SET default_transaction_read_only = on;

-- last 20 runs of a project
SELECT id, kind, trigger, status, started_at, finished_at - started_at AS took, changed, acc_calls,
       app_version, left(error, 120) AS error
FROM sync_runs WHERE project_id = '<pid>' ORDER BY id DESC LIMIT 20;

-- full runs of the last 14 days, all projects
SELECT project_id, started_at AT TIME ZONE 'America/Los_Angeles' AS started_pt, status, changed
FROM sync_runs WHERE kind = 'full' AND started_at > now() - interval '14 days'
ORDER BY started_at DESC;

-- errors and interrupted runs per day (Pacific)
SELECT project_id, (started_at AT TIME ZONE 'America/Los_Angeles')::date AS day, kind, status, count(*)
FROM sync_runs WHERE status IN ('error', 'interrupted') AND started_at > now() - interval '30 days'
GROUP BY 1, 2, 3, 4 ORDER BY 2 DESC;

-- one run in detail (join with the logs by "run":<id>)
SELECT counts, warnings, durations_ms, acc, error FROM sync_runs WHERE id = <id>;
```

`interrupted` = the run was still `running` when the next one started (instance restart or crash).

## 3. Health and alerts

`GET /api/health` (no sign-in, aggregate only, always 200):

```json
{"running": false, "lastIncrementalSuccessAt": "...", "lastFullSuccessAt": "...",
 "lastError": null, "stale": false, "disconnected": 0, "version": "2.0.0+abc123def456",
 "db": true, "ok": true}
```

- `ok` = `db` and not `stale`. Alert on `ok == false`.
- `stale` is true when any syncable project is stale (no incremental success within 30 min
  during 06-20 PT, measured from the window's close at night; or no full success within 36 h),
  when the database is unreachable, or when `disconnected > 0`.
- `disconnected` = setup/active projects that synced before but can no longer sync (ACC token
  dead, integration removed, account not confirmed). Fix: reconnect on the project's setup page
  (the admin Projects tab links there).
- `lastError` is only the marker `sync_failed`; the text is in `/api/admin/overview` (Admins) and
  `sync_runs.error`.
- `version` tells which build is serving (`APP_VERSION` + commit when the package has
  `backend/BUILD`).

Suggested alert: an Azure availability (standard) test on `/api/health` with a content match on
`"ok":true`, every 5 min from 2+ locations, alert after 2 failing locations; the platform health
check may keep using the same path (it never restarts on a stale answer because the status is 200).
Before acting on an alert open the admin Projects tab: it names the project and the state
(`error`, `backoff`, `disconnected`, `stale`). A back-off can be cleared there once the cause is fixed.

`GET /api/admin/health` (Admins) also has a `live` part (stream and listener state of the
instance that answered, live lock rows, the NOTIFY queue): see `docs/runbooks/live-updates.md`.

`GET /api/admin/health` also has a `firmDirectory` part (the NYA list's Entra refresh, codes and
numbers only): `source` (`off|graph`), `running`, `lastStatus` (`ok|warning|error`), `lastError` (a
code such as `graph_forbidden`), `lastSuccessAt`, `lastFinishedAt`, `counts`, and `stale` = true when
the source is `graph` and no refresh succeeded for 36 h (the People tab shows it as a banner). Each
refresh logs one INFO line (logger `backend.firm_refresh`):
`firm_refresh status=<code> trigger=<schedule|admin|cli> pages=<n> adds=<n> links=<n> updates=<n>
missing=<n> ms=<n>`; no names, emails or object ids. Codes, fixes and the IT permission step:
`docs/runbooks/firm-directory.md`.

## 4. Browser reports

`POST /api/client-events` keeps browser errors and view-load timings in memory only (per
instance, lost on restart): Server tab of the admin page and `/api/admin/metrics` (`client`).
Rate limited (30/min per user, 600/min overall, dropped reports counted), text scrubbed of
emails, tokens, UUIDs and long hex.

## 5. Cost notes

- Logs: one `request` line per API call plus one `sync done` per run and one `metrics snapshot`
  an hour; health polls and browser reports do not log unless slow or failing. JSON lines are a
  bit longer than text lines.
- App Service logs go to the shared `projectfinder-logs` Log Analytics workspace. Its daily cap
  (suggested 0.1-0.2 GB/day) is not set yet: to agree with projectfinder's owner (Monday item, see
  `docs/TODO.md`). No Azure change until then.
- `sync_runs` is small (pruned by full syncs); the metrics and browser reports cost no storage.
