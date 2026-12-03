# Closed RFIs in the views — design

Date: 2026-12-02 · Status: approved; **revised after Codex review + council (see "Revision 1" at
the end — it overrides earlier sections where they differ)** · Branch: `feat/closed-rfis` off `v2`

## Intent

The app is becoming NYA's RFI log (goal: no copy into Excel). NYA's Excel logs keep every RFI NYA
ever handled, including answered and closed ones. Today the increment views (INC 1–6) only show
RFIs that are **open and assigned to NYA right now**, so an RFI drops out of the app the moment NYA
answers it. The views must keep every RFI NYA took part in, split by where it stands.

## Decisions (user, 2026-12-02)

- **"NYA took part"** = NYA's ACC account was **assignee or co-reviewer** at any time.
  RFIs NYA never took part in appear nowhere in the views.
- Each view shows four groups:
  1. **Open, with NYA now** — open in ACC, and NYA is assignee **or co-reviewer** right now
     (co-reviewer counts: NYA usually owes comments).
  2. **Open, not with NYA** — open, NYA took part earlier, but is neither assignee nor
     co-reviewer now (answered and handed back, or reassigned away).
  3. **Closed** — closed or void in ACC, NYA took part at some point.
  4. **All** — 1 + 2 + 3.
- Default group = 1 ("Open, with NYA now").
- Build approach **A** (below): a stored per-RFI "NYA took part" mark drives the view list.

## Goals

- Every view lists every RFI NYA took part in, open or closed, with the four-group filter.
- One rule decides "NYA took part" everywhere: the project's received-by-NYA rule
  (`received:rfi`), widened to assignee OR co-reviewer. "Received by NYA" date, the view list
  and the groups can never disagree.
- Views stay as fast as today (stored list, no full-table evaluation per request).

## Non-goals

- RFIs NYA never took part in (no browsing of the whole ACC project in the views; "Find RFI by
  number" already covers any RFI).
- Legacy-mode projects (`conditions_mode = legacy`): unchanged. Only conditions mode gets this.
- NYA internal fields / workflow status (separate design, TODO item 4).
- Archived logs (separate proposal).

## Anti-goals (failure even if it "works")

- Anyone's default list changes without them choosing it, beyond the co-reviewer additions the
  user asked for.
- An open RFI with NYA now missing from group 1 because its activity history has not been read
  yet (silent loss; see `feedback-loud-failures`).
- A closed RFI silently missing because its history was never read — must be counted and shown
  (see "Coverage" below), not hidden.
- Views noticeably slower.
- The "new" badge firing for thousands of old closed RFIs when the scope widens.

## Approaches considered

- **A. Stored "NYA took part" mark per RFI (chosen).** Sync and history crawl keep a per-RFI mark
  (yes/no + first time) = the received rule held at any point in stored history OR holds on the
  current RFI. View list = marked RFIs, materialised like today's `in_scope`. Groups = cheap
  split by status + current assignee/co-reviewers. Fast, one rule, open RFIs covered before
  history is read. Cost: a column + re-marking when the rule changes (DB only).
- **B. Scope = every RFI, filter per request by stored received date.** Less storage, but every
  view open evaluates ~6.5k RFIs instead of a few hundred and loses the scope-hash "did the list
  change" shortcut. Rejected: latency is the current priority.
- **C. Separate "closed with NYA" archive view.** Smallest change, but breaks the four-group
  model and doubles the views. Rejected.

## Design

### 1. Received rule widened

The default and UCSF's stored `received:rfi` condition becomes
`assignedTo in [connection] OR coReviewers in [connection]` (people match "mentions", as today).
This is a settings change (audited, versioned) plus the existing DB-only re-derivation
(`rederive_received`) from stored activity entries — no ACC reads. Activity entries already
carry `coReviewers` changes (`history.py`). Effect: "Received by NYA" dates move earlier for RFIs
where NYA was co-reviewer before assignee. Expected; listed in the rollout diff.

### 2. The "NYA took part" mark

Per RFI (stored next to `received_at_v2` in `rfi_derived`, or on `rfis`; builder's call):
`nya_involved` (bool) and `nya_involved_at` (first time, history or first seen).

Mark = yes when **either**:
- the received rule matched an entry in the stored activity history (`received_at_v2` from
  history, **not** the fallback dates `openedAt`/`createdAt` — the fallback would mark every
  RFI), or
- the rule holds on the current RFI data (assignee or co-reviewer now).

Once yes it stays yes while the rule is unchanged (history only grows). Recomputed:
- on every RFI upsert by the sync (current-data half),
- when the history crawl / backfill stores a new activity log (history half),
- for all RFIs when the received rule's hash changes (DB-only pass, like `rederive_received`).

**Derived, not sticky across rule changes (my call).** The stored activity history is the source
of truth; the current-data half only covers the lag until history is read. On a rule-hash change
the mark is recomputed from scratch (history + current data), so narrowing the rule or rolling
back really restores the old list. No silent loss: any RFI that was with NYA changed in ACC
(`updatedAt` moves on assignment / status changes, and open RFIs are re-read every 10 min), so
its history is re-read by the crawl and the history half holds it. The hash includes the
connected ACC user id (as today); reconnecting the same account does not change it.

**Default rule (my call).** `DEFAULT_RECEIVED` itself changes to assignee OR co-reviewer, and
UCSF's stored `received:rfi` document is updated the same way (audited). UCSF is the only
project; new projects get the widened rule. `shadow` mode: no project uses it; not supported for
this feature (the legacy-vs-conditions diff would list every closed RFI).

### 3. Scope = the mark

The project's scope (conditions mode) becomes "NYA took part" instead of
"open AND assigned now". Today scope may not read Received by NYA (`SCOPE_NO_RECEIVED`) because
received lags the sync; the mark is different: it is materialised by the same writers that
materialise `in_scope`, so scope may read it. A new scope leaf (e.g. field `nyaInvolved`, op
`is_true`) is allowed in scope; the scope hash includes the received rule's hash so a rule
change re-scopes. Rows flip `in_scope` in the same transaction that changes the mark.

The scope editor keeps working; the new default scope is `nyaInvolved is true`. Status no longer
belongs in the scope (it moves to the group filter).

### 4. Groups (per request, cheap)

Over the scoped rows, per request:
- group 1: status in `OPEN_STATUSES` (the constant) **and the received rule holds on the current
  RFI data** — not a separate hard-coded people test, so the mark and group 1 always use the same
  rule (with the default rule this is "NYA assignee or co-reviewer now") *(my call)*;
- group 3: status in `CLOSED_STATUSES` (`closed`, `void`);
- group 2: the rest (open-ish, not with NYA now — includes any other non-closed status such as
  `draft`/`answered` if they exist: they are "not closed").
- group 4: all.

API: view rows endpoint takes `group=with_nya|open_other|closed|all` (default `with_nya`) and
returns counts for all four groups with the rows of the chosen one. Increment classification
(included / needs review / rejected) and Accept/Reject decisions apply in every group unchanged.
**Counts (my call):** a group's count = the rows the view would list for that group, by the same
rules as today's list (same buckets shown, same view filter, same search text `q`), so the number
on the chip always equals the rows you get when you click it.

### 5. "New" badge

Today "new" includes "assigned to NYA after our first import" via `became_candidate_at` (set when
an RFI enters scope). With the wider scope, entering scope no longer means "came to NYA". Keep the
meaning: `became_candidate_at` = last time the RFI **entered group 1** (open, with NYA now) after
first import. Widening the scope itself must not touch it (no flood of "new" on rollout).

### 6. UI

```
View: INC 3 ▾
Show:  (•) With NYA now  42   ( ) Open, not with NYA  118   ( ) Closed  1,204   ( ) All
```

- Segmented control at the top of the view, counts on each choice.
- Per user, not saved into the view; a fresh open always starts at "With NYA now". The chosen
  group goes in the URL (`&show=closed`) so links share it.
- Export follows the shown group; the file name / sheet header says which group.
- Accept/Reject and the detail panel work in every group.
- Coverage notice (loud, not silent): while any RFI's history is unread, show
  "N RFIs not checked yet — closed RFIs NYA took part in may be missing" in groups 2–4.
  **Counted (my call):** non-deleted RFIs of the project with **no stored activity log at all**
  (never read, or the last read failed). History marked stale by the 10-minute re-reads does not
  count (else the notice never clears); a stale RFI keeps its last mark until re-read.

### 7. Coverage

Group 1 never depends on history (current data). Groups 2–3 depend on the stored history; the
`--backfill-history` run must have reached 0 pending (it is running now). After that, the sync's
activity crawl keeps it current (changed RFIs; open RFIs re-read every 10 min).

## Rollout (UCSF; cheap automated gates, no shadow wait)

1. Backfill history = 0 pending.
2. Deploy dark: mark computed + stored, scope unchanged.
3. Gate: snapshot before; switch received rule + scope; snapshot after. Checked on the shared
   INC 1–6 views *(my call)*. Group 1 of each must equal today's view list **plus only** RFIs
   where NYA is co-reviewer now (listed by number); `received-check` lists received-date moves
   (co-reviewer earlier). A group-1 difference explained by a moved received date (a view filtering
   on "Received by NYA") is a `note:` line, not a stop. Any other difference = stop.
4. Rollback: restore previous `scope` and `received:rfi` settings docs (versioned).

## Left to the builder

- Where the mark lives (`rfi_derived` vs `rfis`) and the migration number.
- Exact leaf/field name for the mark in the condition model and editor wording.
- Store protocol additions + in-memory fake + contract tests; snapshot/prove support for groups.
- Frontend component shape (follow impeccable + taste skills).

## Revision 1 (2026-12-02, after Codex adversarial review + 5-advisor council) — overrides above

Live facts (UCSF, read-only checks 2026-12-02): "NYA" = one shared ACC account ("NYA Team");
NYA staff are never assigned individually. NYA assignee now: open 17, openRev2 39, draft 1,
answered*/submitted 0. NYA co-reviewer only now: open 3, closed 27.

### R1. Groups (replaces §4 group rules and the group names)

| Group | Name (UI) | Contents |
|---|---|---|
| 1 (default) | **With NYA now** | status in `OPEN_STATUSES` (open, openRev1, openRev2) AND received rule holds on current data (NYA assignee or co-reviewer now) |
| 2 | **Open, with others** | every other non-terminal status (draft, submitted, answered, answeredManager, answeredRev1/2, any unknown non-terminal code) whatever the assignee, plus `OPEN_STATUSES` rows not with NYA |
| 3 | **Closed** | `TERMINAL_STATUSES = ("closed", "void", "rejected")` |
| 4 | **All** | 1 + 2 + 3 |

Reason: ACC can leave NYA as assignee after NYA answered; answered/draft must not raise "with NYA"
alarms, and group 1 must equal today's rule widened only by co-reviewers. Every row shows its plain
ACC status word (already in the table). `TERMINAL_STATUSES` lives next to `OPEN_STATUSES` in
`store.py`; `conditions/fields.CLOSED_STATUSES` (closed, void — used by "overdue"/"days open") is
unchanged. If an RFI leaves a terminal status (e.g. rejected reopened) it simply regroups and gets
the detail-stale flag (R5).

### R2. Involvement = sticky observations (replaces §2 "Derived, not sticky")

Stored per RFI (columns on `rfi_derived`, new migration 12): `nya_first_seen_at`,
`nya_last_seen_at` (timestamptz), `nya_seen_source` (`current` | `history`; source of the first
sighting), `nya_seen_account` (ACC user id). Mark = `nya_first_seen_at IS NOT NULL`. Writers only
set (COALESCE) / advance last-seen; **nothing ever clears it**, including rule changes, rollback or
reconnect (a narrower rule never removes RFIs; accepted trade-off: a wrong sighting stays — its
source/date are shown in the detail panel as "Why it's here: NYA co-reviewer since 3 Mar").
Writers: sync upsert (current data, received rule on current RFI) and the activity crawl / history
backfill / rule-change re-derivation (history: `received_at_v2` from history, never the fallback).
A reconnect to a different ACC account: existing marks stay (account id recorded); new sightings
use the new account.

### R3. View list (replaces §3)

List = `nya_first_seen_at IS NOT NULL AND deleted_at IS NULL AND <editable scope>`. The mark is an
invariant outside the editable scope; the scope can only narrow (default scope = no extra
condition). Scope no longer carries status. RFIs NYA took part in that ACC no longer returns
(`deleted_at` set) are not listed but counted: notice "N RFIs NYA took part in are no longer in
ACC" (PM/Admin), never silently dropped.

### R4. Sync search stays narrow (fixes Codex e)

The view scope never feeds ACC search narrowing. Incremental reconcile keeps "open + NYA assignee
now" plus the existing background `_open_refresh`, widened from `OPEN_STATUSES` to **every
non-terminal status** (UCSF ~290 rows) so silent reassignments, co-reviewer changes and group-2
rows refresh every 10 min. Closed rows: updatedAt window + daily full sync.

### R5. Group stored per RFI; counts = GROUP BY (replaces §4 counts strategy, Codex d)

`rfi_derived.view_group` (smallint 1/2/3) written whenever the sync, the crawl or a rule switch
writes the RFI or its mark. A view request reads only the requested group's rows (+ classification
on those rows) and the four counts from one `GROUP BY view_group` over the listed rows. Chip counts
= RFIs in the group (before increment classification) — label "N RFIs NYA took part in" — not
per-bucket counts; the table under the chip keeps today's included / needs review / rejected
split. Budget (test on 6.5k fake rows): view rows endpoint p95 ≤ today's + 20 %.

### R6. Detail freshness for closed RFIs (replaces "re-read once", Codex f)

`rfi_derived.detail_stale` (bool) set when the stored status changes into or out of
`TERMINAL_STATUSES`; cleared only by a successful detail read. Sync re-reads stale details (cap
per run, oldest first). Count shown to PM/Admin ("N closed RFIs waiting for a refresh").

### R7. Rule switch / rollback under the sync lock (Codex b)

Saving `received:rfi` or `scope` and the CLI rule switch take the project's sync lock, then in
order: write settings → re-derive history marks (DB only, uncapped for the switch) → recompute
`view_group` → rescope → release. Rollback = same path with the previous settings version; marks
stay (R2).

### R8. Coverage + rollout gate (replaces §7 and rollout step 1/3, Codex c)

Coverage = non-deleted RFIs with **no stored activity log** or a log in the pre-`model` format
(entries without `model`) — comments excluded; shown in groups 2–4 until 0. Rollout gate, all
must pass: (1) coverage = 0; (2) `snapshot_cli compare` before/after: group 1 of each shared INC
view = today's list + only the co-reviewer additions (listed by number); (3) reconcile against
NYA's Excel log (`backups/nya-logs/INC 3 - RFI & Submittal Log.xlsx`, RFIs sheet): every RFI
number in the log is in the app's All group or explained (not in ACC / never with NYA account);
unexplained = stop.

### R9. Increments, decisions, export (council blind spot)

Closed RFIs run through the same INC 1–6 classification; existing Accept/Reject decisions apply
unchanged (signature staleness rules unchanged). `prove --axis conditions` and snapshots gain the
group dimension. INC 3 log export and normal export follow the shown group (file name/header names
the group). No new decisions are created by the rollout.

### R10. Old-format history (the "Created the RFI" bug)

A stored activity log whose entries lack `model` counts as not current (history signature check),
so the crawl/backfill re-reads it instead of guessing the wording. (Live data already fixed
2026-12-02 by marking 565 such logs stale + backfill.)

### Out of scope (council ideas, later)

Ball-in-court ledger (gain/lose rows), turnaround metrics, "came back to NYA" alerts, firm-wide
portfolio list, "N RFIs NYA never touched" browser.

## Revision 2 (2026-12-03, user): ignore void + private — overrides above

User decision: "We should ignore private and void RFIs". **Ignored** = status `void`
(`store.IGNORED_STATUSES`) or private: ACC refuses the RFI to NYA's account (403 "no view
permission on rfi", `rfi_derived.history_inaccessible_at`, migration 14). Rows stay stored;
`TERMINAL_STATUSES` is unchanged (void is still terminal for `view_group`, `detail_stale` and the
detail queue).

- Views: ignored RFIs are in no group (`view_rows` / `view_group_counts` and the stale-rules path
  leave them out); Closed = closed + rejected. Group counts exclude them.
- Coverage: `view_health` counts ignored rows in none of `history_unread`, `gone_from_acc`,
  `detail_waiting`, `ungrouped`; `history_inaccessible` stays as an ops-only count (snapshot
  coverage, gate note). No user-facing notice (the "N RFIs NYA's ACC account can't see" banner is
  removed).
- Sync / `--backfill-history`: the by-id read of unread RFIs the search omits never reads void
  rows; a 403 "no view permission on rfi" still marks the RFI private (then ignored).
- `gate`: ignored RFIs never block (coverage leaves them out; a before id the after snapshot lists
  under `ignored` is a removal `note:`; private RFIs are never an expected co-reviewer).
  `reconcile-log`: a log number whose only stored rows are ignored is `void_or_private` ("void or
  private"), an explained class.

drafts ignored (user 2026-12-03).
