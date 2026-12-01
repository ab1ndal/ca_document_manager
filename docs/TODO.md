# CA Document Manager v2 — TODO

Status board for the launch goals. Updated as work lands (newest status first in each section).
Detail and history: `docs/superpowers/plans/remaining-tasks.md`. Branch: `v2` (v1 frozen on `main`, tag `v1-final`).

Legend: `[x]` done · `[~]` in progress · `[ ]` not started · **(you)** needs the user

## Resume point (end of session 2026-12-01)
- Local `v2` is at the merge of activity/comments (6) + initials (7); NOT pushed yet — `origin/v2`
  is behind. First: run the full suite incl. Postgres
  (`set -a; source .env; set +a; poetry run python -m pytest -q`), on success `git push`.
- Then apply migrations 6–7 to `cadocmgr` (they run on API start / `db.migrate`), and backfill
  initials: `python -m backend.projects_cli backfill-member-names --project <UCSF id> --file
  backups/ucsf-member-names.json --by <your upn> --dry-run`, then without `--dry-run`.
- Restart the local API (`poetry run python -m backend.main`, port 8000); Vite runs on 5173.
- One-time live read-only check of the ACC comments call on one UCSF RFI.
- Clean up merged worktrees under `.claude/worktrees/` (agent-acb857…, af82ed…, a8018d…, a3b51f…).
- Fixed: initials field no longer latches transient errors (offline/timeout/5xx retry on Enter
  or blur; refused values like taken initials still wait for a text change).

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
- [~] Postgres test run, then apply DB migrations 6–7 and backfill UCSF member initials
- [ ] One-time live check: ACC comments call matches the docs

### Release
- [ ] **(you)** Browser check of the RFI logs (checkpoint): sign-in, INC 1–6,
      Accept/Reject/Undo, detail panel, attachments, export, setup page, People
- [ ] Azure deployment — **(you)** OK each resource: App Service (API), Static Web App
      (frontend), Entra redirect URIs, Key Vault secrets, token encryption at rest, health alert
- [ ] Check whether v1 and v2 share UCSF's ACC token chain (only one app may refresh it)
- [ ] Side-by-side run v1 vs v2 → **(you)** accept → retire Render/Vercel/Upstash
- [ ] Tag release `v2.0.0`

## Goal 2 — Admins set up new projects (next project due a few weeks after 2026-11-30)
- [x] Create project, connect ACC, pick ACC project, add people
- [x] Designs written: field catalog, condition builder (filters), highlight rules
- [ ] Piece 2 — field catalog per project (plan → build)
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
