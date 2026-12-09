# Reopened RFIs as Their Own Rows (review rounds) - change plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

Date: 2026-12-09. Status: plan only (docs), nothing built.
Code read on: `origin/main` at `2446b87` (v2.7.x: migrations 1-28; #53 `open_round_at` = migration 27; project delete = 28; Engr backfill CLI merged in #55). The `--merge-rounds` / `--alias` work on `fix/engr-rounds-alias` (2.7.2, not merged at the time of writing) is assumed merged before Task 9. Line numbers are not quoted: re-read the named functions at build time.
Precedent: `docs/superpowers/plans/2026-12-06-submittals-per-revision.md` + `docs/runbooks/submittals-per-revision.md` + `backend/submittal_revisions.py`. Its Global Constraints (hot files, row-key helpers only, golden RFI routes, no ids in the UI, loud failures) bind here too unless this plan says otherwise.

**Goal:** an RFI that ACC reopened after NYA answered it is listed as **one row per review round**, the way NYA's Excel log (INC 3 log, sheet `RFIs`) has one row per round. Each round row has its own Received / Returned (Responded by NYA) dates, its own NYA response, its own due dates, its own group and its own NYA values (above all its own **Engineer assigned** team). The detail panel still shows the whole RFI (all responses, the whole activity log), opened on that row's round. An RFI with one round looks and behaves exactly as today (byte-identical routes).

**User decision (2026-12-09, binding):** "Let's give reopened RFIs their own rows with their own team."

Example (generic, the user's own): RFI 4487.1, round 1 received 8/24, returned 8/26, Engr AG, AM, AZ, response "NMA required"; ACC reopened it 9/8 "to state no NMA required", round 2 returned 9/8, Engr AG, VK. The round 1 response stays valid; round 2's is additive. Today the app shows one row (round 1's dates, the latest response and team in the INC 3 export with a "NYA answered this RFI 2 times" note) and "With NYA now" returns on reopen until NYA answers again (#53).

---

## Global Constraints

- **Migration: one new, expand-only migration** (the next free number at build time; 29 as of writing): a new table `rfi_rounds` plus indexes only, `SET LOCAL lock_timeout = '5s';` first, no `REFERENCES`, no edit of 1-28. `tests/test_migrations_lint.py` passes; every migration-list assert in `tests/test_store_contract.py` (`list(range(1, N))`) is updated in the same commit (CLAUDE.md rule 1).
- **The per-RFI shape stays.** `rfi_derived.received_at_v2 / nya_first_seen_at / view_group / open_round_at / became_candidate_at` keep being written with today's meaning (the RFI as a whole; `view_group` = the current round's group). Crawl ordering, coverage, `/api/health`, find-by-number and the sync's own bookkeeping keep reading them. Only the table-row paths (listing, grouping, counts, decisions, NYA values, exports, dashboard per-round facts) read rounds.
- **Row key: round 1 keeps the bare RFI id.** This is the one deliberate difference from submittals. RFIs are live: decisions (`view_decisions.rfi_id`), NYA values (`internal_values.item_id`), cell locks and live events are keyed by the bare RFI id today, and must keep matching without a data migration. So `rfi_rounds.row_key(rfi_id, 1) == rfi_id` and `row_key(rfi_id, n) == f"{rfi_id}~{n}"` for n >= 2. Only `backend/rfi_rounds.py` builds or reads it (`row_key`, `parse_row_key`); tests build keys with `row_key()`, never literals. ACC RFI ids are UUIDs (no `~`); the sync still refuses an id containing `~` (run warning `bad_source_id`, RFI skipped), as the submittal sync does.
- **Single-round RFIs are byte-identical.** `tests/golden/rfi_routes.json` stays unchanged after every task (an RFI with one round has exactly today's row: same id, same keys, no new key with a value). New row keys (`round`, `_blank`, `roundCount`) are added only to rows of RFIs with two or more rounds, and only where the golden fixture has none. Task 8 adds a multi-round fixture to a **new** golden file instead of editing the old one.
- **Hot files** (`backend/pg_store.py`, `backend/store.py`, `backend/db.py`, `backend/sync.py`, `tests/fakes.py`, `tests/test_store_contract.py`) are edited by Task 2 (writes) and Task 4 (reads + views), strictly one after the other, with Task 3 (no hot file) between them. No parallel agent touches them.
- **Kill switch** `RFI_ROUNDS` (default `1` after the rollout; `0` = today's one row per RFI). Off = the view, export, dashboard and tally paths read the per-RFI shape exactly as today; the sync keeps writing `rfi_rounds` (cheap, keeps the table current so switching on needs no backfill). Rows keyed `~n` (n >= 2) are then simply not listed: their decisions / values stay stored and come back when switched on. The setting is an App Setting + restart (no deploy), like `LIVE_UPDATES`. It is in the admin `settings` allow-list.
- **No ids in the UI.** A later round row reads "4487.1 (reopened)" for round 2 and "4487.1 (reopened 2)" for round 3 (proposal, Question 4); never the row key. Every place the UI names a row uses `numberLabel(row, ui)` (`lib/itemKinds.js`), extended for RFI rounds.
- **Loud failures.** Rounds that can't be told apart (history unread / private / old format) are counted and shown as a coverage notice, never silently merged; a round count that would go down is refused and logged (rounds never renumber).
- **Every task commits on a green fast suite** (`pytest -n auto`); per change the Postgres variants of the touched test files (local DB, no `-n`); the full Postgres suite once per release in the background during review.
- Every frontend task uses the `impeccable` and `taste` skills.
- Review tier: feature. One Codex + one Claude review in parallel on the complete branch, one fix round.
- Branch `feat/rfi-rounds` from the latest `main`; merges only complete and switched on (no dormant pushes); bumps `backend/VERSION` minor.

---

## Definitions (binding)

**Review round.** A round of an RFI is one period in which the RFI was with its reviewers (open) and that ends with an answer / close. Round 1 starts with the RFI's first opening. A **new round** starts at a **reopen**: a status move from a non-open status into `OPEN_STATUSES` (`rfi_rules.reopen_stamp`, `history.last_open_round_at`: answered* / closed / rejected -> open / openRev1 / openRev2), **after** the RFI was first open. A move between open statuses (openRev1 -> openRev2) is the same round (as #53 already decides). The first draft/submitted -> open move is the start of round 1, not a reopen.

**Round sources, in priority order** (`rfi_rounds.detect_rounds(log, data, stored_rounds, open_round_at)`, pure):
1. **The stored activity log** (`rfi_history` entries, the same log `last_open_round_at` reads): every reopen entry's `published` time is a round start. This is the authority when the log is read and current.
2. **The sync's observed reopen** (`rfi_derived.open_round_at`, stamped by `reopen_stamp` at the row's previous write): when the log is not read yet or is stale, a stamped `open_round_at` later than every known round start adds a round starting there (marked `source = 'sync'`). When the log is read later, the log's time replaces it (same round number: matched as "the latest round whose start is within the sync's observation window", `start_log <= start_sync`, see Stability).
3. **Responses only (never alone).** NYA responses alone never create a round: two responses in one open period are one round answered twice (today's `nya_rounds` > 1 without a reopen). Responses are assigned to rounds by their `createdAt` (see Per-round values).

**Robustness when history is missing.**
- Log never read / stale (`history_stale`, unread): rounds come from stored rows + `open_round_at` only; the RFI counts in a new coverage notice "N reopened RFIs whose earlier rounds are not split yet: their history is not read" (PM/Admin), only when `open_round_at` is set (a never-reopened RFI is not affected). The backfill and the regular crawl fix it.
- Old-format log (no `status` differences): treated like unread, same notice.
- Private (`history_inaccessible_at`) / void / draft: the RFI is ignored as today; **all** its round rows are hidden (like a void submittal hides all revisions).
- A log whose reopen entries disagree with stored rounds (fewer reopens than stored rounds, e.g. ACC trimmed the log): stored rounds stay (never deleted, never renumbered), run warning `round_vanished:<n>`, the round keeps its stored dates.

**Round numbering and stability.** Round numbers are 1, 2, 3... in start order, assigned once and stored (`rfi_rounds.round_no`). A round never renumbers and is never deleted:
- A new start later than the latest stored round's start -> next number.
- A start between stored rounds (a late-read log reveals an earlier reopen) -> **not** inserted as a new number; it is folded into the stored round it falls in, with run warning `round_inserted_late` and the RFI listed in the coverage notice. (Rare: only when the sync missed a reopen-and-answer cycle entirely between two syncs and the log is read afterwards. The backfill, which runs before any round row has values, numbers from the log directly.)
- The sync-observed start of a round (source 2) is moved to the log's time when the log is read (start may only move earlier, within the window since the previous write); `round_no` is unchanged.

**Current round.** `cur = max(round_no)` of the RFI. Exactly one row per live RFI is current. Earlier rounds are **"Earlier round"** rows: muted in the table, group 3 "Closed", never "With NYA now", never in the Engr tally's awaiting counts, decisions and NYA values kept.

**Round end.** Round n (n < cur) ends at round n+1's start. The current round has no end.

**Per-round NYA mark (sticky).** `rfi_rounds.nya_first_seen_at`, set when NYA took part **in that round**: the received rule held on an activity entry (or the current data, current round only) with `published` in `[start, end)`, or NYA wrote a response created in `[start, end)`. Never cleared (like `rfi_derived.nya_first_seen_at`). A view lists a round row only when its own mark is set **and** the RFI-level mark is set (it always is when any round's is). So round 2 of an RFI NYA was not involved in again (reopened between others only) gets no row: the log would not list it either.

**Received by NYA per round.** Round 1: today's `received_at_v2` (unchanged: byte-identical). Round n >= 2: the earliest `published` in `[start_n, end_n)` of an entry where the project's received rule holds (`history.received_at` over the round's entries), else the round start when the rule holds on the reopen entry's snapshot / the current data (NYA still an assignee or co-reviewer when reopened), else None (the round has no mark, no row).

**Responded by NYA per round.** NYA's (the connected account's, plus earlier accounts as the dashboard does) first response created at/after the round's Received and before the round end; blank without one. Round 1 for a single-round RFI = today's `respondedByNyaAt` exactly.

**Due dates per round.** "NYA due (calculated)" (`nyaReviewDue`) = round Received + the project's RFI review time (`review_time:rfi`), per round. "Due (ACC)" (`dueDate`): ACC keeps one due date, the open round's; current row = ACC's value, earlier rows blank with `_blank` reason "earlier round: ACC keeps this only for the current round" (as superseded submittal rows). Overdue never applies to an earlier round.

**Response per round.** The INC 3 log's Response cell and the table's NYA response column: NYA's latest response created in the round window, else (current round only) the official response. Earlier rounds never show the current round's response. The detail panel lists all responses, grouped "Round 1 / Round 2 (reopened 9/8)", the row's round open.

**Group per round.** Current round: today's `view_group` rules unchanged (#53 `answered_as_reviewer` with `round_start` = the current round's start). Earlier round: 3 "Closed". Ignored RFI: no group (all rows hidden).

**Row data overlay** (what filters, highlights, search, decision signatures and exports read for a round row, one constant `rfi_rounds.EARLIER_BLANK_KEYS` for the blanked ones):

| key | current round | earlier round |
|---|---|---|
| `status` | ACC status | `earlierRound` (word "Earlier round", in the Closed status group, terminal) |
| `receivedByNyaAt`, `respondedByNyaAt`, `nyaReviewDue` | round's | round's |
| `dueDate`, `answeredAt`, `officialResponse`, `assignedTo`, `coReviewers`, `ballInCourt` | ACC's | blank + `_blank` reason |
| `responses` | all (panel) | all (panel); the response *column* reads the round's |
| `round`, `roundCount` | set only when `roundCount >= 2` | set |
| everything else (title, question, type, custom attributes, location...) | ACC's | ACC's (ACC keeps no per-round history of them; runbook limit) |

`data["id"]` stays the RFI id (search, examples, highlights, attachments). Every table-row key site uses the row key.

**Scope, increments and labels: per RFI.** `in_scope`, the label rules (INC 1-6, Needs review) and the stored tag evidence are per RFI: every round row of an RFI is in the same increments with the same included / needs-review placement. (The decision may differ per round, see Decisions.)

**Counts** count round rows (tab counts, group counts, "All").

**Row order.** Within a bucket: today's RFI order, then the RFI id (keeps one RFI's rounds together), then round descending (current first).

**`newState` per row.** `created` = round start (n >= 2) else today's; `joined` = the round's mark; `updated` = ACC `updatedAt` for the current row, None for earlier rows (history rows never light up "updated").

---

## Decisions (proposals; questions marked)

- **Accept / Reject: per round (proposal, Question 1).** The decision key is the row key, so round 1 keeps every existing decision; a reopen is a new row with no decision, landing in the same bucket the label rule gives it (included or needs review). Signature = today's signature + `"|round:<n>"` for n >= 2 only (round 1 unchanged, so no existing decision goes stale). Alternative: per RFI (one decision shared by all rounds; simpler, but a rejected RFI's reopen would be hidden as rejected). Per round matches the log (each row is reviewed) and the submittal precedent.
- **NYA values: per round.** Each round row has its own cells (`internal_values.item_id` = row key). Engineer assigned, notes, status choices: per round.
- **Carry-forward to a new round (proposal, Question 2):** start **empty**, with the detail panel / cell action "Copy empty NYA fields from round N" (the submittal carry-forward + Undo, reused: `POST .../internal-values/carry-forward`, previous listed round row, empty cells only, never into a locked cell). Rationale: the example's team changed (AG, AM, AZ -> AG, VK); copying silently would put wrong names in the log. Alternative: copy automatically at round creation (the sync can't write NYA values today; it would be a new writer, audited).
- **Existing values written during a later round** (live data today sits on the bare id = round 1): the backfill report (Task 6) lists, per multi-round RFI, the NYA cells whose last write (`internal_values.updated_at`) is after round 2's start, so a PM can move them with the copy action (proposal, Question 3: list only, never moved automatically).

---

## File structure

- New `backend/rfi_rounds.py` (pure): `row_key`, `parse_row_key`, `round_label`, `detect_rounds`, `plan_rounds` (stored vs detected -> inserts / start moves / warnings), `round_window`, `round_received`, `round_responded`, `round_response`, `round_group`, `EARLIER_BLANK_KEYS`, `overlay(row, round)`.
- Migration N in `backend/db.py`: table `rfi_rounds (project_id, rfi_id, round_no int, started_at timestamptz NULL, start_source text ('first'|'log'|'sync'), received_at, responded_at, nya_first_seen_at, view_group smallint NULL, first_seen_at, updated_at, PRIMARY KEY (project_id, rfi_id, round_no))` + index `(project_id, view_group)` + index `(project_id, nya_first_seen_at) WHERE nya_first_seen_at IS NOT NULL`. In `view_generation`'s rows part (it is a view input).
- `backend/store.py` (protocol), `backend/pg_store.py`, `tests/fakes.py`, `tests/test_store_contract.py`: write + read paths.
- `backend/sync.py`, `backend/history.py`: round planning in the rule pass / activity crawl.
- `backend/views.py`, `backend/internal_overlay.py`, `backend/app_internal.py`, `backend/cell_locks.py`, `backend/live.py`, `backend/app_live.py`: row-key aware (most already are, via submittals' `ITEM_ACCESS[kind].id(row)`; RFIs switch from `data["id"]` to it).
- `backend/inc3_log.py`, `backend/log_layouts.py`, `backend/dashboard_metrics.py`, `backend/dashboard.py`, `backend/nya_ball.py`, `backend/people_tally.py`, `backend/log_reconcile.py`, `backend/snapshot_cli.py`, `backend/engr_backfill_cli.py`.
- New `backend/rounds_cli.py` (backfill, Task 6).
- Frontend: `lib/itemKinds.js` (`numberLabel`, `isEarlierRound`), `RFITable.jsx`, the RFI detail panel, `lib/findItem.js` (`?rfi=<number>&round=<n>`), exports.

---

## Task 0: Baseline

- [ ] Branch `feat/rfi-rounds` from `main`; fast suite green; record the migration number.
- [ ] Measure on `cadocmgr_dev` (read-only SQL): RFIs with `open_round_at` set, RFIs whose stored log has >= 1 reopen entry, RFIs with NYA responses in more than one round, round-count histogram. Record in the plan's Build-time log (counts only, no numbers or text).
- [ ] `snapshot_cli take` for every project on `cadocmgr_dev` (the before snapshot for Task 8).

## Task 1: Pure rules (`backend/rfi_rounds.py`, no hot file)

- [ ] `row_key` / `parse_row_key` (round 1 = bare id; `~1` never written and refused on parse; `~0`, `~02`, `~+2` refused), `round_label(number, n)`.
- [ ] `detect_rounds(log_entries, open_round_at, first_open_at)` -> ordered starts with sources; reopen = non-open -> open after the first opening; `openRev1 <-> openRev2` same round; entries without readable `published` skipped.
- [ ] `plan_rounds(stored, detected)` -> new rounds, start moves (earlier only), `round_inserted_late` / `round_vanished` warnings; property tests: never renumbers, never deletes, idempotent, order-independent of log entry order.
- [ ] Window helpers + `round_received` (reuses `history.received_at` on the window's entries), `round_responded`, `round_response`, `round_group`.
- [ ] Unit tests incl. the 4487.1-shaped example (two rounds, dates, responses split, teams irrelevant here), a no-log RFI with `open_round_at`, a log read after the sync stamped round 2, a reopen with NYA no longer a party (no mark).

## Task 2: Migration + store write paths (hot files, serial)

- [ ] Migration N (expand-only) + migration-list asserts; lint test.
- [ ] Store: `upsert_rfi_rounds(project, rows)` with `IS DISTINCT FROM` guards (a quiet sync writes nothing, so caches survive), `rfi_round_rows(project, rfi_ids)`. Both stores + contract tests.
- [ ] Every read still per RFI (nothing listed differently yet); fast suite green; golden unchanged.

## Task 3: Sync writes rounds (sync.py + history.py, after Task 2)

- [ ] Sync upsert: when `reopen_stamp` stamps a new `open_round_at`, plan rounds for that RFI (source `sync`); every new RFI gets round 1.
- [ ] Rule pass / activity crawl / `--backfill-history`: after a log is stored, `plan_rounds` from the log; per-round received / responded / mark / group written.
- [ ] Run warnings in `sync_runs.warnings`; counts `rounds_added`, `rounds_moved`.
- [ ] Tests on both stores: reopen observed by sync then log read (round 2 keeps its number, start moves), log-only discovery, quiet sync writes nothing.

## Task 4: Table-row reads and views (hot files + views.py, one agent, one commit)

- [ ] Behind `RFI_ROUNDS`: the RFI group build reads round rows (`rfi_rows_versioned` joined with `rfi_rounds`), `ROW_SNAPSHOTS` / `ROW_MEMOS` keyed by row key + round version; counts via one GROUP BY on `rfi_rounds.view_group`.
- [ ] Decisions keyed by row key, signature suffix for n >= 2; `_decide` unchanged for round 1.
- [ ] `internal_overlay`, `PUT .../internal-values`, cell locks, live events: RFI rows use the row key (`ITEM_ACCESS["rfi"].id(row)`); the live NOTIFY payload already carries the item id string.
- [ ] Earlier-round overlay + `_blank` reasons; `RFI_ROUNDS=0` path proven identical to today.
- [ ] Golden `rfi_routes.json` byte-identical; new `tests/golden/rfi_rounds_routes.json` for a two-round fixture.

## Task 5: Exports, dashboard, tally, nya_ball (no hot file)

- [ ] **INC 3 log**: one row per round row; round 2+ RFI # cell "4487.1 (reopened)" (Question 4); RFI Rec'd / Returned / Response / Engr / due columns per round; `rounds_note` retired for split RFIs (kept only for an RFI answered twice inside one round: "NYA answered this round 2 times"). Order: RFI then round ascending (as the log: older row first). `lib/__tests__/excelOutput.test.js` pins a two-round file.
- [ ] Generic export: one row per round row, "Round" column only when any row has `roundCount >= 2`.
- [ ] **Dashboard**: facts per round row (`build_fact` per round: received, responded, response time per round); the window cohort counts round rows; "Right now" counts only current rounds; aging per current round; holders per RFI. Response-time numbers change for reopened RFIs (round 2's quick reply becomes its own sample): stated in the release note. `DASHBOARD_FACTS` keys by row key.
- [ ] **nya_ball**: `with_nya_since` / awaiting / overdue read the current round's start and Received; "Back with NYA" = a current round n >= 2 in group 1.
- [ ] **Engr tally** (`/column-tally`, `people_tally`): counts current round rows only for awaiting / overdue / answered-waiting; lead counts per round row in "With NYA now" (earlier rounds are never in group 1, so unchanged by construction).

## Task 6: Backfill of rounds for existing RFIs (`backend/rounds_cli.py`)

- [ ] `python -m backend.rounds_cli backfill --project <id> [--confirm] [--by <upn>] [--batch 200] [--yield-seconds 90]`: DB only (stored activity logs + `open_round_at`, no ACC call), under the project's sync lock per batch (waits up to 30 min; exit 1 if never free, nothing written), released between batches. Numbers rounds straight from the log (no `round_inserted_late` here), writes received / responded / mark / group per round. Dry run without `--confirm` (counts: RFIs, rounds added, RFIs with unread / old-format logs). Audited `rfi_rounds_backfilled` (counts only). Idempotent; exit 1 = run again.
- [ ] Report: multi-round RFIs whose NYA cells were last written after round 2's start (labels "4487.1", column names, never ids), for the PM to move with the copy action (Question 3).
- [ ] Unread / stale logs: listed as pending; `--backfill-history` reads them, then the next rule pass (or a re-run) splits them.

## Task 7: Frontend (UI/UX)

- [ ] `numberLabel(row)` -> "4487.1 (reopened)"; earlier rows muted (`row-superseded` style reused), Status "Earlier round", `_blank` cells show "—" with the reason tooltip.
- [ ] Detail panel: responses grouped by round, "This row" / "Open round N"; carry-forward "Copy empty NYA fields from round N" + Undo.
- [ ] Find / links: `?rfi=<number>&round=<n>`; "round 2" in Find. Dashboard side sheets link to the round row.
- [ ] Words in `lib/` only; no ids, no codes.

## Task 8: Proofs

- [ ] Golden: `rfi_routes.json` byte-identical (single-round RFIs), new multi-round golden file.
- [ ] `snapshot_cli`: `take` records round rows (`roundBuckets`); `compare` treats a new round row of a reopened RFI as a `note:`; `moves` compares by (RFI, round) and round 1 against today's bare id (so the before/after rollout proof works across the switch); `gate` ("With NYA now") unchanged in meaning: the current round counts.
- [ ] `snapshot_cli reconcile-log --kind rfi`: pairs (RFI number, round) like the submittal pairs: a log row "4487.1" + later rows of the same number (ordered by RFI Rec'd), or an explicit "(reopened)" marker, map to rounds 1, 2...; classes add "round not split yet (history not read)" and "NYA not a party in that round"; exit codes unchanged.
- [ ] Before/after snapshots on `cadocmgr_dev` with `RFI_ROUNDS=1`: every move explained (only reopened RFIs gain rows; their round 1 keeps its bucket).
- [ ] Timing check with real-size payloads (view build of the largest project: no regression beyond 10%).

## Task 9: Engr backfill follow-up (`backend/engr_backfill_cli.py`)

- [ ] Today rows of one RFI with different teams are "review rounds" and stay unwritten (`conflictsDuplicateRows`; `--merge-rounds` on the 2.7.2 branch merges them into one team). With rounds: group a number's log rows, order them by RFI Rec'd (blank Rec'd last, in sheet order; ties: sheet order), and map row i to round i of the RFI's **listed** round rows. Write each round's team to its row key.
- [ ] Mismatches are listed, never guessed: more log rows than listed rounds (`roundsMissing`: "log has 3 rows, app has 2 rounds"), fewer (later rounds left empty, listed `roundsUnlogged`), a Rec'd date more than 3 days from the round's Received (`roundDateMismatch`, written only with `--trust-order`; Question 5). `--merge-rounds` stays for `RFI_ROUNDS=0`.
- [ ] Same dry run / `--confirm` / audit shape as today; report by labels only.

## Task 10: Docs + rollout

- [ ] CLAUDE.md (Key Concepts "Review rounds", the CLI, `RFI_ROUNDS`), runbook `docs/runbooks/rfi-review-rounds.md`, user guide line in `docs/guides/views.md`, `docs/TODO.md`.
- [ ] Rollout (switched on in the same release, never a dormant push): merge (deploy, setting on by default) -> run `rounds_cli backfill --confirm` per project the same day (high-risk change: sync right away, check `/api/admin/overview`) -> reconcile-log per project -> Engr backfill re-run for the round conflicts. If the views look wrong: `RFI_ROUNDS=0` + restart (no deploy, nothing lost); code rollback leaves `rfi_rounds` unused (expand-only), round-2+ decisions / values orphaned until rolled forward (runbook).

---

## Review Focus

- Round 1 = bare id everywhere (decisions, values, locks, live, exports, dashboard keys); no existing live value or decision changes meaning.
- Rounds never renumber or vanish; a late log read can't shift values onto another round.
- `rfi_rounds` writes are guarded (quiet sync = no generation change).
- The `RFI_ROUNDS=0` path equals today, byte for byte.
- Earlier rounds never in "With NYA now", the tally's awaiting / overdue, or overdue exports.

## Acceptance

- A reopened RFI NYA answered twice shows two rows with their own dates, response, team, decision; the INC 3 export has two rows like NYA's log; reconcile-log matches (number, round) pairs.
- Single-round RFIs: golden byte-identical; snapshots show no move.
- The Engr backfill writes each round's team for log rows that map cleanly and lists the rest.

---

## Questions for the user

1. **Accept / Reject per round or per RFI?** Proposal: per round (a reopen starts undecided; existing decisions stay on round 1).
2. **A new round's NYA values: start empty (with a one-click "Copy from round N") or copy the previous round automatically?** Proposal: empty + copy action (the team often changes).
3. **NYA values already typed during a later round** (stored today on the one row = round 1): list them for a PM to move, or move them automatically to the latest round when written after its start? Proposal: list only.
4. **How should a reopened row be named?** Proposal: "4487.1 (reopened)", "4487.1 (reopened 2)" for a third round, matching the log's "(reopened)" marker. Or "4487.1 round 2"?
5. **Engr backfill when the log's Rec'd date and the app's round disagree by more than a few days:** list only (proposal), or trust the log's row order?
6. **A round where NYA was not involved again** (reopened between others only): no row (proposal, like the log), or a muted row anyway?

## Answers (user, 2026-12-09)

1. **Decisions are per RFI, never per round.** Accept / Reject is blanket for the RFI and all its
   rounds (rounds share the RFI's decision; a reopen never resets it). Note from the user: RFIs
   numbered ".1", ".2" in ACC are separate RFIs, connected to their base RFI but tracked on their
   own; a reopen (same number) usually means the contractor wants a different response, tracked
   as a separate response. So rounds = separate response tracking, not separate decisions.
2. New round's NYA values start **empty**, with "Copy from round N" (empty cells only, Undo).
3. Values typed during a later round on today's single row: **listed for a PM**, never moved.
4. Row name: **"4487.1 (reopened)"**, third round "(reopened 2)" (matches the log).
5. A reopened round NYA is not involved in: **no row**.
6. Engr backfill when a log row's Rec'd date and the round don't line up: **list only**.

Migration number: taken at build time (29 is reserved by the Excel log import plan, 31 by the
AI-filled columns plan; use the next free number then).
