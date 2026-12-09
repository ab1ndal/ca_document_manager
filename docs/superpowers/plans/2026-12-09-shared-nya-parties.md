Status: plan, not started. Build starts after `perf/submittal-sync-speed` merges (it changes
`backend/sync_submittals.py` listing / paging; this plan keeps that file untouched, see Tasks).

# Shared NYA parties for RFIs and submittals ("What counts as NYA")

Date: 2026-12-09. Source: user, 2026-12-09: "There is a company group for NYA with 17 members. I need
to expose RFIs and submittals assigned to any of them. For this project it will most likely be
assigned to NYA company as a group or to NYA Team." Approved the same day: **one** project setting
"What counts as NYA", shared by RFIs and submittals: NYA's company + roles + the company's people
(filled in automatically), applied only after a preview (counts + examples of the items that would
newly count), then confirm.

## Goal

An RFI or submittal counts as NYA's (the sticky NYA mark, "Received by NYA", "With NYA now") when
any of these is an assignee / co-reviewer (RFIs) or ball in court / manager / started reviewer
(submittals, per revision as today):

1. the connected ACC account (today's only RFI rule; for UCSF it is the shared login "NYA Team");
2. a company or role picked in setup (UCSF: the company "NYA");
3. a person of a picked company (auto-filled, kept current, see Members), or a person added by hand.

**Ever, not only now** (user, 2026-12-09: "We are counting anything that may have been in our scope
at any point"): an item counts when any NYA party was **ever** in one of those slots, not only
today. See D6.

Out of scope: writing to ACC; reading ACC Admin (see "Later: full member lists"); changing the
increment rules, scope, groups' rule or the INC 3 log.

## Today (verified in code and the local copy of UCSF, 2026-12-09)

- **RFIs**: the received rule (`app_config` `received:rfi`, default `conditions/history.py`
  `DEFAULT_RECEIVED`) = `assignedTo` or `coReviewers` in `[{"ref": "connection"}]`. People values are
  `{"ref": "connection"}` or `{"person": id}` (`conditions/model.py` `_valid_value`). The engine
  matches ids untyped (`fields.person_ids`: `id` / `oxygenId` / `autodeskId`), and history leaves
  use `activity._mentions` (id equality in dicts, **substring** in plain text). Saved through
  `PUT /settings/received` (`app_conditions.py`, under the RFI sync lock) or `conditions_cli rules
  switch` (backup, re-derive, regroup). `rederive_received` has no dry run. The sticky mark
  `rfi_derived.nya_first_seen_at` is never cleared. `rfi_rules.answered_as_reviewer` and
  `respondedByNyaAt` look at responses by the connected account only.
- **RFI payloads carry typed parties**: `assignedTo` / `coReviewers` entries are `{id, type}` with
  `type` `user` | `company` | `role`. UCSF: `coReviewers` list 8 distinct companies (numeric ids,
  e.g. NYA = `273700666`); stored activity entries carry `{id, name, type: company|role}` with names
  (NYA, HBW, HDR, roles "IOR RFIs", "Inspector", "RFI & Submittal Distribution", ...).
- **Submittals**: `submittal_rules.matches(party, nya)` = `(kind, id) in nya`; `nya` =
  `submittal_parties.stored_nya_parties` = the account's parties (`item_kind_state.account_parties`,
  UCSF: only the user "NYA Team") ∪ setup picks (`app_config` `nya_parties:submittal`, routes
  `GET|PUT /settings/nya-parties` + `/preview`, picker `party_options`, UI "NYA's company or role" in
  `DocumentTypesSection.jsx`). Members of a company are not followed. Removing a pick **undoes**
  marks only that pick made (`removed_setup`, `nya_seen_by` keys `setup:<kind>:<id>`).
- **Same id spaces**: submittal user ids = RFI people ids (Autodesk / oxygen ids; 94 % of stored
  submittal user parties are in `people`); company / role ids = ACC member-group ids in both (7 of
  the 8 RFI co-reviewer companies appear in submittal parties). Submittal party names are blank in
  UCSF's stored payloads and `submittal_lookups.company_names` / `role_names` are empty, so the RFI
  activity log is today's only source of company / role names.
- **Company of a person**: `people.company` (RFI activity `companyName`, source `activity`; the
  Submittals export import fills missing ones, `fill_people_companies`; a known company is never
  overwritten). UCSF: 16 people with company "NYA" (incl. "NYA Team").
- **ACC can't list members** (live probe 2026-12-09, connected non-admin account): Admin
  `projects/{p}/users`, `users/{uid}` and BIM 360 `projects/{p}/users` answer 403; Submittals v2 has
  no users / companies / roles endpoints (404); `project/v1/hubs` returns 0 hubs. So membership can
  only come from people we have seen (RFI activity, Submittals export) plus manual picks.
- **UCSF sizes (local copy)**: RFIs with the NYA company as co-reviewer now: 4 (all marked already);
  RFIs naming a stored NYA person now: 127 (1 not marked); submittals listing the NYA company: 7 (3
  not marked); 4,129 RFIs mention the NYA company somewhere in their stored activity, so the
  history half of the RFI rule can add many marks: the preview decides, not this estimate.

## Design (recommended)

### D1. One settings doc, referenced by both kinds (`{"ref": "nya"}`)

`app_config` key `nya_parties` (project-wide, no kind suffix), versioned like the other settings docs:

```json
{"v": 1,
 "picks": [{"kind": "company", "id": "273700666", "members": true}],
 "people": {"added": ["<user id>"], "removed": [{"id": "<user id>", "at": "2026-12-20"}]},
 "names": {"company:273700666": "NYA"},
 "confirmedHash": "<previewHash of the last confirm>"}
```

- `picks`: companies, roles and users (`kind` `company|role|user`); `members` (companies only,
  default true) = "Include its people".
- `people.added` = people added by hand; `people.removed` = people taken out (by hand, or the
  company no longer theirs), with the day: they stop counting **after** that day (see Members).
- `names`: the shown name of each pick at save time (falls back when no lookup names it later).
- The connected account always counts (never stored, never removable), as today.

A pure resolver `backend/nya_parties.py` turns doc + stored people into a `NyaSet`: typed parties
`(kind, id)`, each user with an optional `until` day. Both kinds read only through it:

- **RFIs**: a new people value `{"ref": "nya"}` (model `_valid_value`, engine, plain-language text
  "NYA (company, roles and people)"). It resolves to the `NyaSet`, matched **typed**: an entry
  `{id, type}` matches a user pick only when `type` is `user` or missing, a company / role pick only
  with that `type` (no untyped numeric-id collisions; history leaves never substring-match company /
  role ids). `{"ref": "connection"}` keeps working (stored rules, Try it). `DEFAULT_RECEIVED` and
  the starter rules switch to `{"ref": "nya"}`; an existing project's stored rule is switched only
  by the confirm (D3) or `conditions_cli rules switch`, never silently.
- **Submittals**: `submittal_parties.stored_nya_parties` = account parties ∪ `NyaSet` (instead of
  `nya_parties:submittal`); while `nya_parties` is absent it still reads the old key (expand only;
  the old key stays, unread, after the first confirm, which copies its picks in).
- The resolved set's hash joins both involvement hashes (RFI: `projects.involvement_hash` = received
  hash + `GROUP_RULE_TAG` + `nya_parties` hash; submittals: `party_hash` over the resolved set as
  today), so any change regroups / re-derives once at the next rule pass, as rule changes do today.

Alternatives (not chosen): (a) copy the party list into the RFI rule's values and the submittal
key on every change (two copies drift; members change without a save); (b) a kind-suffixed doc per
kind (the user asked for one setting); (c) store members in a new table (no need: members are
derived on read, the doc keeps only the exceptions).

### D2. Members: auto-filled from what we have seen, kept current, never followed backwards

- **Who**: for each company pick with "Include its people": every stored person whose
  `people.company` folds (`norm_label`) to the company's name, plus `people.added`, minus people
  in `people.removed` (from their day on). The company's name comes from the RFI activity names
  (D4) or the doc's `names`.
- **New members** (a person first seen later, e.g. the 17th, who appears in an RFI activity entry
  with company NYA): count automatically at the next rule pass; the sync's rule pass writes one
  audit row `nya_member_found` (person id, how found) and setup lists them under "Found since your
  last review" until a PM opens the section. No preview needed: the PM approved the company and
  its people as a rule, not a fixed list (see open question 1).
- **A member who leaves**: "Take out" in setup (or the person's stored company changing away from
  the picked company) adds them to `people.removed` with today's day. From then on their **new**
  assignments do not count; RFI history entries **before** that day still count (they were NYA
  then); marks already made stay (RFI marks are never cleared; submittal marks they made are kept
  too: leaving is not a mistake, so no `removed_setup` undo for members).
- **Removing a pick** (a company / role / user picked by mistake): RFIs keep their marks (as
  today); submittals keep today's undo of marks only that pick made (the preview says how many).
- **What we can't see**: the setup and the preview always say "ACC doesn't let this app read a
  company's full member list. People are added here once they show up in an RFI or submittal, or
  in an imported Submittals export. Add anyone missing by hand." Suggestions (never applied
  without a click): stored ACC people whose name matches an active person on the NYA list
  (`firm_people`), and people of a company whose name contains the firm's name.

### D3. Preview, confirm, audit

- `POST /api/projects/{pid}/settings/nya-parties/preview` (`edit_settings`; writes nothing; runs off
  the event loop, 30 s budget, `202 {preparing}` not needed: it is one bounded DB pass) with the
  proposed doc (picks, members switches, added / removed people) answers:
  - the resolved list: picks with names, people with how they were found ("Company in ACC: NYA",
    "Added by hand", "Taken out on 20 Dec"), the "can't see everyone" line, suggestions;
  - per kind (`rfi`, `submittal`): `newlyMarked` (split `now` / `history`, see D6), `enterWithNyaNow`, `leaveWithNyaNow`,
    `receivedChanged` (RFIs whose "Received by NYA" moves earlier / later), submittals
    `unmarked` (pick removals only), each with up to 10 examples (number + title or the submittal
    label "03 30 00-12 rev 2"; names only, never ids); RFI numbers come from a **dry-run**
    re-derivation over stored activity (new: `rederive_received(..., dry_run=True)` computes
    without writing), submittals from today's `apply_submittal_rules(dry_run=True)`;
  - `previewHash` = sha256 over the resolved `NyaSet` + both kinds' changed id lists + the doc's
    current `version` (like `person_convert.values_hash`).
- `PUT /settings/nya-parties` with `{version, doc, previewHash}`: recomputes the preview under the
  locks; a different hash -> 409 `preview_stale` (the UI re-previews), a different version -> 409
  `stale_settings`. Then, in order: the RFI sync lock, then the submittal sync lock (each waits
  `SETTINGS_LOCK_WAIT`, busy -> 409 `sync_running`, nothing written); write the doc; on the first
  confirm also switch the stored RFI received rule's `{"ref": "connection"}` people leaves to
  `{"ref": "nya"}` (other leaves kept; a rule without such a leaf is left alone and the preview
  says "Your received-by rule doesn't use NYA's people; RFIs won't change"); `apply_rules` for both
  kinds; audit `nya_parties_updated` (before / after docs, names, both kinds' counts; ids only in
  the detail, as today).
- The old `GET|PUT /settings/nya-parties?kind=submittal` keep answering (same shape, mapped to the
  shared doc) until the frontend is switched in the same release; then `kind` is ignored.
- CLI for the live rollout: `conditions_cli nya-parties --project <id> save --out <file>` /
  `preview --from <file>` (prints counts + examples, exit 0) / `apply --from <file> [--confirm]
  [--by <upn>] [--backup <file>]` (the route's path under the same locks; backs up the current
  doc + received rule to `backups/nya-parties-<id>-<UTC stamp>.json`; rollback = `apply --from
  <backup> --confirm`, marks stay).

### D4. Names for companies and roles

A pure harvest `history_names.party_names(entries)` collects `{id, name, type: company|role}` from
activity entries. The sync's activity crawl stores them in `submittal_lookups.company_names` /
`role_names` with source `history` (ranked below `export`, above `learned`, so
`sync_submittals.build_party_names` reads them without change) and a one-off
`catalog_cli party-names --project <id> [--dry-run]` fills them from every stored activity log. The
picker (`party_options`) then lists RFI companies / roles too (RFI `assignedTo` / `coReviewers`
parties added to the options source), named; an unnamed pick shows "Unnamed company" as today.

### D5. Answers by NYA people

`answered_as_reviewer` (the #53 rule) and `respondedByNyaAt` use "a response by anyone in the
`NyaSet` users" instead of the connected account only. Only projects with picks change (the set is
the connection alone otherwise), and the preview's `leaveWithNyaNow` includes these moves (see
open question 2).

### D6. Counted if NYA was ever a party: backfill from all stored evidence

- **RFIs**: the received rule is already "first true in history" over the stored activity log
  (`assignedTo` / `coReviewers` changes and snapshots), so with `{"ref": "nya"}` the confirm's
  `apply_rules` re-derives every RFI's received date over its whole log and marks every RFI where
  any NYA party was ever an assignee / co-reviewer (a member counts for entries up to their
  `until` day). RFIs whose log is unread / stale are marked once the history crawl reads them
  (today's path); the preview counts them as "history not read yet: N".
- **Submittals**: the rule pass marks a submittal revision row when an NYA party is the stored
  ball in court / manager of that revision, or held a started review task in **any** stored
  revision (`submittal_rules.took_part` over all `revisions[].steps[].tasks`), using the stored
  `submittal_derived.parties` / `revisions` only (DB, never ACC).
- **Limit, said plainly** (in the preview and the runbook): ACC has no submittal activity API
  (read-only probe 2026-12-09), so a ball-in-court holder or manager from before our first
  submittal sync that left no review task can't be recovered; such submittals count only if NYA
  shows up again. RFIs have no such gap beyond logs not read yet.
- **Preview split**: per kind, newly counted items split by evidence: "now" (a current slot),
  "history" (RFIs: an earlier activity entry; submittals: an earlier revision's task or stored
  ball / manager), with examples for each; RFIs with unread history counted separately.
- Marks stay permanent, as everywhere.

## UI (Project setup)

The section "NYA's company or role" (today under Document types -> Submittals) becomes its own
section **"What counts as NYA"** near the top of setup (PM / Admin), shown when the project has RFIs
or submittals:

- One line: "RFIs and submittals count as NYA's when any of these is assigned, a co-reviewer, ball
  in court, manager or reviewer."
- "This project's ACC login: NYA Team (always counts)".
- "Companies and roles" (picker: names, "seen on 12 RFIs, 3 submittals"); per company a switch
  "Include its people" (on).
- "People" list: name, "From ACC: company NYA" / "Added by hand"; row actions "Take out" / "Add
  back"; "Add a person..." (stored ACC people, by name); "Found since your last review" chip; the
  "ACC doesn't let this app read a company's full member list..." note; suggestions with "Add".
- "Review changes" opens the preview sheet: per kind "Will start counting as NYA's: 23 RFIs, 3
  submittals", "Will show in With NYA now: 2 RFIs", "Received by NYA changes on 5 RFIs", examples
  (open in a new tab), and in bold: "RFIs and submittals that start counting as NYA's stay listed
  even if you change this later." Button "Apply" (disabled until the preview loaded), toast after.
- Words: no ids, no "party", no "mark"; Submittals section keeps a link "What counts as NYA" to the
  new section. Frontend work uses the impeccable + taste skills.

## Tasks (files, tests)

Order: 1 and 2 in parallel (no shared files); 3 (all hot files, one agent) after 1; 4-6 after 3;
7 last. `backend/sync_submittals.py`: no change planned (party names flow through
`submittal_parties` / `submittal_lookups`); if a task finds it must touch it, it waits for
`perf/submittal-sync-speed` and keeps the change to the `stored_nya_parties` call site.

1. **Resolver + typed matching** (`backend/nya_parties.py` new, `backend/conditions/model.py`,
   `engine.py`, `history.py`, `backend/activity.py` (typed match helper), `backend/submittal_parties.py`).
   Doc validation (max 50 picks, 200 people, ids non-empty strings), `resolve(doc, people, names,
   connection_id) -> NyaSet`, `hash`, `{"ref": "nya"}` in model / engine / plain text, typed
   matching for company / role ids, `until` days in history evaluation (an entry after a person's
   `until` does not match them). Tests: `tests/test_nya_parties.py` (resolve: company fold,
   added / removed, until, connection always in, bad docs), `tests/test_conditions_engine.py` /
   `test_conditions_history.py` (typed match, a 9-digit company id inside a user id or text never
   matches, before / after `until`), `tests/test_submittal_parties.py` (old key fallback, shared
   doc wins).
2. **Party names from history** (`backend/history_names.py`, `backend/catalog_cli.py`): pure harvest +
   CLI `party-names` (writes through the store method of task 3; until then `--dry-run` only).
   Tests: `tests/test_history_names.py`, `tests/test_catalog_cli.py`.
3. **Store + sync (hot files, one agent, one sequence)** (`backend/store.py`, `backend/pg_store.py`,
   `tests/fakes.py`, `tests/test_store_contract.py`, `backend/sync.py`,
   `backend/conditions/project.py`): `set_party_names(project_id, kind, {id: name}, source)` into
   `submittal_lookups` (rank: payload > admin > export > history > learned); the activity crawl
   calls it; `people_with_company(project_id)` (bulk read, `user_id -> company`); involvement hash
   includes the `NyaSet` hash; `rederive_received(..., dry_run=True)` returning changed ids (no
   writes); `nya_member_found` audit when the rule pass resolves a member not in the doc's last
   confirmed set (stored as `knownMembers` in the doc, written by the rule pass under the lock).
   No migration (an `app_config` doc + existing tables); if one becomes necessary it is **30** (29 is
   reserved by the Excel log import plan) and the migration-list asserts change in the same commit.
   Tests: contract tests for both new store methods (fake + Postgres), `tests/test_sync.py` (names
   stored from activity, no write when unchanged), `tests/test_conditions_project.py` (hash moves on
   a new member, dry run writes nothing, marks never cleared on a member's departure).
4. **Answers by NYA people** (`backend/rfi_rules.py`, `backend/views.py`, `backend/dashboard_metrics.py`
   if it calls the same rule): D5. Tests: `tests/test_rfi_rules.py` (#53 with a member's response),
   golden view tests unchanged for a project without picks.
5. **Routes + CLI** (`backend/app_conditions.py`, `backend/conditions_cli.py`): D3 preview / confirm /
   audit, old `?kind=submittal` shape mapped, `conditions_cli nya-parties`. Tests:
   `tests/test_app_conditions_nya_parties.py` (preview writes nothing, hash mismatch 409, lock busy
   409 nothing written, first confirm switches the received rule's connection leaves only, audit
   detail, Staff 403), `tests/test_conditions_cli.py` (save / preview / apply / backup / rollback).
6. **Frontend** (`frontend/src/components/setup/NyaPartiesSection.jsx` new, `NyaPartiesPreviewSheet.jsx`
   new, `DocumentTypesSection.jsx` (remove the picker, link), `ProjectSetupPage.jsx`,
   `frontend/src/lib/setup.js` (words, error codes `preview_stale`, `sync_running`), `lib/api.js`).
   Tests: render tests for both components (no ids in the DOM, Apply disabled before a preview,
   stale preview re-runs), `documentTypesSection.render.test.jsx` updated.
7. **Docs**: `CLAUDE.md` (Groups and the NYA mark, Submittals, CLIs), runbook
   `docs/runbooks/nya-parties.md` (rollout below), `docs/TODO.md`. `backend/VERSION` minor bump in
   the release PR.

Review tier: feature (one Codex + one Claude review on the complete branch). Postgres variants:
`test_store_contract.py`, `test_sync.py`, `test_conditions_project.py`, the new route tests.

## Rollout (UCSF `b473ef72-b524-429c-bb7e-a657af7433ea`)

1. Local first: `local_db_refresh.py`, then on `cadocmgr_dev`: `snapshot_cli take` (before),
   `conditions_cli nya-parties preview --from ucsf-nya.json` (company NYA with its people), check the
   examples by hand with the user, `apply --confirm`, `snapshot_cli take` (after), `snapshot_cli
   moves before after --allow review->items` (moves only into listings; no RFI leaves a group except
   the D5 answered ones, each listed by number) and the All-group difference = the preview's
   `newlyMarked` exactly.
2. Live (deploy merged; with the user's OK for the write): `ENV_FILE=.env.production
   PG_ALLOW_REMOTE=1` from a worktree of the deployed `main`: `snapshot_cli take`, `conditions_cli
   nya-parties save --out backups/...` (backup), `preview` (counts must match the local run within the
   items changed since the refresh), then the PM applies it **in the app** (preview -> Apply) or the
   CLI `apply --confirm`; `snapshot_cli take` + `moves`; spot-check 5 newly listed RFIs and the 3
   submittals in ACC.
3. Marks are permanent: a wrong confirm can't be undone for RFIs (rollback restores the rule and
   the groups, not the marks). That is why the local dry run and the preview come first.
4. After a week: check `nya_member_found` audit rows and the "Found since your last review" list.

## Later: full member lists

A full company member list needs the ACC Admin API: either the owner's ACC account admin authorises
our APS client for account-level reads, or an ACC project admin account connects the project. Then a
`members_source: acc_admin` reader fills `people` with companies (the resolver needs no change). Not
in this plan.

## Risks

- **Mass marks from history**: 4,129 UCSF RFIs mention the NYA company in their activity; if many
  had it as a co-reviewer at some point, the first confirm marks them permanently. Mitigation: the
  preview's numbers + examples, the local dry run, the user's OK on the count before the live apply.
- **Wrong company of a person** (ACC `companyName` stale or a shared login): a wrong member marks
  items permanently. Mitigation: "Take out" stops future marks; audit `nya_member_found`; the
  preview lists each person and how they were found.
- **Untyped id collisions**: numeric company ids inside longer ids or text. Mitigation: typed
  matching (task 1), tested.
- **Lock order**: confirm takes the RFI lock, then the submittal lock; every other path takes one
  lock only, so no deadlock; a busy lock answers 409 and writes nothing.
- **Rebuild cost**: a member change re-derives every RFI's received date from stored history (DB
  only, one pass, ~6k RFIs for UCSF) at the next rule pass; members change rarely.
- **Concurrent branch**: `perf/submittal-sync-speed` owns `sync_submittals.py`; this plan does not
  edit it.

## Phase 2: shared scope + base views (after this plan ships)

Source: user, 2026-12-09: "RFI and Submittals usually have same filters applied to them to find
which ones fall into our scope and how to sort them into base views." Built only after the NYA
parties phase is live; it gets its own detailed plan before any build (this section sets the
direction).

**Today (per kind)**: RFI scope = `projects.scope` `{"rfi": cond}` (UCSF: empty, every RFI);
submittal scope = settings doc `scope:submittal` (record-only fields, `SCOPE_RECORD_ONLY`; UCSF:
none saved = every item). Tag sets per kind (`tag_sets:rfi`, UCSF "Increment" INC 1-6 with
misspellings; `tag_sets:submittal`: none). Views are per kind (`views.item_kind`; UCSF: 6 RFI views
INC 1-6, 1 submittal view "All submittals"); the increment views' base rules come from the
starter / `POST /views/increment-rules` over RFI fields (type, the "Increment" field found by name,
title tags).

**Direction**: one project definition "What's in scope and how items sort into base views",
written once in **roles**, mapped per kind to fields:

| Role | RFIs | Submittals |
| --- | --- | --- |
| Title (tags) | title | title |
| Phase field (e.g. Increment) | custom field by name | custom field by name |
| Type | RFI type | submittal type |
| Section / package | - (or a custom field) | spec section, package |
| Any custom field | by name | by name |

- Shared: the scope condition and the base-view rules written over roles, the tag sets (one
  "Increment" set for both kinds), the base-view list (INC 1-6 exist once and show an RFI and a
  Submittals table, or a pair of views per name, decided in the Phase 2 plan).
- Per kind: the field mapping (a role may map to nothing for a kind: that kind's leaf is then
  "not used", never "false"), statuses and groups, columns, review time, NYA parties already shared
  (this plan), and an override per kind when a project really differs (default: no override).
- Engine: a role leaf compiles to the kind's field through the mapping (`conditions/fields.py`
  accessors per kind; the submittal scope stays record-only), so stored view rules keep working
  and the existing per-kind keys stay readable (expand only).
- Migration of UCSF: build the shared definition from today's RFI rules (scope empty, tag set
  "Increment", INC 1-6 base rules); map the submittal side (title tags, the submittal "Increment"
  field if it has one, spec section / package); a preview per kind (items in scope, per base view
  included / needs review / rejected counts and examples, items that move), then confirm.
- Proof: `snapshot_cli take` before / after for both kinds, `snapshot_cli moves` per kind: RFIs
  must show **no move** (the shared definition reproduces today's RFI rules exactly; golden tests),
  submittal moves are the intended ones, listed and approved in the preview.
- Same hot-file rule: the store / sync changes in one task sequence; `sync_submittals.py` only
  after `perf/submittal-sync-speed` has merged.

## Open questions (for the user)

1. New people found at NYA's company later: count automatically (recommended, audited and listed
   in setup) or wait until a PM approves each one?
2. Should a response by any NYA person (not only the NYA Team login) count as NYA's answer for
   "Open, with others" and "Responded by NYA" (recommended)?
3. Is "NYA Team" only the shared ACC login (it is the connected user in UCSF's data, not a role),
   or is there also an ACC role of that name we should look for?
4. Phase 2: should INC 1-6 be one view each showing both RFIs and submittals, or a pair of views
   (RFI + Submittals) sharing one rule?
