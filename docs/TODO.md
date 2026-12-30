# CA Document Manager v2 — TODO

Open work only. Done work lives in git history (this board was pruned 2026-12-07; the old release
narrative and answered questions are in git, e.g. `git show 36c60b2:docs/TODO.md`). Plans:
`docs/superpowers/plans/`. Feature timeline: `docs/gantt/features-gantt.xlsx` (`build_gantt.py`).
Roadmap for readers: `docs/presentations/2026-12-07-ca-life-cycle/3 - Roadmap.docx` (`_source/full.js`).
Deploy branch: `main` (PR -> merge = deploy).

Legend: `[x]` done · `[~]` in progress · `[ ]` not started · **(you)** needs the user

## RESUME HERE (2026-12-30) - ACC sheet download: blocked, investigating

Autodesk refuses every Sheets call from our app; other APIs work. Cause not proven. Read
`docs/research/2026-12-30-acc-sheet-download.md` first (results, next steps, traps before building).

- [ ] **(you)** Carry over the private folder `acc-sheets-private` (IDs, drafted messages, test scripts).
- [ ] **(you)** Send the Autodesk support question; check for an NYA ACC hub or start a trial.

## RESUME HERE (2026-12-10 evening) - 2.13.0 merged; moving to another machine

**Live:** 2.13.0 once PR "rounds safety + answers switch" is merged (check `/api/health`, tag `v2.13.0`). 2.13.0 = reopened RFIs whose current round only the sync saw stay "With NYA now" until the activity log confirms the round (count for everyone), earlier-round panel blanks current people, setup switch "Count answers by any NYA person as NYA's answer". Plan `docs/superpowers/plans/2026-12-10-rounds-safety-nya-answers.md`. After deploy: spot-check UCSF's "N reopened RFIs are kept in With NYA now" notice falls to ~0 after the next syncs.

**Done today (live DB, user OK):**
- "What counts as NYA" applied on UCSF (CLI): company NYA + its 15 people, NYA Team login (= the connected shared account), answers by any NYA person ON. 3 RFIs newly listed (00767, 02368, 05412), 32 received dates, 2 submittals. Backups + snapshots on the first machine only: `backups/nya-parties-ucsf-*-20261210.json`, `backups/ucsf-nya-{before,after}-20261210.json`. Check `nya_member_found` audit rows ~2026-12-17.
- Submittal Engr: 00782 rev 0 = "RO, JB" ("IB" was a one-off typo, not a rule).
- Foundry (RG projectfinder, `cadoc-manager-resource`, eastus2, project `cadoc-manager`): deployments `gpt-6-luna`, `gpt-6.1-sol`, `Decision-1.1`, `text-embedding-3-small` (all GlobalStandard, smoke-tested). Key Vault `nya-cadocmgr-kv`: `foundry-api-key`, `foundry-endpoint`. API managed identity has **Cognitive Services OpenAI User** on the resource (keyless; no key read). Decision-1.1 will need a custom role with only `Microsoft.CognitiveServices/accounts/MaaS/*` when used (not "Cognitive Services User": it can list keys). Prices (eastus2 retail): Luna $0.10/$0.50 per 1M (Flex half, no Batch), Sol $2/$10, Decision $0.042, embeddings $0.02; a full UCSF pass with Luna ~ $1-2.

**Waiting on you:**
- [ ] **(you)** Submittal Engr, 5 revisions with two log rows of different teams (left empty; confirm each): 00473 rev 4 "MP, AC, JB" / "MP"; 00536 rev 1 "NR, YH" / "AZ"; 00680 rev 3, 00800 rev 0, 00801 rev 0 "AM, CT" / "AM". `engr_backfill_cli --kind submittal --merge-rounds` would combine.
- [ ] **(you)** UCSF review times: Project setup -> Document types: RFIs 5, Submittals 10 business days.
- [ ] **(you)** For a PM: round-aware RFI Engr run lists (13 RFIs Rec'd far from the round, 2 with more log rows than rounds, 297 single-row multi-round, 23 possible late values) - the report `.claude/worktrees/engr-rounds-write.json` is on the first machine only.

**Next (user-picked order):**
1. Excel log import (Goal 1): review plan PR #46 (`docs/superpowers/plans/2026-12-08-excel-log-mapping-import.md`); Engr is already filled by `engr_backfill_cli` (RFIs, rounds, submittals) - the import covers the other log columns.
2. Add / remove an RFI or submittal in a view by typing its number (new request; design talk first: vs shared Reject, adding items NYA never took part in).
3. Phase 2 of shared NYA rules: INC 1-6 as **one view per increment holding both kinds** (user answer).
4. AI-filled columns: update plan PR #54 with the deployments above, managed-identity auth, one gpt-6-luna call per item for every AI field on the item (ask only for fields whose inputs changed), embeddings for similar items, Sol only for per-report summaries, Decision-1.1 optional for yes/no / Choice after measuring Luna's "Check" rate. Future goals from leadership (not to build now; they size the AI work): searchable CA history, overload help (firm workload view), out-of-scope hours for fee recovery (hours today sit in internal comments / timesheets), effort by project type for estimating, one-click OAC status reports. Design screens for Principals too.

**Done since the older sections below (not ticked there):** one row per review round (2.10), Submittals on + per revision, Edit views, "Only new" toggle, shared NYA parties (2.12), rounds safety (2.13).

**Machine move:** on the new machine follow the checklist under "2026-12-09 morning" (git, poetry, npm ci, local DB setup + refresh). Not in git, stay on this machine: `backups/`, `.env.local`, `.env.production`, `.claude/worktrees/*.json` reports, and Claude's memory folder (`~/.claude/projects/<repo path>/memory/`; copy it over to keep the assistant's notes; everything needed to continue is also on this board).

## 2026-12-09 afternoon - 2.5.0 live

**Live:** 2.5.0 (PR #47, tag `v2.5.0`): "Only new and updated (N)" toggle above the table (per user + view, follows the highlight chips; Find / `?rfi=` unaffected) + Edit views follow-ups (out-of-range stored label shows "INC 8 (not in the label set)", "Advanced: groups" resets per view, Table columns pinned to the shown view, leave prompt before Edit views closes). Codex: no findings; Claude: minor only (below). PR #46: Excel import plan with the 2026-12-09 answers (migration 29), awaits the user's review. Local branches / worktrees pruned (only `main`).

2.5.0 minor follow-ups (not fixed):
- [ ] "Only new" covers table rows only: new rows in Needs review / Rejected aren't counted or filtered (an INC view whose new rows are all in Needs review shows no toggle). Filter the review lists too, or say "in the table".
- [ ] Export ignores the "Only new" toggle (highlight chips do narrow it).
- [ ] With both "Back with NYA" and "Only new" on, the Back count is before the new filter (5 shown, 2 rows).
- [ ] With "Only new" on, its empty message replaces the search / needs-review empty messages.

## 2026-12-09 midday - 2.4.0 live, Azure upgraded; open decisions

**Live:** 2.4.0 (`/api/health` ok, `main` = `v2.4.0` + docs). 2.4.0 = PR #43 Edit views (plain label rules, label form, "How views work" guide; Claude release review: no blocker/major, minor follow-ups listed in the PR body). PR #42 = Excel import plan doc (on `main`; the 2026-12-09 answers are folded in, migration 29; awaits review). **`presets adopt` not run anywhere**: the user said keep presets as they are for now; stored views keep their long rules and work as before.

**Azure (user-approved 2026-12-09, ~09:45-10:00 PT, ~+$55/mo):** app plan `cadocmgr-plan` B1 -> **B2**; Postgres `nya-codesearch-cus` B1ms -> **B2s**, `max_connections` set to **429** (user-override; scaling kept 50); alerts: failed connections > 5 / 15 min (was > 0), connections max > 300 (was 40). ~7 min DB downtime total (codesearch too), syncs recovered on their own. Next step if memory alerts continue: app P0v3 (+$49/mo, declined for now).

**Edit views examples (`PENDING_USER_SIGNOFF`, `tests/test_conditions_presets.py`):** user signed off 1-3 (title only: clean tag, misspelled tag, "INC 2/3" -> both). On #4 (title-only view, title INC 3, type INC 4, field INC 5) the user said **"file to all 3 increments"** (bucket not settled). Rest (5-15) not asked. User: **keep presets as they are; changes later as needed.** Resume the one-by-one sign-off from #4 when the user asks.

## 2026-12-09 morning - shipped overnight; open decisions; next session on another machine

**Live:** 2.3.0 (`/api/health` ok, `main` = `v2.3.0` + docs). Shipped 2026-12-08 evening / night; each reviewed, CI green, merged, tagged, deploy-checked:

| Version | PR | What |
|---|---|---|
| 2.1.3 | #33 | Setup page no longer times out (NYA-parties picker cached) |
| 2.1.4 | #34 | Wording round 2 ("Back to CA Log", review rules text, ACC note) + setup review notes |
| 2.1.5 | #35 | Fewer DB connections (sync max 5, idle close), smaller caches, gc + malloc_trim after sync / pre-warm, cache counts in `metrics snapshot` |
| 2.2.0 | #36 | Delete project (Admin, hold 2 s or type the name; soft delete, migration 28; runbook `docs/runbooks/delete-project.md`) |
| 2.2.1 | #37 | New / Updated + highlight tags under the RFI # / Submittal # (narrower frozen pane) |
| 2.3.0 | #38 | Setup flow wave 2: RFIs / Submittals each on or off; source picker (ACC; others "Coming later"); per-kind ACC read check; NYA review time per kind in business days; ACC Submittals export import (names only, never overwrites); left setup rail; sync status line replaces Sync history; `itemKinds` on the project list (runbook `docs/runbooks/document-types.md`) |

Ops: App Setting `MALLOC_ARENA_MAX=2` on `nya-cadocmgr-api` (2026-12-08 ~20:05 PT, restart OK). Azure alerts changed (memory >95% / 30 min, connections max >40, new failed-connections alert; old rules' JSON in `backups/` on the first machine only). The full Postgres suite shows 3 wall-clock budget tests over budget on the old machine; they fail the same on untouched `main` (machine speed).

**New machine checklist:** `git fetch`; `poetry install`; `cd frontend && npm ci`; local DB: `scripts/local_db_setup.py` then `scripts/local_db_refresh.py` (`docs/runbooks/local-db.md`); `.env.production` from Key Vault only if live access is needed. Git-ignored files stay on the first machine: `backups/` (UCSF ACC submittal export, alert-rule JSON, Excel samples), `.env.local`, `.env.production`.

### User answers (2026-12-09, asked one by one)
- **#22 sort:** add an **"Only new" toggle** above the table (shows only New / Updated rows). To build.
- **Excel import Q1:** re-import replaces by default **only cells still exactly as the last import left them**; app edits win.
- **Excel import Q2:** when an import brings a column the app lacks: **ask which columns to import, what each is called in the app and its value type, then import the values; flag every cell with an issue for manual correction.** (Not "pick a view": update the plan's mapping step.)
- **Excel import Q3:** fill-only imports: **PM and Admin only**.
- **12-07 audit:** not approved as asked. User: **"There is some resolution needed between Engr and Engineer assigned"**, and **"Engineer assigned" is empty right now** in the app. Next session: find out why it is empty (read-only check, ask first), then design how Engr (Excel / old Text columns) and the "Engineer assigned" Person column are reconciled - through the import's mapping, never by deleting data.
- **View labels:** **any freeform way of writing a label** should work (not only word + number; e.g. "Package A"). Re-plan the tag parser / label rule for free-form values.
- **INC 8:** **widen UCSF's label set to 1-8 and add an INC 8 view** (use the Tags save preview; check moves before confirming).
- **Golden test file** (`tests/golden/view_presets_rfis.json.gz`): **OK to commit**.
- **RFI-access limit:** **fix now** - prove the ACC account through whichever document type is on (identify via the landing kind), keeping the compare-and-set.
- Sign-off of `PENDING_USER_SIGNOFF`: partly done (see the midday section); `presets adopt` on live: not now (keep presets as they are).

### Waiting on the user (one at a time)
- [ ] **(you)** Tick off comments #1-#22 in `docs/feedback/2026-12-08-setup-review.md` (statuses there: built / pending sign-off).
- [ ] **(you)** UCSF review times: Project setup -> Document types: RFIs **5**, Submittals **10** business days (until saved: RFIs 7 calendar, Submittals 21 business).
- [ ] **(you)** #22 follow-up: header sort by New / Updated is gone since 2.2.1 (column hidden; highlight chips still filter). Bring a sort back ("Only new" toggle or a sort on the number column)?
- [ ] **(you)** Review the Excel log import plan (`docs/superpowers/plans/2026-12-08-excel-log-mapping-import.md`; 2026-12-09 answers folded in, migration 29). Open first: Engr vs "Engineer assigned" (empty in the live app); OK for a read-only live check of why?
- [ ] **(you)** Edit views (branch `feat/edit-views`): read `docs/guides/views.md`; sign off `PENDING_USER_SIGNOFF` in `tests/test_conditions_presets.py` (title only / field only / field + title); labels are word + number only ("Package A" isn't read): keep or add letters?; UCSF data carries **INC 8** (Increment field 56, types 26, titles 35) outside the 1-6 tag set: widen?; OK to run `presets adopt` on the live DB (runbook `docs/runbooks/view-presets.md`)?; OK to commit `tests/golden/view_presets_rfis.json.gz` (1.9 MB, built from the local UCSF copy, every word replaced by a fake word, leak scan clean)?
- [ ] **(you)** Known limit in 2.3.0: an ACC account that can't read RFIs can't be identified even with RFIs off. Fix later?

### Shipped as 2.4.0 (PR #43): Edit views simplify ( plan `docs/superpowers/plans/2026-12-08-edit-views-simplify.md`, feedback #8 / #10 / #19)
- [x] Tasks 1-13 code + docs: label rule evaluator / matcher (`conditions/presets.py`), wired through `compile_base` with a one-release shadow (`label_rule_mismatch`), golden equivalence over all 6,615 local RFIs (0 differences), `conditions_cli presets adopt|expand` (local proof: compare identical, no moves), Tags save preview (409 `moves_pending` -> confirm), routes write presets (`rulePreset`, `baseSummary`, `ruleConditions`, `hasLabelField`), sentence + small label form in Edit views, sentence in Table columns, flat custom editor, "label" words, Columns card removed, "How views work" panel + guide, CLAUDE.md + runbook.
- [x] Codex review + one fix round (455d47f: presets store the label field key; preview counts scope changes; fixture script refuses a remote DB; "Edit as custom conditions" needs the label change saved first). Backend fast suite green (5071).
- [x] Claude review (no blocker/major; minor follow-ups in PR #43 body), full Postgres suite (5825 passed), vitest 1837, lint, build; merged, tagged `v2.4.0`, deployed.
- [ ] Later, with the user: finish the example sign-off, then `presets adopt` per project (dry run, snapshots, compare / moves) -> watch the shadow one release -> remove it.

### Later
- [ ] #20 saved filters within views: plan (personal vs shared, conditions, default per person).
- [ ] Clean up merged worktrees under `.claude/worktrees/` on the first machine (local only).

## RESUME HERE (2026-12-08 ~17:15 PT) - user review + alerts

Live: 2.1.2 (excelts, PR #32). Review log (all comments #1-#21, answers, waves):
`docs/feedback/2026-12-08-setup-review.md` (this branch `docs/setup-review`, not pushed; ship it with
the next PR). Agents of the old session may have finished after it ended: check branches/PRs first.

Ship queue (one at a time, user OK'd merging finished work; each: Codex review, PR, CI, merge, tag):
1. PR #33 `fix/setup-page-speed` (2.1.3): NYA-parties picker cached per data generation, Fields load
   20 s. Root cause of the setup page timeouts (#14/#17). Check `gh pr view 33`; finish if not merged.
2. `fix/setup-wording-2` (on top of `fix/setup-wording`; Codex-reviewed, its findings fixed): wave 1
   wording + "Back to CA Log" + "Review rules" badge -> plain text. Version 2.1.4 (bump; add this
   docs branch).
3. `fix/memory-connections` (pushed): alerts fix. Pools part in progress (sync max 5, min sizes,
   max_idle 120); still TODO: cache caps + sizes in `metrics snapshot`, gc + malloc_trim after
   sync/prewarm (Linux only), tests, VERSION, ship. Write-up: `docs/ops/2026-12-08-alerts-memory-connections.md`.
   Azure alert rules already changed (memory >95%/30 min, connections >40, new failed-connections;
   old JSON in `backups/alerts-before-2026-12-08.json`). **Still to do: App Setting
   `MALLOC_ARENA_MAX=2` on `nya-cadocmgr-api` after 20:00 PT (restart; user approved).**
4. `feat/delete-project` (wave 3, soft delete, 2.2.0) BUILT, green (fast suite 4720, PG variants of
   touched files 1251, vitest 1677): migration 28 `projects.deleted_at/deleted_by`, `DELETE
   /api/projects/{pid}` (Admins), hold-to-confirm button, runbook `docs/runbooks/delete-project.md`.
   Not pushed. Next: Codex + Claude review in parallel, one fix round, ship last in the queue
   (rebase on main; VERSION stays 2.2.0 as minor).
Plans ready (build after the above, one at a time; they share setup files):
- Wave 2 setup flow: `docs/setup-flow-plan` -> `docs/superpowers/plans/2026-12-08-setup-flow.md`
  (answers in the review log: business days only, UCSF RFIs 5 / Submittals 10, left rail, ...).
- Edit views simplify (#19): `docs/edit-views-proposal` -> `docs/superpowers/plans/2026-12-08-edit-views-simplify.md`
  (labels not "increment", preset label rules, guide; Q-C fixed priority, Q-D built in).
- Excel log mapping import (#21): agent writing `docs/excel-import-plan` ->
  `docs/superpowers/plans/2026-12-08-excel-log-mapping-import.md` (ask -> map columns/types ->
  preview -> one informed backfill; reorganize UCSF's 12-07 "Engineer assigned" import, never delete).
Waiting on user: UCSF Submittals review time -> 10 in Project setup (stored 21); #20 saved filters
plan questions. UCSF submittal export: `backups/acc-submittal-export-20261208/ucsf-submittals.xlsx`.
Agent tip: CLAUDE.md is very long; brief agents to grep only the sections they need.

## RESUME HERE (2026-12-07 ~19:30 PT)

Live: everything built (PRs #4-#28; migrations up to 27; build `cc2542a`). Submittals **enabled for UCSF**
(user, 2026-12-07 evening); a manual full submittal sync ran from a deployed-`main` worktree (`../cadm-live`,
`ENV_FILE=.env.production PG_ALLOW_REMOTE=1`): run 83, `warning`, 2,970 listed (239 void), 600 file reads
(cap), only 40 detail reads, warnings `nya_company_unknown`, `unnamed_companies:30`). UCSF project id
`b473ef72-b524-429c-bb7e-a657af7433ea`.

Dev machine is now a **Mac**: local DB = Homebrew PostgreSQL 18 on 5432 (`brew services start postgresql@18`),
`.env.local` -> `cadocmgr_dev` (live copy 2026-12-07). Refresh needs PG 18 tools first on PATH:
`PATH="/opt/homebrew/opt/postgresql@18/bin:$PATH" poetry run python scripts/local_db_refresh.py --yes`
(`local_db.pg_bin` only knows Windows paths). Setup prompts for a password with no TTY under `!`:
`echo x | poetry run python scripts/local_db_setup.py --port 5432` (trust auth).

Next, in order:
- [x] #24 NYA editor no longer closed by late grid updates (incl. Tab after names arrive) + flaky grid
  tests. #26 INC 3 log Engr fills from "Engineer assigned". Both live.
- [x] Live: "Engineer assigned" shown on INC 1-6 (audited `view_updated`); private "INC 5 copy" deleted.
- [x] Local ACC disconnected on `cadocmgr_dev` (tokens gone, identity marked disconnected).
- [x] **#53** (PR #28, migration 27 `rfi_derived.open_round_at`): co-reviewer
  RFI NYA already answered this round, still open -> "Open, with others". Round = since "Received by NYA"
  or the last reopen (non-open -> open; openRev1 -> openRev2 is the next workflow step, same round).
  Deploy regroups once at the next sync (`GROUP_RULE_TAG` ":g2"). Proof on the live copy (2026-12-07):
  snapshots before/after **identical**, 0 RFIs move today (the 2 co-reviewer-only RFIs in "With NYA now",
  05323.2 / 05835, have no NYA response yet). Reviews: Codex clean; Claude 1 major fixed (unknown round
  start = not answered, stays with NYA). Merged + deployed 2026-12-07 evening. Known limits (minor, not
  fixed): a reopen that opens and closes between two syncs is missed; the history crawl never regroups
  (the round start / received date only count at the next data change or rule pass); `snapshot_cli gate`
  (closed-RFIs rollout, done) would flag answered co-reviewer RFIs; dashboard `ball_state` also counts
  earlier accounts (align with #55).
- [ ] Check after the deploy (2026-12-08 AM): first sync's rule pass regrouped UCSF (`sync done` log /
  `involvement_hash` ends `:g2`), no "groups updating" left.
- [ ] Tomorrow AM (2026-12-08): tonight's full sync (01-05 PT) changed ~0, no ERROR (C3 done criterion).
- [ ] Tomorrow AM (2026-12-08): production data complete after tonight's submittal full sync. Backlog checked
  read-only 2026-12-07 ~20:15 PT: RFI history unread 0; submittal details read for every item except the 738
  drafts (ignored by design; `detail_complete_at` already set, so no uncapped crawl needed); submittal file
  lists 1,872 of 2,232 read (~360 left, the nightly full sync reads 600). Nothing extra to schedule: the
  server scheduler runs submittal incrementals 06-20 PT and a full 01-05 PT now that Submittals is enabled.
  Re-check: `submittal_crawl.files_read_at` count vs crawl rows; `submittal_sync_state` full `last_success_at`.
- [ ] Submittals next: **(you)** Project setup -> Document types: pick NYA's company/role (fixes
  `nya_company_unknown`; until then only NYA's user counts as a party, so submittals NYA took part in only
  through its company / role are missing); Log formats -> Submittals log on. Then base columns per view,
  `conditions_cli seed-submittal-views`.
- [ ] Windows machine: delete locked leftover folders in `.claude/worktrees/` (`c3-main`, `review-final`,
  `release-next2` and older ones) after a restart.
- [ ] Mac: `local_db.pg_bin` could also search Homebrew `postgresql@<n>` (refresh picked pg_dump 14).
- [ ] Later: ag-grid 36, lucide 1.x, eslint 10 (+22 react-hooks 7.1 refactors), httpx2 (breaks one SSE
  test); npm audit 7 moderate (glob, uuid via existing deps); flaky timing
  `test_member_access_under_3ms_p95` (3.1-3.4 ms solo); flaky `test_activity.py::
  test_activity_crawl_capped_nya_first_then_newest` (fails on `main` too, ~half the runs at 19:00 PT;
  likely time-of-day dependent).

## Needs you
- [ ] **(you)** Submittals switch-on: Project setup -> Document types -> Submittals on; Log formats ->
  Submittals log on. Then (Claude, live, from a deployed-`main` worktree) `conditions_cli
  seed-submittal-views --project <ucsf> --confirm --by <upn>`; header switch shows once the first
  detail crawl is done (`sync_submittals --backfill-detail` with OK to finish sooner). Base columns
  per view: later.
- [ ] **(you)** #55: name NYA's earlier ACC account(s); then build "their answers count as NYA's"
  (dashboard + "Responded by NYA").
- [ ] **(you)** IT: Graph `User.Read.All` for the API's managed identity (`docs/runbooks/firm-directory.md`
  section 4); then, with your OK, App Setting `FIRM_DIRECTORY_SOURCE=graph`. Until then: CSV upload.
- [ ] **(you)** After the people deploy: Admin -> People "Upload users file" -> prune once -> "Initials
  needed" / "Possible duplicates"; UCSF `people_cli reserve-from-audit` + `import` (dry run, then
  `--confirm`; NR, JP inactive); "Convert to Person column" for Text "Engr". Runbook sections 8-9.
- [ ] **(you)** Browser check: NYA columns, cell locks across two browsers, dashboard, admin portal.
- [ ] **(you)** Try the setup page "Fields" section (rename/hide/import preview).
- [ ] **(you)** 40 INC 3 log numbers not in ACC + ~57 older closed RFIs in the app but not in the log
  (`../_scratch/reverse.txt`).
- [ ] **(you)** Save the live SharePoint log to `backups/nya-logs/` (Graph download blocked for the CLI).
- [ ] **(you) Security:** rotate the shared ACC password in the log's "Read Me - RFIs" sheet; move it
  to a vault.
- [ ] **(you)** Delete Upstash (v1 Redis); remove the Render callback from the APS app.
- [ ] **(you)** Catalog name "NMA Issued" vs export "NMA Issued At Risk": which one.
- [ ] **(you)** Archive a log: freeze ACC data too, or live ACC + frozen NYA columns (proposed)?
- [ ] **(you)** Add `C:\Users\abindal\NodeJS` to PATH for the Codex setup check.

## Open questions (defaults stand until answered)
Paused at #55. Plans: AP admin portal, RD response dashboard, PD people directory, CL cell lock.
- 46a Portal PM column: the directory's active PMs. AP Q13.
- 54 Stamp RFIs a received-rule change moves into "With NYA now"? **Default:** no. RD Q8.
- 56 Waiting-since for RFIs NYA had at the first sync counts from the received date? **Default:** yes. RD Q11.
- 56a Due day = ACC `dueDate` as its UTC calendar day? **Default:** yes (`nya_ball.due_day`). RD Q12.
- 56b "Waiting since estimated" only for RFIs received > 14 h before the sync that first stored them?
  **Default:** yes. RD Q13.
- 57-63 People (built on the defaults): Mark inactive ships with the directory; Person columns project
  scope only; export "Name (XX)", no inactive marker; "Left NYA" blocks env Admins / Principals too and
  former people assignable via "Show inactive / former" (audited); erasure = anonymise in place; initials
  reserved forever; Text -> Person conversion writes inactive matches (audited). PD Q1-Q8.
- 64b Graph via managed identity; daily refresh 05:00 PT. **Default:** yes (built). PD Q13-Q20.
- 65-73 Cell locks (built on the defaults): 30 s pause saves and closes (also Notes); take over =
  Admins, PMs, assigned Principals; viewers see "X is editing"; unlocked saves accepted when nobody
  holds the cell; no live push for Accept/Reject or view changes; 1.5 s amber ring; no live typing;
  live values filtered by view columns. CL Q1-Q9.
- 74 Azure live-update checks after deploy (`http20Enabled`, 5-min `curl -N` stream, restart with a
  stream attached, `pg_stat_activity`)? **Default:** not run. `docs/runbooks/live-updates.md`.

## Goal 1 — the app becomes NYA's log
NYA workflow today: app collects RFIs -> copied into Excel logs -> team adds its own columns ->
response written, reviewed, uploaded to ACC. Goal: no copy step.
- [x] INC 3 log Excel export; NYA internal columns; Person "Engr" (team, lead first); people
  active/inactive (firm + per project); cell locks + live updates. All live 2026-12-07.
- [ ] **Excel-log import**: never a live link to Excel; one log at a time, **re-runnable during the
  migration** (the team keeps working in Excel for a while): each run previews the changes (new rows,
  changed cells); a cell changed in the app since the last import is never overwritten (listed as a
  conflict); untouched cells take the newer Excel value; the same file twice changes nothing; an
  explicit "log done" ends the imports. UCSF "Engr" -> project Person column "Engineer assigned"
  (initials -> people). **(you)** list UCSF's NYA columns first (answer 27).
- [x] "Engineer assigned" (project Person column, one team per RFI across views) on INC 1-6; the INC 3
  log export maps Engr to it (only on views that show it).
- [ ] NYA review status (drafting -> in review -> uploaded).
- [ ] **Archive a log**: leaves the main picker, read-only, exportable, PM/Admin un-archive, audited;
  RFI list frozen (a new match shows PM/Admin a notice).
- [ ] **Save RFIs to NYA's Azure storage** (design talk first): server-side upload, SAS keys in Key
  Vault; container layout per project + increment, naming, overwrite, who may trigger it.

## Goal 2 — more projects and sources
- [ ] Second (non-UCSF) project pilot: a PM and a project.
- [ ] Multi-source intake: Procore, contractor email/PDF, Excel logs (own plan per source).
- [ ] > 6 increments with the Increment field: needs a new engine operator (user: not now).

## Goal 3 — Submittals
- [x] Submittals view + one row per revision (migration 26) + live probe (#19). Live, switched off.
- [ ] Task 14 switch-on after the base columns (Needs you). Runbook `docs/runbooks/submittals-per-revision.md`.

## Backlog
- [ ] In-app RFI assignment suggestions (`backend/test_assignment.py` prototype, untracked; RFI numbers
  lose leading zeros from Excel; delete only if not functional)
- [ ] One row per answer round (today one row per RFI, NYA values shared across rounds)
- [ ] Notices to engineers; C-not-B report; ACD / NMA log
- [ ] Write and check answers in the app, send to ACC (needs ACC write access)
- [ ] UI polish: one Refresh button + admin menu, denser rows, saved-search chip, continuous scroll
- [ ] Region-aware ACC URLs (US only today)
- [ ] Dashboard detail rows: per-RFI codes for earlyResponse / waitingSinceEstimated / earlierAccount
  and `receivedReasonCode` ("Show all" falls back to the first 50 with a note)
- [ ] Ops panels: route for recent browser errors
- [ ] Backend: reconcile may store a new detail before the open refresh compares rows (older race);
  env reads not in Settings; detail-only fields (previousStatus, draftResponses, workflowType)
  missing/stale on some RFIs (unused)
- [ ] Refactors when touched: D2 backfill loops, D4 view caches, D6/H8 MainPage

## Housekeeping
- [ ] Leftover unregistered folders in `.claude/worktrees/` (locked at prune time): delete when nothing
  holds them open. `wt/task4` (`../cadm-wt/task4`) is another session's: leave.
