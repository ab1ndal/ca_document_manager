# Deploying v2 to Azure

v2 deploys from the `main` branch of `ab1ndal/ca_document_manager` with GitHub Actions (since
2026-12-04; before that from `v2`, now kept only as history). Work lands on `main` through pull
requests: merging a PR is the deploy. v1 is kept at tag `v1-final`.

| Piece | Azure resource | Workflow | Runs when |
|---|---|---|---|
| API (FastAPI) | App Service, Linux, Python 3.12, B1, Always On, system-assigned managed identity | `.github/workflows/v2-api.yml` | push to `main` touching `backend/**`, `pyproject.toml`, `poetry.lock` or the workflow; or a manual run |
| Frontend (React/Vite) | Static Web App, Free | `.github/workflows/v2-frontend.yml` | push to `main` touching `frontend/**` or the workflow; or a manual run |
| Database | existing `cadocmgr` on `nya-codesearch-cus` (Azure Database for PostgreSQL) | none | |

GitHub signs in to Azure with OIDC (a federated credential on an Entra app registration).
No Azure secret is stored in GitHub: the API deploys with the OIDC login, and the frontend
workflow reads the Static Web App deployment token at run time (`az staticwebapp secrets list`)
and masks it.

## What the workflows do

**API** (`v2-api.yml`)
1. `test`: Poetry 2.1.4 + export plugin, Python 3.12, `poetry check --lock`, `poetry install`,
   `poetry run pytest -q`. In-memory fakes only: `PG_TEST_DB` and `RUN_LIVE` are never set, so
   the Postgres contract and live ACC tests are skipped. It then exports `requirements.txt`
   (`poetry export --only main`, with hashes) and zips `backend/` (including
   `backend/userInput/`) + `requirements.txt` + the runtime dependencies, installed in CI
   (`pip install --only-binary=:all: --target .python_packages/lib/site-packages`, ubuntu +
   Python 3.12 = the App Service image), so the package deployed is the one that was tested.
2. `deploy` (environment `production`): OIDC login, `azure/webapps-deploy@v3` with the zip.
   App Service does no build (`SCM_DO_BUILD_DURING_DEPLOYMENT=false`, `ENABLE_ORYX_BUILD=false`);
   `PYTHONPATH` points at the shipped `.python_packages`. The job then waits for `/api/health`
   to return 200. First deploy with a server-side Oryx build of 88 packages took 6m06s
   (build 3m44s); the slimmed, prebuilt package skips that build.
3. Only one API deploy runs at a time (`concurrency: v2-api-deploy`, queued, never cancelled
   mid-deploy).

**Frontend** (`v2-frontend.yml`)
1. `build`: Node 22, `npm ci`, `npm run lint`, `npm test` (vitest), `npm run build` with the
   `VITE_*` repository variables. It then writes the API origin (from `VITE_API_BASE_URL`) into
   the CSP placeholder `__API_ORIGIN__` in `dist/staticwebapp.config.json` and fails if the
   placeholder is left or the JSON is broken.
2. `deploy` (environment `production`): OIDC login, read the SWA deployment token, upload
   `dist` with `Azure/static-web-apps-deploy@v1` (`skip_app_build: true`).

`frontend/public/staticwebapp.config.json` (copied into `dist` by Vite):
- SPA fallback: unknown paths are served `/index.html`; `/assets/*`, `/redirect.html` and files
  with a static extension are not rewritten (a missing asset is a real 404).
- `index.html` (and every non-asset response) is `Cache-Control: no-cache`; hashed
  `/assets/*` are cached for a year, immutable.
- CSP: scripts from this origin only (no inline scripts, no eval). `connect-src` allows the API
  origin and `login.microsoftonline.com` (MSAL); `frame-src` allows
  `login.microsoftonline.com` and this origin (MSAL silent renewal in a hidden iframe that ends
  on `/redirect.html`), which is also why `frame-ancestors 'self'` / `X-Frame-Options:
  SAMEORIGIN` instead of `none`/`DENY`. Styles allow `'unsafe-inline'` (React style attributes,
  AG Grid's theme injects `<style>`) and Google Fonts (`fonts.googleapis.com`,
  `fonts.gstatic.com`, used by `src/index.css`). Images allow `data:`/`blob:`.
- HSTS, `nosniff`, strict referrer policy, a restrictive Permissions-Policy, COOP same-origin.

If the frontend starts calling another origin (a CDN, a new API host), add it to the CSP.

## Repository variables (Settings > Secrets and variables > Actions > Variables)

All are **variables**, not secrets; none of them is sensitive.

| Variable | Example | Used by |
|---|---|---|
| `AZURE_CLIENT_ID` | client id of the GitHub deploy app registration | both |
| `AZURE_TENANT_ID` | the firm's Entra tenant id | both |
| `AZURE_SUBSCRIPTION_ID` | subscription holding the resources | both |
| `AZURE_WEBAPP_NAME` | `cadocmgr-api` | API |
| `AZURE_STATIC_WEB_APP_NAME` | `cadocmgr-web` | frontend |
| `AZURE_STATIC_WEB_APP_RESOURCE_GROUP` | `rg-cadocmgr` | frontend |
| `VITE_API_BASE_URL` | `https://cadocmgr-api.azurewebsites.net` (https, no trailing path) | frontend build + CSP |
| `VITE_ENTRA_TENANT_ID` | the firm's Entra tenant id | frontend build |
| `VITE_ENTRA_CLIENT_ID` | client id of the SPA app registration | frontend build |
| `VITE_ENTRA_API_SCOPE` | `api://<api-app-id>/access_as_user` (same as local `.env.local`) | frontend build |

Also create the GitHub **environment** `production` (Settings > Environments), optionally with
required reviewers and a "Deployment branches: `main` only" rule. Both deploy jobs use it, which
is what the federated credential below trusts.

## App Service app settings

Set on the web app (Configuration > Application settings, or `az webapp config appsettings
set`). Values in angle brackets are yours to fill in.

| Setting | Value | Notes |
|---|---|---|
| `APP_ENV` | `prod` | default is `prod`; set it explicitly. Binds `0.0.0.0` |
| `AUTH_MODE` | `entra` | `dev` is refused outside loopback/dev anyway |
| `ENTRA_TENANT_ID` | `<tenant id>` | required for `entra` |
| `ENTRA_API_AUDIENCE` | `<API app id URI or client id, same as local>` | required for `entra` |
| `FRONTEND_URL` | `https://<swa-default-host>` (and the custom domain later, comma-separated; first one = post-login redirect) | also the CORS allow-list |
| `APS_CLIENT_ID` | `<APS app client id>` | |
| `APS_CLIENT_SECRET` | `@Microsoft.KeyVault(SecretUri=https://<vault>.vault.azure.net/secrets/aps-client-secret/)` | Key Vault reference |
| `APS_REDIRECT_URI` | `https://<webapp>.azurewebsites.net/callback` | must also be added to the APS app's callback URLs |
| `TOKEN_ENC_KEYS` | `@Microsoft.KeyVault(SecretUri=https://<vault>.vault.azure.net/secrets/token-enc-keys/)` | Fernet keys for ACC tokens at rest (format per the token-encryption change) |
| `PG_HOST` | `nya-codesearch-cus.postgres.database.azure.com` | also the code default |
| `PG_DB` | `cadocmgr` | the one v2 database (shared with the local dev API) |
| `PG_USER` | `<webapp name>` | the managed identity's Postgres role name (see below) |
| `FIRM_ADMINS` | `a@firm.com,b@firm.com` | |
| `FIRM_PRINCIPALS` | `c@firm.com` | |
| `FIRM_DIRECTORY_SOURCE` | `off` (default) or `graph` | the NYA list's Entra refresh; `graph` only after IT granted `User.Read.All` to the web app's managed identity (`docs/runbooks/firm-directory.md`); `off` is the kill switch |
| `FIRM_DIRECTORY_REFRESH_HOUR` | `5` (default) | Pacific hour the daily refresh is due from |
| `FIRM_EMAIL_DOMAINS` | optional, e.g. `nyase.com` | review suggestions only |
| `SYNC_EVERY_SECONDS` | `600` | interval incremental sync; Azure is the one syncing process |
| `FULL_SYNC_EVERY_SECONDS` | `86400` | full sync, only 01-05 Pacific |
| `SCM_DO_BUILD_DURING_DEPLOYMENT` | `false` | No server build: dependencies ship in the zip |
| `ENABLE_ORYX_BUILD` | `false` | Same |
| `PYTHONPATH` | `/home/site/wwwroot/.python_packages/lib/site-packages` | Where the shipped dependencies live |
| `FORWARDED_ALLOW_IPS` | `*` | uvicorn then trusts App Service's `X-Forwarded-Proto`/`-For`, so `request.url` is `https` behind the TLS front end. Safe here: the container is reachable only through the App Service front end |

Do **not** set: `APP_VERSION` (it would override the release in `backend/VERSION`; `/api/health` shows `<VERSION>+<sha12>`), `BIND_HOST` (prod default `0.0.0.0` is right), `PG_TEST_DB`, `RUN_LIVE`,
`AZURE_CLIENT_ID` / `AZURE_CLIENT_SECRET` / `AZURE_TENANT_ID` (Graph must use the system-assigned
identity), `WEB_CONCURRENCY` (the sync scheduler and refresh coordinator live in the process: run one
worker, one instance), `ACC_PROJECT_ID` (only for the one-off `projects_cli`). `PORT` is set by
App Service (8000) and read by `backend/main.py`.

Startup command: `python -m backend.main` (General settings > Startup Command). It runs from the
app root with the shipped dependencies on `PYTHONPATH`. `main.py` validates
settings first (fails fast on a missing setting; see Log stream), then runs uvicorn on
`0.0.0.0:$PORT`.

Behind App Service's TLS proxy nothing else needs code changes: the ACC OAuth redirect URI
comes from `APS_REDIRECT_URI` (not from the request), post-login redirects go to
`FRONTEND_URL`, and the OAuth nonce cookie is `Secure` whenever `APS_REDIRECT_URI` is https.

### Local dev after the cutover

The local dev API uses the same database (`cadocmgr`). Once Azure is syncing, run the local
API with `SYNC_EVERY_SECONDS=0` in your local `.env` so only Azure runs the scheduler (on-open
refreshes still work locally; the per-project sync lock keeps the two from overlapping).

## One-time provisioning checklist (not run by CI)

Run these yourself, once, with `az login` as someone who can create resources and role
assignments. Names are examples; keep them in sync with the repository variables.

```bash
SUB=<subscription id>
RG=rg-cadocmgr
LOC=centralus
PLAN=asp-cadocmgr
APP=cadocmgr-api              # -> AZURE_WEBAPP_NAME and PG_USER
SWA=cadocmgr-web              # -> AZURE_STATIC_WEB_APP_NAME
KV=kv-cadocmgr                # Key Vault (globally unique)
REPO=ab1ndal/ca_document_manager
az account set --subscription "$SUB"
```

- [ ] **Resource group**
  ```bash
  az group create -n "$RG" -l "$LOC"
  ```
- [ ] **App Service plan + web app** (Linux, Python 3.12, B1, Always On, HTTPS only, managed identity)
  ```bash
  az appservice plan create -g "$RG" -n "$PLAN" --is-linux --sku B1 -l "$LOC"
  az webapp create -g "$RG" -p "$PLAN" -n "$APP" --runtime "PYTHON:3.12" \
    --startup-file "python -m backend.main"
  az webapp identity assign -g "$RG" -n "$APP"            # system-assigned MI
  az webapp update -g "$RG" -n "$APP" --https-only true
  az webapp config set -g "$RG" -n "$APP" --always-on true --ftps-state Disabled \
    --min-tls-version 1.2 --http20-enabled true
  az webapp config set -g "$RG" -n "$APP" \
    --generic-configurations '{"healthCheckPath": "/api/health"}'
  az webapp log config -g "$RG" -n "$APP" --docker-container-logging filesystem
  ```
- [ ] **Static Web App** (Free; no GitHub link, the workflow uploads the build)
  ```bash
  az staticwebapp create -g "$RG" -n "$SWA" -l "$LOC" --sku Free
  az staticwebapp show -g "$RG" -n "$SWA" --query defaultHostname -o tsv   # -> FRONTEND_URL
  ```
  (Static Web Apps are only in some regions; if `centralus` is refused use `eastus2` or
  `westus2`. It is a global CDN either way.)
- [ ] **Key Vault** (RBAC mode) with the two secrets, readable by the web app's identity
  ```bash
  az keyvault create -g "$RG" -n "$KV" -l "$LOC" --enable-rbac-authorization true
  KV_ID=$(az keyvault show -n "$KV" --query id -o tsv)
  # give yourself "Key Vault Secrets Officer" on $KV_ID first if you cannot write secrets
  az keyvault secret set --vault-name "$KV" -n aps-client-secret --value "<APS client secret>"
  az keyvault secret set --vault-name "$KV" -n token-enc-keys --value "<Fernet key(s)>"
  MI=$(az webapp identity show -g "$RG" -n "$APP" --query principalId -o tsv)
  az role assignment create --assignee-object-id "$MI" --assignee-principal-type ServicePrincipal \
    --role "Key Vault Secrets User" --scope "$KV_ID"
  ```
  Generate a Fernet key with
  `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
  Keep the same key(s) the local dev API uses, since both read the same database.
- [ ] **App settings** (fill in; Key Vault references resolve once the role assignment exists)
  ```bash
  az webapp config appsettings set -g "$RG" -n "$APP" --settings \
    APP_ENV=prod AUTH_MODE=entra \
    ENTRA_TENANT_ID="<tenant id>" ENTRA_API_AUDIENCE="<api audience>" \
    FRONTEND_URL="https://<swa default hostname>" \
    APS_CLIENT_ID="<aps client id>" \
    APS_CLIENT_SECRET="@Microsoft.KeyVault(SecretUri=https://$KV.vault.azure.net/secrets/aps-client-secret/)" \
    APS_REDIRECT_URI="https://$APP.azurewebsites.net/callback" \
    TOKEN_ENC_KEYS="@Microsoft.KeyVault(SecretUri=https://$KV.vault.azure.net/secrets/token-enc-keys/)" \
    PG_HOST=nya-codesearch-cus.postgres.database.azure.com PG_DB=cadocmgr PG_USER="$APP" \
    FIRM_ADMINS="<emails>" FIRM_PRINCIPALS="<emails>" \
    SYNC_EVERY_SECONDS=600 FULL_SYNC_EVERY_SECONDS=86400 \
    SCM_DO_BUILD_DURING_DEPLOYMENT=false ENABLE_ORYX_BUILD=false FORWARDED_ALLOW_IPS="*" \
    PYTHONPATH=/home/site/wwwroot/.python_packages/lib/site-packages
  ```
  Check the Key Vault references show "Resolved" (Environment variables blade).
- [ ] **Postgres: let the managed identity in** (as the server's Entra admin)
  - Networking: allow the web app's outbound IPs
    (`az webapp show -g "$RG" -n "$APP" --query possibleOutboundIpAddresses -o tsv`) or
    "Allow public access from any Azure service", per the server's current firewall policy.
    This app uses only its own `cadoc-out-*` rules. Leave `allow-all-entra-only`
    (0.0.0.0-255.255.255.255) alone even though the portal warns about it: the server is shared,
    and CodeSearch relies on it: its GitHub-hosted runners (no fixed addresses) and its
    developers connect through it by design (CodeSearch `docs/DECISIONS.md`, 2026-10-16). The
    rule is safe enough because password login is disabled (Entra tokens only). Deleting it on
    2026-12-14 broke CodeSearch's deploys until it was restored on 2026-12-15. Removing it is
    CodeSearch's decision, not this app's.
  - Connected to the `postgres` database:
    ```sql
    SELECT * FROM pgaadauth_create_principal('cadocmgr-api', false, false);  -- = $APP
    ```
  - Connected to `cadocmgr`: the API runs schema migrations at startup, so it must own the
    schema objects together with whoever ran them so far (the local dev user). One way: a shared
    owner role that both log in as.
    ```sql
    CREATE ROLE cadocmgr_owner NOLOGIN;
    GRANT cadocmgr_owner TO "cadocmgr-api", "<your upn>";
    REASSIGN OWNED BY "<your upn>" TO cadocmgr_owner;        -- in cadocmgr only
    GRANT CONNECT, TEMP ON DATABASE cadocmgr TO cadocmgr_owner;
    GRANT USAGE, CREATE ON SCHEMA public TO cadocmgr_owner;
    ALTER ROLE "cadocmgr-api" IN DATABASE cadocmgr SET role = 'cadocmgr_owner';
    ALTER ROLE "<your upn>"   IN DATABASE cadocmgr SET role = 'cadocmgr_owner';
    ```
    Review `REASSIGN OWNED` first (`\dt` owners) and take a backup / snapshot before it.
- [ ] **Entra: GitHub deploy identity (OIDC)**
  ```bash
  GH_APP=$(az ad app create --display-name "github-cadocmgr-deploy" --query appId -o tsv)
  az ad sp create --id "$GH_APP"
  az ad app federated-credential create --id "$GH_APP" --parameters '{
    "name": "v2-production",
    "issuer": "https://token.actions.githubusercontent.com",
    "subject": "repo:ab1ndal/ca_document_manager:environment:production",
    "audiences": ["api://AzureADTokenExchange"]
  }'
  # least privilege: deploy to the web app, read the SWA token
  az role assignment create --assignee "$GH_APP" --role "Website Contributor" \
    --scope "$(az webapp show -g "$RG" -n "$APP" --query id -o tsv)"
  az role assignment create --assignee "$GH_APP" --role "Contributor" \
    --scope "$(az staticwebapp show -g "$RG" -n "$SWA" --query id -o tsv)"
  ```
  `AZURE_CLIENT_ID` = `$GH_APP`. The subject trusts only jobs in the `production` environment
  (both deploy jobs); lock that environment to the `main` branch.
- [ ] **Entra: SPA redirect URI** on the frontend app registration (`VITE_ENTRA_CLIENT_ID`):
  add `https://<swa default hostname>/redirect.html` as a **Single-page application** redirect
  URI (`msalConfig.redirectUri` is `<origin>/redirect.html`).
- [ ] **APS app** (aps.autodesk.com > your app): add callback URL
  `https://<webapp>.azurewebsites.net/callback` (keep the localhost one for dev).
- [ ] **GitHub**: create the `production` environment and the repository variables above.
- [ ] **First deploy**: push to `main` or run both workflows manually (Actions > Run workflow).
  Watch App Service > Log stream for `Settings`/migration errors; `/api/health` should say
  `"db": true`.
- [ ] **Health alert**: an availability test or Azure Monitor alert on `/api/health`
  (App Service health check already restarts an unhealthy instance).
- [ ] **Local dev**: set `SYNC_EVERY_SECONDS=0` in your local `.env` once Azure is syncing.

## Rotating TOKEN_ENC_KEYS

`TOKEN_ENC_KEYS` (Key Vault secret `token-enc-keys`) is a comma-separated list of Fernet keys. The
first key encrypts; any key decrypts. Rotate when a key may have leaked, or yearly. The API keeps
running throughout. Never paste key values into tickets, chat or docs.

1. New key (prints it once): `python -m backend.tokens_cli genkey`.
2. Key Vault: set a new version of `token-enc-keys` = `<new key>,<old key>` (new first).
   ```bash
   az keyvault secret set --vault-name <vault> -n token-enc-keys --value "<new key>,<old key>"
   ```
3. Restart the API: `az webapp restart -g <rg> -n <webapp>`. Key Vault references without a
   version refresh only every 24 h; a restart picks the new value up now. Check the reference
   shows "Resolved" (Environment variables blade).
4. Local dev: put the same `<new key>,<old key>` in your local `.env` (dev and prod share the
   `cadocmgr` database, so both must open every row). Restart any local API.
5. Re-encrypt every stored token with the new key (from the repo root, deployed `main` code, `.env`
   with the new list):
   ```bash
   python -m backend.tokens_cli reseal --dry-run   # counts only
   python -m backend.tokens_cli reseal
   ```
   Exit 0 with `unreadable: 0`. Exit 1 = some row opens with none of the keys: stop, do not
   drop any key, find which key sealed it.
6. Verify: `reseal --dry-run` again shows `would reseal: 0`; a project's sync runs (setup page or
   SyncStatus shows a fresh sync, no ACC 401 errors in the log stream).
7. Drop the old key: Key Vault value = `<new key>` only; same in the local `.env`.
8. Restart the API again (step 3) and the local API.

Keep the retired key offline for as long as backups sealed with it are kept (a restored dump needs
it; see `docs/runbooks/restore.md`). Key Vault purge protection is off (check:
`az keyvault show -n <vault> --query properties.enablePurgeProtection`): a deleted secret can be
purged for good, so an offline copy of the current keys matters.

## APS developer hub (check yearly)

- [ ] The APS app (`APS_CLIENT_ID`) sits in an Autodesk developer hub with access to the ACC APIs
  under Autodesk's 2025-26 APS business model (check: aps.autodesk.com > Developer hubs; app
  still active, no usage cap or payment needed for our call volume).
- [ ] Each owner's ACC account still lists the client id under Custom Integrations.

## Notes and follow-ups

- Runtime dependencies are only what the backend imports (33 packages incl. transitive, was
  88). The local prototype's `pandas`/`numpy`/`fastembed` sit in the optional Poetry group
  `prototype` (`poetry install --with prototype`); desktop-era packages are gone.
- Action versions are pinned to major tags (`@v4`, `@v2`, ...). Pin to commit SHAs if the repo
  adopts that policy.
- Scale: one B1 instance. Do not scale out or add workers without revisiting the in-process
  scheduler (the Postgres sync lock prevents double syncs, but each process would schedule).
