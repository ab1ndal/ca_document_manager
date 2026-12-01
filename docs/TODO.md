# CA Document Manager v2 — TODO

Status board for the launch goals. Updated as work lands (newest status first in each section).
Detail and history: `docs/superpowers/plans/remaining-tasks.md`. Branch: `v2` (v1 frozen on `main`, tag `v1-final`).

Legend: `[x]` done · `[~]` in progress · `[ ]` not started · **(you)** needs the user

## Current status (2026-12-01, session 2)
- `v2` pushed through `9f8253b`; since then merged locally: initials retry fix, Custom Search
  removal (Postgres suite re-running, then push).
- `main` is locked on GitHub (read-only, admins included) and tag `v1-final` is protected
  (no move/delete), so Render/Vercel production stays on `v1-final` (`230b586`). Pushes to `v2`
  only create Vercel *Preview* deployments.
- **(you)** Restart the local API: stop the old process on port 8000, then
  `poetry run python -m backend.main` (it is still on pre-migration code; harmless).
- **(you)** Render dashboard: confirm the service deploys from `main` (or turn Auto-Deploy off).
- Local `main` has one unpushed commit `1826cd1` ("pre-v2 snapshot") — the lock blocks pushing it.
- Parallel agents: field-catalog plan (Piece 2) in progress.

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
- [~] Azure deployment — decided: new B1 Linux plan (centralus), Static Web App frontend,
      GitHub Actions + OIDC deploying on push to `v2`; DB stays `cadocmgr` on
      `nya-codesearch-cus`. Plan next; **(you)** OK each resource: App Service (API), Static Web
      App, Entra redirect URIs, APS callback URL, Key Vault secrets, token encryption at rest,
      health alert
  - [x] Deployment as code: `.github/workflows/v2-api.yml`, `v2-frontend.yml`,
        `frontend/public/staticwebapp.config.json`, runbook `docs/deploy/azure.md`
  - [ ] **(you)** Provision per `docs/deploy/azure.md` checklist (resources, MI in Postgres,
        Key Vault, OIDC app, repo variables, `production` environment), then first deploy
- [~] Token encryption at rest: code on `feat/token-encryption` (`TOKEN_ENC_KEYS`, Fernet,
      legacy plaintext still reads; `python -m backend.tokens_cli reseal`). **(you)** generate
      the key, put it in `.env` + Key Vault, deploy, run `reseal`; Postgres contract run pending
- [x] v1 and v2 use separate ACC token chains (v2 connected fresh in its setup page)
- [ ] Side-by-side run v1 vs v2 → **(you)** accept → retire Render/Vercel/Upstash
- [ ] Tag release `v2.0.0`

## Goal 2 — Admins set up new projects (next project due a few weeks after 2026-11-30)
- [x] Create project, connect ACC, pick ACC project, add people
- [x] Designs written: field catalog, condition builder (filters), highlight rules
- [~] Piece 2 — field catalog per project (plan being written → build)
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
