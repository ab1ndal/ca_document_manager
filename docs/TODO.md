# CA Document Manager v2 — TODO

Status board for the launch goals. Updated as work lands (newest status first in each section).
Detail and history: `docs/superpowers/plans/remaining-tasks.md`. Deploy branch: `main` (PR -> merge = deploy, since 2026-12-04); `v2` is history; v1 only at tag `v1-final`.

Legend: `[x]` done · `[~]` in progress · `[ ]` not started · **(you)** needs the user

## RESUME HERE (session 7, 2026-12-04 ~23:30 UTC)
**Deploys now come from `main`** (user decision 2026-12-04): work branch -> PR to `main` -> merge =
deploy (API on `backend/**`, frontend on `frontend/**`); `production` environment allows only `main`;
`v2` is history; v1 only at tag `v1-final` (Render/Vercel deleted). Runbooks + CLAUDE.md updated.
**Live:** `main` = `92e1954` (API + frontend), health ok. Includes the UX pass (`d278c34`: Table columns
side panel, setup checklist, Show switches; not yet checked in a browser by the user).
**Open PR #3 `release/next` -> `main` (one batch PR, user decision; CI green, mergeable; merge = deploy,
**(you)** OK to merge):** worktree `.claude/worktrees/w-next`. Contents: sync pool trim
(`MAX_CONCURRENT_SYNCS` 1, sync pool 5 -> 3); "Received by NYA" replaces "Created At" as a required
default column; new required "Responded by NYA" column (`respondedByNyaAt`, NYA's first response at or
after received) + `conditions_cli add-columns`; local DB (item 1); env files `.env.local` /
`.env.production` (`.env` retired, warning only); startup migrate retry logs WARNING. Checks: fast 2586,
full Postgres on the local DB 2844 passed / 6 skipped, vitest 682, lint clean; Codex review of the
responded branch (2 findings fixed).
**After the merge (needs the user's OK):** from a deployed-`main` checkout with
`ENV_FILE=.env.production PG_ALLOW_REMOTE=1`: `python -m backend.conditions_cli add-columns --project <id>`
(dry run first, then `--confirm`) so every saved view lists both NYA date columns. Then check the
UX pass + new columns in a browser. Ff-only the main checkout's local `main` after the merge.
**Later (UX, P2/P3 of the critique):** ACC client id with Copy + merged connection panel; Staff edit
own view columns; column edits from the grid header; "Last error: None"; sentence case elsewhere.

**Next session, in order:**
1. [x] **Local DB only (user decision 2026-12-04; built, in PR #3; `.env.local` set up here):** tests and local sessions off the live
   Azure DB. Local PostgreSQL 16 + 18 are installed and running here (ports 5432/5433, password auth).
   Plan: one-time setup script the user runs (asks for the local `postgres` password; creates an app
   login with a random password kept only in the gitignored local config; DBs `cadocmgr_dev`,
   `cadocmgr_test`); `db.py` password auth for local hosts (Entra stays for Azure); test guard refusing
   any non-local PG_TEST_DB; `scripts/local-db-refresh` = pg_dump of live (read-only) -> restore local
   with `acc_credentials` removed (a local token refresh would disconnect the live project), sync
   off, `TOKEN_ENC_ALLOW_PLAINTEXT=1`; live access only on purpose via `.env.production` (`.env.local` = local; `.env` retired);
   agents never query live without the user's OK. Update CLAUDE.md (rules 5, 6, env section), runbooks.
2. [x] Deployed `perf/prewarm-restart` then `work/tags` (2026-12-04, v2 5e1dc7a).
   `perf/prewarm-restart` = 7b6d87f on 810f56e: fast 2364, vitest 569, lint/build green; Codex's 3
   findings fixed (one recents writer per project, restore marked done only after the merge,
   non-finite stored times skipped); its Postgres contract run was in progress at handoff - re-run
   locally once item 1 exists. It adds `PREWARM_RECENT_KEY` to store.py + one contract test: rebase
   migration 17 (item 5) after it.
3. [ ] **B2 upgrade (approved):** `az appservice plan update -g projectfinder -n cadocmgr-plan --sku B2`
   outside working hours (after 20:00 PT); check health before/after; revert `--sku B1`.
4. [ ] Status lists (approved, as recommended): one status-group list for the condition editor
   (Open, Answered, Closed, Void + Draft, Submitted, Rejected); `app_conditions.py:79` vs
   `conditions/fields.py:38`.
5. [ ] Audit log protection (approved): new migration 17 with a trigger refusing UPDATE/DELETE on
   `audit_log` (check no code path updates/deletes audit rows first); migration-list tests.
6. [ ] Retire the legacy increment mode (approved): spec first - new projects start in conditions mode
   (setup page offers view creation), then retire legacy axes one at a time (catalog first).
7. [ ] Verify the nightly full sync rewrite fix: **next week, when the user starts it** (user decision
   2026-12-04). Log-only, no DB queries: `az webapp log download` (App Service logs), then grep the
   "sync done" lines with `"mode":"full"` (changed should be ~0-20, was 6,292) and any ERROR lines.
8. [x] API restarts 2026-12-04: 18:50Z = a diagnostic-settings change (restarts the app), 19:00:52Z =
   the 810f56e deploy; not out-of-memory (other session, from the logs).

**Later (logged, user decision 2026-12-04):**
- Dependency upgrades phase 2: fastapi 0.128 -> a version allowing starlette >= 1.3.1 (clears the last
  10 Python advisories); full Postgres suite. Phase 3: exceljs (last 2 npm advisories via uuid),
  ag-grid 34->36, vite 7->8, eslint 10, lucide 1.x.
- Log Analytics daily cap on the shared `projectfinder-logs` workspace (no cap today; suggest
  0.1-0.2 GB/day; agree with projectfinder's owner).
- UI items for a new session: header layout when it wraps (U3), "Mark all seen" Undo (U11), stronger row
  tints (U12), label on the collapsed filter bar (U13), Excel export vs the highlight filter (U8b),
  busy-download message (503 busy shows the generic error).
- Small backend items: older race where the reconcile stores a new detail before the open refresh
  compares rows; single-file downloads have no deadline; bulk view-decision copies not audited; env
  reads not in Settings; refactors when touched (D2 backfill loops, D4 view caches, D6/H8 MainPage).
- Prototype `backend/test_assignment.py` works (55/56 tests); one bug: RFI numbers lose leading zeros
  when read from Excel ("001" -> "1"). Kept (user: delete only if not functional).

**Done 2026-12-04 (all live):** quality pass 1 (11-angle assessment -> plan
`docs/superpowers/plans/2026-12-04-quality-pass.md`, 93 commits, two Codex + one Claude review rounds);
health no longer stale at night; nightly full sync no longer rewrites ~6,300 rows (ACC `hash` churn);
5 draft-response RFIs no longer rewritten every 10 min; default view groups warm after restarts;
Azure: availability test 2 locations / 10 min (-$13/mo), alerts memory > 90 % and Http5xx, logs to
Log Analytics (30 days); dependency upgrades phase 1 (Python advisories 30 -> 10, npm 5 -> 2).

## Calls efficiency + observability (branch `perf/acc-token-prerefresh`, 2026-12-03, not pushed)
Plan `docs/superpowers/plans/2026-12-03-calls-efficiency.md`. On `v2` 4416bf2; fast suite, full Postgres
suite (2219 passed) and Codex + Claude reviews done (one fix round).
- [x] Scheduled incrementals 06-20 PT only; off-hours only Sync now / on-open refresh; full sync 01-05 PT.
- [x] On-open refresh: server debounce 90 s; frontend skips the post-load refresh within 90 s.
- [x] ACC calls: token refreshed before expiry (cooldown on failure); download storage urns from the
  listing; open-detail slice 40 -> 15; private RFIs retried every 6 h; attachments re-crawled only on
  responses/count change; RFI types every 6 h + full syncs.
- [x] DB: statement_timeout per connection; pool reset only after a lock; project row read once; RFI
  detail and saved-view decide/seen read each thing once. Request threads 40 -> 16.
- [x] Observability: request log (request id, route template, ms), `/api/admin/metrics` (Admin), "sync
  done" line with step timings + ACC calls; silent failures in app.py now logged.
- [x] Deployed (in `main`); App Service logs -> Log Analytics done 2026-12-04.
- [x] Decided 2026-12-04: status-group lists merged as recommended (RESUME item 4); the assignment
  prototype stays in `backend/` (works; delete only if not functional).
- [ ] Later: refactors in the plan (toast hook, unused Store methods, ACC paging helper, splits when touched).
  Pre-existing: `full_due` start time drifts later each day (can slip past 05 PT, then runs at 48 h).

## RESUME HERE (end of session 5, 2026-12-03 ~23:00 UTC)
**Live:** `v2` = `cdc278a` (+ snapshot speed-up once pushed) on Azure (calog.nyase.com), migrations 1-16. UCSF project id
`b473ef72-b524-429c-bb7e-a657af7433ea`. Local branches: `v2`, `main`, `wt/task4` (other session).
**Done this session (all live):**
- [x] **Closed RFIs in the views** (spec `docs/superpowers/specs/2026-12-02-closed-rfis-in-views-design.md`,
  Revisions 1-2): sticky "NYA took part" mark (assignee OR co-reviewer, from history + current data), four
  groups (With NYA now / Open, with others / Closed / All), counts, coverage. Rules switched for UCSF;
  **all 3 gates pass** (snapshot gate, Excel INC 3 log reconcile 3,999/4,039, prove). Backups:
  `backups/cadocmgr-pre-closed-rfis-20261203.dump`, `rules-<id>-prev.json`.
- [x] Void, draft and private (ACC 403) RFIs ignored everywhere (rows kept).
- [x] ACC @mentions shown as names (comments, history, detail, table, exports).
- [x] Layout: grid gets the screen; one notice line; Needs review collapsed.
- [x] Latency: request/ctx + group caches keyed by `view_generation`; light on-open refresh; background
  pre-warm after syncs/writes (yields to requests, own pool); idle syncs keep caches (migration 16);
  ACC `answeredRev2` enum fix; 3,993 closed-RFI details drained.
- [x] "Created the RFI" wording fixed (565 pre-`model` histories re-read; code re-reads old format).
- [x] Process: CLAUDE.md "Working rules" 1-11; fast suite `pytest -n auto` (~30 s); review tiers.
- [x] **Release 4 live** (`cdc278a`): increment rule "doubt only on a mismatch" (title INC n not in the
  Increment field / type; title INC 3 + field [3,4] -> included in both); applied to UCSF 2026-12-03 with
  `conditions_cli inc-rule --confirm`: **299 RFIs doubt -> included** (INC 2: 37, 3: 11, 4: 120, 5: 127, 6: 4),
  `moves` exit 0 across all groups; list `backups/inc-rule-moves-20261203.txt`. GC paused during view builds
  (bounded, builds ~20-25% faster).
- [x] Snapshot `take` reads once via MemoStore: ~24 s from a laptop (was > 40 min); branch
  `perf/snapshot-one-read`.
- [x] **View efficiency** (2026-12-03, spec `docs/superpowers/plans/2026-12-03-view-efficiency.md`, branch
  `perf/view-efficiency`): measured cold builds 9-25 s on the B1 API (memory 90-96 %, Postgres idle) because
  every sync rewrote unchanged catalog/people/config rows and each change reclassified all ~5,600 RFIs. Now:
  no-op writes skipped, incremental rebuild of changed RFIs only (closed group after a 1-RFI change ~1.9 s ->
  ~0.2 s locally), token refresh no longer empties caches, gzip, CORS max-age. Frontend: sort by the shown
  value across all pages, view cache in IndexedDB, Select warning fixed. Live old-vs-new snapshot `identical`;
  Codex + Claude review, one fix round (8 findings).
**Next:**
1. Measure real INC 3 latency on Azure: server log "view inc-N group G: ... (hit|incremental|full ...)".
   If cold first builds after restart (~6 s on B1) still hurt, consider B2 plan or persisting results.
2. Session `e9` post-merge list: `docs/superpowers/plans/2026-12-03-calls-efficiency.md` (fewer DB round
   trips, RFI detail memo, sync read path, refresh debounce, scheduler window 06-20 PT, silent failures).
3. Internal fields + people design (item from session 4, unchanged).
4. Submittals (Goal 3).
**(you):** 40 INC 3 log numbers not in ACC + ~57 older closed RFIs in the app but not in the log
(`../_scratch/reverse.txt`); save the live SharePoint log to `backups/nya-logs/` (Graph download blocked
for the CLI sign-in); add `C:\Users\abindal\NodeJS` to PATH for the Codex setup check; rotate the shared
ACC password from the log's Read Me sheet; ~2026-12-16 delete Render/Vercel/Upstash.
**Gotchas:** never run branch code with migrations the live DB lacks (rule 5); Postgres tests never with
`-n`; 3 locked leftover folders in `.claude/worktrees/` (release, release3, agent-a599...) - delete when
free.

## Resume point (end of session 4, 2026-12-03 ~00:30 UTC) - superseded by session 5 above
**Live:** `v2.0.0` tag = build `c44692d` on Azure (calog.nyase.com). v1 Render + Vercel suspended by
the user. Only branches: `v2`, `main`, `wt/task4` (other session). UCSF project id
`b473ef72-b524-429c-bb7e-a657af7433ea`.
**Done this session:** Piece 3 + Piece 4 ON for UCSF; field names from ACC history (all named;
option 22 = "Area 10 (old list)"); attachments: real names, every folder read, response files per
response, INC 3 SSK# — backfill done (6,521 folders, 0 pending); open RFIs re-read every 10 min
(silent assignedTo/responses changes); history panel shows names not ids; Find RFI by number
(`?rfi=02027`); history backfill command; 14 UCSF members added from the INC 3 log initials (26 now).
**Backfills done:** history + comments 5,951 + 6 RFIs, 0 failed, 0 pending, 5,354 received dates
(2026-12-03 ~01:50 UTC); attachments 6,521 folders, 0 pending. Health alert `cadocmgr-health-failing`
ENABLED (→ nhph@nyase.com + abindal@nyase.com).
**Next, in order:**
1. (done) health alert on: web test `cadocmgr-health` (5 min, 4 US locations, 200 + `"stale":false`).
2. Audit after backfills (243 open RFIs, `../_scratch/audit-open.txt`): attachments missing, history/
   comments unread, ids in history → 0. **Left: 37 RFIs show a response create as "Created the RFI"**
   (new wording misses some response entries — investigate `backend/history.py` model detection for
   backfilled entries); detail-only fields (previousStatus, draftResponses, workflowType) missing/stale
   on some RFIs (unused, low priority). Audit-script false alarms to fix: "attachment shown as internal
   id" checks ACC's side, `responseId` is a non-displayed link field, assignedTo compare must ignore
   order (05747/05780/05276 are equal sets — verified live).
3. [~] **Closed RFIs in the views**: built on branch `feat/closed-rfis` (not pushed; plan
   `docs/superpowers/plans/2026-12-02-closed-rfis-in-views.md`, Tasks 1-14 done): sticky NYA mark
   (migration 12), four groups (With NYA now / Open, with others / Closed / All), coverage
   notices, `conditions_cli rules`, `snapshot_cli gate` / `reconcile-log`. **(you)** run the
   rollout: `docs/runbooks/2026-12-02-closed-rfis-rollout.md` (baseline before deploy, merge to
   `v2` = deploy, rule switch, gates; rollback = `rules switch --from backups/rules-<id>-prev.json`).
4. Design **internal fields + people** (see "User decisions 2026-12-02" below): Engr assignee
   (NYA person / outside person / outside company; active/inactive + left-company; inactive
   assignable by PM/Admin), workflow status (log colours), notes, INFO/NMA/ACD, export in the INC 3
   log layout (`backups/nya-logs/`), Excel import by RFI number, archive a log (frozen list, notice).
5. Submittals (Goal 3): same increment views/filters; ACC Submittals API readable (2,968 items).
**(you):** check export + config updates on calog; answer archive question (freeze ACC data or
live — proposed live); rotate the shared ACC password that sits in plain text in the log's Read Me
sheet; ~2026-12-16 delete Render/Vercel/Upstash if no complaints.
**Gotchas:** worktree poetry envs lack deps → main venv
`…/virtualenvs/ca-document-manager-UreN34eP-py3.11/Scripts/python -m pytest`; export `PG_TEST_DB=
cadocmgr_test`; one Postgres suite at a time; a backfill holds the sync lock per batch (use
`--yield-seconds`); `test_migrate_concurrent_idempotent` fails while the test DB holds a newer
branch's migration (expected). Scratch scripts in `../_scratch/` (audit, compare_rfi, harvest_names).

## Current status (2026-12-02, session 4)
- **Piece 3 ON for UCSF** (`conditions_mode = conditions`, 2026-12-02 ~02:40 UTC). Gates: DB backup
  `backups/cadocmgr-pre-conditions-20261202.dump`; full sync (6514 RFIs; 1 private RFI 403 = no view
  permission, logged); `migrate-legacy` (6 views, 3 fresh decisions, 1 visit); incremental sync;
  `prove --axis conditions` = identical (no notes); `received-check` DB 0 / `--live` 0; snapshots
  `snapshot-post-seed-20261202.json` vs `snapshot-after-conditions-20261202.json` identical.
  Skipped: Task 20 browser check (needs sign-in) and the 3-day shadow (v2 not main log).
  Browser-checked on calog by the user (2026-12-02), except export + config updates.
  Rollback: `python -m backend.conditions_cli mode --project <ucsf id> legacy --confirm`.
- Live bug found + fixed on the way (deployed `+5cf9f1bb1f2c`): saved views' columns are ConfigTab's
  field objects (backend wanted key strings → migrate failed, conditions mode would show no
  columns, rollback mirror would break ConfigTab); INC views with no saved fields get the default
  columns; column validation capped and normalised.
- **Piece 4 ON for UCSF** (highlight rules; deployed `+8078c242a5bc`, migration 10; `highlight_source
  = rules` ~04:15 UTC). Gates: DB backup `backups/cadocmgr-pre-highlights-20261202.dump`; snapshot
  pre/post deploy differ only by `highlights: only in second snapshot`; `import-legacy` dry run →
  2 rules ("Impacting work in field", "INC 3 field – requires CCD"), nothing missing; `prove --axis
  highlights` identical; switch; snapshots before/after switch identical. Skipped: 1-day shadow.
  Editor page `?page=highlights` (Task 10) is live. **(you)** browser check: create/edit/Try it/
  reorder/on-off/delete, a 409 from a second tab, read-only as Staff; table look (marker + chips, no
  row tint) and export column "Highlights" (inactive rules not exported) — say if you want changes.
  Rollback: `python -m backend.highlights_cli set-source --project <ucsf id> legacy`.
- **Field names from ACC history** (deployed `+d981b0441db9`): RFI activity logs carry the field /
  option names at the time → sync learns them (`name_sync`, latest wins, duplicates left unnamed);
  backfill `catalog_cli names-from-history`. UCSF: all 6 unnamed fields named (incl. "12 - Concrete
  Pour Areas", "Foundation Pour Area", "NYA Response", "Non-Material Change Type", "08 - Date Closed",
  "Materiality") + 37/38 options (`name_import`; `backups/names-from-history-ucsf.json`). **(you)**
  Option 22 named "Area 10 (old list)" by the user (2026-12-02; 4 RFIs: 00421, 00517, 00547, 00558) — UCSF has no unnamed fields or options left.
- Also live: unnamed custom fields shown (never hidden) with stable numbers; strict epoch-ms dates;
  condition depth cap (deep input = clean error); view request reads the project row once.
- Branches: only `v2`, `main`, `wt/task4` (other session's worktree, 0 commits ahead) remain.
- Test env: worktree poetry envs lack deps → use the main venv
  (`…/virtualenvs/ca-document-manager-UreN34eP-py3.11/Scripts/python -m pytest`); `PG_TEST_DB` must
  be exported; `truncate_all` now empties every table, but `test_migrate_concurrent_idempotent` still
  fails while `cadocmgr_test` holds a newer branch's migration (expected).
- **Next (Step 1 = complete ACC data, then the copy step):** activity backlog (`activities_pending`
  ~5960) so received dates + history names cover every RFI; real Excel log file from the user →
  export in the log's layout (eliminates Step 2); then NYA internal fields (Steps 3/4).

## Status (2026-12-01, session 3)
- Piece 3 merged to `v2` (dark for legacy projects); see resume point.

## Status (2026-12-01, session 2)
- **v2 is live on Azure**: API https://nya-cadocmgr-api.azurewebsites.net (health OK, DB OK),
  frontend https://proud-sea-07346c510.6.azurestaticapps.net. Every push to `v2` deploys.
- UCSF ACC token encrypted at rest (`tokens_cli reseal`: 1 resealed, 0 unreadable).
- First deploy: API 6m06s (Oryx server build 3m44s, cold start 1m20s, tests 43s); frontend
  1m40s. Sped up: deps pruned (API 88 → 33 packages; frontend −271 node packages) and deps now
  prebuilt in CI (no server build). Second deploy: API 2m03s (server step 3m44s → 1m05s,
  health 1m20s → 1s), frontend 1m32s. Stale Oryx output removed; deploys now clean wwwroot.
- Deploy check now waits for the NEW build (`/api/health` version `+<sha12>`); the old
  container used to pass it while the new one was still starting.
- Scheduler fixed: first sync tick 60s after start (restarts postponed sync by 10 min). Verified
  on Azure: deploy #3 (API 1m55s) → incremental sync 60s after start, ok in 4s.
- Local API stopped; Azure is the only syncer. Local `.env` has `TOKEN_ENC_KEYS` (same as Key
  Vault) and `SYNC_EVERY_SECONDS=0`; backup `backups/.env.bak-20261201` (git-ignored).
- `main` locked on GitHub (read-only, admins included), tag `v1-final` protected: Render/Vercel
  production stays on `v1-final` (`230b586`). `v2` pushes only make Vercel *Preview* builds.
- Refactor (2026-12-01): one store opener for all CLIs (was 6 copies), one UUID pattern (was 5),
  one "Unlabelled option" text (was 3); net −31 lines, behaviour unchanged.
- Desktop app retired (unused in v1 too): launchers and pywebview/pythonnet/pyinstaller gone.

## Resume point (end of session 3, 2026-12-02 ~00:45 UTC) — superseded by session 4 above
**Live (v2, Azure)**
- https://calog.nyase.com live (GoDaddy CNAME, SWA custom domain Ready, cert OK; Entra SPA
  redirect added; API `FRONTEND_URL=https://calog.nyase.com,https://proud-sea-…` — CORS OK).
  **(you)** sign in once on calog + try an ACC reconnect redirect.
- API build `+f2a84547bd6f` = Piece 3 merged, **dark for UCSF** (`conditions_mode = legacy`).
- Frontend `b736cb2` = NYA sign-in screen + "Choose a project" after every fresh sign-in
  (deep links `?project=` go direct). **(you)** check it once on the live app.
- Users still only use `v1-final`; v2 is new work. "Always syncing" — user: not a problem.

**UCSF field names (live DB, done this session)**
- Manual names: `08 - Actionable By` (field 7f25c95d, epoch-ms dates) and
  `11 - CCD Submission Due Date` (cde11098). ACC export import (older 2000 RFIs) applied:
  13 option names (CCD Status "NMA Concurred"; CCD Author(s) DEG/SGH/SGH (Subslab Drainage)/
  Arup Elec/Mazzetti/Arup/R+C …), 30 people. Kept catalog name "NMA Issued" vs export
  "NMA Issued At Risk" (ask user). Exports in `backups/acc-report-20261202{,b,c}/` (git-ignored).
- **Still unnamed: 6 custom fields, 38 option values** — they are NOT in ACC's RFI template any
  more, so no export names them. **(you)** give names (or "obsolete") using example RFIs in
  `backups/unnamed-fields-ucsf.md`. `backups/acc-report-20261202c/report.xlsx` is actually a
  10 MB **PDF** RFI report — read it next session (install `pypdf` in a scratch venv, not the
  project) and look for labels next to known values (e.g. RFI 01606 field 7 "October 7, 2025").

**Branches waiting (all pushed as backup; none on v2)**
- `feat/unnamed-fields` (2 commits on v2 b736cb2): never hide unnamed custom fields ("Unnamed
  field N"/"Unnamed option N", "Name missing" badge, setup "Fields missing names" list, admin
  warning), epoch-ms → dates. In-memory 1388 + vitest 442 green. **Postgres suite was running at
  handoff** (check it finished before starting another PG run); **review not yet dispatched** —
  diff packaged at `../cadm-wt/unnamed-fields/.superpowers/sdd/2026-12-01-highlight-rules/review-b736cb2..a3ebdcf.diff`.
  Then ask user before merging to v2.
- **Piece 4 (highlight rules)** integration branch `wip/piece-4` (worktree `../cadm-wt/p4`) =
  v2 + Tasks 1 (migration **10**), 2, 5, 6 merged and reviewed. Tasks 7 (`hl/task7`, API),
  8 (`hl/task8`, highlights_cli + equivalence: 0 mismatches), 9 (`hl/task9`, snapshot axis) are
  built, **reviews not yet dispatched** (diffs packaged in each worktree's `.superpowers/sdd/`).
  Then Task 10 (editor page) and Task 11 (UCSF import → prove → switch; user present).
  Before Task 11 fix the carried items in the Piece 4 ledger (shadow log flood, rules-source ctx
  exception → 500, etc.). Task 6 live gate: after Piece 4 deploys (migration 10), compare
  `snapshot_cli take` vs `backups/snapshot-pre-highlights.json` — must be identical.
  Open Q2: user OK on the table visual (no row tint; marker + Highlights chips) before push.
- SDD ledgers (every ruling, deferred minor, carry): Piece 3
  `../cadm-wt/wip/.superpowers/sdd/2026-12-01-condition-builder/progress.md`; Piece 4
  `.superpowers/sdd/2026-12-01-highlight-rules/progress.md` (main repo).

**Next, in order**
1. Finish the PG run + review of `feat/unnamed-fields` → user OK → merge to v2.
2. Piece 4: review Tasks 7–9 → merge into `wip/piece-4` → PG suite → Task 10 → Task 11 (user).
3. Piece 3 switch for UCSF (user present): Task 20 browser check → Task 21 DB backup →
   `conditions_cli migrate-legacy` (while idle) → sync → `snapshot_cli prove --axis conditions`
   exit 0 (read every `note:`) → `received-check` DB and `--live` = 0 → Task 22 → Task 24 mode.
4. Remaining unnamed fields (user names) → then release → tag `v2.0.0` → retire Render/Vercel.

**NYA workflow today (user, 2026-12-02) and the order of work**
1. App collects RFIs from ACC. 2. Someone copies them from the app into Excel logs (one row per
RFI). 3. Team adds its own columns there (e.g. who at NYA is responsible). 4. Response written →
reviewed → uploaded to ACC; HBW closes it. **Goal:** app becomes the log (no copy, one place).
**Order (user):** finish Step 1 fully (complete, correct ACC data) and eliminate Step 2 first;
NYA's own fields + review workflow (Steps 3/4 → "Editable custom fields" below) come after.
Design notes so far: fields probably per project, not per view (one owner per RFI even when it
sits in INC 2 and INC 3); an NYA status (drafting → in review → uploaded) for Step 4; one-time
import of the Excel logs by RFI number; `backend/test_assignment.py` (user's skill-match
prototype) could later suggest the responsible person. Still need 1–2 real log files.

**User decisions 2026-12-02 (session 4)**
- Co-reviewer counts as "received by NYA" (change the received definition; today = assigned only).
- Closed RFIs in the views: scope = every RFI that ever reached NYA (open + closed), status filter
  (default open). After the history backfill. Find RFI by number (live) covers closed RFIs now.
- Health alert recipients: project team address (UCSF: `nhph@nyase.com`; per project) + admin
  `abindal@nyase.com`.
- Submittals: grouped by increment like RFIs, same kind of filters. NYA's INC 3 log
  (`backups/nya-logs/INC 3 - RFI & Submittal Log.xlsx`, git-ignored; sheets RFIs, Submittals, Running
  Narrative, ACD NMA log, record-shop audit, …) defines the columns; many are NYA-internal (Engr
  initials, hot/critical flags, notes, drawing impact, INFO/NMA/ACD, colour = workflow status).
  ACC Submittals API readable (UCSF: 2,968 items, 275 packages, 437 specs).
- **People: active/inactive per project, never deleted.** Assignments reference a person (not the
  initials text); inactive people can't sign in / aren't assignable / not in counts, but keep showing
  by name+initials in history, logs, exports. "Remove" → "Mark inactive" (reversible); hard delete
  admin-only and only if unused. Companies (HDR, HBW, OTIS, CDC, PNA) + XX = labels, not people.
  Initials mapped by the user (2026-12-02): CB Corey Barber, YH Yue Hua, JB Jonathan Buckalew, SJ Shahab
  Jaberansari, MP Mathew Picardal, RO Ramsey Othman, AC Annie Chin, JK Jasper Kwan, JCK Julie Katsuyama,
  CT Charlene Tu, MJ Milad Jalala, YC Yeh Chang — active; NR, JP — inactive (statuses in the git-ignored
  `backups/people-ucsf.md`, not in the repo);
  SP = Side Plate (outside party); XX = Xulai Xu (active). Added to UCSF as staff with these initials
  (2026-12-02): CB YH JB SJ MP RO AC JK JCK CT MJ YC XX DK (Dae Hwan Kim) → 26 members. NR and JP get
  added once inactive people exist. Two inactive statuses needed: firm-level (left the company: no
  sign-in or assignment anywhere) and per-project (still at NYA, off this project). History never
  changes; initials stay reserved. Inactive people CAN be assigned (any row, typically old/imported
  ones) via "Show inactive / former" in the picker — PM/Admin only, audited; assigning never grants
  access.
- **Archive a log (user, 2026-12-02):** e.g. an increment's log once it's finished, project continues.
  Proposal: archived view leaves the main picker ("Archived" group), read-only (no decisions /
  internal-field edits / config changes), still exportable, PM/Admin un-archive, audited. **Its RFI
  list is frozen: no new additions** (user); a new RFI that would have matched shows PM/Admin a notice
  ("1 new RFI matches the archived INC 2 log") — still synced, findable, never silently lost. Open:
  freeze ACC data too, or live ACC + frozen NYA columns (proposed) with a frozen-copy export.
  Other sign-in-group people: not on UCSF (maybe future projects).
- **Internal assignee ("Engr"/who has it) can be: NYA person, outside person (no sign-in; name,
  company, optional email) or outside company/group (label + initials).** All three active/inactive
  per project, shown by initials, kept in history. Separate from ACC's ball in court (synced as is).
- **Security (you):** the log's "Read Me - RFIs" sheet holds the shared ACC account password in plain
  text — rotate it and move it to a vault.

 features (user, 2026-12-01) — design talk first for each**
- **Save RFIs to NYA's Azure storage.** Export/download RFIs (data + attachments) straight into
  NYA's Azure file storage; user will provide SAS keys. Keep SAS keys in Key Vault
  (`nya-cadocmgr-kv`) as app settings, never in the repo or the browser; server-side upload;
  decide container/folder layout per project + increment, file naming, overwrite rules, SAS expiry
  handling, and who may trigger it (role/action).
- **Editable custom fields per view (INC 1–4…).** NYA's own columns on a view (e.g. notes,
  internal status) that users edit in the table; = the queued "internal custom fields" item.
  Needs: field definitions per view (type, options), values stored per RFI per view (or per
  project), edit permission, audit, export columns, and how they survive RFI re-sync.
  **Prefill from NYA's existing exports (user, 2026-12-01):** import the CA log spreadsheets the
  team already keeps (rows re-keyed from v1 exports + NYA's own columns) — match rows to RFIs by
  RFI number, map each extra column to a custom field (preview + per-column choice, like
  `catalog_cli`/`import_acc_export`), dry-run report of matched / unmatched / conflicting values,
  never overwrite a value already edited in the app. **(you)** send 1–2 real log files (any INC)
  so the column mapping can be designed from them.
- **All RFIs ever assigned to NYA (incl. answered/closed).** A view whose list is "assigned to NYA
  at any time", not just open + currently assigned. Builds on Piece 3: received-by-NYA date from
  activity history (`receivedAtV2`) = "was assigned to NYA at some point". Notes: scope today is
  materialised and may not use `receivedByNyaAt`, so either widen scope (all statuses) and use a
  view filter "Received by NYA is set", or add a history-based scope leaf; the activity crawl must
  have read every RFI's history (backlog `activities_pending` was 5867 on 2026-11-30); full sync
  already lists all ~6.5k RFIs.

**Housekeeping**
- ~40 merged local branches (`cb/*`, `fc/*`, `hl/*`, `worktree-agent-*`, `plan/*`, `azure/*`,
  `feat/*`) can be deleted. `cadm-wt/task4` worktree (`wt/task4`) is another session's — leave.
- A leftover empty `.claude/worktrees/agent-a580…/frontend/.vite` folder is held open by a stray
  `npx vite --port` process (PID 45840); git-ignored, harmless.
- User's untracked prototype `backend/test_assignment.py` / `tests_assignment.py`: ask whether to
  commit, ignore or leave.
- Optional before release: health alert (email when `/api/health` fails or is stale).

## RELEASE v2 TO USERS — current focus (features after release)
Release candidate = what is deployed now (`v2` = `d4d4f06`, health `+95c72da7ad3f` build). Piece 3/4
work is parked on branch `wip/pieces-3-4` (9 commits, not deployed) until after release.

Pre-checks done 2026-12-01: frontend loads (incl. deep links, sign-in redirect page); CSP allows
the API; CORS from the frontend origin OK; API health ok + syncing every 10 min; sign-in limited
to the Entra group `CADocManager-Users` (48 people) — all 11 UCSF members are in it.

1. **(you)** Quick visual check at https://proud-sea-07346c510.6.azurestaticapps.net — sign-in works
   (confirmed 2026-12-01);
   INC 1–6, Accept/Reject/Undo, RFI detail panel, attachments (zip + one file), Excel export
   (incl. INC 3 log), setup page (People, Fields).
2. [x] APS callback for Azure added + verified.
3. [x] Render verified 2026-12-01: live deploy is `230b586` ("Updated api") = `v1-final`; `main` is
   locked, so nothing new can reach it.
3a. [x] Friendly address `calog.nyase.com` live (2026-12-02): CNAME in GoDaddy + the internal
   nyase.com DNS (request sent 2026-12-01; `docs/deploy/dns-request-calog.md`); then I attach it to the Static
   Web App (free cert), add the Entra redirect and API origin. Old address keeps working.
4. **(you)** Tonight's full sync (01:00–05:00 PT): `lastFullSuccessAt` should move past 2026-11-30.
5. Me, if you want it before release: health alert (email when `/api/health` fails or is stale).
6. **(you)** Tell users the new address; v1 stays up as fallback. → accept → I tag `v2.0.0`.
7. After acceptance: retire Render/Vercel/Upstash, remove the Render callback from the APS app.
8. Then features: resume Pieces 3/4 from `wip/pieces-3-4`, then internal custom fields.

## Goal 1 — UCSF moves from v1 to v2

### Built
- [x] Projects, roles (Admin/Principal/PM/Staff), setup page — reviewed incl. Codex adversarial
- [x] Single database `cadocmgr` (renamed from `cadocmgr_dev`, 2026-12-01)
- [x] UCSF members loaded (4 PM, 7 Staff)
- [x] Increment rules: RFI listed in every matching increment; title + Increment field govern over
      question mentions; "INC 2-4" = 2, 3, 4
- [~] "A doubt only on a mismatch" (2026-12-03, branch `feat/inc-field-multi`): title INC in the
      Increment field -> included in every increment the field lists; needs review only on a
      title/type vs field mismatch or a question-only mention. **(you)** after deploy, UCSF
      (conditions mode): `snapshot_cli take` -> `conditions_cli inc-rule` (dry run, check moves) ->
      `inc-rule --confirm` -> `take` -> `snapshot_cli moves`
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
- [~] Browser check on calog (user, 2026-12-02): done except **export** and **config updates** (view columns/search, Project setup → Fields); was: sign-in, INC 1–6,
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
  - [x] Postgres firewall rules `cadoc-out-1..21` for the web app's outbound IPs
  - [x] GitHub OIDC app `cadocmgr-github-deploy` (federated: environment `production`, which is
        limited to branch `v2`); repo variables set; Entra SPA redirect for the SWA added
  - [x] First deploy (push `v2`) → health check → `reseal`
  - [x] Faster deploys: pruned deps + prebuilt packages (no Oryx): API 6m06s → 2m03s
  - [ ] Health alert on `/api/health` (`stale=true` / not 200)
  - [x] APS callback URL added + verified
- [x] Token encryption at rest (`TOKEN_ENC_KEYS`, Fernet, legacy plaintext still reads;
      `python -m backend.tokens_cli reseal` after first deploy)
- [x] v1 and v2 use separate ACC token chains (v2 connected fresh in its setup page)
- [~] Retire v1: **Render + Vercel suspended by the user 2026-12-02** (reversible; delete after ~2026-12-16 if no complaints); Upstash (v1 Redis: per-user ACC sessions + increment config, already ported) kept 2 weeks then deleted; remove Render callback from the APS app; tell users calog.nyase.com
- [x] Tagged release `v2.0.0` = live build `c44692d` (2026-12-02)

## Goal 2 — Admins set up new projects (only UCSF today; 2nd project coming soon)
- [x] Create project, connect ACC, pick ACC project, add people
- [x] Designs written: field catalog, condition builder (filters), highlight rules
- [x] Piece 2 — field catalog per project (plan `docs/superpowers/plans/2026-12-01-field-catalog.md`)
      Tasks 1–16 done 2026-12-01. UCSF seeded (20 fields, 90 options; backup
      `backups/cadocmgr-pre-catalog-seed-20261201.dump`), `prove --axis catalog` identical;
      fields API + setup "Fields" section live; default source switched to `catalog` (live
      snapshot legacy vs catalog identical). Detail panel lists custom fields by name (user
      choice). Rollback: app setting `FIELD_CATALOG_SOURCE=legacy`.
  - [ ] Task 17 (after one release + **(you)** OK): delete `fieldList.json` + legacy path
  - [ ] **(you)** Try the setup page "Fields" section on Azure (rename/hide/import preview)
- [x] Piece 3 — condition builder: ON for UCSF 2026-12-02 (see current status). Plan
      `docs/superpowers/plans/2026-12-01-condition-builder.md` (26 tasks, waves A–I; migration 9).
      Decided: separate `view_decisions` table now, ported into `review_decisions` at cleanup;
      Increment moves block the switch (fix data first); search box narrows the saved search;
      personal + shared views. Task 0 baseline taken (`backups/snapshot-conditions-baseline.json`); wave A: Tasks 1 (model), 2 (tag parser), 15 (frontend libs) merged; 7 (migration 9) merged and rehearsed on a restored copy of production (applied in 4s; UCSF in_scope 66 = today's rule 66, 0 differences; backup `backups/cadocmgr-pre-migration9-20261201.dump`); suite 1241 passed; deployed (95c72da): production at migration 9, first sync by new code ok, in_scope 64 = today's rule, 0 differences, UCSF still `legacy`. Task 3 (field accessors; Discipline/Category filterable as value lists) merged. 16 (condition editor + Try-it components, not mounted yet) merged. Building: 4 (engine), 8 (views + view decisions store). Hold points: UCSF seed only
      after waves A–F deployed; switch once prove is identical.
      Decided too: gate = buckets identical (no shadow wait: v2 not the main log yet); mode switch CLI-only; cleanup after
      v1 retirement; keep tag-parser fix; Discipline/Category filterable now.
- [x] Piece 4 — highlight rules: ON for UCSF 2026-12-02 (see current status). Plan
      `docs/superpowers/plans/2026-12-01-highlight-rules.md` (12 tasks; wave A = Tasks 1–4 can
      start before Piece 3; 6–10 need Piece 3's condition engine/editor). Hold points: Task 5
      (table/export look) needs your OK; Task 10 editor merges only after UCSF switches to rules.
      Tasks 3 (flags.json converter; refuses + lists unmatched labels) and 4 (editor view-model)
      merged. Next for Piece 4: Task 1 (migration 10 + store) after Piece 3 wave B.
      Decided: unmatched labels shown to you to decide; new look ships with the editor; no
      shadow wait; new projects start on rules; migration 10; Piece 3 builds the Try-it hook.

- [ ] **Next after Step 1 (complete ACC data) + the Excel-log export — internal custom fields:** your own columns (not
      from ACC) in the log, tracked per major filter/view, e.g. UCSF's INC 2 and INC 3 carry
      different extra columns and values for the same RFI. Builds on Piece 3 views
      (`views.columns`, `view_id`) + Piece 2 catalog (new `internal` origin). Starts with a
      design conversation (what they track, field types, who edits, export/filters).

## Goal 3 — Submittals (after goals 1 and 2)
- [ ] Not started

## Later / backlog
- [ ] In-app RFI assignment suggestions (needs every member + initials first)
- [ ] Per-engineer summary (open/overdue per engineer)
- [ ] UI polish: one Refresh button + admin menu, denser rows, saved-search chip, continuous scroll
- [ ] Region-aware ACC URLs (only US today)
