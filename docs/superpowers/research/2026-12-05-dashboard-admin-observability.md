# Research: RFI dashboard, admin console, observability (2026-12-05)

Input for the plans on (a) an RFI response-rate dashboard, (b) an admin portal, (c) instrumentation and
(d) cleanup. Research only: no code, no migration. New tables in those plans take the **next free
migration number at build time** (17 = small batch / audit-log trigger, 18 = internal columns, 19 = people
directory are taken).

Constraints that shape every recommendation (repo `CLAUDE.md`, `docs/TODO.md`, user memory):
loud failures, never hide data, no ids in the UI; never stop functioning (expand-only migrations, graceful
degradation); everything per project; no dormant pushes; Postgres only on the request path (never ACC);
view caches (`view_generation`, `GROUP_CACHE`, `ROW_MEMOS`) must stay valid; Azure cost matters (App
Service B1 -> B2 planned, shared Log Analytics workspace `projectfinder-logs` still has no daily cap).

What already exists and should be reused, not rebuilt:
- Per-project audit log: table `audit_log (id, at, by_user, project_id, action, detail jsonb)` with index
  `(project_id, at DESC)`; routes `GET /api/projects/{pid}/audit` and `POST .../audit/export`
  (`backend/app.py:948`); `Store.list_audit(project_id, limit=100)`.
- Health: `/api/health` (aggregate, unauthenticated) and an admin health route with per-project error
  text; `view_health` per generation (`HEALTH_CACHE`).
- Timing log lines per view group (`view <v> group <g>: N in scope, X ms (hit|incremental|full ...)`) and
  `sync done` JSON lines.
- Derived dates `receivedByNyaAt`, `respondedByNyaAt` (views.py), sticky mark `nya_first_seen_at`, view
  groups 1-3, increments INC 1-6.

---

## 1. KPIs for RFI management in construction CA

### Findings
- The only primary benchmark most sources trace back to is the Navigant Construction Forum report
  "Impact & Control of RFIs on Construction Projects" (2013, CMAA-hosted): 1,362 projects, ~1.08 M RFIs
  (Aconex data, mostly Australia/NZ). Mean time to first response 6.4 days, **median** 9.7 days (often
  misquoted as an average); ~7 days median on projects <= 1 year, ~10 on >= 2 years; 9.9 RFIs per $1 M
  of construction cost (17.2 on $5-50 M jobs); ~8 h and ~$1,080 per RFI; **21.9 % of RFIs never got a
  response**; model contract language suggests 10 working days.
  ([Helonic summary](https://helonic.com/blog/construction-rfi-response-time-benchmarks),
  [Bluebeam guide](https://www.bluebeam.com/resources/construction-rfis-the-complete-guide-for-2026/),
  [Yesper on the $860k figure](https://yesper.ai/insights/the-cost-of-reading-your-own-drawings))
- Contract windows: AIA / ConsensusDocs typically 7-14 calendar days; fast-track / design-build 3-5
  business days; AIA A201 without a stated period: "reasonable promptness".
  ([CloudPath](https://cloudpathdata.com/blog/rfi-response-time-project-delays.html),
  [Palcode](https://palcode.ai/blog/rfi-response-time-construction))
- Practitioner tiers (business days): < 5 excellent, 5-10 acceptable, 10-14 concerning, > 14 critical;
  portfolio average < 7 business days "healthy"; use business days so comparisons hold.
  ([CloudPath](https://cloudpathdata.com/blog/rfi-response-time-project-delays.html),
  [SubAscent](https://blog.subascent.com/blog/rfi-turnaround-times))
- Distribution is bimodal: ~30 % answered within 48 h (simple clarifications), the rest a week to months
  -> a mean is misleading; report median + p90 and aging buckets.
  ([Helonic](https://helonic.com/blog/construction-rfi-response-time-benchmarks))
- Tiered SLAs (schedule-critical 48 h, others 7 days) are common where a priority signal exists.
  ([Helonic](https://helonic.com/blog/construction-rfi-response-time-benchmarks))
- Caveat: almost every secondary source is a vendor blog; cite Navigant (via CMAA) as the benchmark and
  treat the rest as practice, not data.

### Recommendations (mapped to data we already store)
1. **Primary KPI: NYA turnaround** = `respondedByNyaAt - receivedByNyaAt`, in **business days**
   (Mon-Fri; holidays later, per project), reported as **median and p90**, never only the mean. This is
   NYA's own clock, which is what an engineer of record controls, not ACC's overall closure time.
2. **Open aging** for group 1 "With NYA now": count by age bucket since `receivedByNyaAt`
   (0-5, 6-10, 11-14, > 14 business days), plus the oldest 10 by RFI number (drill-down to the table).
3. **Response rate** = responded / received within the period, and **on-time rate** = share responded
   within the project's target (per-project setting, default 10 business days = Navigant's model
   language; the user may set 7). Show "no response yet" as its own number, never fold it in.
4. **Volume / throughput**: received per week vs responded per week (net backlog trend); per increment
   (INC 1-6) and per view group.
5. **Per person** (after internal assignee / people directory land): open count and median turnaround
   per NYA engineer; show it only to PM/Admin/Principal (sensitive; see pitfalls).
6. Show the benchmark as a **reference line** (Navigant median 9.7 days, contract target), labelled with
   its source and year, not as a pass/fail verdict.
7. RFIs with `receivedByNyaAt` but no derivable response must be **counted and listed** ("received, no
   NYA response recorded": N), never silently excluded (loud failures). Void, draft and private RFIs
   stay out, as everywhere else (`store.is_ignored`).

### Pitfalls
- Calendar vs business days mixed across tiles. Pick business days everywhere, say so on the page.
- Survivorship bias: a median over *responded* RFIs only improves when old ones stay open. Always pair
  turnaround with open aging.
- Benchmark misuse: 9.7 is a median of a 2001-2012 AU/NZ sample; label it.
- `respondedByNyaAt` depends on history having been read (`backfill-history`); unread history must show
  as a coverage gap on the dashboard, not as "no response".
- Per-person metrics can become a blame board; aggregate by default, per-person on a separate tab.

---

## 2. Dashboard UX for a small ops dashboard

### Findings
- Few: a dashboard is "the most important information needed to achieve one or more objectives,
  consolidated and arranged on a single screen so the information can be monitored at a glance"; avoid
  scrolling for the at-a-glance part; few status states; chart the *variance* to target rather than two
  overlapping lines. ([Few, Common Pitfalls](https://www.perceptualedge.com/articles/Whitepapers/Common_Pitfalls.pdf),
  [Few course notes](http://www.perceptualedge.com/files/Dashboard_Design_Course.pdf))
- Layout convention: 3-5 KPI tiles answering the main question above the fold, trends in the middle,
  detail table / drill-through at the bottom; 5-9 KPIs total, operational dashboards at the high end;
  every KPI must pass a "so what / who acts" test; same-size tiles, same-height charts per row.
  ([ReportViewers 2026](https://www.reportviewers.com/dashboard-design-guide.html),
  [UXPin](https://www.uxpin.com/studio/blog/dashboard-design-principles/),
  [Toptal](https://www.toptal.com/designers/data-visualization/dashboard-design-best-practices))
- Accessibility: WCAG 2.2 SC 1.4.1 (colour not the only means) and SC 1.4.11 (3:1 non-text contrast for
  chart marks and status indicators); charts need a text/table alternative.
  ([WCAG 1.4.1](https://www.w3.org/WAI/WCAG22/Understanding/use-of-color.html),
  [WCAG 1.4.11](https://www.w3.org/WAI/WCAG22/Understanding/non-text-contrast.html))

### Recommendations
1. One page per project ("Response dashboard"), top row of 4-5 tiles: Open with NYA, Oldest open
   (days + RFI number), Median turnaround (last 30 / 90 days) with p90 underneath, On-time rate,
   Received this week. Each tile: value, comparison (previous period or target), one sparkline.
2. Middle: weekly received vs responded bars + a median-turnaround line with the target as a reference
   line; aging buckets as a horizontal bar.
3. Bottom: drill-down = the existing RFI table (AG Grid) filtered by the clicked tile/bucket. Reuse the
   view/group URL (`show`, view id) rather than a second table implementation.
4. Period and scope controls: 30 / 90 days / project to date; increment filter (INC 1-6, All).
5. Every tile names its definition on hover/expand ("Business days from Received by NYA to Responded by
   NYA"), and shows coverage ("based on 412 of 430 RFIs; 18 without read history") -> loud, no hidden
   data.
6. Status by text + icon + colour (never colour alone); 3:1 contrast for marks; a "View as table" toggle
   for each chart. Respect `prefers-reduced-motion`.
7. Build with the impeccable + taste skills (user rule), shadcn/ui primitives already in the repo; charts
   with one small lib (Recharts already common with shadcn) or plain SVG; avoid a heavy BI embed.
8. Load like the main page: show the last computed numbers instantly, refresh after (`views/refresh`
   style), with an "as of <sync time>" line.

### Pitfalls
- Gauges, 3-D, pie charts for time series; more than ~3 status colours.
- Tiles without a comparison ("12" means nothing alone).
- Empty states: a new project with no history must say why ("History not read yet: run backfill" for
  admins, "Not enough data yet" for others), not show zeros.
- Ids: tiles and drill-downs show RFI numbers and names, never UUIDs.

---

## 3. FastAPI observability on Azure (cost-aware)

### Findings
- Request ids: `asgi-correlation-id` reads/creates `X-Request-ID`, stores it in a contextvar, adds it to
  the response, and ships a logging filter (`%(correlation_id)s`); needs a custom 500 handler to keep the
  header on unhandled errors and CORS `expose_headers` for browsers. Pure ASGI middleware is preferred:
  `BaseHTTPMiddleware` loses contextvars bound inside the endpoint. Background tasks/threads run after
  the request context ends - copy the id explicitly.
  ([asgi-correlation-id](https://github.com/snok/asgi-correlation-id),
  [Apitally guide](https://apitally.io/blog/fastapi-logging-guide),
  [nymous gist](https://gist.github.com/nymous/f138c7f06062b7c43c060bf03759c29e))
- Azure Monitor OpenTelemetry Distro (Python `azure-monitor-opentelemetry`, newer
  `microsoft-opentelemetry`): sampling at source, fixed ratio or rate-limited (traces/s). The older
  package defaults to **100 %** (ratio 1.0); the newer distro defaults to 5 traces/s. Trace-based log
  sampling is **off by default in Python**. Metrics are never sampled. `OTEL_TRACES_SAMPLER(_ARG)` env
  vars override code. Span/log processors can filter before export. A Microsoft case study cut >90 % of
  cost mostly by dropping duplicate console logging and raising the level to Warning.
  ([MS Learn sampling](https://learn.microsoft.com/en-us/azure/azure-monitor/app/opentelemetry-sampling),
  [MS Learn configuration](https://learn.microsoft.com/en-us/azure/azure-monitor/app/opentelemetry-configuration),
  [Distro README](https://github.com/Azure/azure-sdk-for-python/blob/main/sdk/monitor/azure-monitor-opentelemetry/README.md),
  [Tech Community cost post](https://techcommunity.microsoft.com/blog/azureobservabilityblog/optimizing-cost-using-the-azure-monitor-opentelemetry-distro/4115870))
- Log Analytics pricing (East US list, third-party checked against the Retail Prices API, Sep 2026):
  Analytics logs ~$2.30/GB (first 5 GB per billing account per month free), Basic ~$0.50/GB, Auxiliary
  ~$0.05-0.15/GB; 31 days retention free (Analytics). Verify on the official page before quoting.
  ([MonitoringCost](https://monitoringcost.com/azure-monitor-cost),
  [MS Learn cost-logs](https://learn.microsoft.com/en-us/azure/azure-monitor/logs/cost-logs),
  [Azure pricing](https://azure.microsoft.com/en-us/pricing/details/monitor/))
- Daily cap: stops billable ingestion (Analytics + Basic) for the rest of a 24 h window; reset hour per
  workspace, **not configurable**; overshoot happens and is billed; Microsoft says it is a spike guard,
  not a cost tool - when hit you are blind. Alert on `_LogOperation | where Category =~ "Ingestion" |
  where Detail contains "OverQuota"`. For workspace-based App Insights the effective cap is the minimum
  of the App Insights and workspace caps. ARM: `WorkspaceCapping.dailyQuotaGb`.
  ([MS Learn daily cap](https://learn.microsoft.com/en-us/azure/azure-monitor/logs/daily-cap))
- App Service Linux: container stdout/stderr goes to `/home/LogFiles/*_default_docker.log` when
  `az webapp log config --docker-container-logging filesystem` is on (quota MB + retention days; uses the
  plan's storage, no ingestion charge); diagnostic settings can send `AppServiceConsoleLogs` /
  `AppServiceHTTPLogs` to Log Analytics (billed per GB; adding a setting restarts the app).
  ([MS Learn diagnostic logs](https://learn.microsoft.com/en-us/azure/app-service/troubleshoot-diagnostic-logs))

### Recommendations
1. **Request ids first (free):** pure-ASGI middleware (or `asgi-correlation-id`) placed outermost,
   before `CompressResponses`; id in every log line, in the `X-Request-ID` response header (CORS
   expose), and in the UI's error toast ("Reference: 3f9c2a") so a user report maps to a log line. Copy
   it into `RefreshCoordinator` / prewarm thread logs as `parent_request_id`.
2. **Structured JSON logs on stdout** (stdlib `logging` + a JSON formatter; structlog optional): fields
   `ts, level, logger, msg, request_id, project_id, user (hashed or upn per policy), route, status,
   duration_ms`. Keep the existing human messages (`view ... group ...`, `sync done`) as the `msg` and
   add fields; keep `RedactOAuthQuery`.
3. **Keep the primary telemetry in our own Postgres, not Log Analytics**: a small per-project
   `request_metrics` rollup (route template, status class, count, duration histogram buckets per 5 min /
   hour) and the existing sync history. This is what the admin portal reads. Zero ingestion cost,
   per project, survives a daily-cap blackout. Write it off the request path (in-memory aggregate,
   flushed every ~60 s by a background thread), and in a table that is **not** a view input (excluded
   from `view_generation`, like `history_attempts`), so it never empties the view caches.
4. **If App Insights is added at all:** workspace-based on `projectfinder-logs`, rate-limited sampling
   (e.g. 0.5-1 trace/s), trace-based log sampling on, logs exported at WARNING+, no SQL statement text,
   no request/response bodies, exclude `/api/health`; set its own App Insights cap below the workspace
   cap. Gate behind an env var (`APPLICATIONINSIGHTS_CONNECTION_STRING` unset = off). Expect well under
   0.1 GB/day for this traffic.
5. **Daily cap on `projectfinder-logs`**: 0.1-0.2 GB/day (TODO "Later"; agree with projectfinder's
   owner) + the OverQuota alert + an 80 % volume alert; check the `Usage` table for 30 days first.
6. **App Service filesystem logs** stay the cheap default (already used by the "log-only" nightly sync
   check); set retention explicitly (e.g. 7 days, 100 MB).
7. Health: extend the admin health route with sync lag per project (now - last successful sync), last
   error class, pool saturation, prewarm queue length; `/api/health` stays aggregate-only.

### Pitfalls
- `BaseHTTPMiddleware` + contextvars -> ids missing in endpoint logs; threads (sync, prewarm) do not
  inherit contextvars automatically.
- Default 100 % sampling in the older distro; uvicorn access logs duplicated into App Insights; OTel
  psycopg/requests auto-instrumentation creating one span per SQL call during a full sync (thousands
  of spans/hour) - disable or sample those instrumentations.
- Daily cap as the cost control: a cap hit blinds projectfinder's monitoring too (shared workspace).
- Logging PII/tokens: ACC tokens, OAuth `code`/`state`, Entra bearer tokens, RFI text. Log ids, not
  content.
- Metrics writes that bump `view_generation` would rebuild every view - keep them out of view inputs.

---

## 4. Admin console patterns

### Findings
- Impersonation: treat as privileged access; admins impersonating admins is an escalation path;
  replacing the token `sub` is a "pit of failure" - carry the real actor in a separate claim; require
  reason, time limit, persistent banner, read-only by default, separate immutable audit trail, block
  sensitive actions.
  ([Authress](https://authress.io/knowledge-base/academy/topics/user-impersonation-risks),
  [Pigment engineering](https://engineering.pigment.com/2026/04/08/safe-user-impersonation/),
  [AppMaster](https://appmaster.io/blog/secure-admin-impersonation-controls-audit-scope))
- Dangerous actions: match friction to blast radius; high-impact actions live in a "danger zone";
  confirm buttons name the action ("Disconnect ACC"), not "OK"; type-the-exact-name only for
  irreversible / large ones (users learn to auto-type "DELETE"); focus Cancel by default, `alertdialog`
  role; keep the dialog open with an inline error when the action fails.
  ([Primer ConfirmationDialog](https://primer.style/product/components/confirmation-dialog/guidelines/),
  [Primer Delete pattern](https://primer-docs-preview.github.com/product/scenario-patterns/delete/),
  [Smashing Magazine](https://www.smashingmagazine.com/2024/09/how-manage-dangerous-actions-user-interfaces/))

### Recommendations
1. **Admin portal = a firm-level page for Admins** (Principals read-only where `access.py` allows):
   projects list with sync health (last incremental/full, lag, last error class in words, pending
   backfill counts, history coverage), token/connection status, migration level, build id.
2. **Audit log viewer** on top of the existing route: filters (project, action, user, date range),
   cursor pagination on `(at, id)` (the `limit=100` list does not page), human sentences per action
   with before/after from `detail`, names not ids, CSV export (existing export route). Firm-wide view
   for Admins needs a cross-project query (index `(at DESC)` may be needed - next free migration).
   Once migration 17 makes `audit_log` append-only, the viewer is read-only by construction.
3. **Operations as buttons that call the same code as the CLIs** (Sync now, full sync, backfill status
   read-out; later: `add-columns` dry-run/confirm) - dry run shown first, confirm second, both audited.
   Long jobs run on the existing `RefreshCoordinator` threads, never in the request.
4. **No impersonation.** Offer "View as role" instead: a read-only preview rendering a page with the
   permissions of PM/Staff (client asks the server for the role's allowed actions), no token swap, a
   persistent banner, audited `view_as_started`. Real impersonation is not worth its risk at this scale.
5. Danger zone per project (archive project, disconnect ACC, change platform project once allowed):
   type-the-project-name confirm, button named after the action, Cancel focused, reason field stored in
   the audit `detail`.
6. Every admin write audited with `by_user` = the real Entra user; reads of sensitive data (token
   status) not needed.

### Pitfalls
- Admin pages that call ACC on the request path (violates the Postgres-only rule) - show stored state,
  trigger jobs.
- Showing raw ACC error text to non-admins (`public_error` exists; keep using it) or UUIDs anywhere.
- A firm-wide audit query without an index scanning the whole table.
- Confirm dialogs on every small action (habituation).
- Role checks only in the UI: every admin route must go through `access.py` server-side.

---

## 5. Percentiles: in process and in Postgres

### Findings
- Postgres `percentile_cont` / `percentile_disc` are ordered-set aggregates: they sort each group's
  input (spill to disk when over `work_mem`) and materialise per group; 500 k rows median + p95 per group
  ~358 ms (PG 17); 10 M rows p99 ~2.6 s even with 64 MB work_mem. Fixes: precompute, sample, sketches.
  NULLs are ignored.
  ([myDBA.dev](https://mydba.dev/blog/postgres-aggregate-window-tuning),
  [Snowflake engineering](https://www.snowflake.com/en/blog/engineering/postgres-count-distinct-approximation/),
  [PostgreSQL 17 aggregate docs](https://www.postgresql.org/docs/17/functions-aggregate.html))
- Sketches: HdrHistogram (bounded range, fixed relative precision, fast record, slower Python quantile
  read-out), t-digest (very accurate tails on many data, but large relative error on heavy-tailed data
  and no guarantee after merges), DDSketch (relative-error guarantee, fully mergeable, exact min/max;
  Python `ddsketch` ~0.3 s for 100 k values vs ~7 s for `tdigest`).
  ([circllhist paper](https://arxiv.org/pdf/2001.06561),
  [DDSketch paper](https://arxiv.org/pdf/1908.10693),
  [HackerEarth benchmark](https://engineering.hackerearth.com/2023/09/17/building-a-relaible-global-benchmarking-platform/),
  [HdrHistogram_py](https://github.com/HdrHistogram/HdrHistogram_py))

### Recommendations
1. **RFI turnaround percentiles: exact, in SQL or Python, no sketch.** A project has hundreds to a few
   thousand RFIs; `percentile_cont(ARRAY[0.5, 0.9]) WITHIN GROUP (ORDER BY days)` over that is
   milliseconds. Or compute in Python from rows the view build already holds (`statistics.quantiles`
   with `method='inclusive'`, or sorting) - same numbers, no extra query.
2. But `receivedByNyaAt` / `respondedByNyaAt` are **derived in `views.py`**, not stored columns. Either
   (a) compute the dashboard from the same per-RFI derivation, memoised like `ROW_MEMOS` and keyed by
   `view_generation` (no new storage, consistent with the table), or (b) persist both dates in a derived
   table written by the sync/crawl (next free migration, expand-only) so SQL can aggregate. Prefer (a)
   for phase 1 (one source of truth), (b) only if a firm-wide multi-project dashboard needs it.
3. **Request latency percentiles: fixed log-scale histogram buckets** (e.g. 5, 10, 25, 50, 100, 250,
   500 ms, 1, 2.5, 5, 10, 30 s) counted in memory per route template and flushed to the rollup table;
   p50/p95/p99 by bucket interpolation (Prometheus style). Mergeable across time and instances, trivial
   storage, no dependency. Use DDSketch only if bucket error becomes a problem.
4. Cache dashboard aggregates per `view_generation` (like `HEALTH_CACHE`), so a quiet sync costs nothing
   and the dashboard never recomputes on every request.
5. State the method on the page ("median = middle value; p90 = 9 of 10 answered within").

### Pitfalls
- Averaging percentiles across projects or periods (wrong): merge buckets or recompute from rows.
- Reservoir sampling for small RFI sets loses exactness for no gain.
- t-digest after merges on heavy-tailed latency data: >100 % relative error reported.
- `percentile_cont` on a firm-wide table without a project/period filter: full sort; and NULL
  (unresponded) rows silently dropped - count them separately.

---

## Proposed order (for the planners)
1. Request ids + JSON logs + error reference in the UI (small, backend + toast; no migration).
2. Admin portal v1: projects/sync health + audit viewer with filters/paging (reads only, after
   migration 17 lands).
3. RFI response dashboard v1 per project (computed from the view derivation, cached per generation;
   impeccable + taste for the UI).
4. Request metrics rollup table (next free migration, not a view input) feeding an admin "Performance"
   tab; Log Analytics daily cap + alerts (ops, needs projectfinder owner's OK).
5. Optional App Insights behind an env var, rate-limited sampling, only if the rollup proves
   insufficient.
