# CA Document Manager v2 — TODO

Status board for the launch goals: open work only (done items live in git history; pruned 2026-12-04).
Detail and history: `docs/superpowers/plans/remaining-tasks.md` and the dated plans in `docs/superpowers/plans/`.
Deploy branch: `main` (PR -> merge = deploy); `v2` is history; v1 only at tag `v1-final`.

Legend: `[x]` done · `[~]` in progress · `[ ]` not started · **(you)** needs the user

## RESUME HERE (2026-12-04 ~23:30 UTC)
**Live:** `main` = `4d92ff4` (PR #3 `release/next` merged 23:07 UTC: sync pool trim, "Received by NYA"
+ "Responded by NYA" required columns, `conditions_cli add-columns`, local DB, `.env.local` /
`.env.production`). Migrations 1-16. UCSF project id `b473ef72-b524-429c-bb7e-a657af7433ea`.
Local `main` is at `origin/main`.

**After PR #3 (needs the user's OK):**
- [ ] From a deployed-`main` checkout with `ENV_FILE=.env.production PG_ALLOW_REMOTE=1`:
  `python -m backend.conditions_cli add-columns --project <id>` (dry run, then `--confirm`) so every
  saved view lists both NYA date columns.
- [ ] **(you)** Browser check on calog: UX pass (Table columns side panel, setup checklist, Show
  switches), the new NYA date columns, Excel export, config updates (view columns, Project setup -> Fields).

**Next, in order:**
1. [ ] **B2 upgrade (approved):** `az appservice plan update -g projectfinder -n cadocmgr-plan --sku B2`
   after 20:00 PT; check health before/after; revert `--sku B1`.
2. [ ] Status lists (approved): one status-group list for the condition editor (Open, Answered, Closed,
   Void + Draft, Submitted, Rejected); `app_conditions.py:79` vs `conditions/fields.py:38`.
3. [ ] Audit log protection (approved): migration 17 with a trigger refusing UPDATE/DELETE on
   `audit_log` (check no code path updates/deletes audit rows first); migration-list tests.
4. [ ] Retire the legacy increment mode (approved): spec first - new projects start in conditions mode
   (setup page offers view creation), then retire legacy axes one at a time (catalog first; includes
   Piece 2 Task 17: delete `fieldList.json` + legacy path, **(you)** OK).
5. [ ] Verify the nightly full sync rewrite fix: **next week, when the user starts it**. Log-only, no DB
   queries: `az webapp log download`, grep "sync done" lines with `"mode":"full"` (changed should be
   ~0-20, was 6,292) and any ERROR lines.

**UX (P2/P3 of the critique):** ACC client id with Copy + merged connection panel; Staff edit own view
columns; column edits from the grid header; "Last error: None"; sentence case elsewhere. Older UI items:
header layout when it wraps (U3), "Mark all seen" Undo (U11), stronger row tints (U12), label on the
collapsed filter bar (U13), Excel export vs the highlight filter (U8b), busy-download message (503 busy
shows the generic error).

## Later (logged)
- Dependency upgrades phase 2: fastapi 0.128 -> a version allowing starlette >= 1.3.1 (clears the last
  10 Python advisories); full Postgres suite. Phase 3: exceljs (last 2 npm advisories via uuid),
  ag-grid 34->36, vite 7->8, eslint 10, lucide 1.x.
- Log Analytics daily cap on the shared `projectfinder-logs` workspace (suggest 0.1-0.2 GB/day; agree
  with projectfinder's owner).
- Backend: reconcile may store a new detail before the open refresh compares rows (older race);
  single-file downloads have no deadline; bulk view-decision copies not audited; env reads not in
  Settings; `full_due` start time drifts later each day (can slip past 05 PT, then runs at 48 h).
- Refactors when touched: toast hook, unused Store methods, ACC paging helper, D2 backfill loops, D4
  view caches, D6/H8 MainPage.
- Detail-only fields (previousStatus, draftResponses, workflowType) missing/stale on some RFIs (unused).
- Prototype `backend/test_assignment.py` (55/56 tests): RFI numbers lose leading zeros when read from
  Excel ("001" -> "1"). Kept untracked (user: delete only if not functional).

## (you) open items
- 40 INC 3 log numbers not in ACC + ~57 older closed RFIs in the app but not in the log
  (`../_scratch/reverse.txt`).
- Save the live SharePoint log to `backups/nya-logs/` (Graph download blocked for the CLI sign-in).
- **Security:** rotate the shared ACC password in the log's "Read Me - RFIs" sheet; move it to a vault.
- Delete Upstash (v1 Redis) and remove the Render callback from the APS app.
- Catalog name "NMA Issued" vs export "NMA Issued At Risk": which one.
- Archive a log: freeze ACC data too, or live ACC + frozen NYA columns (proposed)?
- Add `C:\Users\abindal\NodeJS` to PATH for the Codex setup check.

## Goal 1 — the app becomes NYA's log
NYA workflow today: app collects RFIs -> someone copies them into Excel logs -> team adds its own
columns (e.g. responsible engineer) -> response written, reviewed, uploaded to ACC. Goal: no copy step.
- [ ] **Excel-log export** in the INC 3 log layout (`backups/nya-logs/INC 3 - RFI & Submittal Log.xlsx`).
- [ ] **Internal custom fields** (design talk first): NYA's own columns, probably per project (one owner
  per RFI even in INC 2 and INC 3); field types, who edits, audit, export, filters; builds on Piece 3
  views + Piece 2 catalog (new `internal` origin). One-time import of the Excel logs by RFI number
  (preview, per-column mapping, dry-run report, never overwrite app edits). NYA status for review
  (drafting -> in review -> uploaded).
- [ ] **Internal assignee ("Engr")**: NYA person, outside person (no sign-in; name, company, optional
  email) or outside company/group (label + initials); active/inactive per project; separate from ACC's
  ball in court.
- [ ] **People active/inactive**, never deleted: firm-level (left the company) and per-project (off
  this project); inactive people keep showing in history/exports; assignable only via "Show inactive /
  former" (PM/Admin, audited). "Remove" -> "Mark inactive". UCSF: NR, JP to add once inactive exists
  (statuses in git-ignored `backups/people-ucsf.md`); companies (HDR, HBW, OTIS, CDC, PNA) are labels.
- [ ] **Archive a log**: archived view leaves the main picker, read-only, exportable, PM/Admin
  un-archive, audited; RFI list frozen (a new match shows PM/Admin a notice, never silently lost).
- [ ] **Save RFIs to NYA's Azure storage** (design talk first): server-side upload, SAS keys in Key
  Vault; container layout per project + increment, naming, overwrite, SAS expiry, who may trigger it.

## Goal 2 — Admins set up new projects (2nd project coming soon)
- [ ] **(you)** Try the setup page "Fields" section on calog (rename/hide/import preview).

## Goal 3 — Submittals
- [ ] Not started. Grouped by increment like RFIs, same filters; ACC Submittals API readable (UCSF:
  2,968 items, 275 packages, 437 specs); columns from the INC 3 log's Submittals sheet.

## Backlog
- [ ] In-app RFI assignment suggestions (`backend/test_assignment.py` prototype)
- [ ] Per-engineer summary (open/overdue per engineer)
- [ ] UI polish: one Refresh button + admin menu, denser rows, saved-search chip, continuous scroll
- [ ] Region-aware ACC URLs (only US today)

## Housekeeping
- [x] Merged branches + worktrees pruned 2026-12-04 (local + remote; only `main`, `v2`, `wt/task4` left).
  `wt/task4` (`../cadm-wt/task4`) is another session's: leave.
- [ ] Leftover unregistered folders in `.claude/worktrees/` (locked files at prune time: acc-token,
  prewarm, quality, w-ux, agent-a580..., agent-a599..., release, release3, release4, snapfast,
  vieweff): delete when nothing holds them open.
