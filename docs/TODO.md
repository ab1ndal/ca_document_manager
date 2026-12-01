# CA Document Manager v2 — TODO

Status board for the launch goals. Updated as work lands (newest status first in each section).
Detail and history: `docs/superpowers/plans/remaining-tasks.md`. Branch: `v2` (v1 frozen on `main`, tag `v1-final`).

Legend: `[x]` done · `[~]` in progress · `[ ]` not started · **(you)** needs the user

## Current status (2026-12-01, session 2)
- Local `v2` (not pushed yet — pushing deploys to Azure): merged initials retry, Custom Search
  removal, field catalog plan + Tasks 1–4, CI/CD workflows, token encryption. Full suite incl.
  Postgres: 891 passed; frontend 215 passed, lint + build clean.
- **Deploy order (blocking):** (1) **(you)** stop the old local API on port 8000 — old code would
  misread encrypted tokens once Azure writes them; (2) push `v2` → GitHub Actions deploys API +
  frontend; (3) check `/api/health` on Azure; (4) `python -m backend.tokens_cli reseal`;
  (5) restart local API on new code (`.env` now has `TOKEN_ENC_KEYS`, `SYNC_EVERY_SECONDS=0`).
- **(you)** Autodesk APS app: add callback `https://nya-cadocmgr-api.azurewebsites.net/callback`
  (only needed to Connect/reconnect ACC from Azure; syncing works without it).
- **(you)** Render dashboard: confirm the service deploys from `main` (or turn Auto-Deploy off).
- `main` locked on GitHub (read-only, admins included), tag `v1-final` protected: Render/Vercel
  production stays on `v1-final` (`230b586`). `v2` pushes only make Vercel *Preview* builds.
- Local `main` has one unpushed commit `1826cd1` ("pre-v2 snapshot") — the lock blocks pushing it.
- `.env` backup before edits: `backups/.env.bak-20261201` (git-ignored).

## Goal 1 — UCSF moves from v1 to v2

### Built
- [x] Projects, roles (Admin/Principal/PM/Staff), setup page — reviewed incl. Codex adversarial
- [x] Single database `cadocmgr` (renamed from `cadocmgr_dev`, 2026-12-01)
- [x] UCSF members loaded (4 PM, 7 Staff)
- [x] Increment rules: RFI listed in every matching increment; title + Increment field govern over
      question mentions; "INC 2-4" = 2, 3, 4
- [x] RFI detail panel (full question, responses, people, dates) + Accept/Reject/Undo inside it
- [x] Download all attachments (zip) + per-file download
- [x] Full ACC activity history + RFI comments in the panel (backfills over the next full syncs)
- [x] Member initials (default from name, conflict-safe, editable in People)
- [x] Custom Search view retired: views are INC 1–6 only (stored config/visit rows left as is)
- [x] Postgres test run (800 passed), migrations 6–7 applied to `cadocmgr`, UCSF initials
      backfilled (11 members)
- [x] Initials field retries transient save errors (offline/timeout/5xx) with the same value
- [x] Merged worktrees cleaned up
- [ ] One-time live check: ACC comments call matches the docs (do once local API restarted)

### Release
- [ ] **(you)** Browser check of the RFI logs (checkpoint): sign-in, INC 1–6,
      Accept/Reject/Undo, detail panel, attachments, export, setup page, People
- [x] v1 production pinned: `main` locked, `v1-final` tag protected
- [~] Azure deployment (RG `projectfinder`, centralus)
  - [x] Deployment as code: `.github/workflows/v2-api.yml`, `v2-frontend.yml`,
        `frontend/public/staticwebapp.config.json`, runbook `docs/deploy/azure.md`
  - [x] Provisioned: plan `cadocmgr-plan` (B1 Linux), web app `nya-cadocmgr-api` (Py 3.12,
        Always On, HTTPS-only, MI, health check `/api/health`, app settings with Key Vault refs),
        Key Vault `nya-cadocmgr-kv` (`aps-client-secret`, `token-enc-keys`), SWA
        `nya-cadocmgr-web` (proud-sea-07346c510.6.azurestaticapps.net)
  - [x] Postgres: MI role `nya-cadocmgr-api`; tables owned by NOLOGIN `cadocmgr_owner` (you + MI
        members, per-DB default role) so migrations from either side work
  - [~] Postgres firewall rules `cadoc-out-*` for the web app's outbound IPs (running)
  - [x] GitHub OIDC app `cadocmgr-github-deploy` (federated: environment `production`, which is
        limited to branch `v2`); repo variables set; Entra SPA redirect for the SWA added
  - [ ] First deploy (push `v2`) → health check → `reseal` → health alert
  - [ ] **(you)** APS callback URL (see status above)
- [x] Token encryption at rest (`TOKEN_ENC_KEYS`, Fernet, legacy plaintext still reads;
      `python -m backend.tokens_cli reseal` after first deploy)
- [x] v1 and v2 use separate ACC token chains (v2 connected fresh in its setup page)
- [ ] Side-by-side run v1 vs v2 → **(you)** accept → retire Render/Vercel/Upstash
- [ ] Tag release `v2.0.0`

## Goal 2 — Admins set up new projects (next project due a few weeks after 2026-11-30)
- [x] Create project, connect ACC, pick ACC project, add people
- [x] Designs written: field catalog, condition builder (filters), highlight rules
- [~] Piece 2 — field catalog per project: plan `docs/superpowers/plans/2026-12-01-field-catalog.md`;
      Task 0 baseline `backups/snapshot-field-catalog-baseline.json`; Tasks 1–4 merged; next
      wave B (5, 7). Decided: Increment options stay field-list-only until Piece 3;
      `python-multipart` OK
- [ ] Piece 3 — condition builder: editable scope, base filters, saved views; UCSF proven
      identical (1 clean snapshot + 3 days side by side)  ← critical path for a 2nd project
- [ ] Piece 4 — highlight rules (replaces flags.json)

## Goal 3 — Submittals (after goals 1 and 2)
- [ ] Not started

## Later / backlog
- [ ] In-app RFI assignment suggestions (needs every member + initials first)
- [ ] Per-engineer summary (open/overdue per engineer)
- [ ] UI polish: one Refresh button + admin menu, denser rows, saved-search chip, continuous scroll
- [ ] Region-aware ACC URLs (only US today)
