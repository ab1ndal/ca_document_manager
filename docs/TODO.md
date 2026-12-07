# CA Document Manager v2 — TODO

## For Monday (user input needed)

Unattended build since 2026-12-05 on `release/next2`, in order: 1 small-batch (migration 17) -> 2 retire-legacy
A-D (none) -> 3 internal-columns (18) -> 4 instrumentation (19) -> 5 admin portal (20) -> 6 response dashboard
(none) -> 7 people-directory (25; built 2026-12-06 on `feat/people-directory`, not merged yet). No live DB, deploy or merge to `main`
until you answer. Each item: question; **default used meanwhile**; plan. Plans:
SB = `docs/superpowers/plans/2026-12-05-small-batch.md`, RL = `.../2026-12-05-retire-legacy-mode.md`,
IC = `.../2026-12-04-internal-columns.md`, IN = `.../2026-12-05-instrumentation.md`,
AP = `.../2026-12-05-admin-portal.md`, RD = `.../2026-12-05-response-dashboard.md`,
PD = `.../2026-12-05-people-directory.md`.

**Release and live access**
1. How do stages 1-6 go to `main`? **Default:** PRs in build order from each stage's merge commit on
   `release/next2`: small-batch; retire-legacy A, B, C1+C2, C3 (weekday 06-18 PT), D1; internal-columns;
   instrumentation + admin portal + dashboard as one PR (the ops UI lives in the portal, admin 4b reads the
   dashboard). IN Q10, AP Q12, RD Q10, RL §4.
2. OK to run the retire-legacy live re-check before its first PR (az settings read, read-only `psql`,
   `local_db_refresh.py --yes` from live, gates + proofs rerun on the fresh copy, `pg_dump` before C2)?
   **Default:** nothing touches live. RL §4a, Q13.
3. Connect NYA's ACC account to the local app once for the C3 real-sync check? **Default:** not connected;
   C3 merges only after that check or your explicit waiver. RL Q8.
4. Remove `/rfis/attributes` and the `/config/increments` stubs now, or one release later? **Default:** next
   release (old browser tabs keep working). RL Q12.
5. Phase 1 NYA columns ship before people-directory (no Person "Engr" yet), or hold them for it?
   **Default:** ship first; Text-"Engr" rule, Person help line and the Text -> Person conversion (PD 5b) are
   built. IC Q3, PD Q12.
6. Excel-log import after people-directory, one log at a time, then that log read-only; until then NYA columns
   for new RFIs only? **Default:** yes. IC Q9, PD Q7, SB Q10.
7. Rounds: one row per RFI, NYA values shared across rounds, export notes RFIs answered more than once;
   per-round rows later? **Default:** yes. IC Q10, PD Q10.

**Small batch (SB)**
8. Merge "ACC connection" and "ACC project" into one panel? **Default:** not built (proposal: one section, two
   blocks). SB Q1.
9. Show the APS client id ("App to allow in ACC") to PMs and Admins? **Default:** yes, built. SB Q2.
10. Leave ACC field names in Title Case (no sentence-case change)? **Default:** no change. SB Q3.
11. Hint "Not listed in views" under Draft / Void in the condition editor? **Default:** not built (proposal:
    yes). SB Q4.
12. Should a rejected RFI stop being overdue (use terminal statuses)? **Default:** unchanged (needs a prove
    check). SB Q5.
13. Export only the highlighted rows when a highlight filter is on? **Default:** unchanged (whole group).
    SB Q6.
14. Separate Azure runtime role (INSERT/SELECT on `audit_log`) from the migration role? **Default:** no. SB Q7.
15. Task 0 (`truncate_all` guard) to `main` on its own? **Default:** no, with small-batch. SB Q8.

**Retire legacy (RL)**
16. New projects: no view at creation, setup offers "All RFIs" / "Increment views" and requires one?
    **Default:** yes (vs auto-create "All RFIs"). RL Q1.
17. Decisions table end state: stop writing `review_decisions`, keep `view_decisions` only, drop the old
    table in Phase E? **Default:** yes (option a). RL Q3.
18. Offer "Add increment views" on projects that already have views? **Default:** no. RL Q4.
19. Default tag set for the increments starter: `INC`, 1-6, UCSF's misspellings? **Default:** yes. RL Q5.
20. Delete `snapshot_cli prove` once it has no axes? **Default:** delete. RL Q6.
21. Coverage notice "N RFIs NYA took part in aren't in any view"? **Default:** small follow-up after A, not
    built. RL Q11.

**Internal columns (IC)**
22. Single click selects an editable NYA cell (double-click / Enter edits) instead of opening the panel?
    **Default:** yes. IC Q1.
23. "Save as" drops that view's own NYA columns with a notice (project-wide ones copied)? **Default:** yes.
    IC Q2.
24. Audit every cell edit with full before/after text (Notes up to 10,000 chars)? **Default:** yes. IC Q5.
25. On a conflict offer "Keep theirs" / "Use mine" (audited)? **Default:** both. IC Q6.
26. "Copy this view's NYA columns (empty)" on by default in Save as? **Default:** on. IC Q7.
27. INC 3 export fills team columns by NYA column name (no mapping screen)? **Default:** name match + preset.
    IC Q8.
28. Add "Status of NMA/ACD" and colour rows by "NYA status" in the INC 3 export? **Default:** not in phase 1
    (header note); you supply position and colours. IC Q11.
29. Log formats: catalogue in code, chosen per project (new projects start with none)? **Default:** yes.
    IC Q12.
30. "Back with NYA": mark only, never reset values? **Default:** mark only. IC Q13.

**Instrumentation (IN)**
31. Log Analytics daily cap on the shared `projectfinder-logs` (0.2 GB/day, agree with projectfinder's
    owner)? **Default:** no Azure change. IN Q1.
32. Keep `AppServiceHTTPLogs`? **Default:** keep. IN Q2.
33. Can PMs see their project's sync history? **Default:** Admins only. IN Q3.
34. `sync_runs` retention 90 days (incremental) / 400 days (full)? **Default:** yes. IN Q4.
35. Browser error reports with scrubbed stack traces? **Default:** yes. IN Q5.
36. OpenTelemetry later (trigger: second instance or P0v3)? **Default:** in-app only. IN Q6.
37. Keep `sync_runs` after `unregister_existing`? **Default:** keep. IN Q8.
38. Should a deliberate disconnect of a synced project trip the health alert? **Default:** yes (archive to
    silence). IN Q11.

**Admin portal (AP)**
39. Principals see the portal? **Default:** Projects tab only, read-only. AP Q1.
40. Admins see full audit detail of every project? **Default:** yes (screen summarises, CSV raw). AP Q2.
41. Audit export: CSV, 20,000 rows and 50 MB cap, refused over either? **Default:** yes. AP Q3, Q10.
42. People tab waits for people-directory (built after Monday) instead of a plain members list?
    **Default:** wait (tab hidden until then). AP Q4. Answered by PD: the Admin -> People tab is the NYA
    list (built on `feat/people-directory`).
43. Long backfills stay CLI-only? **Default:** yes. AP Q5.
44. Response numbers: full dashboard per project plus headline numbers on the portal's Projects overview?
    **Default:** both, split. AP Q6.
45. Audit full-sync starts (`sync_requested`, full only)? **Default:** yes. AP Q8.
46. Cross-project RFI numbers for PMs on several projects? **Default:** not this release. AP Q11.
46a. Portal PM column before people-directory: project members with role PM, or no PM column until the
    directory lands? **Default:** members with role PM; switched to the directory's active PMs with it. AP Q13.

**Response dashboard (RD)**
47. Holidays in business days? **Default:** Mon-Fri, no holidays. RD Q1.
48. Aging buckets 0-2 / 3-5 / 6-10 / 11-20 / 21+ business days? **Default:** yes. RD Q2.
49. Who sees per-engineer numbers (dashboard) and the Engr tally strip (people-directory)? **Defaults
    differ:** dashboard PM / Admin / Principal; tally everyone with `view` (dashboard per-engineer stays
    empty until people-directory, so no conflict before you decide). RD Q3, PD Q11.
50. "Answered so far" = answered / (answered + still with NYA), received 5+ business days ago? **Default:**
    yes. RD Q4.
51. Count RFIs with an estimated received date in timing stats (reasons shown)? **Default:** yes. RD Q5.
52. "Due soon" = next 5 business days? **Default:** yes. RD Q6.
53. Co-reviewer RFIs NYA answered, still open: in "With NYA now" but not overdue? **Default:** yes. RD Q7.
54. Stamp RFIs a received-rule change moves into "With NYA now"? **Default:** no. RD Q8.
55. Count answers made through an earlier ACC account as NYA's? **Default:** no (say so, show no numbers).
    RD Q9.
56. Waiting-since for RFIs NYA had at the first sync counts from the received date? **Default:** yes. RD Q11.
56a. Which day is an RFI due: ACC `dueDate` as its UTC calendar day (as the table shows; `...T00:00:00Z` = that
    date)? **Default:** yes, one definition in `nya_ball.due_day`; PD's "Pacific day" wording to be aligned. RD Q12.
56b. "Waiting since estimated" only for RFIs received more than 14 h before the sync that first stored them
    (or stamped before conditions mode); new RFIs stored by the next sync count as exact? **Default:** yes,
    14 h (covers the 8 pm-6 am no-sync night). RD Q13.
56c. Until people-directory, the dashboard's per-engineer area shows only "Open RFIs per engineer will appear
    once the people directory is set up." (no Person-column prompt; the TODO item stays open)? **Default:**
    yes; the table, picker and Person wiring ship with PD Task 9b. RD Q14.

**People directory (PD; built 2026-12-06 on `feat/people-directory`, migration 25; defaults below used)**
64a. **(IT, once; the build never waits)** Grant the API's managed identity `User.Read.All` on Microsoft
    Graph (Entra Privileged Role Administrator or Global Administrator; exact PowerShell, verify and
    revoke in `docs/runbooks/firm-directory.md` section 4). Can take up to a day to work. Until then the
    NYA list fills from the Entra admin center's "Download users" file. Then, with your OK, App Setting
    `FIRM_DIRECTORY_SOURCE=graph`. PD Q13.
64b. Graph via the managed identity + `User.Read.All`, CSV until IT grants it? Admins only review the NYA
    list? PMs may add not-yet-reviewed people (they stay "To review")? Entra-disabled = a flag only (an
    Admin marks "Left NYA")? One NYA-wide set of initials per person? Daily refresh 05:00 PT? **Defaults:**
    yes to all (built that way). PD Q13-Q20.
64c. **(you, after the deploy)** Admin -> People: "Refresh now" (or "Upload users file") -> prune once
    ("Select suggested", keep the rest) -> check "Initials needed" / "Possible duplicates". Then UCSF:
    `people_cli reserve-from-audit --project ucsf` (dry run; put "initials unknown" members in
    `backups/people-ucsf.json`), `people_cli import` dry run, then `--confirm`; then "Convert to Person
    column" if Text "Engr" columns were used. Runbook sections 8-9.
57. Ship "Mark inactive" early as a small fix? **Default:** with the directory. PD Q1.
58. Person columns project-scope only? **Default:** yes. PD Q2.
59. Excel export "Name (XX)" or initials only; mark inactive people? **Default:** name + initials, no marker.
    PD Q3.
60. "Left the company" blocks env Admins / Principals too; former people assignable via "Show inactive /
    former" (audited)? **Default:** yes / yes. PD Q4.
61. Erasure request = anonymise the name in place? **Default:** yes, as the future answer. PD Q5.
62. Initials reserved forever, typos included? **Default:** yes. PD Q6.
63. Text -> Person conversion writes inactive matches (audited)? **Default:** yes. PD Q8.
64. A Person value is an ordered team (first = lead)? **Default:** yes (blocker before PD Task 5). PD Q9.

**Cell locks + live updates (CL; plan `.../2026-12-06-cell-lock-live-updates.md`, migration 24)**
65. After a 30 s pause, save and close the editor (vs keep it open)? **Default:** save and close. CL Q1.
66. Same 30 s pause for long Notes as for short fields? **Default:** yes (alternative: 60 s for Notes). CL Q2.
67. Who can take over someone else's cell? **Default:** Admins, PMs and assigned Principals (`edit_settings`);
    anyone continues their own edit from another tab. CL Q3.
68. Viewers who can't edit see "X is editing"? **Default:** yes. CL Q4.
69. Accept saves made without reserving the cell while nobody else holds it? **Default:** yes (the version
    check still catches overwrites). CL Q5.
70. Live updates for Accept/Reject decisions and view changes too? **Default:** not in this plan. CL Q6.
71. Brief highlight when a teammate's change arrives? **Default:** on, 1.5 s amber ring (shown without
    animation under reduced motion). CL Q7.
72. Show typing as it happens? **Default:** no, saved values only. CL Q8.
73. Live values filtered by the view's columns only (a viewer may receive values of project items not
    listed in that view, which other views show anyway)? **Default:** columns only. CL Q9.
74. OK to run the Azure release checks after the deploy (`http20Enabled`, a `curl -N` stream for 5 min,
    `az webapp restart` with a stream attached to set `timeout_graceful_shutdown`, `pg_stat_activity`
    connection count)? **Default:** not run. CL Task 9, `docs/runbooks/live-updates.md`.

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

**Cell locks + live updates (`feat/cell-lock`, from `release/next2`; migration 24):**
- [~] Tasks 1-8 built (lock rules, migration 24 + lock store + NOTIFY, hub + listener, routes + SSE,
  client stream / lock state, hooks, locked cells / countdown / take over / live status, admin health
  `live`, local refresh drops lock rows, runbook `docs/runbooks/live-updates.md`). Task 9 (release
  checks: scale-out simulation, views unchanged, load, two-browser + screen-reader check, reviews) open;
  Azure checks after the deploy need **(you)** OK (For Monday 74). Kill switch `LIVE_UPDATES=0`.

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
  ball in court. Built on `feat/people-directory` (Person column = ordered team, first = lead; Text ->
  Person convert); done once merged to `main`.
- [ ] **People active/inactive**, never deleted: firm-level (left the company) and per-project (off
  this project); inactive people keep showing in history/exports; assignable only via "Show inactive /
  former" (PM/Admin, audited). "Remove" -> "Mark inactive". UCSF: NR, JP to add once inactive exists
  (statuses in git-ignored `backups/people-ucsf.md`); companies (HDR, HBW, OTIS, CDC, PNA) are labels.
  Built on `feat/people-directory` (NYA list from Entra, firm statuses, "Mark inactive on this project");
  done once merged; NR / JP via `people_cli import` (For Monday 64c).
- [ ] **Archive a log**: archived view leaves the main picker, read-only, exportable, PM/Admin
  un-archive, audited; RFI list frozen (a new match shows PM/Admin a notice, never silently lost).
- [ ] **Save RFIs to NYA's Azure storage** (design talk first): server-side upload, SAS keys in Key
  Vault; container layout per project + increment, naming, overwrite, SAS expiry, who may trigger it.

## Goal 2 — Admins set up new projects (2nd project coming soon)
- [ ] **(you)** Try the setup page "Fields" section on calog (rename/hide/import preview).

## Goal 3 — Submittals
- [ ] **One row per revision** (plan `docs/superpowers/plans/2026-12-06-submittals-per-revision.md`, migration 26,
  branch `feat/submittals-rev`, built 2026-12-06, not merged): revision rows, per-revision NYA values /
  decisions / dates, NYA review time in business days (setup, default 21), carry-forward, log export per
  revision, `reconcile-log --kind submittal`. Runbook `docs/runbooks/submittals-per-revision.md`.
  Blocked on the live probe: UCSF local-DB checks (Task 3 Step 6), the RFI snapshot rerun with submittals and
  the reconcile against NYA's log (Task 8 Steps 4-5), which state ACC gives a new revision.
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
