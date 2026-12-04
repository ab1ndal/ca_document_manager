# Azure migration research: CA Document Manager

Date: 2026-11-25. Research only. No app code or Azure resources were changed.
Prices are rough list-price estimates (US East 2, pay-as-you-go). Check them on the Azure pricing pages before you commit.

> **Update (v2, Task 8): the app is now ASGI.** The Bottle app, `backend/wsgi.py`, Redis (`token_store.py`, `redis_client.py`) and `backend/platforms/` were deleted. The API is FastAPI, built by the factory `backend.app:create_app`; locally `python -m backend.main` runs uvicorn. Read every Bottle/WSGI/Gunicorn/Redis detail below as historical. On App Service the startup command becomes, for example, `gunicorn -k uvicorn.workers.UvicornWorker --bind=0.0.0.0 --timeout 600 --workers 1 "backend.app:create_app()"` (add `gunicorn`), or `python -m uvicorn backend.app:create_app --factory --host 0.0.0.0 --port 8000 --proxy-headers`. Storage is Postgres (`nya-codesearch-cus`, Entra-token auth), not Table Storage; login is MSAL + bearer tokens, not Easy Auth. Each worker process runs its own in-process sync scheduler (`SYNC_EVERY_SECONDS`, default 600; set it to `0` on all but one worker or instance if you want exactly one), and the Postgres advisory lock keeps syncs from overlapping either way.

## Recommendation summary

| # | Decision | Recommendation |
|---|---|---|
| 1 | Hosting | **One Linux App Service (Python 3.11/3.12) on a B1 plan.** It serves both the Bottle API and the built `frontend/dist`, from one origin. About $13/mo for compute, about $15–18/mo all in. |
| 2 | Storage | **Drop Redis. Use Azure Table Storage** (a few cents a month) with managed identity, and use ETag concurrency for the rotating refresh token. Don't use Azure Cache for Redis: it retires on 2028-09-30. |
| 3 | Secrets | **Key Vault + system-assigned managed identity + App Service Key Vault references.** No code change is needed for `os.getenv`. |
| 4 | User login | **App Service Easy Auth (Entra ID), with no MSAL.** Read `X-MS-CLIENT-PRINCIPAL` in Bottle and store `oid` + UPN as `decidedBy`. |
| 5 | APS / CORS | Register `https://<host>/callback` in the APS app. Same-origin hosting removes the need for CORS. Tighten the current CORS hook, which reflects any origin. |
| 6 | Desktop launcher | **Retire it** for users. Keep it only as a local dev tool. Remove pywebview, pythonnet and pyinstaller from the server dependency set. |
| 7 | Resource group | **Use a dedicated group, `rg-cadocmgr-prod-eastus2`.** `projectfinder` is already a shared catch-all group (3 workloads, 3 regions), and its name doesn't describe this app. |

## 1. Hosting

| Option | Fit for this app | Rough $/mo | Verdict |
|---|---|---|---|
| **App Service Linux B1 (API + static files on one site)** | Native Python/Gunicorn and WSGI (`backend/wsgi.py` already exposes `app`). Easy Auth and Key Vault references are built in. Always on, so no cold start. Request timeout is about 230 s, which is fine for zip downloads. | ~13 (B1) | **Recommended** |
| App Service on the existing `projectfinder-plan` (B1, eastus2) | $0 extra compute, but the app must be created in the `projectfinder` group (App Service webspace rule: plan and app must share the same group, region and OS at creation). It also shares 1 core / 1.75 GB with Project Finder. | ~0 | Possible fallback if cost is the main concern (see section 7) |
| Container Apps (Consumption) | Scales to zero, and the free grant (180k vCPU-s / month) probably covers usage. But it needs a Dockerfile, a container registry (ACR Basic ~$5) and cold starts. Easy Auth is available. | ~0–8 | Overkill for this team. Reconsider only if you containerize anyway. |
| Static Web Apps Standard + linked App Service | SWA "bring your own API" needs Standard (~$9) and a backend (~$13), and allows only `/api/*` routes with a **45 s per-request cap**. `/callback` isn't under `/api`, and a large zip download could exceed 45 s. | ~22+ | Not worth it |
| Functions | Would mean rewriting the Bottle routes. | — | No |

Work needed for the App Service route (app code, later):
- Startup command: `gunicorn --bind=0.0.0.0 --timeout 600 --workers 2 backend.wsgi:app`. Add `gunicorn` to the dependencies; Waitress isn't used on Linux App Service.
- **Bottle doesn't serve `frontend/dist` today.** Add a `static_file` catch-all for non-`/api` paths, or deploy dist alongside and route to it.
- **Frontend fallback trap.** `API_BASE = import.meta.env.VITE_API_BASE_URL || "http://localhost:8000"` appears in 4 files. An empty string still falls back to localhost. Either set `VITE_API_BASE_URL=https://<host>` at build time, or change `||` to `??` and build with `VITE_API_BASE_URL=""`.
- **Dependencies.** `pyproject.toml` pulls in pywebview, pythonnet, pyinstaller, fastembed, numpy and pandas. The App Service build (Oryx) installs everything, which is slow and may fail on Linux (pythonnet). Ship a lean `requirements.txt` or Poetry group for the server.

## 2. Storage (Redis replacement)

| Option | Status (as of 2026-11) | Cost at this scale | Fit |
|---|---|---|---|
| Azure Cache for Redis (Basic/Std/Premium) | **Retiring on 2028-09-30.** Instances are disabled from 2028-10-01. Microsoft says to move to Azure Managed Redis now. Enterprise tiers retire on 2027-03-31. | ~$16+ | Don't start new work on it |
| Azure Managed Redis | The current Redis offering. Clustered by default, which requires a cluster-aware `redis-py` client. Supports Entra ID auth. | Smallest SKUs cost several times the whole app (check the pricing page). | Overkill for a few KB of JSON |
| **Azure Table Storage** (StorageV2 account) | GA. `azure-data-tables` SDK, `DefaultAzureCredential`, role *Storage Table Data Contributor*. ETag `match_condition` gives optimistic concurrency. | < $1 | **Recommended** |
| Cosmos DB for NoSQL, serverless | GA and also fine. Better if you later need queries across decisions. | ~$0–2 | Good alternative, but more setup |
| Keep Upstash | Works from Azure without changes, but stays an external vendor with a URL secret. | current | Acceptable for a short interim |

Suggested table layout: one table `cadocmgr`. `PartitionKey` is one of `token`, `config` or `decision`. `RowKey` is the session id, the config key, or `<rfiId>`. Store the value as a JSON string property. Only `token_store.py` and `redis_client.py` change; the API stays `set_config` / `get_config` / `set_tokens` / `get_tokens`.

**Refresh-token rotation:** under Gunicorn with more than one worker (or more than one instance), two workers can refresh at once. The losing worker then holds an already-rotated, invalid refresh token, which breaks the shared login. Fix it with a conditional write on the `token` entity's ETag: if the write fails, re-read the token and don't refresh again. Alternatively, run 1 worker.

## 3. Secrets: Key Vault + managed identity

| Today (`.env`) | Azure | Mechanism |
|---|---|---|
| `APS_CLIENT_ID` | App setting (not secret) | plain |
| `APS_CLIENT_SECRET` | Key Vault secret `aps-client-secret` | `@Microsoft.KeyVault(VaultName=kv-cadocmgr-prod;SecretName=aps-client-secret)` |
| `APS_REDIRECT_URI`, `FRONTEND_URL`, `ACC_PROJECT_ID` | App settings | plain |
| `REDIS_URL` | **Removed.** Replaced by `TABLES_ENDPOINT=https://stcadocmgrprod.table.core.windows.net` with no key; managed identity authenticates. | plain |
| Rotating APS refresh token | **Table Storage, not Key Vault.** Key Vault references are cached and not meant for values that change every hour. | data store |

Steps: enable a system-assigned identity on the web app, give it *Key Vault Secrets User* on the vault (RBAC model), and give it *Storage Table Data Contributor* on the storage account.

Code impact: none for the existing `os.getenv` calls. `load_dotenv()` doesn't override real environment variables, so local `.env` keeps working. New code is only the `azure-data-tables` + `azure-identity` storage adapter.

## 4. Entra ID login

| | Easy Auth (App Service) | MSAL in React |
|---|---|---|
| Code | None for login. The backend decodes one header. | MSAL.js setup in React, plus backend JWT validation (JWKS, audience, issuer). |
| Session | Cookie on the same origin, so `fetch` calls just work. | Bearer tokens on every call. |
| Fit for the same-origin site in §1 | **Best** | Needed only if the API were on a separate host |

Settings: Authentication, then Microsoft provider (single tenant, nyase.com), with "Require authentication" turned on. On the Enterprise app, set **Assignment required = Yes** and assign the team's security group. Without that, everyone in the tenant can get in.

Backend identity (Bottle):
```python
import base64, json
from bottle import request
def current_user():
    raw = request.headers.get("X-MS-CLIENT-PRINCIPAL")
    if not raw: return None                      # local dev: fall back only when WEBSITE_SITE_NAME is unset
    p = json.loads(base64.b64decode(raw))
    c = {x["typ"]: x["val"] for x in p.get("claims", [])}
    return {"oid": c.get("http://schemas.microsoft.com/identity/claims/objectidentifier"),
            "upn": request.headers.get("X-MS-CLIENT-PRINCIPAL-NAME")}
```
Store `decidedBy = {oid, upn}` plus a timestamp on each decision. Use `oid` as the stable key and `upn` for display. Claims names pass through App Service's claim mapping (for example `tid` becomes the long URI form), so log one decoded principal to confirm the names before relying on them. Clients can't inject these headers when Easy Auth is enabled.

## 5. APS callback and CORS

| Item | Change |
|---|---|
| APS app (aps.autodesk.com) | Add callback `https://<app-host>/callback`. Keep `http://localhost:8000/callback` for dev if the APS app allows more than one callback URL; otherwise use a separate dev APS app. *Verify in the APS portal.* |
| `APS_REDIRECT_URI` | Set it to the new URL in App settings. |
| `FRONTEND_URL` | `https://<app-host>/` (same origin). |
| `/api/login` | Leave it reachable only to signed-in users (Easy Auth already does this). Consider limiting "connect ACC" to an admin, because it replaces the firm-wide shared token. |
| CORS | `after_request` currently echoes **any** `Origin` with `Allow-Credentials: true`. With same-origin hosting, remove it, or limit it to `http://localhost:5173` in dev. Don't also enable App Service platform CORS; it overrides app headers. |
| Custom domain (optional) | e.g. `cadocs.nyase.com`. Requires a CNAME and a free managed certificate (B1 supports it). Re-register the APS callback if you add one. |

## 6. pywebview desktop launcher

| Option | Assessment |
|---|---|
| Keep as is (bundled backend + local `.env`) | Every desktop would hold the APS secret and its own token. That conflicts with the single shared hosted login. |
| Point it at the hosted URL | Works, because the webview would load `https://<host>` and Entra sign-in happens inside it. But it only replaces a browser bookmark, and the CSV `save_file` bridge isn't needed now that ExcelJS exports in the browser. |
| **Retire it (recommended)** | Give users a bookmark, or an Edge "Install this site as an app" shortcut. Keep `dev_launcher.py` for local work if useful. Drop pywebview, pythonnet and pyinstaller from the server dependencies. |

## 7. Resource group naming

What `az` showed (read-only; subscription "NYA Azure Files Pay-As-You-Go"):

| Fact | Detail |
|---|---|
| `projectfinder` group location | westus2 (metadata only) |
| What it holds | 26 resources from at least 3 workloads: **Project Finder** (App Service + B1 plan, Container Apps env/job, storage, Foundry, logs), **Code Search** (`nya-codesearch` web app + B1 plan, PostgreSQL Flexible Server, load-test app on F1, alerts, Foundry), and **Review Hub** (`reviewhub-foundry`). |
| Regions inside it | eastus2, centralus, global |
| Tags | none on the group |
| Other groups | `mailarchiver`, `nya-timesheet-rg` |

CAF pattern: `rg-<workload>[-<component>]-<env>[-<region>]`, with abbreviations such as `app`, `asp`, `kv`, `st`, `appi`, `log`. `projectfinder` doesn't follow it, and the name describes a different product (project search), not an RFI tracker.

| Factor | Share `projectfinder` | Dedicated group |
|---|---|---|
| Lifecycle | Deleting or redeploying one app risks the others. The group is already mixed. | Delete or recreate the group cleanly. |
| RBAC | Contributor on the group would expose Project Finder, Code Search and the PostgreSQL server. | Grant just this app's maintainers. |
| Cost tracking | Needs tags on every resource. Today there are none. | Cost by group works out of the box. |
| Blast radius | Accidental `az group delete` would remove 3+ apps. | Contained. Add a `CanNotDelete` lock on prod. |
| Cost | $0 extra compute if the app co-hosts on `projectfinder-plan`. | +~$13/mo for its own B1 plan. |

**Proposal: a dedicated group in eastus2, the same region as the firm's other App Service workloads.**

| Resource | Name | Notes |
|---|---|---|
| Resource group | `rg-cadocmgr-prod-eastus2` | add `rg-cadocmgr-dev-eastus2` only if a dev environment is needed |
| App Service plan | `asp-cadocmgr-prod-eastus2` | B1 Linux |
| Web app | `app-cadocmgr-prod` | globally unique; the host is `app-cadocmgr-prod.azurewebsites.net` (newer apps may get a regional random-suffix host name) |
| Key Vault | `kv-cadocmgr-prod` | 3–24 chars, globally unique; soft delete holds the name for 90 days after deletion |
| Storage account | `stcadocmgrprod` | 3–24 chars, lowercase letters and digits only |
| App Insights / Log Analytics | `appi-cadocmgr-prod` / `log-cadocmgr-prod` | or reuse an existing workspace |
| Tags | `workload=ca-document-manager`, `env=prod`, `owner=<team>`, `costCenter=<…>` | |

Alternative workload token: `catracker` (`rg-catracker-prod-eastus2`), if the app is renamed around RFI/review tracking.

Separately, consider splitting `projectfinder` into `rg-projectfinder-prod-eastus2` and `rg-codesearch-prod-centralus` later. App Service resources can't simply be moved to share plans, so that means re-creating them.

## Risks and open questions

| # | Risk / question | Note |
|---|---|---|
| 1 | The shared ACC refresh token expires after 15 days without use. | If nobody uses the app for 15 days, someone must re-login. Option: a weekly keep-alive refresh (WebJob or Logic App timer). |
| 2 | Concurrent refresh with a rotating token | See §2. Use ETag-guarded writes or a single worker. |
| 3 | Session model is `X-Session-Id: "global"` | Anyone past Easy Auth uses the firm's ACC identity. Acceptable for one team, but log `decidedBy` and the ACC actions per Entra user. |
| 4 | APS multi-callback support | Confirm before cutover; otherwise use a separate dev APS app. |
| 5 | Data migration from Upstash | Small. A one-off script copies `config:*` keys. Tokens can be re-created by logging in once. |
| 6 | Tenant policy | Check whether nyase.com requires admin consent for the new Entra app registration, and whether an Azure Policy enforces tags or naming. |
| 7 | Prices and SKUs | Not fetched from pricing pages here. Confirm B1, Managed Redis and Table prices for eastus2. |
| 8 | Who owns the subscription / group creation | Creating `rg-cadocmgr-*` needs Contributor (or Owner for role assignments) at subscription scope. |
| 9 | Out-of-date risk | Redis retirement dates and the Easy Auth claim mapping were current on Learn as of 2026-11. Re-check before acting. |

## Sources

- Azure Cache for Redis retirement FAQ: https://learn.microsoft.com/azure/azure-cache-for-redis/retirement-faq
- Retirement blog: https://techcommunity.microsoft.com/blog/azure-managed-redis/azure-cache-for-redis-retirement-what-to-know-and-how-to-prepare/4458721
- Migrating to Azure Managed Redis (SKU choice, non-HA option): https://learn.microsoft.com/azure/redis/migrate/migrate-basic-standard-premium-understand
- Azure Managed Redis tiers: https://learn.microsoft.com/azure/redis/overview#choosing-the-right-tier
- Configure Linux Python on App Service (Gunicorn, startup command): https://learn.microsoft.com/azure/app-service/configure-language-python
- Key Vault references in App Service: https://learn.microsoft.com/azure/app-service/app-service-key-vault-references
- Easy Auth user identities / `X-MS-CLIENT-PRINCIPAL`: https://learn.microsoft.com/azure/app-service/configure-authentication-user-identities
- Entra provider for App Service (authorization, claims mapping): https://learn.microsoft.com/azure/app-service/configure-authentication-provider-aad
- Static Web Apps API constraints (Standard plan, `/api` only, 45 s): https://learn.microsoft.com/azure/static-web-apps/apis-overview
- SWA + App Service linking: https://learn.microsoft.com/azure/static-web-apps/apis-app-service
- Container Apps billing / free grant: https://learn.microsoft.com/azure/container-apps/billing
- App Service plan moves (webspace = group + region + OS): https://learn.microsoft.com/azure/app-service/app-service-plan-manage#move-an-app-to-another-app-service-plan
- Azure Tables Python SDK (Entra auth, roles): https://learn.microsoft.com/python/api/overview/azure/data-tables-readme
- CAF naming convention: https://learn.microsoft.com/azure/cloud-adoption-framework/ready/azure-best-practices/resource-naming
- CAF abbreviations: https://learn.microsoft.com/azure/cloud-adoption-framework/ready/azure-best-practices/resource-abbreviations
- Pricing (not fetched; verify): https://azure.microsoft.com/pricing/details/app-service/linux/ , https://azure.microsoft.com/pricing/details/managed-redis/ , https://azure.microsoft.com/pricing/details/storage/tables/
