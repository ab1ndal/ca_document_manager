# CA Document Manager: Azure cost evaluation (2026-12-04)

Read-only review. Nothing in Azure was changed. Sources: Cost Management query API (RG `projectfinder` scope; the subscription-scope query and `az consumption usage list` returned `RBACAccessDenied`), `az monitor metrics list`, resource `show` calls, and the Azure Retail Prices API (`prices.azure.com`, queried 2026-12-04, USD, pay-as-you-go unless noted). Cost data lags about one day; 2026-12-04 is a partial day.

## 1. Actual cost

The cadocmgr resources are new: the plan started billing on 2026-12-01 and the web test on 2026-12-02, so the 30-day window shows only a few days. The run rate column is the steady daily cost x 30.4.

| Resource | Meter | Last 30 days (11-04..12-03) | Month to date (12-01..12-04) | Daily steady | Run rate / month |
|---|---|---|---|---|---|
| `cadocmgr-plan` (Linux B1, centralus) | B1 ($0.018/h) | $0.97 | $1.17 | $0.432 | **$13.14** |
| `cadocmgr-health` web test (bills on `projectfinder-resource-appinsights`, eastus2) | Standard Web Test Execution ($0.0005/run; 1,152 runs/day = 4 locations x 288) | $1.15 | $1.15 | $0.576 | **$17.52** |
| `nya-codesearch-cus` Postgres (SHARED with codesearch) | B1MS ($0.0192/h) | $13.83 | $1.59 | $0.461 | $14.02 |
| same | Storage Data Stored (32 GiB P4, about $0.13/GiB-month) | $4.15 | $0.46 | $0.134 | $4.08 |
| `projectfinder-logs` | Analytics Logs Data Ingestion | $0.005 | $0.00 | ~0 | ~$0 (within the 5 GB/month free tier) |
| `nya-cadocmgr-web` (SWA) | Free SKU | $0 | $0 | 0 | $0 |
| `nya-cadocmgr-kv` | Operations ($0.03 / 10K) | ~$0 | ~$0 | ~0 | ~$0 |
| `nya-cadocmgr-api` | Data Transfer Out | $0.005 | $0.005 | ~0 | ~$0 |
| `cadocmgr-health-failing` | Alerts Metric Monitored | $0 | $0 | 0 | ~$0 to $0.10 |

**CA Document Manager run rate: about $30.7/month on its own** (plan $13.14 + web test $17.52), plus a share of the shared Postgres server ($18.10/month in total; cadocmgr has no separate meter. Half would be about $9).

**The availability test costs more than the App Service plan** (it is 57 % of cadocmgr's own spend).

For context, the whole RG cost $293.04 in the last 30 days, mostly Claude in Microsoft Foundry ($244.46 across `codesearch-foundry`, `projectfinder-resource` and `reviewhub-foundry`). Month to date it is $32.30.

## 2. Utilization

App Service plan `cadocmgr-plan` (B1: 1 vCPU, 1.75 GB, 1 instance, Always On, health check `/api/health`, no slots; Basic has none). Data starts 2026-12-01:

| Day | Memory avg | Memory max | CPU avg | CPU max |
|---|---|---|---|---|
| 12-01 | 78.8 % | 94 % | 19.2 % | 97 % |
| 12-02 | 79.7 % | 96 % | 13.2 % | 95 % |
| 12-03 | 82.9 % | **99 %** | 14.3 % | 100 % |
| 12-04 (partial) | 78.9 % | 95 % | 11.9 % | 95 % |

Memory sits around 80 % on average and peaks at 94-99 % every day. CPU is low on average, with short peaks at 100 % (syncs and view builds).

Postgres `nya-codesearch-cus` (B1MS Burstable, 1 vCore / 2 GiB, PG 18, 32 GiB P4, 120 IOPS, autogrow off, HA off, backups kept 7 days), 11-27..12-04:
- CPU: 8-10 % avg, 18-38 % daily max. CPU credits remaining: 288, the maximum, every day, so the server is not running out of burst.
- Memory: 57 % avg before cadocmgr went live, now 63-66 % avg, with daily max 91-96 % since 12-01. Mostly Postgres cache; watch it, but no action is needed.
- Storage: 21 % (6.9 -> 7.1 GB, about +0.2 GB since cadocmgr went live).
- Active connections: 8.6 avg / 12-17 max before, now 17-18 avg / 25-32 max (B1MS allows about 50 user connections; `codesearch-db-connections-high` alert exists).

## 3. Options and monthly cost deltas

Prices are Retail Prices API, 730 h/month.

### App Service plan (centralus, Linux)
| Option | Meter (productName / skuName) | Price | Monthly | Delta vs B1 |
|---|---|---|---|---|
| B1 (today) | Azure App Service Basic Plan - Linux / B1 | $0.018/h | $13.14 | 0 |
| **B2** (2 vCPU, 3.5 GB) | Azure App Service Basic Plan - Linux / B2 | $0.035/h | $25.55 | **+$12.41** |
| P0v3 (1 vCPU, 4 GB, slots) PAYG | Azure App Service Premium v3 Plan - Linux / P0v3 "P0v3 App" | $0.085/h | $62.05 | +$48.91 |
| P0v3 with 1-yr savings plan | same, savingsPlan 1 Year | $0.058055/h | $42.38 | +$29.24 |
| P0v3 with 3-yr savings plan | same, savingsPlan 3 Years | $0.042585/h | $31.09 | +$17.95 |
| P0v3 1-yr reservation | same, Reservation 1 Year | $443/yr | $36.92 | +$23.78 |
| (P0v4 for comparison) | Premium v4 Plan - Linux / P0v4 | $0.0898/h; 1-yr SP $0.061962/h | $65.55; $45.23 | +$52.41; +$32.09 |

Only Standard or higher plans have deployment slots (zero-downtime swap). B2 fixes the memory headroom but not deploy downtime.

### Availability test (eastus2, meter "Standard Web Test Execution", $0.0005 per run)
| Option | Runs/day | Monthly | Delta |
|---|---|---|---|
| Today: 4 locations, 5 min | 1,152 | $17.52 | 0 |
| 2 locations, 5 min | 576 | $8.76 | -$8.76 |
| 4 locations, 10 min | 576 | $8.76 | -$8.76 |
| 2 locations, 10 min | 288 | $4.38 | -$13.14 |
| 2 locations, 15 min | 192 | $2.92 | -$14.60 |
| Basic / URL ping test | - | - | Not an option: classic URL ping tests were retired on 2026-09-30 |
| Drop the web test; alert on the App Service `HealthCheckStatus` metric (built-in health check already pings `/api/health`) | 0 | ~$0.10 | -$17.4 (but no outside-in check) |

The alert `cadocmgr-health-failing` uses `failedLocationCount = 2`. With 2 locations it fires only when both fail, or it can be set to 1 (noisier). Microsoft recommends 5 locations for production; for a small internal app, 2 is enough.

### Log Analytics diagnostic setting (`projectfinder-logs`, eastus2, PerGB2018, 30-day retention, no daily cap today)
- Meter "Analytics Logs Data Ingestion": first 5 GB/month $0 (tier 0), then $2.76/GB. Retention: 31 days included, then $0.12/GB-month.
- At 0.3-1 GB/month: **$0** while all workspaces on the billing account stay under 5 GB (ingestion is about $0 today). Worst case if the free tier is used up elsewhere: $0.83-$2.76/month.
- A daily cap of 0.05 GB/day (about 1.5 GB/month) limits the worst case to about $4/month. Note that the cap is workspace-wide, and `projectfinder` uses the same workspace.

### Metric alerts (memory > 90 %, Http5xx)
- Meter "Alerts Metric Monitored": first 10 time series free, then $0.10 per time series per month. Two new single-resource alerts cost **$0-$0.20/month** (the subscription has 4 metric alerts today; each codesearch alert billed about $0.013 in 30 days).

## 4. Recommendation (ranked by value per dollar)

1. **Trim the availability test to 2 locations at 10 min: -$13.14/month.** It saves money and still detects an outage within about 10-20 min. Set `failedLocationCount` to 2 (both fail) or to 1. This is the biggest saving in cadocmgr's bill.
2. **Add metric alerts on plan MemoryPercentage > 90 % (avg, 15 min) and site Http5xx > 0: about $0-0.20/month.** They give a loud warning before an out-of-memory restart, in line with the "never stop functioning" and "loud failures" rules. It is almost free.
3. **Scale B1 -> B2: +$12.41/month.** Memory peaks at 94-99 % every day on 1.75 GB, so a restart from memory pressure is the most likely outage. B2 doubles the RAM (and the cores, which helps the 100 % CPU peaks). Together with item 1 the net change is **about -$0.73/month**. Scaling within Basic restarts the app once; do it outside working hours.
4. **Log Analytics diagnostic setting (App Service console + HTTP logs) with a daily cap of about 0.05 GB: about $0.** Useful for post-mortems. Keep the categories narrow.
5. **P0v3 only when zero-downtime deploys (slots) become a requirement:** +$29.24/month with a 1-yr savings plan (+$48.91 PAYG, +$17.95 3-yr). This is roughly 2.4x the cost of B2 for +0.5 GB more RAM plus slots. Not worth it yet, because zero-downtime deploys are desirable but not required and the user base is small.

The shared Postgres needs no change: credits are full, CPU is low and storage is at 21 %. Keep an eye on connections (max 32) and memory now that both apps use it.

**Net effect of 1-4: cadocmgr's own cost goes from about $30.7 to about $30.1/month, with twice the memory and two new alerts.**

## Azure changes 2026-12-04

Applied with user approval (items 1, 2 and 4 of the recommendation). The plan was not scaled (separate change); Postgres, Key Vault, app settings and workflows were not touched.

1. **Availability test `cadocmgr-health`**: locations 4 -> 2 (`us-va-ash-azr` Virginia, `us-ca-sjc-azr` San Jose; removed `us-il-ch1-azr`, `us-tx-sn1-azr`), frequency 300 s -> 600 s. Content match unchanged (`"stale":false`, 200): the match is one substring, so adding `"db":true` would depend on key order in the body. Alert `cadocmgr-health-failing` unchanged: `failedLocationCount = 2` (now 2 of 2), every 5 min over 15 min, severity 2, action group `cadocmgr-alerts`.
   Revert: `MSYS_NO_PATHCONV=1 az resource update -g projectfinder -n cadocmgr-health --resource-type Microsoft.Insights/webtests --set properties.Frequency=300 --set 'properties.Locations=[{"Id":"us-va-ash-azr"},{"Id":"us-il-ch1-azr"},{"Id":"us-ca-sjc-azr"},{"Id":"us-tx-sn1-azr"}]'`
2. **Metric alerts** (action group `cadocmgr-alerts`, severity 2):
   - `cadocmgr-memory-high`: `cadocmgr-plan` MemoryPercentage average > 90 over 15 min, evaluated every 5 min.
   - `cadocmgr-http5xx`: `nya-cadocmgr-api` Http5xx total > 10 over 5 min, evaluated every 5 min.
   Revert: `az monitor metrics alert delete -g projectfinder -n <name>`.
3. **Diagnostic setting `cadocmgr-to-la`** on `nya-cadocmgr-api`: AppServiceConsoleLogs, AppServiceHTTPLogs, AppServicePlatformLogs -> `projectfinder-logs` (no metrics). The workspace (shared with projectfinder) was left as is: retention 30 days, daily cap unlimited. Recommended: a workspace cap of about 0.1-0.2 GB/day, agreed with the projectfinder owner (the cap stops ingestion for both apps when hit).
   Revert: `MSYS_NO_PATHCONV=1 az monitor diagnostic-settings delete -n cadocmgr-to-la --resource /subscriptions/a1112a60-a9bc-4655-86c4-e9ac11669359/resourceGroups/projectfinder/providers/Microsoft.Web/sites/nya-cadocmgr-api`
