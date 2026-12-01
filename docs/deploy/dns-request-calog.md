# DNS request: calog.nyase.com

Please add this record for the new CA log web app (Azure Static Web App):

| Where | Type | Name | Value | TTL |
|---|---|---|---|---|
| GoDaddy (public DNS for nyase.com) | CNAME | `calog` | `proud-sea-07346c510.6.azurestaticapps.net` | 1 hour |
| Internal DNS (the nyase.com zone on srv-hypv01 / nyase-dcla2022) | CNAME | `calog` | `proud-sea-07346c510.6.azurestaticapps.net` | default |

Notes:
- Both are needed: the office DNS servers answer for nyase.com internally, so without the
  internal record people in the office cannot reach the site.
- No other records are needed. Azure validates the domain through this CNAME and issues the
  HTTPS certificate itself; nothing to buy or install.
- Please reply when done; the app side is switched on after that (about 10 minutes).

## After DNS is live (done by the app owner, not IT)
1. `az staticwebapp hostname set -g projectfinder -n nya-cadocmgr-web --hostname calog.nyase.com`
   (Azure validates the CNAME and issues the certificate).
2. Entra SPA app: add redirect URI `https://calog.nyase.com/redirect.html` (keep the old one).
3. API app setting `FRONTEND_URL`: put `https://calog.nyase.com` first (post-ACC-connect
   redirect), keep the azurestaticapps.net address after it (CORS for both).
4. Check sign-in, the RFI views and an ACC reconnect redirect on the new address.
