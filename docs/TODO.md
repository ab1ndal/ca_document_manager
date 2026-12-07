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

**Answers (user, 2026-12-05; override the defaults below):**
- 1 PRs in build order. 2 Yes, read-only live re-check OK. 3 Yes, connect NYA's ACC once locally for C3.
  4 Stubs removed next release. 5 Ship NYA columns before people directory. 6 Excel import after directory,
  one log at a time. 7 One row per RFI. 8 **Merge** ACC connection + ACC project panels (build). 9 Client id
  to PMs + Admins. 10 **Sentence case** for field names (build). 11 **Add** Draft/Void hint (build).
  12 **Rejected not overdue** (build; prove which rows change). 13 **Export only highlighted rows** when a
  highlight filter is on (build). 14 No separate DB role now. 15 default (with small-batch).
  16 **New project auto-creates "All RFIs"** (change RL). 17 default. 18 **Offer "Add increment views" on
  projects with views** (follows from 16). 19 **INC is UCSF-only: starter has no default tags; admin names
  the project's phases/tags; no 6-increment cap** (change RL). 20 default (delete prove). 21 **Build** the
  "N RFIs aren't in any view" notice. 21a OK, INC 8 shown by name.
- New facts: RFIs come from ACC, Procore, contractor email/PDF and Excel logs (ACC is one source; new
  multi-source intake = own plan). People: firm NYA employee list from **Microsoft Entra** (pruned once by
  the user at start; then the app list is master, active/inactive per firm) -> projects assign people,
  active/inactive per project. **Revise PD plan to firm-list-first before building.** Monday: Graph
  `User.Read.All` admin consent from IT.

- 22 **Zones by column:** source columns open the RFI panel on click; NYA log columns tinted with a pencil in
  the header, click = select, type / Enter / double-click = edit (change IC UI). 23 + 26 Offer empty copy, on
  by default. 24 Full before/after audit. 25 **New feature: per-cell edit lock** (others see "X is
  editing", can't type; released on save / leaving the cell / ~30 s idle) **+ live push of saved values to
  every open table** (SSE); the version check stays as a backstop. Own plan. 27 **User lists UCSF's NYA
  columns; then a one-time Excel log <-> app log mapping** (reused by import). 28 covered by 27. 29 yes,
  per project. 30 Mark only.
- 31 **Own Log Analytics workspace** for this app (e.g. `nya-cadocmgr-logs`, 0.2 GB/day cap unless told
  otherwise; don't mix with projectfinder); Azure change Monday with OK. 32 keep HTTP logs (new
  workspace). 33 **PMs see their project's sync history** too; future: PM dashboard + narrower Staff
  dashboard, components approved by PM. 34-37 defaults. 38 Yes, flag disconnects.
- 39 Principals: Projects tab, read-only. **40-64 still open** (defaults stand until answered).
- Merge agent done: `release/next2` has `fix/final-backend` (1b1b8d5) + `design/pass` (ef7bca9); fast 3136
  passed, vitest 1053, lint/build clean, PG files 919 passed. Next: build the "(build)" / "(change)" answers
  above on a branch from `release/next2`, revise PD plan (firm list from Entra), plan cell lock + live push.
- **Release run (2026-12-05 night, user OK "Checks + merge PRs"; weekend = quiet, weekday window waived):**
  live checks done read-only: migration 16, 1 project (UCSF, conditions/rules), audit_log 106 rows
  (migration 20 lock trivial), owner `cadocmgr_owner` (API role member: migration 17 OK),
  `FIELD_CATALOG_SOURCE` unset. Live backup `backups/cadocmgr-pre-release-2026-12-05.dump` (36.6 MB).
  Local copy refreshed; G-B1 same (INC 8 note), G-B2 covered, inc-rule nothing to change; retire proof
  before/after **identical, no moves**. PR chain next: 1 small-batch -> 2 A -> 3 B0+B1 -> 4 C1+C2 ->
  5 C3 (needs ACC connect) -> 6 B2+D1 -> 7 internal columns -> 8 ops/admin/dashboard.
  - Release 1/8 merged (GitHub PR #4) and deployed healthy; live at migration 17 (triggers present).
    Releases 2/8 (PR #5), 3/8 (#6), 4/8 (#7, C1+C2) merged and deployed healthy (2026-12-05 ~23:30 PT).
    **Next: 5/8 C3** = `738773c` (needs the user's ACC login for the real-sync check), then 6/8 B2+D1 =
    `433039a`, 7/8 internal columns = `2620b95` (incl. stage 1-2 review fixes merge 1c3f1a5), 8/8 ops +
    admin + dashboard = `ef7bca9` + TODO docs. Flaky: `fieldsSection.render.test.jsx:119` failed once in CI
    (passed on rerun) -> fix.
  - Azure: own workspace `nya-cadocmgr-logs` (centralus, 0.2 GB/day, 30 d); API diagnostics
    `cadocmgr-to-la` repointed there (was `projectfinder-logs`).
  - `feat/user-answers` built (c60fc4e..6fd1d12, 10 commits: sentence case, Draft/Void hint, terminal not
    overdue, export highlighted only, one ACC section, auto "All RFIs" + Add increment views anywhere with
    admin-named phases, unlisted-RFIs notice, PM sync history, table zones, flaky test). Fast 3157, vitest
    1100, PG touched files 884. Reviewed (Codex + Claude), one fix round (d5432a0..a6e0f5a), merged into
    `release/next2` (f5c8211; fast 3168). Ships in the last release PR. Export: highlight filter narrows only
    the Included sheet (matches the screen; overrides answer 13 detail). **Monday Qs:** (a) >6 phases with the
    Increment field needs a new engine operator — build? (b) unlisted check 5.8 s cold (UCSF copy: 1 RFI,
    03665) — default: add to pre-warm; (c) Needs review sheet also follows the highlight filter — default yes.
  - Submittals view plan drafted + hardened (research, 5 angles, 4 council rounds, 73 findings applied; 1072
    lines, migration 22, Tasks 0-14); final convergence pass running. Task 0 = live read-only ACC probe of
    the Submittals API: needs ACC tokens (live ones are the server's; using them could race its token
    refresh) -> do with the user's ACC login together with the C3 check.
  - Plans done (hardened, council applied; build after the user answers their open questions):
    cell lock + live updates (`2026-12-06-cell-lock-live-updates.md`, migration 23, SSE + LISTEN/NOTIFY;
    Q9: stream filters by view columns, not listed items — default columns), people directory revised to
    firm list from Entra (`2026-12-05-people-directory.md`, Q13-Q20: Graph via managed identity +
    `User.Read.All`, CSV until IT grants; NYA-wide initials; disabled in Entra = flag only).
  - Submittals plan converged enough (7 council rounds, survivors 9->7->3, last ones implementer details; commit
    db03120). **Building** on `feat/submittals` (worktree `.claude/worktrees/submittals`, test DB
    `cadocmgr_test_subm`): Tasks 1-13 serial, then Codex + Claude review + one fix round. Built on the API doc
    examples, switched off (`item_kinds`). **Needs the user:** Task 0 live probe (ACC login, with C3), then
    Task 14 rollout. Plan Q2-Q10 have defaults (one row per submittal; UCSF INC grouping by title tag; NYA
    took part = ball in court / manager / reviewer in any revision; 21-day review due, per project).
    **Built** (2026-12-06): 21 commits on `feat/submittals` (f5c8211..1cb0334), switched off. Reviewed
    (Codex + Claude), one fix round. Fast 3593, vitest 1205, PG touched files 1105, timing 1. Migrations
    **22 + 23** (23 = submittal files attempt time; 22 had run on test DBs). People directory then takes
    the next free number (24) rather than filling 21 (plan note says "insert 21": decide at PD build).
    RFI golden-response test proves RFI routes byte-identical. Full PG suite running. Task 0 live probe
    checklist grew to 20 checks (in the plan). Switch-on only after the deploy swap completes.
    Full PG suite: 4063 passed, 1 flaky (`test_obs` 50 us timing; passes alone; one earlier run hit the
    60 s hang guard once, not reproduced). **Merged into `release/next2`** (6902198; fast 3593, vitest 1205).
  - **Cell lock + live updates building** on `feat/cell-lock` (worktree `.claude/worktrees/cell-lock`, test
    DB `cadocmgr_test_lock`; migration **24**, plan said 23): **built** (Tasks 1-8), reviewed (Codex + Claude,
    20 findings all fixed: take-over race, cross-project lock cap via advisory lock, listener outage = end
    streams + client reconnect instead of hub catch-up, save base version, ordered lock calls). Fast 3798,
    vitest 1399, PG touched 1742. **Merged into `release/next2`** (307a97c). `LIVE_UPDATES` default on (0 =
    off). People directory: next free migration is 25.
  - **Release branch state (`release/next2` b6e44d3):** full PG suite 4314 passed (2 timing tests failed only
    inside the whole suite); fixed: 3,000-submittals test gets a 240 s hang guard, `test_obs` micro-benchmark
    = best of 5 batches, own handler, 80 us budget (36 us alone, ~56 us after the big test: process-wide
    slowdown, no leaked threads). Timing set alone: **23 passed**. Fast 3798, vitest 1399.
  - **Release PRs still to do (user present for C3 + Task 0):** 5/8 C3 `738773c` (ACC login, real-sync
    check) -> 6/8 B2+D1 `433039a` -> 7/8 internal columns `2620b95` -> 8/8 ops/admin/dashboard + user
    answers + submittals (off) + cell lock + TODO docs = `release/next2` HEAD (consider splitting 8 into:
    ops/dashboard `ef7bca9`; answers `f5c8211`; submittals `6902198`; cell lock HEAD). Submittals switch-on
    after Task 0 probe + Task 14.
  - **People directory building** on defaults (Q13-Q20) on `feat/people-directory` (worktree
    `.claude/worktrees/people`, test DB `cadocmgr_test_people`, migration **25**): Tasks 0-10, then Codex +
    Claude review + one fix round. No real Graph calls; CSV path until IT grants `User.Read.All`.
    Built Tasks 0-9 + 10 docs (19 commits), reviewed (Codex + Claude), 13 findings fixed (firm status under
    firm lock, lock order deadlock, viewer privacy of firm status, Graph lease through Retry-After, picker
    keyboard). Fast 4407, vitest 1618, PG touched files ~500. **9b/9c (Engr tally, dashboard per-engineer)
    were left uncommitted by a builder that stopped early** -> finisher running (+ #49 visibility change),
    then a separate review of that part. Timing `test_people_list_300_people_under_50ms` 72-75 ms under load
    (re-measure quiet).
    **Done:** finisher committed 9b/9c + #49 visibility (Staff see per-engineer numbers and `byInitials`;
    payloads carry no emails/ids) + directory query fix (EXPLAIN 66 -> 3.9 ms); 9b/9c reviewed (Codex 4 + Claude
    8 minors) and fixed (tally uses response-local keys, filter covers review lists, typed status keys, scope-
    bound strip). View JSON gained `createdAt` (RFI golden regenerated: additive only). **Merged into
    `release/next2`** (1837659): fast 4451, vitest 1625, lint/build OK (new deps: radix dropdown-menu,
    popover, radio-group; run `npm ci` in worktrees). npm audit: 7 moderate (glob, uuid via existing deps)
    -> look at later. Flaky timing: `test_member_access_under_3ms_p95` (3.1-3.4 ms solo).
  - **Submittals per revision building** on `feat/submittals-rev` (worktree `.claude/worktrees/subrev`, test DB
    `cadocmgr_test_subrev`): **built** (no new migration), reviewed (Codex + Claude, 16 fixed), perf regression
    found and fixed (b82766b: flat revision read, cached context parts, patched snapshot, GC pause; 3,000-item
    test full ~0.9-1.2 s / incremental ~0.12-0.13 s alone; headroom ~10-15%, flaky under load). **Merged into
    `release/next2`** (5865db6): fast 4610, vitest 1660, build OK.
  - **RESUME (new session):** `release/next2` = 5865db6, all features merged, nothing pushed past release 4/8.
    Next with the user: ACC login -> C3 real-sync check + submittals Task 0 probe (20 checks) -> PRs 5/8..8/8
    (split 8: ops/dashboard, answers, submittals, cell lock, people, per-revision) -> submittals Task 14 switch-on
    after the deploy swap. Run the full PG suite (non-timing) + timing set alone on 5865db6 before PR 6.
    Open: npm audit 7 moderate; flaky timing `test_member_access_under_3ms_p95`; `byInitials` now visible to
    Staff (confirm). Remaining user questions: #40-#64 rest, plan Qs (people Q13/Q14/Q18-20, lock Q9,
    submittals Q5-Q10, per-revision Q1-Q10).
    (`docs/superpowers/plans/2026-12-06-submittals-view.md`; user: plan + implement by Monday, mirror the RFI view).
- **Answers (user, 2026-12-06):** People Q17 initials **firm-wide**; Q15 **PM may add** not-yet-reviewed people;
  Q16 Entra-disabled = **flag only** (all = defaults, as built). Submittals Q3 NYA took part = **any NYA role**
  in any revision (default); Q2 **UCSF INC views** for submittals (default); **Q4 one row per REVISION**
  (change: rows, NYA values, decisions per revision -> replan + rework after the people build); **Q8 review
  due = received + 21 BUSINESS days** (change; per-project setting). #47 business days **Mon-Fri, no
  holidays** (default). **#49 per-engineer numbers (dashboard + Engr tally) visible to everyone on the
  project** (change; apply after the people build). #40 Admins see full audit of every project (default).
  Per-revision change plan done (`2026-12-06-submittals-per-revision.md`, 750 lines, hardened + 2 convergence
  rounds: 6 then 4 applied); build after the people build. Its Q1-Q10 defaults: rows only for revisions NYA
  took part in; manual "Copy empty NYA fields from rev N"; Days Held in calendar days; past rows show
  current title/spec; one row per revision number (reopen shown in panel).
- **Answers (user, 2026-12-07):**
  - Submittals: NYA shows in ACC submittals only as the **NYA Team account** (matching by the connected
    user is enough; no NYA parties setup needed). **Store every submittal field**; no new columns now: the
    user gives a base column list per view later. Ship submittals switched off (done in the release chain).
  - Merging + migrations approved (release chain 5/8-8g merged 2026-12-07).
  - (a) >6 increments operator: **not now**. (c) Needs review sheet follows the highlight filter: **yes**
    (build: today it exports whole). (b) Unlisted-RFIs check: **pre-warm it** (build).
  - #47 business days Mon-Fri, no holidays (default). #48 aging buckets 0-2/3-5/6-10/11-20/21+ (default).
    #52 due soon = 5 business days (default). #50 answer rate with 5-day grace (default). #51 estimated
    received dates included, reason shown (default).
  - **#53 change:** co-reviewer RFI that NYA already answered, still open -> **moves out of "With NYA now"**
    to "Open, with others" (build; prove which RFIs move before switching).
  - **#55 change:** answers by earlier NYA ACC account(s) **count as NYA's** (user to name the accounts;
    build: extra NYA accounts per project used by the dashboard and "Responded by NYA").
  - Questions paused at #55 (accounts to be named); #46a, #49, #54, #56-#74 still open (defaults stand).
- **RESUME HERE (2026-12-07 ~14:30 PT):** release live (PRs #8, #18, #10-#17; migration 26; healthy). Also merged:
  #20 export (Needs review follows highlight), #21 docs/Gantt, #22 unlisted pre-warm tests (pre-warm itself was
  already in main since be4c5cd: cold 1.5 s, warm 0.1 ms; Monday Q (b) done). Open:
  - [~] **#19** `feat/submittals-probe`: live probe (Task 0) + adapter fixes; `sort=id asc` verified live (0 dupes of
    2,969). Reviews: Codex + Claude, no blockers; fix round running (full-run watermark, recovery overshoot,
    phantom revision, package id vs legacy name in conditions, refresh-redirect GET guard, fixture name leak).
    Then CI -> merge (submittals stay off; API deploy, low risk).
  - [~] `fix/flaky-grid-tests` (worktree `.claude/worktrees/flaky`): rfiTable.grid "Enter on an editable NYA
    cell" + rfiTable.locks "opening an editor begins..." flake on CI -> PR when green.
  - [ ] Local ACC still connected on `cadocmgr_dev` (for probe reruns): disconnect after #19 merges.
  - [ ] Submittals Task 14 switch-on: **(you)** base column list per view first.
  - [ ] Build: #53 co-reviewer answered -> "Open, with others" (prove moves first); #55 earlier NYA ACC accounts
    count as NYA's (**(you)** name the accounts).
  - [ ] Questions paused at #55; #46a, #49, #54, #56-#74 open (defaults stand). IT: Graph `User.Read.All`.
  - [ ] Locked leftover folders `.claude/worktrees/{c3-main,review-final,release-next2}`: delete after a restart.
  - [ ] Later: ag-grid 36, lucide 1.x, eslint 10 (+22 react-hooks 7.1 refactors), httpx2 (breaks one SSE test).
  - [ ] Tomorrow AM: check tonight's full sync (01-05 PT) changed ~0, no ERROR (C3 done criterion).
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
21a. UCSF's Increment field has "INC 8" in ACC but not in `fieldList.json`: after retire-legacy B it shows as a
    named option (no RFI changes bucket). OK, or fail the G-B1 gate until you review? **Default:** a note, gate
    passes. RL Q14.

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

## Unattended build progress (2026-12-05, branch `release/next2`, worktree `.claude/worktrees/release-next2`)
Not pushed, not merged; nothing touched live. Plans hardened by research + 5-angle review + council +
adversarial convergence (see each plan's Hardening log).
- [x] Deps phase 2: fastapi 0.165.2, starlette 1.10.0, pygments 2.21.0 (6 Python advisories cleared).
- [x] Backend "Later" fixes: full sync anchored to 01-05 PT (no drift), single-file download deadline
  (100 s), migrate-legacy decision copies audited.
- [x] Refactors: 3 unused Store methods removed, ACC paging helpers, `useToast` hook.
- [x] Small batch (TODO #2, #3, UX): one status-group list; migration 17 audit_log append-only
  (UPDATE/DELETE/TRUNCATE refused; tests bypass via `SET LOCAL`, test DB names must end `_test`);
  "Mark all seen" Undo; busy-download message with retry time; copyable ACC client id + "Sync problems"
  row; collapsed filter bar label + count. Not built (need you): For Monday items from SB.
- [~] Retire legacy mode A-D (gates on local copy of live; live re-check = For Monday #2).
  A1-A4, B0, B1 done (new projects start in conditions mode; setup "Views" section with starter views;
  frontend reads only `/fields`). Gates on the local copy: G-B1 same (note: "INC 8" only in catalog),
  G-B2 covered. **Monday:** starter views capped at 6 increments (each review rule = 9 + 6 x increments
  conditions, engine max 50); raise the engine cap or keep 6?
  C1, C2, C3, B2 done: legacy/shadow modes, increments config, classifier, `conditions_legacy`,
  `catalog_legacy`, `fieldList.json`, `FIELD_CATALOG_SOURCE` removed (now a startup warning);
  `projects_cli set-conditions-mode` added; `/config/increments` kept as stubs one release. Proofs on the
  local copy: snapshot compare identical, no RFI moves. D1 (legacy highlights) in progress.
  **Monday:** C3 real-ACC sync check (connect ACC locally) before C3 ships.
  D1 done (legacy highlights, `flags.py`, `flags.json` removed; proof identical). Stage 1-2 review: Codex +
  Claude, no blocker; 2 major (increment-rules needed `edit_settings`; download deadline must cover
  listing/retries) + minors -> one fix round on `fix/stage12-review`.
  **Monday:** before deploy, read-only check that the live API's Entra role owns `audit_log` (or is in
  `cadocmgr_owner`) and may CREATE in the schema — migration 17 creates a function + triggers at
  startup; if not, it rolls back and retries (API keeps running without it).
- [x] Internal columns phase 1 (Tasks 1-10) on `release/next2`: migration 18, overlay, API, Table columns
  NYA section, inline editing (pending edits, conflict, Retry), detail panel NYA fields, Back with NYA,
  INC 3 log export with team columns, archived columns + log formats in setup, CLAUDE.md. Not done:
  impeccable/taste on the log-formats section; browser check (you).
- [x] Instrumentation (backend + frontend telemetry + ops panels + runbook `docs/runbooks/observability.md`),
  admin portal (`?page=admin`, API + UI, RFI numbers), response dashboard (`?page=dashboard`, API + UI,
  validated palette) — all on `release/next2`. Final review (Codex + Claude) done; one fix round done on
  `fix/final-backend` + frontend fixes on `release/next2`; design pass on `design/pass`.
- **RESUME (new session, 2026-12-06):** check the merge agent finished: `release/next2` should contain
  `fix/final-backend` and `design/pass` merges with green fast suite + vitest. If not, merge them (expect
  conflicts in dashboard files; keep frontend fixes, layer design on top). Full PG suite on 2b0cef4:
  3487 passed, 1 flaky (`test_bypass_refused_on_a_non_test_database`, passes alone). Nothing pushed.
  Next: user answers For Monday list -> PR split to `main` (item 1).
  **Monday (new):** check live `audit_log` row count before deploy — migration 20 builds 4 indexes under
  an ACCESS EXCLUSIVE lock (fine if small; if large, restructure as CONCURRENTLY in a new migration).
  Backend gap: dashboard detail rows lack per-RFI codes for earlyResponse / waitingSinceEstimated /
  earlierAccount and a `receivedReasonCode` ("Show all" falls back to first 50 with a note).
  Ops panels: no route for recent browser errors; per-project numbers carry ids (not rendered).
- Orchestration resume: merge order `feat/instrumentation` -> `feat/admin-portal` into `release/next2`;
  builders use own test DBs (`cadocmgr_test_<x>`); never `cadocmgr_test`/`cadocmgr_dev`.
- Note: once migration 17 is in the shared `cadocmgr_test`, older branches' Postgres tests fail
  (runbook `docs/runbooks/local-db.md`); builders use their own `cadocmgr_test_<x>` DBs.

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
